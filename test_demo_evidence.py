import unittest
from demo_evidence import compare

class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.structure={'input_name':'drugX'}
        self.row={'target_chemblid':'CHEMBL123','organism':'Homo sapiens','70%':'empty','80%':'active','90%':'both'}
        self.report={'identity_status':'matched','findings':[{'page':2,'quote':'In human cells drugX inhibits CHEMBL123.'}]}
    def test_exact_identity_is_only_candidate_for_manual_review(self):
        result=compare(self.report,self.structure,{'raw':[self.row]})
        self.assertEqual(result['status'],'needs_review');self.assertEqual(result['items'][0]['status'],'needs_review')
        self.assertEqual(result['items'][0]['prediction']['90%'],'both')
    def test_subtype_species_background_missing_and_conflicts(self):
        def make(quote,rows):return compare({'identity_status':'matched','findings':[{'page':1,'quote':quote}]},self.structure,{'raw':rows})
        self.assertEqual(make('human drugX inhibits CHEMBL124',[self.row])['items'][0]['status'],'not_covered')
        self.assertEqual(make('mouse drugX inhibits CHEMBL123',[self.row])['items'][0]['status'],'needs_review')
        self.assertEqual(make('human drugX and CHEMBL123 were mentioned',[self.row])['items'][0]['status'],'needs_review')
        self.assertEqual(make('human drugX inhibits CHEMBL123',[{**self.row,'organism':'Mus musculus'}])['items'][0]['status'],'species_mismatch')
        inactive={**self.row,'70%':'inactive','80%':'inactive','90%':'inactive'}
        self.assertEqual(make('human drugX inhibits CHEMBL123',[inactive])['items'][0]['status'],'possible_conflict')
        self.assertNotEqual(make('human drugX did not inhibit CHEMBL123',[inactive])['items'][0]['status'],'possible_conflict')
        self.assertEqual(make('human drugX affects an EGFR family receptor',[self.row])['items'],[])
        self.assertEqual(compare({**self.report,'identity_status':'independent'},self.structure,{'raw':[self.row]})['items'],[])
        self.assertEqual(compare(None,self.structure,{'raw':[]})['status'],'unavailable')
