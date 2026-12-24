"""Standalone fixed-case visitor service; it never mounts private app routes."""
from pathlib import Path
import asyncio
import fcntl
import hashlib
import json
import os
import secrets
import tempfile
import threading
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT=Path(__file__).resolve().parent
DIST=ROOT/'frontend'/'dist'
DATA=Path(os.environ.get('DEMO_DATA_DIR',str(ROOT/'demo_data'))).resolve()
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.mount('/assets',StaticFiles(directory=DIST/'assets',check_dir=False),name='assets')
app.mount('/pdfjs',StaticFiles(directory=DIST/'pdfjs',check_dir=False),name='pdfjs')


def atomic_write(path, raw):
    DATA.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=DATA,prefix='.demo-')
    try:
        with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def read_record(name):
    try:
        data=json.loads((DATA/name).read_bytes())
        return data if isinstance(data,dict) else None
    except (OSError,ValueError):return None


@app.on_event('startup')
def recover_visitor_runs():
    from demo_runs import update, _valid_id, _read
    folder=DATA/'runs'
    if not folder.is_dir():return
    with (DATA/'execution.lock').open('a+') as lock:
        try:fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        for entry in folder.iterdir():
            if entry.is_symlink() or not entry.is_dir() or not _valid_id(entry.name):continue
            state=_read(entry/'state.json')
            if state and state.get('status') in ('queued','planning','running'):
                update(DATA,entry.name,{'status':'failed','message':'服务重启，执行已中断，请新建任务。'})
        fcntl.flock(lock.fileno(),fcntl.LOCK_UN)


@app.get('/demo/')
def index():return FileResponse(DIST/'index.html')


