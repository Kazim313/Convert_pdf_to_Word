import json
import os
import re
import secrets
import shutil
import socket
import struct
import time
from pathlib import Path
from zipfile import ZipFile, is_zipfile

from celery import Celery
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from redis import Redis
from typing import Literal

ROOT = Path(os.getenv('DATA_DIR', '/data'))
TTL = 3600
LIMIT = 50 * 1024 * 1024
REDIS = os.getenv('REDIS_URL', 'redis://redis:6379/0')
r = Redis.from_url(REDIS, decode_responses=True, socket_timeout=3)
queue = Celery('quickflip', broker=REDIS, include=['worker'])
queue.conf.update(task_ignore_result=True, worker_prefetch_multiplier=1,
                    task_serializer='json', accept_content=['json'],
                    beat_schedule={'purge': {'task': 'purge', 'schedule': 30}})
app = FastAPI(title='QuickFlip API', version='1.0')


@app.middleware('http')
async def guard(request, call_next):
    if request.url.path != '/health':
        if os.getenv('REQUIRE_HTTPS', 'true') == 'true' and request.url.scheme != 'https':
            return JSONResponse({'detail': 'HTTPS is required.'}, 400)
        ip = request.client.host if request.client else 'unknown'
        key = f'rate:{ip}:{int(time.time()) // 60}'
        with r.pipeline() as pipe:
            count, _ = pipe.incr(key).expire(key, 65).execute()
        if count > 60:
            return JSONResponse({'detail': 'Too many requests. Try again shortly.'}, 429,
                                headers={'Retry-After': '60'})
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


app.add_middleware(CORSMiddleware, allow_origins=[os.getenv('QUICKFLIP_ORIGIN', 'https://quickflip.example')],
                   allow_methods=['GET', 'POST', 'DELETE'], allow_headers=['Content-Type'])


def scan(path):
    with socket.create_connection((os.getenv('CLAM_HOST', 'clamav'), 3310), timeout=30) as sock, path.open('rb') as f:
        sock.sendall(b'zINSTREAM\0')
        while chunk := f.read(65536):
            sock.sendall(struct.pack('!I', len(chunk)) + chunk)
        sock.sendall(b'\0' * 4)
        with sock.makefile('rb') as response:
            result = response.read(4096)
    if b'FOUND' in result:
        raise HTTPException(422, 'This file did not pass the malware scan.')
    if result.strip(b'\0\n') != b'stream: OK':
        raise OSError('Scanner unavailable')


def detect(path):
    with path.open('rb') as f:
        magic = f.read(8)
    if magic.startswith(b'%PDF-'):
        return 'pdf'
    if is_zipfile(path):
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) <= 4000 and sum(x.file_size for x in entries) <= 150 * 1024**2 and not any(x.flag_bits & 1 for x in entries):
                if {'[Content_Types].xml', 'word/document.xml'} <= set(archive.namelist()):
                    return 'docx'
    raise HTTPException(415, 'Choose a PDF or an unencrypted Word (.docx) document.')


def lookup(kind, token):
    raw = r.get(f'{kind}:{token}') if re.fullmatch('[a-f0-9]{48}', token) else None
    if not raw:
        raise HTTPException(404, 'This link is invalid or has expired.')
    return json.loads(raw)


