from copy import deepcopy
from unittest import TestCase

from mathpaperverifier.components.final_dependency_review import confirmable_diagnostics


class StepConfirmation(TestCase):
    def setUp(self):
        self.ids = ["T/s1", "T/s2", "T/s3"]
        self.old = {"node_bindings": {"T": {"proof_code": "checked"}},
                    "proof_step_bindings": [{"node":"T","step":sid,"source_sha256":"h"} for sid in ("s1","s2","s3")],
                    "source_dependency_comparison": {"T": {"D":{"status":"review"}}},
                    "step_dependency_comparison": {key: {"D":{"status":"review"}} for key in self.ids}}
        self.new = deepcopy(self.old)

    def read(self):
        return confirmable_diagnostics(self.old, self.new, "T", self.ids)

    def test_later_change_requires_explicit_suffix_and_whole_judgment(self):
        self.assertEqual(set(self.read()["step_dependency_difference"]), set(self.ids))
        self.new["step_dependency_comparison"]["T/s2"]["D"]["status"] = "moved"
        self.assertEqual(self.read(), {"dependency_difference": {},
                                      "step_dependency_difference": {"T/s1": {"D":{"status":"review"}}}})
        self.new["step_dependency_comparison"].pop("T/s1")
        self.assertFalse(self.read()["step_dependency_difference"])

    def test_incomplete_bindings_or_changed_node_cannot_supply_step_confirmation(self):
        self.new["step_dependency_comparison"].pop("T/s3")
        for key in ("node_bindings", "proof_step_bindings", "source_dependency_comparison"):
            original = self.new.pop(key)
            self.assertIsNone(self.read())
            self.new[key] = original
        self.old["proof_step_bindings"].pop()
        self.new["proof_step_bindings"].pop()
        self.assertIsNone(self.read())
