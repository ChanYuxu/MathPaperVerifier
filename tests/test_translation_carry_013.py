from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fixture_support import inventory
from mathpaperverifier.core.contracts import Context, POLICY, Task
from mathpaperverifier.core.environment import integrated_review_matches, review_inputs_match
from mathpaperverifier.core.review_reuse import plan, combine
from mathpaperverifier.core.translation_carry import closed_premises
from mathpaperverifier.project import code_manifest


def record(data, role=None, *, options=None, sid=None):
    return {"result":{"data":data, "session_id":sid, "outcome":"complete"},
            "spec":{"role":role,"options":options or {}}, "manifest":{"sha256":"sealed"}, "attempt":"old-check"}


class Reading(unittest.TestCase):
    def setUp(self):
        inv=inventory()
        binding={"statement":"S","statement_code":"s","local_goals":{"G":"goal"},
                 "environment":{"sha256":"environment"},"proof":"proof","proof_code":"p"}
        pins={"schema":"compiled-review-inputs/1","build_config":"build","nodes":{
            "T":{"interface":"type","proof":"term","context":"open","status":"proved","repairs":{}}}}
        self.before={"ok":True,"node_bindings":{"T":binding}, "review_inputs":pins,
                     "open_contexts":[{"goal":"G","premise":"P"}],
                     "checked_certificates":[{"id":"G","outcome":"proved","goal":"stmt","proof":"ok"}]}
        self.after=deepcopy(self.before)
        self.after["open_contexts"]=[]
        self.after["checked_certificates"].append({"id":"context:G:P","outcome":"proved","goal":"H","proof":"hp"})
        self.after["review_inputs"]["nodes"]["T"]["context"]="closed"
        self.previous={"checks":[{"item":"T","aspect":"round_trip","decision":"consistent"}],
                       "verdict":"passed","findings":[],"repair_decisions":[],"proof_assessments":[]}
        self.original={"translations":[{"node":"T","meaning":"A"}],"local_translations":[{"id":"G","meaning":"B"}]}
        self.translation=deepcopy(self.original)
        self.task=Task("round","codex.exec",3,role="statement_review",
                       options={"statement_review_part":"round_trip","target_nodes":["T"]})
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        (self.root/"inputs/manuscript").mkdir(parents=True)
        self.prior={"policy":POLICY,"binding":{"controller":code_manifest()},"request":{"pdf":None},
                    "source":"inputs/manuscript","inventory":deepcopy(inv),"local_review_finished_event":18,
                    "records":{"round":record(self.previous,"statement_review",options=deepcopy(self.task.options),sid="independent"),
                               "interface_checks":record(self.before), "backtranslation":record(self.original,sid="blind")}}
        current={"inventory":record(inv),"interface_checks":record(self.after,sid="author"),
                 "backtranslation":record(self.translation,sid="blind")}
        self.ctx=Context(self.root,self.root,"now",{"pdf":None},current,lambda:False,lambda *_:None)

    def dispatch(self):
        with patch("mathpaperverifier.core.review_reuse.local_review_epoch",return_value=(True,(self.root,self.prior))):
            return plan(self.task,self.ctx)

    def test_only_a_reading_survives_closed_premises(self):
        reuse=self.dispatch()
        self.assertEqual(reuse["fresh"],[])
        result=combine(self.task,None,reuse)
        self.assertEqual(result.data["checks"],self.previous["checks"])
        self.assertEqual(result.reused_items[0]["round_trip_only"]["closed_uses"],1)
        self.assertEqual(result.reused_items[0]["session_id"],"independent")
        for role in ["statement_review","proof_review"]:
            self.assertFalse(review_inputs_match(self.before,self.after,"T",role))
            self.assertFalse(integrated_review_matches(self.before,self.after,"T",role))
        self.task.options["statement_review_part"]="direct"
        self.assertIsNone(self.dispatch())

    def test_incomplete_or_changed_closures_fail_closed(self):
        for edit in (lambda x:x["checked_certificates"].pop(),
                     lambda x:x["checked_certificates"].append(x["checked_certificates"][-1]),
                     lambda x:x["checked_certificates"][-1].update(id="context:G:other"),
                     lambda x:x["checked_certificates"][-1].update(outcome="refuted"),
                     lambda x:x["checked_certificates"][0].update(proof="different"),
                     lambda x:x.update(ok=False),lambda x:x.pop("open_contexts"),
                     lambda x:x["open_contexts"].append({"goal":"G","premise":"P"}),
                     lambda x:x["review_inputs"].update(build_config="other"),
                     lambda x:x["node_bindings"]["T"].update(statement_code="changed"),
                     lambda x:x["review_inputs"]["nodes"]["T"].update(repairs={"r":"proof"}),
                     lambda x:x["review_inputs"]["nodes"]["T"].update(proof="different"),
                     lambda x:x["review_inputs"]["nodes"]["T"].update(interface="different")):
            with self.subTest(edit=edit):
                edited=deepcopy(self.after)
                edit(edited)
                self.assertIsNone(closed_premises(self.before,edited,"T"))

    def test_blind_text_independence_and_challenges_still_apply(self):
        for translation in ({"local_translations":[]},{"local_translations":self.original["local_translations"]*2},
                            {"translations":[{"node":"T","meaning":"changed"}]},
                            {"local_translations":[{"id":"G","meaning":"changed"}]}):
            with patch.dict(self.translation,translation):
                self.assertIsNone(self.dispatch())
        with patch.dict(self.ctx.config,review_request={"node":"T"}):
            self.assertIsNone(self.dispatch())
        with patch.dict(self.previous,proof_assessments=[{"node":"T"}]):
            self.assertIsNone(self.dispatch())
        with patch.dict(self.previous,verdict="completed_with_findings"):
            self.assertIsNone(self.dispatch())
        with patch.dict(self.prior["records"]["round"]["result"],session_id="author"):
            self.assertIsNone(self.dispatch())
        with patch.dict(self.prior,local_review_finished_event=None):
            self.assertIsNone(self.dispatch())
        with patch.dict(self.prior["records"]["round"]["spec"]["options"],statement_review_part="direct"):
            self.assertIsNone(self.dispatch())
        self.ctx.config["rework"]=[{"event":20,"target":"round","review":{"mathematical_rework_nodes":["T"]}}]
        self.assertIsNone(self.dispatch())
