"""Replay connection delays without making a model request."""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase

from mathpaperverifier.runtime.capacity import FirstAction, RetryObserver, capacity_stats


class NetworkTiming(TestCase):
    log = ('2026-12-29T19:05:07.000000Z  WARN codex_core::responses_retry: retrying response stream '
           'turn_id=test request=Sampling retries=2 max_retries=5 delay=436ms error_kind="request_timeout"')
    notice = "Falling back from WebSockets to HTTPS transport. request timed out"

    def test_multiple_http_fallbacks_are_observations_not_model_invocations(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "stdout.jsonl"
            actions, fallback = [], []
            reader = FirstAction(p, actions.append, lambda: fallback.append(True))
            def row(t, m):
                return json.dumps({"type":"item.completed","item":{"type":t,"message":m}})+"\n"
            text = row("error", self.notice)
            p.write_text(text[:32])
            reader.poll()
            with p.open("a") as f:
                f.write(text[32:]+row("command_execution",self.notice)+row("agent_message","private")+text)
            reader.poll(final=True)
            reader.poll(final=True)
            self.assertEqual(actions, ["command_execution"])
            self.assertEqual(fallback, [True, True])
            self.assertFalse(reader.partial)
            observations = []
            p.write_text("User text "+self.log+"\n"+self.log+"\n")
            RetryObserver(p, observations.append).poll(final=True)
            self.assertEqual(len(observations),1)
            self.assertEqual(observations[0]["reason"],"request_timeout")
            self.assertAlmostEqual(observations[0]["seconds"],.436)

    def test_latency_overlaps_and_excludes_provider_backoff(self):
        def ev(kind, i, **fields):
            return {"kind":kind, "payload":{"job":"inventory", "name":"execution", "id":i, **fields}}
        events = [ev("managed_process_started",i,started=i+1,native=True,track_connection=True)
                  for i in range(3)]
        events += [ev("native_first_action",0,elapsed_seconds=119.1), ev("native_first_action",1,elapsed_seconds=116.4),
                   ev("native_request_timeout",0,seconds=.5), ev("native_transport_fallback",0),
                   ev("native_transport_fallback",0), ev("native_transport_fallback",1),
                   ev("native_request_timeout",99,seconds=7.)]
        rows = capacity_stats(events,150,alive=True)
        self.assertEqual(rows["notices"],0)
        self.assertEqual(rows["all_active_native_waiting_seconds"],0)
        v = rows["connections"]
        self.assertEqual((v["tracked"],v["actions_observed"],v["affected_processes"]), (3,2,2))
        self.assertEqual((v["timeout_retries"],v["https_fallbacks"]), (1,3))
        self.assertAlmostEqual(v["startup_union_seconds"],119.1)
        self.assertEqual(v["retry_delay_worker_seconds"],.5)
        self.assertIsNone(capacity_stats([],150)["connections"]["longest_startup_seconds"])
