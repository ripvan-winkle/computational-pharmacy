"""Visitor task storage. Task credentials never appear in URLs or responses after creation."""
import fcntl
import hashlib
import json
import os
import secrets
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


def create(root:Path, payload, token=None):
    if not isinstance(payload,dict) or set(payload)-{'request_id','mode','prompt'}:raise ValueError('请求格式无效')
    request_id=payload.get('request_id');mode=payload.get('mode');prompt=payload.get('prompt','')
    if not _valid_id(request_id) or mode not in ('fixed','free') or not isinstance(prompt,str) or len(prompt)>2000:
        raise ValueError('任务编号或输入无效')
    if mode=='free' and not prompt.strip():raise ValueError('请输入问题')
    if mode=='fixed' and prompt:raise ValueError('固定模式不接受自定义问题')
    data={'request_id':request_id,'mode':mode,'prompt':prompt.strip()}
    fingerprint=hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    base=root/'runs';base.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (base/'.create.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        folder=base/request_id
        if folder.exists():
            state=_read(folder/'state.json')
            if not _authenticated(state,token) or state.get('fingerprint')!=fingerprint:raise FileExistsError('任务编号已使用')
            return public(state),None
        folder.mkdir(mode=0o700)
        credential=secrets.token_urlsafe(32)
        state={**data,'status':'not_started','message':'任务已创建，执行能力尚未接入。','created_at':time.time(),
               'version':0,'events':[],'fingerprint':fingerprint,'token_hash':hashlib.sha256(credential.encode()).hexdigest()}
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
