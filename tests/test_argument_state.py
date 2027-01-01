"""Synthetic state transitions. Never request a mathematical verdict."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import test_argument_review
from mathpaperverifier.components import argument_state as facts, review_state as state, reading_tables
from mathpaperverifier.components.graph_author import Review
from mathpaperverifier.components.source_author import Registry
from mathpaperverifier.components.graph_evidence import ReviewEvidence
from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.core.files import tree_manifest, file_binding


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        f = test_argument_review.ArgumentReviewTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.root, self.inputs = f.work/"published", f.inputs
        data = f.run_wire(f.payload)[0]
        for node in self.inputs["inventory"]["result"]["data"]["nodes"]:
            for check in node["required_checks"]:
                check.setdefault("allowed_dependencies",[])
                check.setdefault("step",None)
        self.outcomes = {"scope":{"session":"synthetic", "candidate":data}}
        self.saved = state.publish(self.root,"a",self.inputs,self.outcomes)
        self.receipt = self.seal()

    def seal(self):
        manifest=tree_manifest(self.root)
        return ({"id":"a"},self.root,dict(files=manifest,sha256=digest(manifest)),self.outcomes)

    def test_rehydrate_positive_only_exact_witness(self):
        ev = state.Snapshot(self.inputs)
        self.assertEqual(state.load(self.receipt,self.inputs,ev),self.saved)
        cold=ReviewEvidence(self.inputs)
        for key,match,check,_ in state.observations(self.outcomes):
            for prefix in (True,False):
                self.assertEqual(ev.binding(key,match,census_prefix=prefix),
                                 cold.binding(key,match,census_prefix=prefix))
            if match:
                changed=dict(match,reason=match["reason"]+" modified")
                ev.binding(key,changed)
                self.assertNotIn((key,digest(changed)),ev.hits)
        self.assertTrue(ev.hits)
        with self.assertRaises(ContractError):
            state.publish(self.root,"b",self.inputs,self.outcomes,snapshot=ev)

    def test_unsealed_projection_can_compare_but_never_import_or_publish(self):
        projection=deepcopy(self.inputs)
        del projection["inventory"]["manifest"]
        ev=state.Snapshot(projection)
        self.assertIsNone(ev.stamp)
        with self.assertRaises(ContractError):
            state.load(self.receipt,projection,ev)
        with self.assertRaises(ContractError):
            state.publish(self.root,"b",projection,self.outcomes,snapshot=ev)
        self.assertFalse(ev.hits)

    def test_reject_change_to_seal_or_authority(self):
        for field in ("session","witness","attempt","source"):
            attempt,root,manifest,answers=deepcopy(self.receipt)
            inputs=deepcopy(self.inputs)
            if field=="session":
                answers["scope"]["session"]="different"
            if field=="attempt":
                attempt["id"]="b"
            if field=="source":
                inputs["inventory"]["manifest"]["sha256"]="other"
            if field=="witness":
                answers["scope"]["candidate"]["matches"][0]["reason"]="different"
            ev=state.Snapshot(inputs)
            with self.subTest(field=field), self.assertRaises(ContractError):
                state.load((attempt,root,manifest,answers),inputs,ev)
            self.assertFalse(ev._published)
        with (self.root/state.FILE).open("a") as f:
            f.write(" ")
        with self.assertRaises(ContractError):
            state.load(self.receipt,self.inputs,state.Snapshot(self.inputs))

    def test_objection_never_supplies_basis_and_legacy_is_cold(self):
        self.outcomes["scope"]["candidate"]["checks"][0]["decision"]="gap"
        saved=state.publish(self.root,"a",self.inputs,self.outcomes)
        self.assertNotIn("basis",saved["records"][0][1])
        ev=state.Snapshot(self.inputs)
        state.load(self.seal(),self.inputs,ev)
        self.assertFalse(any(key==tuple(saved["records"][0][0]) for key,_ in ev._published))
        a,r,m,o=self.seal()
        self.assertIsNone(state.load((a,r,{"files":{}},o),self.inputs,state.Snapshot(self.inputs)))
        saved["records"][0][1]["basis"]=["a"*64]*2
        saved.pop("sha256")
        write_json(self.root/state.FILE,dict(saved,sha256=digest(saved)))
        with self.assertRaises(ContractError):
            state.load(self.seal(),self.inputs,state.Snapshot(self.inputs))

    def test_distinct_positions_correct_after_indexing(self):
        ev=state.Snapshot(self.inputs)
        (ev.view/"new.tex").write_bytes("α\r\nxx".encode())
        s=dict(file="new.tex",start_line=2,end_line=2,excerpt="x")
        with self.assertRaises(ContractError):
            ev.exact_passage(s)
        for n in (0,1):
            at=dict(s,offsets={"start":n,"end":n+1})
            self.assertEqual(ev.exact_passage(at),ReviewEvidence(self.inputs).exact_passage(at))


class ChangesTest(unittest.TestCase):
    def test_inference_paths_and_revision_queries(self):
        a=dict(nodes=[dict(id="A",proof_steps=[dict(id="p",claim="old",premises=[])]),
                      dict(id="B",proof_steps=[dict(id="q",premises=["P"])]),dict(id="C")],
               premises=[dict(id="P",node="B",dependencies=[],
                              supporting_sources=[dict(producer=dict(node="A",step="p"))])])
        b=deepcopy(a)
        b["nodes"][0]["proof_steps"][0].update(claim="new",field=None)
        b["nodes"].pop()
        with TemporaryDirectory() as tmp:
            r=Registry.__new__(Registry)
            r.root=Path(tmp)
            path=r.root/"source-arguments.json"
            write_json(path,dict(inventory_sha256=digest(b)))
            ref=facts.publish_changes(r.root,a,b)
            report=dict(ok=True,argument_index=dict(sha256=file_binding(path)["sha256"],
                        inventory_sha256=digest(b),argument_changes=ref))
            self.assertEqual(r.changes(report,"B")["paths"][-1],
                       [["A","step","p"],["B","premise","P"],["B","step","q"]])
            self.assertTrue(r.changes(report,"C")["removed"])
            d=r.amendments(report,"A","step","p")
            self.assertEqual(d[0]["fields"],[dict(path=["claim"],before="old",after="new"),
                                               dict(path=["field"],after=None)])
            d.clear()
            self.assertEqual(len(r.amendments(report,"A")),1)
            (r.root/ref["file"]).write_text("{}")
            with self.assertRaises(ValueError):
                r.changes(report)

    def test_shared_causes_and_old_edges(self):
        a=dict(nodes=[dict(id="A"),dict(id="B",statement_dependencies=["A"]),
                      dict(id="C",statement_dependencies=["B"])])
        b=deepcopy(a)
        b["nodes"][1].pop("statement_dependencies")
        b["nodes"].pop(0)
        old,new=map(facts.facts,(a,b))
        delta=facts.diff(old,new)
        self.assertIn(("B","statement",""),delta["edited"])
        self.assertIn([("C","statement",""),("B","statement","")],delta["follow"])
        self.assertEqual(facts.decode(facts.encode(old)),old)
        with self.assertRaises(ContractError):
            facts.decode(facts.encode(old)*2)

    def test_revisit_separates_objections_and_alternatives(self):
        with TemporaryDirectory() as tmp:
            r=Review.__new__(Review)
            r.root=Path(tmp)
            r.request={"graph_context_changes":"changes.json"}
            r.rows={1:{},2:{},3:{},4:{}}
            write_json(r.root/"changes.json",dict(groups=[dict(group=7,items=[
                dict(id=1),dict(id=2,owner_review=True),dict(id=3,reopened_roles=["R"],alternative=True)])]))
            lines=[dict(cards=[[2,3]]),dict(questions=[[i] for i in r.rows]),
                   dict(earlier_group=7,items=[[1],[2],[3]])]
            (r.root/"argument-book.jsonl").write_text("\n".join(map(json.dumps,lines)))
            plan=r.revisit()
            self.assertEqual([row["requires"] for row in plan],
                             [[],["owner_review"],["reopened_roles","alternative"],[]])
            self.assertIsNone(plan[-1]["prior_line"])
            self.assertEqual(plan[0]["prior_line"],3)
            with self.assertRaises(ValueError):
                r.revisit(1,2)

    def test_lossless_reading_and_literal_collision(self):
        name="a-long-technical-name-that-occurs-many-times"
        rows=[{},dict(inputs=[name]*30,claim="literal text")]
        compact=reading_tables.compact(rows,[])
        self.assertTrue(compact[0]["names"])
        self.assertEqual(reading_tables.restore(compact,[]),rows[1:])
        rows.append(dict(inputs=["~1"]))
        self.assertEqual(reading_tables.compact(rows,[]),rows)
