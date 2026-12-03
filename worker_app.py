"""
External Processing Worker for heavy / OS-binary operations when the frontend
is hosted on Vercel Serverless Functions:
- DOCX / PPTX -> PDF conversion via headless LibreOffice
- Image & Scanned-PDF OCR via Tesseract
- Long-running async bulk certificate generation jobs

Deploy this worker on Render/Docker using the included Dockerfile and set:
  PROCESSING_WORKER_URL=https://your-worker.onrender.com
  WORKER_SHARED_SECRET=<same-secret-on-both-vercel-and-worker>
"""

import hmac
import os
from functools import wraps

from flask import Flask, jsonify, request

import app as core_app

worker_app = Flask(__name__)
WORKER_SECRET = os.environ.get("WORKER_SHARED_SECRET", "").strip()


def require_worker_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if WORKER_SECRET:
            provided = request.headers.get("X-Worker-Secret", "")
            if not hmac.compare_digest(provided, WORKER_SECRET):
                return jsonify({"error": "Unauthorized worker request."}), 401
        return fn(*args, **kwargs)
    return wrapper


@worker_app.route("/health", methods=["GET"])
def worker_health():
    return core_app.health_check()


@worker_app.route("/worker/convert-office", methods=["POST"])
@require_worker_auth
def worker_convert_office():
    if "file" not in request.files:
        return jsonify({"error": "Missing file."}), 400
    f = request.files["file"]
    filename = f.filename or "document.docx"
    ext = os.path.splitext(filename)[1].lower()
    raw_bytes = f.read()
    try:
        pdf_bytes = core_app.convert_office_to_pdf(raw_bytes, ext, filename)
        return pdf_bytes, 200, {"Content-Type": "application/pdf"}
    except Exception as exc:
        return jsonify({"error": str(exc)}), 422


@worker_app.route("/worker/ocr", methods=["POST"])
@require_worker_auth
def worker_ocr():
    if "file" not in request.files:
        return jsonify({"error": "Missing file."}), 400
    f = request.files["file"]
    filename = f.filename or "scan.png"
    raw_bytes = f.read()
    try:
        result = core_app.extract_recipients_from_file_bytes(filename, raw_bytes)
        return jsonify(result)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 422


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5001"))
    worker_app.run(host="0.0.0.0", port=port, debug=False)
