"""Actual Lean integration with synthetic concurrent workers and revision reuse."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import test_engine
from fixture_support import PARALLEL_PAPER
from mathpaperverifier.core.contracts import load_json
from mathpaperverifier.core.store import Store


@unittest.skipUnless((Path.home() / ".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(), "Pinned Lean fixture unavailable")
class NodeVersionExecution(unittest.TestCase):
    setUp = test_engine.EngineTests.setUp
    make = test_engine.EngineTests.make

    def test_parallel_merge_conflict_rebase_and_selective_version_inheritance(self):
        (self.source / "paper.tex").write_text(PARALLEL_PAPER)
        plugins = [{"factory": "fixture_plugins:agent", "options": {"parallel_nodes": True, "force_conflict_once": True, "delay_proof": .25}}]
        run, engine = self.make(plugins=plugins)
        status = engine.run_until_wait(max_actions=150)
        store = Store(run)
        self.assertEqual(status, "complete", [(row["id"], row["error"]) for row in store.jobs() if row["state"] != "done"])
        roles = {row["id"]: row["spec"] for row in store.jobs()}
        attempts = [row for row in store.attempts() if roles[row["job"]]["role"] == "proofs"]
        t = next(row for row in attempts if roles[row["job"]]["options"]["node"] == "T")
        u = [row for row in attempts if roles[row["job"]]["options"]["node"] == "U"]
        self.assertEqual(len(u), 2, "Only the conflicting branch should be reproved/reviewed.")
        self.assertLess(max(t["started"], u[0]["started"]), min(t["ended"], u[0]["ended"]), "The proof workers did not actually overlap.")
        self.assertTrue(store.events(kind="branch_rebase"))
        final = store.completed()["proofs"]
        project = Path(final["artifact"]) / final["result"]["data"]["project"]
        code = (project / "PaperOrder/Section01.lean").read_text()
        self.assertIn("theorem paperProof :", code)
        self.assertIn("theorem paperProofU :", code)
        self.assertTrue((project / "PaperOrder/MainResults.lean").is_file())
        self.assertEqual(store.completed()["acceptance"]["result"]["data"]["status"], "interim")

        # Import an exact checked node DAG before the global interface barrier.
        checkpoint = next(row for row in store.jobs() if row["spec"]["component"] == "nodes.merge"
                          and row["spec"]["options"].get("node") == "D" and row["spec"]["stage"] == 3)
        partial_spec = {"path": str(run), "kind": "native", "subject": checkpoint["attempt"], "project": None}
        # Only the original baseline is needed across scenarios. Release each
        # synthetic descendant, including its Lean cache, after checking it.
        with tempfile.TemporaryDirectory(dir=self.root) as scratch:
            partial, partial_engine = self.make(fixture_workspace=Path(scratch), plugins=plugins, baseline=partial_spec)
            imported = load_json(partial / "inputs/baseline/baseline.json")
            self.assertTrue(imported["partial"])
            self.assertNotIn("interface_checks", imported["records"])
            self.assertEqual(partial_engine.run_until_wait(max_actions=14), "ready")
            recovered = Store(partial).completed()
            self.assertEqual(recovered["inventory"]["result"]["origin"]["kind"], "inherited")
            translated_d = next(value for key, value in recovered.items() if "/statement:D" in key)
            self.assertEqual(translated_d["result"]["origin"]["kind"], "inherited")
            self.assertFalse(translated_d["result"]["usage"])

        # Same version: reuse actual old identities, with current Lean checks;
        # no synthetic counters are counted as new real token observations.
        spec = {"path": str(run), "kind": "native", "subject": store.completed()["delivery"]["attempt"], "project": None}
        with tempfile.TemporaryDirectory(dir=self.root) as scratch:
            revised, executor = self.make(fixture_workspace=Path(scratch), plugins=plugins, scope="revision", baseline=spec)
            self.assertEqual(executor.run_until_wait(max_actions=150), "complete")
            reused = [row for row in Store(revised).jobs() if row["spec"]["options"].get("node") and row["spec"]["role"]]
            self.assertTrue(reused)
            self.assertTrue(all(row["result"]["origin"] and row["result"]["origin"]["kind"] == "inherited" for row in reused),
                            [(row["id"], row["result"].get("origin")) for row in reused])
            self.assertTrue(all(row["result"]["session_id"] is None and not row["result"]["usage"] for row in reused))
            self.assertEqual(Store(revised).completed()["change_impact"]["result"]["data"]["proof"], [])

        # A rewritten source proof must be re-reviewed even if the resulting
        # Lean expression is identical. Other statement/proof branches survive.
        (self.source / "paper.tex").write_text(PARALLEL_PAPER.replace("Apply reflexivity.", "Use equality reflexivity.", 1))
        changed, executor = self.make(plugins=plugins, scope="revision", baseline=spec)
        self.assertEqual(executor.run_until_wait(max_actions=150), "complete")
        rows = Store(changed).jobs()
        t_proof = next(row for row in rows if row["spec"]["role"] == "proofs" and row["spec"]["options"].get("node") == "T")
        u_proof = next(row for row in rows if row["spec"]["role"] == "proofs" and row["spec"]["options"].get("node") == "U")
        t_statement = next(row for row in rows if row["spec"]["role"] == "statements" and row["spec"]["options"].get("node") == "T")
        self.assertIsNone(t_proof["result"]["origin"])
        self.assertEqual(u_proof["result"]["origin"]["kind"], "inherited")
        self.assertEqual(t_statement["result"]["origin"]["kind"], "inherited")
        plan = Store(changed).completed()["change_impact"]["result"]["data"]
        self.assertEqual({row["node"] for row in plan["proof"]}, {"T"})