@app.get('/demo/api/status')
def status():
    record=read_record('live.json')
    if record and record.get('status')=='running':
        DATA.mkdir(parents=True,exist_ok=True)
        with (DATA/'execution.lock').open('a+') as check:
            try:
                fcntl.flock(check.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:pass
            else:
                # A worker can publish completion between the first read and
                # acquiring the lock. Re-read before marking it interrupted.
                record=read_record('live.json') or record
                if record.get('status')=='running':
                    record.update(status='failed',message='服务重启，执行已中断；可重新开始或查看历史回放。')
                    atomic_write(DATA/'live.json',json.dumps(record,ensure_ascii=False).encode())
                fcntl.flock(check.fileno(),fcntl.LOCK_UN)
    return record if record else {'status':'idle','message':'选择开始分析后运行固定案例。'}


@app.post('/demo/api/start')
async def start(request:Request):
    if request.headers.get('content-length','').isdigit() and int(request.headers['content-length'])>32:
        return JSONResponse({'error':'请求过长。'},status_code=413)
    raw=b''
    async for chunk in request.stream():
        raw+=chunk
        if len(raw)>32:
            return JSONResponse({'error':'请求过长。'},status_code=413)
    if raw.strip() not in (b'',b'{}'):
        return JSONResponse({'error':'仅支持预设演示，不接受自定义输入。'},status_code=400)
    DATA.mkdir(parents=True,exist_ok=True)
    lock=(DATA/'execution.lock').open('a+')
    try:fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close();return JSONResponse({'status':'running','message':'固定案例正在执行，请等待结果。'},status_code=409)
    atomic_write(DATA/'live.json',json.dumps({'status':'running','events':[]},ensure_ascii=False).encode())
    def worker():
        from demo_pipeline import run
        def publish(result):atomic_write(DATA/'live.json',json.dumps(result,ensure_ascii=False).encode())
        def save_pdf(raw):atomic_write(DATA/'source.pdf',raw)
        def load_pdf():
            try:return (DATA/'source.pdf').read_bytes()
            except OSError:return None
        try:run(publish,save_pdf,load_pdf)
        except Exception:
            record=read_record('live.json') or {'events':[]}
            record.update(status='failed',message='执行未完成，请查看失败步骤或历史回放。')
            publish(record)
        finally:fcntl.flock(lock.fileno(),fcntl.LOCK_UN);lock.close()
    threading.Thread(target=worker,daemon=True).start()
    return {'status':'running'}


def run_visitor(run_id,mode,prompt):
    from demo_runs import update
    DATA.mkdir(parents=True,exist_ok=True)
    lock=(DATA/'execution.lock').open('a+')
    try:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close();update(DATA,run_id,{'status':'failed','message':'当前已有任务执行，请稍后新建任务。'});return
    try:
        if mode=='image':
            from demo_images import process
            from demo_runs import _read
            state=_read(DATA/'runs'/run_id/'state.json')
            def publish_image(value):
                if prompt and value.get('status') in ('completed','failed') and (value.get('image_report') or any(e.get('stage')=='image_analysis' for e in value.get('events',[]))):
                    value={**value,'status':'running','message':'截图识别结束，正在判断其他请求。'}
                update(DATA,run_id,value)
            process(DATA/'runs'/run_id,state,publish_image)
            state=_read(DATA/'runs'/run_id/'state.json') or {}
            # OCR failure must never trigger model or research calls.
            if prompt and state.get('image_report'):
                from demo_planner import plan
                update(DATA,run_id,{'status':'planning','message':'正在判断是否需要额外科研工具。'})
                route=plan(prompt)
                original_events=state.get('events',[])
                image_failed=not any(e.get('stage')=='image_analysis' and e.get('status')=='completed' for e in original_events)
                if route.get('status')=='general':
                    update(DATA,run_id,{'status':'partial' if image_failed else 'completed',
                        'message':'截图分析未完成。' if image_failed else '截图分析完成；未调用科研工具，结果需人工核对。'})
                elif route.get('status')!='ready':
                    update(DATA,run_id,{'status':'partial','plan':route,
                        'message':'截图已识别；其他请求未执行：'+route.get('reason','请明确需求。')})
                else:
                    stages=[stage for stage in route['tools'] if stage in ('A','C')]
                    missing_fulltext='B' in route['tools']
                    if stages:
                        from demo_free import run as run_free
                        restricted={**route,'tools':stages,'requires_document':False}
                        def publish_image_tools(value):
                            merged={**value,'events':original_events+value.get('events',[]),'plan':route}
                            if value.get('status')!='running' and (image_failed or missing_fulltext):
                                merged.update(status='partial',message='截图分析或全文精读未完成；已执行步骤可查看。截图未绑定检索论文。')
                            elif value.get('status')!='running':
                                merged['message']=value.get('message','')+' 截图未绑定检索论文，预测和截图关系需人工核对。'
                            update(DATA,run_id,merged)
                        run_free(restricted,publish_image_tools,lambda _:None)
                    else:
                        update(DATA,run_id,{'status':'partial' if missing_fulltext or image_failed else 'completed','plan':route,
                            'message':'截图已识别；完整论文精读需另行提供 PDF，截图不能代表全文。' if missing_fulltext else '截图分析完成。'})
        elif mode=='free':
            from demo_planner import plan
            update(DATA,run_id,{'status':'planning','message':'正在解析问题。'})
            result=plan(prompt)
            if result['status']=='general':
                import time
                from demo_general import answer
                event={'stage':'general','title':'通用模型回答','status':'running','source':'已配置模型，未调用科研工具'}
                update(DATA,run_id,{'status':'running','message':'正在生成通用回答。','events':[event]})
                start=time.monotonic()
                try:
                    value=answer(prompt)
                    event.update(status='completed',elapsed_ms=round((time.monotonic()-start)*1000))
                    update(DATA,run_id,{'status':'completed','message':'通用回答，未调用科研工具；内容需自行核实。','general_answer':value,'events':[event]})
                except Exception:
                    event.update(status='failed',error='通用模型暂不可用，请稍后重试。')
                    update(DATA,run_id,{'status':'failed','message':'通用回答未完成。','events':[event]})
            elif result['status']!='ready':
                update(DATA,run_id,{'status':result['status'],'message':result.get('reason','请补充信息。'),'plan':result})
            else:
                from demo_free import run as run_free
                folder=DATA/'runs'/run_id
                def save_free_pdf(raw):
                    fd,tmp=tempfile.mkstemp(prefix='.pdf-',dir=folder)
                    try:
                        with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
                        os.replace(tmp,folder/'document.pdf')
                    finally:
                        if os.path.exists(tmp):os.unlink(tmp)
                    update(DATA,run_id,{'document_sha256':hashlib.sha256(raw).hexdigest()})
                def publish_free(value):
                    if value.get('status')=='partial' and value.get('selected') and 'B' in result['tools']:
                        value={**value,'status':'running','message':'已核验全文，正在准备精读。'}
                    update(DATA,run_id,value)
                outcome=run_free(result,publish_free,save_free_pdf)
                if 'B' in result['tools'] and outcome.get('selected'):
                    execute_reading(run_id,outcome['selected'])
        else:
            from demo_pipeline import run
            folder=DATA/'runs'/run_id
            def publish(value):
                allowed={k:v for k,v in value.items() if k not in ('request_id','mode','prompt','created_at','version','token_hash','fingerprint')}
                update(DATA,run_id,allowed)
            def save_pdf(raw):
                path=folder/'document.pdf'
                fd,tmp=tempfile.mkstemp(prefix='.pdf-',dir=folder)
                try:
                    with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
                    os.replace(tmp,path)
                finally:
                    if os.path.exists(tmp):os.unlink(tmp)
                update(DATA,run_id,{'document_sha256':hashlib.sha256(raw).hexdigest()})
            def load_pdf():
                for path in (folder/'document.pdf',DATA/'source.pdf'):
                    try:return path.read_bytes()
                    except OSError:continue
                return None
            run(publish,save_pdf,load_pdf)
    except Exception:
        update(DATA,run_id,{'status':'failed','message':'执行未完成，请查看失败步骤。'})
    finally:
        fcntl.flock(lock.fileno(),fcntl.LOCK_UN);lock.close()


def execute_reading(run_id,selected):
    from demo_runs import _read,update
    from demo_free import analyze_document
    folder=DATA/'runs'/run_id
    state=_read(folder/'state.json') or {}
    events=list(state.get('events',[]))
    event={'stage':'reading','title':'论文精读','status':'running','source':'任务内 PDF','input':{'pmid':selected.get('pmid') if selected else None}}
    events.append(event);update(DATA,run_id,{'status':'running','message':'正在精读全文提取内容。','events':events})
    start=__import__('time').monotonic()
    try:
        raw=(folder/'document.pdf').read_bytes()
        current=_read(folder/'state.json') or {}
        if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(),current.get('document_sha256','')):raise ValueError('全文文件校验失败')
        question=current.get('prompt','') if current.get('mode')=='pdf' else ''
        report=analyze_document(raw,selected,question) if question else analyze_document(raw,selected)
        event.update(status='completed',elapsed_ms=round((__import__('time').monotonic()-start)*1000),output={'findings_count':len(report['findings']),'scope':report['scope']})
        missing=any(e.get('status')=='failed' for e in events)
        changes={'events':events,'report':report}
        if 'C' in current.get('plan',{}).get('tools',[]):
            if current.get('prediction') and current.get('structure'):
                from demo_evidence import compare
                comparison=compare(report,current['structure'],current['prediction'])
                events.append({'stage':'comparison','title':'证据对照','status':'completed','output':comparison,
                               'source':'任务内已核验引文与预测结果'})
                changes['comparison']=comparison
                status='partial' if missing else 'completed';message='分析已完成；证据关联与结论仍需人工核对。'
            else:status='partial';message='精读已完成，预测未完成。'
        else:status='partial' if missing else 'completed';message='精读完成；结论需人工核对。'
        update(DATA,run_id,{**changes,'status':status,'message':message})
    except Exception:
        event.update(status='failed',error='精读失败或未获得可核对引文，请检查全文和模型服务。',elapsed_ms=round((__import__('time').monotonic()-start)*1000))
        update(DATA,run_id,{'status':'partial','message':'精读未完成，其他已完成步骤仍可查看。','events':events})


