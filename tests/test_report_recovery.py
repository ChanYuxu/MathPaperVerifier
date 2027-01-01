"""Report-only compatibility recovery never supplies fresh math judgments."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import tempfile
from copy import deepcopy

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src")]
from mathpaperverifier.core.contracts import ContractError, digest, load_json
from mathpaperverifier.core.files import file_binding
from mathpaperverifier.core.interface_history import evidence, packet_field
from mathpaperverifier.components.review_packets import compact
from mathpaperverifier.core.store import Store
from mathpaperverifier.runtime.report_recovery import recover_report, validate_controller
from mathpaperverifier.runtime.engine import Engine, exclusive_engine
from mathpaperverifier.project import registry_for
import test_engine


class PacketCompatibility(unittest.TestCase):
    def test_large_printed_type_verifies_both_attachment_and_expanded_expression(self):
        import gzip
        from mathpaperverifier.core.files import tree_manifest
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            item = {"type":"∀ a, a = a → True\n" * 20_000, "lean":"theorem source := ..."}
            old = root / "old"
            packet = compact(item, old)
            ref = packet["type_ref"]
            self.assertTrue(ref["file"].endswith(".json.gz"))
            first = old / ref["file"]
            self.assertLess(first.stat().st_size, len(item["type"]) // 10)
            self.assertEqual(packet_field(packet, "type", old), item["type"])
            prior = {"artifact": str(old), "manifest": {"files":tree_manifest(old)}}
            new = root / "new"
            self.assertEqual(compact(item, new, packets=(prior,)), packet)
            first.write_bytes(gzip.compress(b'"changed"\n', mtime=0))
            self.assertEqual(packet_field(packet, "type", new), item["type"])
            with self.assertRaisesRegex(ContractError, "hash differs"):
                packet_field(packet, "type", old)
            with self.assertRaisesRegex(ContractError, "content address"):
                load_json(first)
            with self.assertRaisesRegex(ContractError, "Changed compiler attachment"):
                compact(item, root / "other", packets=(prior,))

    def test_archive_bytes_are_independent_of_timestamps_and_sensitive_to_lean_edits(self):
        import os
        from mathpaperverifier.components.portable import make_archive

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            source = project / "Paper.lean"
            source.write_text("def first := 1\n")
            hashes = []
            for index in range(3):
                if index == 2:
                    source.write_text("def first := 2\n")
                os.utime(source, (1000000000 + 600 * index,) * 2)
                output = root / str(index)
                output.mkdir()
                make_archive(project, output)
                hashes.append(file_binding(output / "lean-project.zip")["sha256"])
            self.assertEqual(hashes[0], hashes[1])
            self.assertNotEqual(hashes[1], hashes[2])

    def test_report_history_reads_detached_bodies_types_and_source_losslessly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            packet = {"statement": "Example.d", "type": "T" * 5000, "body": "B" * 6000, "lean": "L" * 7000}
            small = compact(packet, root)
            saved = {"artifact": str(root), "attempt": "actual-synthetic-attempt", "manifest": {"sha256": "M"},
                     "result": {"data": {"lean_packet": {"nodes": {"D": small}},
                        "node_bindings": {"D": {"statement": "S", "statement_code": "C"}}}}}
            actual = evidence(saved, "D")
            self.assertEqual(actual["definition_body"], packet["body"])
            self.assertEqual(actual["type"], packet["type"])
            self.assertEqual(actual["code"], packet["lean"])
            self.assertEqual(packet_field(packet, "body"), packet["body"])
            (root / small["body_ref"]["file"]).write_text('"changed"')
            with self.assertRaisesRegex(ContractError, "hash differs"):
                evidence(saved, "D")
            with self.assertRaisesRegex(ContractError, "exactly one"):
                packet_field({"body": "inline", "body_ref": small["body_ref"]}, "body", root)
            with self.assertRaisesRegex(ContractError, "artifact root"):
                packet_field(small, "body")

    def test_math_and_policy_changes_cannot_use_report_recovery(self):
        before = {"files": {"src/mathpaperverifier/core/policy.py": "A"},
                  "policy": "P", "dependencies": {"x": "1"}, "vendor_sha256": "V"}
        after = deepcopy(before); after["files"]["src/mathpaperverifier/core/interface_history.py"] = "B"
        self.assertEqual(validate_controller(before, after), ["src/mathpaperverifier/core/interface_history.py"])
        after["files"]["src/mathpaperverifier/core/policy.py"] = "changed"
        with self.assertRaisesRegex(ContractError, "mathematical code"):
            validate_controller(before, after)
        after = deepcopy(before); after["dependencies"]["x"] = "2"
        with self.assertRaisesRegex(ContractError, "same policy"):
            validate_controller(before, after)


class Recovery(unittest.TestCase):
    setUp = test_engine.EngineTests.setUp
    make = test_engine.EngineTests.make

    def test_recovery_preserves_math_and_failure_then_runs_new_final_review_and_zip_replay(self):
        original, engine = self.make(execution_granularity="paper", incremental_checks=True,
                                     plugins=[{"factory": "fixture_plugins:agent", "options": {"section_files": True}}])
        with patch("mathpaperverifier.components.delivery.ReportDraft.execute", side_effect=KeyError("synthetic report fault")):
            self.assertEqual(engine.run_until_wait(max_actions=65), "failed")
        old = Store(original)
        self.assertEqual(old.jobs(only={"report_draft"})[0]["state"], "failed",
                         [(row["id"], row["error"]) for row in old.jobs() if row["state"] != "done"])
        prefix = {key: row for key, row in old.completed().items()}
        db_sha = file_binding(original / "state.sqlite3")["sha256"]
        original_attempts = old.attempts()
        with exclusive_engine(original):
            with self.assertRaisesRegex(ValueError, "active engine"):
                recover_report(original, self.root / "not-published-live")
        copied = recover_report(original, self.root / "report-recovered")
        self.assertEqual(file_binding(original / "state.sqlite3")["sha256"], db_sha)
        self.assertEqual(old.control(), "failed")
        self.assertEqual(Store(copied).attempts(), original_attempts)
        self.assertEqual({key: row["attempt"] for key, row in Store(copied).completed().items()},
                         {key: row["attempt"] for key, row in prefix.items()})
        self.assertFalse(load_json(copied / "report-recovery.json")["mathematical_checks_rerun"])
        continued = Engine(copied, registry_for(load_json(copied / "request.json")))
        self.assertEqual(continued.run_until_wait(max_actions=10), "complete",
                         [(row["id"], row["error"]) for row in Store(copied).jobs() if row["state"] != "done"])
        done = Store(copied).completed()
        self.assertEqual({key: done[key]["attempt"] for key in prefix}, {key: row["attempt"] for key, row in prefix.items()})
        self.assertEqual(done["acceptance"]["result"]["data"]["status"], "interim")
        reopened = [row["job"] for row in Store(copied).attempts()[len(original_attempts):]]
        self.assertCountEqual(reopened, ["report_draft", "final_review/report", "final_review", "acceptance", "archive_reproduction", "delivery"])
        archive = Store(copied).jobs(only={"archive_reproduction"})[0]
        self.assertEqual(set(archive["spec"]["dependencies"]), {"citations", "citation_checks"})
        delivered = Path(done["delivery"]["artifact"])
        self.assertTrue(load_json(delivered / "reproduction.json")["kernel_replay"]["declarations"])
        self.assertTrue((delivered / "checks/archive_reproduction/checks/replay/receipt.json").is_file())
        self.assertIn("Recovered report", (delivered / "report.html").read_text())
        self.assertFalse((original / "report-recovery.json").exists())

    def test_unfinished_mathematics_cannot_be_exported_as_checked_epoch(self):
        original, engine = self.make()
        self.assertEqual(engine.run_until_wait(max_actions=1), "ready")
        Store(original).control("paused")
        with self.assertRaisesRegex(ContractError, "Mathematical checking is incomplete"):
            recover_report(original, self.root / "not-published")
        self.assertFalse((self.root / "not-published").exists())
