"""FastAPI migration candidate; run on loopback with python api.py."""
import asyncio
import hashlib
import json
import threading
import uuid
from contextlib import asynccontextmanager
from urllib.parse import unquote

import fitz
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import app as core
from workflow_router import plan_workflow
from case_repository import load_approved_case_sets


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
api.mount('/pdfjs', StaticFiles(directory=DIST / 'pdfjs', check_dir=False), name='pdfjs-resources')


@api.get('/')
@api.get('/workspace')
def index():
    built = DIST / 'index.html'
    return FileResponse(built if built.is_file() else core.ROOT / 'index.html')


@api.get('/health')
def health():
    return {'status': 'ok', 'schema_version': core.SCHEMA_VERSION}


@api.get('/workflow/case-sets')
def case_sets():
    available = load_approved_case_sets(core.ROOT / 'cases')
    return [{'id': key, 'title': item['title'], 'source_url': item['source_url'],
             'version': item['version_sha256'], 'notice': '预存案例，未执行实时预测'}
            for key, item in available.items()]


def session_context(db, session_id):
    if not core.is_id(session_id):
        raise HTTPException(404)
    row = db.execute('SELECT context FROM workflow_sessions WHERE id=?', (session_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return json.loads(row[0])


async def session_payload(request):
    try:
        raw = await request.body()
        if len(raw) > 10000:
            raise ValueError()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail='请求格式无效')


def require_session_revision(db, session_id, data):
    expected = data.get('expected_revision')
    if type(expected) is not int or expected < 0:
        raise HTTPException(status_code=400, detail='缺少有效的会话版本')
    row = db.execute('SELECT revision FROM workflow_session_revisions WHERE id=?', (session_id,)).fetchone()
    if not row or row[0] != expected:
        raise HTTPException(status_code=409, detail='会话已变更，请重新确认操作')
    return expected


def require_confirmed_proposal(db, session_id, revision, path):
    proposal = db.execute('SELECT path,confirmed FROM workflow_session_proposals WHERE session_id=? AND revision=?',
                          (session_id, revision)).fetchone()
    if proposal:
        if path != json.loads(proposal[0]):
            raise HTTPException(status_code=409, detail='路径已变更，请重新解析请求')
        if not proposal[1]:
            raise HTTPException(status_code=409, detail='请先确认本次检索主题')


@api.post('/workflow/sessions')
def create_workflow_session():
    session_id = str(uuid.uuid4())
    context = {}
    with core.connect() as db:
        db.execute('INSERT INTO workflow_sessions(id,context) VALUES (?,?)', (session_id, '{}'))
        db.execute('INSERT INTO workflow_session_revisions(id,revision) VALUES (?,0)', (session_id,))
    return {'session_id': session_id, 'context': context, 'revision': 0}


@api.get('/workflow/sessions/{session_id}')
def get_workflow_session(session_id: str):
    with core.connect() as db:
        db.execute('BEGIN')
        context = session_context(db, session_id)
        revision = db.execute('SELECT revision FROM workflow_session_revisions WHERE id=?', (session_id,)).fetchone()
        if not revision:
            raise HTTPException(409, detail='会话版本不可用，请重新创建会话')
        return {'session_id': session_id, 'context': context, 'revision': revision[0]}


@api.post('/workflow/sessions/{session_id}/query')
async def set_workflow_query(session_id: str, request: Request):
    data = await session_payload(request)
    query = data.get('query')
    if not isinstance(query, str) or not query.strip() or len(query) > 200:
        return JSONResponse({'error': '检索主题须为 1 至 200 字'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        context = {'query': query.strip()}
        db.execute('UPDATE workflow_sessions SET context=? WHERE id=?', (json.dumps(context, ensure_ascii=False), session_id))
        db.execute('UPDATE workflow_session_revisions SET revision=revision+1 WHERE id=?', (session_id,))
    return {'session_id': session_id, 'context': context, 'revision': revision + 1}


@api.post('/workflow/sessions/{session_id}/interpret')
async def interpret_workflow_session(session_id: str, request: Request):
    data = await session_payload(request)
    with core.connect() as db:
        db.execute('BEGIN')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
    from workflow_agent import interpret_question, propose_path
    result = await asyncio.to_thread(interpret_question, data.get('question'), context, propose_path,
                                     load_approved_case_sets(core.ROOT / 'cases'))
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('SELECT revision FROM workflow_session_revisions WHERE id=?', (session_id,)).fetchone()
        if not current or current[0] != revision:
            return {'status': 'stale_context', 'reason': '会话已切换，请重新提出请求。'}
        next_revision = revision + 1
        db.execute('UPDATE workflow_session_revisions SET revision=? WHERE id=?', (next_revision, session_id))
        db.execute('DELETE FROM workflow_session_proposals WHERE session_id=?', (session_id,))
        if result.get('status') == 'proposed' and result.get('query_confirmation_required'):
            db.execute('INSERT INTO workflow_session_proposals(session_id,revision,path,suggested_query,change_requested,confirmed) VALUES (?,?,?,?,?,0)',
                       (session_id, next_revision, json.dumps(result['path']), result.get('suggested_query'), int(result.get('topic_change_requested', False))))
    return {**result, 'revision': next_revision}


@api.post('/workflow/sessions/{session_id}/confirm-query')
async def confirm_workflow_query(session_id: str, request: Request):
    data = await session_payload(request)
    mode = data.get('mode')
    if mode not in ('suggested', 'current'):
        return JSONResponse({'error': '请选择建议主题或当前主题'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        proposal = db.execute('SELECT path,suggested_query,change_requested FROM workflow_session_proposals WHERE session_id=? AND revision=?',
                              (session_id, revision)).fetchone()
        if not proposal:
            return JSONResponse({'error': '没有待确认的主题提议'}, status_code=409)
        if mode == 'suggested':
            query = proposal[1]
            if not query or (proposal[2] and query == context.get('query')):
                return JSONResponse({'error': '无法确认新主题，请手动设置'}, status_code=400)
            if query != context.get('query'):
                context = {'query': query}
        else:
            if proposal[2]:
                return JSONResponse({'error': '请求涉及换题，请确认新主题'}, status_code=400)
            if not context.get('query'):
                return JSONResponse({'error': '当前没有可沿用的主题'}, status_code=400)
        new_revision = revision + 1
        db.execute('UPDATE workflow_sessions SET context=? WHERE id=?', (json.dumps(context, ensure_ascii=False), session_id))
        db.execute('UPDATE workflow_session_revisions SET revision=? WHERE id=?', (new_revision, session_id))
        db.execute('UPDATE workflow_session_proposals SET revision=?,confirmed=1 WHERE session_id=?', (new_revision, session_id))
    return {'session_id': session_id, 'context': context, 'revision': new_revision}


@api.post('/workflow/sessions/{session_id}/list')
async def set_workflow_list(session_id: str, request: Request):
    data = await session_payload(request)
    if not isinstance(data, dict) or type(data.get('run_id')) is not int:
        return JSONResponse({'error': '检索列表无效'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        row = db.execute('SELECT query FROM runs WHERE id=?', (data['run_id'],)).fetchone()
        if not row:
            return JSONResponse({'error': '检索列表不存在'}, status_code=400)
        context = {'active_run_id': data['run_id'], 'query': row[0]}
        db.execute('UPDATE workflow_sessions SET context=? WHERE id=?', (json.dumps(context, ensure_ascii=False), session_id))
        db.execute('UPDATE workflow_session_revisions SET revision=revision+1 WHERE id=?', (session_id,))
    return {'session_id': session_id, 'context': context, 'revision': revision + 1}


@api.post('/workflow/sessions/{session_id}/select')
async def select_workflow_paper(session_id: str, request: Request):
    data = await session_payload(request)
    if not isinstance(data, dict) or not isinstance(data.get('pmid'), str):
        return JSONResponse({'error': '选文无效'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        active = context.get('active_run_id')
        if type(active) is not int or type(data.get('run_id')) is not int or data['run_id'] != active:
            return JSONResponse({'error': '选文不属于当前列表'}, status_code=400)
        try:
            core.find_selected(str(active), data['pmid'])
        except ValueError:
            return JSONResponse({'error': '选文不属于当前列表'}, status_code=400)
        context = {'active_run_id': active, 'selected_run_id': active, 'query': context['query'], 'pmid': data['pmid']}
        db.execute('UPDATE workflow_sessions SET context=? WHERE id=?', (json.dumps(context, ensure_ascii=False), session_id))
        db.execute('UPDATE workflow_session_revisions SET revision=revision+1 WHERE id=?', (session_id,))
    return {'session_id': session_id, 'context': context, 'revision': revision + 1}


@api.post('/workflow/sessions/{session_id}/document')
async def set_workflow_document(session_id: str, request: Request):
    data = await session_payload(request)
    if not isinstance(data, dict) or not isinstance(data.get('document_id'), str) or type(data.get('expected_revision')) is not int:
        return JSONResponse({'error': '全文无效'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        if data.get('independent') is True:
            context = {}
        elif context.get('query') and not context.get('pmid'):
            return JSONResponse({'error': '当前主题尚未选文，请先选择论文或明确选择独立全文。'}, status_code=400)
        candidate = {**context, 'document_id': data['document_id']}
        try:
            core.resolve_saved_document(candidate)
        except core.DocumentContextError as exc:
            return JSONResponse({'error': str(exc)}, status_code=400)
        db.execute('UPDATE workflow_sessions SET context=? WHERE id=?', (json.dumps(candidate, ensure_ascii=False), session_id))
        db.execute('UPDATE workflow_session_revisions SET revision=revision+1 WHERE id=?', (session_id,))
    return {'session_id': session_id, 'context': candidate, 'revision': revision + 1}


@api.post('/workflow/sessions/{session_id}/case')
async def set_workflow_case(session_id: str, request: Request):
    data = await session_payload(request)
    case_set_id, compound, condition, target = data.get('case_set_id'), data.get('compound'), data.get('condition'), data.get('target')
    available = load_approved_case_sets(core.ROOT / 'cases')
    if not isinstance(case_set_id, str) or case_set_id not in available or any(
        not isinstance(value, str) or not value.strip() or len(value) > 200 for value in (compound, condition)
    ) or (target is not None and (not isinstance(target, str) or len(target) > 200)):
        return JSONResponse({'error': '请选择有效案例并填写化合物及疾病或表型'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        context = {**context, 'case_set_id': case_set_id, 'case_set_version': available[case_set_id]['version_sha256'],
                   'compound': compound.strip(), 'target': (target or '').strip(), 'condition': condition.strip()}
        db.execute('UPDATE workflow_sessions SET context=? WHERE id=?', (json.dumps(context, ensure_ascii=False), session_id))
        db.execute('UPDATE workflow_session_revisions SET revision=revision+1 WHERE id=?', (session_id,))
    return {'session_id': session_id, 'context': context, 'revision': revision + 1}


@api.post('/workflow/sessions/{session_id}/plan')
async def plan_workflow_session(session_id: str, request: Request):
    data = await session_payload(request)
    with core.connect() as db:
        db.execute('BEGIN')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        require_confirmed_proposal(db, session_id, revision, data.get('path'))
    if not isinstance(data, dict):
        return JSONResponse({'error': '请求格式无效'}, status_code=400)
    result = plan_workflow(data.get('path'), context, load_approved_case_sets(core.ROOT / 'cases'))
    if result.get('status') != 'clarification' and context.get('document_id') and any(stage in result.get('path', []) for stage in ('B', 'C')):
        try:
            core.resolve_saved_document(context)
        except core.DocumentContextError as exc:
            return {'status': 'needs_input' if exc.missing else 'clarification', 'reason': str(exc)}
    return result


@api.post('/workflow/plan')
async def workflow_plan(request: Request):
    try:
        raw = await request.body()
        if len(raw) > 10000:
            raise ValueError('请求过长')
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get('context', {}), dict):
            raise ValueError('请求格式无效')
        context = data.get('context', {})
        result = plan_workflow(data.get('path'), context, load_approved_case_sets(core.ROOT / 'cases'))
        if result['status'] == 'clarification':
            return result
        if ('B' in result.get('path', []) or 'C' in result.get('path', [])) and context.get('document_id'):
            try:
                core.resolve_saved_document(context)
            except core.DocumentContextError as exc:
                if not exc.missing:
                    return {'status': 'clarification', 'reason': str(exc)}
                return {'status': 'needs_input', 'next_stage': 'B' if 'B' in result['path'] else 'C',
                        'missing': ['document_id'], 'reason': str(exc)}
        if result['status'] == 'needs_input':
            return result
        selected_run = context.get('selected_run_id')
        if selected_run is not None:
            try:
                core.find_selected(str(selected_run), str(context.get('pmid', '')))
            except ValueError:
                return {'status': 'clarification', 'reason': '选文不存在或不属于当前检索列表，请重新选择。'}
        return result
    except (ValueError, TypeError, json.JSONDecodeError):
        return JSONResponse({'error': '请求格式无效'}, status_code=400)


@api.post('/workflow/execute')
async def workflow_execute(request: Request):
    """Experimental explicit-path execution; request IDs prevent blind retries."""
    try:
        raw = await request.body()
        if len(raw) > 10000:
            raise ValueError('请求过长')
        data = json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError):
        return JSONResponse({'error': '请求格式无效'}, status_code=400)
    return await execute_workflow_request(data)


async def execute_workflow_request(data, continue_check=None):
    try:
        if not isinstance(data, dict) or not isinstance(data.get('context'), dict):
            raise ValueError('请求格式无效')
        request_id = data.get('request_id')
        if not isinstance(request_id, str) or not core.is_id(request_id):
            raise ValueError('请求编号无效')
        fingerprint = hashlib.sha256(json.dumps({'path': data.get('path'), 'context': data['context']},
                                                sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        with core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT r.status,r.result,f.digest FROM workflow_requests r LEFT JOIN workflow_request_fingerprints f ON f.id=r.id WHERE r.id=?', (request_id,)).fetchone()
            if row:
                if row[2] != fingerprint:
                    return JSONResponse({'error': '请求编号已用于其他输入'}, status_code=409)
                if row[0] == 'completed':
                    return json.loads(row[1])
                return JSONResponse({'error': '请求已存在且结果尚未确认，请勿重复提交'}, status_code=409)
            db.execute('INSERT INTO workflow_requests(id,status) VALUES (?,?)', (request_id, 'running'))
            db.execute('INSERT INTO workflow_request_fingerprints(id,digest) VALUES (?,?)', (request_id, fingerprint))
            snapshot_keys = ('query', 'pmid', 'document_id', 'compound', 'target', 'condition', 'case_set_id', 'case_set_version',
                             'active_run_id', 'selected_run_id')
            snapshot = {key: data['context'][key] for key in snapshot_keys if key in data['context']
                        and isinstance(data['context'][key], (str, int)) and not isinstance(data['context'][key], bool)}
            path = data.get('path')
            if not isinstance(path, list) or not all(isinstance(stage, str) for stage in path):
                path = []
            db.execute('INSERT INTO workflow_request_snapshots(id,snapshot) VALUES (?,?)',
                       (request_id, json.dumps({'path': path, 'context': snapshot}, ensure_ascii=False)))
        try:
            from workflow_agent import execute_workflow, local_tools
            def on_event(stage, status, elapsed):
                core.record_workflow_event(request_id, stage, status, elapsed)
            case_sets = load_approved_case_sets(core.ROOT / 'cases')
            result = await asyncio.to_thread(execute_workflow, data.get('path'), data['context'], local_tools(case_sets), case_sets, core.resolve_saved_document, continue_check, on_event)
        except Exception:
            result = {'status': 'failed', 'reason': '工作流执行失败，请检查材料或服务。'}
        with core.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            seq = db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM workflow_request_events WHERE request_id=?', (request_id,)).fetchone()[0]
            db.execute('INSERT INTO workflow_request_events(request_id,seq,stage,status,elapsed_ms) VALUES (?,?,?,?,NULL)',
                       (request_id, seq, 'workflow', result.get('status', 'failed')))
            db.execute('UPDATE workflow_requests SET status=?,result=? WHERE id=?',
                       ('completed', json.dumps(result, ensure_ascii=False), request_id))
        return result
    except (ValueError, TypeError, json.JSONDecodeError):
        return JSONResponse({'error': '请求格式无效'}, status_code=400)


@api.post('/workflow/sessions/{session_id}/execute')
async def execute_workflow_session(session_id: str, request: Request):
    data = await session_payload(request)
    request_id = data.get('request_id')
    if not isinstance(request_id, str) or not core.is_id(request_id):
        return JSONResponse({'error': '请求编号无效'}, status_code=400)
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        context = session_context(db, session_id)
        revision = require_session_revision(db, session_id, data)
        require_confirmed_proposal(db, session_id, revision, data.get('path'))
        existing = db.execute('SELECT session_id,revision FROM workflow_session_requests WHERE request_id=?', (request_id,)).fetchone()
        if existing and existing != (session_id, revision):
            return JSONResponse({'error': '请求编号属于其他会话或旧版本'}, status_code=409)
        if not existing:
            db.execute('INSERT INTO workflow_session_requests(request_id,session_id,revision) VALUES (?,?,?)',
                       (request_id, session_id, revision))
    context['_session_id'] = session_id
    context['_session_revision'] = revision
    def still_current():
        with core.connect() as db:
            row = db.execute('SELECT revision FROM workflow_session_revisions WHERE id=?', (session_id,)).fetchone()
        return bool(row and row[0] == revision)
    result = await execute_workflow_request({'request_id': data.get('request_id'), 'path': data.get('path'), 'context': context}, still_current)
    if isinstance(result, Response):
        return result
    with core.connect() as db:
        current_revision = db.execute('SELECT revision FROM workflow_session_revisions WHERE id=?', (session_id,)).fetchone()
    if not current_revision or current_revision[0] != revision:
        return {'status': 'stale_context', 'reason': '会话已切换，完成结果仅保留在历史中，请重新选择。'}
    return result


@api.get('/workflow/sessions/{session_id}/history')
def workflow_session_history(session_id: str):
    with core.connect() as db:
        session_context(db, session_id)
        rows = db.execute('SELECT s.request_id,s.revision,s.created,r.status,r.result FROM workflow_session_requests s '
                          'LEFT JOIN workflow_requests r ON r.id=s.request_id WHERE s.session_id=? ORDER BY s.rowid DESC LIMIT 50',
                          (session_id,)).fetchall()
    history = []
    for request_id, revision, created, status, raw in rows:
        result = json.loads(raw) if raw else {}
        reason = result.get('reason') or ('需要补充：' + '、'.join(result.get('missing', [])) if result.get('missing') else '')
        history.append({'request_id': request_id, 'revision': revision, 'created': created,
                        'status': status or 'not_started', 'outcome': result.get('status'),
                        'path': result.get('path', []), 'reason': reason})
    return history


@api.post('/workflow/interpret')
async def workflow_interpret(request: Request):
    """Request a non-executing path proposal; question is sent to the model."""
    try:
        raw = await request.body()
        if len(raw) > 10000:
            raise ValueError('请求过长')
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get('context', {}), dict):
            raise ValueError('请求格式无效')
        from workflow_agent import interpret_question, propose_path
        return await asyncio.to_thread(interpret_question, data.get('question'), data.get('context', {}), propose_path,
                                       load_approved_case_sets(core.ROOT / 'cases'))
    except (ValueError, TypeError, json.JSONDecodeError):
        return JSONResponse({'error': '请求格式无效'}, status_code=400)


@api.get('/workflow/executions/{request_id}')
def workflow_execution(request_id: str):
    if not core.is_id(request_id):
        raise HTTPException(404)
    with core.connect() as db:
        row = db.execute('SELECT r.status,r.result,s.snapshot FROM workflow_requests r LEFT JOIN workflow_request_snapshots s ON s.id=r.id WHERE r.id=?', (request_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return {'status': row[0], 'result': json.loads(row[1]) if row[1] else None,
            'snapshot': json.loads(row[2]) if row[2] else None}


@api.get('/workflow/executions/{request_id}/events')
async def workflow_execution_events(request_id: str, request: Request):
    if not core.is_id(request_id):
        raise HTTPException(404)
    try:
        after = int(request.headers.get('last-event-id', '0'))
        if after < 0:
            raise ValueError()
    except ValueError:
        return JSONResponse({'error': '事件序号无效'}, status_code=400)
    with core.connect() as db:
        if not db.execute('SELECT 1 FROM workflow_requests WHERE id=?', (request_id,)).fetchone():
            raise HTTPException(404)
    async def stream():
        cursor = after
        while True:
            for event in core.workflow_events(request_id, cursor):
                cursor = event['seq']
                yield ('id: %d\ndata: %s\n\n' % (cursor, json.dumps(event, ensure_ascii=False))).encode()
                if event['stage'] == 'workflow':
                    return
            with core.connect() as db:
                row = db.execute('SELECT status FROM workflow_requests WHERE id=?', (request_id,)).fetchone()
            if not row:
                return
            if row[0] == 'completed':
                if core.workflow_events(request_id, cursor):
                    continue
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(.2)
    return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache'})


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
        report = core.prepare_report_for_display(json.loads(raw))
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


@api.get('/document/{doc_id}')
def document(doc_id: str):
    if not core.is_id(doc_id):
        raise HTTPException(404)
    path = core.DATA / (doc_id + '.pdf')
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type='application/pdf')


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


@api.post('/open-pdf')
async def open_pdf(request: Request):
    from open_access import fetch_open_pdf, OpenAccessUnavailable
    try:
        data = await session_payload(request)
        run_id, pmid = data.get('run_id'), data.get('pmid')
        if type(run_id) is not int or not isinstance(pmid, str):
            raise ValueError('请选择有效的检索结果')
        core.find_selected(str(run_id), pmid)
        raw, version = await asyncio.to_thread(fetch_open_pdf, pmid)
        return Response(raw, media_type='application/pdf', headers={'X-PMC-Version': version})
    except OpenAccessUnavailable as exc:
        return JSONResponse({'error': str(exc)}, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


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
                if event['stage'] == 'execution' and event['status'] in ('completed', 'failed', 'cancelled'):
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


@api.post('/executions/{run_id}/cancel')
def cancel(run_id: str):
    try:
        return {'status': core.cancel_execution(run_id)}
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


@api.post('/executions/{run_id}/retry-plan')
async def retry_plan(run_id: str, request: Request):
    """Preview failed batches for the exact PDF; does not invoke the model."""
    try:
        if not core.is_id(run_id):
            raise ValueError('执行记录无效')
        size = int(request.headers.get('content-length', '0'))
        if size <= 0 or size > 20 * 1024 * 1024:
            raise ValueError('PDF 大小须在 20 MB 以内')
        raw = await request.body()
        if len(raw) != size or not raw.startswith(b'%PDF-'):
            raise ValueError('请选择有效的 PDF')
        pages = await asyncio.to_thread(core.extract_pages, raw)
        result = await asyncio.to_thread(core.prepare_failed_batch_retry, run_id, pages, raw)
        return {**result, 'notice': '仅预览可重试批次，未调用模型；结果未知批次不会自动重试。'}
    except (ValueError, OSError, RuntimeError) as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


if __name__ == '__main__':
    uvicorn.run(api, host='127.0.0.1', port=8766)
