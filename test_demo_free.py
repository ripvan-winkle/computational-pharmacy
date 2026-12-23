import unittest
from unittest.mock import patch
import demo_free
from open_access import OpenAccessUnavailable

class FreeToolsTests(unittest.TestCase):
    def setUp(self):
        self.papers=[{'pmid':'1','title':'gefitinib A','abstract':'','url':'https://pubmed.ncbi.nlm.nih.gov/1/'},
                     {'pmid':'2','title':'gefitinib B','abstract':'','url':'https://pubmed.ncbi.nlm.nih.gov/2/'}]
    def test_first_unavailable_then_second_pdf(self):
        plan={'tools':['A','B'],'query':'gefitinib','drug':'gefitinib','pmid':''}
        with patch('demo_free.search',return_value=self.papers),patch('demo_free.enrich',side_effect=lambda x:x),patch('demo_free.fetch_open_pdf',side_effect=[OpenAccessUnavailable('missing','not_available'),(b'pdf','PMC2.1')]),patch('demo_free.pdf_matches',return_value=True):
            saved=[];result=demo_free.run(plan,lambda x:None,saved.append)
        self.assertEqual(result['selected']['pmid'],'2')
        self.assertEqual([x['status'] for x in result['candidates']],['not_available','available'])
        self.assertEqual(saved,[b'pdf']);self.assertEqual(result['status'],'partial')
    def test_specified_pmid_never_switches(self):
        plan={'tools':['A','B'],'query':'query','drug':'','pmid':'1'}
        with patch('demo_free.search',return_value=self.papers) as search,patch('demo_free.enrich',side_effect=lambda x:x),patch('demo_free.fetch_open_pdf',side_effect=OpenAccessUnavailable('missing')) as fetch:
            result=demo_free.run(plan,lambda x:None,lambda x:self.fail('must not save'))
        search.assert_called_once_with('1[pmid]');self.assertEqual(fetch.call_count,1)
        self.assertEqual(fetch.call_args.args[0],'1');self.assertEqual(fetch.call_args.kwargs['timeout'],45)
        self.assertEqual(result['status'],'waiting_input');self.assertEqual(len(result['candidates']),1)

    def test_omitted_reading_plan_is_repaired_and_no_pdf_does_not_complete(self):
        from demo_planner import plan
        query='关于铜绿假单胞菌的文献并进行精读'
        route=plan(query,lambda _:{'tools':['A'],'query':'Pseudomonas aeruginosa'})
        self.assertEqual(route['tools'],['A','B'])
        with patch('demo_free.search',return_value=self.papers),patch('demo_free.enrich',side_effect=lambda x:x), \
             patch('demo_free.fetch_open_pdf',side_effect=OpenAccessUnavailable('no PDF','not_available')):
            result=demo_free.run(route,lambda _:None,lambda _:self.fail('no PDF expected'))
        self.assertEqual(result['status'],'waiting_input')
        self.assertEqual(len(result['candidates']),2)
        self.assertTrue(all(item['paper']['url'].startswith('https://pubmed.ncbi.nlm.nih.gov/') for item in result['candidates']))
    def test_no_results_and_b_only_need_input(self):
        with patch('demo_free.search',return_value=[]):
            self.assertEqual(demo_free.run({'tools':['A'],'query':'x','drug':'','pmid':''},lambda x:None,lambda x:None)['candidates'],[])
        result=demo_free.run({'tools':['B'],'query':'','drug':'','pmid':'','requires_document':True},lambda x:None,lambda x:None)
        self.assertEqual(result['status'],'waiting_input');self.assertIn('上传',result['message'])
    def test_prediction_uses_structure_only_and_preserves_human_and_raw(self):
        rows=[{'organism':'Homo sapiens','target_chemblid':'CHEMBL1','70%':'active','80%':'both','90%':'empty'}, {'organism':'Mus musculus'}]
        with patch('demo_free.public_json',return_value=rows) as request:
            result=demo_free.predict('CCO')
        self.assertEqual(request.call_args.args[1],{'smiles':'CCO'});self.assertEqual(result['raw'],rows)
        self.assertEqual(len(result['human']),1)
    def test_ambiguous_compound_fails_safely_and_other_step_survives(self):
        with patch('demo_free.public_json',return_value={'IdentifierList':{'CID':[1,2]}}):
            with self.assertRaises(ValueError):demo_free.resolve_compound('ambiguous')
        plan={'tools':['A','C'],'query':'x','drug':'drug','pmid':''}
        with patch('demo_free.search',return_value=self.papers),patch('demo_free.enrich',side_effect=lambda x:x),patch('demo_free.resolve_compound',side_effect=ValueError('ambiguous')):
            result=demo_free.run(plan,lambda x:None,lambda x:None)
        self.assertEqual(result['status'],'partial');self.assertEqual(len(result['candidates']),2)

    def test_explicit_cid_and_fulltext_failure_types(self):
        props={'PropertyTable':{'Properties':[{'CID':2519,'SMILES':'C'}]}}
        with patch('demo_free.public_json',return_value=props) as request:
            self.assertEqual(demo_free.resolve_compound('CID: 2519')['cid'],2519)
            self.assertIn('/cid/2519/',request.call_args.args[0])
        plan={'tools':['A','B'],'query':'x','drug':'','pmid':''}
        with patch('demo_free.search',return_value=self.papers),patch('demo_free.enrich',side_effect=lambda x:x), \
             patch('demo_free.fetch_open_pdf',side_effect=[OpenAccessUnavailable('busy','transient'),OpenAccessUnavailable('wrong','identity_unconfirmed')]):
            result=demo_free.run(plan,lambda x:None,lambda x:self.fail('must not save'))
        self.assertEqual([x['status'] for x in result['candidates']],['transient','identity_unconfirmed'])
