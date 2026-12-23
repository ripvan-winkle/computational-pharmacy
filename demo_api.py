"""Standalone fixed-case visitor service; it never mounts private app routes."""
from pathlib import Path
import fcntl
import hashlib
import json
import os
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


@app.get('/demo/api/runs/{run_id}')
def visitor_run(run_id:str,request:Request):
    from demo_runs import get,public
    state=get(DATA,run_id,request.headers.get('X-Run-Token'))
    if not state:return JSONResponse({'error':'任务不存在或不可访问'},status_code=404,headers={'Cache-Control':'no-store'})
    return JSONResponse(public(state),headers={'Cache-Control':'no-store'})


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