@app.post('/upload', status_code=201)
async def upload(request: Request):
    from starlette.concurrency import run_in_threadpool
    from starlette.datastructures import UploadFile
    length = request.headers.get('content-length', '')
    if not length.isdecimal():
        raise HTTPException(411, 'Content-Length is required.')
    if int(length) > LIMIT + 65536:
        raise HTTPException(413, 'Uploads are limited to 50 MB per batch.')
    async with request.form(max_files=8, max_fields=0) as form:
        files = form.getlist('files')
        if not files or not all(isinstance(f, UploadFile) for f in files):
            raise HTTPException(422, 'Send one to eight files using the files field.')
        token = secrets.token_hex(24)
        folder = ROOT / token
        folder.mkdir(mode=0o700)
        records, total = [], 0
        try:
            for f in files:
                index = len(records) + 1
                path = folder / str(index)
                size = 0
                with path.open('wb') as target:
                    while chunk := await f.read(65536):
                        size += len(chunk)
                        total += len(chunk)
                        if total > LIMIT:
                            raise HTTPException(413, 'Uploads are limited to 50 MB per batch.')
                        target.write(chunk)
                kind = await run_in_threadpool(detect, path)
                await run_in_threadpool(scan, path)
                path.rename(folder / f'{index}.{kind}')
                records.append({'type': kind, 'bytes': size})
            expires = int(folder.stat().st_mtime) + TTL
            (folder / '.expiry').write_text(str(expires))
            r.set(f'upload:{token}', json.dumps({'files': records, 'expires': expires}), exat=expires)
        except BaseException as exc:
            shutil.rmtree(folder, ignore_errors=True)
            if isinstance(exc, OSError):
                raise HTTPException(503, 'File validation is temporarily unavailable.') from None
            raise
    return {'upload_id': token, 'files': records, 'expires_at': expires}


class Options(BaseModel):
    upload_id: str
    tool: Literal['pdf-to-word', 'word-to-pdf', 'reduce']
    ocr: bool = False
    paper: Literal['A4', 'Letter'] = 'A4'
    orientation: Literal['portrait', 'landscape'] = 'portrait'
    password: str | None = Field(default=None, min_length=1, max_length=64)
    level: Literal['low', 'medium', 'high'] = 'medium'
    target_bytes: int | None = Field(default=None, ge=1024, le=LIMIT)


@app.post('/jobs', status_code=202)
def start(options: Options):
    source = lookup('upload', options.upload_id)
    required = {'pdf-to-word': 'pdf', 'word-to-pdf': 'docx'}.get(options.tool)
    if required and any(f['type'] != required for f in source['files']):
        raise HTTPException(422, f'This tool requires {required.upper()} files.')
    if source['expires'] < time.time() + 480:
        raise HTTPException(410, 'This upload expires soon. Please upload again.')
    token = secrets.token_hex(24)
    if not r.set(f'used:{options.upload_id}', token, nx=True, exat=source['expires']):
        raise HTTPException(409, 'This upload already has a job. Upload again to start another.')
    r.set(f'job:{token}', json.dumps({'status': 'queued', 'progress': 0}), exat=source['expires'])
    r.set(f'options:{token}', options.model_dump_json(), exat=source['expires'])
    queue.send_task('convert', args=[token], expires=source['expires'] - time.time() - 480)
    return {'id': token, 'status': 'queued', 'progress': 0}


@app.get('/jobs/{token}')
def status(token: str):
    data = lookup('job', token)
    if r.exists(f'cancel:{token}') and data['status'] in ('queued', 'running'):
        return {'status': 'cancelled', 'progress': data['progress']}
    return {k: v for k, v in data.items() if k != 'artifact'}


@app.delete('/jobs/{token}')
def cancel(token: str):
    data = lookup('job', token)
    if data['status'] in ('queued', 'running'):
        r.set(f'cancel:{token}', '1', ex=TTL)
    return status(token)


@app.get('/download/{token}')
def download(token: str):
    data = lookup('job', token)
    if data['status'] != 'complete' or r.exists(f'cancel:{token}'):
        raise HTTPException(409, 'The download is not available.')
    path = ROOT / token / data['artifact']
    if not path.is_file():
        raise HTTPException(404, 'This download has expired.')
    return FileResponse(path, filename=path.name, media_type='application/octet-stream')


@app.get('/health')
def health():
    try:
        r.ping()
        with socket.create_connection((os.getenv('CLAM_HOST', 'clamav'), 3310), timeout=2) as sock:
            sock.sendall(b'zPING\0')
            if not sock.recv(32).startswith(b'PONG'):
                raise OSError()
    except Exception:
        raise HTTPException(503, 'A required service is unavailable.') from None
    return {'status': 'ok'}