@app.post('/demo/api/runs/{run_id}/document')
async def upload_visitor_document(run_id:str,request:Request):
    from demo_runs import get,attach
    from demo_free import validate_uploaded_pdf
    token=request.headers.get('X-Run-Token');state=get(DATA,run_id,token)
    if not state:return JSONResponse({'error':'任务不存在或不可访问'},status_code=404)
    version=request.headers.get('X-Run-Version','');pmid=request.headers.get('X-Pmid','')
    if not version.isascii() or not version.isdigit():return JSONResponse({'error':'缺少有效任务版本'},status_code=400)
    plan=state.get('plan',{});paper=None
    if pmid:
        paper=next((entry['paper'] for entry in state.get('candidates',[]) if entry.get('paper',{}).get('pmid')==pmid),None)
        if not paper or (plan.get('pmid') and plan['pmid']!=pmid):return JSONResponse({'error':'选文不属于当前任务'},status_code=400)
    elif not plan.get('requires_document'):return JSONResponse({'error':'请先选择当前任务中的论文'},status_code=400)
    raw=b''
    async for chunk in request.stream():
        raw+=chunk
        if len(raw)>20*1024*1024:return JSONResponse({'error':'PDF 大小须在 20 MB 以内'},status_code=413)
    try:await asyncio.to_thread(validate_uploaded_pdf,raw,paper)
    except ValueError as exc:return JSONResponse({'error':str(exc)},status_code=400)
    lock=(DATA/'execution.lock').open('a+')
    try:fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close();return JSONResponse({'error':'当前已有任务执行，请稍后重试。'},status_code=409)
    try:
        new=attach(DATA,run_id,token,int(version),raw,paper)
        if not new:
            fcntl.flock(lock.fileno(),fcntl.LOCK_UN);lock.close();return JSONResponse({'error':'任务不存在或不可访问'},status_code=404)
    except (ValueError,FileExistsError) as exc:
        fcntl.flock(lock.fileno(),fcntl.LOCK_UN);lock.close();return JSONResponse({'error':str(exc)},status_code=409)
    def resume():
        try:execute_reading(run_id,paper)
        finally:fcntl.flock(lock.fileno(),fcntl.LOCK_UN);lock.close()
    threading.Thread(target=resume,daemon=True).start()
    return JSONResponse(new,headers={'Cache-Control':'no-store'})


