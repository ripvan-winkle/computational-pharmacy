import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.request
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
        paper = {'pmid': '123', 'title': title, 'journal': 'Example', 'date': '2024', 'url': 'https://pubmed.ncbi.nlm.nih.gov/123/'}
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
            self.assertEqual(client.get('/executions/00000000-0000-4000-8000-000000000000/events').status_code, 400)
            failed = client.post('/executions', content=b'%PDF-invalid')
            self.assertEqual(failed.status_code, 202)
            events = client.get('/executions/' + failed.json()['execution_id'] + '/events')
            self.assertIn('\"status\": \"failed\"', events.text)
            self.assertEqual(len(client.get('/readings').json()), 1)
            self.assertEqual(client.post('/read', content=b'%PDF-invalid').status_code, 400)
            self.assertEqual(client.post('/read', content=self.pdf).status_code, 200)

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


if __name__ == '__main__':
    unittest.main()
