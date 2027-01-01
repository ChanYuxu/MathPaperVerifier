"""Check the reader's index against the full controller assignment."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mathpaperverifier.components.compact_judgments import response_guide
from mathpaperverifier.components.graph_brief import index_graph_request, write_review_brief
from mathpaperverifier.components.review_transport import checklist
from mathpaperverifier.core.contracts import Context, ContractError, Task, digest, load_json
from mathpaperverifier.core.schemas import SCHEMAS


class GraphRequestTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.rows = {("T", "dependencies"), ("census:obs", "coverage")}
        self.table = checklist(self.rows)
        options = {"graph_review_scope": "source-1", "graph_changes": {"T": {"label": "changed"}},
                   "graph_context_sha256": "digest", "instructions": "Check the exact consumer.",
                   "graph_prior_issues": [{"node": "T", "claim": "Ambiguous premise."}],
                   "assigned_graph_rows": sorted(self.rows), "assigned_census": ["obs"]}
        self.task = Task("graph_review", "fixture", 2, role="graph_review", options=options)
        context = Context(self.work, self.work, "synthetic", {}, {}, lambda: False, lambda *_: None)
        self.brief = write_review_brief(self.task, context, {"assigned_nodes": [{"id":"T"}, {"id":"D"}]},
                                        {"P001": {"file":"test.tex", "excerpt":"a", "start_line":1, "end_line":1}})
        self.request = {"graph_brief": self.brief, "task": self.task.json(), "instructions": options["instructions"]}

    def test_scoped_index_locates_every_record_without_changing_task(self):
        original = deepcopy(self.task.json())
        index_graph_request(self.work, self.request, self.table)
        self.assertEqual(self.task.json(), original)
        pointer = self.request["graph_assignment"]
        self.assertEqual(digest(original), pointer["sha256"])
        self.assertEqual(digest(load_json(self.work / pointer["file"])), pointer["sha256"])
        self.assertEqual(self.request["task"]["options"], {"graph_review_scope":"source-1","graph_context_sha256":"digest"})
        lines = [json.loads(line) for line in (self.work / self.brief).read_text().splitlines()]
        parts = lines[0]["line_ranges"]
        self.assertEqual(parts["checklist"], [2,3])
        self.assertEqual(parts["assigned_nodes"], [6,7])
        self.assertEqual(parts["source_passages"], [8,8])
        self.assertEqual(lines[parts["prior_objections"][0]-1]["prior_objections"], original["options"]["graph_prior_issues"])
        guide = response_guide(self.work, "graph_review", SCHEMAS["graph_review"], self.table, assignment_file=self.brief)
        self.assertEqual(load_json(self.work / guide)["assignment"], {"file":self.brief,"lines":[2,3]})

    def test_wrong_ids_clashing_census_and_stale_indices_fail(self):
        for key, replacement in (("assigned_census", []), ("assigned_graph_rows", sorted(self.rows)*2)):
            request = deepcopy(self.request)
            request["task"]["options"][key] = replacement
            with self.assertRaises(ContractError):
                index_graph_request(self.work, request, self.table)
        path = self.work / self.brief
        path.write_text(path.read_text().replace("census:obs", "census:other"))
        with self.assertRaises(ContractError):
            index_graph_request(self.work, self.request, self.table)
