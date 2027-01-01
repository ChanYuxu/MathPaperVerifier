"""Projection, scheduling and evidence tests. All data are synthetic."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from fixture_support import inventory, review
from mathpaperverifier.components.binding_frontier import binding_frontier
from mathpaperverifier.components.citation_sources import validate_documentary_uses
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.obligations import citation_evidence_conflicts
from mathpaperverifier.core.pending_repairs import dependency_flags
from mathpaperverifier.core.policy import final_decision
from mathpaperverifier.core.proof_impact import proof_targets, retained_consumers
from mathpaperverifier.core.review_reuse import rework_review_scope
from mathpaperverifier.core.schemas import SCHEMAS, validate
from mathpaperverifier.core.source_access import check_source, access_limit, check_choices
from mathpaperverifier.core.tex_proofs import proof_windows
from mathpaperverifier.pipeline.citation_materials import citation_materials
from mathpaperverifier.project import normalized_request
from mathpaperverifier.runtime.pending_evidence import wait_for_readers
from mathpaperverifier.runtime.usage import partition_usage


class ManuscriptBatch(unittest.TestCase):
    def test_full_active_batch_and_unstarted_modules_not_just_five(self):
        rows=[]
        for node in ("A","B"):
            item = {"role":"step","file":"paper.tex","lines":[10,15]}
            missing = [dict(item,id=str(i)) for i in range(9)]
            rows.append({"id":node,"dependencies":{},"file":"One.lean","proof_file":"Two.lean",
                         "unbound":missing+[missing[0],dict(item,id="0",role="goal")]})
        result=binding_frontier(rows,{"nodes":{"A":{}}},
                                {"nodes":[{"id":i,"proof_steps":[]} for i in "AB"]})
        self.assertEqual(len(result["files"]["Two.lean"]["next"]),5)
        self.assertEqual(result["files"]["Two.lean"]["pending"],9)
        steps=result["batches"]["Two.lean"]
        self.assertEqual(len(steps),1)
        for key in "AB":
            self.assertEqual(steps[0]["items"][key]["step"],[str(i) for i in range(9)])
            self.assertEqual(result["batches"]["One.lean"][0]["items"][key]["goal"],["0"])

    def test_step_certificates_follow_the_proof_not_the_earlier_statement(self):
        missing = {"id":"cert","step":"s","role":"certificate","file":"p.tex","lines":[1,2]}
        row = {"id":"A","file":"S.lean","proof_file":"P.lean","dependencies":{},
               "unbound":[missing,dict(missing,role="goal"),dict(missing,role="goal",id="stem",step=None)]}
        inventory = {"nodes":[{"id":"A","proof_steps":[{"id":"s","premises":["x"]}]}]}
        plan = binding_frontier([row], {"nodes":{"A":{}}}, inventory)
        self.assertEqual(plan["files"]["S.lean"]["pending"], 1)
        self.assertEqual(plan["files"]["P.lean"]["pending"], 2)
        self.assertEqual(plan["files"]["P.lean"]["next"][0]["premises_to_check"], ["x"])

    def test_only_an_edited_module_packet_is_replaced(self):
        from mathpaperverifier.components.binding_frontier import publish_batches
        from mathpaperverifier.core.contracts import load_json
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            frontier={"batches":{"first":[1],"../second":[2]},"files":{}}
            publish_batches(path,frontier)
            index=load_json(path/"binding-frontier.json")["batches"]
            stable=path/index["../second"]["file"]
            self.assertEqual(stable.resolve().parent,path.resolve())
            before=stable.stat().st_ino
            frontier["batches"]["first"].append(3)
            publish_batches(path,frontier)
            later=load_json(path/"binding-frontier.json")["batches"]
            self.assertEqual(index["../second"],later["../second"])
            self.assertEqual(stable.stat().st_ino,before)
            self.assertNotEqual(index["first"],later["first"])

    def test_ranges_and_six_worker_plan(self):
        self.assertEqual(proof_windows([r"\begin{proof}", "two", r"\end{proof}",
                                        r"\begin{proof*}...\end{proof*}",r"\begin{proof}"]),[[1,3],[4,4]])
        sandbox=TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        (Path(sandbox.name)/"paper.tex").write_text("Synthetic fixture")
        req={"title":"Synthetic","source_root":sandbox.name,"entrypoint":"paper.tex",
             "lean_project":sandbox.name,"workers":6,"execution":"pipelined"}
        planned=normalized_request(req)
        self.assertEqual((planned["local_evidence_workers"],planned["core_proof_workers"]),(3,1))
        self.assertEqual(normalized_request(dict(req,core_proof_workers=0))["core_proof_workers"],0)
        self.assertEqual(normalized_request(dict(req,process_workers=5))["core_proof_workers"],0)

    def test_late_report_waits_only_for_live_or_dispatchable_peers(self):
        task=lambda name: SimpleNamespace(id="final_review/"+name)
        report,source,other=map(task,("report","citation_sources","other"))
        self.assertEqual(wait_for_readers([report,source,other],set()),[source,other])
        self.assertEqual(wait_for_readers([report,other],{source.id}),[other])
        self.assertEqual(wait_for_readers([report],set()),[report])
        self.assertEqual(wait_for_readers([report],{"other"}),[report])

    def test_interrupted_retry_keeps_both_observed_subtotals(self):
        from mathpaperverifier.components.partition_retry import retry_wave
        from mathpaperverifier.core.contracts import write_json, load_json
        with TemporaryDirectory() as folder:
            work = Path(folder)
            file = work/"usage-observation.json"
            usage = {"input_tokens": 50, "output_tokens": 1}
            write_json(file, dict(sessions=["old"], completed=True, usage=usage))
            def interrupt():
                write_json(file, dict(sessions=["new"], completed=False, usage={"output_tokens": 2}))
                raise InterruptedError("cancelled")
            with self.assertRaises(InterruptedError):
                retry_wave(work, ["old"], usage, interrupt)
            merged = load_json(file)
            self.assertFalse(merged["completed"])
            self.assertTrue(merged["partial_native_usage"])
            self.assertEqual(merged["sessions"],["old","new"])
            self.assertEqual(merged["usage"], {"input_tokens": 50, "output_tokens": 3})

    def test_retry_rejects_reused_reader_but_counts_the_new_reader(self):
        from mathpaperverifier.components.partition_retry import retry_wave
        from mathpaperverifier.core.contracts import write_json, load_json
        with TemporaryDirectory() as folder:
            work = Path(folder)
            file = work/"usage-observation.json"
            def wave(*observations):
                sessions = [sid for sid, _ in observations]
                rows = [dict(session_id=sid, completed=True, usage=dict(input_tokens=n,
                        cached_input_tokens=n//2, uncached_input_tokens=n//2, output_tokens=1))
                        for sid, n in observations]
                subtotal = partition_usage(rows, len(rows))
                write_json(file, dict(sessions=sessions, completed=True, **subtotal))
                return [], sessions, subtotal["usage"]
            _, sessions, usage = wave(("s1", 100))
            with self.assertRaisesRegex(ContractError, "new recorded session"):
                retry_wave(work, sessions, usage, lambda: wave(("s1", 80), ("s2", 60)))
            merged = load_json(file)
            self.assertFalse(merged["completed"])
            self.assertTrue(merged["partial_native_usage"])
            self.assertEqual(merged["sessions"], ["s1", "s2"])
            self.assertEqual(merged["usage"], dict(input_tokens=160, cached_input_tokens=80,
                              uncached_input_tokens=80, output_tokens=2))
            self.assertEqual(merged["session_usage"]["s1"], usage)

    def test_cancel_before_retry_receipt_marks_totals_partial(self):
        from mathpaperverifier.components.partition_retry import retry_wave
        from mathpaperverifier.core.contracts import write_json, load_json
        with TemporaryDirectory() as folder:
            file = Path(folder)/"usage-observation.json"
            usage = {"input_tokens": 50}
            write_json(file, dict(sessions=["old"], completed=True, usage=usage))
            with self.assertRaises(InterruptedError):
                retry_wave(file.parent, ["old"], usage, Mock(side_effect=InterruptedError()))
            merged = load_json(file)
            self.assertEqual(merged["usage"], usage)
            self.assertTrue(merged["partial_native_usage"])
            self.assertFalse(merged["completed"])

    def test_mismatched_returned_session_does_not_write_a_complete_receipt(self):
        from mathpaperverifier.components.partition_retry import retry_wave
        from mathpaperverifier.core.contracts import write_json, load_json
        with TemporaryDirectory() as folder:
            file = Path(folder)/"usage-observation.json"
            usage = {"input_tokens": 25}
            write_json(file, dict(sessions=["a"], completed=True, usage=usage))
            def mismatch():
                write_json(file, dict(sessions=["b"], completed=True, usage=usage))
                return [], ["unobserved"], usage
            with self.assertRaises(ContractError):
                retry_wave(file.parent, ["a"], usage, mismatch)
            merged = load_json(file)
            self.assertEqual(merged["usage"]["input_tokens"], 50)
            self.assertEqual(merged["sessions"], ["a", "b"])
            self.assertFalse(merged["completed"])

    def test_section_reconciliation_is_explicit_and_atomic(self):
        from mathpaperverifier.components.graph_author import Review
        from mathpaperverifier.core.contracts import write_json
        with TemporaryDirectory() as folder:
            r = Review.__new__(Review)
            r.root, r.data, r.rows = Path(folder), {}, {1:{},2:{},3:{}}
            r.request = {"graph_context_changes":"changes.json"}
            write_json(r.root/"argument-review.json", {"cards":[{"ids":[1]},{"ids":[2,3]}]})
            group = {"group":1,"sections":["section"],"objections":[{"id":"F"}],"changes":[],
                     "items":[dict(id=i, guards=["reconciliation"], previous_binding="old",
                              current_binding="old" if i<3 else "changed",previous={"decision":"consistent"})
                              for i in r.rows]}
            write_json(r.root/"changes.json",{"sha256":"fixed","groups":[group]})
            first = (1,[1],"consistent","First card.")
            for bad in [(1,[2],"consistent","wrong card"), (2,[3],"consistent","other evidence"),
                        (2,[2],"valid","different vote"),(2,[2],"consistent","")]:
                with self.assertRaises(ValueError):
                    r.reconcile(1,"Common.",[first,bad])
                self.assertEqual(set(r.rows),{1,2,3})
                self.assertFalse(r.data)
            r.reconcile(1,"Common.",[first,(2,[2],"consistent","Other.")])
            self.assertEqual(set(r.rows),{3})
            self.assertEqual([x["reason"] for x in r.data["context_reviews"]],["Common. First card.","Common. Other."])

    def test_partial_counter_lower_bound_only_once_per_session(self):
        event={"session_id":"one","completed":True,"usage":{"input_tokens":300,
                "cached_input_tokens":120,"uncached_input_tokens":180,"output_tokens":50}}
        self.assertFalse(partition_usage([event],1)["partial_native_usage"])
        incomplete=partition_usage([event,event,dict(event,synthetic=True,session_id="two")],3)
        self.assertTrue(incomplete["partial_native_usage"])
        self.assertEqual(incomplete["usage"],event["usage"])
        self.assertTrue(partition_usage([dict(event,completed=False)],1)["partial_native_usage"])


def job(key, role=None, component="x", state="done", deps=(), **options):
    return {"id":key,"spec":{"role":role,"options":options,"dependencies":list(deps),
            "component":component},"state":state,"result":{"summary":{"verdict":"passed"}}}


class RepairProjection(unittest.TestCase):
    def setUp(self):
        self.nodes=[{"id":"A"},{"id":"B","statement_dependencies":["A"]},
                    {"id":"C","proof_dependencies":["B"]},{"id":"D"}]
        self.jobs=[job("a","proofs",state="running",target_nodes=["A"]),
                   job("ma",phase="proof",candidate_job="a",state="pending"),
                   job("mb",phase="proof",candidate_job="b",state="pending",target_nodes=["B"])]
        self.event={"payload":{"target":"a","review":{"mathematical_rework_nodes":["A"]},
                               "reopened":{"mb":{"state":"done"}}}}

    def test_repair_needs_merge_then_flags_clear_without_a_model_turn(self):
        old=deepcopy(self.jobs)
        for state in ("running","failed","done"):
            self.jobs[0]["state"]=state
            flags=dependency_flags(self.nodes,self.jobs,[self.event])
            self.assertEqual(set(flags),{"B","C"})
            self.assertTrue(flags["B"]["prior_merge"])
            self.assertEqual(flags["C"]["path"],["A","B","C"])
            self.assertEqual(flags["C"]["status"],"waiting")
        self.jobs[1]["state"]="done"
        self.assertEqual(dependency_flags(self.nodes,self.jobs,[self.event]),{})
        self.assertEqual(old[2],self.jobs[2])

    def test_display_uses_only_the_immediately_preceding_generation(self):
        from mathpaperverifier.core.store import Store
        from mathpaperverifier.core.contracts import Task, Result
        from mathpaperverifier.readmodel import progress_with_repairs
        with TemporaryDirectory() as folder:
            store = Store(Path(folder))
            author = Task("a","fixture",4,role="proofs",options={"target_nodes":["A"]})
            reader = Task("b/proof_review","fixture",4,("a",),"proof_review",{"target_nodes":["B"]})
            store.initialize([author,reader])
            nodes = [dict(n,kind="theorem",scope_role="target") for n in self.nodes]
            for task in (author,reader):
                aid = store.claim(task,{})
                result = Result({"checks":[{"item":"B","aspect":"proof_route","decision":"valid"}]},
                                session_id="fixture-"+task.id, synthetic=True)
                store.commit(task,aid,result,"fixture",{})
            store.invalidate("a","repair",review={"mathematical_rework_nodes":["A"]})
            def display():
                return progress_with_repairs(nodes,store.jobs(with_results=False),store,
                                             store.rework_instructions(),None)["B"]
            row = display()
            self.assertEqual(row["proof_semantics"],"pending")
            self.assertEqual(row["upstream"]["prior"], {"proof_semantics":"passed"})
            self.assertFalse(store.completed())
            store.invalidate(reader.id,"own correction")
            self.assertNotIn("prior",display()["upstream"])

    def test_later_batch_return_does_not_revive_an_old_correction(self):
        self.event["payload"]["reopened"]["a"]={"generation":0,"state":"done"}
        self.jobs[0]["generation"]=2
        self.assertEqual(dependency_flags(self.nodes,self.jobs,[self.event]),{})
        self.jobs[0]["generation"]=1
        self.assertEqual(set(dependency_flags(self.nodes,self.jobs,[self.event])),{"B","C"})

    def test_only_confirmed_terminal_mathematical_failure_blocks_consumer(self):
        node={"node":"A","closed":False,"confirmed_findings":["f"],"conclusion":"refuted"}
        assess={"nodes":[node]}
        project=lambda:dependency_flags(self.nodes,self.jobs,[],assess)
        self.assertEqual(project(),{})
        node.update(closed=True,conclusion="proved")
        self.assertEqual(project(),{})
        node.update(conclusion="refuted")
        self.assertEqual(project()["C"]["status"],"blocked")
        self.assertNotIn("D",project())

    def test_context_is_informational_even_with_an_old_held_path(self):
        from mathpaperverifier.readmodel import progress_with_repairs
        for node in self.nodes:
            node.update(kind="lemma", scope_role="target")
        self.nodes[1].update(statement_dependencies=[], context_dependencies=["A"])
        self.event["payload"]["review"]["proof_impact"] = {
            "roots":["A"], "held_nodes":["C"], "paths":{"C":["A","B","C"]}}
        self.assertEqual(dependency_flags(self.nodes, self.jobs, [self.event]), {})
        impact = self.event["payload"]["review"]["proof_impact"]
        impact["lean_paths"] = {"B":["A","B"]}
        self.assertEqual(dependency_flags(self.nodes, self.jobs, [self.event])["C"]["status"], "waiting")
        assessment = {"nodes":[dict(node="A", closed=True, confirmed_findings=["f"], conclusion="refuted")]}
        current = progress_with_repairs(self.nodes, [], None, [], assessment)
        self.assertEqual(current["B"]["background_warnings"], ["A"])
        self.assertNotIn("upstream", current["B"])
        self.assertNotIn("upstream", current["C"])
        self.assertNotIn("background_warnings", current["C"])
        self.nodes[1]["proof_dependencies"] = ["A"]
        current = progress_with_repairs(self.nodes, [], None, [], assessment)
        self.assertEqual(current["C"]["upstream"]["status"], "blocked")
        self.assertNotIn("background_warnings", current["B"])

    def test_approved_consumer_requires_full_chain_and_a_passed_reader(self):
        jobs=[job("a","proofs"),job("ma",component="nodes.merge",deps=["a"],phase="proof",candidate_job="a"),
              job("b","proofs",shared_proof_base=True),job("reader","proof_review"),job("check"),
              job("mb",component="nodes.merge",phase="proof",candidate_job="b",check_job="check",
                  previous_merge="ma",review_jobs=["reader"],deps=["ma","check","b","reader"])]
        held=lambda:retained_consumers(jobs,[jobs[-1]["spec"]["options"]],{"a","b"},{"a"})
        self.assertEqual(held(),{"b"})
        jobs[3]["result"]["summary"]["verdict"]="needs_revision"
        self.assertEqual(held(),set())
        jobs[3]["result"]["summary"]["verdict"]="passed"
        jobs[-1]["spec"]["dependencies"].remove("ma")
        self.assertEqual(held(),set())

    def test_same_batch_holds_only_consumers_on_complete_graph(self):
        store=Mock()
        check={"ok":True,"dependency_receipt":{"counts":{"nodes":4,"deferred":0}},
               "source_dependency_comparison":dict.fromkeys("ABCD",{}),"step_dependency_comparison":{}}
        store.completed.return_value={"inventory":{"result":{"data":{"nodes":self.nodes}}},
                                      "base":{"result":{"data":check}}}
        writer=job("owner","proofs",node="A",target_nodes=list("ABCD"),
                   shared_proof_base=True,input_aliases={"interface_checks":"base"})
        for deferred in (0,1):
            check["dependency_receipt"]["counts"]["deferred"]=deferred
            result={}
            proof_targets(store,[writer],{"A"},["owner"],result)
            forced,_=rework_review_scope([{"review":result}],"proof_review")
            self.assertEqual(forced, set("ABCD") if deferred else {"A"})


class OneEdition(unittest.TestCase):
    def setUp(self):
        sandbox=TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root=Path(sandbox.name)
        self.use={"id":"u","node":"T","role":"background","external":"work-1","bibliographic_source":"book"}
        self.item={"id":"u","external":"work-1","decision":"background","source_status":"unavailable",
                   "reason":"No full text. The claim does not rely on this background reference.",
                   "source_file":"citation-sources/ref.access.txt","source_locator":"book, proposed p. 3",
                   "premises":[],"conclusion":None,"result_declaration":None,"conditional_parameters":[],
                   "edition_access":{"published":"unavailable","preprint":"unavailable","selected":"unavailable",
                                     "note":"Synthetic fixture. Publisher denied access. No preprint found."}}
        self.path=self.root/self.item["source_file"]
        self.path.parent.mkdir()
        self.path.write_text(self.item["edition_access"]["note"])

    def test_mixed_archive_supplies_only_matching_primary_bytes_without_inheritance(self):
        from mathpaperverifier.components.literature_revision import archive_citation_documents
        from mathpaperverifier.components.document_requests import primary_sources
        from mathpaperverifier.core.contracts import write_json, load_json
        archived = self.root / "citation-sources/text.txt"
        archived.write_text("Synthetic full text.")
        originals = [dict(self.use, bibliographic_source="missing"),
                     dict(self.use,id="v",external="V"),dict(self.use,id="w",external="W",role="proof")]
        uses = [self.item] + [dict(self.item,id=k,external=k.upper(),source_status="verified",
                    decision="background" if k=="v" else "confirmed", source_file="citation-sources/text.txt",
                    edition_access={"selected":"published"}) for k in ("v","w")]
        completed = dict(proofs={},proof_checks={},citation_checks={},
                         inventory={"result":{"data":{"citation_uses":originals}}},
                         citations={"result":{"data":{"uses":uses}},"artifact":str(self.root),
                                    "manifest":{"files":tree_manifest(self.root)}})
        run = self.root / "run"
        base = run / "inputs/baseline"
        receipt = archive_citation_documents(completed,base)
        self.assertNotIn("citation_materials",receipt)
        self.assertEqual(set(receipt["citation_documents"]["works"]),{"book"})
        write_json(base/"baseline.json",receipt)
        ctx = SimpleNamespace(run=run,work=run/"work",inputs=completed)
        ctx.work.mkdir()
        def documents():
            request = {"instructions":""}
            primary_sources(request,SimpleNamespace(role="citation_sources"),ctx,synthetic=False)
            return load_json(ctx.work/request["available_source_documents"]) if "available_source_documents" in request else []
        docs = documents()
        self.assertEqual(len(docs),1)
        self.assertEqual(docs[0]["citation_keys"],["V","W"])
        self.assertEqual(set(docs[0]),{"file","sha256","edition","citation_keys"})
        self.assertEqual((ctx.work/docs[0]["file"]).read_bytes(),archived.read_bytes())
        originals[1]["bibliographic_source"]="new book"
        self.assertEqual(documents()[0]["citation_keys"],["W"])
        (base/"materials/citations/citation-sources/text.txt").write_text("changed")
        with self.assertRaises(ContractError):
            documents()
        originals[2]["bibliographic_source"]="different"
        self.assertEqual(documents(),[])

    def test_source_preflight_and_full_policy_agree_on_current_access(self):
        from mathpaperverifier.components import review_transport as transport
        from mathpaperverifier.components.scheduled_review import rows_for,blank_review,validate_part
        from mathpaperverifier.core.policy import finding_owners
        from mathpaperverifier.core.contracts import Task,Result,write_json
        inv = dict(nodes=[dict(id="T")],citation_uses=[self.use])
        ctx = SimpleNamespace(work=self.root,inputs={"inventory":{"result":{"data":inv}},
                              "citations":{"result":{"data":{"uses":[self.item]}}}})
        task = Task("final_review/citation_sources","fixture",5,role="final_review",options={"final_part":"citation_sources"})
        expected = rows_for("citation_sources",ctx.inputs)
        write_json(self.root/"request.json", {"task":{"role":"final_review"},"finding_owners":"owners.json"})
        write_json(self.root/"candidate-schema.json",transport.schema(SCHEMAS["final_review"]))
        write_json(self.root/"review-index.json",transport.checklist(expected))
        for selected,decision,accepted in (("unavailable","valid",False),("published","not_applicable",False),
                                           ("unavailable","not_applicable",True),("published","valid",True)):
            self.item.update(source_status="unavailable" if selected=="unavailable" else "verified",
                             edition_access={"selected":selected})
            value = dict(blank_review(),checks=[dict(item=i,aspect=a,reason="Fixture evidence.",
                         decision=decision if a=="citation_source" else "consistent") for i,a in expected])
            write_json(self.root/"owners.json",finding_owners(inv,{},expected,submitted=[self.item]))
            write_json(self.root/"candidate.json",value)
            self.assertEqual(transport.preflight_review_candidate(self.root,"candidate.json")["ok"],accepted)
            result = Result(value,session_id="TEST",synthetic=True)
            if accepted:
                validate_part(task,result,ctx)
            else:
                with self.assertRaises(ContractError):
                    validate_part(task,result,ctx)

    def test_unavailable_requires_exact_log_and_is_not_a_primary_document(self):
        validate({"uses":[self.item]},SCHEMAS["citation_sources"])
        actual=validate_documentary_uses([self.use],[self.item],self.root)
        self.assertEqual(list(actual),[self.item["source_file"]])
        self.assertTrue(access_limit(self.item))
        saved={"inventory":{"result":{"data":{"citation_uses":[self.use]}}},
               "citations":{"manifest":{"files":tree_manifest(self.root)},"artifact":str(self.root)}}
        view=citation_materials(saved,[self.item])
        self.assertEqual((view["skipped"],view["documents"]),(1,0))
        self.assertEqual(view["rows"][0]["material"],"access_log")
        with self.assertRaises(ContractError):
            check_source(dict(self.item,source_status="verified",edition_access=None),self.root)
        self.path.write_text("substituted")
        with self.assertRaises(ContractError):
            validate_documentary_uses([self.use],[self.item],self.root)
        self.item.pop("edition_access")
        self.assertFalse(access_limit(self.item))

    def test_preprint_fallback_and_formal_priority_per_work(self):
        item=self.item
        access=item["edition_access"]
        self.path=self.path.with_name("preprint.txt")
        self.path.write_text("Synthetic earlier edition")
        item.update(source_status="verified",source_file="citation-sources/preprint.txt")
        access.update(selected="preprint",preprint="available")
        check_source(item,self.root)
        second=deepcopy(item)
        second.update(id="v",external="work-2")
        second["edition_access"].update(selected="published",published="available")
        with self.assertRaises(ContractError):
            check_choices([item,second],[self.use,dict(self.use,id="v",external="work-2")])
        access.update(published="available")
        with self.assertRaises(ContractError):
            check_source(item,self.root)
        access.update(selected="published",preprint="not_consulted")
        check_source(item,self.root)
        access.update(published="unavailable",selected="unavailable")
        with self.assertRaises(ContractError):
            check_source(item,self.root)

    def test_edition_binding_is_by_bytes_and_work(self):
        first = self.path.with_name("a.txt")
        second = self.path.with_name("b.txt")
        first.write_text("Same paper")
        second.write_text("Substituted contents")
        def selected(key, path):
            return dict(self.item, id=key, external=key, source_status="verified",
                        source_file="citation-sources/"+path.name,
                        edition_access=dict(self.item["edition_access"], published="available",selected="published"))
        uses = [dict(self.use, id=k, external=k) for k in ("u","v")]
        rows = [selected("u",first), selected("v",second)]
        with self.assertRaisesRegex(ContractError,"Inconsistent edition"):
            validate_documentary_uses(uses,rows,self.root)
        second.write_bytes(first.read_bytes())
        self.assertEqual(len(validate_documentary_uses(uses,rows,self.root)), 2)

    def test_independent_judgment_matrix_and_partial_assignment(self):
        from mathpaperverifier.core.source_access import CITATION_ASPECTS, citation_review_issues
        def errors(use, source, decisions, **kwargs):
            rows = [dict(item="u", aspect=a, decision=d, reason="Synthetic reason.") for a,d in decisions.items()]
            return {issue for _, issue, _ in citation_review_issues([use],[source],rows,**kwargs)}
        proof = dict(self.use, role="proof")
        available = dict(self.item, source_status="verified", edition_access={"selected":"preprint"})
        na = dict.fromkeys(CITATION_ASPECTS,"not_applicable")
        self.assertEqual(errors(proof,available,na),set(CITATION_ASPECTS))
        self.assertEqual(errors(self.use,self.item,na),{"citation"})
        self.assertEqual(errors(proof,self.item,na),set(CITATION_ASPECTS)-{"citation_source"})
        self.assertEqual(errors(proof,available,{"citation_source":"valid"},assigned={("u","citation_source")}),set())
        self.assertFalse(errors(proof,available,dict.fromkeys(CITATION_ASPECTS,"consistent")))
        self.assertEqual(errors(self.use,available,dict(na,citation="consistent")),{"citation_source"})

    def test_log_is_never_offered_as_a_historical_text(self):
        from mathpaperverifier.components.literature_revision import stage_primary_documents
        from mathpaperverifier.core.contracts import load_json, write_json
        from mathpaperverifier.core.policy import literature_document
        write_json(self.root/"controller-context.json", {"inputs":{"intake":{"manifest_sha256":"edition"}}})
        manifest=tree_manifest(self.root)
        name=self.item["source_file"]
        packet={"uses":[self.item],"documents":{name:manifest[name]["sha256"]}}
        saved={"artifact":str(self.root),"manifest":{"files":manifest},"result":{"data":packet}}
        dest=self.root/"worker"
        dest.mkdir()
        context=SimpleNamespace(inputs={"citation_sources":saved,"intake":{"manifest":{"sha256":"edition"}}},
                                config={"check_novelty":False},work=dest)
        self.assertEqual(stage_primary_documents(context,search=True),[])
        self.assertEqual(load_json(dest/"source-access-limits.json")[name]["external"],["work-1"])
        for path in (self.path,dest/"source-access-limits.json"):
            with self.assertRaises(ContractError):
                literature_document(path.parent,path.name)
        self.path.write_text("changed")
        with self.assertRaises(ContractError):
            stage_primary_documents(context,search=True)

    def test_no_access_does_not_waive_operating_mathematics(self):
        use=dict(self.use,role="proof",premises=["p"],context=[],step="s1")
        app=dict(self.item,decision="applicable",premises=[{"id":"p","goal":"P","proof":"hp","outcome":"proved"}],
                 conclusion={"goal":"Q","proof":"hq","outcome":"proved"})
        self.assertTrue(list(citation_evidence_conflicts({"citation_uses":[use]},[app],[])))

    def source_records(self):
        graph=inventory()
        graph.update(citation_uses=[self.use],contributions=[])
        parts={key:review(key) for key in ("graph_review","statement_review","proof_review","final_review")}
        source_check={"item":"u","aspect":"citation_source","decision":"not_applicable","reason":"No text."}
        parts["final_review"]["checks"].append(source_check)
        parts["final_review"]["checks"].extend(
            dict(source_check, aspect=a, decision="consistent" if a=="citation" else "not_applicable",
                 reason="Background only.") for a in ("citation","citation_premises","citation_consequence"))
        parts.update({k:{"ok":True,"checked_certificates":[]} for k in
                      ("interface_checks","proof_checks","citation_checks","historical_checks","inventory_checks")})
        parts.update(intake={"source_mode":"tex"},inventory=graph,edition_review={"pages":[]},
                     citations={"uses":[self.item],"mappings":[{"node":"T","status":"proved"},
                                {"node":"D","status":"defined"}],"repairs":[]},
                     literature={"claims":[],"problem_reviews":[],"comparisons":[]},
                     change_impact={"baseline":None,"sha256":"fixture"},report_draft={"interface_revisions":[]},
                     revision_review={"plan_sha256":"fixture","decisions":[]})
        records={k:{"artifact":str(self.root),"result":{"synthetic":True,"outcome":"complete","data":v}}
                 for k,v in parts.items()}
        return records, source_check

    def test_final_reader_must_disclose_limit_without_forging_a_pass(self):
        records, source_check = self.source_records()
        decision=final_decision(records)
        self.assertEqual(decision["status"],"interim")
        self.assertFalse(decision["dimensions"]["all_source_texts_checked"])
        self.assertEqual(decision["source_notices"][0]["edition"],"unavailable")
        self.assertFalse([row for row in decision["next_steps"] if row["kind"].startswith("citation")])
        source_check["decision"]="consistent"
        self.assertIn("citation_access",{row["kind"] for row in final_decision(records)["next_steps"]})

        text=self.path.with_name("paper.txt")
        text.write_text("Test edition, theorem one.")
        self.item.update(source_status="verified",source_file="citation-sources/paper.txt")
        self.item["edition_access"].update(selected="preprint",preprint="available")
        source_check.update(decision="not_applicable",reason="No source judgment.")
        incomplete=final_decision(records)
        self.assertFalse(incomplete["dimensions"]["all_source_texts_checked"])
        self.assertIn("citation_source",{row["kind"] for row in incomplete["next_steps"]})
        source_check.update(decision="valid",reason="Reviewed the synthetic source.")
        complete=final_decision(records)
        self.assertTrue(complete["dimensions"]["all_source_texts_checked"])
        self.assertEqual(complete["status"],"interim")  # Synthetic evidence never authorizes acceptance.

    def test_abstract_and_metadata_never_count_as_text_even_after_positive_review(self):
        records, check = self.source_records()
        check.update(decision="consistent", reason="Confirmed the limited record.")
        self.item.update(source_status="verified", source_file="citation-sources/source.txt")
        self.item["edition_access"].update(selected="published", published="available")
        self.path.with_name("source.txt").write_text("Archived record.")
        for locator, kind in [("Publisher-deposited abstract at message.abstract", "abstract"),
                              ("Metadata only, DOI record", "record")]:
            self.item["source_locator"] = locator
            decision = final_decision(records)
            self.assertFalse(decision["dimensions"]["all_source_texts_checked"])
            self.assertEqual(decision["source_notices"][0]["material"], kind)
            self.assertFalse(any(r["kind"].startswith("citation_") for r in decision["next_steps"]))

    def test_one_finding_cannot_close_two_negative_source_judgments(self):
        from mathpaperverifier.components.scheduled_review import validate_part, blank_review
        from mathpaperverifier.core.contracts import Result, Task
        from fixture_support import span
        records, _ = self.source_records()
        def payload(key):
            return records[key]["result"]["data"]
        self.item.pop("edition_access")
        self.item.update(source_status="verified", source_file="citation-sources/book.txt")
        self.path.with_name("book.txt").write_text("Synthetic edition.")
        payload("inventory")["citation_uses"].append(dict(self.use, id="v"))
        payload("citations")["uses"].append(dict(self.item, id="v", source_status="incorrect"))
        review = payload("final_review")
        checks = [dict(c, item=i, decision="invalid" if c["aspect"]=="citation_source" else c["decision"])
                  for c in review["checks"] if c["item"]=="u" for i in ("u","v")]
        finding = dict(id="err-v", kind="citation", scope="source", claim="Error at v", node="T",
                       use="v", source=span(4), component=None, step=None, contribution=None, certificate=None)
        value = dict(blank_review(), verdict="completed_with_findings", checks=checks, findings=[finding])
        task = Task("final_review/citation_sources", "fixture", 5, role="final_review",
                    options={"final_part":"citation_sources"})
        ctx = SimpleNamespace(inputs={k:records[k] for k in ("inventory","citations")}, work=self.root)
        part = Result(value, session_id="test", synthetic=True)
        with self.assertRaisesRegex(ContractError, "u.*citation_source"):
            validate_part(task, part, ctx)
        review.update(value)
        def missing():
            return [r["item"] for r in final_decision(records)["next_steps"] if r["kind"]=="uncovered_finding"]
        self.assertEqual(missing(), [{"item":"u", "aspect":"citation_source"}])
        value["findings"].append(dict(finding, id="err-u", use="u", claim="Error at u"))
        validate_part(task, part, ctx)
        self.assertEqual(missing(), [])

    def test_negative_premise_and_consequence_need_their_own_certificates(self):
        from mathpaperverifier.core.review_findings import uncovered
        use = dict(self.use, role="proof", premises=["p"])
        inputs = {"inventory":{"result":{"data":{"citation_uses":[use]}}}}
        finding = dict(kind="citation", use="u", node="T", scope="citation", certificate="use:u:premise:p")
        value = {"findings":[finding], "checks":[dict(item="u", aspect=a, decision="invalid")
                 for a in ("citation_premises","citation_consequence")]}
        self.assertEqual(list(uncovered("final_review", value, inputs)), [("u","citation_consequence")])
        value["findings"].append(dict(finding, certificate="use:u:conclusion"))
        self.assertEqual(list(uncovered("final_review", value, inputs)), [])
        finding["node"] = "D"
        self.assertEqual(list(uncovered("final_review", value, inputs)), [("u","citation_premises")])

    def test_proof_errors_are_bound_per_step_before_and_after_confirmation(self):
        from mathpaperverifier.core.policy import validate_review_disposition
        from mathpaperverifier.core.review_findings import uncovered
        checks = [dict(item="T/a/"+s, aspect="original_step", decision="gap") for s in ("s/1", "s/2")]
        finding = dict(id="one", node="T/a", step="s/1", kind="proof", scope="proof_step")
        value = dict(verdict="completed_with_findings", findings=[finding], checks=checks)
        with self.assertRaisesRegex(ContractError, "s/2"):
            validate_review_disposition("proof_review", value)
        value["findings"].append(dict(finding, id="two", step="s/2"))
        validate_review_disposition("proof_review", value)
        self.assertEqual(list(uncovered("proof_review", value, confirmed={"two"})), [("T/a/s/1","original_step")])
        self.assertEqual(list(uncovered("proof_review", value, confirmed={"one","two"})), [])

    def test_closed_findings_do_not_excuse_an_unresolved_mandatory_judgment(self):
        from mathpaperverifier.core.policy import validate_review_disposition
        for decision in ("not_applicable", "unresolved"):
            value = dict(verdict="completed_with_findings", findings=[dict(node="D", kind="statement")],
                         checks=[dict(item="T", aspect="direct", decision=decision)])
            with self.assertRaises(ContractError):
                validate_review_disposition("statement_review", value)

