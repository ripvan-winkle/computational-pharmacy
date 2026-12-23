import json
import hashlib
import os
import socket
import tempfile
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import uvicorn
import demo_api


class IsolatedDemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.patch=patch.object(demo_api,'DATA',Path(self.tmp.name));self.patch.start()
    def tearDown(self):
        self.patch.stop();self.tmp.cleanup()
    def test_fixed_only_and_no_main_endpoints(self):
        with TestClient(demo_api.app) as client:
            self.assertEqual(client.get('/demo/').status_code,200)
            self.assertEqual(client.get('/demo/api/status').json()['status'],'idle')
            self.assertEqual(client.post('/demo/api/start',json={'question':'private'}).status_code,400)
            self.assertEqual(client.get('/demo/api/replay').status_code,404)
            for method,path in [('get','/readings'),('get','/runs'),('get','/document/anything'),
                                ('post','/executions'),('post','/search'),('get','/openapi.json')]:
                self.assertEqual(getattr(client,method)(path).status_code,404)
    def test_running_is_single_and_replay_is_independent(self):
        entered,release=threading.Event(),threading.Event()
        def fake_run(publish,save,load):
            publish({'status':'running','events':[{'stage':'fake'}]});entered.set();release.wait(3)
            publish({'status':'completed','events':[{'stage':'fake'}]})
        root=Path(self.tmp.name)
        (root/'accepted.json').write_text(json.dumps({'status':'completed','events':[{'stage':'accepted'}]}))
        try:
            with patch('demo_pipeline.run',side_effect=fake_run), patch('demo_api.verified_pdf',return_value=True), TestClient(demo_api.app) as client:
                self.assertEqual(client.post('/demo/api/start',json={}).json()['status'],'running')
                self.assertTrue(entered.wait(2))
                self.assertEqual(client.post('/demo/api/start',json={}).status_code,409)
                self.assertEqual(client.get('/demo/api/replay').json()['events'][0]['stage'],'accepted')
                release.set()
                for _ in range(100):
                    if client.get('/demo/api/status').json()['status']=='completed':break
                    time.sleep(.01)
                self.assertEqual(client.get('/demo/api/status').json()['status'],'completed')
                self.assertEqual(client.get('/demo/api/replay').json()['events'][0]['stage'],'accepted')
        finally:release.set()

    def test_visitor_tasks_are_private_and_idempotent(self):
        with TestClient(demo_api.app) as client:
            a={'mode':'free','prompt':'Topic A','request_id':str(uuid.uuid4())}
            b={'mode':'free','prompt':'Topic B','request_id':str(uuid.uuid4())}
            first=client.post('/demo/api/runs',json=a)
            second=client.post('/demo/api/runs',json=b)
            self.assertEqual((first.status_code,second.status_code),(201,201))
            token_a=first.json()['token']; token_b=second.json()['token']
            self.assertNotEqual(token_a,token_b)
            url='/demo/api/runs/'+a['request_id']
            self.assertEqual(client.get(url).status_code,404)
            self.assertEqual(client.get(url,headers={'X-Run-Token':token_b}).status_code,404)
            self.assertEqual(client.get(url,headers={'X-Run-Token':token_a}).json()['prompt'],'Topic A')
            self.assertEqual(client.post('/demo/api/runs',json=a).status_code,409)
            replay=client.post('/demo/api/runs',json=a,headers={'X-Run-Token':token_a})
            self.assertEqual(replay.status_code,200)
            self.assertNotIn('token',replay.json())
            self.assertEqual(client.post('/demo/api/runs',json={**a,'prompt':'changed'},headers={'X-Run-Token':token_a}).status_code,409)
            self.assertEqual(len([p for p in (Path(self.tmp.name)/'runs').iterdir() if p.is_dir()]),2)
            for secret in (token_a,token_b):
                self.assertNotIn(secret,(Path(self.tmp.name)/'runs'/a['request_id']/'state.json').read_text())
            self.assertEqual(client.get('/demo/api/status').json()['status'],'idle')

    def test_visitor_task_expiry_and_input_validation(self):
        with TestClient(demo_api.app) as client:
            self.assertEqual(client.post('/demo/api/runs',json={'mode':'fixed','prompt':'override','request_id':str(uuid.uuid4())}).status_code,400)
            self.assertEqual(client.post('/demo/api/runs',json={'mode':'free','prompt':'','request_id':str(uuid.uuid4())}).status_code,400)
            with patch('demo_runs.time.time',return_value=1):
                created=client.post('/demo/api/runs',json={'mode':'free','prompt':'A','request_id':str(uuid.uuid4())}).json()
            with patch('demo_runs.time.time',return_value=86402):
                self.assertEqual(client.get('/demo/api/runs/'+created['run']['request_id'],headers={'X-Run-Token':created['token']}).status_code,404)

    def test_concurrent_duplicate_creates_only_one_task_and_preserves_replay(self):
        root=Path(self.tmp.name)
        replay=root/'accepted.json';replay.write_text('{"status":"completed","events":[]}')
        before=hashlib.sha256(replay.read_bytes()).hexdigest()
        body={'mode':'free','prompt':'test','request_id':str(uuid.uuid4())}
        def submit(_):
            with TestClient(demo_api.app) as client:return client.post('/demo/api/runs',json=body).status_code
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(submit,range(8)))
        self.assertEqual(results.count(201),1)
        self.assertEqual(results.count(409),7)
        self.assertEqual(hashlib.sha256(replay.read_bytes()).hexdigest(),before)

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS')=='1','Chromium disabled')
    def test_demo_browser_fixed_question_and_isolated_replay(self):
        from playwright.sync_api import sync_playwright
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
        server=uvicorn.Server(uvicorn.Config(demo_api.app,log_level='error'))
        def fake_run(publish,save,load):
            publish({'status':'completed','events':[{'stage':'pubmed','title':'检索指定文献','status':'completed','input':{'query':'26191003[pmid]'},'output':{'pmid':'26191003'}},
                                                   {'stage':'prediction','title':'预测','status':'completed','output':{'target':None,'raw':[],'count':0,'model':'test','notice':'test'}}]})
        (Path(self.tmp.name)/'accepted.json').write_text(json.dumps({'status':'completed','events':[{'stage':'pubmed','title':'历史检索','status':'completed'}]}))
        with patch('demo_pipeline.run',side_effect=fake_run), patch('demo_api.verified_pdf',return_value=True):
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
            try:
                for _ in range(500):
                    if server.started:break
                    time.sleep(.01)
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True);page=browser.new_page()
                    page.goto('http://127.0.0.1:%d/demo/'%sock.getsockname()[1])
                    self.assertTrue(page.get_by_role('button',name='开始分析').is_disabled())
                    page.get_by_role('button',name='昂丹司琼科研证据链示例').click()
                    self.assertNotIn('5-HT3A',page.get_by_label('预设问题').input_value())
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('检索指定文献').wait_for()
                    page.get_by_text('本次模型结果未覆盖指定人源靶点',exact=False).wait_for()
                    page.get_by_role('button',name='历史回放').click()
                    page.get_by_text('历史检索').wait_for()
                    self.assertIn('不发起外部请求',page.locator('main').inner_text())
                    browser.close()
            finally:
                server.should_exit=True;thread.join(5);sock.close()
