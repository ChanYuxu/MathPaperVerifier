from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from mathpaperverifier.components import section_statements as sections
from mathpaperverifier.components.graph_review import paced_graph
from mathpaperverifier.components.registry_edits import repair_sites
from mathpaperverifier.core.contracts import ContractError, Context, Result, Task, load_json, write_json
from mathpaperverifier.core.files import file_binding, tree_manifest
from mathpaperverifier.core.spine import statement_spine, proof_placement, layout_rows
from mathpaperverifier.core.store import Store
from mathpaperverifier.pipeline.controller import select
from mathpaperverifier.runtime.capacity import connection_stats
from mathpaperverifier.workflow import early_statement_tasks


def node(key, kind, section, statement=(), proof=()):
    return dict(id=key, kind=kind, section=section, statement_dependencies=list(statement),
                proof_section=None, proof_dependencies=list(proof), context_dependencies=[])


class StatementSpine(unittest.TestCase):
    def setUp(self):
        self.inventory = {"sections": [{"id": k, "ordinal": i} for i, k in enumerate("abc", 1)],
                          "nodes": [node("M", "theorem", "a", ("D",), ("L",)),
                                    node("D", "definition", "a", ("h",)),
                                    node("h", "construction", "a"),
                                    node("L", "lemma", "b", (), ("P",)),
                                    node("P", "example", "c")]}

    def test_spine_is_only_a_projection(self):
        a = statement_spine(self.inventory)
        self.assertEqual(a["later"], ["P"])
        self.assertIn(["D", "h"], a["edges"])
        self.assertNotIn(["M", "L"], a["edges"])
        self.assertTrue(a["candidate_only"])
        self.assertEqual(statement_spine(self.inventory, ["P"])["later"], [])
        self.inventory["nodes"][1]["source"] = {"excerpt":"a different definition"}
        b = statement_spine(self.inventory)
        self.assertEqual(a["topology"], b["topology"])
        self.assertNotEqual(a["statements"]["D"], b["statements"]["D"])
        with self.assertRaises(ContractError):
            statement_spine(self.inventory, ["unknown"])

    def test_forward_proof_placement_propagates_without_a_source_edit(self):
        old = deepcopy(self.inventory)
        self.assertEqual(proof_placement(self.inventory), {"M":"c", "L":"c"})
        projected = layout_rows(self.inventory)
        self.assertEqual(projected[0]["proof_section"], "c")
        self.assertEqual(projected[0]["section"], "a")
        self.assertEqual(self.inventory, old)
        projected[0]["proof_section"] = "b"
        self.assertIsNone(self.inventory["nodes"][0]["proof_section"])
        self.inventory["nodes"][0]["proof_dependencies"] = []
        self.assertNotIn("M",proof_placement(self.inventory))

    def test_drain_old_plan_without_leaking_inputs_to_readers(self):
        tasks = [Task(i, "component", 3) for i in ("node/before/reader", "node_plan",
                                                  "early-statement/x/plan", "literature")]
        def ready(done, live=()):
            return [t.id for t in select(tasks, {}, done, "delivery", live_jobs=live)]
        self.assertEqual(ready({}), [t.id for t in tasks[1:]])
        self.assertEqual(ready({}, {"node/before/reader"}), [t.id for t in tasks[2:]])
        self.assertIn(tasks[0].id, ready({"node_plan":{}}))
        self.assertFalse(tasks[0].dependencies)

    def test_shared_edits_preserve_opinions_and_different_steps(self):
        item = dict(kind="inventory", node="A", scope="proof_step", source={"file":"p", "start_line":10})
        pending = [{"finding":dict(item, step=k, id=i, claim="distinct "+i)}
                   for i,k in zip("abcd", ("x","x","x","y"))]
        old = deepcopy(pending)
        self.assertEqual(repair_sites(pending), [["a","b","c"]])
        self.assertEqual(pending, old)

    def test_only_observed_native_actions_count(self):
        events = [{"kind":"managed_process_started", "payload":dict(id=i, started=0, job="graph_review",
                  track_connection=True)} for i in range(3)]
        events.extend({"kind":"native_first_action","payload":dict(id=i,elapsed_seconds=t)}
                      for i,t in enumerate([90,110]))
        stats = connection_stats(events, 120)
        self.assertEqual(stats["first_action_by_job"]["graph_review"],
                         {"observed":2, "median_seconds":100, "over_90s":1})
        self.assertEqual(stats["startup_union_seconds"], 110)


