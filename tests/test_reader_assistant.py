"""No paid model: actual structured subprocess questions and immutable notes."""
from pathlib import Path
import sys
import time
import unittest
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src')]
import test_engine
from mathpaperverifier.assistant import ReaderService
from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.core.store import Store
from mathpaperverifier.readmodel import selection

class ReaderAssistance(unittest.TestCase):
    setUp=test_engine.EngineTests.setUp
    make=test_engine.EngineTests.make

    def service(self,**options):
        plugins=[{'factory':'fixture_plugins:agent','options':options}]
        run,engine=self.make(plugins=plugins)
        self.assertEqual(engine.run_until_wait(max_actions=6),'ready')
        service=ReaderService(run);self.addCleanup(service.shutdown)
        return run,service,{'binding':selection(run)[2],'node':'T','question':'Explain the available evidence.','messages':[]}

    def wait(self, service, identifier):
        until=time.monotonic()+12
        while time.monotonic()<until:
            result=service.status(identifier)
            if result['state']!='running':return result
            time.sleep(.05)
        self.fail('Reader process did not reach a terminal state.')

    def test_observed_reader_process_cannot_change_main_workflow_or_acceptance(self):
        run,service,request=self.service()
        before=Store(run).frontier_state();source=(run/'inputs/manuscript/paper.tex').read_bytes()
        result=self.wait(service,service.submit(request)['id'])
        self.assertEqual(result['state'],'done',result)
        self.assertTrue(result['synthetic']);self.assertTrue(result['session_id'])
        self.assertEqual(result['usage']['input_tokens'],100)
        self.assertEqual(result['answer']['sources'][0]['node'],'T')
        self.assertEqual(before,Store(run).frontier_state())
        self.assertEqual(source,(run/'inputs/manuscript/paper.tex').read_bytes())
        self.assertNotIn('acceptance',Store(run).completed())

    def test_stale_questions_and_notes_are_rejected_and_notes_are_append_only(self):
        run,service,request=self.service()
        with self.assertRaisesRegex(ContractError,'version changed'):
            service.submit({**request,'binding':'stale'})
        note={'binding':request['binding'],'node':'T','text':'Human reading note.','state':'open'}
        first=service.annotate(note);second=service.annotate({**note,'text':'Revised reading note.'})
        self.assertNotEqual(first['id'],second['id'])
        self.assertFalse(first['changes_acceptance']);self.assertEqual(len(service.annotations(request['binding'])),2)
        self.assertEqual((run/'annotations'/(first['id']+'.json')).is_file(),True)
        with self.assertRaisesRegex(ContractError,'version changed'):
            service.annotate({**note,'binding':'stale'})

    def test_reader_cancellation_stops_actual_subprocess_without_pausing_paper(self):
        run,service,request=self.service(delay_assistant=3)
        identifier=service.submit(request)['id']
        time.sleep(.15);service.cancel()
        result=self.wait(service,identifier)
        self.assertEqual(result['state'],'cancelled',result)
        self.assertEqual(Store(run).control(),'ready')
