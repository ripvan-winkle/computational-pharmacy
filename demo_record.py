"""Operator-only promotion after independent acceptance, never exposed over HTTP."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
from demo_api import atomic_write

root=Path(os.environ.get('DEMO_DATA_DIR',str(Path(__file__).resolve().parent/'demo_data'))).resolve()
root.mkdir(parents=True,exist_ok=True)
with (root/'execution.lock').open('a+') as lock:
    try:fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit('演示正在执行，请等待结束。')
    record=json.loads((root/'live.json').read_bytes())
    pdf=(root/'source.pdf').read_bytes()
    if record.get('status')!='completed' or hashlib.sha256(pdf).hexdigest()!='a3f5fcc2631916d60768a29aa2d1924dde59bc56e776006de5c270d2c3114440':
        raise SystemExit('完整运行或原文校验失败，不生成录制')
    atomic_write(root/'accepted.pdf',pdf)
    atomic_write(root/'accepted.json',json.dumps(record,ensure_ascii=False).encode())
print('已固定完成记录，请独立验证离线回放。')
