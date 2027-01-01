"""Synthetic Step 2 transport. Context changes must receive fresh explicit decisions."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixture_support import PAPER, inventory
import test_step2_evidence
from mathpaperverifier.components import graph_delta, review_transport
from mathpaperverifier.components.graph_review import retained_checks
from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.core.policy import graph_match_binding


class ContextReviewTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        view = self.work / "view"
        view.mkdir()
        (view / "paper.tex").write_text(PAPER)
        fixture = test_step2_evidence.StepTwoEvidenceTest()
        self.before = fixture.inputs(inventory())
        self.before["intake"].update(artifact=scratch.name, result={"data": {"view": "view"}})
        self.after = deepcopy(self.before)
        self.after["inventory"]["result"]["data"]["nodes"][0]["label"] = "Renamed definition"
        self.prior = fixture.observed_review(self.before)
        self.plan()

    def plan(self, *, forced=()):
        self.analysis = {}
        self.after["inventory"]["manifest"]["sha256"] = digest(self.after["inventory"]["result"])
        self.kept = retained_checks(self.before, self.after, self.prior,
                                    {"attempt": "synthetic-review", "artifact_sha256": digest(self.prior)},
                                    reconciliation=forced, analysis=self.analysis)
        candidates = self.analysis["candidates"]
        self.index = review_transport.checklist(candidates)
        self.packet = graph_delta.packet(self.analysis, self.index,
                                         {k: v["manifest"]["sha256"] for k, v in self.after.items()})
        if not self.packet:
            return
        self.ids = {(r["item"], r["aspect"]): r["id"] for r in self.index["rows"]}
        self.payload = {"verdict": "passed", "checklist_sha256": self.index["sha256"],
                        "context_sha256": self.packet["sha256"], "checks": [], "census_matches": [],
                        "findings": [], "proof_assessments": [], "repair_decisions": [], "reason": "Synthetic.",
                        "context_reviews": [{"group": group["group"], "reason": "Synthetic label change only.",
                            "rows": [{"id": item["id"], "decision": item["previous"]["decision"]}
                                     for item in group["items"]]} for group in self.packet["groups"]]}
        observations = {k[0][7:] for k in candidates if k[0].startswith("census:")}
        write_json(self.work / "request.json", {"task": {"role": "graph_review",
                   "options": {"graph_context_sha256": self.packet["sha256"]}}})
        write_json(self.work / "review-index.json", self.index)
        write_json(self.work / "review-template.json", {"checks": self.index["rows"],
                   "matches": [{"observed": k} for k in sorted(observations)]})
        write_json(self.work / "census-matching.json", graph_match_binding(self.after, observations))
        write_json(self.work / graph_delta.PACKET, self.packet)

    def preflight(self, payload):
        write_json(self.work / "candidate.json", payload)
        return review_transport.preflight_graph_candidate(self.work, "candidate.json")

    def test_owner_preflight_includes_every_malformed_return(self):
        from fixture_support import span
        payload = deepcopy(self.payload)
        payload.update(verdict="needs_revision", findings=[
            dict(id=str(i), node=owner, kind="inventory", scope="source", component=None, step=None,
                 use=None, contribution=None, source=span(2), certificate=None, claim="Check the binding.")
            for i, owner in enumerate(["section:2","D","census:3"])])
        report = self.preflight(payload)
        self.assertFalse(report["ok"])
        self.assertFalse(report["publication"])
        self.assertEqual([row["id"] for row in report["unknown_finding_owners"]], ["0","2"])

    def test_exclusion_change_group_requires_a_fresh_decision_for_each_unchanged_consumer(self):
        from fixture_support import span
        self.after = deepcopy(self.before)
        self.after["inventory"]["result"]["data"]["excluded"] = [
            {"source":span(1),"reason":"A document directive."}]
        self.plan()
        self.assertFalse(self.kept)
        self.assertIn(("T","inventory"),self.ids)
        self.assertNotIn(("task_scope","coverage"),self.ids)
        self.assertEqual(self.packet["statement_changes"][0]["kind"],"exclusions")
        self.assertEqual(self.packet["statement_changes"][0]["before"]["excluded"],[])
        self.assertEqual(self.packet["statement_changes"][0]["after"]["excluded"][0]["source"],span(1))
        graph_delta.write_brief(self.work,self.packet)
        self.assertTrue(self.preflight(self.payload)["ok"])
        self.payload["context_reviews"][0]["rows"].pop()
        with self.assertRaises(ContractError):
            self.preflight(self.payload)
        self.after["inventory"]["result"]["data"]["sections"][0]["title"] = "Changed section"
        self.plan()
        self.assertFalse(self.packet)

    def section_fixture(self, from_definition=False):
        # Place the theorem after a second matched heading, and bind its
        # unchanged premise to the definition in the first section.
        paper = PAPER.splitlines()
        paper[0] = r"\section{Definitions}"
        paper.insert(2,r"\section{Results}")
        (self.work / "view/paper.tex").write_text("\n".join(paper)+"\n")
        def point(n):
            return dict(file="paper.tex",start_line=n,end_line=n,excerpt=paper[n-1])
        def shift(x):
            if isinstance(x,list):
                return [shift(y) for y in x]
            if not isinstance(x,dict):
                return x
            if "file" in x and "excerpt" in x:
                return point(x["start_line"] + int(x["start_line"] >= 3))
            return {k:shift(v) for k,v in x.items()}
        reg = shift(inventory())
        reg["sections"] = [dict(reg["sections"][0], id=str(i), ordinal=i, source=point(2*i-1))
                           for i in (1,2)]
        reg["nodes"][1]["section"] = "2"
        fixture = test_step2_evidence.StepTwoEvidenceTest()
        self.before = fixture.inputs(reg)
        self.before["independent_inventory"]["result"]["data"]["census_kind"] = "source-first/1"
        self.before["intake"].update(artifact=str(self.work),result={"data":{"view":"view"}})
        self.after = deepcopy(self.before)
        self.prior = fixture.observed_review(self.before)
        row = self.prior["source-1"]
        row["outcome"] = row["candidate"]["verdict"] = "needs_revision"
        name, node, pos = ("1","D",2) if from_definition else ("2","T",5)
        row["candidate"]["findings"] = [dict(id="f",node=node,source=point(pos),scope="source")]
        coverage = next(c for c in row["candidate"]["checks"] if c["item"]=="census-section:"+name)
        coverage["decision"] = "gap"

    def test_live_plan_never_converts_a_section_gap_to_unconditional_reuse(self):
        self.section_fixture(True)
        prior = self.prior["source-1"]
        prior["candidate"]["findings"][0]["claim"]="Fixture contested definition."
        def plan():
            return retained_checks(self.before,self.after,self.prior,
                    {"attempt":"a","artifact_sha256":"b"},analysis={},section_guard=True)
        rows=plan()
        self.assertTrue(rows)
        self.assertTrue(all(v.get("coverage_guard") for v in rows.values()))
        self.assertNotIn(("T","inventory"),rows)
        self.assertNotIn(("T","dependencies"),rows)
        self.assertNotIn(("task_scope","coverage"),rows)
        self.after["inventory"]["result"]["prior_producers"]=[prior["session"]]
        self.assertFalse(plan())
        self.after=deepcopy(self.before)
        prior["candidate"]["findings"][0]["source"]=None
        self.assertFalse(plan())

    def test_unmatched_terminal_star_never_excludes_the_ordinary_body(self):
        self.section_fixture()
        paper=self.work/"view/paper.tex"
        heading=r"\section*{End matter}"
        paper.write_text(paper.read_text()+heading+"\n")
        for row in self.before,self.after:
            reg=row["inventory"]["result"]["data"]["sections"]
            reg.append(dict(reg[-1],id="tail",ordinal=3,
                            source=dict(file="paper.tex",start_line=6,end_line=6,excerpt=heading)))
        self.plan()
        self.assertIn(("D","inventory"),self.kept)
        self.assertNotIn(("T","inventory"),self.kept)
        other=heading.replace("*","")
        paper.write_text(paper.read_text().replace(heading,other))
        for row in self.before,self.after:
            row["inventory"]["result"]["data"]["sections"][-1]["source"]["excerpt"]=other
        self.assertFalse(retained_checks(self.before,self.after,self.prior,{},analysis={},section_guard=True))

    def test_section_gap_quarantines_the_section_and_checked_contexts_only(self):
        self.section_fixture()
        self.plan()
        self.assertIn(("D","inventory"),self.kept)
        self.assertNotIn(("T","dependencies"),self.kept)
        self.assertNotIn(("task_scope","coverage"),self.kept)
        self.assertFalse(any(key[0].startswith("census-section:") for key in self.kept))
        self.section_fixture(True)
        self.plan()
        self.assertNotIn(("D","inventory"),self.kept)
        self.assertNotIn(("T","dependencies"),self.kept)
        self.assertNotIn(("T","inventory"),self.kept)

    def test_separate_bibliography_reopens_only_its_uses_and_the_affected_sections(self):
        self.section_fixture()
        paper = self.work/"view/paper.tex"
        extra = "\\begin{thebibliography}{9}\nReference\n\\end{thebibliography}"
        paper.write_text(paper.read_text()+extra+"\n")
        field = dict(file="paper.tex",start_line=6,end_line=8,excerpt=extra)
        for source in (self.before,self.after):
            data = source["independent_inventory"]["result"]["data"]
            data["sections"].append(dict(data["sections"][0], id="refs", source=field, ordinal=3))
        old = self.prior["source-1"]
        old["rows"].append(("census-section:refs","coverage"))
        old["candidate"]["checks"].append({"item":"census-section:refs","aspect":"coverage",
                                           "decision":"consistent","reason":"Checked references."})
        self.plan()
        self.assertIn(("D","inventory"),self.kept)
        self.assertNotIn(("census-section:refs","coverage"),self.kept)
        self.assertNotIn(("T","dependencies"),self.kept)
        for source in (self.before,self.after):
            source["independent_inventory"]["result"]["data"]["sections"][-1]["source"] = dict(
                    field,end_line=6,excerpt=extra.splitlines()[0])
        self.assertEqual(retained_checks(self.before,self.after,self.prior,{}),{})

    def test_section_reassessment_preserves_live_source_and_individual_decisions(self):
        self.section_fixture(True)
        finding, = self.prior["source-1"]["candidate"]["findings"]
        finding["claim"] = "Registered evidence at the definition needs a second reading."
        self.plan()
        self.assertNotIn(("T","inventory"),self.kept)
        self.assertIsNone(self.packet)  # No prior finding supplied to the new reader.
        self.assertIn(("T","inventory"),self.analysis["candidates"])
        self.assertNotIn(("D","inventory"),self.analysis["candidates"])
        self.assertFalse(any(k[0].startswith("census-section:") for k in self.analysis["candidates"]))
        packet = graph_delta.packet(self.analysis,self.index,{},findings=[finding])
        self.assertTrue(all(g["sections"] == ["1"] for g in packet["groups"]))
        answer = {"context_sha256":packet["sha256"],"checks":[],"matches":[],
                  "context_reviews":[dict(group=g["group"],reason="Checked this section and each affected use.",
                      rows=[dict(id=i["id"],decision=i["previous"]["decision"]) for i in g["items"]])
                      for g in packet["groups"]]}
        with self.assertRaises(ContractError):
            graph_delta.validate_objections(self.work,packet)
        write_json(self.work/"prior-graph-findings.json",[finding])
        graph_delta.validate_objections(self.work,packet)
        expanded,_ = graph_delta.expand(answer,packet,self.index)
        self.assertEqual(len(expanded["checks"]),len(self.index["rows"]))
        self.assertTrue(all("Sections reconsidered" in row["reason"] for row in expanded["checks"]))
        answer["context_reviews"][0]["rows"].pop()
        with self.assertRaises(ContractError):
            graph_delta.expand(answer,packet,self.index)
        self.plan(forced={("T","inventory")})
        self.assertNotIn(("T","inventory"),self.analysis["candidates"])

    def test_section_objection_with_exclusion_change_is_a_comparison_not_reuse(self):
        self.section_fixture(True)
        finding, = self.prior["source-1"]["candidate"]["findings"]
        finding["claim"] = "Check that the heading does not hide this definition."
        registered = self.after["inventory"]["result"]["data"]
        registered["excluded"] = [dict(source=registered["sections"][0]["source"], reason="Heading only.")]
        self.plan()
        self.assertFalse(self.kept)
        self.assertIsNone(self.packet)
        self.assertIn(("T","inventory"), self.analysis["candidates"])
        self.assertNotIn(("D","inventory"), self.analysis["candidates"])
        packet = graph_delta.packet(self.analysis, self.index, {}, findings=[finding])
        self.assertEqual(packet["statement_changes"][0]["kind"], "exclusions")
        group, = packet["groups"]
        self.assertEqual(group["sections"], ["1"])
        self.assertEqual([r["id"] for r in group["objections"]], [finding["id"]])
        answer = {"context_sha256":packet["sha256"], "checks":[], "matches":[],
                  "context_reviews":[dict(group=group["group"],reason="Rechecked the source boundary and each use.",
                    rows=[dict(id=i["id"],decision=i["previous"]["decision"]) for i in group["items"]])]}
        expanded, _ = graph_delta.expand(answer,packet,self.index)
        self.assertEqual(len(expanded["checks"]), len(self.index["rows"]))
        answer["context_reviews"][0]["rows"].append(answer["context_reviews"][0]["rows"][0])
        with self.assertRaises(ContractError):
            graph_delta.expand(answer,packet,self.index)

    def test_different_front_start_never_credits_front_matter(self):
        self.section_fixture()
        paper = self.work/"view"/"paper.tex"
        header = [r"\begin{document}",r"\begin{abstract}",r"\end{abstract}"]
        paper.write_text("\n".join(header)+"\n"+paper.read_text())
        def shift(value):
            if isinstance(value,dict) and "excerpt" in value:
                value["start_line"] += len(header)
                value["end_line"] += len(header)
            elif isinstance(value,dict):
                for x in value.values():
                    shift(x)
            elif isinstance(value,list):
                for x in value:
                    shift(x)
        shift(self.before)
        shift(self.prior)
        for role, index in (("inventory",1),("independent_inventory",2)):
            sections = self.before[role]["result"]["data"]["sections"]
            sections.insert(0,dict(sections[0],id="front",ordinal=0,
                source=dict(file="paper.tex",start_line=index,end_line=index,excerpt=header[index-1])))
        row = self.prior["source-1"]
        row["candidate"]["findings"][0]["claim"] = "Check the proof."
        row["rows"].append(("census-section:front","coverage"))
        row["candidate"]["checks"].append(dict(item="census-section:front",aspect="coverage",
                                              decision="consistent",reason="Inspected the abstract."))
        self.after = deepcopy(self.before)
        self.plan()
        self.assertIn(("D","inventory"),self.kept)
        self.assertNotIn(("T","inventory"),self.kept)
        self.assertNotIn(("census-section:front","coverage"),self.kept)
        self.after["inventory"]["result"]["prior_producers"] = [row["session"]]
        self.plan()
        self.assertFalse(self.kept)
        self.assertFalse(self.analysis["candidates"])

    def test_another_reader_can_locate_a_section_but_cannot_clear_it(self):
        self.section_fixture()
        first = self.prior["source-1"]
        complaint = first["candidate"]["findings"][0]
        complaint["claim"] = "A source issue in the proof"
        other = deepcopy(first)
        other["session"] = "second-reader"
        self.prior["source-2"] = other
        key = ("census-section:2","coverage")
        first["rows"].remove(key)
        other["rows"] = [key]
        other["candidate"]["matches"] = []
        def targets(c):
            return (c["item"],c["aspect"]) == key
        other["candidate"]["checks"] = [x for x in first["candidate"]["checks"] if targets(x)]
        first["candidate"]["checks"] = [x for x in first["candidate"]["checks"] if not targets(x)]
        other["candidate"]["findings"] = [{"id":"f2","node":"D","scope":"source",
            "source":self.before["inventory"]["result"]["data"]["nodes"][0]["source"],
            "claim":"Different section, different objection"}]
        self.plan()
        self.assertEqual(self.analysis["cross_reader_gaps"], ["2"])
        self.assertFalse(self.kept)
        self.assertNotIn(key,self.analysis["candidates"])
        self.assertTrue(all(row["mode"]!="retained" for row in self.analysis["rows"]))

    def test_unclear_section_gap_does_not_establish_any_item_clearance(self):
        for issue in ("missing","other","shifted","ambiguous","different edition"):
            self.section_fixture()
            f = self.prior["source-1"]["candidate"]["findings"][0]
            if issue == "missing":
                del f["source"]
            if issue == "other":
                f["source"] = self.before["inventory"]["result"]["data"]["nodes"][0]["source"]
            if issue == "shifted":
                self.after["inventory"]["result"]["data"]["sections"][1]["ordinal"] = 7
            if issue == "ambiguous":
                for source in (self.before,self.after):
                    sections = source["inventory"]["result"]["data"]["sections"]
                    sections.append(dict(sections[1],id="same-line"))
            if issue == "different edition":
                self.after["intake"]["manifest"]["sha256"] = "new-source"
            self.assertEqual(retained_checks(self.before,self.after,self.prior,{}),{},issue)

    def test_round_trip_preserves_exact_scope_and_per_row_reasons(self):
        self.assertIn(("T", "dependencies"), self.ids)
        self.assertNotIn(("D", "inventory"), self.ids)
        self.assertNotIn(("task_scope", "coverage"), self.ids)
        self.assertFalse(self.kept.keys() & self.ids.keys())
        self.assertEqual(len(self.packet["statement_changes"]), 1)
        graph_delta.write_brief(self.work, self.packet)
        lines = [json.loads(row) for row in (self.work / graph_delta.BRIEF).read_text().splitlines()]
        self.assertEqual(lines[0]["context_sha256"], self.packet["sha256"])
        self.assertEqual(lines[1]["after"]["label"], "Renamed definition")
        self.assertEqual({entry[0] for group in lines if "group" in group for entry in group["items"]},
                         set(self.ids.values()))
        result = self.preflight(self.payload)
        self.assertTrue(result["ok"])
        self.assertFalse(result["publication"])
        self.assertEqual(result["checks"], len(self.ids))
        expanded, records = graph_delta.expand(review_transport.expand(self.payload, self.index),
                                                self.packet, self.index)
        self.assertEqual(records, self.payload["context_reviews"])
        self.assertEqual({(r["item"], r["aspect"]) for r in expanded["checks"]}, set(self.ids))
        self.assertTrue(all("Synthetic label" in r["reason"] and "Confirmed" in r["reason"]
                            for r in expanded["checks"]))
        self.assertEqual({m["observed"] for m in expanded["matches"]},
                         {k[0][7:] for k in self.ids if k[0].startswith("census:")})

    def test_omitted_duplicate_changed_or_unexplained_decision_is_rejected(self):
        for action in ("omit", "repeat", "changed", "empty", "stale", "foreign", "collision"):
            with self.subTest(action=action), self.assertRaises(ContractError):
                response = deepcopy(self.payload)
                group = response["context_reviews"][0]
                rows = group["rows"]
                if action == "omit":
                    rows.pop()
                elif action == "repeat":
                    rows.append(rows[0])
                elif action == "changed":
                    rows[0]["decision"] = "valid"
                elif action == "empty":
                    group["reason"] = " "
                elif action == "stale":
                    response["context_sha256"] = "stale"
                elif action == "foreign":
                    rows[0]["id"] = len(self.ids) + 1
                else:
                    response["checks"].append([self.ids["T", "dependencies"], "consistent", "Duplicate"])
                self.preflight(response)

    def test_modified_packet_cannot_supply_an_old_confirmation(self):
        altered = deepcopy(self.packet)
        altered["statement_changes"][0]["after"]["label"] = "Intervening revision"
        write_json(self.work / graph_delta.PACKET, altered)
        with self.assertRaises(ContractError):
            self.preflight(self.payload)
        altered["sha256"] = digest({k: v for k, v in altered.items() if k != "sha256"})
        write_json(self.work / graph_delta.PACKET, altered)
        with self.assertRaises(ContractError):
            self.preflight({**self.payload, "context_sha256": altered["sha256"]})

    def test_cross_group_ids_are_rejected_even_with_complete_coverage(self):
        self.after["inventory"]["result"]["data"]["nodes"][1]["label"] = "Renamed theorem"
        self.plan()
        self.assertTrue(self.preflight(self.payload)["ok"])
        a, b = [g["rows"] for g in self.payload["context_reviews"]]
        a[0], b[0] = b[0], a[0]
        with self.assertRaises(ContractError):
            self.preflight(self.payload)

    def test_explicit_exception_replaces_one_census_confirmation(self):
        number = self.ids["census:T", "coverage"]
        row = [number, "valid", "Synthetic new review", "T", ["local:reflexivity"], None]
        self.payload["census_matches"].append(row)
        with self.assertRaises(ContractError):
            self.preflight(self.payload)
        group = self.payload["context_reviews"][0]
        group["rows"] = [r for r in group["rows"] if r["id"] != number]
        self.assertTrue(self.preflight(self.payload)["ok"])
        expanded, _ = graph_delta.expand(review_transport.expand(self.payload, self.index), self.packet, self.index)
        current = next(m for m in expanded["matches"] if m["observed"] == "T")
        self.assertEqual(current["checks"], ["local:reflexivity"])
        self.assertEqual(current["reason"], "Synthetic new review")
        row[3] = "D"
        with self.assertRaises(ContractError):
            self.preflight(self.payload)

    def test_adverse_forced_and_nonindependent_items_are_never_carried(self):
        key, forced = ("T", "dependencies"), ("census:D", "coverage")
        rows = self.prior["source-1"]["candidate"]["checks"]
        next(r for r in rows if (r["item"], r["aspect"]) == key)["decision"] = "gap"
        self.plan(forced={forced})
        for target in (key, forced):
            self.assertNotIn(target, self.analysis["candidates"])
            self.assertNotIn(target, self.kept)
        self.after["inventory"]["result"]["session_id"] = self.prior["source-1"]["session"]
        self.plan()
        self.assertFalse(self.analysis["candidates"])
        self.assertFalse(self.kept)
        self.assertIsNone(self.packet)
