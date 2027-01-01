"""Exercise a missed overlap with local source bytes only, never a real agent."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fixture_support import inventory
from mathpaperverifier.components import late_registry, support_draft, working_statements
from mathpaperverifier.core.contracts import Context, ContractError, Task, digest, load_json, write_json
from mathpaperverifier.core.files import freeze_tree, tree_manifest


class LateRegistry(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        old=base/"primary"
        self.source=old/"project"
        self.source.mkdir(parents=True)
        self.lean=self.source/"Main.lean"
        self.lean.write_text("-- mpv:node D\ndef D (n : Nat) : Prop := n = n\n"
                             "-- mpv:node T\ntheorem T (n : Nat) : D n := rfl\n")
        self.work=base/"work"
        self.work.mkdir()
        self.registry=inventory()
        self.lead={"available":True,"continuous":True,"intake_sha256":"I",
                   "explicit_mapping":False, "acceptance_inherited":False,"source_only":True,
                   "native_response_complete":True, "draft_recovered":False}
        self.result={"data":self.lead, "session_id":"synthetic-unit-fixture"}
        self.primary={"attempt":"p","result":self.result, "artifact":str(old),"manifest":{"sha256":"P"}}
        self.refresh()
        inputs={"primary_draft":self.primary, "intake":{"manifest":{"sha256":"I"}},
                "inventory":{"attempt":"v","result":{"data":self.registry},"manifest":{"sha256":"V"}},
                "inventory_checks":{"attempt":"c","result":{"data":{"ok":True}}}}
        cfg={"author_mode":"continuous","execution":"pipelined","fresh_manuscript":True,
             "author_continuation":{"previous_attempt":"p","session_id":self.result["session_id"],
                                    "primary_draft_sha256":"P"}}
        self.ctx=Context(base,self.work,"working",cfg,inputs,lambda:False,lambda *_:None)

    def refresh(self):
        record=tree_manifest(self.source)
        self.lead.update(project_sha256=digest(record),files=[{"file":"draft-sources/Main.lean",
                                                             "sha256":record["Main.lean"]["sha256"]}])
        self.primary["manifest"]["files"]={"draft-sources/Main.lean":record["Main.lean"]}

    def test_program_recovers_names_once_and_never_publishes_approval(self):
        pending=support_draft.unfinished(self.ctx)
        self.assertEqual(pending["reasons"],["late_registry"])
        self.assertEqual(pending["late_registry"]["unmapped_steps"],1)
        freeze_tree(self.source,self.work/"project")
        write_json(self.work/"unfinished-source.json",pending)
        task=Task("working_draft","lean.support-draft",3,role="working_draft",options={"resume_unfinished":True})
        seed=working_statements.seed_continued_index(task,self.ctx)
        self.assertEqual(seed["nodes"],2)
        self.assertFalse(seed["acceptance_inherited"])
        self.assertFalse((self.work/"working-statements.json").exists())
        self.assertEqual(load_json(self.work/"continued-index.json")["inventory_sha256"],"V")
        (self.work/"project/Main.lean").write_text("def changed := 42")
        with self.assertRaises(ContractError):
            late_registry.seed(self.ctx)

    def test_never_start_after_freeze_or_on_other_modes_or_unverified_bytes(self):
        with patch("mathpaperverifier.core.store.Store") as store:
            store.return_value.completed.return_value={"graph_review":{"attempt":"done"}}
            self.assertIsNone(support_draft.open_work(self.ctx))
        for field,value in (("execution","sequential"),("execution","external"),("execution","legacy"),
                            ("provisional_continuation",True),("fresh_manuscript",False),
                            ("author_continuation",{})):
            other=replace(self.ctx,config={**self.ctx.config,field:value})
            self.assertIsNone(support_draft.unfinished(other))
        self.result["synthetic"]=True
        self.assertIsNone(support_draft.unfinished(self.ctx))
        self.result["synthetic"]=False
        self.lean.write_text(self.lean.read_text()+"-- a different snapshot\n")
        self.assertIsNone(support_draft.unfinished(self.ctx))

    def test_no_return_for_a_fully_annotated_project(self):
        self.lean.write_text(self.lean.read_text().replace("-- mpv:node T",
            "-- mpv:goal local:reflexivity\ntheorem f (n : Nat) : n = n := rfl\n"
            "-- mpv:node T\n-- mpv:step T s1 Reflexivity."))
        self.refresh()
        self.assertIsNone(support_draft.unfinished(self.ctx))
