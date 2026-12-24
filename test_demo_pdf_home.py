import os
import io
import json
import socket
import shutil
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import fitz
import uvicorn
from fastapi.testclient import TestClient
import demo_api


def sample_pdf():
    with fitz.open() as doc:
        doc.new_page().insert_text((50,80),'The sample size was 20 participants.')
        return doc.tobytes()


class HomePdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.data=patch.object(demo_api,'DATA',Path(self.tmp.name));self.data.start()
        self.client=TestClient(demo_api.app);self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None,None,None);self.data.stop();self.tmp.cleanup()

    def create(self,prompt=''):
        response=self.client.post('/demo/api/runs',json={'request_id':str(uuid.uuid4()),'mode':'pdf','prompt':prompt})
        self.assertEqual(response.status_code,201)
        result=response.json();return '/demo/api/runs/'+result['run']['request_id'],result['token']

    def wait(self,url,token):
        for _ in range(300):
            state=self.client.get(url,headers={'X-Run-Token':token}).json()
            if state['status'] not in ('queued','running','planning'):return state
            time.sleep(.01)
        self.fail('task did not finish')

    def test_independent_pdf_question_isolation_and_replay_protection(self):
        observed=[]
        def findings(chunks,question=''):
            observed.append(question)
            return [{'chunk_id':0,'quote':'The sample size was 20 participants.','claim':'样本量为20人'}]
        with patch('app.request_findings',side_effect=findings):
            url,token=self.create('样本量是多少？');other,other_token=self.create()
            headers={'X-Run-Token':token,'X-Run-Version':'0'}
            self.assertEqual(self.client.post(url+'/start',headers=headers,json={}).status_code,400)
            self.assertEqual(self.client.post(url+'/document',headers=headers,content=b'%PDF-bad').status_code,400)
            self.assertEqual(self.client.post(url+'/document',headers={**headers,'X-Run-Token':other_token},content=sample_pdf()).status_code,404)
            self.assertEqual(self.client.post(url+'/document',headers=headers,content=sample_pdf()).status_code,200)
            state=self.wait(url,token)
            self.assertEqual(state['status'],'completed');self.assertEqual(observed,['样本量是多少？'])
            self.assertEqual(state['report']['identity_status'],'independent')
            self.assertEqual(state['report']['coverage']['total_blocks'],1)
            self.assertEqual(state['report']['findings'][0]['page'],1)
            self.assertEqual(self.client.get(url+'/document',headers={'X-Run-Token':other_token}).status_code,404)
            self.assertEqual(self.client.post(url+'/document',headers=headers,content=sample_pdf()).status_code,409)
            self.assertEqual(len(observed),1)
            self.assertEqual(self.client.post(other+'/document',headers={'X-Run-Token':other_token,'X-Run-Version':'0'},content=sample_pdf()).status_code,200)
            self.assertEqual(self.wait(other,other_token)['status'],'completed')
            self.assertEqual(observed,['样本量是多少？',''])

    def test_question_is_sent_in_model_request(self):
        from app import request_findings
        captured=[]
        def urlopen(request,timeout):
            captured.append(json.loads(request.data))
            body={'choices':[{'message':{'content':json.dumps({'findings':[]})}}]}
            return io.BytesIO(json.dumps(body).encode())
        with patch.dict(os.environ,{'NB_API_KEY':'test-key','NB_API_BASE':'https://example.invalid/v1'}),patch('urllib.request.urlopen',side_effect=urlopen):
            self.assertEqual(request_findings([{'id':0,'text':'Example.'}],'样本量是多少？'),[])
        self.assertIn('样本量是多少？',captured[0]['messages'][0]['content'])
        self.assertIn('Example.',captured[0]['messages'][0]['content'])

    @unittest.skipUnless(shutil.which('tesseract'),'Tesseract unavailable')
    def test_scanned_pdf_uses_ocr(self):
        with fitz.open() as source:
            page=source.new_page(width=1000,height=300)
            page.insert_text((30,100),'The sample size was 20 participants in this study.',fontsize=30)
            image=page.get_pixmap().tobytes('png')
        with fitz.open() as scanned:
            page=scanned.new_page(width=1000,height=300)
            page.insert_image(page.rect,stream=image)
            raw=scanned.tobytes()
        url,token=self.create()
        def findings(chunks):
            return [{'chunk_id':0,'claim':'The study sample was 20 participants','quote':chunks[0]['text']}]
        with patch('app.request_findings',side_effect=findings):
            self.assertEqual(self.client.post(url+'/document',headers={'X-Run-Token':token,'X-Run-Version':'0'},content=raw).status_code,200)
            state=self.wait(url,token)
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['report']['findings'][0]['origin'],'ocr')
        self.assertEqual(state['report']['ocr_failed_pages'],[])

    @unittest.skipUnless(os.getenv('NB_BROWSER_TESTS')=='1','Chromium disabled')
    def test_browser_home_pdf_and_mode_switch(self):
        from playwright.sync_api import expect, sync_playwright
        from test_demo_images_general import sample_image
        self.client.__exit__(None,None,None)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
        server=uvicorn.Server(uvicorn.Config(demo_api.app,log_level='error'))
        thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
        try:
            for _ in range(500):
                if server.started:break
                time.sleep(.01)
            with patch('app.request_findings',return_value=[{'chunk_id':0,'quote':'The sample size was 20 participants.','claim':'样本量为20人'}]) as model,sync_playwright() as p:
                browser=p.chromium.launch(headless=True);page=browser.new_page()
                page.goto('http://127.0.0.1:%d/demo/'%sock.getsockname()[1])
                page.get_by_label('上传论文图片').set_input_files({'name':'test.png','mimeType':'image/png','buffer':sample_image()})
                page.get_by_label('上传论文 PDF').set_input_files({'name':'test.pdf','mimeType':'application/pdf','buffer':sample_pdf()})
                expect(page.get_by_text('test.png')).to_have_count(0)
                page.get_by_label('科研问题').fill('样本量是多少？')
                creates=[]
                page.on('request',lambda request:creates.append(request.url) if request.method=='POST' and request.url.endswith('/demo/api/runs') else None)
                page.get_by_role('button',name='开始分析').evaluate('(button)=>{button.click();button.click()}')
                page.get_by_text('样本量为20人').wait_for()
                self.assertEqual(len(creates),1)
                self.assertIn('独立上传全文',page.locator('main').inner_text())
                self.assertEqual(model.call_args.args[1],'样本量是多少？')
                page.get_by_role('button',name='查看原文',exact=False).click()
                page.locator('.page canvas[data-ready="true"]').wait_for()
                page.locator('.page .mark').wait_for()
                page.get_by_role('button',name='Close').click()
                page.get_by_role('button',name='新任务').click()
                expect(page.get_by_text('test.pdf')).to_have_count(0)
                page.get_by_label('上传论文 PDF').set_input_files({'name':'test.pdf','mimeType':'application/pdf','buffer':sample_pdf()})
                page.get_by_role('button',name='开始分析').click()
                page.get_by_text('样本量为20人').wait_for()
                self.assertEqual(len(model.call_args.args),1)
                page.get_by_role('button',name='新任务').click()
                page.get_by_label('上传论文 PDF').set_input_files({'name':'test.pdf','mimeType':'application/pdf','buffer':sample_pdf()})
                page.get_by_role('button',name='昂丹司琼科研证据链示例').click()
                expect(page.get_by_text('test.pdf')).to_have_count(0)
                browser.close()
        finally:
            server.should_exit=True;thread.join(5);sock.close()
            self.client=TestClient(demo_api.app);self.client.__enter__()