@app.post('/demo/api/runs')
async def create_visitor_run(request:Request):
    from demo_runs import create
    raw=b''
    async for chunk in request.stream():
        raw+=chunk
        if len(raw)>8192:return JSONResponse({'error':'请求过长'},status_code=413)
    try:
        payload=json.loads(raw)
        state,credential=create(DATA,payload,request.headers.get('X-Run-Token'))
        return JSONResponse({'run':state,**({'token':credential} if credential else {})},status_code=201 if credential else 200,
                            headers={'Cache-Control':'no-store'})
    except FileExistsError:return JSONResponse({'error':'任务编号已使用'},status_code=409)
    except (ValueError,UnicodeError,json.JSONDecodeError):return JSONResponse({'error':'请求格式无效'},status_code=400)


@app.post('/demo/api/runs/{run_id}/start')
async def start_visitor_run(run_id:str,request:Request):
    from demo_runs import claim
    raw=b''
    async for chunk in request.stream():
        raw+=chunk
        if len(raw)>32:return JSONResponse({'error':'请求过长'},status_code=413)
    if raw.strip() not in (b'',b'{}'):return JSONResponse({'error':'请求格式无效'},status_code=400)
    try:state,started=claim(DATA,run_id,request.headers.get('X-Run-Token'))
    except ValueError:return JSONResponse({'error':'请先上传文件'},status_code=400)
    if not state:return JSONResponse({'error':'任务不存在或不可访问'},status_code=404,headers={'Cache-Control':'no-store'})
    if started:threading.Thread(target=run_visitor,args=(run_id,state['mode'],state['prompt']),daemon=True).start()
    return JSONResponse(state,headers={'Cache-Control':'no-store'})


