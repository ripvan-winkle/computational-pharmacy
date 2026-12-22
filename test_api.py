import json
import os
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
                    page.goto(base)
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
                    page.wait_for_function("document.querySelector('.page img').naturalWidth > 0")
                    self.assertEqual(page.locator('.mark').count(), 1)
                    page.get_by_text('历史检索').click()
                    page.get_by_role('button', name='sleep ·', exact=False).click()
                    page.get_by_role('button', name='sample.pdf ·', exact=False).click()
                    for _ in range(5): page.get_by_role('button', name='下一步').click()
                    page.get_by_text('模型解读，需人工核对', exact=False).wait_for()
                    self.assertIn('历史回放', page.locator('main').inner_text())
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.wait_for_function("document.querySelector('.page img').naturalWidth > 0")
                    page.get_by_role('button', name='上一步').click()
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page img').count(), 0)
                    page.get_by_role('button', name='下一步').click()
                    self.assertEqual(page.locator('.page img').count(), 0)
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.get_by_role('button', name='退出回放').click()
                    self.assertEqual(page.locator('.page img').count(), 0)
                    page.get_by_role('button', name='sample.pdf ·', exact=False).click()
                    for _ in range(5): page.get_by_role('button', name='下一步').click()
                    page.get_by_role('button', name='查看原文', exact=False).click()
                    page.locator('li').filter(has_text='PMID 42').get_by_role('button', name='选择此论文精读').click()
                    self.assertIn('42', page.locator('.selected').inner_text())
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page img').count(), 0)
                    self.assertNotIn('已分析', page.locator('main').inner_text())
                    self.assertEqual(page.locator('input[type=file]').evaluate('(el) => el.files.length'), 0)
                    page.locator('li').filter(has_text='PMID 123').get_by_role('button', name='选择此论文精读').click()
                    release.clear()
                    entered.clear()
                    page.locator('input[type=file]').set_input_files({'name': 'second.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                    self.assertEqual(page.locator('article').count(), 0)
                    self.assertEqual(page.locator('.page img').count(), 0)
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
                    self.assertEqual(page.locator('.page img').count(), 0)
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
                    self.assertEqual(page.locator('.page img').count(), 0)
                    browser.close()
            finally:
                release.set()
                server.should_exit = True
                thread.join(5)
                sock.close()
                self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main()
