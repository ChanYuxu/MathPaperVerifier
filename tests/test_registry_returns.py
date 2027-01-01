"""Source return contract and fail-closed transport. Every worker fixture here is synthetic."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fixture_support import inventory, span, PAPER
from mathpaperverifier.components import registry_returns as repairs
from mathpaperverifier.components.registry_edits import pending_packet
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, load_json
from mathpaperverifier.core.pdf_anchors import check_pdf_anchors
from mathpaperverifier.core.policy import validate_inventory


class ReturnsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        (self.work / "paper.tex").write_text(PAPER)
        self.base = inventory()
        self.before = deepcopy(self.base)
        self.task = Task("inventory", "codex.exec", 2, role="inventory", options={"source_partition_count": 4})
        incoming = {"id": "p", "node": "T", "step": "s1", "claim": "Admissibility.",
                    "kind": "definition", "dependencies": ["D"], "source": span(2)}
        self.findings = [{"id": "context", "node": "T", "kind": "inventory", "step": "s1", "source": span(4),
                          "registry_edits": [{"operation": "register_premise", "premise": incoming, "step": "s1"}]},
                         {"id": "context2", "node": "T", "kind": "inventory", "source": span(3)},
                         {"id": "first", "node": "D", "kind": "inventory", "source": span(2)},
                         {"id": "second", "node": "D", "kind": "inventory", "source": span(2)}]
        self.packet = pending_packet({"review_attempt": "synthetic", "review_manifest": digest(self.findings),
                                     "candidate": self.base, "applied": [],
                                     "pending": [{"finding": f["id"], "reason": "Open"} for f in self.findings]},
                                    {"data": {"findings": self.findings}}, True)
        self.plans = repairs.assignments(self.packet, self.base, 4, [{"item": "task_scope", "decision": "gap"}])

    def test_retry_hint_revalidates_full_delta_without_adopting_it(self):
        from mathpaperverifier.core.contracts import write_json
        previous = self.work/"previous"
        previous.mkdir()
        view = self.work/"view"
        view.mkdir()
        (view/"paper.tex").write_text(PAPER)
        intake = {"view":"view", "source_view":{"paper.tex":{}}, "cross_reference_candidates":[],
                  "pdfs":[], "candidates":[]}
        ctx = Context(self.work,self.work,"fixture",
                      {"targets":[], "scope":"whole-paper", "proof_route_nodes":[], "required_nodes":[]},
                      {"intake":{"artifact":str(self.work),"result":{"data":intake}}},
                      lambda:False,lambda *args:None)
        evidence = {"candidate":self.base,"review_attempt":"a","review_manifest":"m",
                    "base_sha256":digest(self.base), "pending":[{"finding":"still-open"}]}
        write_json(previous/"registry-edit-preview.json",evidence)
        review = {"artifact":str(previous),"manifest_sha256":"fixture"}
        candidate = deepcopy(self.base)
        candidate["nodes"][0]["clauses"][0]["claim"] = "Reflexive equality."
        # Exercise the archived transport, without a worker or an acceptance.
        reply = {"outcome":"needs_revision","synthetic":False,"data":candidate}
        write_json(previous/"component-result.json",reply)
        repairs.offer_recovery(ctx,[review],evidence,locks={})
        path = self.work/"registry-retry-hint.json"
        hint = load_json(path)
        self.assertTrue(hint["proposal_only"] and hint["independent_review_required"])
        self.assertEqual(hint["unresolved"],["still-open"])
        self.assertEqual(hint["candidate_sha256"],digest(candidate))
        self.assertEqual(len(hint["delta"]["edits"]),1)
        self.assertEqual(self.base,self.before)
        for version,locks,record in [
            ({**evidence,"review_manifest":"changed"},{},reply),
            (evidence,{"D":{"source":span(3)}},reply),
            (evidence,{},dict(reply,outcome="blocked")),
            (evidence,{},dict(reply,synthetic=True)),
            (evidence,{},dict(reply,data=self.base)),
            (evidence,{},dict(reply,data={}))]:
            if path.exists():
                path.unlink()
            write_json(previous/"component-result.json",record)
            repairs.offer_recovery(ctx,[review],version,locks=locks)
            self.assertFalse(path.exists())

    def answer(self, plan):
        spec = {}
        repairs.request(self.work, spec, plan)
        payload = load_json(self.work / spec["patch_template"])
        for decision in payload["decisions"]:
            decision["reason"] = "The synthetic source is unambiguous here."
        if plan["scope_checks"]:
            payload["scope_note"] = "The source has two environments."
        if "D" in plan["owners"]:
            value = {**self.base["nodes"][0]["clauses"][0], "claim": "Admissibility means reflexive equality."}
            payload["updates"] = [{"node": "D", "field": "clauses", "key": "D:claim", "value": value}]
        if "T" in plan["owners"]:
            payload["introductions"] = [{"finding": "context", "premise": "p", "step": None}]
        return Result(payload, synthetic=True, session_id="synthetic-" + plan["owners"][0])

    def _builder(self, job):
        import runpy
        from mathpaperverifier.core.contracts import write_json
        preview = self.work / "frozen-preview.json"
        write_json(preview, {"candidate": self.base})
        spec = {"inventory_rework_basis": {"sha256": digest(self.base), "record_key": "candidate",
                                         "path": str(preview)}}
        repairs.request(self.work, spec, job)
        write_json(self.work / "request.json", spec)
        self.assertEqual([r["index"] for r in load_json(self.work / "repair-map.json")], [1, 2])
        return runpy.run_path(str(self.work / "mpv_patch.py"))["Patch"]

    def test_return_path_couples_contested_owners_and_context_cannot_create_a_cycle(self):
        from mathpaperverifier.core.policy import validate_inventory
        self.base["nodes"][0]["sources"] = [{"role":"context","span":span(3)}]
        self.assertEqual(repairs.groups(self.packet,self.base,4),[["D","T"]])
        self.assertEqual(next(repairs.cross_context(self.base,{"D","T"}))["consuming_node"],"T")
        self.packet["base_sha256"] = digest(self.base)
        job = repairs.assignment(self.packet,self.base,["D"])
        writer = self._builder(job)()
        writer.relate(1,"context_dependencies",add=["T"])
        self.assertEqual(writer.data["updates"][0]["value"],["T"])
        self.base["nodes"][0]["context_dependencies"] = ["T"]
        with self.assertRaisesRegex(ContractError,"D -> T -> D"):
            validate_inventory(self.base,self.work)

    def test_separate_author_composes_scoped_edits_and_binds_premises_once(self):
        job = repairs.assignment(self.packet, self.base, ["T"])
        author = self._builder(job)()
        author.decide(1,"The definition provides the required input.")
        author.decide(2,"Both readings use this input.")
        author.relate(1,"proof_dependencies",add=["B"])
        author.relate(2,"proof_dependencies",remove=["B"])
        author.premise(1,"new","The definition applies.",kind="definition",source=span(2),
                       dependencies=["D"],origin=None,at="s1")
        author.relate(1,"allowed_dependencies",key="local:reflexivity",add=["B"])
        author.relate(2,"allowed_dependencies",key="local:reflexivity",remove=["B"])
        author.change(2,"required_checks","local:reflexivity",claim="Use reflexivity.")
        for field,opts in (("proof_dependencies",{"add":["D"]}), ("statement_dependencies",{"add":["T"]}),
                           ("premises",{"key":"s1","add":["new"]}), ("premises",{"remove":["p"]}),
                           ("allowed_dependencies",{"key":"local:reflexivity","remove":["A"]})):
            with self.assertRaises(ValueError):
                author.relate(1,field,**opts)
        with self.assertRaises(ValueError):
            author.premise(1,"loop","Uses itself.",kind="definition",source=span(2),
                           dependencies=["D"],origin="s1",at="s1")
        after = repairs.apply_proposals(self.base,[(job,author.data)],self.work)
        target = after["nodes"][1]
        self.assertEqual(target["proof_dependencies"],["D"])
        self.assertEqual(target["proof_steps"][0]["premises"],["new"])
        self.assertEqual(after["premises"][-1]["source"],span(2))
        self.assertEqual(target["required_checks"][0]["claim"],"Use reflexivity.")
        self.assertEqual(target["required_checks"][0]["allowed_dependencies"],["D"])
        self.assertEqual(self.base, self.before)

    def test_add_links_to_a_source_located_risk_without_changing_any_original_check(self):
        from mathpaperverifier.components.repair_links import extend_risk
        node = self.base["nodes"][1]
        node["risks"] = [{"id":"risk","source":span(4),"checks":["local:reflexivity"],"kind":"model",
                          "claim":"Check the model."}]
        packet = {**self.packet, "base_sha256":digest(self.base)}
        job = repairs.assignment(packet, self.base, ["T"])
        patch = self._builder(job)()
        patch.decide(1,"Add a same-inference model bridge.")
        patch.decide(2,"The main statement is unchanged.")
        patch.local(1, "model", "Admissibility on this model.", allowed=["D"], kind="model_bridge")
        patch.extend_risk(1,"risk",["model"])
        result = repairs.apply_proposals(self.base, [(job,patch.data)], self.work)
        self.assertEqual(result["nodes"][1]["risks"][0]["checks"], ["local:reflexivity","model"])
        self.assertEqual(node["risks"][0]["checks"], ["local:reflexivity"])
        findings = {r["id"]:r for r in self.findings}
        for key,ids in [("context",["local:reflexivity"]), ("context",["foreign"]), ("context",[]),
                        ("context",["x","x"]), ("context2",["model"]), ("first",["model"])]:
            with self.assertRaises(ContractError):
                extend_risk(result["nodes"][1],"risk",{"finding":key,"add":ids},findings,self.work)
        with self.assertRaises(ValueError):
            patch.local(2,"bad","There is no step here.",allowed=[])

    def test_extended_coverage_needs_exact_new_frozen_occurrence_and_role(self):
        from mathpaperverifier.core.source import tex_references,verify_references
        from mathpaperverifier.components.repair_links import require_coverage
        extra = r"Use \ref{def:D} and then specialize."
        (self.work/"paper.tex").write_text(PAPER+extra+"\n")
        self.base["nodes"][0]["tex_label"] = "def:D"
        site, = tex_references(self.work)
        self.packet["base_sha256"] = digest(self.base)
        plan = repairs.assignment(self.packet,self.base,["T"],view=self.work)
        maker = self._builder(plan)
        def patcher():
            b = maker()
            for i in (1,2):b.decide(i,"The enlarged proof includes the original command.")
            b.set(1,"proof_source",dict(span(4),end_line=5,excerpt=span(4)["excerpt"]+"\n"+extra))
            return b
        b = patcher()
        def merge(data):
            return repairs.apply_proposals(self.base,[(plan,data)],self.work)
        with self.assertRaisesRegex(ContractError,site["id"]):
            require_coverage(merge(b.data),self.work,[site])
        b.reference(1,site["id"],"proof","The definition is specialized at this step.",target="D")
        changed = merge(b.data)
        self.assertEqual(changed["references"][0]["source"],site["source"])
        self.assertEqual(len(verify_references(changed,self.work,[site])),1)
        self.assertFalse(self.base["references"])
        for edits in ({"node":"D"},{"key":"ref:absent"},{"value":{"source":span(3)}}):
            bad = deepcopy(b.data)
            bad["updates"][-1].update(edits)
            with self.assertRaises(ContractError): merge(bad)
        bad = deepcopy(b.data)
        bad["updates"] = bad["updates"][1:]
        with self.assertRaisesRegex(ContractError,"newly encompassed"): merge(bad)
        bad = deepcopy(b.data)
        bad["updates"][0]["value"]["excerpt"] = span(4)["excerpt"]+"\nUse \\ref"
        with self.assertRaises(ContractError): merge(bad)
        bad = deepcopy(b.data)
        bad["updates"][-1]["value"]["resolved_node"]="T"
        with self.assertRaises(ContractError): verify_references(merge(bad),self.work,[site])

    def test_widening_a_background_attribution_requires_the_exact_use_and_retains_the_proof_check(self):
        from mathpaperverifier.components.repair_links import rebind_citations
        use = dict(node="T", role="background", id="u", step="s1", source=span(4), external="b",
                   premises=[], context=[], result="Earlier question.", transition="direct")
        base = dict(self.base, citation_uses=[use],
                    references=[dict(node="T",role="background",command="cite",use="u",source=span(4))])
        choice = dict(finding="reported",role="background",step=None,direction="Historical credit",
                      reason="This attribution covers both cases.",transition="direct",premises=[],context=[])
        def edit(current=base, *, key="u", **changes):
            candidate=deepcopy(current)
            issues={"reported":{"node":"T","use":key,"step":"s1"}}
            rebind_citations(current,candidate,[("T","u",dict(choice,**changes),issues)],self.work)
            return candidate
        repaired=edit()
        self.assertEqual(repaired["citation_uses"][0],dict(use,step=None,direction="Historical credit"))
        self.assertEqual(repaired["nodes"],base["nodes"])
        self.assertEqual(repaired["references"][0]["source"],span(4))
        bridge=deepcopy(base)
        for row in bridge["nodes"][1]["required_checks"]:
            if row.get("step")=="s1":
                row["kind"]="model_bridge"
        self.assertEqual(edit(bridge)["nodes"],bridge["nodes"])
        active=deepcopy(bridge)
        active["citation_uses"][0]["role"]=active["references"][0]["role"]="proof"
        with self.assertRaisesRegex(ContractError,"dedicated local Lean check"):
            edit(active)
        changed=deepcopy(bridge)
        changed["nodes"][1]["required_checks"]=[]
        with self.assertRaisesRegex(ContractError,"all of its local Lean checks"):
            rebind_citations(bridge,changed,[("T","u",choice,{"reported":{"node":"T","use":"u"}})],self.work)
        for changes in ({"key":"another"},{"retire":["x"]},{"step":"s1"},{"premises":["p"]},
                        {"context":["D"]},{"result":"A different fact."},{"direction":""}):
            with self.assertRaises(ContractError):
                edit(**changes)
        with self.assertRaises(ContractError):
            edit(repaired)
        unchecked=deepcopy(base)
        unchecked["nodes"][1]["required_checks"]=[]
        with self.assertRaises(ContractError):
            edit(unchecked)

    def test_sibling_offsets_resolved_before_whole_registry_reference_scan(self):
        from mathpaperverifier.core.source import tex_references,verify_references
        extra = r"Apply \ref{def:D}."
        (self.work/"paper.tex").write_text(PAPER+extra+"\n")
        self.base["nodes"][0]["tex_label"] = "def:D"
        self.packet["base_sha256"] = digest(self.base)
        site, = tex_references(self.work)
        definition = repairs.assignment(self.packet,self.base,["D"],view=self.work)
        theorem = repairs.assignment(self.packet,self.base,["T"],view=self.work)
        d, t = self._builder(definition)(), self._builder(theorem)()
        for writer in (d,t):
            for i in (1,2):
                writer.decide(i,"Bind to the exact source.")
        d.set(1,"source",dict(span(2),offsets=dict(start=5,end=12)))
        t.set(1,"proof_source",dict(span(4),end_line=5,excerpt=span(4)["excerpt"]+"\n"+extra))
        t.reference(1,site["id"],"proof","Apply the definition.",target="D")
        patches = [(definition,d.data),(theorem,t.data)]
        original = deepcopy(patches)
        for order in (patches,list(reversed(patches))):
            corrections = []
            candidate = repairs.apply_proposals(self.base,order,self.work,corrections=corrections)
            fix, = corrections
            self.assertEqual(fix["method"],"exact-unique-excerpt")
            self.assertEqual(fix["excerpt_sha256"],fix["submitted_excerpt_sha256"])
            self.assertEqual(fix["after"]["offsets"]["start"],0)
            self.assertEqual(len(verify_references(candidate,self.work,[site])),1)
            self.assertEqual(original,patches)
        stale = deepcopy(patches)
        stale[0][1]["updates"][0]["value"]["excerpt"] = "absent in the actual source"
        with self.assertRaises(ContractError):
            repairs.apply_proposals(self.base,stale,self.work)

    def test_shared_attribution_requires_current_occurrence_and_separate_review(self):
        from mathpaperverifier.core.source import tex_references, verify_references
        extra = r"Compare \cite{Book}."
        (self.work/"paper.tex").write_text(PAPER+extra+"\n")
        site, = tex_references(self.work)
        self.base["references"]=[dict(node="D",command="cite",target="Book",source=site["source"],
                                      role="background",resolved_node=None,use="u",reason="Earlier terminology.")]
        self.base["citation_uses"]=[dict(node="D",role="background",id="u",step=None,external="b",
                source=site["source"],bibliographic_source="Book",premises=[],result="Names this convention.",
                context=[],transition="direct",direction="Attribution only.")]
        self.base["external_results"]=[dict(id="b",bibliographic_key="Book",title="Book",url="https://example.org",
                   version="1",locator="p. 1",statement="Terminology",source=None,correction=None)]
        proof = dict(span(4),end_line=5,excerpt=span(4)["excerpt"]+"\n"+extra)
        self.packet["pending"][0]["finding"]["source"] = proof
        self.packet["base_sha256"]=digest(self.base)
        plan = repairs.assignment(self.packet,self.base,["T"],view=self.work)
        offered, = plan["shared_attributions"]
        self.assertEqual((offered["original_use"],offered["occurrence"]),("u",site["id"]))
        b = self._builder(plan)()
        for i in (1,2):
            b.decide(i,"Preserve the enclosing argument and its explicit credit.")
        b.set(1,"proof_source",proof)
        with self.assertRaises(ValueError):
            b.background(2,site["id"],"u","Whole statement.",direction="Credit.")
        b.background(1,site["id"],"u","The proof credits the terminology.",direction="Credit only.")
        def merge(out):
            return repairs.apply_proposals(self.base,[(plan,out)],self.work)
        changed = merge(b.data)
        self.assertEqual(changed["citation_uses"][:1],self.base["citation_uses"])
        original, new = changed["citation_uses"]
        self.assertNotEqual(new["id"],original["id"])
        self.assertEqual(new["node"],"T")
        self.assertEqual(new["source"],original["source"])
        self.assertEqual(new["external"],original["external"])
        self.assertEqual(changed["references"][1]["use"],new["id"])
        self.assertEqual(len(verify_references(changed,self.work,[site])),2)
        self.assertEqual(len(self.base["references"]),1)
        for kwargs in (dict(original_use="absent"),dict(finding="context2"),dict(direction=""),
                       dict(role="proof"),dict(premises=["other"]),dict(source=span(1))):
            bad = deepcopy(b.data)
            bad["updates"][-1]["value"].update(kwargs)
            with self.assertRaises(ContractError):
                merge(bad)
        bad = deepcopy(b.data)
        bad["updates"].pop(0)
        with self.assertRaises(ContractError):
            merge(bad)
        for field,value in (("context",["prior"]),("role","proof"),("premises",["prior"]),("transition","unresolved")):
            dirty = deepcopy(self.base)
            dirty["citation_uses"][0][field] = value
            self.assertNotIn("shared_attributions",repairs.assignment(self.packet,dirty,["T"],view=self.work))

    def test_citation_edit_cannot_erase_the_inference_or_change_the_source(self):
        from mathpaperverifier.core.source import tex_references,verify_references
        line = r"An attribution to \cite{Book}."
        (self.work/"paper.tex").write_text(PAPER+line+"\n")
        site, = tex_references(self.work)
        self.base["nodes"][1]["proof_source"] = dict(span(4), end_line=5,excerpt=span(4)["excerpt"]+"\n"+line)
        self.base["references"]=[dict(node="T", command="cite", target="Book",source=site["source"],use="u",
                                    resolved_node=None,role="proof",reason="An input at the stated step.")]
        self.base["citation_uses"]=[dict(node="T", role="proof", id="u",step="s1", source=site["source"],
            bibliographic_source="Book", external="b", premises=[], result="The prior lemma.",
            direction="Earlier evidence", context=[],transition="direct")]
        self.packet["base_sha256"]=digest(self.base)
        plan = repairs.assignment(self.packet,self.base,["T"],view=self.work)
        b = self._builder(plan)()
        for i in (1,2):b.decide(i,"A prior source credits the fact. The proof derives it here.")
        b.citation_role(1,"u","background","A direct local proof supplies this fact.",direction="Credits the lemma.")
        def merge(data):
            return repairs.apply_proposals(self.base,[(plan,data)],self.work)
        changed=merge(b.data)
        self.assertEqual(changed["citation_uses"][0]["role"],"background")
        self.assertEqual(changed["references"][0]["role"],"background")
        self.assertEqual(changed["references"][0]["source"],site["source"])
        self.assertEqual(changed["citation_uses"][0]["external"],"b")
        self.assertIsNone(changed["citation_uses"][0]["step"])
        self.assertEqual(self.base["citation_uses"][0]["role"],"proof")
        self.assertTrue(verify_references({**changed,"external_results":[dict(id="b",bibliographic_key="Book")]},
                                          self.work,[site]))
        for edits in ({"source":span(3)},{"step":"s1"},{"reason":""},{"context":["d"]},
                      {"finding":"context2"},{"premises":["p"]},{"role":"proof"}):
            bad=deepcopy(b.data)
            bad["updates"][0]["value"].update(edits)
            with self.assertRaises(ContractError):merge(bad)
        check = self.base["nodes"][1]["required_checks"][0]
        b.set(1,"required_checks",{**check,"kind":"construction"},key=check["id"])
        with self.assertRaisesRegex(ContractError,"dedicated local Lean check"):
            merge(b.data)

    def test_citation_upgrade_requires_the_exact_printed_premise_and_individual_use(self):
        from mathpaperverifier.core.source import tex_references,verify_references
        (self.work/"paper.tex").write_text(PAPER+"See \\cite{Book}.\n")
        site, = tex_references(self.work)
        node = self.base["nodes"][1]
        node["proof_source"] = dict(span(4),end_line=5,excerpt=span(4)["excerpt"]+"\nSee \\cite{Book}.")
        self.base["references"] = [dict(node="T",command="cite",target="Book",source=site["source"],use="b1",
                                          resolved_node=None,role="background",reason="Earlier treatment.")]
        self.base["external_results"] = [dict(id="book", bibliographic_key="Book",title="Synthetic book",
            version="1", url="https://example.org/book", locator="Page 1", statement="An equality.",
            source=site["source"],correction=None)]
        self.base["citation_uses"]=[dict(node="T",role="background",id="b1",step=None,source=site["source"],
            bibliographic_source="Book",external="book",premises=[],result="The earlier equality.",
            direction="Original source",context=[],transition="direct")]
        p = dict(node="T",id="input",claim="External property",source=site["source"],
                 kind="external",step=None,dependencies=[])
        def fixture():
            self.packet["base_sha256"]=digest(self.base)
            plan = repairs.assignment(self.packet,self.base,["T"],view=self.work)
            maker = self._builder(plan)()
            for i in (1,2):maker.decide(i,"The assigned step actually consumes this source.")
            return maker,plan
        b, plan = fixture()
        b.set(1,"premises",p,key="input")
        b.change(1,"proof_steps","s1",premises=["input"])
        b.citation_role(1,"b1","proof","Use the earlier equality.",direction="Apply the equality to the target.",
                        step="s1", premises=["input"], result="Exact identity.",locator="Lemma 2 on page 1",
                        correction="Reversed the printed direction before applying.")
        def merge(data):
            return repairs.apply_proposals(self.base,[(plan,data)],self.work)
        revised = merge(b.data)
        self.assertEqual(revised["citation_uses"][0]["role"],"proof")
        self.assertEqual(revised["external_results"][0]["locator"],"Lemma 2 on page 1")
        self.assertTrue(verify_references(revised,self.work,[site]))
        for key,value in (("source",span(3)),("dependencies",["T"]),("step","s1"),("kind","definition")):
            bad = deepcopy(b.data)
            bad["updates"][0]["value"][key]=value
            with self.assertRaises(ContractError):merge(bad)
        bad=deepcopy(b.data)
        bad["updates"].pop()
        with self.assertRaisesRegex(ContractError,"external premise"):merge(bad)
        self.base["citation_uses"].append(dict(self.base["citation_uses"][0],id="b2"))
        b2,plan=fixture()
        b2.data["updates"]=deepcopy(b.data["updates"])
        with self.assertRaisesRegex(ContractError,"shared external"):merge(b2.data)
        self.base = revised
        b,plan = fixture()
        b.citation_role(1,"b1","background","Derive this independently.",direction="Attribution only.",
                        retire=["input"])
        with self.assertRaisesRegex(ContractError,"still consumed"):merge(b.data)
        b.change(1,"proof_steps","s1",premises=[])
        restored=merge(b.data)
        self.assertEqual(restored["premises"],[])
        self.assertEqual(self.base["premises"],[p])
        bad=deepcopy(b.data)
        bad["updates"][0]["value"]["retire"]=["foreign"]
        with self.assertRaisesRegex(ContractError,"Retire only"):merge(bad)

    def test_scoped_exclusion_retains_conditions_and_requires_each_reason(self):
        from mathpaperverifier.core.source import passage_identity
        self.base["excluded"] = [{"source": span(3), "reason":"Unrelated prose."}]
        focused = {**span(3), "excerpt":"Every natural number is admissible."}
        self.base["nodes"][1]["source"] = focused
        self.findings[1]["source"] = focused
        packet = pending_packet({"review_attempt": "test", "review_manifest": digest(self.findings),
            "candidate": self.base, "applied": [], "pending": [{"finding": f["id"], "reason": "Missing"}
              for f in self.findings]}, {"data": {"findings": self.findings}}, True)
        job = repairs.assignment(packet,self.base,["T"],view=self.work)
        self.assertEqual(list(job["exclusions"]), ["context2"])
        builder = self._builder(job)()
        with self.assertRaises(ValueError):
            builder.carve(1,"1",["A","B"])
        with self.assertRaises(ValueError):
            builder.carve(2,"1",["A"])
        builder.carve(2,"1",["Opening tag.", "Closing tag."])
        with self.assertRaises(ValueError):
            builder.carve(2,"1",["A","B"])
        builder.decide(1,"The hypothesis must precede its use.")
        builder.decide(2,"Carve only the statement.")
        candidate = repairs.apply_proposals(self.base, [(job,builder.data)], self.work)
        self.assertEqual([p["source"]["excerpt"] for p in candidate["excluded"]],
                         [r"\begin{theorem}",r"\end{theorem}"])
        for part in candidate["excluded"]:
            passage_identity(part["source"],self.work)
        self.assertEqual(len(self.base["excluded"]),1)
        for update in ({"field":"source","key": None,"node":"T","value":span(4)},
                       deepcopy(builder.data["updates"][0])):
            bad = deepcopy(builder.data)
            bad["updates"].append(update)
            with self.assertRaises(ContractError):
                repairs.apply_proposals(self.base,[(job,bad)],self.work)
        bad = deepcopy(builder.data)
        bad["updates"][0]["value"]["reasons"] = ["A","  "]
        with self.assertRaisesRegex(ContractError, "Explain every"):
            repairs.apply_proposals(self.base,[(job,bad)],self.work)
        bad["updates"][0]["value"]["finding"] = "context"
        with self.assertRaisesRegex(ContractError, "exact assigned statement"):
            repairs.apply_proposals(self.base,[(job,bad)],self.work)
        self.base["excluded"][0]["source"] = focused
        self.assertNotIn("exclusions", repairs.assignment(packet,self.base,["T"],view=self.work))

    def test_builder_only_proposes_explicit_changes_and_runs_bound_preflight(self):
        joined = []
        for job in self.plans:
            proposal = self._builder(job)()
            self.assertEqual(proposal.node(1)["id"], job["owners"][0])
            proposal.node(1)["id"] = "mutated"
            self.assertEqual(proposal.node(1)["id"], job["owners"][0])
            if "D" in job["owners"]:
                proposal.change(1, "clauses", "D:claim", claim="Admissibility means reflexive equality.")
                proposal.change(2, "clauses", "D:claim", claim="Admissibility means reflexive equality.")
            else:
                proposal.origin(1, "p", None)
            with self.assertRaises(ValueError):
                proposal.save()
            for i in (1,2):
                proposal.decide(i, "The synthetic source is unambiguous here.")
            with patch("subprocess.run") as run:
                payload = load_json(self.work / proposal.save(
                    scope_note="The source has two environments." if job["scope_checks"] else None))
            run.assert_called_once_with([*proposal.request["patch_preflight"], "patch.json"],
                                        cwd=self.work.resolve(), check=True)
            self.assertEqual(payload, self.answer(job).data)
            joined.append((job, payload))
        candidate = repairs.apply_proposals(self.base, joined, self.work)
        validate_inventory(candidate, self.work)
        self.assertIsNone(candidate["premises"][0]["step"])
        self.assertEqual(self.base, self.before)

    def test_patch_helper_rejects_stale_basis_foreign_and_unavailable_edits(self):
        builder = self._builder(self.plans[0])
        p = builder()
        for fn in (lambda: p.find(0), lambda: p.decide(1, "x", apply=True), lambda: p.origin(1, "p", None),
                   lambda: p.set(1, "id", "T"), lambda: p.change(1,"clauses","D:claim", id="T:claim")):
            with self.assertRaises(ValueError):
                fn()
        p.decide(1, "x")
        with self.assertRaises(ValueError):
            p.decide(1, "y")
        (self.work / "frozen-preview.json").write_text('{"candidate": {}}')
        with self.assertRaisesRegex(ValueError, "Stale source"):
            builder()

    def test_complete_join_and_introduction_are_only_candidates(self):
        self.assertEqual([p["owners"] for p in self.plans], [["D"], ["T"]])
        candidate = repairs.combine(self.base, [(p, self.answer(p)) for p in self.plans], self.work)
        validate_inventory(candidate, self.work)
        self.assertEqual(self.base, self.before)
        self.assertIsNone(candidate["premises"][0]["step"])
        self.assertEqual(candidate["nodes"][1]["proof_steps"][0]["premises"], ["p"])
        self.assertEqual(candidate["nodes"][0]["clauses"][0]["claim"], "Admissibility means reflexive equality.")
        self.assertEqual(len([p for p in self.plans if p["scope_checks"]]), 1)

    def test_stale_duplicate_foreign_incomplete_and_same_step_rejected(self):
        for change in (lambda p: p.update(assignment_sha256="wrong"),
                       lambda p: p["decisions"].pop(),
                       lambda p: p["decisions"].append(p["decisions"][0]),
                       lambda p: p.update(scope_note=" "),
                       lambda p: p["introductions"][0].update(step="s1"),
                       lambda p: p["introductions"][0].update(premise="unproposed"),
                       lambda p: p["updates"].append({"node": "D", "field": "source", "key": None, "value": span(2)})):
            plan = self.plans[-1]
            answer = self.answer(plan)
            change(answer.data)
            with self.assertRaises(ContractError):
                repairs.combine(self.base, [(plan, answer)], self.work)
        job = self.plans[0]
        out = self.answer(job)
        out.data["updates"] *= 2
        with self.assertRaises(ContractError):
            repairs.combine(self.base, [(job, out)], self.work)
        with self.assertRaises(ContractError):
            repairs.combine(self.base, [(job, self.answer(job))] * 2, self.work)
        self.assertEqual(self.base, self.before)

    def test_grouping_binds_conflicts_and_common_passages(self):
        self.assertEqual(repairs.groups(self.packet, self.base, 1), [["D", "T"]])
        self.packet["pending"][1]["conflicts"] = [{"record": ["edge"], "findings": ["context2", "first"]}]
        self.assertEqual(repairs.groups(self.packet, self.base, 3), [["D", "T"]])
        del self.packet["pending"][1]["conflicts"]
        self.packet["pending"][1]["finding"]["source"] = span(2)
        self.assertEqual(repairs.groups(self.packet, self.base, 3), [["D", "T"]])
        self.packet["pending"][0]["finding"]["node"] = "not-yet-registered"
        self.assertEqual(repairs.groups(self.packet, self.base, 3), [])

    def test_synthetic_sessions_cannot_enter_native_merge(self):
        ctx = Context(self.work, self.work, "test", {}, {}, lambda: False, lambda *_: None)
        def fixture(task, child, local_edit):
            from mathpaperverifier.core.contracts import write_json
            write_json(child.work / "source-repairs.json", local_edit[1])
            return Result({}, synthetic=True, session_id="synthetic-" + child.work.name)
        with patch.object(repairs, "prepare", return_value=(self.base, self.plans, {})):
            with self.assertRaisesRegex(ContractError, "Synthetic returns"):
                repairs.execute(self.task, ctx, fixture)

    def test_candidate_change_invalidates_assignment(self):
        job = self.plans[0]
        answer = self.answer(job)
        self.base["nodes"][0]["label"] = "Definition 2"
        with self.assertRaisesRegex(ContractError, "assignment changed"):
            repairs.combine(self.base, [(job, answer)], self.work)

    def test_local_author_request_reaches_transport_without_launching(self):
        from mathpaperverifier.components import codex
        from mathpaperverifier.project import normalized_request
        cfg = normalized_request({"title": "Synthetic proposal", "source_root": str(self.work),
                                  "entrypoint": "paper.tex", "fresh_manuscript": True,
                                  "lean_project": str(self.work), "workers": 7})
        cfg["rework"] = [{"target": "inventory"}]
        intake = {"artifact": str(self.work), "manifest": {"sha256": digest(PAPER)},
                  "result": {"data": {"view": ".", "source_view": ["paper.tex"],
                                      "cross_reference_candidates": [], "candidates": [], "pdfs": []}}}
        ctx = Context(self.work, self.work, "synthetic", cfg, {"intake": intake}, lambda: False, lambda *_: None)
        job = self.plans[0]
        basis = {"sha256": digest(self.base), "path": "synthetic-archive", "record_key": "candidate"}
        with patch.object(codex, "execute", side_effect=InterruptedError("Stop before transport")):
            with self.assertRaisesRegex(InterruptedError, "Stop before transport"):
                codex.CodexExec({"executable": "disabled"})._execute_single(self.task, ctx, local_edit=(basis, job))
        spec = load_json(self.work / "request.json")
        self.assertEqual(spec["inventory_rework_basis"], basis)
        self.assertEqual(load_json(self.work / spec["local_repairs"]), job)
        self.assertEqual(load_json(self.work / "candidate-schema.json"), repairs.schema(job))
        self.assertEqual(spec["previous_attempts"], [])
        self.assertTrue(spec["fresh_manuscript"])
        self.assertNotIn("source_preflight", spec)
        self.assertIn("earlier runs", spec["instructions"])

    def test_same_page_context_rejects_ambiguous_or_broken_flow(self):
        self.work.joinpath("p.pdf").write_bytes(b"synthetic-pdf")
        pages = self.work / "p.pdf.pages"
        pages.mkdir()
        intro = "Consider a distinct family of polynomial maps."
        end = "Consequently the following additional result now holds."
        for sep, page2, expected in [("", "", "verified"), (r"\newpage", "", "unresolved"),
                                    (r"\unrecognized", "", "unresolved"), ("", end, "unresolved"),
                                    ("", "move", "unresolved"), ("", "reverse", "unresolved")]:
            text = intro + "\n" + r"\[a=b\]"
            (self.work / "paper.tex").write_text(text + "\n" + sep + "\n" + end)
            first = intro + " a=b " + ("" if page2 == "move" else end)
            (pages / "0001.txt").write_text(first if page2 != "reverse" else end + " " + intro + " a=b")
            (pages / "0002.txt").write_text(end if page2 == "move" else page2)
            node = self.base["nodes"][0]
            node["source"] = {"file": "paper.tex", "start_line": 1, "end_line": 2, "excerpt": text}
            result = check_pdf_anchors({"nodes": [node]}, self.work, [{"source": "p.pdf", "pages": 2}])
            row = result["bindings"]["D"]["statement"]
            self.assertEqual(row["status"], expected)
            if expected == "verified":
                self.assertEqual(row["method"], "same-page-adjacent-prose")
                self.assertEqual(row["start_page"], row["end_page"])
                self.assertIsNone(row["anchors"]["end"])
