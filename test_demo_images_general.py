import json
import os
import socket
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import fitz
from fastapi.testclient import TestClient
import uvicorn
import demo_api
import demo_images
from demo_planner import plan


def sample_image():
    with fitz.open() as doc:
        page=doc.new_page(width=900,height=300)
        page.insert_text((35,90),'The sample size was 20 participants.',fontsize=30)
        return page.get_pixmap().tobytes('png')


class ImageAndGeneralTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.data=patch.object(demo_api,'DATA',Path(self.tmp.name));self.data.start()
        self.client=TestClient(demo_api.app);self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None,None,None);self.data.stop();self.tmp.cleanup()

    def create(self,mode,prompt=''):
        result=self.client.post('/demo/api/runs',json={'request_id':str(uuid.uuid4()),'mode':mode,'prompt':prompt})
        self.assertEqual(result.status_code,201)
        body=result.json();return '/demo/api/runs/'+body['run']['request_id'],body['token']

    def wait(self,url,token):
        for _ in range(300):
            state=self.client.get(url,headers={'X-Run-Token':token}).json()
            if state['status'] not in ('queued','running','planning'):return state
            time.sleep(.01)
        self.fail('task did not finish')

    def test_image_isolation_and_ocr_failure(self):
        url,token=self.create('image');_,other=self.create('image')
        headers={'X-Run-Token':token,'X-Run-Version':'0'}
        self.assertEqual(self.client.post(url+'/start',headers=headers,json={}).status_code,400)
        self.assertEqual(self.client.post(url+'/images',headers=headers,content=b'not an image').status_code,400)
        self.assertEqual(self.client.post(url+'/images',headers={**headers,'X-Run-Token':other},content=sample_image()).status_code,404)
        self.assertEqual(self.client.post(url+'/images',headers=headers,content=sample_image()).status_code,200)
        self.assertEqual(self.client.get(url+'/images/0',headers={'X-Run-Token':other}).status_code,404)
        self.assertEqual(self.client.get(url+'/images/0',headers=headers).status_code,200)
        with patch('demo_images.ocr',side_effect=RuntimeError('private secret')),patch('demo_images.analyze') as model:
            self.client.post(url+'/start',headers=headers,json={})
            state=self.wait(url,token)
            self.assertEqual(state['status'],'failed');self.assertIn('OCR',state['events'][0]['error'])
            self.assertNotIn('private secret',json.dumps(state));model.assert_not_called()

    def test_image_question_and_only_image(self):
        for prompt in ('', '样本量是多少？'):
            with self.subTest(prompt=prompt):
                url,token=self.create('image',prompt);headers={'X-Run-Token':token,'X-Run-Version':'0'}
                self.client.post(url+'/images',headers=headers,content=sample_image())
                with patch('demo_planner.plan',return_value={'status':'general'}),patch('demo_images.ocr',return_value='The sample size was 20 participants.'),patch('demo_images.analyze',return_value=[{'page':1,'quote':'The sample size was 20 participants.','claim':'样本量为20人'}]) as model:
                    self.client.post(url+'/start',headers=headers,json={});state=self.wait(url,token)
                    self.assertEqual(state['status'],'completed');self.assertEqual(state['image_report']['pages'][0]['text'],'The sample size was 20 participants.')
                    self.assertEqual(model.call_args.args[0],prompt)

    def test_image_requests_actually_execute_search_and_prediction(self):
        for tools in (['A'],['C'],['A','B','C']):
            with self.subTest(tools=tools):
                url,token=self.create('image','检索 ondansetron 并预测靶点');headers={'X-Run-Token':token,'X-Run-Version':'0'}
                self.client.post(url+'/images',headers=headers,content=sample_image())
                route={'status':'ready','tools':tools,'query':'ondansetron','drug':'ondansetron','pmid':'','reason':'test'}
                def run(plan,publish,save):
                    publish({'status':'completed','events':[{'stage':'search' if 'A' in plan['tools'] else 'prediction','status':'completed'}],'candidates':[]})
                with patch('demo_images.ocr',return_value='The sample size was 20 participants.'), \
                     patch('demo_images.analyze',return_value=[{'page':1,'quote':'The sample size was 20 participants.','claim':'样本量为20人'}]), \
                     patch('demo_planner.plan',return_value=route),patch('demo_free.run',side_effect=run) as execute:
                    self.client.post(url+'/start',headers=headers,json={});state=self.wait(url,token)
                    self.assertEqual(execute.call_args.args[0]['tools'],[s for s in tools if s!='B'])
                    self.assertIn('image_report',state);self.assertEqual(state['status'],'partial' if 'B' in tools else 'completed')
                    self.assertEqual(state['events'][0]['stage'],'ocr');self.assertEqual(len(state['events']),3)

    def test_general_routes_and_scientific_guard(self):
        self.assertEqual(plan('你好',lambda _: {'kind':'general'})['status'],'general')
        self.assertEqual(plan('检索论文并精读',lambda _: {'kind':'general'})['status'],'needs_input')
        url,token=self.create('free','你好')
        with patch('demo_planner.plan',return_value={'status':'general'}),patch('demo_general.answer',return_value='你好！'),patch('demo_free.run') as research:
            self.client.post(url+'/start',headers={'X-Run-Token':token},json={});state=self.wait(url,token)
            self.assertEqual(state['general_answer'],'你好！');self.assertEqual(state['status'],'completed');research.assert_not_called()

    def test_quote_and_numbers_must_match_ocr(self):
        pages=[{'page':1,'text':'The sample size was 20 participants.'}]
        response={'findings':[{'page':1,'claim':'样本量为9999人','quote':'The sample size was 20 participants.'},{'page':1,'claim':'样本量为20人','quote':'The sample size was 20 participants.'}]}
        with patch('demo_general.answer',return_value=json.dumps(response)):
            self.assertEqual(len(demo_images.analyze('',pages)),1)

    def test_finished_fixed_task_not_overwritten_by_stale_status_read(self):
        with patch('demo_api.read_record',side_effect=[{'status':'running'},{'status':'completed'}]),patch('demo_api.atomic_write') as write:
            self.assertEqual(demo_api.status()['status'],'completed')
            write.assert_not_called()

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS')=='1','Chromium disabled')
    def test_browser_image_and_general(self):
        from playwright.sync_api import sync_playwright
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
        server=uvicorn.Server(uvicorn.Config(demo_api.app,log_level='error'))
        with patch('demo_images.ocr',return_value='The sample size was 20 participants.'), \
             patch('demo_images.analyze',return_value=[{'page':1,'quote':'The sample size was 20 participants.','claim':'样本量为20人'}]), \
             patch('demo_planner.plan',return_value={'status':'general'}),patch('demo_general.answer',return_value='你好！'):
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
            try:
                for _ in range(500):
                    if server.started:break
                    time.sleep(.01)
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True);page=browser.new_page()
                    page.goto('http://127.0.0.1:%d/demo/'%sock.getsockname()[1])
                    uploads=[]
                    page.on('request',lambda req:uploads.append(req.url) if '/images' in req.url and req.method=='POST' else None)
                    page.get_by_label('上传论文图片').set_input_files([
                        {'name':'first.png','mimeType':'image/png','buffer':sample_image()},
                        {'name':'sample.png','mimeType':'image/png','buffer':sample_image()}])
                    self.assertEqual(page.locator('.ant-upload-list-item').count(),2)
                    page.locator('.ant-upload-list-item').first.get_by_role('button').click()
                    page.get_by_text('first.png').wait_for(state='hidden')
                    self.assertEqual(page.locator('.ant-upload-list-item').count(),1)
                    self.assertIn('sample.png',page.locator('.lite-upload .ant-upload-list').inner_text())
                    self.assertEqual(uploads,[])
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('样本量为20人').wait_for()
                    self.assertEqual(len(uploads),1)
                    self.assertIn('未匹配检索文献',page.locator('main').inner_text())
                    self.assertIn('The sample size was 20 participants.',page.locator('main').inner_text())
                    page.get_by_role('button',name='新任务').click()
                    self.assertEqual(page.get_by_label('上传论文图片').evaluate('(e)=>e.files.length'),0)
                    page.get_by_label('科研问题').fill('你好')
                    page.get_by_role('button',name='开始分析').click()
                    page.get_by_text('你好！').wait_for()
                    self.assertIn('未调用科研工具',page.locator('main').inner_text());browser.close()
            finally:
                server.should_exit=True;thread.join(5);sock.close()
