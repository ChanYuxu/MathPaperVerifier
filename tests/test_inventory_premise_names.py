from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixture_support import PAPER, inventory, span
from mathpaperverifier.components.inventory_assembly import AmbiguousPremiseNames, assemble


def candidate():
    draft = inventory()
    sections, draft["sections"] = draft["sections"], []
    t = draft["nodes"][1]
    step = t["proof_steps"][0]
    step["premises"] = ["shared"]
    t["proof_steps"].append({**deepcopy(step), "id": "s2", "claim": "Use a second fact."})
    draft["premises"] = [
        {"node": "T", "step": s, "id": "shared", "claim": text, "kind": kind, "source": span(i),
         "dependencies": ["D"], "supporting_sources": []}
        for s, text, kind, i in (("s1", "An explicit hypothesis.", "hypothesis", 3),
                                 ("s2", "A different cited fact.", "earlier_result", 4))]
    draft["references"] = [{"node": "T", "source": span(4), "command": "eqref", "target": "T", "role": "proof",
                             "resolved_node": "T", "use": None, "reason": "A local inference.",
                             "local_step": "s1", "local_premise": "shared"}]
    draft["citation_uses"] = [{"id": "use", "node": "T", "source": span(4), "role": "proof", "step": "s2",
                               "context": ["shared"], "premises": ["shared"], "result": "shared",
                               "bibliographic_source": "shared", "external": "E", "direction": "forward",
                               "transition": "direct"}]
    return sections, draft


class PremiseNameJoinTests(unittest.TestCase):
    def setUp(self):
        self.workspace = TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.source = Path(self.workspace.name)
        (self.source / "paper.tex").write_text(PAPER)
        self.window = {"file": "paper.tex", "start_line": 1, "end_line": 4, "index": 1}
        self.sections, self.draft = candidate()

    def join(self, audit):
        return assemble([(self.window, self.draft)], self.sections, self.source, premise_renames=audit)

    def test_each_scoped_declaration_and_all_three_consumer_fields_are_reversible(self):
        original = deepcopy(self.draft)
        audit = []
        result = self.join(audit)
        self.assertEqual(self.draft, original)
        self.assertEqual(len(audit), 2)
        self.assertEqual(len({r["new_id"] for r in audit}), 2)
        for row in audit:
            self.assertEqual(len(row["consumers"]), 2)
            for path in [row["declaration"], *row["consumers"]]:
                container = result
                for key in path[:-1]:
                    container = container[key]
                self.assertEqual(container[path[-1]], row["new_id"])
                container[path[-1]] = row["old_id"]
        self.assertEqual(result, dict(original, sections=self.sections))
        self.draft["premises"].reverse()
        second = []
        self.join(second)
        self.assertEqual([(r["node"], r["step"], r["new_id"]) for r in audit],
                         [(r["node"], r["step"], r["new_id"]) for r in second])

    def test_ambiguous_definition_step_or_consumer_stays_with_its_source_owner(self):
        for case in ("same scope", "unscoped citation", "missing local step", "other proof step", "unconsumed"):
            with self.subTest(case=case):
                _, self.draft = candidate()
                if case == "same scope":
                    self.draft["premises"][1]["step"] = "s1"
                elif case == "unscoped citation":
                    self.draft["citation_uses"][0]["step"] = None
                elif case == "missing local step":
                    self.draft["references"][0].pop("local_step")
                elif case == "other proof step":
                    self.draft["nodes"][1]["proof_steps"].append(
                        {"id": "s3", "premises": ["shared"], "source": span(4), "claim": "Another use."})
                else:
                    self.draft["nodes"][1]["proof_steps"][1]["premises"] = []
                original = deepcopy(self.draft)
                audit = []
                with self.assertRaises(AmbiguousPremiseNames) as error:
                    self.join(audit)
                repairs = error.exception.by_region([(self.window, self.draft)])
                self.assertEqual(set(repairs), {1})
                self.assertEqual(repairs[1][0]["records"], original["premises"])
                self.assertEqual(self.draft, original)
                self.assertEqual(audit, [])

    def test_qualified_id_cannot_capture_an_existing_unbound_consumer(self):
        audit = []
        self.join(audit)
        self.draft["citation_uses"][0]["context"].append(audit[0]["new_id"])
        with self.assertRaises(AmbiguousPremiseNames):
            self.join([])
