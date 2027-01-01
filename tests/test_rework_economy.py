"""No model calls. Check exact evidence, independent decisions and failure boundaries."""
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from mathpaperverifier.components import (graph_author, history_author, history_reading, history_return,
    native_brief, partition_retry, reading_tables, repair_reading, review_reading, review_transport)
from mathpaperverifier.components.scheduled_review import worker_units, blank_review
from mathpaperverifier.core.contracts import Context, ContractError, Result, digest, load_json, write_json
from mathpaperverifier.core.policy import finding_errors
from mathpaperverifier.core.schemas import SCHEMAS,validate
from mathpaperverifier.runtime.rework_cost import observed_cost


class Reading(unittest.TestCase):
    def test_graph_pages_contain_every_character_once(self):
        r=object.__new__(graph_author.Review)
        raw='1 '+('x文🌕a'*401)+'\n2 last\n3 '+('丁'*149)
        with patch.object(r,'once',return_value=raw):
            self.assertEqual(''.join(r.pages(259)),raw)
            self.assertTrue(all(0<len(p.encode())<=259 for p in r.pages(259)))
            with self.assertRaises(ValueError):r.pages(1)

    def test_alias_is_local_and_reading_is_exact(self):
        a='check:long-node-name/target'
        lines=[{},['owner',1,'T',[a]],{'checks':[a]}]
        alt=reading_tables.compact(lines,[])
        self.assertEqual(alt[2]['checks'],['@1.1'])
        self.assertEqual(reading_tables.restore(alt,[]),lines[1:])
        r=object.__new__(graph_author.Review)
        r.names={1:'T',2:'B'}
        r.binding={'checks_by_node':{'T':[a],'B':['other']}}
        self.assertEqual(r._resolve('T',['@1.1']),('T',[a]))
        for alias in ('@1.0','@1.2','@2.1','@01.1'):
            with self.assertRaises(ValueError):r._resolve('T',[alias])
        collision=lines+[{'claim':'@1.1'}]
        self.assertEqual(reading_tables.compact(collision,[]),collision)

    def test_reject_changed_context_table(self):
        with TemporaryDirectory() as tmp:
            r=object.__new__(graph_author.Review)
            r.root=Path(tmp)
            write_json(r.root/'table.json',{'x':0})
            self.assertIs(r._fixed('table.json'),r._fixed('table.json'))
            write_json(r.root/'table.json',{'x':'changed'})
            with self.assertRaises(ValueError):r._fixed('table.json')

    def test_repair_roundtrip_no_inferred_edits(self):
        source=dict(file='x.tex',excerpt='数学'*200)
        job=dict(a=[source,source],b=[source,source],finding='issue')
        packed=repair_reading.compact(job)
        self.assertTrue(packed)
        self.assertEqual(repair_reading.restore(packed),job)
        packed['records'][0]=None
        with self.assertRaises(ContractError):repair_reading.restore(packed)
        self.assertIsNone(repair_reading.compact({'same_record':1}))

    def history(self):
        evidence={'path':'document'*30,'bytes':123,'sha256':'a'*64}
        a={'author_claim':{'id':'A','nodes':['n']},'prior':{'id':'P'},
            'files':{s:evidence for s in ('statement_source','proof_source','date_source')}}
        rows=[['A/P',k] for k in ('prior_proof','prior_publication','prior_statement')]
        units,shared=worker_units({'A/P':dict(evidence=a,nodes=['n'],rows=rows)})
        return dict(part='literature',units=units,shared_evidence=shared,retained_count=0)

    def test_history_restored_exact_and_no_leak_to_blind_reader(self):
        data=self.history()
        book=history_reading.reading(data)
        self.assertEqual(len(book['documents']),1)
        self.assertEqual(history_reading.restore(book),data)
        with TemporaryDirectory() as tmp:
            w=Path(tmp)
            pins=review_reading.reading_index(w,data)
            request=dict(task={'role':'final_review','options':{'final_part':'literature'}},
                         history_reading={'file':history_reading.FILE,'sha256':pins[history_reading.FILE]})
            packet={}
            native_brief.review_material(w,request,packet)
            self.assertEqual(packet[history_reading.FILE],book)
            request['task']['role']='backtranslation'
            packet={}
            native_brief.review_material(w,request,packet)
            self.assertFalse(packet)
            write_json(w/history_reading.FILE,{'fake':1})
            with self.assertRaises(ContractError):review_reading.check_reading_index(w,pins)

    def test_history_author_never_guesses_scope_and_full_preflight(self):
        raw=self.history()
        index=review_transport.checklist(set(map(tuple,raw['units']['A/P']['rows'])))
        owners={'priors':{'A/P':{'A':['n']}}}
        with TemporaryDirectory() as tmp, patch.object(history_author,'__file__',tmp+'/helper.py'):
            w=Path(tmp)
            write_json(w/'review-index.json', index)
            write_json(w/'finding-owners.json', owners)
            write_json(w/'candidate-schema.json',review_transport.schema(SCHEMAS['final_review']))
            write_json(w/'request.json',dict(task={'role':'final_review','options':{'final_part':'literature'}},
               finding_owners='finding-owners.json',review_preflight={'command':['unused']}))
            r=history_author.Review()
            with self.assertRaises(ValueError):r.find(1,'wrong','F','printed evidence',reach='prior')
            with self.assertRaises(ValueError):r.find(1,'n','F','printed evidence',reach=None)
            r.find(1,'n','F','Proof excerpt on page 17',reach='prior')
            with self.assertRaises(ValueError):
                r.find(2,'n','D','Ambiguous locator',reach='contribution',step=' ')
            r.find(2,'n','D','Dates of related works',reach='contribution',step='S2',use='use-3')
            self.assertEqual([v["component"] for v in r.findings],['prior:A/P',None])
            self.assertFalse(finding_errors(r.findings,owners))
            with self.assertRaises(ValueError):r.save('passed','too early')
            r.check(1,'gap','p. 17')
            with self.assertRaises(ValueError):r.check(1,'consistent','p. 1')
            r.check(2,'consistent','title page');r.check(3,'consistent','p. 16')
            with patch.object(history_author.subprocess,'run') as proc:
                r.save('needs_revision','Correct the historical proof assessment')
                proc.assert_called_once()
            record=review_transport.expand(load_json(w/'candidate.json'),index)
            validate(record,SCHEMAS['final_review'])
            self.assertEqual(record['checks'][0]['decision'],'gap')
            self.assertEqual(len(record['findings']),2)
            self.assertEqual((record['findings'][1]['step'], record['findings'][1]['use']),('S2','use-3'))
            self.assertTrue(review_transport.preflight_review_candidate(w,'candidate.json')['ok'])

    def test_history_returns_keep_unlinked_objections(self):
        q={'targets':{'C/P':{'findings':['F']}}}
        record={**blank_review(),'findings':[{'id':'F'},{'id':'other'}]}
        self.assertEqual(history_return.packet(q,record)['also_read'],['other'])
        old={'claims':[{'id':'C','priors':[{'id':'P','proof':'direct'}]}],'comparisons':[]}
        new=deepcopy(old)
        self.assertEqual(history_return.compare(old,new,q)['unchanged'],['C/P'])
        new['claims'][0]['priors'][0]['proof']='other'
        self.assertEqual(history_return.compare(old,new,q)['changes'],{'C/P':['proof']})
        record['findings'].pop(0)
        with self.assertRaises(ContractError):history_return.packet(q,record)


