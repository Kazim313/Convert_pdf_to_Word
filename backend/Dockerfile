FROM python:3.12-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -M quickflip && install -d -o quickflip -g quickflip -m 0700 /data
COPY service.py worker.py ./
USER quickflip

FROM base AS api
CMD ["uvicorn", "service:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM base AS worker
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer ghostscript tesseract-ocr tesseract-ocr-eng poppler-utils fonts-liberation && rm -rf /var/lib/apt/lists/*
USER quickflip
CMD ["celery", "-A", "service.queue", "worker", "--concurrency=1", "--loglevel=WARNING", "--without-gossip", "--without-mingle"]
