import io
import json
import os
import shutil
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Mm
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from service import ROOT, TTL, queue, r


class Invalid(Exception):
    pass


class Cancelled(Exception):
    pass


def check(token, deadline):
    if r.exists(f'cancel:{token}'):
        raise Cancelled()
    if time.monotonic() >= deadline:
        raise TimeoutError()


def command(args, folder, token, deadline, log=None):
    with subprocess.Popen(args, cwd=folder, start_new_session=True,
                          env={**os.environ, 'HOME': str(folder), 'TMPDIR': str(folder)},
                          stdin=subprocess.DEVNULL, stdout=log or subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            while proc.poll() is None:
                check(token, deadline)
                time.sleep(.2)
            if proc.returncode:
                raise Invalid('The document could not be processed. It may be damaged or unsupported.')
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)


def convert_file(token, deadline, source, folder, options):
    folder.mkdir(mode=0o700)

    def run(*args, log=None):
        command(args, folder, token, deadline, log)

    kind = source.suffix
    tool = options['tool']
    if kind == '.pdf':
        pdf = PdfReader(source)
        if pdf.is_encrypted:
            raise Invalid('This PDF is password protected. Unlock it before uploading.')
        pages = len(pdf.pages)
        if not 1 <= pages <= 150:
            raise Invalid('Choose a PDF with 1 to 150 pages.')
    out = folder / ('converted.docx' if tool == 'pdf-to-word' else 'converted.pdf')
    if tool == 'pdf-to-word':
        doc = Document()
        for index, page in enumerate(pdf.pages, 1):
            check(token, deadline)
            text = page.extract_text() or ''
            if not text.strip() and options['ocr']:
                run('pdftoppm', '-f', str(index), '-l', str(index), '-singlefile', '-scale-to', '2400', '-png', str(source), 'page')
                run('tesseract', 'page.png', 'ocr', '-l', 'eng')
                text = (folder / 'ocr.txt').read_text(errors='replace')
            if index > 1:
                doc.add_page_break()
            for line in text.splitlines():
                doc.add_paragraph(''.join(c for c in line if ord(c) >= 32 or c == '\t'))
        if not any(p.text.strip() for p in doc.paragraphs):
            raise Invalid('No text was found. Try turning on OCR for a scanned PDF.')
        doc.save(out)
    elif tool == 'word-to-pdf':
        doc = Document(source)
        w, h = (Mm(210), Mm(297)) if options['paper'] == 'A4' else (Mm(215.9), Mm(279.4))
        landscape = options['orientation'] == 'landscape'
        for section in doc.sections:
            section.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
            section.page_width, section.page_height = (h, w) if landscape else (w, h)
        doc.save(folder / 'document.docx')
        run('libreoffice', f'-env:UserInstallation={(folder / "profile").as_uri()}', '--headless',
            '--convert-to', 'pdf', '--outdir', str(folder), str(folder / 'document.docx'))
        rendered = folder / 'document.pdf'
        if not rendered.is_file():
            raise Invalid('Word could not read this document. Try saving a new .docx copy.')
        if options['password']:
            writer = PdfWriter(clone_from=rendered)
            writer.encrypt(options['password'], algorithm='AES-256')
            writer.write(out)
        else:
            rendered.rename(out)
    else:
        out = out.with_suffix(kind)
        shutil.copyfile(source, out)
        levels = ['low', 'medium', 'high']
        for level in levels[levels.index(options['level']):]:
            attempt = folder / ('attempt' + kind)
            check(token, deadline)
            if kind == '.pdf':
                preset = {'low': 'printer', 'medium': 'ebook', 'high': 'screen'}[level]
                run('gs', '-dSAFER', '-dBATCH', '-dNOPAUSE', '-sDEVICE=pdfwrite',
                    f'-dPDFSETTINGS=/{preset}', f'-sOutputFile={attempt}', str(source))
            else:
                quality = {'low': 85, 'medium': 65, 'high': 45}[level]
                with ZipFile(source) as original, ZipFile(attempt, 'w', ZIP_DEFLATED, compresslevel=9) as packed:
                    for entry in original.infolist():
                        check(token, deadline)
                        data = original.read(entry)
                        if entry.filename.lower().startswith('word/media/') and entry.filename.lower().endswith(('.jpeg', '.jpg')):
                            with Image.open(io.BytesIO(data)) as image:
                                image.thumbnail((quality * 28, quality * 28))
                                buf = io.BytesIO()
                                image.convert('RGB').save(buf, 'JPEG', quality=quality, optimize=True)
                                data = min((data, buf.getvalue()), key=len)
                        packed.writestr(entry.filename, data)
            if 0 < attempt.stat().st_size < out.stat().st_size:
                attempt.replace(out)
            if not options['target_bytes'] or out.stat().st_size <= options['target_bytes']:
                break
    return out