@app.post('/demo/api/runs/{run_id}/images')
async def upload_visitor_image(run_id:str,request:Request):
    from demo_runs import get,attach_image
    from demo_images import validate_image
    token=request.headers.get('X-Run-Token')
    if not get(DATA,run_id,token):return JSONResponse({'error':'任务不存在或不可访问'},status_code=404)
    raw=b''
    async for chunk in request.stream():
        raw+=chunk
        if len(raw)>8*1024*1024:return JSONResponse({'error':'单张图片不能超过 8 MB'},status_code=413)
    try:
        mime=validate_image(raw)
        version=int(request.headers.get('X-Run-Version',''))
        state=attach_image(DATA,run_id,token,version,raw,mime)
        if not state:return JSONResponse({'error':'任务不存在或不可访问'},status_code=404)
        return JSONResponse(state,headers={'Cache-Control':'no-store'})
    except FileExistsError:return JSONResponse({'error':'任务已变更，请重试'},status_code=409)
    except (ValueError,TypeError):return JSONResponse({'error':'图片格式无效、尺寸过大或任务不接受上传'},status_code=400)


@app.get('/demo/api/runs/{run_id}/images/{index}')
def visitor_image(run_id:str,index:int,request:Request):
    from demo_runs import get
    state=get(DATA,run_id,request.headers.get('X-Run-Token'))
    images=state.get('images',[]) if state else []
    if index<0 or index>=len(images):return JSONResponse({'error':'图片不存在或不可访问'},status_code=404)
    path=DATA/'runs'/run_id/f'image-{index}'
    try:valid=secrets.compare_digest(hashlib.sha256(path.read_bytes()).hexdigest(),images[index]['sha256'])
    except (OSError,TypeError):valid=False
    return FileResponse(path,media_type=images[index]['mime'],headers={'Cache-Control':'no-store'}) if valid else JSONResponse({'error':'图片不存在或不可访问'},status_code=404)


@app.get('/demo/api/runs/{run_id}')
def visitor_run(run_id:str,request:Request):
    from demo_runs import get,public
    state=get(DATA,run_id,request.headers.get('X-Run-Token'))
    if not state:return JSONResponse({'error':'任务不存在或不可访问'},status_code=404,headers={'Cache-Control':'no-store'})
    return JSONResponse(public(state),headers={'Cache-Control':'no-store'})


@app.get('/demo/api/runs/{run_id}/document')
def visitor_document(run_id:str,request:Request):
    from demo_runs import get
    state=get(DATA,run_id,request.headers.get('X-Run-Token'))
    if not state or not state.get('document_sha256'):
        return JSONResponse({'error':'原文不存在或不可访问'},status_code=404,headers={'Cache-Control':'no-store'})
    path=DATA/'runs'/run_id/'document.pdf'
    try:valid=secrets.compare_digest(hashlib.sha256(path.read_bytes()).hexdigest(),state['document_sha256'])
    except (OSError,TypeError):valid=False
    return FileResponse(path,media_type='application/pdf',headers={'Cache-Control':'no-store'}) if valid else JSONResponse({'error':'原文不存在或不可访问'},status_code=404,headers={'Cache-Control':'no-store'})


@app.get('/demo/api/replay')
def replay():
    record=read_record('accepted.json')
    if not record or record.get('status')!='completed' or not verified_pdf(DATA/'accepted.pdf'):
        return JSONResponse({'status':'unavailable','message':'尚无已验收的演示录制。'},status_code=404)
    return record


def verified_pdf(path):
    try:return hashlib.sha256(path.read_bytes()).hexdigest()=='a3f5fcc2631916d60768a29aa2d1924dde59bc56e776006de5c270d2c3114440'
    except OSError:return False


@app.get('/demo/api/document')
def document():
    path=DATA/'source.pdf'
    return FileResponse(path,media_type='application/pdf') if verified_pdf(path) else JSONResponse({'error':'原文不可用'},status_code=404)


@app.get('/demo/api/replay/document')
def replay_document():
    path=DATA/'accepted.pdf'
    return FileResponse(path,media_type='application/pdf') if read_record('accepted.json') and verified_pdf(path) else JSONResponse({'error':'回放原文不可用'},status_code=404)
