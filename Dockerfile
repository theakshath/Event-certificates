FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=5000 \
    STORAGE_ROOT=/var/data/cert-storage \
    RETENTION_SECONDS=3600 \
    WEB_CONCURRENCY=2 \
    GUNICORN_THREADS=4 \
    GUNICORN_TIMEOUT=180

# Install system dependencies: Tesseract OCR, LibreOffice (headless DOCX/PPTX -> PDF),
# Open-source fonts (Script, Handwriting, Calligraphy, Serif, Sans, Bold, Minimal, Unicode),
# and shared libraries required by PyMuPDF / Pillow.
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    libreoffice-core \
    libreoffice-writer \
    libreoffice-impress \
    fontconfig \
    fonts-dejavu-core \
    fonts-liberation \
    fonts-noto-core \
    fonts-lohit-knda \
    fonts-lohit-deva \
    fonts-ebgaramond \
    fonts-urw-base35 \
    libgl1 \
    libglib2.0-0 \
    && fc-cache -fv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Create persistent storage root and non-root runtime user
RUN useradd -m -u 10001 appuser \
    && mkdir -p /var/data/cert-storage \
    && chown -R appuser:appuser /app /var/data/cert-storage

USER appuser

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"5000\")}/health')" || exit 1

CMD ["gunicorn", "-c", "gunicorn.conf.py", "app:app"]
