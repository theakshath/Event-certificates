# Certificate Personalizer

A production-ready web application built with **Python Flask**, **Gunicorn**, **PyMuPDF**, **Pillow**, **Tesseract OCR**, **PDF.js**, **HTML5**, **CSS3**, and **JavaScript** to personalize authorized blank certificate templates (PDF, PNG, JPG, JPEG, WEBP, DOCX, PPTX) for multiple recipients and package all generated certificates into a single downloadable ZIP archive.

> **Authorized Use Only:** Designed exclusively for personalizing authorized blank certificate templates (containing `{{NAME}}` or a designated blank name area). Do not use this tool to alter already-issued credentials or misrepresent qualifications.

---

## Features

- **Universal Template Upload**: Supports `.pdf` (selectable, image-based, or mixed), `.png`, `.jpg`, `.jpeg`, `.webp`, `.docx`, and `.pptx` (converted via headless LibreOffice), with PDF.js previewing, multi-page selection, and interactive rectangular area selection.
- **Universal Recipient Import & Review Screen**: Supports direct text input plus `.txt`, `.csv`, `.xlsx`, `.xls`, `.docx`, `.pdf`, `.json`, `.png`, `.jpg`, `.jpeg` with sheet/column/field/source selectors, inline editing, duplicate warnings, and explicit review before generation.
- **Live Font Preview Gallery**: Real `.ttf`/`.otf` font cards across 7 categories (`Elegant Script`, `Handwriting`, `Calligraphy`, `Classic Serif`, `Modern Sans Serif`, `Bold`, `Minimal`), custom `.ttf`/`.otf` upload, Bold/Italic/Size/Color/Alignment controls, and Unicode support.
- **Production Storage & Security**: Configurable `STORAGE_ROOT` with isolated subdirectories (`templates/`, `fonts/`, `recipients/`, `generated_pdfs/`, `zips/`, `tmp/`, `meta/`), retention policy (`RETENTION_SECONDS`), signed per-job download tokens, path-traversal protection, and `GET /health`.

---

## Deploying to Vercel (GitHub → Vercel)

This repository includes [api/index.py](api/index.py), [vercel.json](vercel.json), [.vercelignore](.vercelignore), [.gitignore](.gitignore), [storage_backend.py](storage_backend.py), and [worker_app.py](worker_app.py).

### 1. Vercel Project Settings
- **Framework Preset:** `Other`
- **Root Directory:** `./` (or `certificate-personalizer` if nested in a monorepo)
- **Install Command:** `pip install -r requirements.txt`
- **Entrypoint:** `api/index.py` (configured via `vercel.json`)

### 2. Vercel Blob Storage Setup
1. In your Vercel Project → **Storage → Create Database → Blob**.
2. Connect the Blob store to your project; Vercel automatically injects `BLOB_READ_WRITE_TOKEN`.
3. All templates, custom fonts, imported recipient files, individual PDFs, and ZIP archives are stored privately via `storage_backend.py` and served only through authorized Flask download tokens (`?token=...`).

### 3. Environment Variables (Vercel)
| Variable | Required | Description |
| :--- | :--- | :--- |
| `SECRET_KEY` | Yes | Random secret key for Flask signing |
| `BLOB_READ_WRITE_TOKEN` | Recommended | Enables persistent private Vercel Blob storage |
| `RETENTION_SECONDS` | Optional | Retention TTL in seconds (default `3600`) |
| `RATE_LIMIT_PER_MIN` | Optional | Per-IP rate limit (default `120`) |
| `PROCESSING_WORKER_URL` | Optional | External Docker worker URL (`worker_app.py`) for LibreOffice DOCX/PPTX conversion & Tesseract OCR |
| `WORKER_SHARED_SECRET` | Optional | Shared secret header (`X-Worker-Secret`) for `PROCESSING_WORKER_URL` |

### 4. What Runs on Vercel vs External Worker
- **Runs natively on Vercel:** UI, PDF.js preview, `{{NAME}}` & image-based PDF personalization, individual PDF + ZIP downloads, TXT/CSV/XLSX/XLS/DOCX/JSON/selectable-PDF recipient extraction, PNG/JPG/JPEG/WEBP image templates, TTF/OTF font uploads, and synchronous batch generation.
- **Requires External Worker (`worker_app.py` on Render/Docker):** LibreOffice `.docx`/`.pptx` template conversion, Tesseract OCR on image/scanned PDFs, and long-running async batches exceeding Vercel's 60s function timeout.

---

## Deploying to Render (Docker)

This repository includes [Dockerfile](Dockerfile), [.dockerignore](.dockerignore), [gunicorn.conf.py](gunicorn.conf.py), and [render.yaml](render.yaml).

### Option A: Render Blueprint (`render.yaml`)
1. Push this project to a GitHub/GitLab repository.
2. In the Render Dashboard, choose **New → Blueprint** and select your repository.
3. Render reads `render.yaml`, builds the Docker image (with Python 3.11, Gunicorn, Tesseract OCR, LibreOffice, and open-source fonts), mounts a persistent disk at `/var/data`, sets `STORAGE_ROOT=/var/data/cert-storage`, generates `SECRET_KEY`, and monitors `/health`.

### Option B: Manual Render Docker Web Service
1. Create a **Web Service** with **Runtime: Docker**.
2. Add a **Persistent Disk** mounted at `/var/data` (1 GB+).
3. Set **Health Check Path** to `/health`.
4. Configure Environment Variables:

| Variable | Default / Recommended | Description |
| :--- | :--- | :--- |
| `SECRET_KEY` | *(auto-generated)* | Flask session/signing secret key |
| `STORAGE_ROOT` | `/var/data/cert-storage` | Root directory for templates, fonts, recipients, PDFs, ZIPs, and metadata |
| `RETENTION_SECONDS` | `3600` | File retention period in seconds (1 hour) before automatic cleanup |
| `DELETE_AFTER_DOWNLOAD` | `false` | Set `true` to delete ZIPs immediately after download |
| `WEB_CONCURRENCY` | `2` | Gunicorn worker count |
| `GUNICORN_THREADS` | `4` | Gunicorn threads per worker |
| `GUNICORN_TIMEOUT` | `180` | Worker request timeout (seconds) |
| `MAX_BATCH_SIZE` | `500` | Maximum recipients per batch |
| `MAX_CONTENT_LENGTH` | `36700160` | Maximum upload request size in bytes (35 MB) |

---

## Local Development (Windows)

```powershell
cd d:\Certificates\certificate-personalizer
pip install -r requirements.txt
python app.py
```

Or double-click `run.bat`, then open `http://127.0.0.1:5000`.
*(Note: On Windows local dev, install [LibreOffice](https://www.libreoffice.org/) for `.docx`/`.pptx` template conversion and [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) for image/scanned-PDF OCR; both are pre-installed inside the Docker image for Render.)*
