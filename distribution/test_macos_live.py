"""Run the fixed case with the locally configured real model in a temp data dir.

Only a short, whitelisted result summary is written; no credentials or PDF.
This development-side test is not shipped inside the submission bundle.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import load_config


def request(url,method='GET',value=None,headers=None):
    raw=json.dumps(value).encode() if value is not None else None
    req=urllib.request.Request(url,data=raw,method=method,headers={'Content-Type':'application/json',**(headers or {})})
    with urllib.request.urlopen(req,timeout=20) as response:return json.load(response)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('bundle',type=Path);parser.add_argument('output',type=Path);args=parser.parse_args()
    load_config()
    key=os.getenv('NB_API_KEY') or os.getenv('OPENAI_API_KEY')
    if not key:raise SystemExit('本机未配置模型密钥，未执行真实模型测试。')
    executable=(args.bundle/'agent-backend'/'agent-backend').resolve()
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='nb-bundle-live-') as tmp:
        root=Path(tmp);log=root/'service.log'
        env={'PATH':'/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin','DEMO_DATA_DIR':str(root/'data'),
             'NB_DEMO_PORT':str(port),'NB_API_KEY':key,'NB_API_BASE':os.getenv('NB_API_BASE','https://api.openai.com/v1'),
             'NB_MODEL':os.getenv('NB_MODEL','gpt-4o-mini'),'TESSDATA_PREFIX':'/opt/homebrew/share/tessdata'}
        with log.open('w+') as out:
            proc=subprocess.Popen([str(executable)],cwd=root,env=env,stdout=out,stderr=subprocess.STDOUT)
            try:
                base=f'http://127.0.0.1:{port}'
                for _ in range(150):
                    if proc.poll() is not None:raise RuntimeError('运行包启动失败。')
                    try:
                        with urllib.request.urlopen(base+'/demo/',timeout=2) as response:
                            if response.status==200:break
                    except (OSError,urllib.error.URLError):pass
                    time.sleep(.2)
                else:raise RuntimeError('运行包启动超时。')
                created=request(base+'/demo/api/runs','POST',{'request_id':str(uuid.uuid4()),'mode':'fixed'})
                url=base+'/demo/api/runs/'+created['run']['request_id'];headers={'X-Run-Token':created['token']}
                request(url+'/start','POST',{},headers)
                deadline=time.monotonic()+360;state={}
                while time.monotonic()<deadline:
                    state=request(url,headers=headers)
                    if state.get('status') not in ('queued','planning','running'):break
                    time.sleep(1)
                events=state.get('events',[])
                result={'status':state.get('status','timeout'),'stages':[
                    {'stage':e.get('stage'),'title':e.get('title'),'status':e.get('status'),'elapsed_ms':e.get('elapsed_ms')}
                    for e in events]}
                for event in events:
                    if event.get('status')!='completed':continue
                    output=event.get('output') or {}
                    if event.get('stage')=='pubmed':result['paper']={k:output.get(k) for k in ('pmid','title','url')}
                    elif event.get('stage')=='pdf':result['pdf']={k:output.get(k) for k in ('pmid','pmcid_version','source','sha256','pages')}
                    elif event.get('stage')=='prediction':
                        target=output.get('target');result['prediction']={'model':output.get('model'),'count':output.get('count'),
                            'target':{k:target.get(k) for k in ('target_chemblid','pref_name','organism','70%','80%','90%')} if target else None}
                    elif event.get('stage')=='analysis':result['analysis']={'scope':output.get('scope'),'findings':[
                        {'claim':f.get('claim'),'page':f.get('page'),'claim_status':f.get('claim_status')}
                        for f in output.get('findings',[])]}
                    elif event.get('stage')=='comparison':result['comparison']=output.get('interpretation')
                args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
                print('固定案例状态：',result['status'])
                print('阶段：',[(e['stage'],e['status']) for e in result['stages']])
                print('脱敏结果文件：',args.output)
                if result['status']!='completed':raise SystemExit(1)
            finally:
                proc.terminate()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()


if __name__=='__main__':main()
