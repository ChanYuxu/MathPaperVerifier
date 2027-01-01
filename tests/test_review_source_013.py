from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import copy
import json

from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.pipeline import review_source as reader


class ReviewSource(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run=Path(tmp.name)
        self.owner="node/branch/statement:N"
        self.check="node/branch/statement_check:N"
        self.options={"capability":"lean.audit","layout_phase":"statement","paper_batch":True,
                      "project_job":self.owner,"target_nodes":["N"]}
        def job(key,role=None,options=None,dependencies=()):
            return {"id":key,"state":"done","spec":{"id":key,"role":role,"options":options or {},
                    "dependencies":dependencies}}
        self.jobs=[job("inventory"),job("intake"),job("graph_review"),
            job(self.owner,"statements",{"paper_batch":True,"target_nodes":["N"]},["intake","inventory","graph_review"]),
            job(self.check,None,self.options,[self.owner])]
        self.saved={}
        self.source=self.run/self.owner/"project"
        self.source.mkdir(parents=True)
        (self.source/"Prelude.lean").write_text("def A := 1\n")
        (self.source/"lean-toolchain").write_text("test")
        (self.source/".env").write_text("private")
        (self.source/"task.json").write_text("local")
        for j in self.jobs:
            key=j["id"]
            root=self.run/key
            deps=[]
            value={}
            if key=="inventory":
                value={"nodes":[{"id":"N"}]}
            if key==self.owner:
                value={"project":"project"}
                deps=["intake","graph_review","inventory"]
            if key==self.check:
                value={"mappings":[{"node":"N"}],"ok":True,"source_manifest":tree_manifest(self.source)}
                deps=["intake","inventory",self.owner]
            result={"data":value}
            write_json(root/"component-result.json",result)
            inputs={k:{"attempt":self.saved[k]["attempt"],"manifest_sha256":self.saved[k]["manifest"]["sha256"]}
                    for k in deps}
            write_json(root/"controller-context.json",{"task":j["spec"],"inputs":inputs})
            files=tree_manifest(root)
            self.saved[key]={"manifest":{"files":files,"sha256":digest(files)},"artifact":str(root),
                             "result":result,"attempt":key+"-a"}

    def test_no_unmerged_blend_or_unchecked_work(self):
        self.assertEqual(reader.paper_pair(self.jobs,None),(self.owner,self.check))
        for key in ("inventory","intake","graph_review",self.owner,self.check):
            j=[x if x["id"]!=key else {**x,"state":"running"} for x in self.jobs]
            self.assertIsNone(reader.paper_pair(j,None))
        for extra in ("delivery","statements","proofs","citations"):
            self.assertIsNone(reader.paper_pair(self.jobs+[{"state":"done","id":extra}],None))
        self.assertIsNone(reader.paper_pair(self.jobs,{"spec":{"options":{"phase":"statement"}}}))
        j=copy.deepcopy(self.jobs[-1])
        j["id"]="node/other/statement_check:N"
        self.assertIsNone(reader.paper_pair(self.jobs+[j],None))

    def test_proof_shard_marked_paper_batch_cannot_displace_checked_statement_source(self):
        writer=copy.deepcopy(self.jobs[-2])
        writer["id"]="node/p/proof:eq"
        writer["spec"].update(role="proofs",dependencies=[self.owner])
        writer["spec"]["options"]["target_nodes"]=["eq"]
        check=copy.deepcopy(self.jobs[-1])
        check["id"]="node/p/proof_check:eq"
        check["spec"]["dependencies"]=[writer["id"]]
        check["spec"]["options"].update(project_job=writer["id"],layout_phase="proof",target_nodes=["eq"])
        self.assertEqual(reader.paper_pair(self.jobs+[writer,check],None),(self.owner,self.check))
        pending=copy.deepcopy(self.jobs[-2])
        pending.update(id="node/p/statement:N2",state="pending")
        self.assertIsNone(reader.paper_pair(self.jobs+[pending],None))

    def test_different_source_inventory_does_not_inherit_a_check(self):
        self.assertTrue(reader.choose(self.saved,self.owner)[1]["ok"])
        self.saved["inventory"]["attempt"]="replacement"
        with self.assertRaises(ContractError):
            reader.choose(self.saved,self.owner)

    def test_archive_and_rendering_share_one_checked_edition(self):
        with patch("mathpaperverifier.readmodel.selected",return_value=(self.saved,self.owner,"rev")), \
                patch("mathpaperverifier.readmodel.selection",return_value=({},None,"rev")) as select:
            pair=reader.archive(self.run,"rev")
            self.assertEqual(reader.archive(self.run,"rev"),pair)
            with ZipFile(BytesIO(pair)) as z:
                self.assertEqual(sorted(z.namelist()),["project/Prelude.lean","project/lean-toolchain","review.json"])
                item=json.loads(z.read("review.json"))
                self.assertEqual(item["reader_binding"],"rev")
                self.assertFalse(item["portable_build_verified"] or item["acceptance"])
                self.assertEqual(z.read("project/Prelude.lean"),(self.source/"Prelude.lean").read_bytes())
            with self.assertRaises(ContractError):
                reader.archive(self.run,"old")
            select.return_value=({},None,"superseded")
            with self.assertRaises(ContractError):
                reader.archive(self.run,"rev")
            select.return_value=({},None,"rev")
            (self.source/"Prelude.lean").write_text("def A := 2")
            with self.assertRaises(ContractError):
                reader.archive(self.run,"rev")

    def test_integrated_candidate_never_displays_the_previous_phases_receipt(self):
        example={"proofs":{"result":{"data":{}}},"interface_checks":{"result":{"data":{"ok":True}}}}
        self.assertEqual(reader.choose(example,None),("proofs",{},"proofs"))
        self.saved["acceptance"]={}
        self.assertIsNone(reader.source_info(self.saved,self.owner,{"ok":True},"batch",{},"rev"))


    def test_auto_diagnostic_uses_exact_owner_and_preserves_unaccepted_flag(self):
        key, audit, kind=reader.choose(self.saved,self.owner)
        m=tree_manifest(self.source)
        view=reader.source_info(self.saved,key,audit,kind,m,"rev")
        self.assertFalse(view["acceptance"])
        self.assertEqual(view["audit"]["attempt"],self.saved[self.check]["attempt"])
        self.assertEqual(view["audit"]["manifest_sha256"],self.saved[self.check]["manifest"]["sha256"])
        changed={**audit,"proof_steps":[{"step":"s1"}]}
        identity=reader.audit_identity(self.saved[self.check],changed)
        self.assertNotEqual(identity["correspondence_sha256"],view["audit"]["correspondence_sha256"])
        self.assertNotEqual(reader.audit_identity(self.saved[self.check],{**audit,"checked_certificates":["new"]}),
                            view["audit"])
        del self.saved[self.check]
        self.saved[key]["result"]["data"]["audit"]=audit
        chosen,merged,kind=reader.choose(self.saved,key)
        self.assertEqual(kind,"merge")
        self.assertEqual(reader.source_info(self.saved,chosen,merged,kind,m,"next")["audit"]["attempt"],
                         self.saved[key]["attempt"])

    def test_relocation_never_packages_a_verdict_or_claims_delivery(self):
        from mathpaperverifier.components.portable import make_archive
        from mathpaperverifier.components.lean import run_audit
        from mathpaperverifier.core.contracts import ContractError
        with self.assertRaises(ContractError):
            run_audit(None,None,[],[],None,replay=False,archive_overrides={})
        project=self.run/"source"
        project.mkdir()
        (project/"Test.lean").write_text("theorem test : True := trivial")
        directory=self.run/"temporary"
        make_archive(project,directory,under_review=True)
        with ZipFile(directory/"lean-project.zip") as bundle:
            self.assertIn("interim source",bundle.read("REPRODUCE.md").decode())
            self.assertNotIn("The delivery includes",bundle.read("REPRODUCE.md").decode())
            self.assertNotIn("release.json",bundle.namelist())
