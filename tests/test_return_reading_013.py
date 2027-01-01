from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.components import return_reading as reading
from mathpaperverifier.core.contracts import ContractError, digest, write_json
from mathpaperverifier.pipeline.navigation import prior_graph
from mathpaperverifier.readmodel import _reader_binding


class ReturningSourceReader(TestCase):
    def test_unicode_round_trip_including_repeated_passages(self):
        text = "任取 W∈A，使得 x²+y³=0，" * 4
        book = [{"file":"a.tex", "text":"π " + text, "passages":[]}]
        source = dict(file="a.tex",start_line=1,end_line=2,offsets=None,excerpt=text)
        prior = [dict(id="p",node="a",kind="inventory",scope="proof",source=source,claim="witness",certificate=None)]
        for extra in ([],[book[0]],[dict(book[0],file="other.tex")]):
            saved = deepcopy(prior)
            table = reading.objection_table(prior, book+extra)
            self.assertEqual(saved, prior)
            self.assertEqual(reading.restore_prior(table, book+extra), prior)
            self.assertEqual(isinstance(table["rows"][0][4][-1],dict),extra != book)
        with self.assertRaises(ContractError):
            reading.objection_table([*prior,dict(id="q",node="b",scope="statement")], book)

    def test_shared_paths_do_not_collapse_decisions(self):
        row = dict(key="a",node="n",check="p",match=None,support_paths=[["a","b"]],reviewer="hidden",binding="c")
        result = reading.path_table(dict(items=[dict(row,id=1),dict(row,id=2)],sha256="v",sections=[]))
        self.assertEqual(result["paths"],[["a","b"]])
        self.assertEqual([(r[0],r[-1]) for r in result["items"]],[(1,[1]),(2,[1])])
        self.assertNotIn("hidden",repr(result))
        with self.assertRaises(ContractError):
            reading.path_table(dict(items=[dict(row,id=1,unexpected=True)],sha256="v",sections=[]))

    def test_roles_and_fingerprints(self):
        with TemporaryDirectory() as td:
            work = Path(td)
            request = {"task":{"role":"backtranslation","options":{"argument_sha256":"foreign"}}}
            self.assertIsNone(reading.companion(work,request,[{}]))
            request["task"]["role"] = "graph_review"
            request["task"]["options"]["adjudication_scope_sha256"]="s"
            self.assertIsNone(reading.companion(work,request,[{}]))
            request["task"]["options"].pop("adjudication_scope_sha256")
            write_json(work/reading.argument_review.PACKET, {"sha256":"foreign"})
            with self.assertRaises(ContractError):
                reading.companion(work,request,[{}])


class ActiveRevisionNavigation(TestCase):
    @patch("mathpaperverifier.components.inventory_delta.previous_inventory")
    def test_preceding_graph_is_not_issued_as_a_new_receipt(self, prior):
        with TemporaryDirectory() as td:
            run = Path(td)
            graph = run/"graphs/current.json"
            saved = {"intake": "i","candidate_snapshot":"c"}
            normal = _reader_binding(run,saved)
            nodes = [{"id":"one"}]
            view = {"attempt":"a","version":digest(["src",nodes]),"source":"src","nodes":nodes}
            write_json(graph,view)
            latest = _reader_binding(run,saved)
            self.assertNotEqual(latest, normal)
            self.assertEqual(_reader_binding(run,dict(saved,inventory="x")),digest(dict(saved,inventory="x")))
            prior.return_value = {"attempt":"a","data":{"nodes":nodes}}
            display = {"registry":{}}
            self.assertEqual(prior_graph(run,saved,display),prior.return_value["data"])
            self.assertEqual(display["registry"],{})
            self.assertFalse(display["navigation_previous"]["approval"])
            write_json(graph,dict(view,nodes=[]))
            self.assertNotEqual(_reader_binding(run,saved),latest)
            with self.assertRaises(ContractError):
                prior_graph(run,saved,{})
            write_json(graph,dict(view,attempt="other"))
            self.assertFalse(prior_graph(run,saved,{}))

class IndependentMatchPositionTests(TestCase):
    def test_locations_do_not_make_a_decision(self):
        from mathpaperverifier.components.graph_witness import anchor_cues
        def site(line):
            return {"file":"a.tex","start_line":line,"end_line":line+1}
        source = {"nodes":[{"id":"u", "proof_steps":[{"id":"square","source":site(289)}]}]}
        targets = {"nodes":[{"id":"main","proof_steps":[{"id":"shift","source":site(277)}],
            "required_checks":[{"id":"local:shift","source":site(277),"step":"shift"},
                               {"id":"local:unit","source":site(288),"step":"unit"}]}]}
        match = {"observed":"u/step:square","node":"main","checks":["local:shift"]}
        rows = [match,dict(match,observed="u")]
        before = deepcopy(rows)
        cues = anchor_cues(source,targets,rows)
        self.assertEqual(cues[0]["same_lines"],[["local:unit","a.tex",288,289]])
        self.assertEqual(cues[0]["also_selected_by"],["u"])
        self.assertEqual(rows,before)
        self.assertFalse(anchor_cues(source,targets,[dict(match,checks=["local:unit"])]))
        targets["nodes"][0]["proof_steps"][0]["source"] = site(290)
        self.assertFalse(anchor_cues(source,targets,rows))
        self.assertFalse(anchor_cues(source,targets,[dict(match,checks=[])]))

