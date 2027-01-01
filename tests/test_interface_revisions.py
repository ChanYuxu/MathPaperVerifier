"""Actual Lean interfaces before/after a program-routed semantic repair."""
from pathlib import Path
import sys
import unittest
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src')]
import test_engine
from mathpaperverifier.core.store import Store
from mathpaperverifier.core.contracts import load_json

class InterfaceRevisions(unittest.TestCase):
    setUp=test_engine.EngineTests.setUp
    make=test_engine.EngineTests.make

    def test_definition_retranslation_retains_both_actual_types_and_final_independent_classification(self):
        run,engine=self.make(plugins=[{'factory':'fixture_plugins:agent','options':{'wrong_definition_once':True}}])
        self.assertEqual(engine.run_until_wait(max_actions=110),'complete',[(row['id'],row['error']) for row in Store(run).jobs() if row['state']!='done'])
        records=Store(run).completed();history=records['report_draft']['result']['data']['interface_revisions']
        self.assertEqual(len(history),1)
        row=history[0];self.assertEqual(row['node'],'D');self.assertEqual(row['part'],'definition')
        self.assertIn('False',row['before']['code']);self.assertIn('n = n',row['after']['code'])
        self.assertNotEqual(row['before']['statement_binding'],row['after']['statement_binding'])
        self.assertFalse(row['original_manuscript_error_inferred'])
        self.assertEqual(row['previous_reviews'][0]['verdict'],'needs_revision')
        verdict=records['acceptance']['result']['data']
        self.assertEqual(verdict['interface_revisions'][0]['independent_decision']['classification'],'translation_repair')
        self.assertEqual(verdict['status'],'interim','Synthetic reviews are not real mathematical acceptance.')
        delivered=Path(records['delivery']['artifact'])
        self.assertEqual(load_json(delivered/'interface-revisions.json')[0]['id'],row['id'])
