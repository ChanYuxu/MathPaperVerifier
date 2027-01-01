"""Batch entry and candidate transfer must not manufacture independent decisions."""
from contextlib import chdir
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fixture_support import PARALLEL_PAPER, parallel_inventory, project
from mathpaperverifier.components import graph_author, review_transport, section_statements as sections
from mathpaperverifier.components.compact_judgments import response_guide
from mathpaperverifier.components.section_clearance import scope_pair, scope_fingerprints
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, load_json, write_json
from mathpaperverifier.core.files import freeze_tree, tree_manifest
from mathpaperverifier.core.review_reuse import sessions
from mathpaperverifier.core.schemas import SCHEMAS
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime.engine import Engine


class BatchEntry(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.index = review_transport.checklist({("D","dependencies"), ("T","dependencies"),
                                                  ("census:obs","coverage")})
        response_guide(self.work,"graph_review",SCHEMAS["graph_review"],self.index)
        write_json(self.work/"review-index.json", self.index)
        write_json(self.work/"census-matching.json", {"checks_by_node":{"T":["local:g"]}})
        write_json(self.work/"request.json", {"task":{"role":"graph_review"}})
        (self.work/"graph-review-passages.jsonl").write_text("")
        (self.work/"review-map.jsonl").write_text(
            '[1,"D","dependencies"]\n[2,"T","dependencies"]\n[3,"census:obs","coverage"]\n["owner",1,"T",["local:g"]]\n')
        with patch.object(graph_author, "__file__", str(self.work/"mpv_review.py")):
            self.r = graph_author.Review()
        self.r.check(1,"consistent","The definition is self-contained.")
        self.row = (2,"gap","The invocation needs an unstated premise.")
        self.match = (3,"consistent","The premise is located.",1,[1],"Use the local obligation.")

    def test_lookup_and_round_trip_keep_the_prior_answer_and_gap(self):
        brief = load_json(self.work/"review-brief.json")
        self.assertEqual(brief["match_ids"],[3])
        self.assertIn("census_matches",brief["indexed_reply_fields"])
        self.assertEqual(self.r.lookup(3,2)[1],[2,"T","dependencies"])
        with self.assertRaises(ValueError):
            self.r.lookup(1)
        self.r.remaining([self.row,self.match])
        expanded = review_transport.expand(self.r.data,self.index)
        self.assertEqual([r["decision"] for r in expanded["checks"]],["consistent","gap","consistent"])
        self.assertEqual(expanded["matches"],[dict(observed="obs",node="T",checks=["local:g"],
                                                 reason=self.match[-1])])
        self.assertFalse(self.r.rows)

    def test_focus_reuses_one_passage_without_merging_questions(self):
        (self.work/"review-map.jsonl").write_text(
            '[1,"D","dependencies"]\n[2,"T","dependencies","P010 a.tex:8-9","use"]\n'
            '[3,"census:obs","coverage","!","P010 a.tex:8-9","other use"]\n')
        (self.work/"graph-review-passages.jsonl").write_text(
            '{"passage":"P010","excerpt":"shared TeX","file":"a.tex","start_line":8,"end_line":9}\n')
        with patch.object(graph_author, "__file__", str(self.work/"mpv_review.py")):
            reader = graph_author.Review()
        with patch.object(graph_author,"_lines",side_effect=AssertionError("Reparsed a cached file")):
            packet = reader.focus(3,2)
            self.assertEqual(packet["passages"],{"P010":"shared TeX"})
            self.assertEqual([r[0] for r in packet["rows"]],[3,2])
            packet["rows"][0][1] = "mutated"
            self.assertEqual(reader.lookup(3)[0][1],"census:obs")
            self.assertEqual(set(reader.rows),{1,2,3})
            self.assertFalse(reader.data["checks"])

    def test_errors_are_collected_and_the_original_state_is_atomic(self):
        state = deepcopy((self.r.data,self.r.rows))
        with self.assertRaises(ValueError) as error:
            self.r.remaining([self.row, self.row, (*self.match[:3],2,[],None), self.match[:3]])
        for label in ("row 2", "row 3", "row 4", "Missing IDs [3]"):
            self.assertIn(label,str(error.exception))
        for rows in ([self.row],[(2,"passed","x"),self.match],[(2,"valid","  "),self.match],
                     [self.row,(*self.match[:3],1,[1,1],None)],[(True,"valid","x"),self.row,self.match],
                     [(*self.row,1,[],None),self.match], [self.row,(*self.match[:3],None,[1],None)]):
            with self.assertRaises(ValueError):
                self.r.remaining(rows)
            self.assertEqual((self.r.data,self.r.rows),state)
        self.r.remaining([self.row, (*self.match[:3],None,[],"Excluded for the recorded reason.")])
        self.assertIsNone(self.r.data["census_matches"][0][3])

    def test_mismatched_lookup_cannot_assign_an_owner(self):
        (self.work/"review-map.jsonl").write_text('[2,"D","dependencies"]\n')
        with self.assertRaises(ValueError):
            self.r.lookup(2)


class ExternalTransfer(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.project = self.work/"early"/"project"
        self.project.parent.mkdir()
        self.ids = ["D","T","U"]
        with chdir(self.project.parent):
            self.candidate = project("statements", {"task":{"options":{"target_nodes":self.ids}}})
        self.files = tree_manifest(self.project)
        self.baseline = {"manifest":{"files":self.files,"sha256":digest(self.files)}}
        write_json(self.project.parent/"early-statement-base.json",self.files)
        self.task = Task("node/statement:paper","fixture",3,role="statements",
                         options={"paper_batch":True,"target_nodes":self.ids,"node":"D"})
        self.config = dict(execution="external", execution_granularity="paper", author_mode="staged",
                           workers=4, process_workers=4)
        source = parallel_inventory()
        self.inputs = {k:dict(attempt=k,manifest={"sha256":k},result=asdict(Result(data))) for k,data in
                       (("intake",{"baseline":"project"}),("inventory",source),
                        ("inventory_checks",{"ok":True,"nodes":len(source["nodes"]),"cross_references":[]}),
                        ("independent_inventory",deepcopy(source)),("graph_review",{}),
                        ("node_plan",{"module_layout":{n["section"]:self.candidate["mappings"][0]["file"]
                                                       for n in source["nodes"]}}))}
        self.ctx = Context(self.work,self.work,"formal",self.config,self.inputs,lambda:False,Mock())
        full, stems = scope_pair(self.inputs,self.ids)
        self.clearance = dict(candidate_only=True,targets=self.ids,node_fingerprints=full,
                              statement_fingerprints=stems)
        self.store = Mock()
        self.store.completed.return_value = self.inputs
        self.author = self.record("early",Result(self.candidate,session_id="test-mapper",
                                  prior_producers=["test-contributor"],usage={"input_tokens":100}))
        self.plan = self.record("plan",Result({"early_clearance":self.clearance}))
        self.checked = self.record("compiler",Result({"source_manifest":self.files,"ok":True}),
                   {"task":{"options":{"project_job":"mapper"}},"inputs":{
                    "mapper":sections.reference(self.author),"early_clearance":sections.reference(self.plan)}})
        self.store.jobs.return_value = [
            dict(id="early-statement/x/"+job,state="done",spec={"options":{
                 "candidate_only":True,"target_nodes":self.ids}},attempt=attempt)
            for job,attempt in (("author","early"),("check","compiler"))]
        self.store.committed_attempt.side_effect = {"compiler":self.checked,"early":self.author,
                                                    "plan":self.plan}.get

    def record(self, key, result, controller=None):
        root = self.work/key
        root.mkdir(exist_ok=True)
        write_json(root/"component-result.json",asdict(result))
        if controller:
            write_json(root/"controller-context.json",controller)
        files = tree_manifest(root)
        return dict(attempt=key,artifact=str(root),manifest={"files":files,"sha256":digest(files)},
                    result=asdict(result))

    def transfer(self):
        with patch.object(sections,"Store",return_value=self.store):
            return sections.prepared_external_candidate(self.task,self.ctx,self.baseline)

    def test_full_unchanged_transfer_preserves_authors_without_rebilling_or_approval(self):
        result = self.transfer()
        self.assertIsNotNone(result)
        result.validate()
        self.assertEqual(result.data,self.candidate)
        self.assertEqual(sessions(asdict(result)),{"test-contributor","test-mapper"})
        self.assertFalse(result.usage)
        self.assertFalse(result.session_id)
        self.assertEqual(tree_manifest(self.work/"project"),self.files)
        handoff = load_json(self.work/"external-candidate-handoff.json")
        self.assertFalse(handoff["acceptance_inherited"])
        self.assertEqual(handoff["compiler"],sections.reference(self.checked))
        self.assertEqual(sections.external_contributors(self.store,self.task),sessions(asdict(result)))

    def test_scope_or_current_source_changes_force_normal_submission(self):
        self.task.options["target_nodes"] = ["D"]
        self.assertIsNone(self.transfer())
        self.store.committed_attempt.assert_not_called()
        self.task.options["target_nodes"] = self.ids
        self.config["rework"] = ["statement"]
        self.assertIsNone(self.transfer())
        self.config["rework"] = []
        self.store.completed.return_value = deepcopy(self.inputs)
        self.store.completed.return_value["inventory"]["attempt"] = "new"
        self.assertIsNone(self.transfer())
        self.store.completed.return_value = self.inputs
        self.inputs["node_plan"]["result"]["data"]["module_layout"] = {
            k:"Other.lean" for k in self.inputs["node_plan"]["result"]["data"]["module_layout"]}
        self.assertIsNone(self.transfer())
        self.assertFalse((self.work/"project").exists())

    def setup_engine(self, *, stale=False):
        store = Store(self.work)
        tasks = {name:Task(name,"fixture",2) for name in self.inputs}
        for role in ("plan","author","check"):
            tasks[role] = Task("early-statement/x/"+role,"fixture",3,
                               role="statements" if role == "author" else None,
                               options={"candidate_only":True,"target_nodes":self.ids})
        store.initialize([self.task,*tasks.values()])

        def publish(name, record):
            task = tasks[name]
            attempt = store.claim(task,{})
            self.assertTrue(store.commit(task,attempt,Result(**record["result"]),
                           Path(record["artifact"]).relative_to(self.work).as_posix(),record["manifest"]))
            return store.committed_attempt(attempt)

        write_json(self.work/"request.json", self.config)
        for name, info in list(self.inputs.items()):
            if name == "intake":
                freeze_tree(self.project, self.work/name/"project")
                view = self.work/name/"view"
                view.mkdir()
                (view/"paper.tex").write_text(PARALLEL_PAPER)
                info["result"]["data"]["view"] = "view"
            self.inputs[name] = publish(name,self.record(name,Result(info["result"]["data"])))
        full, stems = scope_pair(self.inputs,self.ids)
        if stale:
            full["T"] = "previous-proof"
        self.clearance.update(node_fingerprints=full,statement_fingerprints=stems)
        plan = publish("plan",self.record("plan",Result({"early_clearance":self.clearance})))
        author = publish("author",self.author)
        publish("check",self.record("compiler",Result({"source_manifest":self.files,"ok":True}),
                {"task":{"options":{"project_job":"mapper"}},"inputs":{
                 "mapper":sections.reference(author),"early_clearance":sections.reference(plan)}}))
        registry = Mock()
        component = registry.get.return_value
        component.supports_author_continuation = False
        component.info.synthetic = True
        return Engine(self.work,registry),component

    def execute_writer(self,engine):
        attempt = engine.store.claim(self.task,self.inputs)
        with patch.object(engine,"verify_bindings"):
            result, dest, manifest = engine._execute(self.task,attempt,self.inputs)
        self.assertTrue(engine.store.commit(self.task,attempt,result,dest,manifest))
        return result,dest,manifest

    def test_engine_transfers_without_dispatching_the_formal_mapper(self):
        engine,component = self.setup_engine()
        component.execute.side_effect = AssertionError("Unexpected second author invocation")
        result,dest,manifest = self.execute_writer(engine)
        component.execute.assert_not_called()
        self.assertEqual(result.outcome, "complete")
        self.assertTrue(result.synthetic)
        self.assertFalse(result.usage)
        self.assertIn("external-candidate-handoff.json",manifest["files"])
        self.assertEqual(tree_manifest(self.work/dest/"project"), self.files)
        self.assertEqual(len(engine.store.events(kind="external_submission_reused")), 1)

    def test_one_changed_proof_keeps_a_formal_writer_and_original_lineage(self):
        engine,component = self.setup_engine(stale=True)
        def reconcile(task,context):
            freeze_tree(self.project,context.work/"project")
            return Result(self.candidate,session_id="test-new",usage={"input_tokens":10})
        component.execute.side_effect = reconcile
        result,_,manifest = self.execute_writer(engine)
        component.execute.assert_called_once()
        self.assertEqual(result.outcome,"complete")
        self.assertEqual(sessions(asdict(result)),{"test-new","test-contributor","test-mapper"})
        self.assertEqual(result.usage,{"input_tokens":10})
        self.assertNotIn("external-candidate-handoff.json",manifest["files"])

    def test_missing_local_goal_or_changed_proof_blocks_transfer(self):
        self.assertTrue(self.candidate["local_goals"])
        self.candidate["local_goals"].clear()
        self.author.update(self.record("early",Result(self.candidate,session_id="test-mapper")))
        with patch.object(sections,"compiled_branches",return_value=[(self.checked,self.author,self.clearance)]):
            self.assertIsNone(self.transfer())
            self.clearance["node_fingerprints"]["T"] = "obsolete"
            with patch("mathpaperverifier.components.continuous.full_interfaces") as validate:
                self.assertIsNone(self.transfer())
                validate.assert_not_called()

    def test_tampering_is_an_error_not_an_ordinary_cache_miss(self):
        path = self.project/"Main.lean"
        original = path.read_bytes()
        path.write_text("-- changed")
        with self.assertRaises(ContractError):
            self.transfer()
        path.write_bytes(original)
        (self.work/"compiler"/"component-result.json").write_text("{}")
        with self.assertRaises(ContractError):
            self.transfer()

    def test_only_a_fully_obsolete_inflight_draft_is_retired(self):
        self.store.jobs.return_value[0]["state"] = "running"
        self.store.jobs.return_value.append(dict(id="early-statement/x/plan",state="done",
                          spec={"options":{"candidate_only":True,"clearance":self.clearance}}))
        self.assertEqual(scope_fingerprints(self.inputs,self.ids,statement_only=True),
                         self.clearance["statement_fingerprints"])
        self.clearance["statement_fingerprints"]["D"] = "obsolete"
        sections.sync_external(self.store,self.config,"graph_review",Result({}))
        self.store.update_early_statement_jobs.assert_not_called()
        self.clearance["statement_fingerprints"]["T"] = "obsolete"
        self.clearance["statement_fingerprints"]["U"] = "obsolete"
        sections.sync_external(self.store,self.config,"graph_review",Result({}))
        self.store.update_early_statement_jobs.assert_called_once_with([])

    def test_prefix_filter_is_literal_and_keeps_other_filters(self):
        store = Store(self.work)
        store.initialize([Task(name,"fixture",3) for name in ("a_1","ab1","a_2")])
        self.assertEqual([r["id"] for r in store.jobs(prefix="a_",only={"a_1","ab1"})],["a_1"])
        self.assertFalse(store.jobs(prefix="a%"))
        self.assertFalse(store.jobs(prefix="a_",only=set()))