@queue.task(name='convert', bind=True, max_retries=1, time_limit=220)
def convert(self, token):
    raw = r.get(f'options:{token}')
    if not raw:
        return
    options = json.loads(raw)
    source_dir = ROOT / options['upload_id']
    raw_source = r.get(f'upload:{options["upload_id"]}')
    if not raw_source:
        return
    source = json.loads(raw_source)
    folder = ROOT / token
    expires = source['expires']
    deadline = time.monotonic() + 185
    retain = False

    def publish(status, progress, **details):
        if expires > time.time():
            r.set(f'job:{token}', json.dumps(dict(status=status, progress=progress, **details)), exat=expires)

    try:
        check(token, deadline)
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(mode=0o700)
        (folder / '.expiry').write_text(str(expires))
        publish('running', 1)
        outputs = {}
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {pool.submit(convert_file, token, deadline, source_dir / f'{i}.{f["type"]}',
                                   folder / str(i), options): i for i, f in enumerate(source['files'], 1)}
            for future in as_completed(futures):
                outputs[futures[future]] = future.result()
                publish('running', int(90 * len(outputs) / len(futures)))
        check(token, deadline)
        stats = []
        for i, path in sorted(outputs.items()):
            before, after = source['files'][i-1]['bytes'], path.stat().st_size
            stats.append(dict(before_bytes=before, after_bytes=after,
                              percentage_saved=round(100 * (before-after) / before, 2),
                              target_met=after <= options['target_bytes'] if options['target_bytes'] else None))
        artifact = folder / ('quickflip.zip' if len(outputs) > 1 else 'quickflip' + outputs[1].suffix)
        if len(outputs) > 1:
            with ZipFile(artifact, 'w') as archive:
                for i, path in sorted(outputs.items()):
                    archive.write(path, f'quickflip-{i}{path.suffix}')
        else:
            outputs[1].rename(artifact)
        check(token, deadline)
        for child in folder.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
        before = sum(x['before_bytes'] for x in stats)
        after = sum(x['after_bytes'] for x in stats)
        publish('complete', 100, artifact=artifact.name, files=stats, before_bytes=before,
                after_bytes=after, percentage_saved=round(100 * (before-after) / before, 2),
                download_url=f'/download/{token}')
        retain = True
    except Cancelled:
        publish('cancelled', 0)
    except Invalid as exc:
        publish('failed', 0, error=str(exc))
    except (PdfReadError, ValueError, KeyError):
        publish('failed', 0, error='The document appears damaged. Try exporting a fresh copy.')
    except Exception:
        if self.request.retries == 0 and expires > time.time() + 230:
            publish('queued', 0)
            raise self.retry(countdown=2)
        publish('failed', 0, error='Conversion timed out or is temporarily unavailable. Try a smaller file.')
    finally:
        if not retain:
            shutil.rmtree(folder, ignore_errors=True)
        if retain or r.get(f'job:{token}') and json.loads(r.get(f'job:{token}'))['status'] != 'queued':
            r.delete(f'options:{token}')


@queue.task(name='purge')
def purge():
    for folder in ROOT.iterdir():
        if not folder.is_dir():
            continue
        try:
            marker = folder / '.expiry'
            expires = int(marker.read_text()) if marker.exists() else folder.stat().st_mtime + TTL
            if expires <= time.time():
                shutil.rmtree(folder)
        except FileNotFoundError:
            pass
