import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from case_repository import compare_case, load_case_sets, load_approved_case_sets


class CaseRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fixture = {'id':'synthetic-v1','schema_version':2,'synthetic':True,'title':'Synthetic test only',
                        'source_url':'https://example.org/test', 'cases':[{'id':'test-1','compound':'Target A',
                        'compound_aliases':['Alias A'], 'target':'Target Z', 'applicability':'Synthetic only',
                        'condition':'Condition B','pmids':['123'],'description':'Synthetic fixture, not a prediction.',
                        'source_url':'https://example.org/test-case'}]}
        (self.root / 'fixture.json').write_text(json.dumps(self.fixture))

    def tearDown(self): self.tmp.cleanup()

    def test_synthetic_never_enabled_by_default(self):
        self.assertEqual(load_case_sets(self.root), {})
        self.assertIn('synthetic-v1', load_case_sets(self.root, allow_synthetic=True))

    def test_exact_match_and_nonmatch_without_prediction(self):
        dataset = load_case_sets(self.root, allow_synthetic=True)['synthetic-v1']
        matched = compare_case(dataset, ' target a ', 'condition b', '123')
        self.assertEqual(matched['match_status'], 'matched')
        self.assertEqual(len(matched['matches']), 1)
        self.assertIn('未执行实时预测', matched['notice'])
        for compound, condition, pmid in [('Target X','Condition B','123'), ('Target A','Condition C','123'), ('Target A','Condition B','456')]:
            result = compare_case(dataset, compound, condition, pmid)
            self.assertEqual(result['match_status'], 'no_match')
            self.assertEqual(result['matches'], [])
            self.assertNotIn('score', result)
        self.assertEqual(compare_case(dataset, '', 'Condition B', '123')['status'], 'needs_input')

    def test_unsourced_or_invalid_cases_are_unavailable(self):
        self.fixture['synthetic'] = False
        self.fixture['cases'][0]['source_url'] = 'file:///private/secret'
        (self.root / 'fixture.json').write_text(json.dumps(self.fixture))
        self.assertEqual(load_case_sets(self.root), {})

    def test_duplicate_case_sets_are_not_selected_arbitrarily(self):
        self.fixture['synthetic'] = False
        (self.root / 'fixture.json').write_text(json.dumps(self.fixture))
        (self.root / 'duplicate.json').write_text(json.dumps(self.fixture))
        self.assertEqual(load_case_sets(self.root), {})

    def test_standalone_and_ambiguous_cases(self):
        dataset = load_case_sets(self.root, allow_synthetic=True)['synthetic-v1']
        result = compare_case(dataset, 'Alias A', 'Condition B')
        self.assertEqual(result['match_status'], 'matched')
        self.assertEqual(compare_case(dataset, 'Target Z', 'Condition B')['match_status'], 'no_match')
        dataset['cases'].append({**dataset['cases'][0], 'id':'second', 'pmids':['456']})
        result = compare_case(dataset, 'Target A', 'Condition B')
        self.assertEqual(result['status'], 'needs_input')
        self.assertIn('预存案例', result['notice'])

    def test_manifest_pins_source_and_synthetic_is_still_blocked(self):
        path = self.root / 'synthetic-v1.json'
        self.fixture['synthetic'] = False
        (self.root / 'fixture.json').unlink()
        path.write_text(json.dumps(self.fixture))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.root / 'manifest.json').write_text(json.dumps({'schema_version': 1, 'approved': {'synthetic-v1': digest}}))
        self.assertEqual(load_approved_case_sets(self.root)['synthetic-v1']['version_sha256'], digest)
        path.write_text(json.dumps({**self.fixture, 'title': 'tampered'}))
        self.assertEqual(load_approved_case_sets(self.root), {})
        self.fixture['synthetic'] = True
        path.write_text(json.dumps(self.fixture))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.root / 'manifest.json').write_text(json.dumps({'schema_version': 1, 'approved': {'synthetic-v1': digest}}))
        self.assertEqual(load_approved_case_sets(self.root), {})

    def test_bundled_egfr_case_and_unmatched_sample(self):
        root = Path(__file__).parent / 'cases'
        dataset = load_approved_case_sets(root)['gefitinib-egfr-nsclc-2004-v2']
        matched = compare_case(dataset, 'gefitinib', 'non-small-cell lung cancer', '15118073', 'EGFR')
        self.assertEqual(matched['match_status'], 'matched')
        self.assertEqual(matched['matches'][0]['source_url'], 'https://pubmed.ncbi.nlm.nih.gov/15118073/')
        self.assertEqual(len(matched['case_set_version']), 64)
        self.assertEqual(compare_case(dataset, '吉非替尼', 'non-small-cell lung cancer')['match_status'], 'matched')
        self.assertEqual(compare_case(dataset, 'EGFR', 'non-small-cell lung cancer')['match_status'], 'no_match')
        self.assertEqual(compare_case(dataset, 'gefitinib', 'non-small-cell lung cancer', '39377163')['match_status'], 'no_match')


if __name__ == '__main__': unittest.main()
