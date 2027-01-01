"""Operating-system waits must not turn suspension into mathematical rework."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mathpaperverifier.core.contracts import load_json
from mathpaperverifier.runtime.process import execute
from mathpaperverifier.runtime.power import keep_awake
from mathpaperverifier.runtime.process import run_independent
from mathpaperverifier.runtime.process_slots import ProcessSlots, launch_scope
from mathpaperverifier.runtime.timing import process_usage, suspended


class RuntimeClocks(unittest.TestCase):
    def test_unresponsive_launcher_and_disappearing_process_have_bounded_cleanup(self):
        import signal
        import subprocess
        from mathpaperverifier.runtime.process import _stop_group
        from mathpaperverifier.core.contracts import ProcessFailure
        child = Mock(pid=17)
        delay = subprocess.TimeoutExpired("fixture", .1)
        with patch("mathpaperverifier.runtime.process.os.killpg") as send:
            saved = {}
            child.wait.side_effect = [delay, -9]
            _stop_group(child, saved, grace=.1)
            self.assertEqual(saved["stop_signals"], ["SIGTERM", "SIGKILL"])
            self.assertEqual(send.call_args.args, (17, signal.SIGKILL))
            child.wait.side_effect = [delay, delay]
            with self.assertRaises(ProcessFailure):
                _stop_group(child, saved, grace=.1)
            self.assertIn("cleanup_error", saved)
            send.side_effect = ProcessLookupError()
            child.wait.side_effect = [0,0]
            _stop_group(child, {}, grace=.1)

    def test_poll_error_stops_real_synthetic_subprocess_and_writes_receipt(self):
        def interrupted():
            raise RuntimeError("synthetic cancellation check")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(RuntimeError,"synthetic cancellation"):
                execute([sys.executable,"-c","import time; time.sleep(60)"], root, root / "log",
                        timeout=3, cancelled=interrupted)
            record = load_json(root / "log/receipt.json")
            self.assertIsNotNone(record["ended"])
            self.assertLess(record["exit_code"],0)
            self.assertIn("SIGTERM",record["stop_signals"])

    def test_no_progress_separates_failed_root_from_waiting_consumers(self):
        from mathpaperverifier.presentation import waiting_on
        def job(name, state, deps, error=None):
            return dict(id=name, state=state, spec=dict(dependencies=deps), attempt=None, result={}, error=error)
        blocked = waiting_on([job("input","done",[]),job("graph","blocked",["input"],"missing"),
                              job("proof","pending",["graph","input","absent"]),job("ready","pending",[])])
        self.assertEqual([r["job"] for r in blocked["roots"]],["graph","ready"])
        self.assertEqual(blocked["roots"][0]["reason"],"missing")
        self.assertEqual(blocked["prerequisites"],{"proof":{"graph":"blocked","absent":"missing"}})

    def test_nested_managed_launches_share_the_actual_process_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = []
            def record(kind, payload):
                events.append({"kind": kind, "payload": {"attempt": "attempt", "job": "audit", **payload}})

            limiter = ProcessSlots(2)
            token = launch_scope.set((limiter, 0, root, record))
            try:
                def run_one(index, cancelled):
                    return execute([sys.executable, "-c", "import time; time.sleep(.2)"],
                                   root, root / str(index), timeout=3, cancelled=cancelled)

                operations = [lambda cancelled, index=index: run_one(index, cancelled) for index in range(5)]
                receipts = run_independent(operations, lambda: False)
            finally:
                launch_scope.reset(token)
            usage = process_usage(events, {}, {}, max(row["ended"] for row in receipts) + 1)
            self.assertEqual((usage["launched"], usage["finished"], usage["peak"]), (5, 5, 2))
            self.assertGreater(usage["roles"]["audit"]["longest_queue_seconds"], .15)

    def test_suspend_uses_paired_clocks_within_each_executor_session(self):
        def stamp(session, elapsed, awake, at):
            return {"at": at, "payload": {"clock_session": session, "clock": {"elapsed": elapsed, "awake": awake}}}

        events = [stamp("a", 100, 60, 1000), stamp("a", 400, 65, 1300), stamp("b", 900, 70, 1800),
                  stamp("b", 905, 75, 1805)]
        self.assertEqual(suspended(events), [{"from": 1000, "through": 1300, "suspended_seconds": 295}])
        self.assertIsNone(suspended([{"at": 1, "payload": {"active": []}}]))

    def test_wall_clock_jump_does_not_timeout_an_active_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stamps = iter([1_000.0, 100_000.0])
            with patch('mathpaperverifier.runtime.process.time.time', side_effect=lambda: next(stamps)):
                receipt = execute([sys.executable, '-c', 'import time; time.sleep(.15)'], root, root / 'receipt', timeout=2)
            self.assertFalse(receipt['timeout'])
            self.assertEqual(receipt['exit_code'], 0)
            self.assertEqual(receipt['elapsed_wall_seconds'],99_000.0)
            self.assertLess(receipt['elapsed_seconds'],2)
            self.assertEqual(receipt['clock'],'time.monotonic')

    def test_idle_assertion_is_process_scoped_and_released(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            process = Mock(pid=12345)
            process.poll.return_value = None
            events = []
            with patch('mathpaperverifier.runtime.power.sys.platform','darwin'), \
                 patch('mathpaperverifier.runtime.power.shutil.which',return_value='/usr/bin/caffeinate'), \
                 patch('mathpaperverifier.runtime.power.subprocess.Popen',return_value=process) as launch:
                with keep_awake(root,True,lambda kind,value:events.append(kind)):
                    self.assertTrue(load_json(root/'power-assertion.json')['active'])
                self.assertFalse(load_json(root/'power-assertion.json')['active'])
            self.assertEqual(launch.call_args.args[0],['/usr/bin/caffeinate','-i','-w',str(os.getpid())])
            process.terminate.assert_called_once()
            self.assertEqual(events,['power_assertion','power_assertion_released'])
