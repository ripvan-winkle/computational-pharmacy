import json
import unittest
from pathlib import Path
from unittest.mock import patch
import demo_pipeline as pipeline


class DemoPipelineTests(unittest.TestCase):
    def test_records_actual_inputs_outputs_and_separates_model_from_evidence(self):
        # Synthetic PDF/HTTP exercise the pipeline; no private database is used.
        import fitz
        doc=fitz.open()
        for text in ('title', 'human 5-HT3A receptors in cells were examined experimentally using methods',
                     'As a control, ondansetron (1 nM) and d-tubocurarine (20 µM)\nthe inhibition obtained with d-tubocurarine and ondansetron was reduced at higher 5-HT concentrations'):
            doc.new_page().insert_text((40,80),text)
        for _ in range(6):doc.new_page()
        raw=doc.tobytes();doc.close()
        import hashlib
        original=hashlib.sha256
        class Digest:
            def hexdigest(self):return 'a3f5fcc2631916d60768a29aa2d1924dde59bc56e776006de5c270d2c3114440'
        def fakehash(data=b''):return Digest() if data==raw else original(data)
        outputs=[{'esearchresult':{'idlist':['26191003']}}, {'result':{'26191003':{'uid':'26191003','title':'test title'}}},
                 {'PropertyTable':{'Properties':[{'CID':4595,'SMILES':'fixed'}]}},
                 [{'target_chemblid':'CHEMBL1899','organism':'Homo sapiens','70%':'empty','80%':'active','90%':'both'}]]
        model=[{'claim':'图注显示对照结果。', 'quote':'ondansetron (1 nM)', 'chunk_id':0}, {'claim':'Evidence requires review.', 'quote':'ondansetron (1 nM)', 'chunk_id':0}]
        saved={};events=[]
        with patch('demo_pipeline.request_json',side_effect=outputs), patch('demo_pipeline.fetch_open_pdf',return_value=(raw,'PMC4490227.1')), \
             patch('demo_pipeline.hashlib.sha256',side_effect=fakehash),patch('demo_pipeline.targeted_findings',return_value=model):
            result=pipeline.run(lambda r:events.append(json.loads(json.dumps(r))),lambda b:saved.update(pdf=b),lambda:saved.get('pdf'))
        self.assertEqual(result['status'],'completed')
        self.assertEqual([e['stage'] for e in result['events']],['pubmed','pdf','structure','prediction','analysis','comparison'])
        self.assertEqual(result['events'][3]['input'],{'smiles':'fixed'})
        self.assertIn('80%=active',result['comparison']['interpretation'])
        self.assertIn('90%=both',result['comparison']['interpretation'])
        self.assertEqual(len(result['events'][4]['output']['findings']),1)
        self.assertEqual(result['events'][4]['output']['findings'][0]['claim_status'],'needs_review')
        self.assertEqual(events[0]['status'],'running')
