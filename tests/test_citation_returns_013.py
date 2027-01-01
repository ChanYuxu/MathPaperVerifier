"""A background source return reopens one source family, not every bibliography row."""
from contextlib import chdir
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest

from fixture_support import inventory, project
from mathpaperverifier.core.contracts import Context, ContractError, Result, Task, digest, write_json
from mathpaperverifier.core.files import freeze_tree
from mathpaperverifier.core.store import Store
from mathpaperverifier.components.citation_sources import prepare_partial_packet, join_partial_packet
from mathpaperverifier.components.citation_returns import JOB, open_sources, reference, review_return
from mathpaperverifier.components.scheduled_review import RECEIPT, blank_review, plan_for, retained_rows


class ScopedReturn(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=Store(self.root)
        self.author=Task("citations","fixture",4,role="citations")
        self.reader=Task(JOB,"fixture",5,role="final_review",options={"final_part":"citation_sources"})
        self.db.initialize([self.author,self.reader])
        cfg={"scope":"whole-paper","targets":[]}
        write_json(self.root/"request.json",cfg)
        self.request=digest(cfg)
        bases={name:{"attempt":name,"manifest":{"sha256":name},"result":asdict(Result({}))}
               for name in ("inventory","intake","proofs","proof_checks","citation_sources")}
        reg=inventory()
        reg.update(citation_uses=[],external_results=[])
        bases["inventory"]["result"]["data"]=reg
        bases["intake"]["result"]["data"]["files"]={"article.tex":"frozen"}
        bases["citation_sources"]["result"]["data"]["ready"]=False
        first=self.root/"first"
        first.mkdir()
        with chdir(first): self.payload=project("proofs")
        self.payload["uses"]=[]
        for key,source in [("u1","book"),("u2","book"),("u3","other")]:
            reg["external_results"].append({"id":key,"version":"first"})
            reg["citation_uses"].append({"id":key,"node":"D" if key!="u3" else "T","external":key,
                "role":"background","bibliographic_source":source,"source":{"file":"paper.tex","start_line":12}})
            relative=f"citation-sources/{key}.txt"
            path=first/relative
            path.parent.mkdir(exist_ok=True)
            path.write_text(key+" unique document")
            self.payload["uses"].append({"id":key,"external":key,"decision":"background",
                "source_status":"verified","source_file":relative,"source_locator":"page 3",
                "premises":[],"conclusion":None,"result_declaration":None,
                "conditional_parameters":[],"reason":"Provenance only."})
        self.saved=self.commit(first,self.author,bases,Result(self.payload,session_id="author"))
        reviewed={k:bases[k] for k in ("intake","inventory","proof_checks")}
        reviewed["citations"]=self.saved
        out=self.root/"return"
        out.mkdir()
        self.context=Context(self.root,out,"next",cfg,bases,lambda:False,lambda *args:None)
        self.review_context=replace(self.context,inputs=reviewed)
        _,self.units,self.keys=plan_for(self.reader,self.review_context)
        self.answers={**blank_review(),"verdict":"needs_revision","findings":[
             {"use":"u1","kind":"citation","scope":"source","node":"D","claim":"Unconfirmed numbering",
              "source":{"file":"paper.tex","start_line":12}}],
             "checks":[{"item":k,"aspect":a,"decision":"unresolved" if (k,a)==("u1","citation_source")
                       else "consistent", "reason":"Check actual edition."}
                      for u in self.units.values() for k,a in u["rows"]]}
        self.basis={"part":"citation_sources","bindings":self.keys,"localized_document_rework":True,
                    "citation_rechecks":["u1","u2"]}
        self.review=self.commit(self.root/"review",self.reader,reviewed,
                                Result(self.answers,outcome="needs_revision",session_id="independent",
                                       rework_category="citation"))
        self.context.config={**cfg,"rework":[{"target":"citations",
            "review":{"task":JOB,"artifact":self.review["artifact"],
                      "manifest_sha256":self.review["manifest"]["sha256"]}}]}

    def commit(self,work,task,inputs,result):
        refs={k:reference(v) for k,v in inputs.items()}
        aid=self.db.claim(task,refs)
        write_json(work/"controller-context.json",{"task":task.json(),"inputs":refs,
                   "context":{"request_sha256":self.request}})
        write_json(work/"component-result.json",asdict(result))
        if task==self.reader:
            self.basis["producers"]={k:{"attempt":aid,"session_id":"independent"}for k in self.keys}
            write_json(work/RECEIPT,self.basis)
        dest=self.root/"artifacts"/aid
        manifest=freeze_tree(work,dest)
        self.db.commit(task,aid,result,dest.relative_to(self.root).as_posix(),manifest)
        return {"attempt":aid,"artifact":str(dest),"manifest":manifest,"result":asdict(result)}

    def test_preserve_the_actual_path_and_recheck_shared_bibliographic_source(self):
        packet=prepare_partial_packet(self.context)
        self.assertEqual(packet["return_scope"]["reopen"],["u1","u2"])
        self.assertEqual(packet["uses"],self.payload["uses"][2:])
        self.assertTrue((self.context.work/"citation-sources/u3.txt").is_file())
        self.assertFalse((self.context.work/"citation-sources/u2.txt").exists())
        with self.assertRaisesRegex(ContractError,"Every reopened source"):
            join_partial_packet(Result({**self.payload,"uses":self.payload["uses"][:1]},
                                       session_id="missing"),packet,self.context)
        value=Result({**self.payload,"uses":self.payload["uses"][:2]},session_id="new-source-check")
        join_partial_packet(value,packet,self.context)
        self.assertEqual(value.data,self.payload)
        kept,origins=retained_rows(self.reader,self.review_context,self.units,self.keys,synthetic=False)
        self.assertEqual(set(origins),{"u3"})
        self.assertEqual(len(kept),4)
        self.assertEqual(value.origin["records"][0]["session_id"],"author")

    def test_no_transfer_on_uncertain_targets_coverage_or_reused_scope(self):
        for change in ({"findings":[]},{"findings":[{"kind":"citation","scope":"report","use":"u1"}]},
                       {"checks":self.answers["checks"][:-1]}):
            self.assertEqual(open_sources(self.units,dict(self.answers,**change),self.basis),set(self.units))
        self.assertEqual(open_sources(self.units,self.answers,dict(self.basis,citation_rechecks=["u1"])),set(self.units))
        new=deepcopy(self.context.inputs)
        new["proof_checks"]["attempt"]="changed"
        self.assertIsNone(review_return(replace(self.context,inputs=new)))
        self.assertIsNone(review_return(replace(self.context,config=dict(self.context.config,adjudication=True))))
        cfg=deepcopy(self.context.config)
        cfg["rework"][0]["review"]["manifest_sha256"]="wrong-source"
        with self.assertRaises(ContractError): review_return(replace(self.context,config=cfg))

    def test_cross_role_repeat_is_adjudicated_not_marked_complete(self):
        from mathpaperverifier.core.citation_disputes import repeated
        from mathpaperverifier.core.disputes import conclude, validate_answer
        from mathpaperverifier.core.contracts import load_json
        task=Task("final_review/correspondence","fixture",5,role="final_review",
                  options={"final_part":"correspondence"})
        new=deepcopy(self.saved)
        new["attempt"]="author-return"
        new["result"]["session_id"]="next-author"
        new["result"]["data"]["uses"][0].update(source_locator="Updated locator",reason="Different synopsis.")
        ctx=replace(self.context,inputs={**self.review_context.inputs,"citations":new})
        refs={k:reference(v) for k,v in ctx.inputs.items()}
        second=Result(deepcopy(self.answers),outcome="needs_revision",session_id="other-reader",
                      rework_category="citation")
        linked=repeated(task,ctx,second,refs)
        self.assertEqual(linked["previous_review"],self.review["attempt"])
        self.assertEqual(set(linked["excluded_sessions"]),{"author","next-author","independent","other-reader"})
        directed=conclude(task,ctx,second,{},refs)
        self.assertTrue(directed.retry_self)
        self.assertEqual(directed.outcome,"needs_revision")
        decision=load_json(ctx.work/"revision-decision.json")
        self.assertEqual(decision["action"],"adjudicate")
        with self.assertRaisesRegex(ContractError,"new adjudicator"):
            validate_answer({},decision,Result({},session_id="independent"))
        self.assertIsNone(repeated(task,ctx,second,{**refs,"inventory":{"attempt":"stale"}}))
        bad=deepcopy(second)
        bad.data["findings"][0].update(scope="citation")
        self.assertIsNone(repeated(task,ctx,bad,refs))
        mixed=deepcopy(second)
        mixed.data["checks"].append(dict(item="u3",aspect="citation",decision="unresolved"))
        self.assertIsNone(repeated(task,ctx,mixed,refs))

    def test_cannot_modify_a_carried_document_or_inherit_its_judgment(self):
        packet=prepare_partial_packet(self.context)
        payload=deepcopy(self.payload)
        payload["uses"][2]["reason"]="edited"
        with self.assertRaisesRegex(ContractError,"citation changed"):
            join_partial_packet(Result(payload,session_id="new"),packet,self.context)
        with self.assertRaisesRegex(ContractError,"distinct"):
            join_partial_packet(Result(deepcopy(self.payload),session_id="author"),packet,self.context)
        (Path(self.saved["artifact"])/"citation-sources/u3.txt").write_text("wrong edition")
        with self.assertRaisesRegex(ContractError,"manifest changed"): review_return(self.context)

    def test_definitive_negative_author_packet_waits_for_new_primary_evidence(self):
        from mathpaperverifier.core.citation_disputes import remaining_source_questions
        from mathpaperverifier.core.disputes import conclude
        from unittest.mock import patch
        import shutil
        submit=Result(deepcopy(self.payload),session_id="author-next",outcome="needs_revision",
                      rework_category="citation")
        row=submit.data["uses"][0]
        row.update(source_status="unresolved",reason="Only the preprint was obtained.")
        original=Path(self.saved["artifact"])/row["source_file"]
        copy=self.context.work/row["source_file"]
        copy.parent.mkdir(parents=True)
        shutil.copyfile(original,copy)
        refs={k:reference(v) for k,v in self.context.inputs.items()}
        jobs=[{"id":"citations","state":"running","spec":{"dependencies":[]}},
              {"id":"citation_checks","state":"pending","spec":{"dependencies":["citations"]}}]
        with patch.object(Store,"jobs",return_value=jobs):
            pending=lambda:remaining_source_questions(self.context,submit,refs)
            self.assertFalse(pending()["accepted"])
            jobs.append({"id":"unrelated","state":"running","spec":{"dependencies":[]}})
            self.assertIsNone(pending())
            jobs.pop()
            row.update(source_status="verified")
            self.assertIsNone(pending())
            row.update(source_status="unresolved")
            copy.write_text("new primary document")
            self.assertIsNone(pending())
            shutil.copyfile(original,copy)
            blocked=conclude(self.author,self.context,submit,{},refs)
            self.assertEqual(blocked.outcome,"blocked")
            self.assertIn("u1",blocked.message)
            self.assertEqual(blocked.data,submit.data)

    def grouped_review(self):
        reply=deepcopy(self.answers)
        reply["findings"].append({**reply["findings"][0],"use":"u3","node":"T"})
        for check in reply["checks"]:
            if (check["item"],check["aspect"])==("u3","citation_source"):
                check["decision"]="unresolved"
        return reply

    def test_paired_pinpoints_match_exact_sets_only_and_still_need_fresh_rulings(self):
        from mathpaperverifier.core.citation_disputes import pinpoint
        inv=self.context.inputs["inventory"]["result"]["data"]
        group=self.grouped_review()
        original=pinpoint(group,inv,self.saved)
        self.assertEqual([x["use"] for x in original["occurrences"]],["u1","u3"])
        group["findings"].reverse()
        group["checks"].reverse()
        revised=deepcopy(self.saved)
        revised["result"]["data"]["uses"][2].update(reason="Explained the preprint",source_locator="p. 5")
        self.assertEqual(pinpoint(group,inv,revised),original)
        self.assertNotEqual(pinpoint(self.answers,inv,revised),original)
        revised["result"]["data"]["uses"][2]["source_file"]="citation-sources/u2.txt"
        self.assertNotEqual(pinpoint(group,inv,revised),original)
        revised["result"]["data"]["uses"][2]["decision"]="proved"
        self.assertIsNone(pinpoint(group,inv,revised))

    def test_partial_or_mixed_group_must_not_trigger_repetition(self):
        from mathpaperverifier.core.citation_disputes import pinpoint
        inv=self.context.inputs["inventory"]["result"]["data"]
        for change in ({"kind":"proof"},{"scope":"report"},{"source":None},
                       {"node":"D"},{"step":"new"},{"use":"unknown"},{"use":None}):
            with self.subTest(change=change):
                record=self.grouped_review()
                record["findings"][1].update(change)
                self.assertIsNone(pinpoint(record,inv,self.saved))
        record=self.grouped_review()
        record["findings"].pop()
        self.assertIsNone(pinpoint(record,inv,self.saved))
        record=self.grouped_review()
        record["checks"].append(dict(item="u3",aspect="proof",decision="unresolved"))
        self.assertIsNone(pinpoint(record,inv,self.saved))


class ReportDependency(unittest.TestCase):
    def test_only_a_named_shared_open_use_sequences_the_volatile_report(self):
        from unittest.mock import patch
        from mathpaperverifier.runtime.pending_evidence import report_dependency, sequence_report
        jobs=[{"id":"final_review/literature","state":"blocked"},
              {"id":"final_review/report","state":"pending"},
              {"id":JOB,"state":"running"}]
        payload={"uses":[{"id":"x"}],"citation_uses":[{"id":"x"}]}
        inputs={key:{"result":{"data":payload}} for key in ("inventory","citations","report_draft")}
        report,reader,other=(Task(job,"fixture",5) for job in ("final_review/report",JOB,"final_review/correspondence"))
        hold={"pending":[{"item":"lift/prior","aspect":"prior_proof"}],
              "findings":[{"component":"prior:lift/prior","node":"N","use":"x"}]}
        with patch("mathpaperverifier.runtime.pending_evidence.notice",return_value=hold):
            shared=report_dependency(None,jobs,inputs)
            self.assertEqual(shared,["x"])
            self.assertEqual(sequence_report([report,reader,other],set(),shared),[reader,other])
            self.assertEqual(sequence_report([report,other],{JOB},shared),[other])
            self.assertEqual(sequence_report([report,other],set(),shared),[report,other])
            hold["findings"][0]["use"]="elsewhere"
            self.assertEqual(report_dependency(None,jobs,inputs),[])
            self.assertEqual(sequence_report([report],{JOB},[]),[report])
            hold["findings"][0]["use"]="x"
            jobs[2]["state"]="done"
            self.assertEqual(report_dependency(None,jobs,inputs),[])
            jobs[2]["state"]="pending"
            jobs[0]["state"]="done"
            self.assertEqual(report_dependency(None,jobs,inputs),[])
