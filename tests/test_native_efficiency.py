"""Native start-up, source separation and capacity accounting checks."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mathpaperverifier.components.native_brief import first_turn, LIMIT, REVIEW_LIMIT
from mathpaperverifier.runtime.capacity import RetryObserver, capacity_stats, retry_record
from mathpaperverifier.runtime.process_slots import ProcessSlots


class AuthorBudget(unittest.TestCase):
    def test_only_elapsed_same_client_backoff_can_extend_a_soft_draft_limit(self):
        from mathpaperverifier.runtime.capacity import DraftBackoff
        b = DraftBackoff(100, 1900, 1200)
        for stamp,seconds in ((80,3000),(105,575),(205,200),(105,575),(1200,800)):
            b.observe({"at":stamp,"seconds":seconds})
        self.assertEqual(b.credit(0),0)
        self.assertEqual(b.credit(100),95)
        self.assertEqual(b.credit(1000),575)
        self.assertEqual(b.credit(1700),700)
        self.assertEqual(DraftBackoff(0,1200,1200).limit,0)
        self.assertEqual(DraftBackoff(0,10800,1200).limit,1200)

    def test_internal_limit_is_local_to_the_branch(self):
        from mathpaperverifier.runtime.process import draft_deadline, _evidence_limit
        self.assertIsNone(_evidence_limit.get())
        with self.assertRaisesRegex(ValueError,"stopped"):
            with draft_deadline(1600):
                self.assertEqual(_evidence_limit.get(),1600)
                raise ValueError("stopped")
        self.assertIsNone(_evidence_limit.get())


class NativeBrief(unittest.TestCase):
    def test_resume_contains_full_assignment_with_large_rework_but_no_extra_files(self):
        from mathpaperverifier.components.native_brief import AUTHOR_LIMIT
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            (work/"review-brief.json").write_text('"NEVER"')
            for role in ("statements", "proofs", "working_draft"):
                request={"task":{"role":role},"previous_attempts":[{"issue":"x"*LIMIT}]}
                text = first_turn(work, request, {}, "rules")
                packet = text.splitlines()[-1]
                self.assertEqual(json.loads(packet),{"request":request})
                self.assertLessEqual(len(packet.encode()), AUTHOR_LIMIT)
                request["previous_attempts"].append({"issue":"x"*LIMIT})
                fallback=first_turn(work,request,{},"rules")
                self.assertIn("Read request.json in full", fallback)
                self.assertNotIn("xxxx",fallback)

    def test_large_assignments_are_complete_and_distinct_from_blind_packets(self):
        from mathpaperverifier.core.files import file_binding
        from mathpaperverifier.components.native_brief import PAIR_LIMIT
        from mathpaperverifier.components.review_transport import checklist
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            def packet(request):
                encoded = first_turn(work, request, {}, "rules").splitlines()[-1]
                self.assertLessEqual(len(encoded.encode()), PAIR_LIMIT)
                return json.loads(encoded)
            name = "graph-brief.jsonl"
            title = {"checklist_sha256":checklist({("T","inventory")})["sha256"], "rows":1}
            req = {"task":{"role":"graph_review"}, "graph_brief":name, "graph_assignment":title}
            lines = [title,[1,"T","inventory"],{"source":"x"*REVIEW_LIMIT}]
            (work/name).write_text("".join(json.dumps(line)+"\n" for line in lines))
            self.assertEqual(packet(req)[name],lines)
            lines[1][1] = "another node"
            (work/name).write_text("".join(json.dumps(line)+"\n" for line in lines))
            self.assertNotIn(name, packet(req))
            pairs = "review-pairs.jsonl"
            (work/pairs).write_text(json.dumps(lines[-1])+"\n")
            req.update(task={"role":"proof_review"}, paired_review={"file":pairs,**file_binding(work/pairs)})
            self.assertEqual(packet(req)[pairs],[lines[-1]])
            req["task"]["role"] = "backtranslation"
            self.assertNotIn(pairs,packet(req))
            req["task"]["role"] = "proof_review"
            (work/pairs).write_text(json.dumps({"source":"z"*REVIEW_LIMIT}))
            self.assertNotIn(pairs,packet(req))
            (work/pairs).write_text(json.dumps({"source":"x"*PAIR_LIMIT}))
            req["paired_review"].update(file_binding(work/pairs))
            self.assertNotIn(pairs,packet(req))

    def test_graph_wire_shapes_only_use_room_left_after_evidence(self):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            request = {"task":{"role":"graph_review"},"review_brief":"review-brief.json"}
            (work/"review-brief.json").write_text('{"complete":true}')
            def first(schema):
                return json.loads(first_turn(work, request, schema, "rules").splitlines()[-1])
            self.assertEqual(first({"enum": ["X"]})["candidate_fields"]["root"], ["X"])
            large = first({"enum": ["X"*REVIEW_LIMIT]})
            self.assertNotIn("candidate_fields", large)
            self.assertTrue(large["review-brief.json"]["complete"])

    def test_complete_review_lines_and_oversized_record(self):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            lines = [{"line": 1}, ["mathematical " + "字"*18000], {"last": "x"}]
            (work / "graph-brief.jsonl").write_text("".join(
                json.dumps(line, ensure_ascii=False)+"\n" for line in lines))
            (work / "review-map.jsonl").write_text('[1,"T","statement"]\n')
            (work / "review-brief.json").write_text('{"rows":3}')
            request = {"task":{"role":"graph_review"}, "graph_brief":"graph-brief.jsonl",
                       "review_navigation":"review-map.jsonl", "review_brief":"review-brief.json"}
            first = first_turn(work,request,{},"rules").splitlines()[-1]
            self.assertLessEqual(len(first.encode()), REVIEW_LIMIT)
            parsed = json.loads(first)
            self.assertEqual(parsed["graph-brief.jsonl"],lines)
            self.assertEqual(parsed["review-map.jsonl"],[[1,"T","statement"]])
            (work/"graph-brief.jsonl").write_text(json.dumps({"large": "z"*REVIEW_LIMIT}))
            packet = json.loads(first_turn(work,request,{},"rules").splitlines()[-1])
            self.assertNotIn("graph-brief.jsonl",packet)
            self.assertIn("review-map.jsonl",packet)

    def test_attach_only_checked_worker_packets_and_one_final_view(self):
        from mathpaperverifier.core.files import file_binding
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            (work/"input-packets").mkdir()
            path = work / "input-packets/1.json"
            path.write_text('{"items":["ACTUAL"]}')
            req = {"task":{"role":"statement_review"}, "inputs":{"x":{"result_file":str(path),
                   "packet_sha256":file_binding(path)["sha256"]}}}
            self.assertIn("ACTUAL",first_turn(work,req,{},"rules"))
            path.write_text('{"items":["TAMPERED"]}')
            self.assertNotIn("TAMPERED",first_turn(work,req,{},"rules"))
            (work/"review-reading").mkdir()
            (work/"review-reading/index.json").write_text('{"full":"FALLBACK"}')
            path = work / "review-evidence.json"
            path.write_text('{"x":"FINAL"}')
            evidence = {"result_file":path.name, "sha256":file_binding(path)["sha256"],
                        "reading_index":"review-reading/index.json"}
            req = {"task":{"role":"final_review"}, "inputs":{"current_review_evidence":evidence}}
            first = first_turn(work,req,{},"rules")
            self.assertIn("FINAL",first)
            self.assertNotIn("FALLBACK",first)
            path.write_text(json.dumps({"large":"z"*REVIEW_LIMIT}))
            evidence["sha256"] = file_binding(path)["sha256"]
            self.assertIn("FALLBACK", first_turn(work,req,{},"rules"))

    def test_lean_only_packet_requires_blind_scope_and_exact_local_path(self):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            (work/"lean-only-packet.json").write_text('{"type":"COMPILED"}')
            (work/"translation-index.json").write_text('{"rows":["INDEX"]}')
            (work/"review-brief.json").write_text('{"secret":"NEIGHBOR"}')
            q = {"task":{"role":"backtranslation"}, "scope":"lean-only", "translation_index":"translation-index.json",
                 "inputs":{"interface_checks":{"packet_file":"lean-only-packet.json"}},"review_brief":"review-brief.json"}
            text = first_turn(work,q,{},"rules")
            self.assertIn("COMPILED",text)
            self.assertIn("INDEX",text)
            self.assertNotIn("NEIGHBOR",text)
            q["inputs"]["interface_checks"]["packet_file"] = "review-brief.json"
            text = first_turn(work,q,{},"rules")
            self.assertNotIn("NEIGHBOR",text)
            self.assertNotIn("COMPILED",text)
            q["inputs"]["interface_checks"]["packet_file"] = "lean-only-packet.json"
            (work/"lean-only-packet.json").rename(work/"old-packet.json")
            (work/"lean-only-packet.json").symlink_to("review-brief.json")
            self.assertNotIn("NEIGHBOR",first_turn(work,q,{},"rules"))
            q["scope"]="whole-paper"
            self.assertNotIn("INDEX",first_turn(work,q,{},"rules"))

    def test_blind_roles_receive_only_one_packet_even_when_other_files_exist(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            (work / "project/source").mkdir(parents=True)
            (work / "project/source/test.tex").write_text("THEOREM_SOURCE")
            for file in ("source-index.json", "review-brief.json", "graph-brief.jsonl"):
                (work / file).write_text("PRIVATE")
            r = {"task": {"role": "backtranslation"}, "inputs": {"lean_only": "PACKET"}, "manuscript": None}
            text = first_turn(work, r, {}, "rules")
            self.assertIn("PACKET", text)
            self.assertNotIn("THEOREM_SOURCE", text)
            self.assertNotIn("PRIVATE", text)
            r["task"]["role"] = "primary_draft"
            r["manuscript"] = {"entrypoint": "test.tex"}
            text = first_turn(work, r, {}, "rules")
            self.assertIn("THEOREM_SOURCE", text)
            self.assertNotIn("PRIVATE", text)
            r["inputs"] = {"big": "z" * (LIMIT + 10)}
            text = first_turn(work, r, {}, "rules")
            self.assertNotIn("zzzz", text)
            self.assertIn("Read request.json in full", text)

    def test_independent_source_index_never_imports_an_authors_result(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "view.txt").write_text("1 real original claim")
            (p / "review-brief.json").write_text("AUTHOR_RESULT")
            (p / "source-index.json").write_text(json.dumps({"files": [
                {"file": 1, "source": "t.tex", "numbered_text": "view.txt"}]}))
            req = {"task": {"role": "independent_inventory"}, "source_index": "source-index.json",
                   "manuscript": {"entrypoint": "t.tex"}, "inputs": {"source_only": {"cross_reference_candidates": []}}}
            text = first_turn(p, req, {}, "rules")
            self.assertIn("real original claim", text)
            self.assertNotIn("AUTHOR_RESULT", text)
            self.assertIn("cross_reference_candidates", req["inputs"]["source_only"])


class Capacity(unittest.TestCase):
    def test_steady_section_borrows_the_idle_reader_place_only(self):
        from mathpaperverifier.runtime.process_slots import ProcessSlots
        slots = ProcessSlots(10)
        slots.active = slots.native_active = 8
        with patch("mathpaperverifier.runtime.process_slots.time.monotonic") as clock:
            clock.return_value = 100.
            self.assertEqual(slots.spare_native(), 0)
            clock.return_value = 129.9
            self.assertEqual(slots.spare_native(), 0)
            clock.return_value = 130.
            self.assertEqual(slots.spare_native(), 1)
            slots.reserve_translation("blind")
            self.assertEqual(slots.spare_native(), 0)
            slots.release_translation("blind")
            self.assertEqual(slots.spare_native(), 0)
            clock.return_value = 162.
            self.assertEqual(slots.spare_native(), 1)
            slots.waiting.add((1,1,True))
            self.assertEqual(slots.spare_native(), 0)
            slots.waiting.clear()
            self.assertEqual(slots.spare_native(), 0)
            clock.return_value = 195.
            self.assertEqual(slots.spare_native(), 1)
            slots.active = slots.native_active = 9
            self.assertEqual(slots.spare_native(), 0)
            self.assertFalse(slots._eligible((4,1,True), 195.))
            with slots.acquire(0, lambda:False):
                self.assertEqual(slots.active, 10)
            slots.active = slots.native_active = 8
            slots.backoff(120, reason="rate_limit")
            clock.return_value = 330.
            self.assertEqual(slots.spare_native(), 0)
            clock.return_value = 371.
            self.assertEqual(slots.spare_native(), 0)

    def test_first_visible_activity_ignores_retry_notices_and_has_no_strings_from_content(self):
        from mathpaperverifier.runtime.capacity import FirstAction
        events = []
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "feed.jsonl"
            observer = FirstAction(path, events.append)
            path.write_text('{"type":"turn.started"}\n{"type":"error","message":"retrying"}\n'
                            '{"type":"item.completed","item":{"type":"reasoning"}}\n'
                            '{"type":"item.started","item":{"type":"command')
            observer.poll()
            self.assertEqual(events, [])
            with path.open("a") as f:
                f.write('_execution","command":"sensitive"}}\n{"type":"item.completed","item":{"type":"agent_message"}}\n')
            observer.poll(final=True)
            observer.poll(final=True)
            self.assertEqual(events, ["command_execution"])
        events = [{"kind":"managed_process_started","payload":{"id":"q","name":"execution","job":"primary_draft",
                   "started":51.,"native":True,"track_action":True}}]
        self.assertEqual(capacity_stats(events, 100., alive=True)["primary_startup"],
                         {"observed":False, "running":True, "seconds":49.})
        events.append({"kind":"native_first_action","payload":{"id":"q","elapsed_seconds":52.}})
        events.append({"kind":"managed_process_finished","payload":{"id":"q","ended":120.}})
        self.assertEqual(capacity_stats(events, 150.)["primary_startup"],
                         {"observed":True, "running":False, "seconds":52.})
        events[0]["payload"]["name"] = "early-local-evidence/team-02/execution"
        self.assertIsNone(capacity_stats(events, 150.)["primary_startup"])

    LOG = '2026-12-12T12:14:41.422649Z  WARN codex_core::responses_retry: retrying response stream turn_id=foo request=Sampling retries=1 max_retries=5 delay=322.998556792s error_kind="server_overloaded"'

    def test_capacity_marker_is_anchored_and_streamed_once(self):
        self.assertIsNone(retry_record("Worker said " + self.LOG))
        self.assertIsNone(retry_record(self.LOG.replace("server_overloaded", "other")))
        limit = self.LOG.replace("server_overloaded", "retry_limit")
        self.assertIsNone(retry_record(limit))
        self.assertIsNone(retry_record(limit + " http_status_code=504"))
        self.assertEqual(retry_record(limit + " http_status_code=429")["reason"], "rate_limit")
        self.assertAlmostEqual(retry_record(self.LOG.replace("792s", "792ms"))["seconds"], .322998556792)
        events = []
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "log"
            read = RetryObserver(path, events.append)
            path.write_text(self.LOG[:75])
            read.poll()
            self.assertFalse(events)
            with path.open("a") as f:
                f.write(self.LOG[75:] + "\n")
            read.poll(final=True)
            read.poll(final=True)
            self.assertEqual(len(events), 1)
            self.assertAlmostEqual(events[0]["seconds"], 322.998556792)

    def test_observers_clip_and_union_overlapping_waits(self):
        def record(kind, iid, **x):
            return {"kind": kind, "payload": {"id": iid, "job": "A", **x}}
        events = [record("managed_process_started", i, started=1) for i in (1, 2)] + [
                  record("native_backoff", 1, at=10, seconds=340),
                  record("native_backoff", 2, at=15, seconds=120),
                  record("managed_process_finished", 2, ended=20)]
        snap = capacity_stats(events, 100, alive=True)
        self.assertEqual(snap["workers_waiting"], 1)
        self.assertEqual(snap["scheduled_worker_seconds"], 95)
        self.assertEqual(snap["scheduled_union_seconds"], 90)
        self.assertEqual(snap["all_active_native_waiting_seconds"], 85)
        other = record("managed_process_started", 3, started=40, native=True)
        self.assertEqual(capacity_stats(events + [other], 100)["all_active_native_waiting_seconds"], 25)
        not_model = record("managed_process_started", 4, started=20, native=False)
        self.assertEqual(capacity_stats(events + [not_model], 100)["all_active_native_waiting_seconds"], 85)
        self.assertEqual(snap["jobs"], {"A": 90})
        self.assertEqual(capacity_stats(events, 150)["workers_waiting"], 0)

    def test_provider_pressure_does_not_block_lean_or_bypass_the_native_client(self):
        slots = ProcessSlots(10)
        with patch("mathpaperverifier.runtime.process_slots.time.monotonic", return_value=100):
            slots.backoff(340)
        self.assertFalse(slots._eligible((0, 1, True), 101))
        self.assertTrue(slots._eligible((0, 1, False), 101))
        slots.native_active = 5
        self.assertFalse(slots._eligible((0, 1, True), 110))
        self.assertTrue(slots._eligible((0, 1, True), 450))

    def test_rate_limit_observation_defers_only_new_native_clients(self):
        slots = ProcessSlots(9)
        slots.last_batch_start = 100.
        slots.native_active = 4
        self.assertFalse(slots._eligible((0, 1, True), 109))
        self.assertTrue(slots._eligible((0, 1, True), 110))
        self.assertTrue(slots._eligible((100, 2, False), 109))
        with patch("mathpaperverifier.runtime.process_slots.time.monotonic", return_value=109):
            slots.backoff(240, reason="rate_limit")
            slots.backoff(5, reason="server_overloaded")
        self.assertFalse(slots._eligible((0, 1, True), 348.9))
        self.assertFalse(slots._eligible((0, 1, True), 349.0))
        self.assertTrue(slots._eligible((0, 1, True), 357.0))
        self.assertTrue(slots._eligible((500, 2, False), 110))
        self.assertEqual(slots.native_active, 4)
        slots.native_active = 0
        self.assertTrue(slots._eligible((0, 1, True), 349.))
        with patch("mathpaperverifier.runtime.process_slots.time.monotonic", return_value=349.):
            with slots.acquire(0, lambda: False, native=True):
                self.assertEqual(slots.next_native, 357.)
                self.assertTrue(slots._eligible((1, 6, False), 350.))

    def test_critical_blind_reads_do_not_wait_behind_all_direct_readers(self):
        slots = ProcessSlots(8)
        slots.last_batch_start = 10.
        for i in range(4):
            slots.reserve_translation("translation-"+str(i))
        slots.active = slots.native_active = 2
        self.assertTrue(slots._eligible((1,1,True,"direct"),25.))
        slots.active = slots.native_active = 3
        self.assertFalse(slots._eligible((1,1,True,"direct"),25.))
        self.assertTrue(slots._eligible((1,2,False,"compiler"),25.))
        slots.reserve_author("lead")
        self.assertTrue(slots._eligible((0,3,True,"lead"),25.))
        slots.release_author("lead")
        with slots.acquire(.5,lambda:False,native=True,work="translation-0"):
            self.assertNotIn("translation-0",slots.preparing_translations)
        slots.release_translation("translation-1")
        self.assertTrue(slots._eligible((1,4,True,"direct"),slots.next_native+11))
        slots.backoff(15,reason="rate_limit")
        self.assertFalse(slots._eligible((.5,5,True,"translation-2"),slots.next_native-1))

    def test_writer_has_a_slot_while_local_readers_stage_faster(self):
        slots=ProcessSlots(8)
        slots.native_active=slots.active=6
        slots.last_batch_start=10.
        slots.reserve_author("writer")
        self.assertTrue(slots._eligible((0,0,False,"any_build"),25.))
        self.assertFalse(slots._eligible((0,1,True,"reader"),25.))
        self.assertTrue(slots._eligible((0,2,True,"writer"),25.))
        with slots.acquire(0,lambda:False,work="writer"):
            self.assertIn("writer",slots.preparing_authors)
        with slots.acquire(0,lambda:False,native=True,work="writer"):
            self.assertEqual(slots.native_active,7)
            self.assertNotIn("writer",slots.preparing_authors)
        slots.reserve_author("no-turn")
        slots.release_author("no-turn")
        self.assertTrue(slots._eligible((1,3,True,"reader"),slots.next_native+11.))
        slots.reserve_author("later")
        slots.backoff(900,reason="rate_limit")
        self.assertFalse(slots._eligible((0,4,True,"later"),slots.next_native-1.))

    def test_first_native_collection_never_waits_for_a_missing_writer(self):
        from mathpaperverifier.runtime.process_slots import launch_scope, regional_launch
        slots = ProcessSlots(7)
        slots.first_request = 20.
        self.assertTrue(slots._eligible((0, 1, True), 20.))
        self.assertTrue(slots._eligible((1, 1, True), 20.))
        self.assertFalse(slots._eligible((3, 1, True), 20.))
        self.assertTrue(slots._eligible((3, 1, False), 20.))
        self.assertTrue(slots._eligible((3, 1, True), 21.))
        scope = (slots, 1, object(), object())
        token = launch_scope.set(scope)
        try:
            with regional_launch(2, 4):
                light = launch_scope.get()[1]
                with regional_launch(0, 4):
                    heavy = launch_scope.get()[1]
                    self.assertEqual(launch_scope.get()[2:], scope[2:])
                self.assertEqual(launch_scope.get()[1], light)
            self.assertEqual(launch_scope.get(), scope)
            self.assertTrue(1 < heavy < light < 3)
        finally:
            launch_scope.reset(token)

    def test_cold_lead_gets_the_first_slot_and_spare_work_yields_to_reads(self):
        slots = ProcessSlots(8, expect_lead=True)
        slots.first_request = 50.
        self.assertFalse(slots._eligible((1, 1, True), 50.6))
        self.assertTrue(slots._eligible((1, 1, True), 54.))
        self.assertTrue(slots._eligible((0, 3, True), 50.6))
        with patch("mathpaperverifier.runtime.process_slots.time.monotonic", return_value=50.6):
            with slots.acquire(0, lambda: False, native=True):
                self.assertFalse(slots._eligible((1, 1, True), 52.))
                self.assertFalse(slots._eligible((1, 1, True), 52.6))
                self.assertTrue(slots._eligible((1, 1, True), 60.6))
                slots.activity()
                self.assertTrue(slots._eligible((1, 1, True), 52.6))
                self.assertEqual(slots.spare_native(), 5)
                slots.waiting.add((1, 55, True))
                self.assertEqual(slots.spare_native(), 0)
                slots.waiting.clear()
                slots.backoff(100, reason="server_overloaded")
                self.assertEqual(slots.spare_native(), 0)

    def test_second_burst_is_paced_when_the_lead_is_already_running(self):
        slots = ProcessSlots(9)
        slots.last_batch_start = 1.
        slots.native_active = 5
        slots.recent_starts.extend([121.,122.,123.,124.])
        self.assertFalse(slots._eligible((1, 7, True), 129.))
        self.assertTrue(slots._eligible((1, 7, False), 129.))
        self.assertTrue(slots._eligible((1, 7, True), 131.))

class DirectLean(unittest.TestCase):
    def test_isolate_untracked_olean_and_accept_only_checked_unchanged_sources(self):
        from mathpaperverifier.components.early_author import observe_lake_sources, available_source_checkpoints
        from mathpaperverifier.core.contracts import Context, Task, write_json
        from mathpaperverifier.core.store import Store
        with tempfile.TemporaryDirectory() as d:
            run = Path(d).resolve()
            db = Store(run)
            task = Task("primary_draft","lean.support-draft",2)
            db.initialize([task])
            db.control("running")
            aid = db.claim(task, {})
            work = run/"work"/aid
            project = work/"project"
            products = project/".lake/build/lib/lean"
            products.mkdir(parents=True)
            (project/"lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
            (project/"lakefile.toml").write_text('name = "testproof"\n[[lean_lib]]\nname = "Main"\n')
            write_json(project/"lake-manifest.json",{"version":"1.1.0","packagesDir":".lake/packages","packages":[],
                                                    "name":"testproof","lakeDir":".lake"})
            (project/"Main.lean").write_text("theorem t : True := True.intro\n")
            (products/"Main.olean").write_bytes(b"untrusted bytes")
            ctx=Context(run,work,aid,{"author_mode":"continuous"},{"intake":{"manifest":{"sha256":"a"}}},lambda:False,db.event)
            observe_lake_sources(ctx,{},lambda:False)
            events = db.events(kind="author_module_built")
            self.assertEqual([r["payload"]["mode"] for r in events], ["isolated_draft_rebuild"])
            self.assertEqual((products/"Main.olean").read_bytes(), b"untrusted bytes")
            (project/"Main.lean").write_text("theorem t : False := True.intro\n")
            (products/"Main.olean").touch()
            observe_lake_sources(ctx,{},lambda:False)
            self.assertEqual(len(db.events(kind="author_module_built")),1)
            self.assertEqual(len(db.events(kind="primary_author_source_checkpoint")),1)

class SourceBuilder(unittest.TestCase):
    def test_drafts_only_explicit_obligations_and_the_normal_schema_checks_every_link(self):
        import shutil, importlib.util as u
        from mathpaperverifier.components import source_author
        from mathpaperverifier.core.source_transport import schema, decode, SourcePointers
        from mathpaperverifier.core.schemas import SCHEMAS, validate
        from mathpaperverifier.components.inventory_assembly import regional_problems
        from mathpaperverifier.core.contracts import write_json
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            script = root/"mpv_source.py"
            shutil.copyfile(source_author.__file__,script)
            write_json(root/"request.json",{"task":{"role":"inventory_partition"},"targets":[],
                                             "inventory_region":{"file":"paper.tex"}})
            write_json(root/"source-index.json",{"files":[{"file":1,"source":"paper.tex"}]})
            (root/"paper.tex").write_text("Define D.\nClaim T.\nIt follows from D.\n")
            spec = u.spec_from_file_location("mpv_source",script)
            module = u.module_from_spec(spec)
            spec.loader.exec_module(module)
            r = module.Registry()
            m = r.node("D","definition","D",1,"1",prose="D1")
            m.clause("D-c",1,"Define D.")
            t = r.node("T","claim","T",2,"1",statement=["D"],proof_at=3)
            t.clause("T-c",2,"Claim T.")
            t.premise("T-p","definition",1,"Define D.",deps=["D"])
            t.step("s",3,"It follows from D.",["T-p"],local="T-s",allowed=["D"])
            r.save(preflight=False)
            transport = schema(SCHEMAS["inventory"],targets=[])
            pointers = SourcePointers(root,["paper.tex"],[])
            full = decode(json.loads((root/"candidate.json").read_text()),transport,pointers,[])
            validate(full, SCHEMAS["inventory"])
            self.assertEqual(regional_problems(full,{"1"},root,[]),{})
            self.assertEqual(full["nodes"][1]["required_checks"][0]["allowed_dependencies"],["D"])
            self.assertEqual(full["nodes"][1]["origin"],"inline")
            t.row["required_checks"].clear()
            t.row["proof_steps"].clear()
            t.infer("s", 3, "It follows from D.", ["T-p"], allowed=["D"])
            r.save(preflight=False)
            chosen = decode(json.loads((root/"candidate.json").read_text()),transport,pointers,[])
            validate(chosen, SCHEMAS["inventory"])
            self.assertEqual(regional_problems(chosen,{"1"},root,[]),{})
            self.assertEqual(chosen["nodes"][1]["required_checks"], [
                {**full["nodes"][1]["required_checks"][0], "id":"local:T/s"}])
            with self.assertRaises(ValueError):
                r.node("bad","lemma","bad",2,"1",prose="D2")
            full["nodes"][1]["required_checks"][0]["allowed_dependencies"]=["T"]
            self.assertIn("invalid_item_fields",regional_problems(full,{"1"},root,[]))

    def test_individual_clause_permissions_survive_both_regional_and_sparse_transport(self):
        from mathpaperverifier.components import inventory_delta
        from mathpaperverifier.components.source_author import Registry
        from mathpaperverifier.core.contracts import ContractError, digest
        from mathpaperverifier.core.source_transport import schema, decode, SourcePointers
        from mathpaperverifier.core.schemas import SCHEMAS, validate
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/"paper.tex").write_text("Define D.\nClaim T1.\nClaim T2.\nIt follows from D.\n")
            (root/"request.json").write_text(json.dumps({"task":{"role":"inventory_partition"},
                "targets":[], "inventory_region":{"file":"paper.tex"}}))
            (root/"source-index.json").write_text(json.dumps({"files":[{"file":1,"source":"paper.tex"}]}))
            with patch("mathpaperverifier.components.source_author.__file__", str(root/"mpv_source.py")):
                registry = Registry()
            first = registry.node("D","definition","D",1,"1",prose="D1")
            first.clause("D-c",1,"Define D.")
            t = registry.node("T","claim","T",(2,3),"1",statement=["D"],proof_at=4)
            t.clause("T-c1",2,"Claim T1.",allowed=["D"])
            with self.assertRaises(ValueError):
                t.clause("T-c2",3,"Claim T2.",check="existing",allowed=[])
            t.clause("T-c2",3,"Claim T2.")
            with self.assertRaisesRegex(ValueError, "T-c2"):
                registry.save()
            t.row["clauses"][1]["allowed_dependencies"] = []
            transport = schema(SCHEMAS["inventory"], targets=[])
            pointers = SourcePointers(root,["paper.tex"])
            candidate = registry.data
            full = decode(candidate, transport, pointers, [])
            validate(full, SCHEMAS["inventory"])
            checks = full["nodes"][1]["required_checks"]
            self.assertEqual([x["allowed_dependencies"] for x in checks], [["D"], []])
            for clause, job in zip(full["nodes"][1]["clauses"], checks, strict=True):
                self.assertNotIn("allowed_dependencies", clause)
                self.assertEqual((clause["check"], clause["source"], clause["claim"]),
                                 (job["id"], job["source"], job["claim"]))
            base = dict(data=full,sha256=digest(full))
            delta = {"base_sha256": base["sha256"], "edits": [{"field":"nodes","row":2,"record":t.row}]}
            self.assertEqual(inventory_delta.decode(delta, inventory_delta.schema(transport,base["sha256"]),
                                                   base,pointers,[]), full)
            for bad in (["T"], ["D","D"]):
                t.row["clauses"][1]["allowed_dependencies"] = bad
                with self.assertRaisesRegex(ContractError, "itself or duplicate"):
                    decode(candidate, transport, pointers, [])
            t.row["clauses"][1].update(check="ambiguous", allowed_dependencies=[])
            with self.assertRaisesRegex(ContractError, "explicitly linked"):
                decode(candidate, transport, pointers, [])
