"""Local workbench controls, restricted inputs, and independent revision evidence."""
import base64
import io
import json
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase
from unittest.mock import patch
import zipfile

from mathpaperverifier.web.intake import import_project, unpack, main_file
from mathpaperverifier.web.workspace import Workspace, request_options
from mathpaperverifier.web.server import make_server
from mathpaperverifier.core.contracts import ContractError, digest, load_json, write_json
from mathpaperverifier.core.policy import challenge_evidence
from mathpaperverifier.components.library_scope import search_roots
from mathpaperverifier.core.store import Store
from mathpaperverifier.assistant import bound_context
from mathpaperverifier.web.media import MediaIndex
from mathpaperverifier.core.files import file_binding
from mathpaperverifier.readmodel import selection
from test_pipeline_013 import PAPER, SUPPORT
from browser.workbench_fixture import MOCK_MANAGER, machine_only


def packet(name, data):
    return {"name":name,"data":base64.b64encode(data).decode()}


def archive(entries):
    binary=io.BytesIO()
    with zipfile.ZipFile(binary, "w") as z:
        for name,data in entries:
            z.writestr(name,data)
    return packet("source.zip",binary.getvalue())


class Controls(TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        (self.home/"manage.py").write_text(MOCK_MANAGER)
        self.ws=Workspace(self.home)
        self.addCleanup(self.ws.close)
        self.enterContext(patch("mathpaperverifier.web.workspace.request_options",machine_only))
        self.request={"title":"A web task","workers":4,"manuscript":archive([("src/main.tex",PAPER),("src/support.tex",SUPPORT)])}

    def test_unsafe_uploads_are_rejected(self):
        link=zipfile.ZipInfo("pointer")
        link.external_attr=(stat.S_IFLNK | 0o777)<<16
        for i, items in enumerate([
                [("../outside.tex","x")],[("/root.tex","x")],[("X.tex","a"),("x.tex","b")],
                [("nested/.env","a")],[("x.exe","a")],[(link,"outside")],[("..\\outside.lean","x")],
                [("paper.tex","x"),("./paper.tex","y")],[("a/../b.tex","x")]]):
            with self.subTest(items=items),self.assertRaises(ContractError):
                unpack(archive(items),self.home/f"case{i}")
        self.assertFalse((self.home/"outside.tex").exists())

    def test_ambiguous_entry_and_nested_projects(self):
        src=self.home/"tmp"
        files=unpack(archive([("./a.tex",PAPER),("./b.tex",PAPER),("__MACOSX/._junk","x")]),src)
        with self.assertRaises(ContractError):
            main_file(src,files)
        self.assertEqual(main_file(src,files,"a.tex"),"a.tex")
        with self.assertRaises(ContractError):main_file(src,files,"../x.tex")
        lean=archive([("release/lean-toolchain","pin"),("release/lake-manifest.json","{}"),
                      ("release/lakefile.lean","import Lake"),("release/.lake/not-frozen.lean","example : True := by trivial")])
        project=import_project(lean,self.home)
        self.assertEqual(project.name,"release")
        self.assertFalse((project/".lake").exists())

    def test_web_form_cannot_override_executor_and_must_trust_external_lake(self):
        form=request_options({"title":"t","agent_component":"untrusted","codex":{"executable":"malicious"},"plugins":["x"]})
        self.assertEqual(form["codex"],dict(model="gpt-6.2-sol",reasoning_effort="high"))
        self.assertNotIn("plugins",form)
        for key in ("workers","model"):
            with self.assertRaises(ContractError):request_options({"title":"t",key:"-bad\ntokens"})
        with self.assertRaisesRegex(ContractError,"authorize"):self.ws.prepare(dict(self.request,mode="external"))
        with self.assertRaises(ContractError): self.ws.prepare(dict(self.request,mode="scoped",targets=[]))

    def test_prepare_freezes_attachments_without_starting_a_model(self):
        response=self.ws.prepare(dict(self.request,pdf=packet("reading.pdf",b"%PDF-1.4\n")))
        self.assertFalse(response["started"])
        self.assertEqual(response["nodes"],2)
        run=self.ws.get(response["id"])
        req=load_json(run/"request.json")
        self.assertEqual(req["source_mode"],"tex")
        self.assertEqual((run/"inputs/manuscript/reading.pdf").read_bytes(),b"%PDF-1.4\n")
        self.assertEqual(Store(run).attempts(),[])
        self.assertEqual(self.ws.listing()[0]["nodes"],2)
        self.assertEqual(Workspace(self.home).get(response["id"]),run)
        self.assertEqual(self.ws.control(dict(id=response["id"],action="plan"))["plan"],response["plan"])
        with self.assertRaises(ContractError):
            self.ws.control(dict(id=response["id"],action="publish"))
        with self.assertRaises(ContractError):
            self.ws.recheck(dict(id=response["id"],binding="stale"))
        self.assertEqual(Store(run).attempts(),[])

    def test_reader_question_on_provisional_graph_keeps_context_local(self):
        response=self.ws.prepare(self.request)
        run=self.ws.get(response["id"])
        graph=load_json(run/"graphs/initial.json")
        main, support=graph["nodes"]
        packet, supplements=bound_context(run,selection(run)[2],support["id"],include_supplements=True)
        self.assertTrue(packet["provisional_graph"])
        self.assertEqual([r["id"] for r in packet["source_items"]],[support["id"]])
        self.assertFalse(supplements)
        packet, supplements=bound_context(run,None,main["id"],include_supplements=True)
        self.assertEqual(supplements[packet["supplement_files"][support["id"]]]["item"]["id"],support["id"])
        self.assertNotIn("source",packet["source_items"][1])
        with self.assertRaises(ContractError):bound_context(run,None,"nonexistent")

    def test_historical_task_is_readable_but_not_runnable(self):
        response=self.ws.prepare(self.request)
        run=self.ws.get(response["id"])
        old=self.home/"old"
        # Simulate a legacy run missing plan.json in a disposable test copy.
        import shutil
        shutil.copytree(run,old,ignore=shutil.ignore_patterns("plan.json"))
        archived=Workspace(self.home,[old])
        self.addCleanup(archived.close)
        key=archived.ident(old)
        self.assertIn(key,archived.read_only)
        for action in ("start","resume","pause","export","plan","snapshot"):
            with self.assertRaisesRegex(ContractError,"read-only"):
                archived.control(dict(id=key,action=action))

    def test_web_control_rejects_foreign_origins_and_missing_task_key(self):
        from http.client import HTTPConnection
        server=make_server(self.ws,0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def call(method,route,headers):
            conn=HTTPConnection("127.0.0.1", server.server_port,timeout=5)
            try:
                conn.request(method,route,headers=headers,body='{}' if method=="POST" else None)
                reply=conn.getresponse()
                return reply.status,json.loads(reply.read())
            finally:
                conn.close()
        self.assertEqual(call("GET","/api/tasks",{"Host":"evil.invalid"})[0],403)
        ok,body=call("GET","/api/tasks",{})
        self.assertEqual(ok,200)
        headers={"Content-Type":"application/json","Origin":self.ws.url.rstrip("/")}
        self.assertEqual(call("POST","/api/control",headers)[0],403)
        headers["X-Task-Key"]=body["token"]
        self.assertEqual(call("POST","/api/control",{**headers,"Origin":"https://invalid.invalid"})[0],403)
        self.assertEqual(call("POST","/api/control",headers)[0],422)

    def test_shared_lean_basis_does_not_enumerate_previous_manuscripts(self):
        (self.home/"FormalizationBase.lean").write_text("import Mathlib")
        (self.home/"projects.json").write_text("{}")
        (self.home/"Papers").mkdir()
        (self.home/"Papers/Old.lean").write_text("-- never search")
        self.assertEqual(search_roots({"path":str(self.home),"name":"formalization_base"}),["FormalizationBase.lean"])

    def test_receipt_bound_page_is_rejected_after_change_or_invalidation(self):
        entry=self.home/"img.png"
        entry.write_bytes(b"\x89PNG\r\n\x1a\n"+b"\0"*8+b"\0\0\0\x10\0\0\0\x19")
        pdf=self.home/"edition.pdf"
        pdf.write_bytes(b"test")
        data={"pdf":"edition.pdf","pdf_sha256":file_binding(pdf)["sha256"],"pages":["img.png"]}
        record=dict(artifact=str(self.home),manifest={"files":{"img.png":file_binding(entry)},"sha256":"receipt"},result={"data":data})
        jobs=[{"id":"tex_preview","state":"done","artifact_manifest":{"sha256":"receipt"}}]
        with patch.object(Store,"completed",return_value={"tex_preview":record}) as provider:
            m,view=MediaIndex(self.home),{}
            m.attach(view,jobs)
            link=view["pdf_pages"]["edition.pdf"][0]
            self.assertEqual((link["width"],link["height"]),(16,25))
            self.assertEqual(m.get(link["url"])[0],entry.read_bytes())
            entry.write_bytes(b"changed")
            with self.assertRaises(ContractError):m.get(link["url"])
            provider.return_value={}
            with self.assertRaises(ContractError):m.get(view["pdfs"]["edition.pdf"]["url"])
            with self.assertRaises(ContractError):m.get("/api/media/../input")

    def test_recheck_is_scoped_and_must_have_fresh_independent_evidence(self):
        question={"node":"N","parent_binding":"origin","intent":"repair","question":"Did the proof change?"}
        def result(*aspects):
            return {"result":{"data":{"checks":[dict(item="N",aspect=a,decision="consistent",reason="Evidence for "+a) for a in aspects]}}}
        inputs={"inventory":{"result":{"data":{"nodes":[{"id":"N","scope_role":"target","kind":"lemma"}]}}},
                "statement_review":result("direct","round_trip"),"proof_review":result("original_proof","proof_route")}
        answer=challenge_evidence(inputs,question)
        self.assertFalse(answer["missing"])
        self.assertEqual(answer["request_sha256"],digest(question))
        inputs["proof_review"]["result"]["reused_items"]=[{"node":"sibling"}]
        self.assertFalse(challenge_evidence(inputs,question)["missing"])
        inputs["proof_review"]["result"]["reused_items"].append({"node":"N"})
        self.assertIn("proof_review/fresh",challenge_evidence(inputs,question)["missing"])
        inputs["statement_review"]["result"]["data"]["checks"].pop()
        self.assertIn("statement_review/round_trip",challenge_evidence(inputs,question)["missing"])

    def test_controller_version_mismatch_does_not_fake_a_successful_start(self):
        task=self.ws.prepare(self.request)
        with patch.object(self.ws,"controller",{"sha256":"another-version"}):
            self.ws.cache.clear()
            row=self.ws.listing()[0]
            self.assertTrue(row["other_controller"])
            with patch("mathpaperverifier.cli.spawn") as start:
                with self.assertRaisesRegex(ContractError,"controller version"):
                    self.ws.control({"id":task["id"],"action":"resume"})
                start.assert_not_called()
        with patch("mathpaperverifier.web.workspace.pending",return_value={"only_blocker":True}):
            with patch("mathpaperverifier.cli.spawn") as start:
                with self.assertRaisesRegex(ContractError,"literature comparison"):
                    self.ws.control({"id":task["id"],"action":"resume"})
                start.assert_not_called()

    def test_pending_document_does_not_hide_other_ready_work(self):
        from mathpaperverifier.runtime.pending_evidence import pending,comparison_rows,JOB
        from unittest.mock import Mock
        hold={"pending":[{"item":"claim/prior","aspect":aspect} for aspect in ("prior_statement","prior_proof")],
              "rows":4,"findings":[{"node":"X","use":"use42","component":"prior:claim/prior"}]}
        self.assertEqual(len(comparison_rows(hold,"X")),2)
        self.assertFalse(comparison_rows(hold,"unrelated"))
        job=lambda name,state,deps:{"id":name,"state":state,"spec":{"dependencies":deps},
                                    "result":{},"error":None,"attempt":"current"}
        jobs=[job(JOB,"blocked",[]),job("acceptance","pending",[JOB])]
        store=Mock()
        store.jobs.return_value=jobs
        with patch("mathpaperverifier.runtime.pending_evidence.notice",return_value=hold):
            card=pending(store)
            self.assertTrue(card["only_blocker"])
            self.assertEqual((card["node"],card["citation"],card["open"]),("X","use42",2))
            jobs.append(job("proof","pending",[]))
            self.assertFalse(pending(store)["only_blocker"])
            hold["findings"].append({"node":"Y","use":"cite2","component":"prior:claim/prior"})
            self.assertIsNone(pending(store)["node"])

    def test_only_new_files_are_supplied_as_reference_evidence(self):
        from mathpaperverifier.runtime.pending_evidence import additions, check_supplement
        edition={"entrypoint":"main.tex","pdf":None,"source_mode":"tex"}
        old={"main.tex":{"sha256":"frozen"}}
        parent={"binding":{"source":{"files":old}},"request":edition}
        selected={"files":{**old,"lit/source.pdf":{"sha256":"journal"}}}
        self.assertEqual(check_supplement(parent,selected,edition),["lit/source.pdf"])
        for bad in ({"files":{}},{"files":{"main.tex":{"sha256":"edited"}}}):
            with self.assertRaises(ContractError): check_supplement(parent,bad,edition)
        with self.assertRaises(ContractError):
            check_supplement(parent,selected,dict(edition,pdf="lit/source.pdf"))
        write_json(self.home/"bindings.json",{"source":selected})
        for key in ("baseline/manuscript/main.tex","manuscript/main.tex","manuscript/lit/source.pdf"):
            f=self.home/"inputs"/key
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_text("evidence")
        rows=additions(self.home)
        self.assertEqual([(r["file"],r["sha256"]) for r in rows],[("lit/source.pdf","journal")])
        self.assertTrue(Path(rows[0]["path"]).is_file())

    def test_historical_supplement_needs_each_new_assigned_comparison(self):
        keys=[{"item":"claim/prior","aspect":aspect}for aspect in ("prior_statement","prior_proof")]
        issue={"node":"N","intent":"supplement","question":"Check the journal.","parent_binding":"version",
               "pending_comparisons":keys}
        def result(*aspects):
            return {"result":{"data":{"checks":[dict(item="N",aspect=a,decision="consistent",reason="Evidence")for a in aspects]}}}
        inputs={"inventory":{"result":{"data":{"nodes":[{"id":"N","scope_role":"target","kind":"lemma"}]}}},
                "statement_review":result("direct","round_trip"),"proof_review":result("original_proof","proof_route")}
        check=lambda:challenge_evidence(inputs,issue)["missing"]
        self.assertIn("final_review/fresh_prior",check())
        rows=[dict(keys[0],decision="consistent",reason="Verified p. 1")]
        inputs["final_review"]={"attempt":"current","manifest":{"sha256":"receipt"},"result":{"data":{"checks":rows}}}
        self.assertEqual(check(),["final_review/claim/prior/prior_proof"])
        rows.append(dict(keys[1],decision="unresolved",reason="No proof."))
        self.assertTrue(check())
        rows[1].update(decision="consistent",reason="Verified p. 2")
        self.assertFalse(check())
        rows.append(rows[-1])
        self.assertTrue(check())
        rows.pop()
        issue["related_citations"]=[{"item":"use","node":"context","external":"journal"}]
        self.assertIn("final_review/use/citation_source",check())
        rows.append(dict(item="use",aspect="citation_source",decision="consistent",reason="Journal, p. 8."))
        inputs["citations"]={"attempt":"cited","manifest":{"sha256":"source"},"result":{}}
        self.assertIn("final_review/use/citation_source",check())
        inputs["inventory"]["result"]["data"]["citation_uses"]=[dict(id="use",node="context",external="journal")]
        self.assertFalse(check())
        inputs["citations"]["result"]["origin"]={"kind":"inherited"}
        self.assertIn("citations/fresh_source",check())
        inputs["final_review"]["result"]["origin"]={"kind":"inherited"}
        self.assertIn("final_review/fresh_prior",check())