class Retry(unittest.TestCase):
    def setUp(self):
        self.bad=Result({'controller_error':'missing','candidate':blank_review()}, outcome='needs_revision',
                        retry_self=True,session_id='synthetic-error')
        self.good=Result(blank_review(),session_id='synthetic-complete')
        self.scopes={'left':{('A','prior_proof')},'right':{('B','prior_proof')}}
        self.task=SimpleNamespace(options={'final_part':'literature'})

    def test_one_partition_only_and_meter_both(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            ctx=Context(root,root,'fixture',{}, {},lambda:False,lambda *a:None)
            path=root/'usage-observation.json'
            first=[self.bad,self.good]
            ids=[r.session_id for r in first]
            usage=dict(input_tokens=7,cached_input_tokens=2,uncached_input_tokens=5,output_tokens=1)
            write_json(path,dict(sessions=ids,usage=usage,completed=True))
            def run(t,c,scopes,call,name):
                self.assertEqual(scopes,{'left-retry':self.scopes['left']})
                sid='synthetic-replacement'
                write_json(path,dict(sessions=[sid],usage=usage,completed=True))
                return [Result(blank_review(),session_id=sid)],[sid],usage
            results,sessions,cost,chosen=partition_retry.complete(
                self.task,ctx,self.scopes,None,run,(first,ids,usage))
            self.assertEqual(sessions,load_json(path)['sessions'])
            self.assertEqual(chosen['left'],('left-retry','synthetic-replacement'))
            self.assertIs(results[1],self.good)
            self.assertEqual(cost['input_tokens'],14)
            self.assertEqual(len(set(sessions)),3)
            self.assertEqual(sessions[0],'synthetic-complete')

    def test_never_replace_disputed_or_complete_decision(self):
        expected=self.scopes['left']
        self.assertTrue(partition_retry.coverage_only(self.bad,expected))
        x=self.bad.data['candidate']
        x['checks']=[dict(item='A',aspect='prior_proof',decision='consistent',reason='printed')]
        self.assertFalse(partition_retry.coverage_only(self.bad,expected))
        x['checks']*=2
        self.assertTrue(partition_retry.coverage_only(self.bad,expected))
        x['checks'][0]['decision']='gap'
        self.assertFalse(partition_retry.coverage_only(self.bad,expected))
        x['checks']=[];x['findings']=[{'id':'F'}]
        self.assertFalse(partition_retry.coverage_only(self.bad,expected))

    def test_repeat_counts_once_when_two_causes_overlap(self):
        job='final_review/literature'
        rows=[dict(id=str(i),generation=i,started=4*i,job=job,result={'usage':{'output_tokens':10}}) for i in [1,2]]
        reasons=[dict(seq=i,at=i,payload={'target':job}) for i in [5,6]]
        result=observed_cost(rows,{},[],reasons,{})
        self.assertEqual(result["repeat_by_role"][job]["output_tokens"],10)
        self.assertEqual(result["repeated"][0]["events"],[5,6])
