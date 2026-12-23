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

    def test_cleanup_preserves_waiting_and_running_tasks(self):
        from demo_runs import update
        with TestClient(demo_api.app) as client, patch('demo_runs.time.time',return_value=1):
            tasks=[client.post('/demo/api/runs',json={'mode':'free','prompt':'x','request_id':str(uuid.uuid4())}).json() for _ in range(3)]
            update(Path(self.tmp.name),tasks[0]['run']['request_id'],{'status':'completed'})
            update(Path(self.tmp.name),tasks[1]['run']['request_id'],{'status':'running'})
            update(Path(self.tmp.name),tasks[2]['run']['request_id'],{'status':'waiting_input'})
        from demo_runs import _clean_finished
        with patch('demo_runs.time.time',return_value=86402):
            _clean_finished(Path(self.tmp.name)/'runs')
        folders=Path(self.tmp.name)/'runs'
        self.assertFalse((folders/tasks[0]['run']['request_id']).exists())
        self.assertTrue((folders/tasks[1]['run']['request_id']).exists())
        self.assertTrue((folders/tasks[2]['run']['request_id']).exists())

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

    def test_create_response_loss_does_not_start_and_start_is_idempotent(self):
        body={'mode':'free','prompt':'test','request_id':str(uuid.uuid4())}
        called=threading.Event()
        with patch('demo_api.run_visitor',side_effect=lambda *args:called.set()) as worker, TestClient(demo_api.app) as client:
            created=client.post('/demo/api/runs',json=body).json()
            self.assertFalse(called.is_set())
            self.assertEqual(client.post('/demo/api/runs',json=body).status_code,409)
            url='/demo/api/runs/'+body['request_id']+'/start'
            self.assertEqual(client.post(url,json={}).status_code,404)
            headers={'X-Run-Token':created['token']}
            self.assertEqual(client.post(url,json={},headers=headers).status_code,200)
            self.assertTrue(called.wait(2))
            self.assertEqual(client.post(url,json={},headers=headers).status_code,200)
            self.assertEqual(worker.call_count,1)

    def test_task_document_requires_matching_credential_and_hash(self):
        with TestClient(demo_api.app) as client:
            body={'mode':'free','prompt':'test','request_id':str(uuid.uuid4())}
            created=client.post('/demo/api/runs',json=body).json()
            from demo_runs import update
            folder=Path(self.tmp.name)/'runs'/body['request_id']
            data=b'%PDF-fake';(folder/'document.pdf').write_bytes(data)
            update(Path(self.tmp.name),body['request_id'],{'document_sha256':hashlib.sha256(data).hexdigest()})
            url='/demo/api/runs/'+body['request_id']+'/document'
            self.assertEqual(client.get(url).status_code,404)
            self.assertEqual(client.get(url,headers={'X-Run-Token':'wrong'}).status_code,404)
            self.assertEqual(client.get(url,headers={'X-Run-Token':created['token']}).content,data)
            (folder/'document.pdf').write_bytes(b'%PDF-changed')
            self.assertEqual(client.get(url,headers={'X-Run-Token':created['token']}).status_code,404)

    def test_upload_resume_rejects_wrong_document_and_preserves_prediction(self):
        import fitz
        from demo_runs import update
        title='A distinct scientific research title'
        def pdf(text):
            doc=fitz.open();doc.new_page().insert_text((50,80),text);raw=doc.tobytes();doc.close();return raw
        with TestClient(demo_api.app) as client:
            body={'mode':'free','prompt':'test','request_id':str(uuid.uuid4())}
            created=client.post('/demo/api/runs',json=body).json();run_id=body['request_id'];token=created['token']
            state=update(Path(self.tmp.name),run_id,{'status':'waiting_input','plan':{'tools':['A','B','C'],'pmid':'123'},
                'candidates':[{'paper':{'pmid':'123','title':title},'status':'unavailable'}],
                'events':[{'stage':'prediction','status':'completed'}],'prediction':{'raw':[{'target':'preserved'}]}})
            url='/demo/api/runs/'+run_id+'/document'
            headers={'X-Run-Token':token,'X-Run-Version':str(state['version']),'X-Pmid':'123','Content-Type':'application/pdf'}
            self.assertEqual(client.post(url,content=b'%PDF-bad',headers=headers).status_code,400)
            self.assertEqual(client.post(url,content=b'\x89PNG\r\n\x1a\n',headers=headers).status_code,400)
            self.assertEqual(client.post(url,content=pdf('Different paper'),headers=headers).status_code,400)
            self.assertEqual(client.post(url,content=pdf(title+' PMID: 999'),headers=headers).status_code,400)
            self.assertEqual(client.post(url,content=pdf(title),headers={**headers,'X-Pmid':'456'}).status_code,400)
            report={'findings':[{'claim':'test','quote':'test','page':1}], 'scope':'test','coverage':{},'unreadable_pages':[],'ocr_failed_pages':[]}
            with patch('demo_free.analyze_document',return_value=report) as analyze, patch('demo_free.predict') as predict:
                response=client.post(url,content=pdf(title),headers=headers)
                self.assertEqual(response.status_code,200)
                for _ in range(100):
                    result=client.get('/demo/api/runs/'+run_id,headers={'X-Run-Token':token}).json()
                    if result['status']=='partial':break
                    time.sleep(.01)
                self.assertEqual(result['prediction']['raw'],[{'target':'preserved'}])
                self.assertIn('report',result);analyze.assert_called_once();predict.assert_not_called()
                self.assertEqual(client.post(url,content=pdf(title),headers=headers).status_code,409)

    def test_independent_upload_does_not_claim_paper_identity(self):
        import fitz
        from demo_runs import update
        doc=fitz.open();doc.new_page().insert_text((50,80),'Independent study sample');raw=doc.tobytes();doc.close()
        with TestClient(demo_api.app) as client:
            body={'mode':'free','prompt':'read my upload','request_id':str(uuid.uuid4())}
            created=client.post('/demo/api/runs',json=body).json();run_id=body['request_id'];token=created['token']
            state=update(Path(self.tmp.name),run_id,{'status':'waiting_input','plan':{'tools':['B'],'requires_document':True},'events':[]})
            report={'findings':[{'claim':'test','quote':'test','page':1}],'identity_status':'independent','scope':'test'}
            with patch('demo_free.analyze_document',return_value=report) as analyze:
                response=client.post('/demo/api/runs/'+run_id+'/document',content=raw,headers={'X-Run-Token':token,'X-Run-Version':str(state['version'])})
                self.assertEqual(response.status_code,200)
                for _ in range(100):
                    result=client.get('/demo/api/runs/'+run_id,headers={'X-Run-Token':token}).json()
                    if result['status']=='completed':break
                    time.sleep(.01)
                self.assertEqual(result['report']['identity_status'],'independent')
                self.assertIsNone(result['selected']);self.assertIsNone(analyze.call_args.args[1])

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS')=='1','Chromium disabled')
    def test_demo_browser_fixed_question_and_isolated_replay(self):
        from playwright.sync_api import sync_playwright
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
        server=uvicorn.Server(uvicorn.Config(demo_api.app,log_level='error'))
        def fake_run(publish,save,load):
            publish({'status':'completed','events':[{'stage':'pubmed','title':'检索指定文献','status':'completed','input':{'query':'26191003[pmid]'},'output':{'pmid':'26191003'}},
                                                   {'stage':'pdf','title':'获取全文','status':'completed','output':{'pmid':'26191003','pmcid_version':'PMC4490227.1','source':'test','quotes':[]}},
                                                   {'stage':'prediction','title':'预测','status':'completed','output':{'target':None,'raw':[],'count':0,'model':'test','notice':'test'}}]})
        (Path(self.tmp.name)/'accepted.json').write_text(json.dumps({'status':'completed','events':[{'stage':'pubmed','title':'历史检索','status':'completed'}]}))
        plan={'status':'ready','tools':['A'],'query':'caffeine','drug':'','pmid':'','reason':'检索文献'}
        with patch('demo_pipeline.run',side_effect=fake_run), patch('demo_api.verified_pdf',return_value=True), patch('demo_planner.plan',return_value=plan), patch('demo_free.run',side_effect=lambda plan,publish,save:publish({'status':'partial','message':'工具执行将在后续版本接入。','plan':plan})):
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
            try:
                for _ in range(500):
                    if server.started:break
                    time.sleep(.01)
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True);page=browser.new_page()
                    page.goto('http://127.0.0.1:%d/demo/'%sock.getsockname()[1])
                    self.assertEqual(page.get_by_label('科研问题').input_value(),'')
                    self.assertTrue(page.get_by_role('button',name='开始分析').is_disabled())
                    starts=[]
                    page.on('request',lambda req:starts.append(req.url) if req.url.endswith('/start') and req.method=='POST' else None)
                    page.get_by_label('科研问题').fill('检索 caffeine 文献')
                    def lose_created_response(route):
                        route.fetch();route.abort()
                    page.route('**/demo/api/runs',lose_created_response)
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('任务创建响应未确认',exact=False).wait_for()
                    self.assertEqual(starts,[])
                    page.unroute('**/demo/api/runs',lose_created_response)
                    page.get_by_role('button',name='昂丹司琼科研证据链示例').click()
                    self.assertNotIn('5-HT3A',page.get_by_label('科研问题').input_value())
                    page.get_by_label('科研问题').fill('检索 caffeine 文献')
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('工具执行将在后续版本接入',exact=False).wait_for()
                    self.assertIn('Agent 自主规划',page.locator('main').inner_text())
                    page.reload()
                    self.assertEqual(page.get_by_label('科研问题').input_value(),'')
                    page.get_by_role('button',name='昂丹司琼科研证据链示例').click()
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('检索指定文献').wait_for()
                    self.assertEqual(page.get_by_role('link',name='PubMed 论文详情',exact=False).get_attribute('href'),'https://pubmed.ncbi.nlm.nih.gov/26191003/')
                    self.assertEqual(page.get_by_role('link',name='PMC 开放全文',exact=False).get_attribute('href'),'https://pmc.ncbi.nlm.nih.gov/articles/PMC4490227/')
                    self.assertIn('Identification of Glycyrrhiza',page.locator('main').inner_text())
                    self.assertIn('预设工作流',page.locator('main').inner_text())
                    page.get_by_label('科研问题').fill('准备下一次自由问题')
                    self.assertIn('预设工作流',page.locator('main').inner_text())
                    page.get_by_text('本次模型结果未覆盖指定人源靶点',exact=False).wait_for()
                    page.get_by_role('button',name='历史回放').click()
                    page.get_by_text('历史检索').wait_for()
                    self.assertIn('不发起外部请求',page.locator('main').inner_text())
                    page.get_by_role('button',name='退出回放').click()
                    self.assertEqual(page.get_by_label('科研问题').input_value(),'')
                    browser.close()
            finally:
                server.should_exit=True;thread.join(5);sock.close()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS')=='1','Chromium disabled')
    def test_demo_browser_upload_resume_and_protected_pdf(self):
        import fitz
        from playwright.sync_api import sync_playwright
        title='A distinct scientific research title'
        doc=fitz.open();page=doc.new_page();page.insert_text((50,80),title);rect=page.search_for(title)[0]
        pdf=doc.tobytes();doc.close()
        paper={'pmid':'123','title':title,'url':'https://pubmed.ncbi.nlm.nih.gov/123/'}
        plan={'status':'ready','tools':['A','B','C'],'query':'test','drug':'test','pmid':'123'}
        report={'findings':[{'claim':'Test finding','quote':title,'page':1,'rect':list(rect),'width':595,'height':842}],
                'identity_status':'matched','scope':'test','coverage':{'sent_blocks':1,'total_blocks':1,'clipped_blocks':0},
                'unreadable_pages':[],'ocr_failed_pages':[]}
        def fake_run(plan,publish,save):
            result={'status':'waiting_input','message':'请上传 PDF','plan':plan,'candidates':[{'paper':paper,'status':'not_available'}],
                    'events':[{'stage':'prediction','title':'预测','status':'completed'}],'prediction':{'human':[],'raw':[],'count':0,'model':'test','notice':'test'}}
            publish(result);return result
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
        server=uvicorn.Server(uvicorn.Config(demo_api.app,log_level='error'))
        with patch('demo_planner.plan',return_value=plan),patch('demo_free.run',side_effect=fake_run), \
             patch('demo_free.analyze_document',return_value=report),patch('demo_free.predict') as predict:
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
            try:
                for _ in range(500):
                    if server.started:break
                    time.sleep(.01)
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True);page=browser.new_page();requests=[]
                    page.on('request',lambda req:requests.append(req) if req.url.endswith('/document') and req.method=='GET' else None)
                    page.goto('http://127.0.0.1:%d/demo/'%sock.getsockname()[1])
                    page.get_by_label('科研问题').fill('test')
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('请上传 PDF',exact=False).first.wait_for()
                    page.get_by_label('上传 PMID 123 的 PDF').set_input_files({'name':'test.pdf','mimeType':'application/pdf','buffer':pdf})
                    page.get_by_role('button',name='上传并继续精读').click()
                    page.get_by_text('Test finding').wait_for()
                    page.get_by_role('button',name='查看原文',exact=False).click()
                    page.wait_for_function("document.querySelector('.page canvas')?.dataset.ready === 'true'")
                    self.assertTrue(requests);self.assertTrue(requests[-1].headers.get('x-run-token'))
                    predict.assert_not_called();browser.close()
            finally:
                server.should_exit=True;thread.join(5);sock.close()
