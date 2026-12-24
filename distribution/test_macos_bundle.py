"""Smoke test a macOS bundle with isolated data and a local model stub.

Run with a development Python containing PyMuPDF.  The bundled application
itself does not use the developer's Python environment.
"""
import argparse
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import fitz

SENTENCE='The sample size was 20 participants in this controlled trial.'


class ModelStub(BaseHTTPRequestHandler):
    calls=0
    def log_message(self,*args):pass
    def do_POST(self):
        type(self).calls+=1
        payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        text=payload['messages'][-1]['content']
        if 'OCR文字：' in text:
            pages=json.loads(text.split('OCR文字：',1)[1]);quote=pages[0]['text']
            answer={'findings':[{'page':1,'claim':'The sample size was 20 participants.','quote':quote}]}
        elif '论文片段：' in text:
            chunks=json.loads(text.split('论文片段：',1)[1]);quote=chunks[0]['text']
            answer={'findings':[{'chunk_id':0,'claim':'The sample size was 20 participants.','quote':quote}]}
        elif '科研任务规划器' in payload['messages'][0]['content']:
            answer={'kind':'general'}
        else:
            answer={'findings':[]}
        raw=json.dumps({'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]},ensure_ascii=False).encode()
        self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)


def http(url,method='GET',body=None,headers=None):
    request=urllib.request.Request(url,data=body,headers=headers or {},method=method)
    try:
        with urllib.request.urlopen(request,timeout=20) as response:return response.status,response.read()
    except urllib.error.HTTPError as exc:return exc.code,exc.read()


def request_json(url,method='GET',payload=None,headers=None):
    body=json.dumps(payload).encode() if payload is not None else None
    code,raw=http(url,method,body,{'Content-Type':'application/json',**(headers or {})})
    return code,json.loads(raw)


def wait_task(url,headers,timeout=60):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        code,state=request_json(url,headers=headers)
        if code==200 and state.get('status') not in ('queued','planning','running'):return state
        time.sleep(.2)
    raise AssertionError('任务未在时限内结束')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('bundle',type=Path);parser.add_argument('--live-fixed',action='store_true');parser.add_argument('--launcher',action='store_true');parser.add_argument('--browser',action='store_true');parser.add_argument('--missing-ocr',action='store_true');args=parser.parse_args()
    executable=(args.bundle/('启动科研Agent.command' if args.launcher else 'agent-backend/agent-backend')).resolve()
    assert executable.is_file(),'missing bundled executable'
    model=ThreadingHTTPServer(('127.0.0.1',0),ModelStub)
    thread=threading.Thread(target=model.serve_forever,daemon=True);thread.start()
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='nb-bundle-smoke-') as tmp:
        root=Path(tmp);data=root/'data';log=root/'service.log'
        env={'PATH':'/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin',
             'DEMO_DATA_DIR':str(data),'NB_DEMO_PORT':str(port),'NB_API_KEY':'local-test-only',
             'NB_API_BASE':f'http://127.0.0.1:{model.server_port}/v1','NB_MODEL':'test-model',
             'TESSDATA_PREFIX':'/opt/homebrew/share/tessdata','NB_DEMO_NO_BROWSER':'1'}
        if args.missing_ocr:env['TESSDATA_PREFIX']=str(root/'missing-tessdata')
        with log.open('w+') as output:
            proc=subprocess.Popen([str(executable)],cwd=root,env=env,stdout=output,stderr=subprocess.STDOUT)
            try:
                base=f'http://127.0.0.1:{port}'
                for _ in range(150):
                    if proc.poll() is not None:raise RuntimeError('服务启动失败：'+log.read_text())
                    try:
                        code,html=http(base+'/demo/')
                        if code==200:break
                    except (OSError,urllib.error.URLError):pass
                    time.sleep(.2)
                else:raise RuntimeError('服务启动超时：'+log.read_text())
                assert b'/assets/' in html,'missing built frontend'
                print('PASS: isolated service and frontend')
                with fitz.open() as doc:
                    page=doc.new_page(width=1000,height=300);page.insert_text((30,100),SENTENCE,fontsize=24)
                    raw=doc.tobytes();image=page.get_pixmap().tobytes('png')
                def create(mode,prompt=''):
                    code,result=request_json(base+'/demo/api/runs','POST',{'request_id':str(uuid.uuid4()),'mode':mode,'prompt':prompt})
                    assert code==201
                    return base+'/demo/api/runs/'+result['run']['request_id'],{'X-Run-Token':result['token']}
                url,headers=create('pdf','What was the sample size?')
                code,_=http(url+'/document','POST',raw,{**headers,'X-Run-Version':'0','Content-Type':'application/pdf'});assert code==200
                state=wait_task(url,headers);assert state['status']=='completed',state
                assert state['report']['identity_status']=='independent' and state['report']['findings'][0]['page']==1
                assert SENTENCE in state['report']['findings'][0]['quote']
                other,other_headers=create('image');assert http(url+'/document',headers=other_headers)[0]==404
                print('PASS: PDF, question, quote and visitor isolation')
                if args.missing_ocr:
                    before=ModelStub.calls
                    code,_=http(other+'/images','POST',image,{**other_headers,'X-Run-Version':'0','Content-Type':'image/png'});assert code==200
                    code,_=request_json(other+'/start','POST',{},other_headers);assert code==200
                    state=wait_task(other,other_headers);assert state['status']=='failed',state
                    assert 'OCR' in state['events'][0].get('error','') and ModelStub.calls==before
                    print('PASS: missing OCR reported without model call')
                elif Path(env['TESSDATA_PREFIX'],'eng.traineddata').is_file() and Path(env['TESSDATA_PREFIX'],'chi_sim.traineddata').is_file():
                    code,_=http(other+'/images','POST',image,{**other_headers,'X-Run-Version':'0','Content-Type':'image/png'});assert code==200
                    code,_=request_json(other+'/start','POST',{},other_headers);assert code==200
                    state=wait_task(other,other_headers);assert state['status']=='completed',state
                    assert '20' in state['image_report']['pages'][0]['text']
                    print('PASS: bundled image OCR with host Tesseract data')
                else:print('SKIP: host OCR languages unavailable')
                if args.browser:
                    from playwright.sync_api import sync_playwright
                    with sync_playwright() as p:
                        browser=p.chromium.launch(headless=True);page=browser.new_page()
                        page.goto(base+'/demo/')
                        assert page.get_by_label('上传论文图片').count()==0
                        assert page.get_by_role('button',name='昂丹司琼科研证据链示例').bounding_box()['y'] < page.get_by_label('科研问题').bounding_box()['y']
                        page.get_by_label('上传论文 PDF').set_input_files({'name':'sample.pdf','mimeType':'application/pdf','buffer':raw})
                        page.get_by_label('科研问题').fill('What was the sample size?')
                        page.get_by_role('button',name='发送分析').click()
                        page.get_by_text('The sample size was 20 participants.',exact=True).wait_for()
                        page.get_by_role('button',name='查看原文',exact=False).click()
                        page.locator('.page canvas[data-ready="true"]').wait_for();page.locator('.page .mark').wait_for()
                        browser.close()
                    print('PASS: browser upload, analysis and PDF highlight')
                if args.live_fixed:
                    fixed,fixed_headers=create('fixed');code,_=request_json(fixed+'/start','POST',{},fixed_headers);assert code==200
                    deadline=time.monotonic()+180;pdf_event=None
                    while time.monotonic()<deadline:
                        _,state=request_json(fixed,headers=fixed_headers)
                        pdf_event=next((e for e in state.get('events',[]) if e.get('stage')=='pdf' and e.get('status') in ('completed','failed')),None)
                        if pdf_event or state.get('status')=='failed':break
                        time.sleep(1)
                    assert pdf_event and pdf_event['status']=='completed',state
                    assert pdf_event['output']['source']=='PMC 开放数据下载',pdf_event
                    print('PASS: fixed-case first online PMC PDF download and identity/hash check')
            finally:
                proc.terminate()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
                model.shutdown();thread.join(timeout=5)


if __name__=='__main__':main()
