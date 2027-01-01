"""A clean compiler exit can coexist with an invalid proof-index submission."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
from unittest import TestCase
from mathpaperverifier.core.contracts import write_json

spec = spec_from_file_location("mpv_measure",Path(__file__).resolve().parents[1]/"scripts"/"measure_pipeline.py")
measure = module_from_spec(spec)
spec.loader.exec_module(measure)


class CompilerCounts(TestCase):
    def test_distinguishes_rejected_candidate_and_uncertain_legacy_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def event(num, **flags):
                return {"kind": "author_file_check", "payload": {
                    "file": "A.lean", "attempt": "c"*32,
                    "receipt": f"author-feedback/{num:032x}/receipt.json",
                    "ok": False, "build_reused": False, "build_seconds": 2, **flags}}
            events = [event(1), event(2), event(3), event(4, compiler_ok=True, candidate_check_ok=False),
                      event(5, compiler_ok=False, first_error_family="types"), event(5,compiler_ok=False),
                      event(6, compiler_ok=True, source_changed=True),
                      event(7, compiler_ok=True, ok=True, build_reused=True)]
            for i, code in enumerate([1,0]):
                payload = events[i]["payload"]
                receipt = root/"artifacts"/payload["attempt"]/payload["receipt"]
                receipt.parent.mkdir(parents=True)
                write_json(receipt, {"exit_code":code,"timeout":False,"interrupted":False})
            report = measure.compile_feedback(events,root)
            totals = report["observed"]
            self.assertEqual(totals["failed"],2)
            self.assertEqual(totals["clean_build_unready"],3)
            self.assertEqual(totals["unknown_exit"],1)
            self.assertEqual(totals["executed"],6)
            self.assertEqual(totals["build_seconds"],12)
            self.assertEqual(totals["cache_hits"],1)
            self.assertEqual(totals["candidate_check_rejected"],1)
            self.assertEqual(totals["changed_during_build"],1)
            self.assertEqual(len(report["failures"]),2)
            self.assertEqual(totals["passed"]+totals["failed"]+totals["unknown_exit"],totals["executed"])

    def test_prior_logs_require_identical_controller_recovery_and_attempts(self):
        from unittest.mock import patch
        from mathpaperverifier.core.contracts import digest, ContractError
        with tempfile.TemporaryDirectory() as tmp:
            previous, current = Path(tmp).resolve()/"old", Path(tmp).resolve()/"current"
            previous.mkdir()
            current.mkdir()
            request = {"paper":"trusted"}
            for folder in (previous,current):
                write_json(folder/"request.json",request)
            parent = {"request_sha256":digest(request),"source":"S","controller":{"sha256":"a"}}
            write_json(previous/"bindings.json",parent)
            record = {"controller":"b","source":str(previous),"original_binding":digest(parent),
                      "original_controller":"a"}
            current_binding = {**parent,"controller":{"sha256":"b"},"literature_drain":{"sha256":digest(record)}}
            write_json(current/"literature-drain.json",record)
            write_json(current/"bindings.json",current_binding)
            row = {"id":"c"*32,"state":"interrupted","inputs_sha256":"fixed"}
            other = {"id":"d"*32,"state":"done"}
            with patch.object(measure,"Store") as store:
                store.return_value.attempts.return_value = [row,other]
                self.assertEqual(measure.recovered_logs(current,[previous]),{row["id"]:previous})
                self.assertEqual(measure.recovered_logs(current,[]),{})
                store.return_value.attempts.side_effect = [[row],[dict(row,inputs_sha256="changed")]]
                with self.assertRaises(ContractError):
                    measure.recovered_logs(current,[previous])
                write_json(previous/"request.json",{"paper":"wrong"})
                with self.assertRaises(ContractError):
                    measure.recovered_logs(current,[previous])
            receipt="author-feedback/"+32*"b"+"/receipt.json"
            path=previous/"work"/row["id"]/receipt
            path.parent.mkdir(parents=True)
            write_json(path, {"exit_code":0,"timeout":False,"interrupted":False})
            events=[{"kind":"author_file_check","payload":{"attempt":row["id"],"build_seconds":5,
                    "build_reused":False,"receipt":receipt,"file":"A.lean","ok":False}}]
            self.assertEqual(measure.compile_feedback(events,current)["observed"]["unknown_exit"],1)
            self.assertEqual(measure.compile_feedback(events,current,{row["id"]:previous})["observed"]["passed"],1)

    def test_scheduler_fanout_does_not_become_math_issues(self):
        work={"kind":"rework","seq":7,"at":1,"payload":{
            "target":"author","affected":list(range(43)),"reopened":{"a":{"state":"done"},"b":{"state":"running"}},
            "review":{"mathematical_rework_nodes":["A","B","C"],
                      "mathematical_rework_nodes_by_category":{"proof":["B","C"],"statement":["A"]}}}}
        out = measure.rework_cases([{"kind":"other"},work])[0]
        self.assertEqual(out["affected_tasks"],43)
        self.assertEqual(out["prior_states"],{"done":1,"running":1})
        self.assertEqual(out["mathematical_items"],["A","B","C"])
        self.assertEqual(out["items_by_category"]["proof"],["B","C"])
