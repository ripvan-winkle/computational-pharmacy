import io
import http.client
import json
import os
import tempfile
import sqlite3
import unittest
import threading
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch

import fitz
import app


class FakeResponse(io.BytesIO):
    pass


class ReadingTests(unittest.TestCase):
    def test_local_settings(self):
        config = Path(self.temp.name) / '.env'
        config.write_text("NB_API_KEY='example'\nNB_MODEL=file-model\nOTHER=ignored\n")
        with patch.dict(os.environ, {'NB_MODEL': 'shell-model'}, clear=True):
            app.load_config(config)
            self.assertEqual(os.environ['NB_API_KEY'], 'example')
            self.assertEqual(os.environ['NB_MODEL'], 'shell-model')
            self.assertNotIn('OTHER', os.environ)

    def test_pubmed_abstract_and_metadata_levels(self):
        search_result = {'esearchresult': {'idlist': ['1', '2', '1']}}
        summary = {'result': {'1': {'title': 'Paper 1'}, '2': {'title': 'Paper 2'}}}
        xml = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID>
            <Article><Abstract><AbstractText Label="RESULTS">Twenty <i>participants</i>.</AbstractText></Abstract></Article>
            </MedlineCitation></PubmedArticle><PubmedArticle><MedlineCitation><PMID>2</PMID>
            <Article/></MedlineCitation></PubmedArticle></PubmedArticleSet>'''
        responses = [FakeResponse(json.dumps(search_result).encode()), FakeResponse(json.dumps(summary).encode()), FakeResponse(xml)]
        with patch('urllib.request.urlopen', side_effect=responses):
            papers = app.search('test')
        self.assertEqual([p['pmid'] for p in papers], ['1', '2'])
        self.assertEqual(papers[0]['material_status'], 'abstract')
        self.assertEqual(papers[0]['abstract'], 'RESULTS: Twenty participants.')
        self.assertEqual(papers[1]['material_status'], 'metadata_only')
        self.assertEqual(papers[1]['abstract'], '')
        responses = [FakeResponse(json.dumps(search_result).encode()), FakeResponse(json.dumps(summary).encode()), FakeResponse(b'<broken')]
        with patch('urllib.request.urlopen', side_effect=responses), self.assertRaisesRegex(ValueError, '无法解析'):
            app.search('test')

    def test_legacy_database_migration_preserves_history(self):
        with sqlite3.connect(app.DB) as db:
            db.execute('CREATE TABLE runs (id INTEGER PRIMARY KEY, query TEXT, result TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)')
            db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('legacy', '[]'))
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT query,result FROM runs').fetchone(), ('legacy', '[]'))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], app.SCHEMA_VERSION)
            self.assertIsNotNone(db.execute("SELECT name FROM sqlite_master WHERE name='execution_events'").fetchone())
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 1)
            db.execute('PRAGMA user_version = 999')
        with self.assertRaisesRegex(RuntimeError, '数据库版本高于'):
            app.connect()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db, self.old_data = app.DB, app.DATA
        app.DB = Path(self.temp.name) / 'test.db'
        app.DATA = Path(self.temp.name) / 'data'
        document = fitz.open()
        page = document.new_page()
        page.insert_text((72, 100), 'Participants slept for seven hours after treatment.')
        self.pdf = document.tobytes()
        document.close()

    def tearDown(self):
        app.DB, app.DATA = self.old_db, self.old_data
        self.temp.cleanup()

    def test_reading_persists_verified_quote_and_page(self):
        response = {'choices':[{'message':{'content':json.dumps({'findings':[
            {'claim':'The study reports sleep duration.', 'chunk_id':0,
             'quote':'Participants slept for seven hours after treatment.'},
            {'claim':'Invented result', 'chunk_id':0, 'quote':'not in the source'}
        ]})}}]}
        with patch.dict(os.environ, {'NB_API_KEY':'test'}), patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(response).encode())):
            report = app.read_pdf(self.pdf, 'sample.pdf')
        self.assertEqual(len(report['findings']), 1)
        self.assertEqual(report['findings'][0]['page'], 1)
        self.assertTrue((app.DATA / (report['id'] + '.pdf')).exists())
        with app.connect() as db:
            saved = json.loads(db.execute('SELECT report FROM readings').fetchone()[0])
        self.assertEqual(saved, report)
        self.assertEqual(app.extract_pages((app.DATA / (report['id'] + '.pdf')).read_bytes())[0]['page'], 1)

    def test_execution_events_persist_in_order_and_resume(self):
        run_id = app.start_execution('sample.pdf')
        app.record_event(run_id, 'parse', 'running', 'local', '开始')
        app.record_event(run_id, 'parse', 'completed', 'local', '完成')
        app.record_event(run_id, 'execution', 'completed', 'local', '已保存')
        events = app.execution_events(run_id, after=1)
        self.assertEqual([event['seq'] for event in events], [2, 3])
        self.assertEqual(events[-1]['status'], 'completed')
        with self.assertRaises(ValueError):
            app.record_event(run_id, 'parse', 'running', 'local', '迟到')

    def test_failure_is_recorded_without_leaking_exception(self):
        with patch('app.extract_pages', side_effect=RuntimeError('private secret')):
            with self.assertRaises(RuntimeError):
                app.read_pdf(self.pdf, 'sample.pdf')
        with app.connect() as db:
            run_id, status = db.execute('SELECT id,status FROM execution_runs').fetchone()
        self.assertEqual(status, 'failed')
        self.assertEqual(app.execution_events(run_id)[-1]['status'], 'failed')
        self.assertNotIn('private secret', json.dumps(app.execution_events(run_id)))

    def test_restart_recovery_requires_single_server_lock(self):
        lock = app.acquire_server_lock()
        try:
            with self.assertRaisesRegex(RuntimeError, '已有服务'):
                app.acquire_server_lock()
            run_id = app.start_execution('sample.pdf')
            app.record_event(run_id, 'parse', 'running', 'local', '开始')
            app.recover_interrupted_executions()
            events = app.execution_events(run_id)
            self.assertEqual(events[-1]['status'], 'failed')
            self.assertIn('服务已重启', events[-1]['summary'])
        finally:
            lock.close()

    def test_model_structure_and_numeric_conflicts(self):
        pages = [{'page': 1, 'blocks': [{'text': 'The sample size was 20 participants.', 'rect': [0, 0, 100, 10]}], 'width': 100, 'height': 100, 'origin': 'text'}]
        def run(findings):
            payload = {'choices': [{'message': {'content': json.dumps({'findings': findings})}}]}
            with patch.dict(os.environ, {'NB_API_KEY': 'test'}), patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                return app.analyze_pages(pages)
        for value in (None, [None]):
            with self.assertRaisesRegex(RuntimeError, '格式无效'):
                run(value)
        quote = 'The sample size was 20 participants.'
        with self.assertRaisesRegex(ValueError, '未返回可核对'):
            run([{'claim': 'Sample size was 9999', 'chunk_id': 0, 'quote': quote}])
        verified, _ = run([{'claim': 'Sample size was 20', 'chunk_id': 0, 'quote': quote}])
        self.assertEqual(len(verified), 1)
        self.assertEqual(verified[0]['quote_status'], 'matched')
        self.assertEqual(verified[0]['claim_status'], 'needs_review')

    def test_matching_quote_does_not_verify_semantics(self):
        quote = 'Group A received 20 mg and group B received 10 mg.'
        pages = [{'page': 1, 'blocks': [{'text': quote, 'rect': [0, 0, 100, 10]}],
                  'width': 100, 'height': 100, 'origin': 'text'}]
        claims = ['Group A received 20 g.', 'Group A received 10 mg and group B received 20 mg.',
                  'Group B received 20 mg.', 'Group A received 20 mg.']
        payload = {'choices': [{'message': {'content': json.dumps({'findings': [
            {'claim': claim, 'chunk_id': 0, 'quote': quote} for claim in claims]})}}]}
        with patch.dict(os.environ, {'NB_API_KEY': 'test'}), patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
            findings, _ = app.analyze_pages(pages)
        self.assertEqual(len(findings), len(claims))
        self.assertTrue(all(f['quote_status'] == 'matched' and f['claim_status'] == 'needs_review' for f in findings))

    def test_chinese_adjacent_numbers_and_percentages(self):
        for quote, good, bad in [
            ('The sample size was 20 participants.', '样本量为20人', '样本量为9999人'),
            ('本研究共纳入1234名受试者，成功率为12.5%。', '纳入1234人，成功率12.5%。', '纳入1235人，成功率12.5%。'),
            ('本研究共纳入1234名受试者，成功率为12.5%。', '成功率为12.5%。', '成功率为15.2%。'),
        ]:
            pages = [{'page': 1, 'blocks': [{'text': quote, 'rect': [0, 0, 100, 10]}],
                      'width': 100, 'height': 100, 'origin': 'text'}]
            payload = {'choices': [{'message': {'content': json.dumps({'findings': [
                {'claim': good, 'chunk_id': 0, 'quote': quote},
                {'claim': bad, 'chunk_id': 0, 'quote': quote}]}, ensure_ascii=False)}}]}
            with self.subTest(quote=quote, bad=bad), patch.dict(os.environ, {'NB_API_KEY': 'test'}), \
                 patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                findings, _ = app.analyze_pages(pages)
                self.assertEqual([f['claim'] for f in findings], [good])
                self.assertEqual(findings[0]['claim_status'], 'needs_review')

    def test_missing_key_and_invalid_pdf(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, '未配置'):
                app.read_pdf(self.pdf, 'sample.pdf')
        with self.assertRaises(ValueError):
            app.extract_pages(b'%PDF-invalid')

    def test_coverage_reports_block_limit_and_per_block_clipping(self):
        base = app.extract_pages(self.pdf)[0]
        for count, length in ((1, 2001), (101, 20), (1, 20)):
            page = dict(base, blocks=[{'text': 'x' * length, 'rect': [20, 20, 100, 30]} for _ in range(count)])
            findings = [{'claim': 'Example', 'quote': 'x' * 8, 'page': 1, 'rect': [20, 20, 100, 30],
                         'width': base['width'], 'height': base['height'], 'origin': 'text'}]
            with self.subTest(count=count, length=length), patch('app.extract_pages', return_value=[page]), \
                 patch('app.analyze_pages', return_value=(findings, False)):
                report = app.read_pdf(self.pdf, 'sample.pdf')
                self.assertEqual(report['coverage']['total_blocks'], count)
                self.assertEqual(report['coverage']['sent_blocks'], min(count, 100))
                self.assertEqual(report['coverage']['clipped_blocks'], int(length > 2000) * min(count, 100))
                self.assertEqual(report['truncated'], count > 100 or length > 2000)

    def test_http_bad_model_responses_and_pdf_recover(self):
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request(raw):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
            conn.request('POST', '/read', raw, {'Content-Type': 'application/pdf'})
            response = conn.getresponse()
            result = (response.status, json.loads(response.read()))
            conn.close()
            return result
        try:
            with patch.dict(os.environ, {'NB_API_KEY': 'test'}):
                for content in (json.dumps({'findings': None}), json.dumps({'findings': [None]}), '{bad json'):
                    payload = {'choices': [{'message': {'content': content}}]}
                    with patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                        status, body = request(self.pdf)
                    self.assertEqual(status, 400)
                    self.assertTrue(body.get('error'))
                status, body = request(b'%PDF-invalid')
                self.assertEqual(status, 400)
                self.assertIn('PDF', body['error'])
                with app.connect() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
                payload = {'choices': [{'message': {'content': json.dumps({'findings': [
                    {'claim': 'Sleep duration was reported.', 'chunk_id': 0,
                     'quote': 'Participants slept for seven hours after treatment.'}]})}}]}
                with patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                    status, body = request(self.pdf)
                self.assertEqual(status, 200)
                self.assertEqual(len(body['findings']), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_async_execution_stream_and_resume(self):
        entered, release = threading.Event(), threading.Event()
        def model(pages):
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep was reported.', 'quote': 'Participants slept for seven hours after treatment.',
                      'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        try:
            with patch('app.analyze_pages', side_effect=model):
                req = urllib.request.Request(base + '/executions', data=self.pdf, headers={'Content-Type': 'application/pdf'})
                with urllib.request.urlopen(req) as response:
                    self.assertEqual(response.status, 202)
                    execution_id = json.load(response)['execution_id']
                self.assertTrue(entered.wait(3))
                events = app.execution_events(execution_id)
                self.assertEqual(events[-1]['stage'], 'analysis')
                self.assertEqual(events[-1]['status'], 'running')
                release.set()
                request = urllib.request.Request(base + '/executions/' + execution_id + '/events', headers={'Last-Event-ID': '2'})
                with urllib.request.urlopen(request, timeout=5) as response:
                    lines = response.read().decode().splitlines()
                ids = [int(line[4:]) for line in lines if line.startswith('id: ')]
                self.assertEqual(ids, [3, 4, 5])
                self.assertEqual(app.execution_events(execution_id)[-1]['status'], 'completed')
                with app.connect() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 1)
                with urllib.request.urlopen(request, timeout=5) as response:
                    self.assertEqual(response.read().decode().splitlines()[0], 'id: 3')
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_ocr_scan_and_mixed_page(self):
        source = fitz.open()
        page = source.new_page(width=400, height=300)
        page.insert_text((30, 100), 'Participants received treatment for seven days.', fontsize=18)
        image = page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes('png')
        source.close()
        doc = fitz.open()
        for mixed in (False, True):
            page = doc.new_page(width=400, height=300)
            page.insert_image(page.rect, stream=image)
            if mixed:
                page.insert_text((190, 285), 'Page 2')
        raw = doc.tobytes()
        doc.close()
        pages = app.extract_pages(raw)
        for i, page in enumerate(pages, 1):
            self.assertEqual(page['page'], i)
            self.assertFalse(page['ocr_failed'])
            body = next(b for b in page['blocks'] if 'Participants' in b['text'])
            self.assertIn('treatment', body['text'])
            self.assertTrue(0 <= body['rect'][0] < body['rect'][2] <= page['width'])
        self.assertEqual(pages[1]['origin'], 'mixed')
        with patch.object(fitz.Page, 'get_textpage_ocr', side_effect=RuntimeError('OCR unavailable')):
            failed = app.extract_pages(raw)
        self.assertTrue(all(p['ocr_failed'] for p in failed))
        self.assertTrue(any('Page 2' in b['text'] for b in failed[1]['blocks']))

    def test_ocr_chinese_scan(self):
        source = fitz.open()
        page = source.new_page(width=400, height=300)
        page.insert_text((30, 100), '研究结果显示治疗有效', fontname='china-s', fontsize=22)
        image = page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes('png')
        doc = fitz.open()
        page = doc.new_page(width=400, height=300)
        page.insert_image(page.rect, stream=image)
        pages = app.extract_pages(doc.tobytes())
        self.assertEqual(pages[0]['page'], 1)
        self.assertIn('研究结果显示治疗有效', ' '.join(b['text'] for b in pages[0]['blocks']))
        self.assertEqual(pages[0]['origin'], 'ocr')
        source.close()
        doc.close()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_browser_selection_isolation(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest('Playwright is not installed')
        title = 'Participants slept for seven hours after treatment.'
        def paper(pmid):
            return {'pmid': pmid, 'title': title, 'journal': 'Example', 'date': '2024',
                    'url': 'https://pubmed.ncbi.nlm.nih.gov/' + pmid + '/'}
        with app.connect() as db:
            first = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('first', json.dumps([paper('39377163')]))).lastrowid
            other = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', ('other', json.dumps([paper('42')]))).lastrowid
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch('app.search', return_value=[paper('77')]), patch('app.analyze_pages', return_value=([{
                'claim': 'Sleep duration was reported.', 'quote': title, 'page': 1,
                'rect': app.extract_pages(self.pdf)[0]['blocks'][0]['rect'],
                'width': 595, 'height': 842, 'origin': 'text'}], False)), sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                requests = []
                page.on('request', lambda req: requests.append(req) if req.url.endswith('/executions') and req.method == 'POST' else None)
                page.goto('http://127.0.0.1:%d/' % server.server_port)
                page.locator('summary').click()
                page.get_by_role('button', name='first ·', exact=False).click()
                page.get_by_role('button', name='选择此论文精读').click()
                self.assertIn('39377163', page.locator('#selected').inner_text())
                page.get_by_role('button', name='other ·', exact=False).click()
                self.assertIn('独立精读', page.locator('#selected').inner_text())
                page.locator('#pdf').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                page.locator('#read').click()
                page.get_by_text('模型解读，需人工核对', exact=False).wait_for()
                self.assertNotIn('x-pmid', requests[-1].headers)
                self.assertNotIn('x-run-id', requests[-1].headers)
                with app.connect() as db:
                    report = json.loads(db.execute('SELECT report FROM readings ORDER BY rowid DESC LIMIT 1').fetchone()[0])
                self.assertIsNone(report['selected'])
                page.get_by_role('button', name='选择此论文精读').click()
                self.assertIn('42', page.locator('#selected').inner_text())
                page.locator('#clear-selection').click()
                self.assertIn('独立精读', page.locator('#selected').inner_text())
                page.get_by_role('button', name='选择此论文精读').click()
                page.locator('#query').fill('new search')
                page.get_by_role('button', name='检索文献').click()
                page.get_by_text('检索完成，共 1 条。').wait_for()
                self.assertIn('独立精读', page.locator('#selected').inner_text())
                page.get_by_role('button', name='选择此论文精读').click()
                page.locator('#read').click()
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('现场结果')")
                self.assertEqual(requests[-1].headers['x-pmid'], '77')
                self.assertNotIn(requests[-1].headers['x-run-id'], (str(first), str(other)))
                with app.connect() as db:
                    report = json.loads(db.execute('SELECT report FROM readings ORDER BY rowid DESC LIMIT 1').fetchone()[0])
                self.assertEqual(report['selected']['paper']['pmid'], '77')
                self.assertEqual(str(report['selected']['run_id']), requests[-1].headers['x-run-id'])
                live_events = page.locator('#events').inner_text()
                self.assertIn('execution · completed', live_events)
                page.locator('#readings button').first.click()
                for _ in range(5):
                    page.locator('#next').click()
                self.assertEqual(page.locator('#events').inner_text(), live_events)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_browser_refresh_resume_and_stream_close(self):
        from playwright.sync_api import sync_playwright
        entered, release = threading.Event(), threading.Event()
        calls = []
        def model(pages):
            calls.append(1)
            entered.set()
            if len(calls) == 2:
                raise RuntimeError('secret')
            if not release.wait(10): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep was reported.', 'quote': 'Participants slept for seven hours after treatment.',
                      'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch('app.analyze_pages', side_effect=model), sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                page.add_init_script("""window.closedStreams=0; const closeStream=EventSource.prototype.close;
                    EventSource.prototype.close=function(){window.closedStreams++; return closeStream.call(this)};""")
                page.goto('http://127.0.0.1:%d/' % server.server_port)
                page.locator('#pdf').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                page.locator('#read').click()
                self.assertTrue(entered.wait(3))
                page.wait_for_function("localStorage.getItem('nb-active-execution') !== null")
                page.reload()
                page.wait_for_function("document.querySelector('#events').textContent.includes('analysis')")
                release.set()
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('现场结果')")
                self.assertEqual(len(calls), 1)
                self.assertEqual(page.evaluate('window.closedStreams'), 1)
                self.assertIsNone(page.evaluate("localStorage.getItem('nb-active-execution')"))
                page.locator('#pdf').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                page.locator('#read').click()
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('精读未完成')")
                self.assertEqual(page.evaluate('window.closedStreams'), 2)
                self.assertIsNone(page.evaluate("localStorage.getItem('nb-active-execution')"))
                self.assertNotIn('secret', page.locator('#read-status').inner_text())
                browser.close()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_browser_invalid_run_and_temporary_disconnect(self):
        from playwright.sync_api import sync_playwright
        entered, release = threading.Event(), threading.Event()
        calls = []
        def model(pages):
            calls.append(1)
            entered.set()
            if not release.wait(10): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep was reported.', 'quote': 'Participants slept for seven hours after treatment.',
                      'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch('app.analyze_pages', side_effect=model), sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                page.add_init_script("""const OriginalEventSource=window.EventSource;
                    window.EventSource=class extends OriginalEventSource {
                      constructor(...args){super(...args); window.lastStream=this}
                    };""")
                page.goto('http://127.0.0.1:%d/' % server.server_port)
                page.evaluate("localStorage.setItem('nb-active-execution','00000000-0000-4000-8000-000000000000')")
                page.reload()
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('无法恢复')")
                self.assertFalse(page.locator('#read').is_disabled())
                self.assertIsNone(page.evaluate("localStorage.getItem('nb-active-execution')"))
                self.assertEqual(calls, [])
                attempts = []
                def interrupt_once(route):
                    attempts.append(1)
                    if len(attempts) == 1:
                        route.abort('connectionreset')
                    else:
                        route.continue_()
                page.route('**/executions/*/events', interrupt_once)
                page.locator('#pdf').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                page.locator('#read').click()
                self.assertTrue(entered.wait(3))
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('正在尝试恢复')")
                self.assertIsNotNone(page.evaluate("localStorage.getItem('nb-active-execution')"))
                page.wait_for_function("window.lastStream && window.lastStream.readyState === EventSource.OPEN")
                self.assertGreaterEqual(len(attempts), 2)
                release.set()
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('现场结果')")
                self.assertEqual(len(calls), 1)
                self.assertIsNone(page.evaluate("localStorage.getItem('nb-active-execution')"))
                page.evaluate("localStorage.setItem('nb-active-execution','newer')")
                page.evaluate("clearActive('older')")
                self.assertEqual(page.evaluate("localStorage.getItem('nb-active-execution')"), 'newer')
                browser.close()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS') == '1', 'Set NB_BROWSER_TESTS=1 to run Chromium tests')
    def test_browser_refresh_before_first_event(self):
        from playwright.sync_api import sync_playwright
        model_entered, finish_model = threading.Event(), threading.Event()
        first_stream, release_stream = threading.Event(), threading.Event()
        streams, calls = [], []
        original_get = app.Handler.do_GET
        def delayed_get(handler):
            if handler.path.startswith('/executions/') and handler.path.endswith('/events'):
                streams.append(1)
                if len(streams) == 1:
                    first_stream.set()
                    release_stream.wait(10)
            return original_get(handler)
        def model(pages):
            calls.append(1)
            model_entered.set()
            if not finish_model.wait(10): raise RuntimeError('timeout')
            return ([{'claim': 'Sleep was reported.', 'quote': 'Participants slept for seven hours after treatment.',
                      'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}], False)
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(app.Handler, 'do_GET', delayed_get), patch('app.analyze_pages', side_effect=model), sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto('http://127.0.0.1:%d/' % server.server_port)
                page.locator('#pdf').set_input_files({'name': 'test.pdf', 'mimeType': 'application/pdf', 'buffer': self.pdf})
                page.locator('#read').click()
                self.assertTrue(model_entered.wait(3))
                self.assertTrue(first_stream.wait(3))
                active = page.evaluate("localStorage.getItem('nb-active-execution')")
                self.assertTrue(active)
                page.reload()
                page.wait_for_function("document.querySelector('#events').textContent.includes('analysis')")
                self.assertEqual(page.evaluate("localStorage.getItem('nb-active-execution')"), active)
                self.assertGreaterEqual(len(streams), 2)
                finish_model.set()
                page.wait_for_function("document.querySelector('#read-status').textContent.includes('现场结果')")
                self.assertEqual(len(calls), 1)
                self.assertIsNone(page.evaluate("localStorage.getItem('nb-active-execution')"))
                browser.close()
        finally:
            finish_model.set()
            release_stream.set()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_identity_mismatch_requires_confirmation(self):
        selected = {'paper': {'title':'A different paper title','pmid':'123'}, 'query':'sleep', 'run_id':1}
        with patch('app.analyze_pages') as model:
            with self.assertRaisesRegex(ValueError, '无法确认'):
                app.read_pdf(self.pdf, 'sample.pdf', selected)
            model.assert_not_called()

    def test_http_workflow_and_offline_replay(self):
        paper = {'pmid':'123','title':'Participants slept for seven hours after treatment.',
                 'journal':'Example','date':'2024','url':'https://pubmed.ncbi.nlm.nih.gov/123/'}
        fake_answer = {'choices':[{'message':{'content':json.dumps({'findings':[
            {'claim':'Sleep duration was reported.','chunk_id':0,
             'quote':'Participants slept for seven hours after treatment.'}]})}}]}
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        try:
            with urllib.request.urlopen(base + '/health') as response:
                self.assertEqual(json.load(response), {'status': 'ok', 'schema_version': app.SCHEMA_VERSION})
            with patch('app.search', return_value=[paper]):
                request = urllib.request.Request(base+'/search', data=json.dumps({'query':'sleep'}).encode(), headers={'Content-Type':'application/json'})
                with urllib.request.urlopen(request) as response:
                    searched = json.load(response)
            with patch.dict(os.environ, {'NB_API_KEY':'test'}), patch('app.analyze_pages', return_value=([{
                'claim':'Sleep duration was reported.',
                'quote':'Participants slept for seven hours after treatment.',
                'page':1, 'rect':app.extract_pages(self.pdf)[0]['blocks'][0]['rect'],
                'width':595, 'height':842, 'origin':'text'}], False)):
                request = urllib.request.Request(base+'/read', data=self.pdf, headers={'Content-Type':'application/pdf','X-Filename':'paper.pdf','X-Run-Id':str(searched['run_id']),'X-Pmid':'123'})
                with urllib.request.urlopen(request) as response:
                    report = json.load(response)
            self.assertEqual(report['identity_status'], 'matched')
            self.assertEqual(report['findings'][0]['location_precision'], 'quote')
            server.shutdown()
            server.server_close()
            thread.join()
            server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = 'http://127.0.0.1:%d' % server.server_port
            with patch('app.search', side_effect=AssertionError('offline network call')), patch('app.analyze_pages', side_effect=AssertionError('offline model call')):
                with urllib.request.urlopen(base+'/readings') as response:
                    recorded = json.load(response)[0]['report']
                with urllib.request.urlopen(base+'/page/'+report['id']+'/1') as response:
                    self.assertTrue(response.read().startswith(b'\x89PNG'))
            self.assertEqual(recorded['selected']['paper']['pmid'], '123')
            self.assertEqual(recorded['events'], app.execution_events(report['execution_id']))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
