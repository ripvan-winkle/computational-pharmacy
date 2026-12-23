"""Isolated visitor application; never mounts the main application's APIs or data."""
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'frontend' / 'dist'
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/assets', StaticFiles(directory=DIST / 'assets', check_dir=False), name='assets')
app.mount('/pdfjs', StaticFiles(directory=DIST / 'pdfjs', check_dir=False), name='pdfjs')


@app.get('/demo/')
def index():
    return FileResponse(DIST / 'index.html')


@app.get('/demo/api/status')
def status():
    return {'status': 'not_configured', 'message': '演示案例尚未完成来源核验。'}


@app.post('/demo/api/start')
async def start(request: Request):
    # Fixed-case execution is deliberately disabled until the independent
    # prediction and source evidence have both passed verification.
    raw = await request.body()
    if len(raw) > 32 or raw.strip() not in (b'', b'{}'):
        return JSONResponse({'error': '仅支持预设演示，不接受自定义输入。'}, status_code=400)
    return JSONResponse({'status': 'blocked', 'message': '演示案例尚未完成来源核验，暂不能开始。'}, status_code=503)


@app.get('/demo/api/replay')
def replay():
    return JSONResponse({'status': 'unavailable', 'message': '尚无已验收的演示录制。'}, status_code=404)
