"""Synthetic transport, actual tiny compiler fixtures and no native model execution."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_author_requests import fixture
from mathpaperverifier.components import author_compiler, author_feedback, author_wait, continuous
from mathpaperverifier.core.contracts import load_json,write_json
from mathpaperverifier.pipeline import controller


class FastFeedback(unittest.TestCase):
    def test_any_integrated_branch_requires_joint_rebuild(self):
        from mathpaperverifier.pipeline.candidate import branches_finished
        team={"groups":[{"state":"ready"}]}
        data={"core_proofs":team}
        self.assertFalse(branches_finished(data))
        team["groups"][0]["state"]="integrated"
        self.assertFalse(branches_finished(data))
        team["join_input_sha256"]="a"*64
        self.assertTrue(branches_finished(data))
        team["unresolved"]=True
        self.assertFalse(branches_finished(data))

    def test_isolated_scheduler_and_author_agree(self):
        self.assertTrue(controller.author_only({"execution":"pipelined"},{},"formalization"))
        self.assertTrue(controller.author_only({"execution":"sequential"},{},"verification"))
        self.assertFalse(controller.author_only({"execution":"pipelined"},{},"delivery"))
        self.assertFalse(controller.author_only({"execution":"sequential"},{"candidate_snapshot":{}},"delivery"))
        brief=continuous.author_brief(author_only=True)
        self.assertNotIn("author-board.json",brief)
        self.assertIn("build_wait",brief)
        self.assertLess(len(brief),len(continuous.author_brief()))

    def test_compact_feedback_reuses_only_unmodified_failure_and_keeps_original(self):
        with TemporaryDirectory() as tmp:
            run=Path(tmp).resolve()
            work=run/"work/test"
            project=fixture(work)
            write_json(run/"request.json",{"command_timeout_seconds":60})
            write_json(work/"controller-context.json",{"task":{"role":"proofs","id":"proof"}})
            author_compiler.prepare(work,project,30,lambda:False)
            source=project/"Main/Core.lean"
            source.write_text("def proofDraft : Nat := unknownName\n")
            def check(*,brief=True):
                return author_feedback.check_author_file(run,"test","Main/Core.lean",brief=brief)
            with patch.object(author_feedback,"Store") as store:
                store.return_value.attempt_current.return_value=True
                first=check()
                self.assertFalse(first["ok"])
                replay=check()
                self.assertFalse(replay["compiler_ran"])
                self.assertFalse(replay["ok"])
                self.assertEqual(replay["receipt"],first["receipt"])
                self.assertTrue(load_json(work/replay["details"])["diagnostics"])
                self.assertEqual(len(list((work/"author-feedback/observations").glob("*.json"))),1)
                retry=check(brief=False)
                self.assertNotEqual(retry["receipt"],first["receipt"])
                (work/retry["full_log"]).write_text("changed log")
                self.assertNotEqual(check()["receipt"],retry["receipt"])
                source.write_text("def proofDraft : Nat := 2\n")
                self.assertTrue(check()["ok"])

    def test_kernel_and_elaboration_are_visible_together(self):
        lines=author_feedback.timeout_summary({"file":"T.lean",
                "kernel_timeouts":[{"line":101,"declaration":"Paper.X"}],
                "elaboration_timeouts":[{"line":12,"heartbeats":77,"operation":"whnf"}]})
        self.assertIn("101 Paper.X kernel",lines[0])
        self.assertIn("77 heartbeats",lines[1])

    @unittest.skipUnless(shutil.which("node"),"Node required for native cell replay")
    def test_wait_one_launch_two_partial_reads_and_a_compiler_error(self):
        req={"incremental_lean_check":{"command":["driver","two words"]}}
        author_wait.attach(req,"primary_draft",60)
        js=req["build_wait"]["functions.exec"]
        script="""
let starts=0,reads=0,cmd;
const text=value=>console.log(JSON.stringify({value,starts,reads,cmd}));
const tools={exec_command:async x=>{starts++;cmd=x.cmd;return {session_id:7,output:'a'}},
write_stdin:async x=>{
 if(x.session_id!==7||x.chars!=="") throw Error("invalid request");
 return ++reads===1 ? {session_id:7,output:'b'} : {exit_code:1,output:'c'}
}};
"""
        proc=subprocess.run(["node","--input-type=module","-e",script+js],
                            capture_output=True,text=True,timeout=10,check=True)
        row=json.loads(proc.stdout)
        self.assertEqual((row["starts"],row["reads"]),(1,2))
        self.assertEqual(row["value"],{"exit":1,"output":"abc"})
        self.assertEqual(row["cmd"],"driver 'two words' --brief PaperOrder/File.lean")
        req={}
        author_wait.attach(req,"core_proof",60)
        self.assertIn("cd project && lake env lean",req["build_wait"]["functions.exec"])
