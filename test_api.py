import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.request
import uuid
from pathlib import Path
from unittest.mock import patch

import fitz
from fastapi.testclient import TestClient
import uvicorn

import app as core
from api import api


class ApiMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db, self.old_data = core.DB, core.DATA
        core.DB, core.DATA = Path(self.tmp.name) / 'test.db', Path(self.tmp.name) / 'data'
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 100), 'Participants slept for seven hours after treatment.')
        self.pdf = doc.tobytes()
        doc.close()

    def tearDown(self):
        core.DB, core.DATA = self.old_db, self.old_data
        self.tmp.cleanup()

    def test_search_execution_events_and_history(self):
        title = 'Participants slept for seven hours after treatment.'
        paper = {'pmid': '123', 'title': title, 'journal': 'Example', 'date': '2024', 'url': 'https://pubmed.ncbi.nlm.nih.gov/123/',
                 'abstract': 'Example abstract.', 'material_status': 'abstract'}
        def analyze(pages):
            return ([{'claim': 'Sleep was reported.', 'quote': title, 'page': 1,
                      'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        with patch('app.load_config'), patch('app.search', return_value=[paper]), patch('app.analyze_pages', side_effect=analyze), TestClient(api) as client:
            self.assertEqual(client.get('/health').json()['status'], 'ok')
            search = client.post('/search', json={'query': 'sleep'}).json()
            response = client.post('/executions', content=self.pdf, headers={'X-Run-Id': str(search['run_id']), 'X-Pmid': '123'})
            self.assertEqual(response.status_code, 202)
            execution_id = response.json()['execution_id']
            events = client.get('/executions/' + execution_id + '/events', headers={'Last-Event-ID': '2'})
            self.assertEqual(events.status_code, 200)
            ids = [int(line[4:]) for line in events.text.splitlines() if line.startswith('id: ')]
            self.assertEqual(ids, [3, 4, 5])
            report = client.get('/readings').json()[0]['report']
            self.assertEqual(report['selected']['paper']['pmid'], '123')
            self.assertEqual([e['seq'] for e in report['events']], [1, 2, 3, 4, 5])
            self.assertEqual(client.get('/page/' + report['id'] + '/1').status_code, 200)
            document = client.get('/document/' + report['id'])
            self.assertEqual(document.status_code, 200)
            self.assertEqual(document.content, self.pdf)
            self.assertEqual(client.get('/document/invalid').status_code, 404)
            self.assertEqual(client.get('/document/00000000-0000-4000-8000-000000000000').status_code, 404)
            self.assertEqual(client.get('/executions/00000000-0000-4000-8000-000000000000/events').status_code, 400)
            failed = client.post('/executions', content=b'%PDF-invalid')
            self.assertEqual(failed.status_code, 202)
            events = client.get('/executions/' + failed.json()['execution_id'] + '/events')
            self.assertIn('\"status\": \"failed\"', events.text)
            self.assertEqual(len(client.get('/readings').json()), 1)
            self.assertEqual(client.post('/read', content=b'%PDF-invalid').status_code, 400)
            self.assertEqual(client.post('/read', content=self.pdf).status_code, 200)

    def test_pdfjs_resources_are_served_locally_when_built(self):
        from api import DIST
        if not (DIST / 'index.html').is_file():
            self.skipTest('Build frontend first to test bundled PDF.js resources')
        with patch('app.load_config'), TestClient(api) as client:
            self.assertEqual(client.get('/pdfjs/cmaps/78-EUC-H.bcmap').status_code, 200)
            self.assertEqual(client.get('/pdfjs/standard_fonts/FoxitFixed.pfb').status_code, 200)
            self.assertEqual(client.get('/pdfjs/LICENSE').status_code, 200)
            self.assertEqual(client.get('/pdfjs/cmaps/not-existing.bcmap').status_code, 404)

    def test_workflow_plan_checks_saved_document_and_selection(self):
        paper = {'pmid': '123', 'title': 'Participants slept for seven hours after treatment.'}
        finding = {'claim': 'Sleep reported.', 'quote': paper['title'], 'page': 1,
                   'rect': core.extract_pages(self.pdf)[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch('app.load_config'), patch('app.analyze_pages', return_value=([finding], False)), TestClient(api) as client:
            with core.connect() as db:
                run_id = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('sleep', json.dumps([paper]))).lastrowid
            selected = core.find_selected(str(run_id), '123')
            report = core.read_pdf(self.pdf, 'sample.pdf', selected)
            context = {'query': 'sleep', 'document_id': report['id'], 'active_run_id': run_id,
                       'selected_run_id': run_id, 'pmid': '123'}
            response = client.post('/workflow/plan', json={'path': ['A', 'B'], 'context': context}).json()
            self.assertEqual(response['status'], 'ready')
            changed = {**context, 'pmid': '999'}
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B'], 'context': changed}).json()['status'], 'clarification')
            changed = {**context, 'active_run_id': run_id + 1}
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B'], 'context': changed}).json()['status'], 'clarification')
            c = {**context, 'compound': 'target', 'condition': 'condition', 'case_set_id': 'unknown'}
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B', 'C'], 'context': c}).json()['status'], 'blocked')
            (core.DATA / (report['id'] + '.pdf')).unlink()
            missing = client.post('/workflow/plan', json={'path': ['B'], 'context': context}).json()
            self.assertEqual(missing['status'], 'needs_input')
            self.assertIn('附件缺失', missing['reason'])

    def test_workflow_rejects_explicit_pmid_conflict_before_tools(self):
        paper = {'pmid': '39377163', 'title': 'Participants slept for seven hours after treatment.'}
        finding = {'claim': 'Sleep reported.', 'quote': paper['title'], 'page': 1,
                   'rect': core.extract_pages(self.pdf)[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch('app.load_config'), patch('app.analyze_pages', return_value=([finding], False)), TestClient(api) as client:
            with core.connect() as db:
                run_id = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('sleep', json.dumps([paper]))).lastrowid
            report = core.read_pdf(self.pdf, 'sample.pdf', core.find_selected(str(run_id), paper['pmid']))
            base = {'query': 'sleep', 'document_id': report['id'], 'pmid': '13054692',
                    'compound': 'target', 'condition': 'condition', 'case_set_id': 'missing'}
            with patch('app.read_pdf') as read, patch('app.search') as search:
                for path in (['B'], ['B', 'C'], ['A', 'B'], ['A', 'B', 'C']):
                    for extra in ({}, {'active_run_id': 12345}):
                        context = {**base, **extra}
                        with self.subTest(path=path, extra=extra):
                            plan = client.post('/workflow/plan', json={'path': path, 'context': context}).json()
                            self.assertEqual(plan['status'], 'clarification')
                            result = client.post('/workflow/execute', json={'request_id': str(uuid.uuid4()), 'path': path, 'context': context}).json()
                            self.assertEqual(result['status'], 'clarification')
                read.assert_not_called()
                search.assert_not_called()
            missing_case = {key: value for key, value in base.items() if key not in ('compound', 'condition', 'case_set_id')}
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B', 'C'], 'context': missing_case}).json()['status'], 'clarification')
            no_pmid = {key: value for key, value in base.items() if key != 'pmid'}
            plan = client.post('/workflow/plan', json={'path': ['A', 'B'], 'context': no_pmid}).json()
            self.assertEqual(plan['status'], 'needs_input')
            self.assertEqual(plan['next_stage'], 'B')
            self.assertIn('pmid', plan['missing'])
            with patch('app.search', return_value=[paper]), patch('app.read_pdf') as read:
                result = client.post('/workflow/execute', json={'request_id': str(uuid.uuid4()), 'path': ['A', 'B'], 'context': no_pmid}).json()
                self.assertEqual(result['status'], 'needs_input')
                self.assertEqual(result['next_stage'], 'B')
                self.assertIn('A', result['results'])
                read.assert_not_called()
            matching = {'document_id': report['id'], 'pmid': paper['pmid']}
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B'], 'context': matching}).json()['status'], 'ready')
            with patch('app.read_pdf', return_value={'id': 'new-report'}) as read:
                result = client.post('/workflow/execute', json={'request_id': str(uuid.uuid4()), 'path': ['B'], 'context': matching}).json()
                self.assertEqual(result['status'], 'completed')
                read.assert_called_once()
            independent = core.read_pdf(self.pdf, 'independent.pdf')
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B'], 'context': {'document_id': independent['id']}}).json()['status'], 'ready')
            self.assertEqual(client.post('/workflow/plan', json={'path': ['B'], 'context': {'document_id': independent['id'], 'pmid': paper['pmid']}}).json()['status'], 'clarification')

    def test_multiturn_session_resets_stale_selection_and_checks_document(self):
        first = {'pmid': '123', 'title': 'Participants slept for seven hours after treatment.'}
        second = {'pmid': '456', 'title': 'Another paper'}
        finding = {'claim': 'Sleep reported.', 'quote': first['title'], 'page': 1,
                   'rect': core.extract_pages(self.pdf)[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch('app.load_config'), patch('app.analyze_pages', return_value=([finding], False)), TestClient(api) as client:
            with core.connect() as db:
                run1 = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('first', json.dumps([first]))).lastrowid
                run2 = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('second', json.dumps([second]))).lastrowid
            report = core.read_pdf(self.pdf, 'first.pdf', core.find_selected(str(run1), '123'))
            session = client.post('/workflow/sessions').json()['session_id']
            url = '/workflow/sessions/' + session
            def update(kind, data):
                return client.post(url + '/' + kind, json={**data, 'expected_revision': client.get(url).json()['revision']})
            def attach(document_id, independent=False, revision=None):
                current = client.get(url).json()['revision'] if revision is None else revision
                return client.post(url + '/document', json={'document_id': document_id, 'independent': independent, 'expected_revision': current})
            self.assertEqual(update('list', {'run_id': run1}).json()['context']['active_run_id'], run1)
            self.assertEqual(update('select', {'run_id': run1, 'pmid': '123'}).json()['context']['pmid'], '123')
            self.assertEqual(attach(report['id']).status_code, 200)
            self.assertEqual(client.post(url + '/plan', json={'path': ['B'], 'expected_revision': client.get(url).json()['revision']}).json()['status'], 'ready')
            changed = update('list', {'run_id': run2}).json()['context']
            self.assertNotIn('pmid', changed)
            self.assertNotIn('document_id', changed)
            self.assertEqual(update('select', {'run_id': run1, 'pmid': '123'}).status_code, 400)
            self.assertEqual(update('select', {'run_id': run2, 'pmid': '456'}).status_code, 200)
            self.assertEqual(attach(report['id']).status_code, 400)
            self.assertNotIn('document_id', client.get(url).json()['context'])
            independent = attach(report['id'], independent=True).json()['context']
            self.assertNotIn('pmid', independent)
            self.assertNotIn('active_run_id', independent)
            self.assertEqual(independent['document_id'], report['id'])
            self.assertEqual(client.post(url + '/plan', json={'path': ['B'], 'expected_revision': client.get(url).json()['revision']}).json()['status'], 'ready')
            self.assertEqual(client.post(url + '/select', content=b'{invalid').status_code, 400)
            old_revision = client.get(url).json()['revision']
            new_topic = update('query', {'query': ' caffeine sleep '}).json()['context']
            self.assertEqual(new_topic, {'query': 'caffeine sleep'})
            for kind, payload in [('query', {'query': 'old topic'}), ('list', {'run_id': run1}),
                                  ('select', {'run_id': run1, 'pmid': '123'})]:
                self.assertEqual(client.post(url + '/' + kind, json={**payload, 'expected_revision': old_revision}).status_code, 409)
            with patch('app.search') as search, patch('workflow_agent.propose_path') as model:
                self.assertEqual(client.post(url + '/plan', json={'path': ['A'], 'expected_revision': old_revision}).status_code, 409)
                self.assertEqual(client.post(url + '/interpret', json={'question': 'old', 'expected_revision': old_revision}).status_code, 409)
                self.assertEqual(client.post(url + '/execute', json={'path': ['A'], 'request_id': str(uuid.uuid4()), 'expected_revision': old_revision}).status_code, 409)
                search.assert_not_called()
                model.assert_not_called()
            self.assertEqual(client.get(url).json()['context'], {'query': 'caffeine sleep'})
            self.assertEqual(client.post(url + '/plan', json={'path': ['A'], 'expected_revision': client.get(url).json()['revision']}).json()['status'], 'ready')
            self.assertEqual(client.post(url + '/plan', json={'path': ['B'], 'expected_revision': client.get(url).json()['revision']}).json()['status'], 'needs_input')
            self.assertEqual(attach(report['id'], revision=old_revision).status_code, 409)
            self.assertEqual(attach(report['id']).status_code, 400)
            self.assertEqual(client.get(url).json()['context'], {'query': 'caffeine sleep'})
            independent = attach(report['id'], independent=True).json()['context']
            self.assertEqual(independent, {'document_id': report['id']})
            update('list', {'run_id': run1})
            update('select', {'run_id': run1, 'pmid': '123'})
            self.assertEqual(attach(report['id']).status_code, 200)

    def test_session_late_result_does_not_attach_after_switch_and_back(self):
        entered, release = threading.Event(), threading.Event()
        def execute(*args):
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return {'status': 'completed', 'results': {'A': {'run_id': 99}}}
        with patch('app.load_config'), patch('workflow_agent.local_tools', return_value={}), \
             patch('workflow_agent.execute_workflow', side_effect=execute), TestClient(api) as client:
            with core.connect() as db:
                run1 = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('one', '[]')).lastrowid
                run2 = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('two', '[]')).lastrowid
            session = client.post('/workflow/sessions').json()['session_id']
            url = '/workflow/sessions/' + session
            def update(kind, data):
                return client.post(url + '/' + kind, json={**data, 'expected_revision': client.get(url).json()['revision']})
            update('list', {'run_id': run1})
            request = {'request_id': str(uuid.uuid4()), 'path': ['A'], 'expected_revision': client.get(url).json()['revision']}
            responses = []
            thread = threading.Thread(target=lambda: responses.append(client.post(url + '/execute', json=request)))
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                update('list', {'run_id': run2})
                update('list', {'run_id': run1})
            finally:
                release.set()
                thread.join(5)
            self.assertEqual(responses[0].json()['status'], 'stale_context')
            self.assertNotIn('results', responses[0].json())
            self.assertEqual(client.get(url).json()['context']['active_run_id'], run1)
            history = client.get(url + '/history').json()
            self.assertEqual(history[0]['request_id'], request['request_id'])
            self.assertEqual(history[0]['status'], 'completed')
            self.assertEqual(client.post(url + '/execute', json=request).status_code, 409)

    def test_session_interpret_late_result_is_discarded(self):
        entered, release = threading.Event(), threading.Event()
        def interpret(*args):
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return {'status': 'proposed', 'path': ['A'], 'suggested_query': 'old'}
        with patch('app.load_config'), patch('workflow_agent.interpret_question', side_effect=interpret), TestClient(api) as client:
            session = client.post('/workflow/sessions').json()['session_id']
            url = '/workflow/sessions/' + session
            def update(kind, data):
                return client.post(url + '/' + kind, json={**data, 'expected_revision': client.get(url).json()['revision']})
            update('query', {'query': 'old'})
            responses = []
            thread = threading.Thread(target=lambda: responses.append(client.post(url + '/interpret', json={'question': 'old question', 'expected_revision': client.get(url).json()['revision']})))
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                update('query', {'query': 'new'})
            finally:
                release.set()
                thread.join(5)
            self.assertEqual(responses[0].json()['status'], 'stale_context')
            self.assertNotIn('suggested_query', responses[0].json())
            self.assertEqual(client.get(url).json()['context'], {'query': 'new'})

    def test_session_requires_explicit_topic_confirmation_before_search(self):
        def model(value):
            return io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps(value)}}]}).encode())
        responses = [model({'path': ['A']}), model({'path': ['A'], 'query': 'metformin AND diabetes'}), model({'path': ['A']})]
        paper = {'pmid': '123', 'title': 'Example'}
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.load_config'), patch('app.search', return_value=[paper]) as search, \
             patch('urllib.request.urlopen', side_effect=responses), TestClient(api) as client:
            session = client.post('/workflow/sessions').json()
            url = '/workflow/sessions/' + session['session_id']
            with core.connect() as db:
                old_run = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('caffeine AND sleep', json.dumps([paper]))).lastrowid
                doc_id = str(uuid.uuid4())
                report = {'id': doc_id, 'selected': {'run_id': old_run, 'paper': paper}, 'identity_status': 'matched'}
                db.execute('INSERT INTO readings(id,filename,report) VALUES (?,?,?)', (doc_id, 'old.pdf', json.dumps(report)))
            core.DATA.mkdir(exist_ok=True)
            (core.DATA / (doc_id + '.pdf')).write_bytes(self.pdf)
            def bind_old(revision):
                state = client.post(url + '/list', json={'run_id': old_run, 'expected_revision': revision}).json()
                state = client.post(url + '/select', json={'run_id': old_run, 'pmid': '123', 'expected_revision': state['revision']}).json()
                return client.post(url + '/document', json={'document_id': doc_id, 'expected_revision': state['revision']}).json()
            current = client.post(url + '/query', json={'query': 'caffeine AND sleep', 'expected_revision': session['revision']}).json()
            current = bind_old(current['revision'])
            interpreted = client.post(url + '/interpret', json={'question': '换个主题，只检索 metformin AND diabetes 的文献', 'expected_revision': current['revision']}).json()
            self.assertTrue(interpreted['query_confirmation_required'])
            self.assertTrue(interpreted['topic_change_requested'])
            self.assertIsNone(interpreted['suggested_query'])
            request = {'path': ['A'], 'request_id': str(uuid.uuid4()), 'expected_revision': interpreted['revision']}
            self.assertEqual(client.post(url + '/execute', json=request).status_code, 409)
            self.assertEqual(client.post(url + '/plan', json={'path': ['A'], 'expected_revision': interpreted['revision']}).status_code, 409)
            self.assertEqual(client.post(url + '/confirm-query', json={'mode': 'current', 'expected_revision': interpreted['revision']}).status_code, 400)
            search.assert_not_called()
            # Explicitly setting a new topic is safe even when the model failed to extract one.
            current = client.post(url + '/query', json={'query': 'metformin AND diabetes', 'expected_revision': interpreted['revision']}).json()
            self.assertEqual(client.post(url + '/execute', json={'path': ['A'], 'request_id': str(uuid.uuid4()), 'expected_revision': current['revision']}).json()['status'], 'completed')
            self.assertEqual(search.call_args.args[0], 'metformin AND diabetes')
            # A new suggested topic is not applied until confirmed; confirming clears old selection context.
            current = client.post(url + '/query', json={'query': 'caffeine AND sleep', 'expected_revision': current['revision']}).json()
            current = bind_old(current['revision'])
            interpreted = client.post(url + '/interpret', json={'question': '换个主题，只检索 metformin AND diabetes 的文献', 'expected_revision': current['revision']}).json()
            self.assertEqual(interpreted['suggested_query'], 'metformin AND diabetes')
            self.assertEqual(client.get(url).json()['context']['query'], 'caffeine AND sleep')
            confirmed = client.post(url + '/confirm-query', json={'mode': 'suggested', 'expected_revision': interpreted['revision']}).json()
            self.assertEqual(confirmed['context'], {'query': 'metformin AND diabetes'})
            self.assertEqual(client.post(url + '/execute', json={'path': ['A'], 'request_id': str(uuid.uuid4()), 'expected_revision': confirmed['revision']}).json()['status'], 'completed')
            # Explicit reuse retains the existing topic only when no change was requested.
            interpreted = client.post(url + '/interpret', json={'question': '继续检索', 'expected_revision': confirmed['revision']}).json()
            confirmed = client.post(url + '/confirm-query', json={'mode': 'current', 'expected_revision': interpreted['revision']}).json()
            self.assertEqual(confirmed['context']['query'], 'metformin AND diabetes')
            self.assertEqual(client.post(url + '/execute', json={'path': ['A'], 'request_id': str(uuid.uuid4()), 'expected_revision': confirmed['revision']}).json()['status'], 'completed')
            self.assertTrue(all(call.args[0] == 'metformin AND diabetes' for call in search.call_args_list))

    def test_open_pdf_requires_selection_and_returns_verified_bytes(self):
        from open_access import OpenAccessUnavailable
        with patch('app.load_config'), TestClient(api) as client:
            with core.connect() as db:
                run_id = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('test', json.dumps([{'pmid':'123'}]))).lastrowid
            with patch('open_access.fetch_open_pdf', return_value=(self.pdf, 'PMC456.1')) as fetch:
                self.assertEqual(client.post('/open-pdf', json={'run_id':run_id, 'pmid':'456'}).status_code, 400)
                fetch.assert_not_called()
                response = client.post('/open-pdf', json={'run_id':run_id, 'pmid':'123'})
                self.assertEqual(response.content, self.pdf)
                self.assertEqual(response.headers['x-pmc-version'], 'PMC456.1')
            with patch('open_access.fetch_open_pdf', side_effect=OpenAccessUnavailable('请上传 PDF')):
                self.assertEqual(client.post('/open-pdf', json={'run_id':run_id, 'pmid':'123'}).status_code, 404)

    def test_workflow_history_distinguishes_ended_request_from_needs_input(self):
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.load_config'), patch('app.search', return_value=[{'pmid': '123', 'title': 'Example'}]), TestClient(api) as client:
            session = client.post('/workflow/sessions').json()
            url = '/workflow/sessions/' + session['session_id']
            current = client.post(url + '/query', json={'query': 'sleep', 'expected_revision': session['revision']}).json()
            result = client.post(url + '/execute', json={'request_id': str(uuid.uuid4()), 'path': ['A', 'B'],
                                                           'expected_revision': current['revision']}).json()
            self.assertEqual(result['status'], 'needs_input')
            history = client.get(url + '/history').json()
            self.assertEqual(history[0]['status'], 'completed')
            self.assertEqual(history[0]['outcome'], 'needs_input')
            self.assertEqual(history[0]['path'], ['A', 'B'])
            self.assertIn('document_id', history[0]['reason'])

    def test_case_workflow_uses_verified_selection_and_preserves_report(self):
        case_set = {'id': 'test-case', 'title': 'Synthetic fixture', 'source_url': 'https://example.org/source',
                    'version_sha256': 'a' * 64,
                    'cases': [{'id': 'test', 'compound': 'target', 'compound_aliases': [], 'target': 'gene', 'applicability': 'test only', 'condition': 'condition', 'pmids': ['123'],
                               'description': 'Synthetic fixture only', 'source_url': 'https://example.org/case'}]}
        paper = {'pmid': '123', 'title': 'Participants slept for seven hours after treatment.'}
        finding = {'claim': 'Sleep reported.', 'quote': paper['title'], 'page': 1,
                   'rect': core.extract_pages(self.pdf)[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.load_config'), patch('app.analyze_pages', return_value=([finding], False)), \
             patch('api.load_approved_case_sets', return_value={'test-case': case_set}), TestClient(api) as client:
            with core.connect() as db:
                run_id = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('sleep', json.dumps([paper]))).lastrowid
            report = core.read_pdf(self.pdf, 'sample.pdf', core.find_selected(str(run_id), paper['pmid']))
            session = client.post('/workflow/sessions').json()
            url = '/workflow/sessions/' + session['session_id']
            current = client.post(url + '/list', json={'run_id': run_id, 'expected_revision': session['revision']}).json()
            current = client.post(url + '/select', json={'run_id': run_id, 'pmid': '123', 'expected_revision': current['revision']}).json()
            current = client.post(url + '/document', json={'document_id': report['id'], 'expected_revision': current['revision']}).json()
            current = client.post(url + '/case', json={'case_set_id': 'test-case', 'compound': 'target', 'condition': 'condition', 'expected_revision': current['revision']}).json()
            self.assertEqual(client.post(url + '/plan', json={'path': ['B', 'C'], 'expected_revision': current['revision']}).json()['status'], 'ready')
            result = client.post(url + '/execute', json={'request_id': str(uuid.uuid4()), 'path': ['B', 'C'], 'expected_revision': current['revision']}).json()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['results']['C']['match_status'], 'matched')
            self.assertEqual(result['results']['C']['case_set_version'], 'a' * 64)
            self.assertIn('未执行实时预测', result['results']['C']['notice'])
            current = client.post(url + '/case', json={'case_set_id': 'test-case', 'compound': 'different', 'condition': 'condition', 'expected_revision': current['revision']}).json()
            result = client.post(url + '/execute', json={'request_id': str(uuid.uuid4()), 'path': ['B', 'C'], 'expected_revision': current['revision']}).json()
            self.assertEqual(result['results']['C']['match_status'], 'no_match')
            self.assertEqual(result['results']['C']['matches'], [])
            self.assertTrue(result['results']['B']['reading_id'])
            changed_set = {**case_set, 'version_sha256': 'b' * 64}
            with patch('api.load_approved_case_sets', return_value={'test-case': changed_set}):
                plan = client.post(url + '/plan', json={'path': ['B', 'C'], 'expected_revision': current['revision']}).json()
                self.assertEqual(plan['status'], 'needs_input')
                self.assertIn('case_set_version', plan['missing'])
                with patch('app.read_pdf') as read:
                    result = client.post(url + '/execute', json={'request_id': str(uuid.uuid4()), 'path': ['B', 'C'], 'expected_revision': current['revision']}).json()
                    self.assertEqual(result['status'], 'needs_input')
                    read.assert_not_called()

    def test_standalone_case_needs_no_pdf_and_target_is_not_compound(self):
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), TestClient(api) as client:
            session = client.post('/workflow/sessions').json()
            url = '/workflow/sessions/' + session['session_id']
            case_id = 'gefitinib-egfr-nsclc-2004-v2'
            current = client.post(url + '/case', json={'case_set_id': case_id, 'compound': '吉非替尼',
                'target': 'EGFR', 'condition': 'non-small-cell lung cancer', 'expected_revision': session['revision']}).json()
            self.assertEqual(client.post(url + '/plan', json={'path': ['C'], 'expected_revision': current['revision']}).json()['status'], 'ready')
            with patch('app.read_pdf') as read:
                result = client.post(url + '/execute', json={'request_id': str(uuid.uuid4()), 'path': ['C'], 'expected_revision': current['revision']}).json()
                read.assert_not_called()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['results']['C']['matches'][0]['target'], 'EGFR')
            self.assertEqual(result['results']['C']['matches'][0]['pmids'], ['15118073'])
            current = client.post(url + '/case', json={'case_set_id': case_id, 'compound': 'EGFR',
                'condition': 'non-small-cell lung cancer', 'expected_revision': current['revision']}).json()
            result = client.post(url + '/execute', json={'request_id': str(uuid.uuid4()), 'path': ['C'], 'expected_revision': current['revision']}).json()
            self.assertEqual(result['results']['C']['match_status'], 'no_match')

    def test_graph_local_search_and_read_rebinds_matching_pmid(self):
        from workflow_agent import execute_workflow, local_tools
        title = 'Participants slept for seven hours after treatment.'
        paper = {'pmid': '123', 'title': title}
        finding = {'claim': 'Sleep reported.', 'quote': title, 'page': 1,
                   'rect': core.extract_pages(self.pdf)[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.search', return_value=[paper]), patch('app.analyze_pages', return_value=([finding], False)):
            with core.connect() as db:
                old_run = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('old', json.dumps([paper]))).lastrowid
            original = core.read_pdf(self.pdf, 'sample.pdf', core.find_selected(str(old_run), '123'))
            context = {'query': 'new', 'document_id': original['id'], 'pmid': '123',
                       'selected_run_id': old_run, 'active_run_id': old_run}
            result = execute_workflow(['A', 'B'], context, local_tools())
        self.assertEqual(result['status'], 'completed')
        new_run = result['results']['A']['run_id']
        self.assertNotEqual(new_run, old_run)
        with core.connect() as db:
            row = db.execute('SELECT report FROM readings WHERE id=?', (result['results']['B']['reading_id'],)).fetchone()
        saved = json.loads(row[0])
        self.assertEqual(saved['selected']['run_id'], new_run)
        self.assertEqual(saved['selected']['paper']['pmid'], '123')
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.load_config'), patch('app.search', return_value=[paper]), \
             patch('app.analyze_pages', return_value=([finding], False)), TestClient(api) as client:
            request = {'request_id': str(uuid.uuid4()), 'path': ['A', 'B', 'C'],
                       'context': {**context, 'compound': 'target', 'condition': 'condition', 'case_set_id': 'missing'}}
            result = client.post('/workflow/execute', json=request).json()
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['next_stage'], 'C')
            self.assertEqual(set(result['results']), {'A', 'B'})
            first_id = result['results']['B']['reading_id']
            self.assertEqual(client.post('/workflow/execute', json=request).json()['results']['B']['reading_id'], first_id)
            events = client.get('/workflow/executions/' + request['request_id'] + '/events').text
            records = [json.loads(line[6:]) for line in events.splitlines() if line.startswith('data: ')]
            self.assertEqual([(record['stage'], record['status']) for record in records],
                             [('A', 'running'), ('A', 'completed'), ('B', 'running'), ('B', 'completed'), ('workflow', 'blocked')])
            self.assertTrue(all('elapsed_ms' in record for record in records))

    def test_workflow_execution_idempotency_and_retrieval(self):
        request_id = str(uuid.uuid4())
        body = {'request_id': request_id, 'path': ['A'], 'context': {'query': 'sleep', 'private_extra': 'secret'}}
        outcome = {'status': 'completed', 'path': ['A'], 'results': {'A': {'status': 'success', 'run_id': 1}}}
        with patch('app.load_config'), patch('workflow_agent.local_tools', return_value={}), \
             patch('workflow_agent.execute_workflow', return_value=outcome) as execute, TestClient(api) as client:
            self.assertEqual(client.post('/workflow/execute', json=body).json(), outcome)
            self.assertEqual(client.post('/workflow/execute', json=body).json(), outcome)
            self.assertEqual(execute.call_count, 1)
            conflict = client.post('/workflow/execute', json={**body, 'context': {'query': 'different'}})
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(execute.call_count, 1)
            recorded = client.get('/workflow/executions/' + request_id).json()
            self.assertEqual(recorded['result'], outcome)
            self.assertEqual(recorded['snapshot'], {'path': ['A'], 'context': {'query': 'sleep'}})
            self.assertNotIn('secret', json.dumps(recorded))
            events = client.get('/workflow/executions/' + request_id + '/events')
            self.assertIn('"stage": "workflow"', events.text)
            resumed = client.get('/workflow/executions/' + request_id + '/events', headers={'Last-Event-ID': '1'})
            self.assertEqual(resumed.text, '')
            self.assertEqual(client.get('/workflow/executions/not-valid').status_code, 404)

    def test_workflow_interpret_sends_only_question_and_never_executes(self):
        def model(path):
            return io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps({'path': path})}}]}).encode())
        with patch.dict(os.environ, {'NB_API_KEY': 'test'}), patch('app.load_config'), \
             patch('urllib.request.urlopen', side_effect=[model(['A']), model(['A', 'C'])]) as network, TestClient(api) as client:
            context = {'query': 'sleep', 'private_context': 'should-not-be-sent'}
            result = client.post('/workflow/interpret', json={'question': '检索睡眠文献', 'context': context}).json()
            self.assertEqual(result['status'], 'proposed')
            self.assertEqual(result['path'], ['A'])
            body = network.call_args.args[0].data.decode()
            self.assertNotIn('should-not-be-sent', body)
            self.assertEqual(client.post('/workflow/interpret', json={'question': '继续', 'context': context}).json()['status'], 'clarification')
            with core.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)

    def test_workflow_concurrent_same_id_does_not_duplicate_execution(self):
        request_id = str(uuid.uuid4())
        body = {'request_id': request_id, 'path': ['A'], 'context': {'query': 'sleep'}}
        entered, release = threading.Event(), threading.Event()
        calls = []
        def execute(*args):
            calls.append(1)
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return {'status': 'completed', 'path': ['A'], 'results': {}}
        with patch('app.load_config'), patch('workflow_agent.local_tools', return_value={}), \
             patch('workflow_agent.execute_workflow', side_effect=execute), TestClient(api) as client:
            responses = []
            thread = threading.Thread(target=lambda: responses.append(client.post('/workflow/execute', json=body)))
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(client.post('/workflow/execute', json=body).status_code, 409)
                self.assertEqual(client.get('/workflow/executions/' + request_id).json()['status'], 'running')
            finally:
                release.set()
                thread.join(5)
            self.assertEqual(len(calls), 1)
            self.assertEqual(responses[0].status_code, 200)

    def test_workflow_stage_event_streams_before_tool_finishes(self):
        entered, release = threading.Event(), threading.Event()
        def search(_query):
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return [{'pmid': '123', 'title': 'Example'}]
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        base = 'http://127.0.0.1:%d' % sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.load_config'), patch('app.search', side_effect=search):
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            posts = []
            try:
                deadline = time.monotonic() + 5
                while not server.started and time.monotonic() < deadline: time.sleep(.01)
                self.assertTrue(server.started)
                request_id = str(uuid.uuid4())
                body = json.dumps({'request_id': request_id, 'path': ['A'], 'context': {'query': 'sleep'}}).encode()
                def post():
                    with urllib.request.urlopen(urllib.request.Request(base + '/workflow/execute', data=body,
                                                headers={'Content-Type': 'application/json'})) as response:
                        posts.append(json.load(response))
                client_thread = threading.Thread(target=post)
                client_thread.start()
                self.assertTrue(entered.wait(3))
                with urllib.request.urlopen(base + '/workflow/executions/' + request_id + '/events', timeout=5) as response:
                    self.assertEqual(response.readline().decode().strip(), 'id: 1')
                    self.assertIn('"status": "running"', response.readline().decode())
                    release.set()
                    self.assertIn('"stage": "workflow"', response.read().decode())
                client_thread.join(5)
                self.assertEqual(posts[0]['status'], 'completed')
                request = urllib.request.Request(base + '/workflow/executions/' + request_id + '/events', headers={'Last-Event-ID': '1'})
                with urllib.request.urlopen(request) as response:
                    lines = response.read().decode()
                self.assertIn('id: 2', lines)
                self.assertNotIn('id: 1\n', lines)
            finally:
                release.set()
                server.should_exit = True
                thread.join(5)
                sock.close()

    def test_real_http_stream_before_model_finishes(self):
        entered, release = threading.Event(), threading.Event()
        def analyze(pages):
            entered.set()
            if not release.wait(10): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep was reported.', 'quote': 'Participants slept for seven hours after treatment.',
                      'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        with patch('app.load_config'), patch('app.analyze_pages', side_effect=analyze):
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(server.started)
                base = 'http://127.0.0.1:%d' % port
                with urllib.request.urlopen(urllib.request.Request(base + '/executions', data=self.pdf)) as response:
                    execution_id = json.load(response)['execution_id']
                self.assertTrue(entered.wait(3))
                with urllib.request.urlopen(base + '/executions/' + execution_id + '/events', timeout=5) as response:
                    self.assertEqual(response.readline().decode().strip(), 'id: 1')
                    self.assertTrue(entered.is_set())
                    release.set()
                    self.assertIn('"status": "completed"', response.read().decode())
            finally:
                release.set()
                server.should_exit = True
                thread.join(5)
                sock.close()
                self.assertFalse(thread.is_alive())

    def test_cancel_endpoint_emits_terminal_event(self):
        with patch('app.load_config'), TestClient(api) as client:
            run_id = core.start_execution('sample.pdf')
            result = client.post('/executions/' + run_id + '/cancel')
            self.assertEqual(result.json()['status'], 'cancelled')
            events = client.get('/executions/' + run_id + '/events')
            self.assertIn('"status": "cancelled"', events.text)
            self.assertEqual(client.post('/executions/' + run_id + '/cancel').json()['status'], 'cancelled')
            self.assertEqual(client.post('/executions/not-valid/cancel').status_code, 400)

    def test_retry_plan_http_only_previews_exact_pdf(self):
        pages = core.extract_pages(self.pdf)
        with patch('app.load_config'), TestClient(api) as client:
            run_id = core.start_execution('sample.pdf')
            with core.connect() as db:
                db.execute('INSERT INTO execution_document_digests(run_id,sha256) VALUES (?,?)', (run_id, core.hashlib.sha256(self.pdf).hexdigest()))
            core.analyze_batch_plan(core.plan_analysis_batches(pages),
                                    lambda batch: (_ for _ in ()).throw(RuntimeError('provider secret')), run_id=run_id)
            core.record_event(run_id, 'execution', 'failed', 'local', 'failed')
            with patch('app.request_findings') as model:
                response = client.post('/executions/' + run_id + '/retry-plan', content=self.pdf)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['retry_batches'], [0])
                self.assertIn('未调用模型', response.json()['notice'])
                changed_bytes = client.post('/executions/' + run_id + '/retry-plan', content=self.pdf + b'\n% changed metadata')
                self.assertEqual(changed_bytes.status_code, 400)
                self.assertIn('原始 PDF 版本', changed_bytes.json()['error'])
                changed = fitz.open()
                changed.new_page().insert_text((72, 100), 'Different document content.')
                response = client.post('/executions/' + run_id + '/retry-plan', content=changed.tobytes())
                changed.close()
                self.assertEqual(response.status_code, 400)
                self.assertIn('不一致', response.json()['error'])
                model.assert_not_called()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_react_candidate_workflow_and_replay(self):
        from playwright.sync_api import sync_playwright
        from api import DIST
        self.assertTrue((DIST / 'index.html').is_file(), 'Run npm run build in frontend first')
        entered, release = threading.Event(), threading.Event()
        title = 'Participants slept for seven hours after treatment.'
        paper = {'pmid': '123', 'title': title, 'journal': 'Example', 'date': '2024', 'url': 'https://pubmed.ncbi.nlm.nih.gov/123/',
                 'abstract': 'Example abstract.', 'material_status': 'abstract'}
        other = {'pmid': '42', 'title': 'Another paper', 'journal': 'Example', 'date': '2024',
                 'url': 'https://pubmed.ncbi.nlm.nih.gov/42/', 'abstract': '', 'material_status': 'metadata_only'}
        calls = []
        def analyze(pages):
            calls.append(1)
            entered.set()
            if not release.wait(10): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep was reported.', 'quote': title, 'page': 1,
                      'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        with patch('app.load_config'), patch('app.search', return_value=[paper, other]), patch('app.analyze_pages', side_effect=analyze):
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and time.monotonic() < deadline: time.sleep(.01)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    base = 'http://127.0.0.1:%d' % port
                    posts = []
                    page.on('request', lambda req: posts.append(req.url) if req.method == 'POST' and req.url.endswith('/executions') else None)
                    page.goto(base + '/workspace')
                    page.get_by_placeholder('输入 PubMed 检索词').fill('sleep')
                    page.get_by_role('button', name='检索文献').click()
                    page.get_by_placeholder('题名、期刊、日期或 PMID').fill('no match')
                    page.get_by_text('没有匹配结果', exact=False).wait_for()
                    self.assertIn('0 / 2', page.locator('main').inner_text())
                    self.assertEqual(page.get_by_role('button', name='选择此论文精读').count(), 0)
                    page.get_by_placeholder('题名、期刊、日期或 PMID').fill(' 123 ')
                    page.get_by_text('当前显示 1 / 2 条').wait_for()
                    page.get_by_role('button', name='清空筛选').click()
                    page.get_by_text('当前显示 2 / 2 条').wait_for()
                    page.get_by_placeholder('题名、期刊、日期或 PMID').fill('123')
                    page.get_by_text('查看摘要').click()
                    self.assertTrue(page.get_by_text('Example abstract.').is_visible())
                    page.get_by_role('button', name='选择此论文精读').click()
                    self.assertIn('123', page.locator('.selected').inner_text())
                    page.locator('input[type=file]').set_input_files({'name': 'sample.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                    page.get_by_role('button', name='上传并精读').click()
                    self.assertTrue(entered.wait(3))
                    page.get_by_text('analysis · running', exact=False).wait_for()
                    page.reload()
                    page.get_by_text('analysis · running', exact=False).wait_for()
                    release.set()
                    page.get_by_text('模型解读，需人工核对', exact=False).wait_for()
                    self.assertEqual(len(posts), 1)
                    self.assertEqual(len(calls), 1)
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.wait_for_function("document.querySelector('.page canvas')?.dataset.ready === 'true'")
                    self.assertEqual(page.locator('.mark').count(), 1)
                    page.wait_for_function("(() => {const r=document.querySelector('.mark').getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0})()")
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.wait_for_function("(() => {const r=document.querySelector('.mark').getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0})()")
                    original_width = page.locator('.page canvas').bounding_box()['width']
                    page.get_by_role('button', name='放大').click()
                    page.get_by_text('150%', exact=False).wait_for()
                    page.wait_for_function("document.querySelector('.page canvas')?.dataset.ready === 'true'")
                    self.assertGreater(page.locator('.page canvas').bounding_box()['width'], original_width)
                    self.assertEqual(page.locator('.mark').count(), 1)
                    page.locator('summary').get_by_text('历史检索', exact=True).click()
                    page.get_by_role('button', name='sleep ·', exact=False).click()
                    page.get_by_role('button', name='sample.pdf ·', exact=False).click()
                    for _ in range(5): page.get_by_role('button', name='下一步').click()
                    page.get_by_text('模型解读，需人工核对', exact=False).wait_for()
                    self.assertIn('历史回放', page.locator('main').inner_text())
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.wait_for_function("document.querySelector('.page canvas')?.dataset.ready === 'true'")
                    page.get_by_role('button', name='上一步').click()
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    page.get_by_role('button', name='下一步').click()
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.get_by_role('button', name='退出回放').click()
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    page.get_by_role('button', name='sample.pdf ·', exact=False).click()
                    for _ in range(5): page.get_by_role('button', name='下一步').click()
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.locator('li').filter(has_text='PMID 42').get_by_role('button', name='选择此论文精读').click()
                    self.assertIn('42', page.locator('.selected').inner_text())
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    self.assertNotIn('已分析', page.locator('main').inner_text())
                    self.assertEqual(page.locator('input[type=file]').evaluate('(el) => el.files.length'), 0)
                    page.locator('li').filter(has_text='PMID 123').get_by_role('button', name='选择此论文精读').click()
                    release.clear()
                    entered.clear()
                    page.locator('input[type=file]').set_input_files({'name': 'second.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    page.get_by_role('button', name='上传并精读').click()
                    self.assertTrue(entered.wait(3))
                    page.get_by_text('analysis · running', exact=False).wait_for()
                    self.assertTrue(page.locator('li').filter(has_text='PMID 42').get_by_role('button', name='选择此论文精读').is_disabled())
                    page.get_by_role('button', name='sample.pdf ·', exact=False).click()
                    for _ in range(5): page.get_by_role('button', name='下一步').click()
                    self.assertIn('历史回放', page.locator('main').inner_text())
                    release.set()
                    page.wait_for_function("!document.querySelector('input[type=file]').disabled")
                    self.assertIn('历史回放', page.locator('main').inner_text())
                    page.get_by_role('button', name='退出回放').click()
                    self.assertIn('second.pdf', page.locator('main').inner_text())
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.locator('input[type=file]').set_input_files({'name': 'broken.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-bad'})
                    page.get_by_role('button', name='上传并精读').click()
                    page.locator('p[aria-live="polite"]').filter(has_text='精读未完成').wait_for()
                    self.assertIn('无法读取 PDF', page.locator('p[aria-live="polite"]').filter(has_text='精读未完成').inner_text())
                    self.assertNotIn('精读未完成：精读未完成', page.locator('main').inner_text())
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    self.assertNotIn('execution · completed', page.locator('main').inner_text())
                    self.assertNotIn('已分析', page.locator('main').inner_text())
                    page.get_by_role('button', name='sample.pdf ·', exact=False).click()
                    for _ in range(5): page.get_by_role('button', name='下一步').click()
                    page.get_by_text('模型解读，需人工核对', exact=False).wait_for()
                    page.locator('input[type=file]').set_input_files({'name': 'broken2.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-bad'})
                    self.assertNotIn('历史回放', page.locator('main').inner_text())
                    page.get_by_role('button', name='上传并精读').click()
                    page.locator('p[aria-live="polite"]').filter(has_text='精读未完成').wait_for()
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page canvas').count(), 0)
                    browser.close()
            finally:
                release.set()
                server.should_exit = True
                thread.join(5)
                sock.close()
                self.assertFalse(thread.is_alive())

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_react_ambiguous_groups_and_percentage_display(self):
        from playwright.sync_api import sync_playwright
        from api import DIST
        self.assertTrue((DIST / 'index.html').is_file(), 'Run npm run build in frontend first')
        quote = 'Group A changed by -20 mg, Group B by 30 mg; p<=0.05.'
        document = fitz.open()
        pdfpage = document.new_page(width=900)
        pdfpage.insert_text((50, 100), quote)
        raw = document.tobytes()
        document.close()
        model = [{'claim': 'Group A changed by 30 mg.', 'quote': quote, 'chunk_id': 0, 'section': '关键结果',
                  'evidence_fields': {'group': 'Group A', 'value': '30', 'p_value': '0.05'}}]
        percent_quote = 'The response was 20% with p<=0.05.'
        second = fitz.open()
        second.new_page().insert_text((50, 100), percent_quote)
        percent_pdf = second.tobytes()
        second.close()
        percent_model = [{'claim': 'The response was 20%.', 'quote': percent_quote, 'chunk_id': 0,
                          'section': '关键结果', 'evidence_fields': {'value': '20', 'p_value': '0.05'}}]
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '1'}), \
             patch('app.load_config'), patch('app.request_findings', side_effect=[model, percent_model]):
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and time.monotonic() < deadline: time.sleep(.01)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.goto('http://127.0.0.1:%d/workspace' % sock.getsockname()[1])
                    page.locator('input[type=file]').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': raw})
                    page.get_by_role('button', name='上传并精读').click()
                    page.get_by_text('组别或数值对应关系无法确认', exact=False).wait_for()
                    self.assertNotIn('Group A changed by 30 mg.', page.locator('main').inner_text())
                    self.assertNotIn('数值：30', page.locator('main').inner_text())
                    self.assertIn(quote, page.locator('main').inner_text())
                    page.locator('input[type=file]').set_input_files({'name': 'percent.pdf', 'mimeType': 'application/pdf', 'buffer': percent_pdf})
                    page.get_by_role('button', name='上传并精读').click()
                    page.get_by_text('组别或数值对应关系无法确认', exact=False).wait_for()
                    self.assertIn(percent_quote, page.locator('main').inner_text())
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(5)
                sock.close()
                self.assertFalse(thread.is_alive())

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_react_cancel_during_model_does_not_show_late_report(self):
        from playwright.sync_api import sync_playwright
        from api import DIST
        self.assertTrue((DIST / 'index.html').is_file(), 'Run npm run build in frontend first')
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original_read = core.read_pdf
        def tracked(*args, **kwargs):
            try: return original_read(*args, **kwargs)
            finally: finished.set()
        def analyze(pages):
            entered.set()
            if not release.wait(10): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep reported.', 'quote': 'Participants slept for seven hours after treatment.',
                      'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        with patch('app.load_config'), patch('app.read_pdf', side_effect=tracked), patch('app.analyze_pages', side_effect=analyze):
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and time.monotonic() < deadline: time.sleep(.01)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.goto('http://127.0.0.1:%d/workspace' % sock.getsockname()[1])
                    page.locator('input[type=file]').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                    page.get_by_role('button', name='上传并精读').click()
                    self.assertTrue(entered.wait(3))
                    page.get_by_role('button', name='取消精读').click()
                    page.get_by_text('执行已取消', exact=False).first.wait_for()
                    release.set()
                    self.assertTrue(finished.wait(3))
                    page.wait_for_function("!document.querySelector('input[type=file]').disabled")
                    self.assertEqual(page.locator('article').count(), 0)
                    with core.connect() as db:
                        self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
                    browser.close()
            finally:
                release.set()
                server.should_exit = True
                thread.join(5)
                sock.close()
                self.assertFalse(thread.is_alive())

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_lite_selected_paper_automatically_reads_open_pdf(self):
        from playwright.sync_api import sync_playwright
        title = 'Participants slept for seven hours after treatment.'
        paper = {'pmid':'123','title':title,'url':'https://pubmed.ncbi.nlm.nih.gov/123/', 'journal':'Test','date':'2024'}
        def analyze(pages):
            return ([{'claim':'Sleep was reported.', 'quote':title,'page':1,
                      'rect':pages[0]['blocks'][0]['rect'],'width':595,'height':842,'origin':'text'}],False)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
        server=uvicorn.Server(uvicorn.Config(api,log_level='error'))
        with patch('app.load_config'), patch('app.search',return_value=[paper]), patch('app.analyze_pages',side_effect=analyze), \
             patch('open_access.fetch_open_pdf',return_value=(self.pdf,'PMC456.1')) as fetch:
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
            try:
                deadline=time.monotonic()+5
                while not server.started and time.monotonic()<deadline: time.sleep(.01)
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True);page=browser.new_page()
                    page.goto('http://127.0.0.1:%d/' % sock.getsockname()[1])
                    page.get_by_role('button',name='检索文献',exact=True).click()
                    page.get_by_role('button',name='选择此论文精读').click()
                    page.get_by_text('来源：PMID 123',exact=False).wait_for()
                    fetch.assert_called_once_with('123')
                    self.assertIn('Sleep was reported.',page.locator('main').inner_text())
                    page.get_by_role('button',name='吉非替尼案例').click()
                    page.get_by_text('检索词：gefitinib AND EGFR AND non-small cell lung cancer；返回 1 条').wait_for()
                    page.get_by_text('来源：PMID 123',exact=False).wait_for()
                    self.assertEqual(fetch.call_count, 2)
                    self.assertNotIn('未执行实时预测',page.locator('main').inner_text())
                    browser.close()
            finally:
                server.should_exit=True;thread.join(5);sock.close()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_lite_examples_upload_and_history(self):
        from playwright.sync_api import sync_playwright
        title = 'Participants slept for seven hours after treatment.'
        paper = {'pmid':'123', 'title':title, 'url':'https://pubmed.ncbi.nlm.nih.gov/123/',
                 'journal':'Test', 'date':'2024', 'abstract':'Example abstract.', 'material_status':'abstract'}
        entered, release = threading.Event(), threading.Event()
        def analyze(pages):
            entered.set()
            if not release.wait(5): raise RuntimeError('test timeout')
            return ([{'claim':'Sleep was reported.', 'quote':title, 'page':1,
                      'rect':pages[0]['blocks'][0]['rect'], 'width':595, 'height':842, 'origin':'text'}], False)
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        other = {**paper, 'pmid':'456', 'title':'A different paper'}
        with patch('app.load_config'), patch('app.search', return_value=[paper, other]) as search, patch('app.analyze_pages', side_effect=analyze), patch('open_access.fetch_open_pdf', side_effect=__import__('open_access').OpenAccessUnavailable('未找到开放全文，请上传 PDF。')):
            thread = threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True); thread.start()
            try:
                deadline=time.monotonic()+5
                while not server.started and time.monotonic()<deadline: time.sleep(.01)
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True); page=browser.new_page()
                    page.add_init_script("Object.defineProperty(crypto, 'randomUUID', {value: undefined})")
                    page.goto('http://127.0.0.1:%d/' % sock.getsockname()[1])
                    page.get_by_role('button',name='检索文献',exact=True).click()
                    page.get_by_text('检索词：caffeine AND sleep；返回 2 条').wait_for()
                    self.assertFalse(page.get_by_text('Example abstract.').first.is_visible())
                    page.get_by_text('查看摘要').first.click()
                    page.get_by_text('Example abstract.').first.wait_for()
                    search.assert_called_once_with('caffeine AND sleep')
                    page.get_by_role('button',name='选择此论文精读').first.click()
                    page.get_by_text('已选 PMID 123').wait_for()
                    self.assertTrue(page.get_by_role('button',name='上传并精读').is_disabled())
                    page.get_by_label('为所选论文上传 PDF').set_input_files({'name':'old.pdf','mimeType':'application/pdf','buffer':self.pdf})
                    page.get_by_role('button',name='选择此论文精读').nth(1).click()
                    page.get_by_text('已选 PMID 456').wait_for()
                    self.assertEqual(page.get_by_label('为所选论文上传 PDF').input_value(), '')
                    self.assertTrue(page.get_by_role('button',name='上传并精读').is_disabled())
                    self.assertTrue(page.get_by_label('上传 PDF',exact=True).is_disabled())
                    page.get_by_role('button',name='选择此论文精读').first.click()
                    page.get_by_label('为所选论文上传 PDF').set_input_files({'name':'old.pdf','mimeType':'application/pdf','buffer':self.pdf})
                    page.get_by_label('科研问题').fill('')
                    self.assertTrue(page.get_by_role('button',name='开始分析').is_disabled())
                    page.get_by_role('button',name='上传并精读').click()
                    self.assertTrue(entered.wait(3))
                    self.assertTrue(page.get_by_role('button',name='选择此论文精读').nth(1).is_disabled())
                    release.set()
                    page.get_by_text('来源：PMID 123',exact=False).wait_for()
                    self.assertNotIn('进行中', page.locator('aside').inner_text())
                    page.get_by_role('button',name='吉非替尼案例').click()
                    page.get_by_text('检索词：gefitinib AND EGFR AND non-small cell lung cancer；返回 2 条').wait_for()
                    page.get_by_text('未找到开放全文，请上传 PDF。',exact=False).first.wait_for()
                    self.assertEqual(page.get_by_label('上传 PDF',exact=True).input_value(), '')
                    self.assertIn('吉非替尼', page.get_by_label('科研问题').input_value())
                    page.get_by_role('button',name='新任务').click()
                    page.get_by_label('上传 PDF').set_input_files({'name':'test.pdf','mimeType':'application/pdf','buffer':self.pdf})
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('Sleep was reported.',exact=False).first.wait_for()
                    page.get_by_role('button',name='查看原文',exact=False).first.click()
                    page.wait_for_function("document.querySelector('.page canvas')?.dataset.ready === 'true'")
                    page.get_by_role('button',name='Close').click()
                    page.get_by_role('button',name='新任务').click()
                    page.get_by_role('button',name='历史精读回放').click()
                    page.get_by_text('历史回放 ·',exact=False).wait_for()
                    page.get_by_role('button',name='吉非替尼案例').click()
                    page.get_by_text('检索词：gefitinib AND EGFR AND non-small cell lung cancer；返回 2 条').wait_for()
                    page.get_by_text('未找到开放全文，请上传 PDF。',exact=False).first.wait_for()
                    self.assertNotIn('未执行实时预测',page.locator('main').inner_text())
                    browser.close()
            finally:
                release.set();server.should_exit=True;thread.join(5);sock.close()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_react_workflow_proposal_and_actual_stage_events(self):
        from playwright.sync_api import sync_playwright
        from api import DIST
        self.assertTrue((DIST / 'index.html').is_file(), 'Run npm run build in frontend first')
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def search(_query):
            entered.set()
            if not release.wait(10): raise RuntimeError('timeout')
            finished.set()
            return [{'pmid': '123', 'title': 'Example', 'journal': 'J', 'date': '2024', 'url': 'https://example.org'}]
        payload = json.dumps({'choices': [{'message': {'content': json.dumps({'path': ['A']})}}]}).encode()
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(api, log_level='error'))
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}), \
             patch('app.load_config'), patch('app.search', side_effect=search), \
             patch('urllib.request.urlopen', side_effect=[io.BytesIO(payload), io.BytesIO(payload)]):
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and time.monotonic() < deadline: time.sleep(.01)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.add_init_script("Object.defineProperty(crypto, 'randomUUID', {value: undefined})")
                    page.goto('http://127.0.0.1:%d/workspace' % sock.getsockname()[1])
                    panel = page.get_by_role('region', name='工作流实验')
                    panel.get_by_placeholder('输入检索主题').fill('sleep')
                    panel.get_by_role('button', name='设置主题').click()
                    panel.get_by_text('当前主题：sleep', exact=False).wait_for()
                    panel.get_by_placeholder('例如：检索咖啡因与睡眠的文献').fill('检索睡眠文献')
                    panel.get_by_role('button', name='解析请求').click()
                    panel.get_by_text('模型提议：文献检索', exact=False).wait_for()
                    self.assertTrue(panel.get_by_role('button', name='执行提议路径').is_disabled())
                    panel.get_by_role('button', name='明确沿用当前主题').click()
                    panel.get_by_text('将检索：sleep', exact=False).wait_for()
                    panel.get_by_placeholder('例如：检索咖啡因与睡眠的文献').fill('请继续检索睡眠文献')
                    self.assertEqual(panel.get_by_role('button', name='执行提议路径').count(), 0)
                    panel.get_by_role('button', name='解析请求').click()
                    panel.get_by_role('button', name='明确沿用当前主题').click()
                    panel.get_by_role('button', name='执行提议路径').click()
                    self.assertTrue(entered.wait(3))
                    panel.get_by_text('文献检索 · running', exact=False).first.wait_for()
                    release.set()
                    self.assertTrue(finished.wait(3))
                    panel.get_by_text('工作流 · completed', exact=False).wait_for()
                    self.assertIn('文献检索', panel.inner_text())
                    page.locator('summary').get_by_text('历史检索', exact=True).click()
                    page.get_by_role('button', name='sleep ·', exact=False).wait_for()
                    page.get_by_placeholder('输入 PubMed 检索词').fill('second topic')
                    page.get_by_role('button', name='检索文献', exact=True).click()
                    page.get_by_text('检索完成，共 1 条', exact=False).wait_for()
                    panel.get_by_label('历史检索').locator('option').filter(has_text='second topic').wait_for(state='attached')
                    browser.close()
            finally:
                release.set()
                server.should_exit = True
                thread.join(5)
                sock.close()
                self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main()
