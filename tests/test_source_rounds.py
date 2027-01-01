"""Synthetic run controls. No paper execution or implied mathematical clearance."""
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.runtime.process_slots import ProcessSlots, core_launch
from mathpaperverifier.components import graph_progress, review_transport
from mathpaperverifier.components.graph_review import findings_only
from mathpaperverifier.components.foundation_plan import plan
from mathpaperverifier.core.continuity import proof_return, proof_return_binding, primary_draft_predecessor
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.schemas import SCHEMAS


class SeatTests(TestCase):
    def test_readers_wait_for_real_proof_tickets_and_compiler(self):
        slots = ProcessSlots(8)
        entered, release = Event(), Event()
        def reader():
            with slots.acquire(1,lambda:False,native=True,work="reader"):
                entered.set()
                release.wait(3)
        def ticket(stack, identity, native=True):
            stack.enter_context(slots.acquire(1,lambda:False,native=native,work=identity))
        # Only remove the wall-clock spacing. Use the production queue,
        # shared capacity checks, cancellation and release paths.
        with patch("mathpaperverifier.runtime.process_slots.time.monotonic",
                   side_effect=(n * 12. for n in range(10000))), ExitStack() as pool:
            with slots.proof_window(3) as reserved:
                self.assertEqual(reserved,3)
                self.assertEqual(slots.graph_width(6),3)
                for name in ("lead","literature","A","B"):
                    ticket(pool,name)
                t = Thread(target=reader,daemon=True)
                t.start()
                self.addCleanup(release.set)
                with slots.condition:
                    self.assertTrue(slots.condition.wait_for(lambda:bool(slots.waiting),timeout=1))
                self.assertEqual(slots.spare_native(),0)
                self.assertEqual(slots.spare_core(),3)
                with ExitStack() as jobs:
                    for n in range(3):
                        with core_launch():
                            ticket(jobs, "proof"+str(n))
                        self.assertEqual(slots.spare_core(),2-n)
                    ticket(jobs,"lean",native=False)
                    self.assertEqual((slots.active,slots.native_active,slots.core_active),(8,7,3))
                    self.assertFalse(entered.is_set())
                self.assertEqual(slots.core_active,0)
                self.assertFalse(entered.is_set())
            self.assertTrue(entered.wait(2))
            release.set()
            t.join(2)
            self.assertFalse(t.is_alive())
        self.assertEqual((slots.active,slots.native_active,slots.core_reserved),(0,0,0))

    def test_small_pool_and_provider_backoff(self):
        for count in range(1,10):
            slots = ProcessSlots(count)
            with slots.proof_window(100):
                self.assertEqual(slots.core_reserved, max(0,slots.native_limit-3))
                slots.backoff(20, reason="rate_limit")
                self.assertEqual(slots.spare_core(),0)
                self.assertFalse(slots._eligible((0,1,True,"proof",True),slots.next_native-1))
        self.assertEqual(slots.core_reserved,0)

    def test_error_releases_reserved_seats(self):
        slots = ProcessSlots(8)
        with self.assertRaises(RuntimeError), slots.proof_window(3), core_launch(), slots.acquire(
                .5, lambda:False,native=True):
            raise RuntimeError("test")
        self.assertEqual((slots.active,slots.core_active,slots.core_reserved),(0,0,0))


class Revisions(TestCase):
    def test_large_standard_review_cannot_edit_even_in_alternate_output_formats(self):
        rows = [(str(n),"inventory") for n in range(900)]
        self.assertTrue(findings_only({"execution_profile":"standard"}, rows))
        base = SCHEMAS["graph_review"]
        original = deepcopy(base)
        schema = review_transport.schema(base,link_census=True,read_only=True)
        for form in schema["anyOf"]:
            self.assertEqual(form["properties"]["findings"]["items"]["properties"]["registry_edits"]["maxItems"],0)
        self.assertEqual(base,original)

    def test_grouping_does_not_substitute_one_decision_for_two(self):
        a,b = ("A","inventory"),("A","dependencies")
        plan = {"rows":[{"key":list(a),"reason":"unchanged","guards":["independence"]}]}
        order = graph_progress.reading_order(review_transport.checklist({a,b}),{a:("a",2),b:("a",2)},plan)
        self.assertEqual(len(order["positions"]),1)
        self.assertEqual(len(order["positions"][0]["rows"]),2)
        self.assertIn([2,"independent_read"],order["positions"][0]["rows"])
        with self.assertRaises(ContractError):
            graph_progress.round_summary({a,b},{"reader":{a}}, {},plan, [],[],None)
        with self.assertRaises(ContractError):
            graph_progress.round_summary({a,b},{"r":{a,b},"s":{b}}, {},plan, [],[],None)

    def test_repeat_identity_never_follows_the_wording_alone(self):
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view/"p.tex").write_text("a\nb\n")
            src = dict(file="p.tex",start_line=1,end_line=1,excerpt="a")
            p = dict(node="A",id="1",source=src,claim="first")
            earlier = [p]
            current = [dict(p,id="2"),dict(p,id="3",claim="second"),dict(p,id="4",node="B")]
            result = graph_progress.round_summary(set(),{}, {},{},earlier,current,view)
            self.assertEqual(result["counts"]["repeated"],1)
            self.assertEqual(result["counts"]["same_site_only"],1)

    def test_foundations_are_advisory_and_ignore_comments(self):
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view/"p.tex").write_text("\\begin{document}\n% undecidable\nNP-complete\npolynomial-time\n")
            cues = plan(view,"p.tex",[{"source":{"start_line":3},"lean_file":"A.lean"}])
            self.assertEqual([r["topic"] for r in cues],["complexity"])
            self.assertEqual(cues[0]["occurrences"],2)
            self.assertEqual(cues[0]["first_by_module"][0]["line"],3)

    def test_only_working_turn_accepts_bound_proof_return(self):
        draft = dict(available=True,files=[{"sha256":"a"}],continuous=True,native_response_complete=False,
                     intake_sha256="edition",project_sha256="project",source_only=True,
                     guide="Missing a proof",acceptance_inherited=False)
        draft["open_proof_return"] = proof_return_binding(draft,"lead")
        result = dict(session_id="lead",data=draft)
        task = SimpleNamespace(id="working_draft",role="support_draft",options={"agent":"X","resume_unfinished":True})
        spec = {"id":"primary_draft","options":{"agent":"X"}}
        self.assertTrue(primary_draft_predecessor(task,spec,result))
        registered = SimpleNamespace(id="statements",role="statements",component="X",options={"paper_batch":True})
        self.assertFalse(primary_draft_predecessor(registered,spec,result))
        for change in [dict(guide="other"),dict(files=[{}]),dict(continuous=False),dict(draft_recovered=True),
                       dict(core_proofs={"unresolved":True}),dict(core_proofs={"groups":[{"state":"running"}]}),
                       dict(project_sha256="changed"),dict(acceptance_inherited=True),dict(intake_sha256="other")]:
            self.assertFalse(proof_return(dict(result,data={**draft,**change})),change)
        self.assertFalse(proof_return(dict(result,session_id="other")))
        self.assertFalse(proof_return(dict(result,synthetic=True)))

