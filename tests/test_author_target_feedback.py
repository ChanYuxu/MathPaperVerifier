from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fixture_support import inventory, project
from mathpaperverifier.components.author_dependencies import NonPropositionTarget, rejected_proposition
from mathpaperverifier.components.preflight import preview_lean_candidate, rejected_target_fields
from mathpaperverifier.core.contracts import ProcessFailure, Task, write_json


class AuthorTargetFeedbackTest(TestCase):
    def test_only_exact_comparison_failure_in_actual_output_is_translated(self):
        with TemporaryDirectory() as d:
            folder = Path(d) / "author-dependencies" / "attempt"
            phase = folder / "extract"
            phase.mkdir(parents=True)
            write_json(phase/"receipt.json", {"timeout": False, "interrupted": False, "exit_code": 1, "ended": 1})
            line = f"{folder}/Dependencies.lean:342:0: error: frozen declaration does not specify a proposition: Paper.Base"
            stdout = phase/"stdout.jsonl"
            stderr = phase/"stderr.txt"
            stderr.write_text("original compiler context\n")
            stdout.write_text(line+"\n")
            error = ProcessFailure("Process exited 1; see stderr.txt")
            goals = [{"goal": "Paper.Base", "proof": "other"}]
            parsed = rejected_proposition(folder, goals, error)
            self.assertEqual(parsed.names, ["Paper.Base"])
            self.assertEqual(parsed.evidence["diagnostics"], [{"stream": "stdout.jsonl", "text": line}])
            self.assertEqual(parsed.evidence["stderr_excerpt"], stderr.read_text())
            self.assertIsNone(rejected_proposition(folder, [{"goal": "Paper.Other"}], error))
            stdout.write_text(line+"\nAnother.lean:1:1: error: unknown constant\n")
            self.assertIsNone(rejected_proposition(folder, goals, error))
            stdout.write_text(line+"\n")
            write_json(phase/"receipt.json", {"timeout": True, "interrupted": False, "exit_code": -15, "ended": 1})
            self.assertIsNone(rejected_proposition(folder, goals, error))

    def test_scoped_preview_keeps_failed_extraction_out_of_accepted_checks(self):
        with TemporaryDirectory() as d:
            run = Path(d)
            work = run/"work"/"preview"
            work.mkdir(parents=True)
            task = Task("proof", "codex.exec", 4, ("inventory",), role="proofs")
            write_json(work/"controller-context.json", {"task": task.json(),
                       "inputs": {"inventory": {"attempt": "frozen", "manifest_sha256": "src"}}})
            write_json(run/"request.json", {"command_timeout_seconds": 10})
            with chdir(work):
                candidate = project("proofs")
            write_json(work/"candidate.json", candidate)
            goal = candidate["local_checks"][0]
            record = {"attempt":"frozen", "manifest":{"sha256":"src"}, "result":{"data":inventory()}}
            with patch("mathpaperverifier.core.store.Store") as store:
                store.return_value.committed_attempt.return_value = record
                store.return_value.attempt_current.return_value = True
                structural = preview_lean_candidate(run,"preview","candidate.json")
                self.assertTrue(structural["ok"])
                self.assertEqual(structural["check_scope"]["lean_type_check"], "not_run")
                fail = NonPropositionTarget("Process exited 1", [goal["goal"]], {"stderr_excerpt": ""})
                with patch("mathpaperverifier.components.author_dependencies.read_dependencies", side_effect=fail):
                    answer = preview_lean_candidate(run,"preview","candidate.json",compiled_dependencies=True)
                self.assertFalse(answer["ok"])
                self.assertFalse(answer["publication"])
                self.assertIsNone(answer["compiled_dependency_feedback"])
                self.assertEqual(answer["check_scope"]["lean_type_check"], "target_rejected")
                binding = answer["errors"][0]["targets"][0]["bindings"][0]
                self.assertEqual((binding["node"], binding["local_goal"]), ("T", goal["id"]))
                self.assertEqual([x["path"] for x in binding["fields"]],
                                 [["local_checks",0,"goal"],["local_checks",0,"proof"],["local_goals",0,"goal"]])
                with patch("mathpaperverifier.components.author_dependencies.read_dependencies",
                           side_effect=ProcessFailure("unrelated extractor failure")):
                    with self.assertRaisesRegex(ProcessFailure, "unrelated extractor failure"):
                        preview_lean_candidate(run,"preview","candidate.json",compiled_dependencies=True)
        self.assertEqual(rejected_target_fields(candidate, {}, ["Unknown"]), [{"declaration":"Unknown", "bindings":[]}])
