"""Entry point for the local, loopback-only packaged visitor service."""
import os
from pathlib import Path

import uvicorn
import demo_api


def main():
    # DATA is set before demo_api is imported by the launcher.  Fail closed
    # rather than writing beside the binary if the launcher was bypassed.
    if not os.environ.get('DEMO_DATA_DIR'):
        raise SystemExit('请通过“启动科研Agent.command”启动，或先设置 DEMO_DATA_DIR。')
    port=int(os.environ.get('NB_DEMO_PORT','8765'))
    if not 1024<=port<=65535:raise SystemExit('NB_DEMO_PORT 须为 1024–65535。')
    Path(os.environ['DEMO_DATA_DIR']).mkdir(parents=True,exist_ok=True,mode=0o700)
    uvicorn.run(demo_api.app,host='127.0.0.1',port=port,log_level='warning',access_log=False)


if __name__=='__main__':main()
