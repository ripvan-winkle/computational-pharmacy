"""Visitor task storage. Task credentials never appear in URLs or responses after creation."""
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import tempfile
import time
import uuid
from pathlib import Path

MAX_AGE = 24 * 60 * 60


def _valid_id(value):
    try:return isinstance(value,str) and str(uuid.UUID(value))==value and uuid.UUID(value).version==4
    except (ValueError,AttributeError):return False


def _write(path, value):
    fd,tmp=tempfile.mkstemp(prefix='.task-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(value,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def _read(path):
    try:
        result=json.loads(path.read_text(encoding='utf-8'))
        return result if isinstance(result,dict) else None
    except (OSError,ValueError):return None


def _authenticated(state, token):
    if not isinstance(token,str) or len(token)>128 or not state:return False
    expected=state.get('token_hash','')
    return isinstance(expected,str) and secrets.compare_digest(expected,hashlib.sha256(token.encode()).hexdigest())


def public(state):
    return {key:value for key,value in state.items() if key not in ('token_hash','fingerprint')}


def _clean_finished(base:Path):
    now=time.time()
    for folder in base.iterdir():
        if folder.is_symlink() or not folder.is_dir() or not _valid_id(folder.name):continue
        state=_read(folder/'state.json')
        if not state or state.get('status') not in ('not_started','completed','failed','cancelled'):continue
        created=state.get('created_at')
        if isinstance(created,(int,float)) and now-created>MAX_AGE:
            shutil.rmtree(folder)


def create(root:Path, payload, token=None):
    if not isinstance(payload,dict) or set(payload)-{'request_id','mode','prompt'}:raise ValueError('请求格式无效')
    request_id=payload.get('request_id');mode=payload.get('mode');prompt=payload.get('prompt','')
    if not _valid_id(request_id) or mode not in ('fixed','free','image','pdf') or not isinstance(prompt,str) or len(prompt)>2000:
        raise ValueError('任务编号或输入无效')
    if mode=='free' and not prompt.strip():raise ValueError('请输入问题')
    if mode=='fixed' and prompt:raise ValueError('固定模式不接受自定义问题')
    data={'request_id':request_id,'mode':mode,'prompt':prompt.strip()}
    fingerprint=hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    base=root/'runs';base.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (base/'.create.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        _clean_finished(base)
        folder=base/request_id
        if folder.exists():
            state=_read(folder/'state.json')
            if not _authenticated(state,token) or state.get('fingerprint')!=fingerprint:raise FileExistsError('任务编号已使用')
            return public(state),None
        folder.mkdir(mode=0o700)
        credential=secrets.token_urlsafe(32)
        state={**data,'status':'not_started','message':'任务已创建，执行能力尚未接入。','created_at':time.time(),
               'version':0,'events':[],'fingerprint':fingerprint,'token_hash':hashlib.sha256(credential.encode()).hexdigest()}
        if mode=='pdf':state['plan']={'tools':['B'],'requires_document':True,'reason':'独立上传 PDF 精读'}
        try:_write(folder/'state.json',state)
        except Exception:
            folder.rmdir();raise
        return public(state),credential


def get(root:Path,run_id,token):
    if not _valid_id(run_id):return None
    state=_read(root/'runs'/run_id/'state.json')
    if not _authenticated(state,token):return None
    created=state.get('created_at')
    if not isinstance(created,(int,float)) or time.time()-created>MAX_AGE:return None
    return state


def update(root:Path,run_id,changes):
    if not _valid_id(run_id) or not isinstance(changes,dict) or set(changes)&{'token_hash','fingerprint','request_id','mode','prompt','created_at'}:
        raise ValueError('invalid update')
    folder=root/'runs'/run_id
    with (folder/'state.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        state=_read(folder/'state.json')
        if not state:raise ValueError('missing task')
        state.update(changes);state['version']=state.get('version',0)+1
        _write(folder/'state.json',state)
        return public(state)


def claim(root:Path,run_id,token):
    state=get(root,run_id,token)
    if not state:return None,False
    folder=root/'runs'/run_id
    with (folder/'state.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        state=_read(folder/'state.json')
        if not _authenticated(state,token):return None,False
        if state.get('status')!='not_started':return public(state),False
        if (state.get('mode')=='image' and not state.get('images')) or state.get('mode')=='pdf':
            raise ValueError('请先上传文件')
        state.update(status='queued',message='任务已接收。',version=state.get('version',0)+1)
        _write(folder/'state.json',state)
        return public(state),True


def attach_image(root,run_id,token,version,raw,mime):
    if not get(root,run_id,token):return None
    folder=root/'runs'/run_id
    with (folder/'state.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        state=_read(folder/'state.json')
        if not _authenticated(state,token):return None
        if type(version) is not int or version!=state.get('version'):raise FileExistsError('任务已变更')
        images=state.get('images',[])
        if state.get('mode')!='image' or state.get('status')!='not_started' or len(images)>=5:raise ValueError('当前任务不接受更多图片')
        if sum(x['size'] for x in images)+len(raw)>20*1024*1024:raise ValueError('图片总大小超过限制')
        index=len(images)
        fd,tmp=tempfile.mkstemp(prefix='.image-',dir=folder)
        try:
            with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
            os.replace(tmp,folder/f'image-{index}')
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        images.append({'index':index,'mime':mime,'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()})
        state.update(images=images,version=state['version']+1)
        _write(folder/'state.json',state)
        return public(state)


def attach(root:Path,run_id,token,version,raw,paper):
    if not get(root,run_id,token):return None
    folder=root/'runs'/run_id
    with (folder/'state.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        state=_read(folder/'state.json')
        if not _authenticated(state,token):return None
        if type(version) is not int or state.get('version')!=version:raise FileExistsError('任务已变更，请重新选择论文')
        is_free=state.get('mode')=='free' and state.get('status')=='waiting_input'
        is_pdf=state.get('mode')=='pdf' and state.get('status')=='not_started' and paper is None
        if not (is_free or is_pdf) or 'B' not in state.get('plan',{}).get('tools',[]):
            raise ValueError('当前任务不接受上传')
        fd,tmp=tempfile.mkstemp(prefix='.pdf-',dir=folder)
        try:
            with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
            os.replace(tmp,folder/'document.pdf')
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        state.update(status='queued',selected=paper,document_sha256=hashlib.sha256(raw).hexdigest(),
                     message='已接收全文，正在准备精读。',version=state['version']+1)
        _write(folder/'state.json',state)
        return public(state)