class ExternalDraft(unittest.TestCase):
    def setUp(self):
        self.spine = {"nodes":list("abcdef"), "topology":"top"}
        self.rows = [{"ready":True, "targets":list(keys), "closure":list(keys), "fingerprint":k,
                      "review_sha256":"review-"+k, "planned_files":{k:k+".lean"},
                      "statement_fingerprints":dict.fromkeys(keys,k), "node_fingerprints":dict.fromkeys(keys,k)}
                     for k,keys in [("s1","ab"),("s2","c"),("s3","def")]]
        self.rows[-1]["ready"] = False
        self.config = dict(execution="external", execution_profile="standard", author_mode="staged",
                           execution_granularity="paper", workers=4, process_workers=4,
                           role_bindings={}, component_bindings={}, agent_component="codex.exec")
        self.refs = {k:{"attempt":"attempt","manifest_sha256":"digest"}
                     for k in (*sections.SOURCE_INPUTS, "graph_review")}

    def test_one_provisional_batch_no_extra_readers(self):
        self.assertTrue(paced_graph(self.config))
        self.assertFalse(paced_graph({"execution_profile":"standard"}))
        self.assertIsNone(sections.external_batch(self.rows[:1],self.spine))
        batch = sections.external_batch(self.rows,self.spine)
        jobs = early_statement_tasks(batch,self.refs,self.config)
        self.assertEqual([j.id.split("/")[-1] for j in jobs], ["plan","author","check"])
        self.assertEqual(jobs[1].options["batch_sections"], ["s1","s2"])
        self.assertEqual(jobs[1].options["target_nodes"], list("abc"))
        self.assertEqual(sections.reusable_mappings(batch, {"a":"s1","b":"new","c":"s2"},set("abc"),set()),set("ac"))
        with self.assertRaises(ContractError):
            sections.external_batch(self.rows+self.rows[:1],self.spine)

    def test_do_not_launch_again_or_start_at_graph_close(self):
        store = Mock()
        store.jobs.return_value = []
        for result in (Result({},outcome="complete"),Result({},outcome="needs_revision",synthetic=True)):
            sections.sync_wave(store,self.config,"trial",result)
        store.revision_submission.assert_not_called()
        batch = sections.external_batch(self.rows,self.spine)
        jobs = early_statement_tasks(batch,self.refs,self.config)
        store.jobs.return_value = [dict(id=j.id,spec=j.json(),state="done") for j in jobs]
        sections.sync_wave(store,self.config,"trial",Result({},outcome="needs_revision"))
        store.update_early_statement_jobs.assert_not_called()

    def test_external_dispatch_is_once_across_restart_and_retires_an_unclaimed_batch(self):
        from test_section_clearance import packet
        from mathpaperverifier.components.source_frontier import SourceProjection
        wave, outcomes, provenance = packet()
        spine = statement_spine(wave["inventory"]["result"]["data"])
        wave["inventory_checks"]["result"]["data"]["statement_spine"] = spine
        projection = SourceProjection(wave).evaluate(outcomes,provenance)["spine_progress"]
        self.assertTrue(projection["candidate_only"])
        self.assertEqual(projection["core_candidates"],["D","T","U"])
        receipt = {"attempt":"wave", "manifest":{"sha256":"digest", "files":{sections.OUTCOMES:{}}},
                   "result":{"outcome":"needs_revision", "synthetic":False}}
        with TemporaryDirectory() as directory:
            path = Path(directory)
            Store(path).initialize([])
            adverse = Result({},outcome="needs_revision")
            with (patch.object(Store,"revision_submission",return_value=receipt),
                  patch.object(sections,"wave_inputs",return_value=wave),
                  patch("mathpaperverifier.components.section_clearance.load_graph_wave",
                        return_value=(outcomes,provenance))):
                sections.sync_wave(Store(path),self.config,"wave",adverse)
                sections.sync_wave(Store(path),self.config,"wave2",adverse)
                jobs = Store(path).jobs()
                self.assertEqual(len(jobs),3)
                self.assertEqual(len(Store(path).events(kind="external_spine_draft")),1)
                self.assertEqual([r["spec"]["role"] for r in jobs if r["spec"]["role"]],["statements"])
                sections.sync_wave(Store(path),self.config,"wave3",Result({}))
                sections.sync_wave(Store(path),self.config,"wave4",adverse)
                self.assertFalse(Store(path).jobs())
                self.assertEqual(len(Store(path).jobs(include_inactive=True)),3)

    def test_substituted_targets_cannot_claim_a_receipt(self):
        store = Mock()
        receipt = {"attempt":"attempt", "manifest":{"sha256":"digest"}, "result":{"outcome":"needs_revision"}}
        store.committed_attempt.return_value = None
        store.revision_submission.return_value = receipt
        sources = dict.fromkeys(sections.SOURCE_INPUTS,receipt)
        batch = sections.external_batch(self.rows,self.spine)
        plan = early_statement_tasks(batch,self.refs,self.config)[0]
        with patch.object(sections,"wave_inputs",return_value=sources), patch.object(
                sections,"external_draft",return_value=deepcopy(batch)):
            self.assertEqual(sections.validate_clearance(store, plan, sources),batch)
            plan.options["target_nodes"] = ["a"]
            with self.assertRaises(ContractError):
                sections.validate_clearance(store,plan,sources)

    def test_unchanged_external_tree_seeds_only_fully_matching_nodes(self):
        from test_section_clearance import packet
        from mathpaperverifier.components.section_clearance import scope_fingerprints
        inputs, _, _ = packet()
        inputs["graph_review"] = {"result":{"data":{}}}
        ids = ["D","T","U"]
        full = scope_fingerprints(inputs, ids)
        stems = scope_fingerprints(inputs, ids, statement_only=True)
        clearance = dict(candidate_only=True,section="statement-spine",targets=ids,
                         statement_fingerprints=stems,node_fingerprints={**full,"T":"older-proof"})
        task = Task("node/current/statement:D","codex.exec",3,role="statements",
                    options={"paper_batch":True,"target_nodes":ids})
        with TemporaryDirectory() as folder:
            work = Path(folder)
            original, incoming = work/"project", work/"author"/"project"
            for project in original, incoming:
                project.mkdir(parents=True)
                (project/"X.lean").write_text("def x : Nat := 1\n")
            base = tree_manifest(incoming)
            path = incoming.parent/"early-statement-base.json"
            write_json(path, base)
            empty = dict(project="project",modules=[],mappings=[],local_goals=[],local_contexts=[],
                         local_checks=[],repairs=[],proof_steps=[])
            raw = dict(empty,modules=["X"],mappings=[{"node":key} for key in ids])
            author = dict(attempt="writer",artifact=str(incoming.parent),result={"data":raw},
                          manifest={"files":{path.name:file_binding(path)},"sha256":"writer"})
            checked = dict(attempt="compiler",manifest={"sha256":"compiler"},
                           result={"data":{"source_manifest":base}})
            ctx = Context(work,work,"author",{},inputs,lambda:False,Mock())
            with (patch.object(Store,"completed",return_value=inputs),
                  patch.object(sections,"compiled_branches",return_value=[(checked,author,clearance)])):
                seeded = deepcopy(empty)
                self.assertTrue(sections.author_handoff(task,ctx,seeded))
                self.assertEqual([m["node"] for m in seeded["mappings"]],["D","U"])
                self.assertFalse(load_json(work/"early-statement-handoff.json")["publication"])
                (original/"X.lean").write_text("def x : Nat := 2\n")
                revised = deepcopy(empty)
                self.assertFalse(sections.author_handoff(task,ctx,revised))
                self.assertEqual(revised, empty)
                (incoming/"X.lean").write_text("def x : Nat := 3\n")
                with self.assertRaises(ContractError):
                    sections.author_handoff(task,ctx,revised)
