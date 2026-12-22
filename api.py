"""FastAPI migration candidate; run on loopback with python api.py."""
import asyncio
import json
import threading
from contextlib import asynccontextmanager
from urllib.parse import unquote

import fitz
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import app as core


@asynccontextmanager
async def lifespan(_):
    core.load_config()
    core.connect().close()
    lock = core.acquire_server_lock()
    try:
        core.recover_interrupted_executions()
        yield
    finally:
        lock.close()


api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
DIST = core.ROOT / 'frontend' / 'dist'
api.mount('/assets', StaticFiles(directory=DIST / 'assets', check_dir=False), name='assets')


@api.get('/')
def index():
    built = DIST / 'index.html'
    return FileResponse(built if built.is_file() else core.ROOT / 'index.html')


@api.get('/health')
def health():
    return {'status': 'ok', 'schema_version': core.SCHEMA_VERSION}


@api.get('/runs')
def runs():
    with core.connect() as db:
        rows = db.execute('SELECT id,query,result,created FROM runs ORDER BY id DESC LIMIT 30').fetchall()
    return [{'id': i, 'query': q, 'result': json.loads(r), 'created': t} for i, q, r, t in rows]


@api.get('/readings')
def readings():
    with core.connect() as db:
        rows = db.execute('SELECT id,filename,report,created FROM readings ORDER BY created DESC').fetchall()
    result = []
    for i, name, raw, created in rows:
        report = json.loads(raw)
        events = core.execution_events(report.get('execution_id', ''))
        if events:
            report['events'] = events
        result.append({'id': i, 'filename': name, 'report': report, 'created': created})
    return result


@api.get('/page/{doc_id}/{page}')
def page(doc_id: str, page: int):
    if not core.is_id(doc_id):
        raise HTTPException(404)
    try:
        with fitz.open(core.DATA / (doc_id + '.pdf')) as doc:
            if not 1 <= page <= len(doc):
                raise HTTPException(404)
            return Response(doc[page - 1].get_pixmap(matrix=fitz.Matrix(1.5, 1.5)).tobytes('png'), media_type='image/png')
    except (ValueError, OSError, fitz.FileDataError):
        raise HTTPException(404)


@api.post('/search')
async def search(request: Request):
    try:
        raw = await request.body()
        if len(raw) > 10000:
            raise ValueError('请求过长')
        query = json.loads(raw).get('query', '').strip()
        if not query:
            raise ValueError('请输入检索主题')
        result = await asyncio.to_thread(core.search, query)
        with core.connect() as db:
            cursor = db.execute('INSERT INTO runs(query,result) VALUES (?,?)', (query, json.dumps(result, ensure_ascii=False)))
        return {'result': result, 'run_id': cursor.lastrowid}
    except (ValueError, KeyError, OSError, AttributeError) as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


async def upload_args(request):
    size = int(request.headers.get('content-length', '0'))
    if size <= 0 or size > 20 * 1024 * 1024:
        raise ValueError('PDF 大小须在 20 MB 以内')
    raw = await request.body()
    if len(raw) != size or not raw.startswith(b'%PDF-'):
        raise ValueError('请选择有效的 PDF')
    filename = unquote(request.headers.get('x-filename', 'document.pdf'))[:200]
    run_id, pmid = request.headers.get('x-run-id', ''), request.headers.get('x-pmid', '')
    selected = core.find_selected(run_id, pmid) if run_id or pmid else None
    return raw, filename, selected, request.headers.get('x-confirm-mismatch') == 'yes'


@api.post('/read')
async def read(request: Request):
    try:
        return await asyncio.to_thread(core.read_pdf, *(await upload_args(request)))
    except (ValueError, OSError, RuntimeError) as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


@api.post('/executions')
async def start(request: Request):
    try:
        raw, filename, selected, confirmed = await upload_args(request)
        execution_id = core.start_execution(filename, selected)
        def worker():
            try:
                core.read_pdf(raw, filename, selected, confirmed, execution_id)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()
        return JSONResponse({'execution_id': execution_id}, status_code=202)
    except (ValueError, OSError, RuntimeError) as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


@api.get('/executions/{run_id}/events')
async def events(run_id: str, request: Request):
    try:
        if not core.is_id(run_id):
            raise ValueError('无效执行记录')
        after = int(request.headers.get('last-event-id', '0'))
        if after < 0:
            raise ValueError('无效事件序号')
        with core.connect() as db:
            if not db.execute('SELECT 1 FROM execution_runs WHERE id=?', (run_id,)).fetchone():
                raise ValueError('执行记录不存在')
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)
    async def stream():
        cursor = after
        while True:
            for event in core.execution_events(run_id, cursor):
                cursor = event['seq']
                yield ('id: %d\ndata: %s\n\n' % (cursor, json.dumps(event, ensure_ascii=False))).encode()
                if event['stage'] == 'execution' and event['status'] in ('completed', 'failed'):
                    return
            with core.connect() as db:
                row = db.execute('SELECT status FROM execution_runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                return
            if row[0] != 'running':
                if core.execution_events(run_id, cursor):
                    continue
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(.2)
    return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache'})


if __name__ == '__main__':
    uvicorn.run(api, host='127.0.0.1', port=8766)
