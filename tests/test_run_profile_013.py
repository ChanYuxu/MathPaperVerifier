"""Accounting views count wall-clock unions and never promote a partial run."""
import sys
from pathlib import Path
from unittest import TestCase

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from render_profile import partition, trace, span, count
from mathpaperverifier.core.contracts import ContractError


class TimeProfile(TestCase):
    def test_groups_preserve_simultaneous_continuations_and_restarts(self):
        rows=[dict(job="a",step=2,started=0,ended=6),
              dict(job="b",step=2,started=3,ended=9),
              dict(job="c",step=3,started=4,ended=7),
              dict(job="a",step=2,started=11,ended=13)]
        self.assertEqual(partition(rows,[],"step"),
                         {2:{"busy":11,"alone":8},3:{"busy":3,"alone":0}})
        self.assertEqual(partition(rows,[],"job")["a"],{"busy":8,"alone":5})
        self.assertEqual(partition(rows,[{"from":1,"through":3,"suspended_seconds":1}],"step")[2],
                         {"busy":10,"alone":7})
        # One worker finishes exactly when its successor starts.
        self.assertEqual(partition([dict(step=1,started=1,ended=2),
                                    dict(step=1,started=2,ended=3)],[],"step")[1]["alone"],2)

    def test_refuse_missing_end_and_unsafe_display_labels(self):
        for end in (None,1):
            with self.assertRaises(ContractError):
                partition([dict(step=1,started=2,ended=end)],[],"step")
        label=trace([dict(job='"><script>',state="done",started=5,ended=12)],0,30)
        self.assertNotIn("<script>",label)
        self.assertIn("&lt;script&gt;",label)
        self.assertEqual(span(3607),"01:00:07")
        self.assertEqual(count(None),"—")
        self.assertEqual(count(0),"0")

    def test_distinguish_task_overlap_from_new_sessions_and_handled_merges(self):
        from measure_pipeline import parallel_evidence
        from render_profile import execution_evidence
        def observed(name,start,end,sid,**kwargs):
            return dict(job=name,started=start,ended=end,session_id=sid,**kwargs)
        records=[observed("primary_draft",0,7,"writer"),observed("other",2,5,"coauthor"),
                 observed("check",3,9,"critic"),observed("primary_draft",8,11,"writer"),
                 observed("check",0,11,"previous",inherited=True),observed("check",0,11,"synthetic",synthetic=True),
                 observed("check",2,None,"waiting")]
        jobs=[dict(id="other",spec=dict(role="proofs")),dict(id="check",spec=dict(role="proof_review")),
              dict(id="merge",spec=dict(component="nodes.merge",stage=4),state="done"),
              dict(id="abandoned",spec=dict(component="nodes.merge",stage=4),state="pending")]
        result=parallel_evidence(records,jobs,[dict(through=5,suspended_seconds=1,**{"from":4})])
        self.assertEqual(result["observed_session_ids"],4)
        self.assertEqual(result["peak_observed_tasks"],3)
        self.assertEqual(result["interval_seconds"]["author_reader"],4)
        self.assertEqual(result["interval_seconds"]["multiple_authors"],2)
        self.assertEqual(result["current_proof_merge_jobs"],["merge"])
        self.assertEqual(result["excluded"],{"no_complete_interval":1})
        html=execution_evidence({"concurrency":result,"dependency_chain":{"attempts":[{"job":"<script>"}]}})
        self.assertNotIn("<script>",html)
        self.assertIn("&lt;script&gt;",html)

