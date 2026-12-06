# QuickFlip API

This is a standalone FastAPI service. It does not modify or connect the frontend.

```text
backend/
  service.py         HTTP API, upload validation, scanning, Redis metadata
  worker.py          Celery conversion tasks and scheduled cleanup
  requirements.txt   Python dependencies
  Dockerfile         API and worker build targets
  compose.yaml       API, worker, scheduler, Redis and ClamAV
  clamd.conf         Scanner limits
  .env.example       Local configuration template
```

## Run locally

1. Install Docker with Compose v2. From the repository root, run `cd backend && cp .env.example .env`.
2. Set `REQUIRE_HTTPS=false` for loopback development only. Set `QUICKFLIP_ORIGIN` to your exact frontend origin, including any development port.
3. Run `docker compose up -d --build`. ClamAV may take several minutes to download signatures. Check `docker compose ps` and `curl http://localhost:8000/health`.
4. Open `http://localhost:8000/docs` for interactive OpenAPI documentation. Upload a small test fixture and verify the downloaded document opens before serving real traffic.

## API

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/health` | Redis and ClamAV connectivity; 503 if unavailable. |
| POST | `/upload` | Multipart `files` (repeat field), up to eight PDF/DOCX files and 50 MiB total; requires Content-Length. Returns `upload_id`, file metadata and `expires_at` (Unix seconds). |
| POST | `/jobs` | JSON with `upload_id` and `tool`. Returns `id`, `status` and `progress`. One job per upload. |
| GET | `/jobs/{id}` | Poll every 2–3 seconds. Status is `queued`, `running`, `complete`, `failed` or `cancelled`. |
| DELETE | `/jobs/{id}` | Request cancellation for queued or running work. Native subprocesses check for cancellation while running. |
| GET | `/download/{id}` | Streams the completed result as an attachment, or ZIP for multiple outputs. |

```sh
curl -F 'files=@sample.pdf' http://localhost:8000/upload
curl -H 'Content-Type: application/json' \
  -d '{"upload_id":"REPLACE_ME","tool":"pdf-to-word","ocr":true}' \
  http://localhost:8000/jobs
curl http://localhost:8000/jobs/JOB_ID
curl -OJ http://localhost:8000/download/JOB_ID
```

- `pdf-to-word`: set `ocr: true` to recognize English text on pages with no extractable text. Output is editable text, not a layout-preserving reconstruction. Password-protected input PDFs must be unlocked first. PDFs are limited to 150 pages.
- `word-to-pdf`: `paper` (`A4` or `Letter`), `orientation` (`portrait` or `landscape`), and optional `password` for AES-256 PDF encryption. Word inputs must be DOCX, not legacy DOC.
- `reduce`: `level` (`low`, `medium`, `high`), optional `target_bytes`. Compression may try stronger presets to approach a target. DOCX reduction recompresses the archive and reduces embedded JPEGs. An unachievable target is reported via `target_met: false`; output is never larger than the original for this tool.
- Completed jobs report `before_bytes`, `after_bytes`, `percentage_saved`, and per-file stats. Batch totals refer to documents, excluding ZIP container overhead. Progress advances as files complete; it is not an elapsed-time estimate. Transient conversion failures retry once; bad input does not.
- IDs are bearer capabilities. Keep them private; no account or cookie is required. Errors use FastAPI's `detail` property or the terminal job's `error` property.

## Deploy on a VPS

1. Point an API subdomain at the VPS. Install Docker Compose and a TLS reverse proxy such as Caddy. Expose only SSH and HTTP(S) at the firewall. Leave the API binding on `127.0.0.1` and never publish Redis or ClamAV.
2. Set `REQUIRE_HTTPS=true`, set the exact `QUICKFLIP_ORIGIN`, and set `FORWARDED_ALLOW_IPS` to the actual trusted proxy peer as seen inside the API container (check your Docker network; host-loopback traffic may arrive from the bridge gateway). Do not use `*`. The proxy must overwrite forwarding headers from clients. Set the proxy body limit to 50 MiB plus 64 KiB, preserve Content-Length, and configure a finite upload/read timeout.
3. Configure the proxy for your API hostname:

   ```caddyfile
   api.quickflip.example {
       request_body {
           max_size 52494336
       }
       reverse_proxy 127.0.0.1:8000
   }
   ```

4. Run `docker compose up -d --build`. Verify HTTPS and CORS with the actual site origin, check `/health`, and test upload, completion, cancellation and expired links over HTTPS. Disable proxy access logs for file/job routes or redact bearer IDs. Never log request bodies.
5. Monitor `/health`, container restarts, Celery queue depth, file-volume utilization, ClamAV signature freshness and scheduler uptime. Keep images and signatures current. Scale workers only once CPU, RAM, queue delay and disk capacity have been measured.

The Compose setup assumes a single host with a shared Docker volume. Standard isolated Railway or Render service disks are not a drop-in replacement; use a VPS for this deployment or implement shared private storage before splitting the services across hosts.

Files live on the shared volume and are eligible for deletion one hour after upload; the scheduler sweeps every 30 seconds. Do not back up this volume. Metadata and passwords live temporarily in private Redis; persistence is disabled and passwords are removed when a job finishes normally. `Cache-Control: no-store` is sent on API responses. The worker is non-root with dropped capabilities, a read-only root filesystem, resource limits, a private network, and separate per-file work directories. This is **container-level isolation**, not a separate security boundary per document. For hostile public traffic, use disposable per-job sandboxes with no network or access to Redis or other jobs' files, and enforce a disk quota before launch. A hard worker kill can leave temporary files for the scheduled sweep. `/health` does not certify worker or scheduler liveness.
