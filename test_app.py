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
        for blank in ('', '   '):
            with self.assertRaisesRegex(ValueError, '未返回可核对'):
                run([{'claim': blank, 'chunk_id': 0, 'quote': quote}])
            mixed, _ = run([{'claim': blank, 'chunk_id': 0, 'quote': quote},
                            {'claim': 'Sample size was 20', 'chunk_id': 0, 'quote': quote}])
            self.assertEqual([item['claim'] for item in mixed], ['Sample size was 20'])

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

    def test_full_text_batch_plan_preserves_order_and_offsets(self):
        pages = [{'page': 1, 'blocks': [{'text': 'A' * 4501}, {'text': '甲乙丙' * 800}]},
                 {'page': 2, 'blocks': [{'text': 'tail'}]}]
        batches = app.plan_analysis_batches(pages, max_chars=4000, chunk_chars=2000)
        self.assertTrue(all(sum(len(item['text']) for item in batch) <= 4000 for batch in batches))
        items = [item for batch in batches for item in batch]
        self.assertEqual([item['page'] for item in items], [1, 1, 1, 1, 1, 2])
        for page in pages:
            for i, block in enumerate(page['blocks']):
                parts = [item for item in items if item['page'] == page['page'] and item['block_index'] == i]
                self.assertEqual(''.join(item['text'] for item in parts), block['text'])
                self.assertEqual([item['start'] for item in parts], list(range(0, len(block['text']), 2000)))
                self.assertTrue(all(item['end'] - item['start'] == len(item['text']) for item in parts))
        with self.assertRaises(ValueError):
            app.plan_analysis_batches(pages, max_chars=10, chunk_chars=11)

    def test_batch_analysis_reports_failed_segments(self):
        batches = app.plan_analysis_batches([{'page': 9, 'blocks': [{'text': 'firstblocksecondblockthirdblock'}]}], max_chars=11, chunk_chars=11)
        calls = []
        def analyzer(batch):
            calls.append(batch[0]['text'])
            if batch[0]['start'] == 11:
                raise RuntimeError('secret provider details')
            return [{'claim': 'reported', 'quote': batch[0]['text'], 'chunk_id': 0}]
        result = app.analyze_batch_plan(batches, analyzer, run_id='test-run')
        self.assertEqual(len(calls), 3)
        self.assertEqual([record['status'] for record in result['batches']], ['success', 'call_failed', 'success'])
        self.assertEqual(result['batches'][1]['segments'], [app.segment_metadata(batches[1][0])])
        self.assertEqual(result['coverage']['call_failed']['characters'], 11)
        self.assertNotIn('secret', json.dumps(result))
        with app.connect() as db:
            rows = db.execute('SELECT status,segments FROM analysis_batch_records WHERE run_id=? ORDER BY batch_index', ('test-run',)).fetchall()
        self.assertEqual(rows[1][0], 'call_failed')
        self.assertEqual(json.loads(rows[1][1]), result['batches'][1]['segments'])
        with self.assertRaisesRegex(ValueError, '不能重复执行'):
            app.analyze_batch_plan(batches, lambda batch: self.fail('must not call'), run_id='test-run')

    def test_batch_analysis_output_and_unprocessed_states(self):
        batches = app.plan_analysis_batches([{'page': 2, 'blocks': [{'text': 'abcdefghij' * 5}]}], max_chars=10, chunk_chars=10)
        responses = iter([[], None, [{'claim': 'x', 'quote': 'not present', 'chunk_id': 0}], [{'claim': 'valid', 'quote': 'abcdefghij', 'chunk_id': 0}]])
        result = app.analyze_batch_plan(batches, lambda batch: next(responses), max_batches=4, run_id='states')
        self.assertEqual([item['status'] for item in result['batches']], ['no_evidence', 'invalid_output', 'invalid_output', 'success', 'not_processed'])
        self.assertEqual(sum(item['characters'] for item in result['coverage'].values()), 50)
        self.assertEqual(result['coverage']['not_processed']['characters'], 10)
        all_failed = app.analyze_batch_plan(batches, lambda batch: (_ for _ in ()).throw(RuntimeError('private')))
        self.assertEqual(all_failed['coverage']['call_failed']['batches'], 5)
        self.assertNotIn('success', all_failed['coverage'])

    def test_interrupted_batch_remains_distinguishable_from_unprocessed(self):
        batches = app.plan_analysis_batches([{'page': 1, 'blocks': [{'text': 'ab'}]}], max_chars=1, chunk_chars=1)
        def interrupted(_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            app.analyze_batch_plan(batches, interrupted, run_id='interrupted')
        with app.connect() as db:
            statuses = [row[0] for row in db.execute('SELECT status FROM analysis_batch_records WHERE run_id=? ORDER BY batch_index', ('interrupted',))]
        self.assertEqual(statuses, ['in_progress', 'not_processed'])

    def test_retry_plan_selects_only_failed_and_checks_exact_source(self):
        pages = [{'page': 1, 'blocks': [{'text': 'A' * 26000}]}]
        batches = app.plan_analysis_batches(pages)
        run_id = app.start_execution('sample.pdf')
        with app.connect() as db:
            db.execute('INSERT INTO execution_document_digests(run_id,sha256) VALUES (?,?)', (run_id, app.hashlib.sha256(self.pdf).hexdigest()))
        def model(batch):
            if batch[0]['start'] == 0: raise RuntimeError('failed')
            return [{'claim': 'Evidence.', 'quote': 'A' * 8, 'chunk_id': 0}]
        app.analyze_batch_plan(batches, model, max_batches=2, run_id=run_id)
        app.record_event(run_id, 'execution', 'failed', 'local', 'test')
        retry = app.prepare_failed_batch_retry(run_id, pages, self.pdf)
        self.assertEqual(retry['retry_batches'], [0])
        self.assertEqual(retry['unprocessed_batches'], [2])
        changed = [{'page': 1, 'blocks': [{'text': 'B' + 'A' * 25999}]}]
        with self.assertRaisesRegex(ValueError, '文本版本或分段不一致'):
            app.prepare_failed_batch_retry(run_id, changed, self.pdf)
        with self.assertRaisesRegex(ValueError, '原始 PDF 版本'):
            app.prepare_failed_batch_retry(run_id, pages, self.pdf + b'changed')

    def test_retry_plan_refuses_unknown_or_cancelled_runs(self):
        pages = [{'page': 1, 'blocks': [{'text': 'A' * 20}]}]
        batches = app.plan_analysis_batches(pages)
        run_id = app.start_execution('sample.pdf')
        with self.assertRaises(KeyboardInterrupt):
            app.analyze_batch_plan(batches, lambda _: (_ for _ in ()).throw(KeyboardInterrupt()), run_id=run_id)
        with self.assertRaisesRegex(ValueError, '结果未知'):
            app.prepare_failed_batch_retry(run_id, pages, self.pdf)
        self.assertEqual(app.cancel_execution(run_id), 'cancelled')
        with self.assertRaisesRegex(ValueError, '已取消'):
            app.prepare_failed_batch_retry(run_id, pages, self.pdf)

    def test_batch_rejects_unsafe_findings_and_mixed_results(self):
        quote = 'The sample size was 20 participants.'
        batches = app.plan_analysis_batches([{'page': 1, 'blocks': [{'text': quote}]}])
        valid = {'claim': '样本量为20人', 'quote': quote, 'chunk_id': 0}
        invalid = [dict(valid, claim=''), dict(valid, quote=' '), dict(valid, claim='样本量为9999人')]
        for finding in invalid:
            for output in ([finding], [valid, finding]):
                with self.subTest(output=output):
                    result = app.analyze_batch_plan(batches, lambda batch: output)
                    self.assertEqual(result['batches'][0]['status'], 'invalid_output')
                    self.assertEqual(result['batches'][0]['findings'], [])
        result = app.analyze_batch_plan(batches, lambda batch: [valid])
        self.assertEqual(result['batches'][0]['status'], 'success')
        self.assertEqual(result['batches'][0]['findings'][0]['claim_status'], 'needs_review')

    def test_batched_reading_partial_coverage_and_no_duplicate_calls(self):
        source = fitz.open()
        for i in range(3):
            p = source.new_page()
            p.insert_text((50, 100), 'Evidence sentence for page number %d.' % (i + 1))
        raw = source.tobytes()
        source.close()
        pages = app.extract_pages(raw)
        plan = [[{'page': p['page'], 'block_index': 0, 'start': 0,
                  'end': len(p['blocks'][0]['text']), 'text': p['blocks'][0]['text']}] for p in pages]
        calls = []
        def model(chunks):
            calls.append(chunks[0]['page'])
            if chunks[0]['page'] == 2:
                raise RuntimeError('private')
            return [{'claim': 'Evidence reported.', 'quote': chunks[0]['text'], 'chunk_id': 0}]
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '2'}), \
             patch('app.plan_analysis_batches', return_value=plan), patch('app.request_findings', side_effect=model):
            report = app.read_pdf(raw, 'batch.pdf')
        self.assertEqual(calls, [1, 2])
        self.assertEqual([x['status'] for x in report['batch_summary']['batches']], ['success', 'call_failed', 'not_processed'])
        self.assertEqual([f['page'] for f in report['findings']], [1])
        self.assertTrue(report['truncated'])
        self.assertIsNone(report['coverage'])
        self.assertNotIn('private', json.dumps(report))
        with app.connect() as db:
            statuses = db.execute('SELECT status FROM analysis_batch_records WHERE run_id=? ORDER BY batch_index', (report['execution_id'],)).fetchall()
        self.assertEqual([s[0] for s in statuses], ['success', 'call_failed', 'not_processed'])
        events = app.execution_events(report['execution_id'])
        self.assertEqual([event['status'] for event in events if event['stage'] == 'analysis_batch'],
                         ['success', 'call_failed', 'not_processed'])

    def test_batched_reading_all_fail_never_saves_report(self):
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '2'}), \
             patch('app.request_findings', side_effect=RuntimeError('secret')):
            with self.assertRaisesRegex(ValueError, '服务失败或无效输出'):
                app.read_pdf(self.pdf, 'batch.pdf')
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT status FROM analysis_batch_records').fetchone()[0], 'call_failed')
            self.assertEqual(db.execute('SELECT status FROM execution_runs').fetchone()[0], 'failed')

    def test_batched_reading_complete_and_no_evidence_batch(self):
        pages = app.extract_pages(self.pdf)
        first = pages[0]['blocks'][0]['text']
        plan = [[{'page': 1, 'block_index': 0, 'start': 0, 'end': len(first), 'text': first}],
                [{'page': 1, 'block_index': 0, 'start': 0, 'end': len(first), 'text': first}]]
        outputs = [[{'claim': 'Sleep reported.', 'quote': first, 'chunk_id': 0}], []]
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '2'}), \
             patch('app.plan_analysis_batches', return_value=plan), patch('app.request_findings', side_effect=outputs) as model:
            report = app.read_pdf(self.pdf, 'batch.pdf')
        self.assertEqual(model.call_count, 2)
        self.assertFalse(report['truncated'])
        self.assertEqual([b['status'] for b in report['batch_summary']['batches']], ['success', 'no_evidence'])

    def test_batched_exact_duplicates_do_not_repeat_report_findings(self):
        pages = app.extract_pages(self.pdf)
        text = pages[0]['blocks'][0]['text']
        part = {'page': 1, 'block_index': 0, 'start': 0, 'end': len(text), 'text': text}
        outputs = [[{'claim': 'Sleep reported.', 'quote': text, 'chunk_id': 0, 'section': '50字内总结'}]] * 2
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '2'}), \
             patch('app.plan_analysis_batches', return_value=[[part], [part]]), \
             patch('app.request_findings', side_effect=outputs):
            report = app.read_pdf(self.pdf, 'batch.pdf')
        self.assertEqual(len(report['findings']), 1)
        self.assertEqual(len(report['batch_summary']['batches']), 2)

    def test_batched_real_response_parsing_classifies_failures(self):
        pages = app.extract_pages(self.pdf)
        text = pages[0]['blocks'][0]['text']
        plan = [[{'page': 1, 'block_index': 0, 'start': 0, 'end': len(text), 'text': text}] for _ in range(5)]
        def reply(value):
            return FakeResponse(json.dumps({'choices': [{'message': {'content': value}}]}).encode())
        valid = json.dumps({'findings': [{'claim': 'Sleep reported.', 'quote': text, 'chunk_id': 0}]})
        responses = [reply(valid), reply(json.dumps({'findings': []})), reply(json.dumps({'findings': None})),
                     reply('{invalid json'), TimeoutError('private')]
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '5'}), \
             patch('app.plan_analysis_batches', return_value=plan), \
             patch('urllib.request.urlopen', side_effect=responses) as network:
            report = app.read_pdf(self.pdf, 'batch.pdf')
        self.assertEqual(network.call_count, 5)
        self.assertEqual([b['status'] for b in report['batch_summary']['batches']],
                         ['success', 'no_evidence', 'invalid_output', 'invalid_output', 'call_failed'])
        self.assertNotIn('private', json.dumps(report))

    def test_batched_no_evidence_is_distinct_from_call_failure(self):
        def reply(value):
            return FakeResponse(json.dumps({'choices': [{'message': {'content': json.dumps({'findings': value})}}]}).encode())
        for response, message in [(reply([]), '未发现可核对要点'), (TimeoutError('private'), '服务失败或无效输出')]:
            with self.subTest(message=message), patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '1'}), \
                 patch('urllib.request.urlopen', side_effect=[response]):
                with self.assertRaisesRegex(ValueError, message):
                    app.read_pdf(self.pdf, 'batch.pdf')
                with app.connect() as db:
                    run_id = db.execute('SELECT id FROM execution_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0]
                self.assertIn(message, app.execution_events(run_id)[-1]['summary'])

    def test_batched_no_evidence_with_unprocessed_ranges(self):
        pages = app.extract_pages(self.pdf)
        text = pages[0]['blocks'][0]['text']
        plan = [[{'page': 1, 'block_index': 0, 'start': 0, 'end': len(text), 'text': text}] for _ in range(3)]
        reply = FakeResponse(json.dumps({'choices': [{'message': {'content': json.dumps({'findings': []})}}]}).encode())
        with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '1'}), \
             patch('app.plan_analysis_batches', return_value=plan), patch('urllib.request.urlopen', return_value=reply):
            with self.assertRaisesRegex(ValueError, '另有 2 批未处理'):
                app.read_pdf(self.pdf, 'batch.pdf')
        with app.connect() as db:
            run_id = db.execute('SELECT id FROM execution_runs').fetchone()[0]
            self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
        self.assertIn('另有 2 批未处理', app.execution_events(run_id)[-1]['summary'])

    def test_structured_sections_retain_evidence_and_mark_missing(self):
        findings = [
            {'claim': 'Twenty participants.', 'quote': 'The sample size was 20 participants.', 'page': 1, 'section': '方法'},
            {'claim': 'A' * 51, 'quote': 'Evidence supporting a long description.', 'page': 2, 'section': '50字内总结'},
        ]
        sections = app.build_report_sections(findings)
        self.assertEqual(len(sections), 10)
        by_title = {section['title']: section for section in sections}
        self.assertEqual(by_title['方法']['finding_indexes'], [0])
        self.assertEqual(by_title['方法']['status'], 'needs_review')
        self.assertEqual(by_title['50字内总结']['status'], 'insufficient_material')
        self.assertEqual(by_title['信息卡']['finding_indexes'], [1])
        markdown = app.report_markdown({'sections': sections, 'findings': findings})
        self.assertIn('The sample size was 20 participants.', markdown)
        self.assertIn('PDF 第 1 页', markdown)
        self.assertIn('材料不足，尚无可核对要点', markdown)
        self.assertIn('待人工核对', markdown)
        scoped = app.report_markdown({'sections': sections, 'findings': findings,
                                      'coverage': {'sent_blocks': 100, 'total_blocks': 396, 'clipped_blocks': 1},
                                      'unreadable_pages': [4], 'ocr_failed_pages': [7]})
        self.assertIn('100/396', scoped)
        self.assertIn('未读取页：4', scoped)
        self.assertIn('OCR 失败页：7', scoped)
        incomplete = app.build_report_sections(findings, source_incomplete=True)
        by_title = {section['title']: section for section in incomplete}
        self.assertEqual(by_title['统计审查']['status'], 'source_incomplete')
        self.assertEqual(by_title['方法']['status'], 'needs_review')
        self.assertIn('材料读取或分析不完整', app.report_markdown({'sections': incomplete, 'findings': findings}))

    def test_summary_limit_and_markdown_source_identity(self):
        claim = '研究发现治疗组睡眠持续时间明显增加且参与者自我报告结果保持一致'
        self.assertLessEqual(len(claim), 50)
        findings = [{'claim': claim, 'quote': 'Supporting evidence for the finding.', 'page': 1, 'section': '50字内总结'},
                    {'claim': claim, 'quote': 'Independent supporting evidence here.', 'page': 2, 'section': '50字内总结'},
                    {'claim': '另一项有意义但尚待核实的结果', 'quote': 'Additional evidence for another result.', 'page': 3, 'section': '50字内总结'}]
        sections = app.build_report_sections(findings)
        mapping = {s['title']: s for s in sections}
        summary = mapping['50字内总结']['finding_indexes']
        self.assertLessEqual(sum(len(findings[i]['claim']) for i in summary), 50)
        self.assertEqual(sorted(i for section in sections for i in section['finding_indexes']), [0, 1, 2])
        self.assertIn(1, mapping['信息卡']['finding_indexes'])
        report = {'sections': sections, 'findings': findings, 'filename': '/private/path/sample-study-A.pdf',
                  'id': 'sample-id', 'identity_status': 'not_selected',
                  'batch_summary': {'total_batches': 2, 'coverage': {'success': {'batches': 1, 'characters': 20},
                                                                   'not_processed': {'batches': 1, 'characters': 10}}}}
        markdown = app.report_markdown(report)
        self.assertIn('sample-study-A.pdf', markdown)
        self.assertNotIn('/private/path', markdown)
        self.assertIn('sample-id', markdown)
        self.assertIn('独立上传', markdown)
        self.assertIn('未处理 1 批 10 字符', markdown)
        report['selected'] = {'paper': {'title': 'Example study', 'pmid': '123', 'url': 'https://untrusted.example/'}}
        report['identity_status'] = 'matched'
        markdown = app.report_markdown(report)
        self.assertIn('Example study', markdown)
        self.assertIn('PMID：123', markdown)
        self.assertIn('https://pubmed.ncbi.nlm.nih.gov/123/', markdown)
        self.assertIn('题名匹配', markdown)
        self.assertNotIn('untrusted.example', markdown)

    def test_key_results_table_preserves_evidence_without_inventing_statistics(self):
        finding = {'claim': 'Group A reported improvement | pending review',
                   'quote': 'Group A improved after treatment.', 'page': 3, 'section': '关键结果'}
        sections = app.build_report_sections([finding])
        markdown = app.report_markdown({'sections': sections, 'findings': [finding]})
        self.assertIn('| 模型提取要点（待核对） | 原文摘录字段（关联待核对） | 对应引文 | PDF 页序 |', markdown)
        self.assertIn('improvement \\| pending review', markdown)
        self.assertIn('Group A improved after treatment.', markdown)
        self.assertIn('| 3 |', markdown)
        self.assertEqual(next(s for s in sections if s['title'] == '统计审查')['status'], 'insufficient_material')

    def test_structured_fields_only_preserve_literal_evidence(self):
        item = {'quote': 'Group A mean was 20 mg (95% CI 18 to 22; p=0.04).',
                'evidence_fields': {'group': 'Group A', 'measure': 'mean', 'value': '20',
                                    'unit': 'g', 'interval': '18 to 22', 'p_value': '0.004'}}
        fields = app.extract_evidenced_fields(item)
        self.assertEqual(fields['group']['text'], 'Group A')
        self.assertEqual(fields['value']['text'], '20')
        self.assertEqual(fields['interval']['text'], '18 to 22')
        self.assertIsNone(fields['p_value']['text'])
        self.assertIsNone(fields['unit']['text'])
        self.assertEqual(fields['value']['status'], 'needs_review')
        item['evidence_fields']['value'] = '2'
        self.assertIsNone(app.extract_evidenced_fields(item)['value']['text'])
        item['evidence_fields']['unit'] = 'mg'
        self.assertEqual(app.extract_evidenced_fields(item)['unit']['text'], 'mg')
        self.assertEqual(app.extract_evidenced_fields({'quote': 'test'})['group']['status'], 'unconfirmed')

    def test_statistical_fields_remain_unverified_in_markdown(self):
        finding = {'claim': 'Statistical measures were reported.', 'quote': '95% CI 18 to 22; p=0.04',
                   'page': 2, 'section': '统计审查',
                   'evidence_fields': app.extract_evidenced_fields({'quote': '95% CI 18 to 22; p=0.04',
                       'evidence_fields': {'interval': '18 to 22', 'p_value': '0.04'}})}
        markdown = app.report_markdown({'sections': app.build_report_sections([finding]), 'findings': [finding]})
        self.assertIn('原文区间：18 to 22；P 值：0.04', markdown)
        self.assertIn('统计含义待人工核对', markdown)
        self.assertNotIn('统计显著', markdown)

    def test_expression_boundaries_and_claim_numbers(self):
        quote = 'Group A changed by -20 mg, Group B by 30 mg; 95% CI -22 to -18; p<0.001.'
        item = {'quote': quote, 'evidence_fields': {'group': 'Group A', 'value': '20', 'unit': 'mg',
                'interval': '22 to -18', 'p_value': 'p<0.001'}}
        fields = app.extract_evidenced_fields(item)
        self.assertIsNone(fields['value']['text'])
        self.assertIsNone(fields['interval']['text'])
        self.assertEqual(fields['p_value']['text'], 'p<0.001')
        ambiguous = app.extract_evidenced_fields({'quote': quote, 'evidence_fields': {'group': 'Group A', 'value': '30'}})
        self.assertEqual(ambiguous['group']['status'], 'needs_review')
        self.assertEqual(ambiguous['value']['status'], 'needs_review')
        self.assertFalse(app.claim_numbers_match('Group A changed by 20 mg', quote))
        self.assertTrue(app.claim_numbers_match('Group A changed by -20 mg', quote))
        self.assertFalse(app.claim_numbers_match('20 mg', 'Change was −20 mg.'))
        self.assertTrue(app.claim_numbers_match('-20 mg', 'Change was −20 mg.'))
        self.assertFalse(app.claim_numbers_match('p=0.001', quote))
        self.assertTrue(app.claim_numbers_match('20 participants', 'Participants: 20, followed by 30 controls.'))
        for source, key, value, expected in [('1,200 mg', 'value', '200', None),
                                            ('20毫克', 'unit', '克', None),
                                            ('20 mg.', 'unit', 'mg', 'mg'),
                                            ('P = 0.04.', 'p_value', '0.04', '0.04'),
                                            ('p<0.001.', 'p_value', '0.001', None)]:
            with self.subTest(source=source):
                result = app.extract_evidenced_fields({'quote': source, 'evidence_fields': {key: value}})
                self.assertEqual(result[key]['text'], expected)

    def test_comparison_and_percentage_are_not_silently_weakened(self):
        for source, valid in [('p<=0.05', 'p<=0.05'), ('p>=0.05', 'p>=0.05'),
                              ('p≤0.05', 'p≤0.05'), ('p≥0.05', 'p≥0.05')]:
            with self.subTest(source=source):
                self.assertFalse(app.claim_numbers_match('P=0.05', source))
                self.assertTrue(app.claim_numbers_match(valid, source))
                self.assertIsNone(app.extract_evidenced_fields({'quote': source, 'evidence_fields': {'p_value': '0.05'}})['p_value']['text'])
                self.assertEqual(app.extract_evidenced_fields({'quote': source + '.', 'evidence_fields': {'p_value': valid}})['p_value']['text'], valid)
        quote = 'The response was 20% with p<=0.05.'
        self.assertIsNone(app.extract_evidenced_fields({'quote': quote, 'evidence_fields': {'value': '20'}})['value']['text'])
        self.assertIsNone(app.extract_evidenced_fields({'quote': 'Rate was 20 %.', 'evidence_fields': {'value': '20'}})['value']['text'])
        self.assertEqual(app.extract_evidenced_fields({'quote': quote, 'evidence_fields': {'value': '20%'}})['value']['text'], '20%')
        self.assertFalse(app.claim_numbers_match('The response was 20', quote))
        self.assertTrue(app.claim_numbers_match('The response was 20%', quote))
        for source in ('Rate was 20 %.', 'Rate was 20 ％.', 'Rate was 20％.'):
            with self.subTest(source=source):
                self.assertFalse(app.claim_numbers_match('响应率为20', source))
                self.assertTrue(app.claim_numbers_match('响应率为20%', source))
                self.assertTrue(app.claim_numbers_match('响应率为20％', source))
        self.assertFalse(app.claim_numbers_match('value 1.2', 'value 1.2e-3'))
        self.assertIsNone(app.extract_evidenced_fields({'quote': 'value 1.2e-3', 'evidence_fields': {'value': '1.2'}})['value']['text'])

    def test_comparison_percentage_both_paths_to_markdown(self):
        quote = 'The response was 20% with p<=0.05.'
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((50, 100), quote)
        raw = doc.tobytes()
        doc.close()
        item = {'claim': 'The response was 20%.', 'quote': quote, 'chunk_id': 0, 'section': '关键结果',
                'evidence_fields': {'value': '20', 'p_value': '0.05'}}
        payload = {'choices': [{'message': {'content': json.dumps({'findings': [item]})}}]}
        for limit in ('0', '1'):
            with self.subTest(limit=limit), patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': limit}), \
                 patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                report = app.read_pdf(raw, 'sample.pdf')
            fields = report['findings'][0]['evidence_fields']
            self.assertIsNone(fields['value']['text'])
            self.assertIsNone(fields['p_value']['text'])
            self.assertIn('组别或数值对应关系无法确认', report['markdown'])
            self.assertIn(quote, report['markdown'])
        for limit in ('0', '1'):
            for claim in ('P=0.05', 'The response was 20'):
                item['claim'] = claim
                payload = {'choices': [{'message': {'content': json.dumps({'findings': [item]})}}]}
                with self.subTest(limit=limit, claim=claim), \
                     patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': limit}), \
                     patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                    with self.assertRaises(ValueError):
                        app.read_pdf(raw, 'sample.pdf')

    def test_spaced_percentage_both_paths_to_markdown(self):
        quote = 'The response rate was 20 % after treatment.'
        doc = fitz.open()
        doc.new_page().insert_text((50, 100), quote)
        raw = doc.tobytes()
        doc.close()
        for limit in ('0', '1'):
            for claim, accepted in [('响应率为20', False), ('响应率为20%', True), ('响应率为20％', True)]:
                item = {'claim': claim, 'quote': quote, 'chunk_id': 0, 'section': '关键结果'}
                payload = {'choices': [{'message': {'content': json.dumps({'findings': [item]})}}]}
                with self.subTest(limit=limit, claim=claim), \
                     patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': limit}), \
                     patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                    if accepted:
                        report = app.read_pdf(raw, 'sample.pdf')
                        self.assertIn(quote, report['markdown'])
                        self.assertIn(claim, report['markdown'])
                    else:
                        with self.assertRaises(ValueError):
                            app.read_pdf(raw, 'sample.pdf')

    def test_power_notation_fields_and_claims_are_conservatively_rejected(self):
        for expression in ('1.2 × 10^-5', '1.2 × 10⁻⁵', '1.2e-5'):
            quote = 'The response was ' + expression + ' after treatment.'
            fields = app.extract_evidenced_fields({'quote': quote, 'evidence_fields': {'value': '1.2'}})
            self.assertIsNone(fields['value']['text'])
            self.assertFalse(app.claim_numbers_match('变化量为1.2', quote))
            self.assertTrue(app.claim_numbers_match('变化量摘录', quote))
        for expression in ('1.2 × 10^-5', '1.2 × 10⁻⁵'):
            quote = 'The response was ' + expression + ' after treatment.'
            for limit in ('0', '1'):
                pages = [{'page': 1, 'blocks': [{'text': quote, 'rect': [0, 0, 300, 40]}],
                          'width': 595, 'height': 842, 'origin': 'text'}]
                payload = {'choices': [{'message': {'content': json.dumps({'findings': [
                    {'claim': '变化量摘录', 'quote': quote, 'chunk_id': 0, 'section': '关键结果',
                     'evidence_fields': {'value': '1.2'}}]}, ensure_ascii=False)}}]}
                with self.subTest(expression=expression, limit=limit), \
                     patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': limit}), \
                     patch('app.extract_pages', return_value=pages), \
                     patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                    report = app.read_pdf(self.pdf, 'sample.pdf')
                self.assertIsNone(report['findings'][0]['evidence_fields']['value']['text'])
                self.assertIn(quote, report['markdown'])
                self.assertIn('数值：待核对', report['markdown'])

    def test_old_history_multigroup_is_safely_rendered(self):
        quote = 'Group A changed by -20 mg, Group B by 30 mg.'
        finding = {'claim': 'Group A changed by 30 mg.', 'quote': quote, 'page': 1, 'section': '关键结果',
                   'evidence_fields': {'group': {'text': 'Group A'}, 'value': {'text': '30'}}}
        report = {'findings': [finding], 'sections': app.build_report_sections([finding]), 'truncated': False}
        prepared = app.prepare_report_for_display(report)
        self.assertTrue(prepared['findings'][0]['evidence_relation_ambiguous'])
        self.assertIn('组别或数值对应关系无法确认', prepared['markdown'])
        self.assertNotIn('Group A changed by 30 mg.', prepared['markdown'])
        self.assertIn(quote, prepared['markdown'])

    def test_expression_boundaries_both_reading_paths_and_markdown(self):
        quote = 'Group A changed by -20 mg, Group B by 30 mg; 95% CI -22 to -18; p<0.001.'
        doc = fitz.open()
        page = doc.new_page(width=900)
        page.insert_text((50, 100), quote, fontsize=11)
        raw = doc.tobytes()
        doc.close()
        item = {'claim': 'Group A changed by 30 mg.', 'quote': quote, 'chunk_id': 0, 'section': '关键结果',
                'evidence_fields': {'group': 'Group A', 'value': '30', 'unit': 'mg',
                                    'interval': '22 to -18', 'p_value': 'p<0.001'}}
        payload = {'choices': [{'message': {'content': json.dumps({'findings': [item]})}}]}
        for limit in ('0', '1'):
            with self.subTest(limit=limit), patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': limit}), \
                 patch('urllib.request.urlopen', return_value=FakeResponse(json.dumps(payload).encode())):
                report = app.read_pdf(raw, 'sample.pdf')
            fields = report['findings'][0]['evidence_fields']
            self.assertEqual(fields['value']['text'], '30')
            self.assertIsNone(fields['interval']['text'])
            self.assertEqual(fields['p_value']['text'], 'p<0.001')
            self.assertTrue(report['findings'][0]['evidence_relation_ambiguous'])
            self.assertIn('组别或数值对应关系无法确认', report['markdown'])
            self.assertNotIn('Group A changed by 30 mg.', report['markdown'])
            self.assertNotIn('数值：30', report['markdown'])
            self.assertIn(quote, report['markdown'])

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

    def test_cancel_during_model_discards_late_result(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original = app.read_pdf
        def tracked(*args, **kwargs):
            try: return original(*args, **kwargs)
            finally: finished.set()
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
            with patch('app.read_pdf', side_effect=tracked), patch('app.analyze_pages', side_effect=model):
                request = urllib.request.Request(base + '/executions', data=self.pdf)
                with urllib.request.urlopen(request) as response: run_id = json.load(response)['execution_id']
                self.assertTrue(entered.wait(3))
                cancel = urllib.request.Request(base + '/executions/' + run_id + '/cancel', data=b'')
                with urllib.request.urlopen(cancel) as response: self.assertEqual(json.load(response)['status'], 'cancelled')
                release.set()
                self.assertTrue(finished.wait(3))
                with app.connect() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
                self.assertEqual(app.execution_events(run_id)[-1]['status'], 'cancelled')
                self.assertEqual(app.cancel_execution(run_id), 'cancelled')
                self.assertFalse(app.DATA.exists() and list(app.DATA.glob('*.pdf')))
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_cancelled_batch_does_not_persist_late_findings(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original = app.read_pdf
        def tracked(*args, **kwargs):
            try: return original(*args, **kwargs)
            finally: finished.set()
        def model(chunks):
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return [{'claim': 'Sleep reported.', 'quote': chunks[0]['text'], 'chunk_id': 0}]
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        try:
            with patch.dict(os.environ, {'NB_API_KEY': 'test', 'NB_BATCH_LIMIT': '1'}), \
                 patch('app.read_pdf', side_effect=tracked), patch('app.request_findings', side_effect=model):
                with urllib.request.urlopen(urllib.request.Request(base + '/executions', data=self.pdf)) as response:
                    run_id = json.load(response)['execution_id']
                self.assertTrue(entered.wait(3))
                with urllib.request.urlopen(urllib.request.Request(base + '/executions/' + run_id + '/cancel', data=b'')) as response:
                    self.assertEqual(json.load(response)['status'], 'cancelled')
                release.set()
                self.assertTrue(finished.wait(3))
                with app.connect() as db:
                    row = db.execute('SELECT status,findings FROM analysis_batch_records WHERE run_id=?', (run_id,)).fetchone()
                    self.assertEqual(row, ('cancelled', '[]'))
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_cancel_after_pdf_write_before_report_commit_removes_orphan(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original_read, original_open = app.read_pdf, Path.open
        def tracked(*args, **kwargs):
            try: return original_read(*args, **kwargs)
            finally: finished.set()
        class DelayedFile:
            def __init__(self, handle): self.handle = handle
            def __enter__(self): return self
            def __exit__(self, *args): return self.handle.__exit__(*args)
            def write(self, raw):
                result = self.handle.write(raw)
                self.handle.flush()
                entered.set()
                if not release.wait(5): raise RuntimeError('timeout')
                return result
        def slow_open(path, *args, **kwargs):
            handle = original_open(path, *args, **kwargs)
            return DelayedFile(handle) if args and args[0] == 'xb' and path.suffix == '.pdf' else handle
        finding = {'claim': 'Sleep was reported.', 'quote': 'Participants slept for seven hours after treatment.',
                   'page': 1, 'rect': app.extract_pages(self.pdf)[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        try:
            with patch('app.read_pdf', side_effect=tracked), patch.object(Path, 'open', slow_open), \
                 patch('app.analyze_pages', return_value=([finding], False)):
                with urllib.request.urlopen(urllib.request.Request(base + '/executions', data=self.pdf)) as response:
                    run_id = json.load(response)['execution_id']
                self.assertTrue(entered.wait(3))
                self.assertEqual(len(list(app.DATA.glob('*.pdf'))), 1)
                self.assertEqual(app.cancel_execution(run_id), 'cancelled')
                release.set()
                self.assertTrue(finished.wait(3))
                self.assertEqual(list(app.DATA.glob('*.pdf')), [])
                with app.connect() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)
                self.assertEqual(app.execution_events(run_id)[-1]['status'], 'cancelled')
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_report_assembly_failure_never_writes_pdf(self):
        pages = app.extract_pages(self.pdf)
        finding = {'claim': 'Sleep reported.', 'quote': 'Participants slept for seven hours after treatment.',
                   'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch('app.analyze_pages', return_value=([finding], False)), \
             patch('app.report_markdown', side_effect=RuntimeError('render failed')):
            with self.assertRaises(RuntimeError):
                app.read_pdf(self.pdf, 'sample.pdf')
        self.assertFalse(app.DATA.exists() and list(app.DATA.glob('*.pdf')))
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 0)

    def test_report_failure_with_concurrent_cancel_preserves_existing_document(self):
        pages = app.extract_pages(self.pdf)
        finding = {'claim': 'Sleep reported.', 'quote': 'Participants slept for seven hours after treatment.',
                   'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch('app.analyze_pages', return_value=([finding], False)):
            saved = app.read_pdf(self.pdf, 'existing.pdf')
        existing = app.DATA / (saved['id'] + '.pdf')
        run_id = app.start_execution('new.pdf')
        def cancel_then_fail(_):
            self.assertEqual(app.cancel_execution(run_id), 'cancelled')
            raise RuntimeError('render failed')
        with patch('app.analyze_pages', return_value=([finding], False)), patch('app.report_markdown', side_effect=cancel_then_fail):
            with self.assertRaises(RuntimeError):
                app.read_pdf(self.pdf, 'new.pdf', execution_id=run_id)
        self.assertTrue(existing.is_file())
        self.assertEqual(existing.read_bytes(), self.pdf)
        self.assertEqual(app.execution_events(run_id)[-1]['status'], 'cancelled')
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 1)

    def test_cancel_after_completion_does_not_replace_completed_event(self):
        pages = app.extract_pages(self.pdf)
        finding = {'claim': 'Sleep reported.', 'quote': 'Participants slept for seven hours after treatment.',
                   'page': 1, 'rect': pages[0]['blocks'][0]['rect'], 'width': 595, 'height': 842, 'origin': 'text'}
        with patch('app.analyze_pages', return_value=([finding], False)):
            report = app.read_pdf(self.pdf, 'sample.pdf')
        self.assertEqual(app.cancel_execution(report['execution_id']), 'completed')
        self.assertEqual(app.execution_events(report['execution_id'])[-1]['status'], 'completed')
        with app.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM readings').fetchone()[0], 1)

    def test_cancel_during_parse_does_not_invoke_model(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original_read, original_extract = app.read_pdf, app.extract_pages
        def tracked(*args, **kwargs):
            try: return original_read(*args, **kwargs)
            finally: finished.set()
        def slow_extract(raw):
            entered.set()
            if not release.wait(5): raise RuntimeError('timeout')
            return original_extract(raw)
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch('app.read_pdf', side_effect=tracked), patch('app.extract_pages', side_effect=slow_extract), \
                 patch('app.analyze_pages') as model:
                base = 'http://127.0.0.1:%d' % server.server_port
                with urllib.request.urlopen(urllib.request.Request(base + '/executions', data=self.pdf)) as response:
                    run_id = json.load(response)['execution_id']
                self.assertTrue(entered.wait(3))
                self.assertEqual(app.cancel_execution(run_id), 'cancelled')
                release.set()
                self.assertTrue(finished.wait(3))
                model.assert_not_called()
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
