import csv
import errno
import hmac
import io
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import openpyxl
import pymupdf as fitz  # PyMuPDF
import pytesseract
import xlrd
from PIL import Image, ImageDraw, ImageFont, ImageOps
from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    send_file,
)
from werkzeug.utils import secure_filename

from storage_backend import StorageBackend

ALLOWED_TEMPLATE_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".docx", ".pptx"}
ALLOWED_RECIPIENT_EXTENSIONS = {".txt", ".csv", ".xlsx", ".xls", ".docx", ".pdf", ".json", ".png", ".jpg", ".jpeg"}


def _find_libreoffice() -> str | None:
    """Locate LibreOffice soffice executable for headless DOCX/PPTX conversion."""
    found = shutil.which("soffice")
    if found:
        return found
    for path in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if os.path.exists(path):
            return path
    return None

def _configure_tesseract() -> str | None:
    """Locate Tesseract OCR binary on PATH or common Windows install paths."""
    found = shutil.which("tesseract")
    if found:
        pytesseract.pytesseract.tesseract_cmd = found
        return found
    candidates = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            pytesseract.pytesseract.tesseract_cmd = path
            return path
    return None


TESSERACT_CMD = _configure_tesseract()

BASE_DIR = Path(__file__).resolve().parent
IS_VERCEL = os.environ.get("VERCEL") == "1" or bool(os.environ.get("VERCEL_ENV"))
DEFAULT_STORAGE = "/tmp/cert-storage" if IS_VERCEL else str(BASE_DIR / "storage")
STORAGE_ROOT = Path(os.environ.get("STORAGE_ROOT", DEFAULT_STORAGE)).resolve()

PROCESSING_WORKER_URL = os.environ.get("PROCESSING_WORKER_URL", "").strip().rstrip("/")
WORKER_SHARED_SECRET = os.environ.get("WORKER_SHARED_SECRET", "").strip()
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "120"))

TEMPLATES_DIR = STORAGE_ROOT / "templates"
FONTS_DIR = STORAGE_ROOT / "fonts"
RECIPIENTS_DIR = STORAGE_ROOT / "recipients"
GENERATED_PDFS_DIR = STORAGE_ROOT / "generated_pdfs"
ZIPS_DIR = STORAGE_ROOT / "zips"
TMP_DIR = STORAGE_ROOT / "tmp"
META_DIR = STORAGE_ROOT / "meta"

for _d in (
    STORAGE_ROOT,
    TEMPLATES_DIR,
    FONTS_DIR,
    RECIPIENTS_DIR,
    GENERATED_PDFS_DIR,
    ZIPS_DIR,
    TMP_DIR,
    META_DIR,
):
    _d.mkdir(parents=True, exist_ok=True)

STORAGE = StorageBackend(STORAGE_ROOT)

# Backward-compatible aliases
UPLOAD_DIR = TEMPLATES_DIR
OUTPUT_DIR = ZIPS_DIR

PLACEHOLDER_TEXT = "{{NAME}}"
MAX_RECIPIENTS_PER_JOB = int(
    os.environ.get("MAX_RECIPIENTS_PER_JOB", os.environ.get("MAX_BATCH_SIZE", "25000"))
)
MAX_BATCH_SIZE = MAX_RECIPIENTS_PER_JOB  # Backward-compatible alias
MAX_TEMPLATE_BYTES = int(os.environ.get("MAX_TEMPLATE_BYTES", str(20 * 1024 * 1024)))
MAX_FONT_BYTES = int(os.environ.get("MAX_FONT_BYTES", str(15 * 1024 * 1024)))
MAX_LIST_BYTES = int(os.environ.get("MAX_LIST_BYTES", str(25 * 1024 * 1024)))
MAX_BATCH_DURATION_SEC = float(os.environ.get("MAX_BATCH_DURATION_SEC", "40"))
MAX_STORAGE_BYTES = int(os.environ.get("MAX_STORAGE_BYTES", str(500 * 1024 * 1024)))
RETENTION_SECONDS = int(os.environ.get("RETENTION_SECONDS", "3600"))  # 1 hour default
TEMP_TTL_SECONDS = RETENTION_SECONDS
DELETE_AFTER_DOWNLOAD = os.environ.get("DELETE_AFTER_DOWNLOAD", "false").lower() == "true"

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("certificate_personalizer")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MAX_CONTENT_LENGTH", str(35 * 1024 * 1024)))

# In-memory caches backed by disk metadata in META_DIR for multi-worker & restart persistence
TEMPLATES = {}
CUSTOM_FONTS = {}
RECIPIENT_UPLOADS = {}
JOBS = {}
STATE_LOCK = threading.Lock()


def _safe_id(value: str) -> bool:
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]{8,64}", value or ""))


def _meta_path(kind: str, item_id: str) -> Path:
    if not _safe_id(item_id):
        raise ValueError("Invalid identifier.")
    kind_dir = META_DIR / kind
    kind_dir.mkdir(parents=True, exist_ok=True)
    target = (kind_dir / f"{item_id}.json").resolve()
    if not target.is_relative_to(kind_dir.resolve()):
        raise ValueError("Invalid metadata path.")
    return target


def save_meta(kind: str, item_id: str, payload: dict) -> None:
    path = _meta_path(kind, item_id)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    tmp_path.replace(path)
    if STORAGE.use_blob:
        try:
            STORAGE.put_json(f"meta/{kind}/{item_id}.json", payload)
        except Exception as exc:
            logger.warning("Failed to persist metadata to Blob: %s", exc)


def load_meta(kind: str, item_id: str) -> dict | None:
    try:
        path = _meta_path(kind, item_id)
    except ValueError:
        return None
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    if STORAGE.use_blob:
        try:
            return STORAGE.get_json(f"meta/{kind}/{item_id}.json")
        except Exception:
            return None
    return None


def delete_meta(kind: str, item_id: str) -> None:
    try:
        path = _meta_path(kind, item_id)
        if path.exists():
            path.unlink()
    except Exception:
        pass
    if STORAGE.use_blob:
        try:
            STORAGE.delete(f"meta/{kind}/{item_id}.json")
        except Exception:
            pass


_RATE_BUCKETS: dict[str, list[float]] = {}
_RATE_LOCK = threading.Lock()


def check_rate_limit(scope: str = "api") -> tuple[bool, int]:
    """Simple per-IP sliding window rate limiter (returns (allowed, retry_after_sec))."""
    if RATE_LIMIT_PER_MIN <= 0:
        return True, 0
    ip = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "local")
    key = f"{scope}:{ip}"
    now = time.time()
    window_start = now - 60.0
    with _RATE_LOCK:
        hits = [t for t in _RATE_BUCKETS.get(key, []) if t > window_start]
        if len(hits) >= RATE_LIMIT_PER_MIN:
            retry_after = max(1, int(60 - (now - hits[0])))
            _RATE_BUCKETS[key] = hits
            return False, retry_after
        hits.append(now)
        _RATE_BUCKETS[key] = hits
    return True, 0


def list_meta(kind: str) -> list[dict]:
    kind_dir = META_DIR / kind
    if not kind_dir.exists():
        return []
    items = []
    for p in kind_dir.glob("*.json"):
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return items

BUNDLED_FONTS_DIR = BASE_DIR / "fonts"
ALLOWED_FONT_EXTENSIONS = {".ttf", ".otf", ".woff", ".woff2"}

FONT_CATEGORIES = [
    "Elegant Script",
    "Handwriting",
    "Calligraphy",
    "Classic Serif",
    "Modern Sans Serif",
    "Bold",
    "Minimal",
]

CURATED_FONT_CATALOG = [
    # Elegant Script
    {
        "id": "great_vibes",
        "name": "Great Vibes",
        "category": "Elegant Script",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "GreatVibes-Regular.ttf"),
                r"C:\Windows\Fonts\ITCEDSCR.TTF",
            ]
        },
    },
    {
        "id": "alex_brush",
        "name": "Alex Brush",
        "category": "Elegant Script",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "AlexBrush-Regular.ttf"),
                r"C:\Windows\Fonts\FRSCRIPT.TTF",
            ]
        },
    },
    # Handwriting
    {
        "id": "dancing_script",
        "name": "Dancing Script",
        "category": "Handwriting",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "DancingScript-Regular.ttf"),
                r"C:\Windows\Fonts\segoesc.ttf",
            ]
        },
    },
    {
        "id": "caveat",
        "name": "Caveat",
        "category": "Handwriting",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "Caveat-Regular.ttf"),
                r"C:\Windows\Fonts\Inkfree.ttf",
            ]
        },
    },
    # Calligraphy
    {
        "id": "sacramento",
        "name": "Sacramento",
        "category": "Calligraphy",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "Sacramento-Regular.ttf"),
                r"C:\Windows\Fonts\LCALLIG.TTF",
            ]
        },
    },
    {
        "id": "parisienne",
        "name": "Parisienne",
        "category": "Calligraphy",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "Parisienne-Regular.ttf"),
                r"C:\Windows\Fonts\MTCORSVA.TTF",
            ]
        },
    },
    # Classic Serif
    {
        "id": "eb_garamond",
        "name": "EB Garamond",
        "category": "Classic Serif",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "EBGaramond-Regular.ttf"),
                r"C:\Windows\Fonts\GARA.TTF",
            ],
            "italic": [
                str(BUNDLED_FONTS_DIR / "EBGaramond-Italic.ttf"),
                r"C:\Windows\Fonts\GARAIT.TTF",
            ],
        },
    },
    {
        "id": "playfair_display",
        "name": "Playfair Display",
        "category": "Classic Serif",
        "variants": {
            "regular": [
                str(BUNDLED_FONTS_DIR / "PlayfairDisplay-Regular.ttf"),
                r"C:\Windows\Fonts\pala.ttf",
            ],
            "italic": [
                str(BUNDLED_FONTS_DIR / "PlayfairDisplay-Italic.ttf"),
                r"C:\Windows\Fonts\palai.ttf",
            ],
        },
    },
    # Modern Sans Serif
    {
        "id": "poppins",
        "name": "Poppins",
        "category": "Modern Sans Serif",
        "variants": {
            "regular": str(BUNDLED_FONTS_DIR / "Poppins-Regular.ttf"),
            "bold": str(BUNDLED_FONTS_DIR / "Poppins-Bold.ttf"),
            "italic": str(BUNDLED_FONTS_DIR / "Poppins-Italic.ttf"),
        },
    },
    {
        "id": "lato",
        "name": "Lato",
        "category": "Modern Sans Serif",
        "variants": {
            "regular": str(BUNDLED_FONTS_DIR / "Lato-Regular.ttf"),
            "bold": str(BUNDLED_FONTS_DIR / "Lato-Bold.ttf"),
            "italic": str(BUNDLED_FONTS_DIR / "Lato-Italic.ttf"),
        },
    },
    # Bold
    {
        "id": "montserrat_bold",
        "name": "Montserrat Bold",
        "category": "Bold",
        "variants": {
            "regular": str(BUNDLED_FONTS_DIR / "Montserrat-Bold.ttf"),
        },
    },
    {
        "id": "oswald_bold",
        "name": "Oswald Bold",
        "category": "Bold",
        "variants": {
            "regular": str(BUNDLED_FONTS_DIR / "Oswald-Bold.ttf"),
        },
    },
    # Minimal
    {
        "id": "lato_light",
        "name": "Lato Light",
        "category": "Minimal",
        "variants": {
            "regular": str(BUNDLED_FONTS_DIR / "Lato-Light.ttf"),
            "italic": str(BUNDLED_FONTS_DIR / "Lato-Italic.ttf"),
        },
    },
    {
        "id": "poppins_minimal",
        "name": "Poppins Clean",
        "category": "Minimal",
        "variants": {
            "regular": str(BUNDLED_FONTS_DIR / "Poppins-Regular.ttf"),
            "bold": str(BUNDLED_FONTS_DIR / "Poppins-Bold.ttf"),
            "italic": str(BUNDLED_FONTS_DIR / "Poppins-Italic.ttf"),
        },
    },
]


def normalize_font_bytes(font_bytes: bytes, ext: str) -> tuple[bytes, str]:
    """
    Validate TTF/OTF/WOFF/WOFF2 font bytes and convert WOFF/WOFF2 to TTF
    so both PyMuPDF and Pillow can render them identically to the browser.
    Returns (ttf_or_otf_bytes, display_name).
    """
    if ext in (".woff", ".woff2"):
        try:
            from fontTools.ttLib import TTFont
            tt = TTFont(io.BytesIO(font_bytes))
            tt.flavor = None
            out = io.BytesIO()
            tt.save(out)
            tt.close()
            converted = out.getvalue()
            fitz_font = fitz.Font(fontbuffer=converted)
            display_name = getattr(fitz_font, "name", None) or "Custom Font"
            return converted, display_name
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted {ext.upper()} font file: {exc}") from exc

    try:
        fitz_font = fitz.Font(fontbuffer=font_bytes)
        display_name = getattr(fitz_font, "name", None) or "Custom Font"
        return font_bytes, display_name
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted {ext.upper()} font file.") from exc


def _pick_existing_path(val) -> str | None:
    if not val:
        return None
    if isinstance(val, (list, tuple)):
        for p in val:
            if p and os.path.exists(p):
                return p
        return None
    return val if os.path.exists(val) else None


def get_curated_font_entry(font_id: str) -> dict | None:
    for entry in CURATED_FONT_CATALOG:
        if entry["id"] == font_id:
            return entry
    return None


def resolve_font_bytes(
    font_id: str | None = None,
    bold: bool = False,
    italic: bool = False,
    custom_font_bytes: bytes | None = None,
) -> tuple[bytes | None, bool, bool]:
    """
    Resolve real TTF/OTF bytes for a font_id or uploaded custom font,
    selecting the matching Bold/Italic variant if available.
    Returns (font_bytes, needs_faux_bold, needs_faux_italic).
    """
    if custom_font_bytes:
        return custom_font_bytes, bold, italic

    if not font_id:
        return None, bold, italic

    with STATE_LOCK:
        custom_meta = CUSTOM_FONTS.get(font_id)
    if not custom_meta:
        custom_meta = load_meta("fonts", font_id)
    if custom_meta and Path(custom_meta["path"]).exists():
        return Path(custom_meta["path"]).read_bytes(), bold, italic

    entry = get_curated_font_entry(font_id)
    if not entry:
        return None, bold, italic

    variants = entry["variants"]
    desired_key = "regular"
    if bold and italic:
        desired_key = "bold_italic"
    elif bold:
        desired_key = "bold"
    elif italic:
        desired_key = "italic"

    chosen_path = _pick_existing_path(variants.get(desired_key))
    needs_faux_bold = False
    needs_faux_italic = False

    if not chosen_path:
        if bold and italic:
            b_path = _pick_existing_path(variants.get("bold"))
            i_path = _pick_existing_path(variants.get("italic"))
            if b_path:
                chosen_path = b_path
                needs_faux_italic = True
            elif i_path:
                chosen_path = i_path
                needs_faux_bold = True
            else:
                chosen_path = _pick_existing_path(variants.get("regular"))
                needs_faux_bold = True
                needs_faux_italic = True
        elif bold:
            chosen_path = _pick_existing_path(variants.get("regular"))
            needs_faux_bold = True
        elif italic:
            chosen_path = _pick_existing_path(variants.get("regular"))
            needs_faux_italic = True
        else:
            chosen_path = _pick_existing_path(variants.get("regular"))

    if chosen_path and os.path.exists(chosen_path):
        return Path(chosen_path).read_bytes(), needs_faux_bold, needs_faux_italic
    return None, bold, italic


def cleanup_stale_files(exclude_job_id: str | None = None) -> None:
    """Remove expired templates, fonts, recipient uploads, generated PDFs, ZIPs, and metadata."""
    now = time.time()
    ttl = RETENTION_SECONDS

    with STATE_LOCK:
        for reg in (TEMPLATES, CUSTOM_FONTS, RECIPIENT_UPLOADS, JOBS):
            expired_keys = [
                k for k, v in reg.items()
                if now - v.get("created_at", 0) > ttl
            ]
            for k in expired_keys:
                reg.pop(k, None)

    for kind in ("templates", "fonts", "recipients", "jobs"):
        for item in list_meta(kind):
            if now - item.get("created_at", 0) > ttl:
                item_id = item.get("id") or item.get("template_id") or item.get("job_id") or item.get("upload_id")
                fpath = item.get("path") or item.get("zip_path")
                if fpath and Path(fpath).exists():
                    try:
                        Path(fpath).unlink()
                    except OSError:
                        pass
                if item_id:
                    delete_meta(kind, item_id)

    for folder in (TEMPLATES_DIR, FONTS_DIR, RECIPIENTS_DIR, ZIPS_DIR, TMP_DIR):
        if not folder.exists():
            continue
        for item in folder.iterdir():
            if item.name.startswith("."):
                continue
            try:
                if now - item.stat().st_mtime > ttl and item.is_file():
                    item.unlink()
            except OSError:
                pass

    if GENERATED_PDFS_DIR.exists():
        for sub in GENERATED_PDFS_DIR.iterdir():
            try:
                if now - sub.stat().st_mtime > ttl:
                    shutil.rmtree(sub, ignore_errors=True)
            except OSError:
                pass

    # On Vercel (/tmp max 512 MB, ~323 MB used by dependencies), keep storage under 80 MB
    # and ensure at least 80 MB free space so active jobs never hit ENOSPC.
    if IS_VERCEL and STORAGE_ROOT.exists():
        max_tmp = min(MAX_STORAGE_BYTES, 80 * 1024 * 1024)
        all_files = []
        total_size = 0
        for folder in (ZIPS_DIR, GENERATED_PDFS_DIR, RECIPIENTS_DIR, TEMPLATES_DIR, TMP_DIR, META_DIR):
            if not folder.exists():
                continue
            for p in folder.rglob("*"):
                if p.is_file():
                    if exclude_job_id and exclude_job_id in p.name:
                        continue
                    try:
                        st = p.stat()
                        all_files.append((st.st_mtime, st.st_size, p))
                        total_size += st.st_size
                    except OSError:
                        pass
        try:
            free_bytes = shutil.disk_usage(STORAGE_ROOT).free
        except OSError:
            free_bytes = max_tmp
        if total_size > max_tmp or free_bytes < 80 * 1024 * 1024:
            all_files.sort(key=lambda item: item[0])
            for _, fsize, fpath in all_files:
                if total_size <= max_tmp * 0.5 and free_bytes >= 90 * 1024 * 1024:
                    break
                try:
                    fpath.unlink()
                    total_size -= fsize
                    free_bytes += fsize
                except OSError:
                    pass


def format_bytes(num_bytes: int) -> str:
    """Format byte size into human-readable string."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def color_int_to_rgb_tuple(color_int: int) -> tuple[float, float, float]:
    """Convert PyMuPDF integer sRGB color to normalized (r, g, b) tuple."""
    r = ((color_int >> 16) & 0xFF) / 255.0
    g = ((color_int >> 8) & 0xFF) / 255.0
    b = (color_int & 0xFF) / 255.0
    return (r, g, b)


def hex_to_rgb_tuple(hex_color: str, fallback: tuple[float, float, float] = (0.1, 0.1, 0.1)) -> tuple[float, float, float]:
    """Convert #RRGGBB hex string to normalized (r, g, b) tuple."""
    if not hex_color:
        return fallback
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        r = int(cleaned[0:2], 16) / 255.0
        g = int(cleaned[2:4], 16) / 255.0
        b = int(cleaned[4:6], 16) / 255.0
        return (r, g, b)
    except ValueError:
        return fallback


def classify_pdf_document(doc: fitz.Document) -> dict:
    """
    Classify PDF into one of three processing modes:
    - Mode A (selectable_text): selectable text only, no embedded images
    - Mode B (image_based): no selectable text (scanned, flattened, or image PDF)
    - Mode C (mixed): contains both selectable text and embedded images
    """
    total_chars = 0
    total_images = 0
    for page in doc:
        text = page.get_text("text") or ""
        total_chars += len(re.sub(r"\s+", "", text))
        total_images += len(page.get_images(full=True))

    if total_chars == 0:
        mode = "image_based"
        label = "Mode B: Image-Based PDF"
    elif total_images > 0:
        mode = "mixed"
        label = "Mode C: Mixed PDF (Text + Images)"
    else:
        mode = "selectable_text"
        label = "Mode A: Selectable-Text PDF"

    return {
        "mode": mode,
        "label": label,
        "total_text_chars": total_chars,
        "image_count": total_images,
    }


def run_ocr_on_page(page: fitz.Page, dpi: int = 200) -> dict:
    """
    Render a PDF page to a high-resolution Pillow image and run Tesseract OCR
    to extract recognized text, word bounding boxes (in PDF points), and confidence.
    Never assumes an existing recipient name can be erased or replaced.
    """
    cmd = _configure_tesseract()
    if not cmd:
        return {
            "available": False,
            "message": "Tesseract OCR executable not installed on system PATH. Manual selection mode is ready.",
            "text": "",
            "average_confidence": 0.0,
            "word_count": 0,
            "words": [],
            "suggested_box": None,
        }

    try:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        scale = 72.0 / float(dpi)

        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        words = []
        confidences = []
        suggested_box = None

        n_items = len(data.get("text", []))
        for i in range(n_items):
            txt = (data["text"][i] or "").strip()
            if not txt:
                continue
            try:
                conf = float(data["conf"][i])
            except (ValueError, TypeError):
                conf = -1.0

            x0 = round(float(data["left"][i]) * scale, 2)
            y0 = round(float(data["top"][i]) * scale, 2)
            x1 = round(x0 + float(data["width"][i]) * scale, 2)
            y1 = round(y0 + float(data["height"][i]) * scale, 2)

            if conf >= 0:
                confidences.append(conf)

            words.append({
                "text": txt,
                "confidence": round(conf, 1) if conf >= 0 else None,
                "bbox": [x0, y0, x1, y1],
            })

            if suggested_box is None and "{{name}}" in txt.lower():
                suggested_box = {
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "page_index": page.number,
                }

        recognized_text = " ".join(w["text"] for w in words)
        avg_conf = round(sum(confidences) / len(confidences), 1) if confidences else 0.0

        return {
            "available": True,
            "message": f"OCR extracted {len(words)} word(s) with {avg_conf}% average confidence.",
            "text": recognized_text,
            "average_confidence": avg_conf,
            "word_count": len(words),
            "words": words[:120],
            "suggested_box": suggested_box,
        }
    except Exception as exc:
        return {
            "available": False,
            "message": f"OCR unavailable ({exc}). Manual selection mode is ready.",
            "text": "",
            "average_confidence": 0.0,
            "word_count": 0,
            "words": [],
            "suggested_box": None,
        }


def color_int_to_hex(color_int: int) -> str:
    """Convert PyMuPDF integer sRGB color to #RRGGBB hex string."""
    return f"#{color_int & 0xFFFFFF:06X}"


def sanitize_filename_part(value: str, fallback: str = "recipient") -> str:
    """Create a filesystem-safe filename component while preserving Unicode letters."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._ ")
    if not cleaned:
        return fallback
    return cleaned[:60]


def make_unique_pdf_filename(prefix: str, recipient_name: str, used_lower: set[str]) -> str:
    """Generate a unique, safe PDF filename for a recipient."""
    safe_prefix = sanitize_filename_part(prefix, fallback="certificate")
    safe_name = sanitize_filename_part(recipient_name, fallback="recipient")
    base = f"{safe_prefix}_{safe_name}" if safe_prefix else safe_name
    candidate = f"{base}.pdf"
    counter = 2
    while candidate.lower() in used_lower:
        candidate = f"{base}_{counter}.pdf"
        counter += 1
    used_lower.add(candidate.lower())
    return candidate


def find_split_span_matches(page: fitz.Page) -> list[dict]:
    """
    Detect {{NAME}} when it is split across multiple text spans on the same line
    (e.g. ['{{', 'NAME', '}}']). Never guesses or matches unrelated text.
    """
    matches = []
    text_dict = page.get_text("dict")
    target_upper = PLACEHOLDER_TEXT.upper()

    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue

            # Build cumulative character offsets across spans in this line
            joined = ""
            span_ranges = []
            for span in spans:
                stext = span.get("text", "")
                start = len(joined)
                joined += stext
                end = len(joined)
                span_ranges.append((start, end, span))

            # Normalize spaces inside braces only if exact {{NAME}} isn't in joined
            search_idx = 0
            joined_upper = joined.upper()
            while True:
                idx = joined_upper.find(target_upper, search_idx)
                if idx == -1:
                    break
                match_end = idx + len(target_upper)
                involved = [
                    sp for (s, e, sp) in span_ranges
                    if e > idx and s < match_end
                ]
                if len(involved) > 1:
                    union_rect = fitz.Rect(involved[0]["bbox"])
                    for sp in involved[1:]:
                        union_rect |= fitz.Rect(sp["bbox"])
                    primary = max(involved, key=lambda sp: len(sp.get("text", "")))
                    origin = primary.get("origin")
                    origin_y = float(origin[1]) if origin and len(origin) == 2 else union_rect.y1 - (union_rect.height * 0.2)
                    matches.append({
                        "rect": union_rect,
                        "font_size": float(primary.get("size", 24.0)),
                        "color_int": int(primary.get("color", 0x1A1A1A)),
                        "origin_y": origin_y,
                        "split_spans": [sp.get("text", "") for sp in involved],
                    })
                search_idx = match_end

    return matches


def diagnose_pdf_template(doc: fitz.Document) -> dict:
    """
    Extract all selectable text from the PDF and diagnose whether {{NAME}}
    is present, split across multiple text spans, missing, or image-based.
    """
    page_texts = []
    total_images = 0
    split_details = []
    search_hits = 0

    for page_index in range(len(doc)):
        page = doc[page_index]
        page_text = page.get_text("text") or ""
        page_texts.append(f"--- Page {page_index + 1} ---\n{page_text.strip()}" if page_text.strip() else f"--- Page {page_index + 1} ---\n(No selectable text)")
        total_images += len(page.get_images(full=True))

        hits = page.search_for(PLACEHOLDER_TEXT)
        if not hits:
            for variant in ("{{name}}", "{{Name}}", "{{ NAME }}", "{{ name }}"):
                hits = page.search_for(variant)
                if hits:
                    break
        search_hits += len(hits)

        split_matches = find_split_span_matches(page)
        for sm in split_matches:
            split_details.append({
                "page": page_index + 1,
                "spans": sm["split_spans"],
            })

    extracted_text = "\n\n".join(page_texts)
    raw_combined = "\n".join((doc[i].get_text("text") or "") for i in range(len(doc)))
    total_text_chars = len(re.sub(r"\s+", "", raw_combined))
    placeholder_in_text = PLACEHOLDER_TEXT.lower() in raw_combined.lower()
    collapsed_no_ws = re.sub(r"\s+", "", raw_combined).lower()
    split_across_whitespace = (not placeholder_in_text) and ("{{name}}" in collapsed_no_ws)

    if search_hits > 0:
        status = "found"
        message = f"Placeholder {PLACEHOLDER_TEXT} detected cleanly ({search_hits} occurrence(s))."
    elif split_details:
        status = "found_split"
        message = (
            f"Placeholder {PLACEHOLDER_TEXT} was split across multiple text spans "
            f"({split_details[0]['spans']}) and has been automatically re-linked."
        )
    elif total_text_chars == 0:
        status = "image_based"
        message = (
            "No selectable text was found in this PDF (it appears to be image-based or flattened). "
            "Please export your authorized blank certificate with selectable {{NAME}} text."
        )
    elif split_across_whitespace:
        status = "split_unrecoverable"
        message = (
            "Placeholder {{NAME}} appears in the PDF text but is split across separate lines or "
            "disconnected text blocks with whitespace/line breaks inside it. Please place {{NAME}} "
            "as a single continuous text box in your template."
        )
    else:
        status = "missing"
        message = (
            f"Placeholder {PLACEHOLDER_TEXT} is missing from the PDF's selectable text. "
            "Please add {{NAME}} to your authorized blank certificate template."
        )

    return {
        "status": status,
        "message": message,
        "page_count": len(doc),
        "total_text_chars": total_text_chars,
        "image_count": total_images,
        "placeholder_in_text": placeholder_in_text or split_across_whitespace,
        "span_split_detected": bool(split_details) or split_across_whitespace,
        "split_details": split_details,
        "extracted_text": extracted_text,
    }


def extract_placeholder_locations(doc: fitz.Document) -> list[dict]:
    """
    Locate all occurrences of {{NAME}} in a PDF document (including split spans on the same line)
    and extract their bounding boxes, font sizes, colors, and text baselines.
    """
    locations = []
    for page_index in range(len(doc)):
        page = doc[page_index]
        rects = page.search_for(PLACEHOLDER_TEXT)
        if not rects:
            for variant in ("{{name}}", "{{Name}}", "{{ NAME }}", "{{ name }}"):
                rects = page.search_for(variant)
                if rects:
                    break

        if rects:
            text_dict = page.get_text("dict")
            spans = []
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        spans.append(span)

            for rect in rects:
                matched_size = None
                matched_color = 0x1A1A1A
                matched_origin_y = None
                best_overlap = 0.0

                for span in spans:
                    span_rect = fitz.Rect(span["bbox"])
                    inter = rect & span_rect
                    if inter.is_empty:
                        continue
                    area = inter.get_area()
                    if area > best_overlap:
                        best_overlap = area
                        matched_size = float(span.get("size", 24.0))
                        matched_color = int(span.get("color", 0x1A1A1A))
                        origin = span.get("origin")
                        if origin and len(origin) == 2:
                            matched_origin_y = float(origin[1])

                if matched_size is None:
                    matched_size = max(12.0, min(48.0, rect.height * 0.78))
                if matched_origin_y is None:
                    matched_origin_y = rect.y1 - (rect.height * 0.2)

                locations.append({
                    "page_index": page_index,
                    "rect": rect,
                    "font_size": matched_size,
                    "color_int": matched_color,
                    "color_rgb": color_int_to_rgb_tuple(matched_color),
                    "origin_y": matched_origin_y,
                    "split_span": False,
                })
            continue

        # Fallback: check for {{NAME}} split across multiple spans on the same line
        split_matches = find_split_span_matches(page)
        for sm in split_matches:
            locations.append({
                "page_index": page_index,
                "rect": sm["rect"],
                "font_size": sm["font_size"],
                "color_int": sm["color_int"],
                "color_rgb": color_int_to_rgb_tuple(sm["color_int"]),
                "origin_y": sm["origin_y"],
                "split_span": True,
            })

    return locations


def validate_pdf_bytes(pdf_bytes: bytes, require_placeholder: bool = False) -> tuple[bool, str, list[dict], int, dict | None]:
    """
    Validate that uploaded bytes form a readable, unencrypted PDF.
    Classifies PDF into Mode A (selectable_text), Mode B (image_based), or Mode C (mixed),
    runs diagnostics + OCR when appropriate, and locates {{NAME}} if present.
    """
    if not pdf_bytes:
        return False, "The uploaded PDF file is empty.", [], 0, None
    if len(pdf_bytes) > MAX_TEMPLATE_BYTES:
        return False, f"Template PDF exceeds the {format_bytes(MAX_TEMPLATE_BYTES)} size limit.", [], 0, None
    if not pdf_bytes.lstrip()[:5].startswith(b"%PDF-"):
        return False, "Invalid PDF file content. Please upload a valid PDF document.", [], 0, None

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return False, "Could not parse the PDF file. The file may be corrupted.", [], 0, None

    try:
        if doc.needs_pass or doc.is_encrypted:
            return False, "Encrypted or password-protected PDFs are not supported.", [], 0, None
        page_count = len(doc)
        if page_count < 1:
            return False, "The PDF template contains no pages.", [], 0, None

        classification = classify_pdf_document(doc)
        diagnostics = diagnose_pdf_template(doc)
        locations = extract_placeholder_locations(doc)

        first_page = doc[0]
        page_width = float(first_page.rect.width)
        page_height = float(first_page.rect.height)
        pages_meta = [
            {
                "page_index": i,
                "width": round(float(doc[i].rect.width), 2),
                "height": round(float(doc[i].rect.height), 2),
            }
            for i in range(page_count)
        ]

        ocr_result = None
        if classification["mode"] in ("image_based", "mixed") and not locations:
            ocr_result = run_ocr_on_page(first_page, dpi=200)

        meta_info = {
            "classification": classification,
            "diagnostics": diagnostics,
            "ocr": ocr_result,
            "page_width": page_width,
            "page_height": page_height,
            "pages": pages_meta,
            "has_placeholder": bool(locations),
            "requires_manual_selection": not bool(locations),
        }

        if require_placeholder and not locations:
            return False, diagnostics["message"], [], page_count, meta_info

        return True, "", locations, page_count, meta_info
    finally:
        doc.close()


def convert_image_to_pdf(raw_bytes: bytes, safe_name: str) -> bytes:
    """Validate an uploaded image (PNG/JPG/JPEG/WEBP) and wrap it into a proportional 1-page PDF."""
    if not raw_bytes:
        raise ValueError(f"Uploaded image '{safe_name}' is empty.")
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img).convert("RGB")
    except Exception as exc:
        raise ValueError(f"Image '{safe_name}' is corrupted or unreadable ({exc}).") from exc

    if img.width < 50 or img.height < 50:
        raise ValueError(f"Image '{safe_name}' is too small ({img.width}x{img.height}px). Minimum is 50x50px.")

    # Preserve exact aspect ratio at print-friendly PDF point dimensions
    max_pt = 842.0
    if img.width >= img.height:
        width_pt = max_pt
        height_pt = max(100.0, max_pt * (img.height / float(img.width)))
    else:
        height_pt = max_pt
        width_pt = max(100.0, max_pt * (img.width / float(img.height)))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    doc = fitz.open()
    try:
        page = doc.new_page(width=width_pt, height=height_pt)
        page.insert_image(page.rect, stream=buf.getvalue())
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def _delegate_file_to_worker(endpoint_path: str, filename: str, raw_bytes: bytes, content_type: str = "application/octet-stream") -> tuple[int, bytes]:
    """Send a multipart file request to the configured external Processing Worker."""
    import urllib.request
    import urllib.error

    boundary = f"----CertWorker{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8") + raw_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if WORKER_SHARED_SECRET:
        headers["X-Worker-Secret"] = WORKER_SHARED_SECRET

    req = urllib.request.Request(
        f"{PROCESSING_WORKER_URL}{endpoint_path}",
        data=body,
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def convert_office_to_pdf(raw_bytes: bytes, ext: str, safe_name: str) -> bytes:
    """Validate DOCX/PPTX integrity and convert to PDF via LibreOffice or external worker."""
    if not raw_bytes:
        raise ValueError(f"Uploaded file '{safe_name}' is empty.")

    # Validate OOXML zip structure first so corrupted/encrypted files fail clearly
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            names = set(zf.namelist())
            if ext == ".docx" and "word/document.xml" not in names:
                raise ValueError(f"'{safe_name}' is not a valid Word (.docx) document.")
            if ext == ".pptx" and not any(n.startswith("ppt/slides/slide") for n in names):
                raise ValueError(f"'{safe_name}' is not a valid PowerPoint (.pptx) presentation.")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"'{safe_name}' is corrupted or encrypted and cannot be opened.") from exc

    soffice = _find_libreoffice()
    if not soffice:
        if PROCESSING_WORKER_URL:
            status, payload = _delegate_file_to_worker("/worker/convert-office", safe_name, raw_bytes)
            if status == 200 and payload.lstrip()[:5].startswith(b"%PDF-"):
                return payload
            raise RuntimeError(f"Worker conversion failed for '{safe_name}'.")
        raise RuntimeError(
            f"Cannot convert '{safe_name}' ({ext.upper()}): LibreOffice (soffice) is not installed on this system. "
            "Configure PROCESSING_WORKER_URL for Vercel, or export your template as PDF/PNG."
        )

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        in_path = tmp_path / f"input{ext}"
        in_path.write_bytes(raw_bytes)
        proc = subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(tmp_path), str(in_path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        out_pdf = tmp_path / "input.pdf"
        if proc.returncode != 0 or not out_pdf.exists():
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"LibreOffice failed to convert '{safe_name}' to PDF. {detail}")
        return out_pdf.read_bytes()


def decode_text_bytes(raw_bytes: bytes) -> str:
    """Decode uploaded TXT or CSV bytes safely."""
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Unable to decode file text. Please save the file as UTF-8.")


def parse_names_from_text(text: str) -> list[str]:
    """Parse newline-separated recipient names, trimming whitespace and skipping blanks."""
    if not text:
        return []
    names = []
    for line in text.splitlines():
        cleaned = line.strip()
        if cleaned:
            names.append(cleaned)
    return names


def _extract_docx_sources(raw_bytes: bytes, safe_name: str) -> dict[str, list[str]]:
    """
    Extract paragraphs and table-cell text from a .docx file.
    Uses python-docx if available, falling back to pure-stdlib OOXML parsing if lxml is blocked.
    """
    try:
        import docx as python_docx
        document = python_docx.Document(io.BytesIO(raw_bytes))
        paragraphs = [p.text.strip() for p in document.paragraphs if p.text and p.text.strip()]
        tables: dict[str, list[str]] = {}
        for t_idx, table in enumerate(document.tables, start=1):
            cells = []
            for row in table.rows:
                for cell in row.cells:
                    txt = cell.text.strip()
                    if txt:
                        cells.append(txt)
            if cells:
                tables[f"Table {t_idx}"] = cells
    except ImportError:
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                xml_bytes = zf.read("word/document.xml")
        except Exception as exc:
            raise ValueError(f"Word document '{safe_name}' is corrupted or unreadable.") from exc

        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        body = root.find("w:body", ns)
        if body is None:
            raise ValueError(f"Word document '{safe_name}' has no readable body.")

        paragraphs = []
        for p in body.findall("w:p", ns):
            text = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
            if text:
                paragraphs.append(text)

        tables = {}
        for t_idx, tbl in enumerate(body.findall("w:tbl", ns), start=1):
            cells = []
            for tc in tbl.findall(".//w:tc", ns):
                cell_text = " ".join(
                    "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
                    for p in tc.findall("w:p", ns)
                ).strip()
                if cell_text:
                    cells.append(cell_text)
            if cells:
                tables[f"Table {t_idx}"] = cells
    except Exception as exc:
        raise ValueError(f"Word document '{safe_name}' could not be read ({exc}).") from exc

    all_items = list(paragraphs)
    for t_cells in tables.values():
        all_items.extend(t_cells)

    sources = {"All Text (Paragraphs + Tables)": all_items}
    if paragraphs:
        sources["Paragraphs Only"] = paragraphs
    sources.update(tables)
    return sources


def extract_recipients_from_file_bytes(
    filename: str,
    raw_bytes: bytes,
    sheet: str | None = None,
    column: str | None = None,
    source: str | None = None,
    json_field: str | None = None,
) -> dict:
    """
    Universal recipient extraction engine supporting:
    TXT, CSV, XLSX, XLS, DOCX, PDF (text + OCR), JSON, and PNG/JPG/JPEG (OCR).
    """
    if not raw_bytes:
        raise ValueError(f"Uploaded file '{filename}' is empty.")
    if len(raw_bytes) > MAX_LIST_BYTES:
        raise ValueError(f"File '{filename}' exceeds the {format_bytes(MAX_LIST_BYTES)} limit.")

    safe_name = secure_filename(filename) or filename
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_RECIPIENT_EXTENSIONS:
        raise ValueError(
            f"Unsupported recipient file format '{ext}' in '{safe_name}'. "
            f"Supported: {', '.join(sorted(ALLOWED_RECIPIENT_EXTENSIONS))}."
        )

    # 1. TXT (streaming line reader to handle large files with low memory)
    if ext == ".txt":
        names: list[str] = []
        empty_rows = 0
        bio = io.BytesIO(raw_bytes)
        try:
            text_stream = io.TextIOWrapper(bio, encoding="utf-8-sig", errors="strict")
            for raw_line in text_stream:
                cleaned = raw_line.strip()
                if cleaned:
                    names.append(cleaned)
                else:
                    empty_rows += 1
        except UnicodeDecodeError:
            bio.seek(0)
            names = []
            empty_rows = 0
            text_stream = io.TextIOWrapper(bio, encoding="latin-1")
            for raw_line in text_stream:
                cleaned = raw_line.strip()
                if cleaned:
                    names.append(cleaned)
                else:
                    empty_rows += 1
        if not names:
            raise ValueError(f"No valid recipient names found in '{safe_name}'.")
        return {
            "format": "txt",
            "filename": safe_name,
            "names": names,
            "empty_rows": empty_rows,
        }

    # 2. CSV (streaming csv.reader to handle large files with low memory)
    if ext == ".csv":
        bio = io.BytesIO(raw_bytes)
        try:
            text_stream = io.TextIOWrapper(bio, encoding="utf-8-sig", errors="strict", newline="")
            rows = [r for r in csv.reader(text_stream) if any(c.strip() for c in r)]
        except UnicodeDecodeError:
            bio.seek(0)
            text_stream = io.TextIOWrapper(bio, encoding="latin-1", newline="")
            rows = [r for r in csv.reader(text_stream) if any(c.strip() for c in r)]
        except csv.Error as exc:
            raise ValueError(f"Invalid CSV format in '{safe_name}': {exc}") from exc
        if not rows:
            raise ValueError(f"CSV file '{safe_name}' contains no records.")

        max_cols = max(len(r) for r in rows)
        first_row = [c.strip() for c in rows[0]]
        has_header = any(c.lower() in ("name", "recipient", "full name", "student", "email") for c in first_row)

        columns = []
        for idx in range(max_cols):
            label = first_row[idx] if (has_header and idx < len(first_row) and first_row[idx]) else f"Column {idx + 1}"
            columns.append({"index": idx, "label": label})

        selected_idx = 0
        if column is not None and str(column).strip() != "":
            try:
                selected_idx = int(column)
            except ValueError:
                for c in columns:
                    if c["label"].lower() == str(column).strip().lower():
                        selected_idx = c["index"]
                        break
        elif has_header:
            for c in columns:
                if c["label"].lower() in ("name", "recipient", "full name"):
                    selected_idx = c["index"]
                    break

        data_rows = rows[1:] if has_header else rows
        names = [r[selected_idx].strip() for r in data_rows if selected_idx < len(r) and r[selected_idx].strip()]
        if not names:
            raise ValueError(f"No valid names found in the selected column of '{safe_name}'.")
        return {
            "format": "csv",
            "filename": safe_name,
            "names": names,
            "columns": columns,
            "selected_column": selected_idx,
            "has_header": has_header,
        }

    # 3. XLSX (openpyxl)
    if ext == ".xlsx":
        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        except Exception as exc:
            raise ValueError(f"Excel file '{safe_name}' is corrupted, password-protected, or unreadable.") from exc
        try:
            sheets = wb.sheetnames
            if not sheets:
                raise ValueError(f"Excel file '{safe_name}' has no sheets.")
            selected_sheet = sheet if (sheet and sheet in sheets) else sheets[0]
            ws = wb[selected_sheet]
            rows = [[("" if cell is None else str(cell).strip()) for cell in row] for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(r)]
        finally:
            wb.close()

        if not rows:
            raise ValueError(f"Sheet '{selected_sheet}' in '{safe_name}' is empty.")

        max_cols = max(len(r) for r in rows)
        first_row = rows[0]
        has_header = any(c.lower() in ("name", "recipient", "full name", "student") for c in first_row)
        columns = [
            {"index": idx, "label": first_row[idx] if (has_header and idx < len(first_row) and first_row[idx]) else f"Column {idx + 1}"}
            for idx in range(max_cols)
        ]

        selected_idx = 0
        if column is not None and str(column).strip() != "":
            try:
                selected_idx = int(column)
            except ValueError:
                pass
        elif has_header:
            for c in columns:
                if c["label"].lower() in ("name", "recipient", "full name"):
                    selected_idx = c["index"]
                    break

        data_rows = rows[1:] if has_header else rows
        names = [r[selected_idx] for r in data_rows if selected_idx < len(r) and r[selected_idx]]
        if not names:
            raise ValueError(f"No valid names found in '{selected_sheet}' of '{safe_name}'.")
        return {
            "format": "xlsx",
            "filename": safe_name,
            "names": names,
            "sheets": sheets,
            "selected_sheet": selected_sheet,
            "columns": columns,
            "selected_column": selected_idx,
        }

    # 4. XLS (xlrd)
    if ext == ".xls":
        try:
            wb = xlrd.open_workbook(file_contents=raw_bytes)
        except Exception as exc:
            raise ValueError(f"Legacy Excel file '{safe_name}' is corrupted, password-protected, or unreadable.") from exc
        sheets = wb.sheet_names()
        if not sheets:
            raise ValueError(f"Excel file '{safe_name}' has no sheets.")
        selected_sheet = sheet if (sheet and sheet in sheets) else sheets[0]
        ws = wb.sheet_by_name(selected_sheet)
        rows = [
            [str(ws.cell_value(r_idx, c_idx)).strip() for c_idx in range(ws.ncols)]
            for r_idx in range(ws.nrows)
        ]
        rows = [r for r in rows if any(r)]
        if not rows:
            raise ValueError(f"Sheet '{selected_sheet}' in '{safe_name}' is empty.")

        max_cols = max(len(r) for r in rows)
        first_row = rows[0]
        has_header = any(c.lower() in ("name", "recipient", "full name", "student") for c in first_row)
        columns = [
            {"index": idx, "label": first_row[idx] if (has_header and idx < len(first_row) and first_row[idx]) else f"Column {idx + 1}"}
            for idx in range(max_cols)
        ]

        selected_idx = 0
        if column is not None and str(column).strip() != "":
            try:
                selected_idx = int(column)
            except ValueError:
                pass
        elif has_header:
            for c in columns:
                if c["label"].lower() in ("name", "recipient", "full name"):
                    selected_idx = c["index"]
                    break

        data_rows = rows[1:] if has_header else rows
        names = [r[selected_idx] for r in data_rows if selected_idx < len(r) and r[selected_idx]]
        if not names:
            raise ValueError(f"No valid names found in '{selected_sheet}' of '{safe_name}'.")
        return {
            "format": "xls",
            "filename": safe_name,
            "names": names,
            "sheets": sheets,
            "selected_sheet": selected_sheet,
            "columns": columns,
            "selected_column": selected_idx,
        }

    # 5. DOCX
    if ext == ".docx":
        sources = _extract_docx_sources(raw_bytes, safe_name)
        source_names = list(sources.keys())
        selected_source = source if (source and source in sources) else source_names[0]
        names = sources[selected_source]
        if not names:
            raise ValueError(f"No text found in '{safe_name}'.")
        return {
            "format": "docx",
            "filename": safe_name,
            "names": names,
            "sources": source_names,
            "selected_source": selected_source,
        }

    # 6. JSON
    if ext == ".json":
        try:
            content = decode_text_bytes(raw_bytes)
            parsed = json.loads(content)
        except Exception as exc:
            raise ValueError(f"Invalid JSON in '{safe_name}': {exc}") from exc

        fields: list[str] = []
        records: list = []

        if isinstance(parsed, list):
            records = parsed
        elif isinstance(parsed, dict):
            # Find array values in top-level dict
            list_keys = [k for k, v in parsed.items() if isinstance(v, list)]
            if list_keys:
                # If a nested list key is selected or auto-picked
                for lk in list_keys:
                    if parsed[lk] and isinstance(parsed[lk][0], dict):
                        for k in parsed[lk][0].keys():
                            fields.append(f"{lk}.{k}")
                    elif parsed[lk]:
                        fields.append(lk)
                chosen = json_field if (json_field and json_field in fields) else (fields[0] if fields else "")
                if "." in chosen:
                    lk, subk = chosen.split(".", 1)
                    names = [str(item.get(subk, "")).strip() for item in parsed[lk] if isinstance(item, dict) and str(item.get(subk, "")).strip()]
                elif chosen:
                    names = [str(item).strip() for item in parsed[chosen] if str(item).strip()]
                else:
                    names = []
                if not names:
                    raise ValueError(f"No recipient names found in JSON file '{safe_name}'.")
                return {
                    "format": "json",
                    "filename": safe_name,
                    "names": names,
                    "fields": fields,
                    "selected_field": chosen,
                }
            raise ValueError(f"JSON object in '{safe_name}' does not contain a recipient list.")
        else:
            raise ValueError(f"JSON root in '{safe_name}' must be an array or object containing an array.")

        if not records:
            raise ValueError(f"JSON array in '{safe_name}' is empty.")

        if all(isinstance(r, str) for r in records):
            names = [r.strip() for r in records if r.strip()]
            return {"format": "json", "filename": safe_name, "names": names, "fields": ["(root array)"], "selected_field": "(root array)"}

        obj_records = [r for r in records if isinstance(r, dict)]
        if obj_records:
            seen_keys = []
            for r in obj_records[:20]:
                for k in r.keys():
                    if k not in seen_keys:
                        seen_keys.append(k)
            fields = seen_keys
            chosen = json_field if (json_field and json_field in fields) else next(
                (k for k in fields if k.lower() in ("name", "recipient", "full_name", "fullname")),
                fields[0],
            )
            names = [str(r.get(chosen, "")).strip() for r in obj_records if str(r.get(chosen, "")).strip()]
            if not names:
                raise ValueError(f"No valid values found for field '{chosen}' in '{safe_name}'.")
            return {
                "format": "json",
                "filename": safe_name,
                "names": names,
                "fields": fields,
                "selected_field": chosen,
            }

        raise ValueError(f"Unsupported JSON structure in '{safe_name}'.")

    # 7. PDF (selectable text first, OCR fallback for scanned PDFs)
    if ext == ".pdf":
        try:
            doc = fitz.open(stream=raw_bytes, filetype="pdf")
        except Exception as exc:
            raise ValueError(f"PDF file '{safe_name}' is corrupted or unreadable.") from exc
        try:
            if doc.needs_pass or doc.is_encrypted:
                raise ValueError(f"PDF file '{safe_name}' is password-protected.")
            all_lines = []
            for page in doc:
                all_lines.extend(parse_names_from_text(page.get_text("text") or ""))

            if all_lines:
                return {
                    "format": "pdf",
                    "filename": safe_name,
                    "names": all_lines,
                    "extraction_method": "selectable_text",
                }

            # Scanned / image-based PDF -> OCR
            ocr_lines = []
            confs = []
            for page in doc:
                ocr = run_ocr_on_page(page, dpi=200)
                if not ocr["available"]:
                    raise RuntimeError(
                        f"'{safe_name}' is a scanned/image-based PDF, and Tesseract OCR is not installed on this system. "
                        "Install Tesseract OCR (e.g. 'winget install UB-Mannheim.TesseractOCR') to extract names from scanned PDFs."
                    )
                if ocr["text"]:
                    pix = page.get_pixmap(dpi=200, alpha=False)
                    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
                    raw_ocr = pytesseract.image_to_string(img)
                    ocr_lines.extend(parse_names_from_text(raw_ocr))
                    confs.append(ocr["average_confidence"])

            if not ocr_lines:
                raise ValueError(f"OCR could not detect any text in '{safe_name}'.")
            avg_conf = round(sum(confs) / len(confs), 1) if confs else 0.0
            return {
                "format": "pdf",
                "filename": safe_name,
                "names": ocr_lines,
                "extraction_method": "ocr",
                "ocr_confidence": avg_conf,
            }
        finally:
            doc.close()

    # 8. PNG / JPG / JPEG (OCR)
    if ext in (".png", ".jpg", ".jpeg"):
        try:
            with Image.open(io.BytesIO(raw_bytes)) as probe:
                probe.verify()
            img = Image.open(io.BytesIO(raw_bytes))
            img = ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            raise ValueError(f"Image '{safe_name}' is corrupted or unreadable.") from exc

        cmd = _configure_tesseract()
        if not cmd:
            raise RuntimeError(
                f"Cannot extract names from '{safe_name}': Tesseract OCR is not installed on this system. "
                "Install Tesseract OCR (e.g. 'winget install UB-Mannheim.TesseractOCR') to enable image OCR."
            )

        raw_ocr = pytesseract.image_to_string(img)
        names = parse_names_from_text(raw_ocr)
        if not names:
            raise ValueError(f"OCR did not detect any readable lines in '{safe_name}'.")
        return {
            "format": "image",
            "filename": safe_name,
            "names": names,
            "extraction_method": "ocr",
        }

    raise ValueError(f"Unsupported format for '{safe_name}'.")


def parse_names_from_file(filename: str, raw_bytes: bytes) -> tuple[list[str], str | None]:
    """
    Parse recipient names from a TXT or CSV file.
    For CSV: uses the 'name' column (case-insensitive) if present, otherwise the first column.
    Returns (names, error_message).
    """
    if not raw_bytes:
        return [], "The uploaded recipient file is empty."
    if len(raw_bytes) > MAX_LIST_BYTES:
        return [], f"Recipient file exceeds the {format_bytes(MAX_LIST_BYTES)} limit."

    ext = Path(filename).suffix.lower()
    if ext not in (".txt", ".csv"):
        return [], "Unsupported recipient file format. Please upload a .txt or .csv file."

    try:
        content = decode_text_bytes(raw_bytes)
    except ValueError as exc:
        return [], str(exc)

    if ext == ".txt":
        names = parse_names_from_text(content)
        if not names:
            return [], "No valid recipient names were found in the TXT file."
        return names, None

    # CSV parsing
    try:
        rows = list(csv.reader(io.StringIO(content)))
    except csv.Error as exc:
        return [], f"Invalid CSV format: {exc}"

    non_empty_rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not non_empty_rows:
        return [], "The CSV file contains no recipient records."

    header = [cell.strip().lower() for cell in non_empty_rows[0]]
    name_col_idx = None
    for idx, col in enumerate(header):
        if col == "name":
            name_col_idx = idx
            break

    names = []
    if name_col_idx is not None:
        data_rows = non_empty_rows[1:]
        col_idx = name_col_idx
    else:
        data_rows = non_empty_rows
        col_idx = 0

    for row in data_rows:
        if col_idx < len(row):
            val = row[col_idx].strip()
            if val:
                names.append(val)

    if not names:
        return [], "No valid recipient names were found in the CSV file."

    return names, None


def combine_and_deduplicate_names(
    manual_names: list[str],
    imported_names: list[str],
) -> tuple[list[str], int]:
    """Combine manual and imported names, removing duplicates while preserving order."""
    seen = set()
    unique_names = []
    duplicates_removed = 0

    for name in manual_names + imported_names:
        normalized = name.strip()
        if not normalized:
            continue
        if normalized in seen:
            duplicates_removed += 1
        else:
            seen.add(normalized)
            unique_names.append(normalized)

    return unique_names, duplicates_removed


def is_ascii(text: str) -> bool:
    return all(ord(ch) < 128 for ch in text)


def font_supports_text(font: fitz.Font, text: str) -> bool:
    """Check whether a PyMuPDF Font has glyphs for all printable characters in text."""
    for ch in text:
        if ch.isspace():
            continue
        if font.has_glyph(ord(ch)) <= 0:
            return False
    return True


def get_fallback_unicode_font_path(text: str) -> str | None:
    """Find a system TTF/TTC font path that supports all printable characters in text."""
    candidate_paths = (
        [
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\Nirmala.ttf",
            r"C:\Windows\Fonts\Nirmala.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        ]
        if is_ascii(text)
        else [
            r"C:\Windows\Fonts\Nirmala.ttf",
            r"C:\Windows\Fonts\Nirmala.ttc",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\tahoma.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for fpath in candidate_paths:
        if os.path.exists(fpath):
            try:
                candidate = fitz.Font(fontfile=fpath)
                if font_supports_text(candidate, text):
                    return fpath
            except Exception:
                continue
    for fpath in candidate_paths:
        if os.path.exists(fpath):
            return fpath
    return None


def load_pil_font(recipient_name: str, font_px: int, custom_font_bytes: bytes | None = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a Pillow TrueType font supporting custom uploads and Unicode fallback."""
    size = max(8, int(font_px))
    if custom_font_bytes:
        try:
            fitz_custom = fitz.Font(fontbuffer=custom_font_bytes)
            if font_supports_text(fitz_custom, recipient_name):
                return ImageFont.truetype(io.BytesIO(custom_font_bytes), size=size)
        except Exception:
            pass

    fallback_path = get_fallback_unicode_font_path(recipient_name)
    if fallback_path:
        try:
            return ImageFont.truetype(fallback_path, size=size)
        except Exception:
            pass

    return ImageFont.load_default()


def get_fallback_unicode_font(text: str) -> fitz.Font:
    """
    Return a PyMuPDF Font that can render the given text.
    Uses helv for ASCII and searches common system Unicode fonts for non-ASCII scripts.
    """
    if is_ascii(text):
        return fitz.Font("helv")

    candidate_paths = [
        r"C:\Windows\Fonts\Nirmala.ttf",
        r"C:\Windows\Fonts\Nirmala.ttc",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for fpath in candidate_paths:
        if os.path.exists(fpath):
            try:
                candidate = fitz.Font(fontfile=fpath)
                if font_supports_text(candidate, text):
                    return candidate
            except Exception:
                continue

    for fpath in candidate_paths:
        if os.path.exists(fpath):
            try:
                return fitz.Font(fontfile=fpath)
            except Exception:
                continue

    return fitz.Font("helv")


BATCH_CHUNK_SIZE = int(os.environ.get("BATCH_CHUNK_SIZE", "50" if IS_VERCEL else "100"))
BATCH_META_FLUSH_EVERY = 25


class PreparedTemplateContext:
    """
    Pre-loaded template, font, and pre-rendered background / pre-redacted PDF
    shared across all recipients in a single generation job so expensive setup
    runs ONCE instead of N times.
    """

    def __init__(
        self,
        template_bytes: bytes,
        custom_font_bytes: bytes | None = None,
        auto_fit: bool = True,
        preserve_style: bool = True,
        font_size_override: float | None = None,
        selection_box: dict | None = None,
        text_color_hex: str | None = None,
        alignment: str = "center",
        font_id: str | None = None,
        bold: bool = False,
        italic: bool = False,
        letter_spacing: float = 0.0,
    ):
        self.template_bytes = template_bytes
        self.auto_fit = auto_fit
        self.preserve_style = preserve_style
        self.font_size_override = font_size_override
        self.selection_box = selection_box
        self.text_color_hex = text_color_hex
        self.alignment = (alignment or "center").lower()
        self.letter_spacing = float(letter_spacing or 0.0)

        self.resolved_font_bytes, self.needs_faux_bold, _ = resolve_font_bytes(
            font_id=font_id,
            bold=bold,
            italic=italic,
            custom_font_bytes=custom_font_bytes,
        )
        self.custom_fitz_font = fitz.Font(fontbuffer=self.resolved_font_bytes) if self.resolved_font_bytes else None
        self.helv_font = fitz.Font("helv")
        self.pil_font_cache: dict[tuple[int, str], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

        doc = fitz.open(stream=template_bytes, filetype="pdf")
        try:
            self.page_count = len(doc)
            locations = extract_placeholder_locations(doc)
            self.is_placeholder_mode = bool(locations)

            if self.is_placeholder_mode:
                self.by_page: dict[int, list[dict]] = {}
                for loc in locations:
                    self.by_page.setdefault(loc["page_index"], []).append(loc)

                # Pre-redact {{NAME}} placeholders ONCE for the whole batch
                for p_idx, page_locs in self.by_page.items():
                    page = doc[p_idx]
                    for loc in page_locs:
                        r = loc["rect"]
                        redact_rect = fitz.Rect(r.x0 - 1.0, r.y0 - 1.0, r.x1 + 1.0, r.y1 + 1.0)
                        page.add_redact_annot(redact_rect, fill=False)
                    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

                self.redacted_template_bytes = doc.tobytes(deflate=True)
            else:
                if not selection_box:
                    raise ValueError(
                        f"Placeholder {PLACEHOLDER_TEXT} not found and no manual recipient-name area was selected."
                    )
                p_idx = int(selection_box.get("page_index", 0))
                if p_idx < 0 or p_idx >= len(doc):
                    p_idx = 0
                self.target_page_index = p_idx
                page = doc[p_idx]
                self.page_width = float(page.rect.width)
                self.page_height = float(page.rect.height)

                x0 = float(selection_box["x0"])
                y0 = float(selection_box["y0"])
                x1 = float(selection_box["x1"])
                y1 = float(selection_box["y1"])
                self.box = fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                if self.box.width < 10 or self.box.height < 8:
                    raise ValueError("Selected recipient-name area is too small.")

                # Render blank page ONCE at high resolution (200 DPI, capped at 2600px max side)
                max_dim_pt = max(self.page_width, self.page_height, 1.0)
                render_dpi = min(200, max(130, int(2600 * 72.0 / max_dim_pt)))
                pix = page.get_pixmap(dpi=render_dpi, alpha=False)
                self.base_bg_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                self.scale_x = self.base_bg_img.width / self.page_width
                self.scale_y = self.base_bg_img.height / self.page_height

                self.px0 = self.box.x0 * self.scale_x
                self.py0 = self.box.y0 * self.scale_y
                self.px1 = self.box.x1 * self.scale_x
                self.py1 = self.box.y1 * self.scale_y
                self.box_w_px = self.px1 - self.px0
                self.box_h_px = self.py1 - self.py0

                target_pt = float(font_size_override) if (font_size_override and font_size_override > 0) else max(12.0, min(48.0, self.box.height * 0.62))
                self.font_px = max(10, int(round(target_pt * self.scale_y)))
                self.min_font_px = max(8, int(round(8.0 * self.scale_y)))
                self.available_w_px = max(16.0, self.box_w_px - (12.0 * self.scale_x))

                color_rgb = hex_to_rgb_tuple(text_color_hex or "#1A1A1A")
                self.fill_rgb = (
                    int(round(color_rgb[0] * 255)),
                    int(round(color_rgb[1] * 255)),
                    int(round(color_rgb[2] * 255)),
                )
        finally:
            doc.close()

    def get_fitz_font_for_name(self, recipient_name: str) -> fitz.Font:
        if self.custom_fitz_font is not None:
            if font_supports_text(self.custom_fitz_font, recipient_name):
                return self.custom_fitz_font
        if is_ascii(recipient_name):
            return self.helv_font
        return get_fallback_unicode_font(recipient_name)

    def get_pil_font_for_name(self, recipient_name: str, font_px: int):
        use_custom = self.custom_fitz_font is not None and font_supports_text(self.custom_fitz_font, recipient_name)
        cache_key = (font_px, "custom" if use_custom else ("ascii" if is_ascii(recipient_name) else recipient_name))
        cached = self.pil_font_cache.get(cache_key)
        if cached is not None:
            return cached
        loaded = load_pil_font(recipient_name, font_px, self.resolved_font_bytes if use_custom else None)
        if len(self.pil_font_cache) < 64:
            self.pil_font_cache[cache_key] = loaded
        return loaded


def generate_from_context(ctx: PreparedTemplateContext, recipient_name: str) -> bytes:
    """Generate a single personalized PDF reusing pre-loaded template, font, and background."""
    if not ctx.is_placeholder_mode:
        bg_img = ctx.base_bg_img.copy()
        draw = ImageDraw.Draw(bg_img)
        font_px = ctx.font_px
        pil_font = ctx.get_pil_font_for_name(recipient_name, font_px)
        bbox = draw.textbbox((0, 0), recipient_name, font=pil_font)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]

        if ctx.auto_fit and text_w > ctx.available_w_px and text_w > 0:
            font_px = max(ctx.min_font_px, int(font_px * (ctx.available_w_px / text_w) * 0.96))
            pil_font = ctx.get_pil_font_for_name(recipient_name, font_px)
            bbox = draw.textbbox((0, 0), recipient_name, font=pil_font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            while text_w > ctx.available_w_px and font_px > ctx.min_font_px:
                font_px = max(ctx.min_font_px, font_px - 2)
                pil_font = ctx.get_pil_font_for_name(recipient_name, font_px)
                bbox = draw.textbbox((0, 0), recipient_name, font=pil_font)
                text_w = bbox[2] - bbox[0]
                text_h = bbox[3] - bbox[1]

        pad_px = 6.0 * ctx.scale_x
        if ctx.alignment == "left":
            tx = ctx.px0 + pad_px - bbox[0]
        elif ctx.alignment == "right":
            tx = ctx.px1 - pad_px - text_w - bbox[0]
        else:
            tx = ctx.px0 + (ctx.box_w_px - text_w) / 2.0 - bbox[0]

        ty = ctx.py0 + (ctx.box_h_px - text_h) / 2.0 - bbox[1]
        stroke_w = max(1, int(round(font_px * 0.03))) if ctx.needs_faux_bold else 0
        ls_px = ctx.letter_spacing * ctx.scale_x

        if abs(ls_px) > 0.1 and len(recipient_name) > 1:
            char_widths = [draw.textlength(ch, font=pil_font) for ch in recipient_name]
            total_ls_w = sum(char_widths) + ls_px * (len(recipient_name) - 1)
            if ctx.alignment == "left":
                cx_pos = ctx.px0 + pad_px
            elif ctx.alignment == "right":
                cx_pos = ctx.px1 - pad_px - total_ls_w
            else:
                cx_pos = ctx.px0 + (ctx.box_w_px - total_ls_w) / 2.0
            for ch, cw in zip(recipient_name, char_widths):
                draw.text((cx_pos, ty), ch, font=pil_font, fill=ctx.fill_rgb, stroke_width=stroke_w, stroke_fill=ctx.fill_rgb)
                cx_pos += cw + ls_px
        else:
            draw.text((tx, ty), recipient_name, font=pil_font, fill=ctx.fill_rgb, stroke_width=stroke_w, stroke_fill=ctx.fill_rgb)

        img_out = io.BytesIO()
        bg_img.save(img_out, format="JPEG", quality=85, optimize=True)
        composited_jpg = img_out.getvalue()

        out_doc = fitz.open()
        try:
            if ctx.page_count == 1:
                new_page = out_doc.new_page(width=ctx.page_width, height=ctx.page_height)
                new_page.insert_image(new_page.rect, stream=composited_jpg)
            else:
                orig_doc = fitz.open(stream=ctx.template_bytes, filetype="pdf")
                try:
                    for p_idx in range(ctx.page_count):
                        if p_idx == ctx.target_page_index:
                            new_page = out_doc.new_page(width=ctx.page_width, height=ctx.page_height)
                            new_page.insert_image(new_page.rect, stream=composited_jpg)
                        else:
                            out_doc.insert_pdf(orig_doc, from_page=p_idx, to_page=p_idx)
                finally:
                    orig_doc.close()
            return out_doc.tobytes(deflate=True)
        finally:
            out_doc.close()

    # Placeholder mode ({{NAME}} already pre-redacted)
    doc = fitz.open(stream=ctx.redacted_template_bytes, filetype="pdf")
    try:
        font_obj = ctx.get_fitz_font_for_name(recipient_name)
        margin = 36.0
        for p_idx, page_locs in ctx.by_page.items():
            page = doc[p_idx]
            page_width = page.rect.width
            for loc in page_locs:
                r = loc["rect"]
                cx = (r.x0 + r.x1) / 2.0

                if ctx.font_size_override and ctx.font_size_override > 0:
                    target_size = float(ctx.font_size_override)
                elif ctx.preserve_style:
                    target_size = float(loc["font_size"])
                else:
                    target_size = 24.0

                if ctx.text_color_hex and not ctx.preserve_style:
                    color_rgb = hex_to_rgb_tuple(ctx.text_color_hex)
                elif ctx.preserve_style:
                    color_rgb = loc["color_rgb"]
                else:
                    color_rgb = (0.1, 0.1, 0.1)

                half_available = max(r.width / 2.0, min(cx - margin, page_width - margin - cx))
                available_width = max(r.width, half_available * 2.0)

                fontsize = target_size
                text_width = font_obj.text_length(recipient_name, fontsize=fontsize)
                if ctx.auto_fit and text_width > available_width and text_width > 0:
                    fontsize = max(8.0, fontsize * (available_width / text_width) * 0.97)
                    text_width = font_obj.text_length(recipient_name, fontsize=fontsize)
                    while text_width > available_width and fontsize > 8.0:
                        fontsize = max(8.0, fontsize - 0.5)
                        text_width = font_obj.text_length(recipient_name, fontsize=fontsize)

                baseline_y = loc["origin_y"] - max(0.0, (target_size - fontsize) * 0.25)
                if abs(ctx.letter_spacing) > 0.05 and len(recipient_name) > 1:
                    char_ws = [font_obj.text_length(ch, fontsize=fontsize) for ch in recipient_name]
                    total_w = sum(char_ws) + ctx.letter_spacing * (len(recipient_name) - 1)
                    cur_x = cx - (total_w / 2.0)
                    tw = fitz.TextWriter(page.rect)
                    for ch, cw in zip(recipient_name, char_ws):
                        tw.append((cur_x, baseline_y), ch, font=font_obj, fontsize=fontsize)
                        cur_x += cw + ctx.letter_spacing
                    tw.write_text(page, color=color_rgb)
                else:
                    x_start = cx - (text_width / 2.0)
                    tw = fitz.TextWriter(page.rect)
                    tw.append((x_start, baseline_y), recipient_name, font=font_obj, fontsize=fontsize)
                    tw.write_text(page, color=color_rgb)

        return doc.tobytes(deflate=True)
    finally:
        doc.close()


def personalize_single_certificate(
    template_bytes: bytes,
    recipient_name: str,
    custom_font_bytes: bytes | None = None,
    auto_fit: bool = True,
    preserve_style: bool = True,
    font_size_override: float | None = None,
    selection_box: dict | None = None,
    text_color_hex: str | None = None,
    alignment: str = "center",
    font_id: str | None = None,
    bold: bool = False,
    italic: bool = False,
    letter_spacing: float = 0.0,
) -> bytes:
    """
    Create a single personalized certificate PDF from the original template bytes.
    """
    ctx = PreparedTemplateContext(
        template_bytes=template_bytes,
        custom_font_bytes=custom_font_bytes,
        auto_fit=auto_fit,
        preserve_style=preserve_style,
        font_size_override=font_size_override,
        selection_box=selection_box,
        text_color_hex=text_color_hex,
        alignment=alignment,
        font_id=font_id,
        bold=bold,
        italic=italic,
        letter_spacing=letter_spacing,
    )
    return generate_from_context(ctx, recipient_name)


def _update_job_state(job_id: str, flush: bool = False, **fields) -> None:
    """Thread-safe update of job progress fields, optionally persisting metadata."""
    with STATE_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        job.update(fields)
        if flush:
            try:
                save_meta("jobs", job_id, job)
            except OSError:
                logger.warning("Could not flush job metadata for %s", job_id)


def _is_job_cancelled(job_id: str) -> bool:
    """Check whether a job has been marked cancelled in memory or persisted metadata."""
    with STATE_LOCK:
        job = JOBS.get(job_id)
        if job and job.get("cancelled"):
            return True
    persisted = load_meta("jobs", job_id)
    return bool(persisted and persisted.get("cancelled"))


def _build_job_snapshot(job: dict) -> dict:
    """Build a consistent JSON-serializable progress/result snapshot for a job."""
    total = max(0, int(job.get("total", 0)))
    processed = min(total, max(0, int(job.get("processed", 0))))
    remaining = max(0, total - processed)
    percent = round((processed / total) * 100, 1) if total > 0 else 0.0
    status = job.get("status", "processing")
    token = job.get("download_token", "")
    job_id = job.get("job_id", "")
    all_indiv = job.get("individual_pdfs", [])
    indiv_links = (
        [
            {
                "name": item["name"],
                "filename": item["filename"],
                "url": f"/download/{job_id}/file/{item['filename']}?token={token}",
            }
            for item in all_indiv[:50]
        ]
        if status == "completed"
        else []
    )
    return {
        "job_id": job_id,
        "status": status,
        "stage": job.get("stage", "generating"),
        "cancelled": bool(job.get("cancelled", False)),
        "template_filename": job.get("template_filename", ""),
        "total": total,
        "processed": processed,
        "remaining": remaining,
        "percent": 100.0 if status == "completed" else percent,
        "generated_count": job.get("generated_count", 0),
        "failed_count": job.get("failed_count", 0),
        "duplicates_removed": job.get("duplicates_removed", 0),
        "current_name": job.get("current_name", ""),
        "failures": job.get("failures", []),
        "failed_names": [f.get("name", "") for f in job.get("failures", []) if f.get("name")],
        "zip_size_bytes": job.get("zip_size_bytes", 0),
        "zip_size_formatted": format_bytes(job.get("zip_size_bytes", 0)),
        "download_url": f"/download/{job_id}?token={token}" if status == "completed" and job.get("generated_count", 0) > 0 else None,
        "individual_pdfs": indiv_links,
        "individual_pdfs_total": len(all_indiv) if status == "completed" else 0,
        "error": job.get("error"),
    }


def run_generation_job(
    job_id: str,
    template_bytes: bytes,
    names: list[str],
    custom_font_bytes: bytes | None,
    filename_prefix: str,
    auto_fit: bool,
    preserve_style: bool,
    font_size_override: float | None,
    selection_box: dict | None = None,
    text_color_hex: str | None = None,
    alignment: str = "center",
    font_id: str | None = None,
    bold: bool = False,
    italic: bool = False,
    letter_spacing: float = 0.0,
) -> None:
    """Execute bulk PDF generation using a single prepared context and stream to ZIP on disk."""
    zip_path = ZIPS_DIR / f"{job_id}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    zip_key = f"zips/{job_id}.zip"
    used_filenames: set[str] = set()
    failures: list[dict] = []
    individual_pdfs: list[dict] = []
    generated_count = 0
    processed_count = 0

    try:
        _update_job_state(job_id, flush=True, stage="preparing_template")
        ctx = PreparedTemplateContext(
            template_bytes=template_bytes,
            custom_font_bytes=custom_font_bytes,
            auto_fit=auto_fit,
            preserve_style=preserve_style,
            font_size_override=font_size_override,
            selection_box=selection_box,
            text_color_hex=text_color_hex,
            alignment=alignment,
            font_id=font_id,
            bold=bold,
            italic=italic,
            letter_spacing=letter_spacing,
        )

        _update_job_state(job_id, flush=True, stage="loading_fonts")
        if _is_job_cancelled(job_id):
            _update_job_state(job_id, flush=True, status="cancelled", stage="cancelled", cancelled=True)
            return

        _update_job_state(job_id, flush=True, stage="generating")
        store_individual = (not STORAGE.use_blob) and (len(names) <= 200)

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, name in enumerate(names, start=1):
                if _is_job_cancelled(job_id):
                    _update_job_state(
                        job_id,
                        flush=True,
                        status="cancelled",
                        stage="cancelled",
                        cancelled=True,
                        processed=processed_count,
                        generated_count=generated_count,
                        failed_count=len(failures),
                        failures=failures,
                    )
                    return
                try:
                    pdf_bytes = generate_from_context(ctx, name)
                    out_name = make_unique_pdf_filename(filename_prefix, name, used_filenames)
                    zf.writestr(out_name, pdf_bytes)
                    pdf_key = None
                    pdf_locator = None
                    if store_individual:
                        pdf_key = f"generated_pdfs/{job_id}/{out_name}"
                        pdf_locator = STORAGE.put_bytes(pdf_key, pdf_bytes, content_type="application/pdf")
                    individual_pdfs.append({
                        "name": name,
                        "filename": out_name,
                        "key": pdf_key,
                        "locator": pdf_locator,
                    })
                    generated_count += 1
                except Exception as exc:
                    failures.append({"name": name, "error": str(exc)})

                processed_count = idx
                should_flush = (idx % BATCH_META_FLUSH_EVERY == 0) or (idx == len(names))
                _update_job_state(
                    job_id,
                    flush=should_flush,
                    processed=idx,
                    generated_count=generated_count,
                    failed_count=len(failures),
                    current_name=name,
                    failures=failures,
                )

        _update_job_state(job_id, flush=True, stage="creating_zip")
        zip_locator = None
        zip_size = 0
        if generated_count > 0 and zip_path.exists():
            zip_size = zip_path.stat().st_size
            if STORAGE.use_blob:
                zip_locator = STORAGE.put_bytes(zip_key, zip_path.read_bytes(), content_type="application/zip")
            else:
                zip_locator = str(zip_path)

        _update_job_state(job_id, flush=True, stage="preparing_download")
        final_status = "completed" if generated_count > 0 else "failed"
        _update_job_state(
            job_id,
            flush=True,
            status=final_status,
            stage="completed" if final_status == "completed" else "failed",
            zip_path=str(zip_path) if generated_count > 0 else None,
            zip_key=zip_key if generated_count > 0 else None,
            zip_locator=zip_locator,
            zip_size_bytes=zip_size,
            individual_pdfs=individual_pdfs,
            failures=failures,
            completed_at=time.time(),
        )
    except Exception:
        logger.exception("Generation job %s failed", job_id)
        _update_job_state(
            job_id,
            flush=True,
            status="failed",
            stage="failed",
            error="An unexpected error occurred during certificate generation.",
        )


@app.route("/", methods=["GET"])
def index():
    """Render the Certificate Personalizer dashboard."""
    cleanup_stale_files()
    return render_template("index.html", max_batch_size=MAX_BATCH_SIZE)


@app.route("/health", methods=["GET"])
def health_check():
    """Production health-check endpoint verifying storage and core dependencies."""
    storage_error = None
    try:
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        probe_file = TMP_DIR / f".health_{uuid.uuid4().hex[:8]}"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        storage_ok = True
    except Exception as exc:
        storage_ok = False
        storage_error = str(exc)

    status_code = 200 if storage_ok else 503
    payload = {
        "status": "healthy" if storage_ok else "unhealthy",
        "storage_writable": storage_ok,
        "blob_storage_enabled": STORAGE.use_blob,
        "vercel_runtime": IS_VERCEL,
        "worker_configured": bool(PROCESSING_WORKER_URL),
        "tesseract_available": bool(_configure_tesseract()),
        "libreoffice_available": bool(_find_libreoffice()),
        "retention_seconds": RETENTION_SECONDS,
        "limits": {
            "max_recipients_per_job": MAX_RECIPIENTS_PER_JOB,
            "max_list_bytes": MAX_LIST_BYTES,
            "max_template_bytes": MAX_TEMPLATE_BYTES,
            "max_font_bytes": MAX_FONT_BYTES,
            "max_batch_duration_sec": MAX_BATCH_DURATION_SEC,
            "max_storage_bytes": MAX_STORAGE_BYTES,
            "batch_chunk_size": BATCH_CHUNK_SIZE,
        },
    }
    if storage_error:
        payload["storage_error"] = storage_error
    return jsonify(payload), status_code


@app.route("/limits", methods=["GET"])
def get_limits():
    """Return configurable upload, batch, duration, and storage limits."""
    return jsonify({
        "max_recipients_per_job": MAX_RECIPIENTS_PER_JOB,
        "max_list_bytes": MAX_LIST_BYTES,
        "max_list_formatted": format_bytes(MAX_LIST_BYTES),
        "max_template_bytes": MAX_TEMPLATE_BYTES,
        "max_font_bytes": MAX_FONT_BYTES,
        "max_batch_duration_sec": MAX_BATCH_DURATION_SEC,
        "max_storage_bytes": MAX_STORAGE_BYTES,
        "max_storage_formatted": format_bytes(MAX_STORAGE_BYTES),
        "batch_chunk_size": BATCH_CHUNK_SIZE,
    })


@app.route("/api/system-status", methods=["GET"])
def system_status():
    """Report availability of optional external system dependencies & storage backend."""
    return jsonify({
        "tesseract_available": bool(_configure_tesseract()) or bool(PROCESSING_WORKER_URL),
        "libreoffice_available": bool(_find_libreoffice()) or bool(PROCESSING_WORKER_URL),
        "blob_storage_enabled": STORAGE.use_blob,
        "vercel_runtime": IS_VERCEL,
        "worker_configured": bool(PROCESSING_WORKER_URL),
        "openpyxl_available": True,
        "xlrd_available": True,
    })


@app.route("/upload", methods=["POST"])
def upload_template():
    """
    Validate and temporarily store an authorized blank certificate template.
    Supports PDF, PNG, JPG, JPEG, WEBP, DOCX, and PPTX.
    """
    cleanup_stale_files()

    if "template" not in request.files:
        return jsonify({"error": "No template file was provided."}), 400

    file = request.files["template"]
    if not file or not file.filename:
        return jsonify({"error": "Please select a certificate template file."}), 400

    safe_name = secure_filename(file.filename) or file.filename
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_TEMPLATE_EXTENSIONS:
        return jsonify({
            "error": (
                f"Unsupported template format '{ext}' in '{safe_name}'. "
                "Supported formats: PDF, PNG, JPG, JPEG, WEBP, DOCX, PPTX."
            )
        }), 400

    raw_bytes = file.read()
    if not raw_bytes:
        return jsonify({"error": f"Uploaded template '{safe_name}' is empty."}), 400
    if len(raw_bytes) > MAX_TEMPLATE_BYTES:
        return jsonify({
            "error": f"Template '{safe_name}' exceeds the {format_bytes(MAX_TEMPLATE_BYTES)} size limit."
        }), 400

    source_format = ext.lstrip(".")
    try:
        if ext == ".pdf":
            pdf_bytes = raw_bytes
        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            pdf_bytes = convert_image_to_pdf(raw_bytes, safe_name)
        elif ext in (".docx", ".pptx"):
            pdf_bytes = convert_office_to_pdf(raw_bytes, ext, safe_name)
        else:
            return jsonify({"error": f"Unsupported format '{ext}'."}), 400
    except RuntimeError as exc:
        return jsonify({"error": str(exc), "missing_dependency": "libreoffice"}), 422
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    is_valid, err_msg, locations, page_count, meta_info = validate_pdf_bytes(pdf_bytes, require_placeholder=False)
    if not is_valid:
        return jsonify({
            "error": err_msg,
            "diagnostics": meta_info.get("diagnostics") if meta_info else None,
        }), 400

    # Remove previous template if replacing
    prev_id = request.form.get("previous_template_id", "").strip()
    if prev_id:
        with STATE_LOCK:
            prev_meta = TEMPLATES.pop(prev_id, None)
        if prev_meta:
            prev_path = Path(prev_meta["path"])
            if prev_path.exists():
                try:
                    prev_path.unlink()
                except OSError:
                    pass

    template_id = uuid.uuid4().hex
    storage_key = f"templates/{template_id}.pdf"
    locator = STORAGE.put_bytes(storage_key, pdf_bytes, content_type="application/pdf")

    first_loc = locations[0] if locations else None
    t_meta = {
        "template_id": template_id,
        "path": str(TEMPLATES_DIR / f"{template_id}.pdf"),
        "storage_key": storage_key,
        "locator": locator,
        "filename": safe_name,
        "source_format": source_format,
        "size_bytes": len(raw_bytes),
        "page_count": page_count,
        "pages": meta_info["pages"],
        "placeholder_count": len(locations),
        "has_placeholder": bool(locations),
        "classification": meta_info["classification"],
        "page_width": meta_info["page_width"],
        "page_height": meta_info["page_height"],
        "created_at": time.time(),
    }
    with STATE_LOCK:
        TEMPLATES[template_id] = t_meta
        save_meta("templates", template_id, t_meta)

    return jsonify({
        "template_id": template_id,
        "filename": safe_name,
        "source_format": source_format,
        "size_bytes": len(raw_bytes),
        "size_formatted": format_bytes(len(raw_bytes)),
        "page_count": page_count,
        "pages": meta_info["pages"],
        "page_width": meta_info["page_width"],
        "page_height": meta_info["page_height"],
        "placeholder_count": len(locations),
        "has_placeholder": bool(locations),
        "requires_manual_selection": meta_info["requires_manual_selection"],
        "classification": meta_info["classification"],
        "detected_font_size": round(first_loc["font_size"], 1) if first_loc else 28.0,
        "detected_color": color_int_to_hex(first_loc["color_int"]) if first_loc else "#1A1A1A",
        "diagnostics": meta_info["diagnostics"],
        "ocr": meta_info["ocr"],
        "preview_url": f"/template-preview/{template_id}",
        "pdf_url": f"/template-file/{template_id}",
    })


@app.route("/template-file/<template_id>", methods=["GET"])
def template_file(template_id: str):
    """Serve the normalized PDF bytes of an uploaded template for PDF.js rendering."""
    if not re.fullmatch(r"[a-f0-9]{32}", template_id):
        return jsonify({"error": "Invalid template ID."}), 400
    with STATE_LOCK:
        meta = TEMPLATES.get(template_id) or load_meta("templates", template_id)
    if not meta:
        return jsonify({"error": "Template not found or expired."}), 404
    pdf_bytes = STORAGE.get_bytes(meta.get("storage_key", f"templates/{template_id}.pdf"), blob_url=meta.get("locator"))
    if not pdf_bytes:
        return jsonify({"error": "Template file not found."}), 404
    return send_file(io.BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=False)


@app.route("/template-preview/<template_id>", methods=["GET"])
def template_preview(template_id: str):
    """Render a selected page (default 0) of an uploaded authorized template as a high-res PNG."""
    if not re.fullmatch(r"[a-f0-9]{32}", template_id):
        return jsonify({"error": "Invalid template ID."}), 400

    with STATE_LOCK:
        meta = TEMPLATES.get(template_id) or load_meta("templates", template_id)
    if not meta:
        return jsonify({"error": "Template not found or expired."}), 404

    pdf_bytes = STORAGE.get_bytes(meta.get("storage_key", f"templates/{template_id}.pdf"), blob_url=meta.get("locator"))
    if not pdf_bytes:
        return jsonify({"error": "Template file not found."}), 404

    page_idx = request.args.get("page", 0, type=int) or 0
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        if page_idx < 0 or page_idx >= len(doc):
            page_idx = 0
        page = doc[page_idx]
        pix = page.get_pixmap(dpi=150, alpha=False)
        png_bytes = pix.tobytes("png")
    finally:
        doc.close()

    return send_file(
        io.BytesIO(png_bytes),
        mimetype="image/png",
        as_attachment=False,
    )


@app.route("/extract-recipients", methods=["POST"])
def extract_recipients_endpoint():
    """
    Extract candidate recipient names from TXT, CSV, XLSX, XLS, DOCX, PDF, JSON, PNG, JPG, JPEG.
    Supports re-extracting a different sheet/column/source/field via upload_id.
    Never starts certificate generation automatically.
    """
    cleanup_stale_files()

    upload_id = request.form.get("upload_id", "").strip()
    sheet = request.form.get("sheet", "").strip() or None
    column = request.form.get("column", "").strip() or None
    source = request.form.get("source", "").strip() or None
    json_field = request.form.get("json_field", "").strip() or None

    if upload_id:
        with STATE_LOCK:
            cached = RECIPIENT_UPLOADS.get(upload_id) or load_meta("recipients", upload_id)
        if not cached:
            return jsonify({"error": "Uploaded recipient file expired. Please upload it again."}), 404
        filename = cached["filename"]
        raw_bytes = STORAGE.get_bytes(cached.get("storage_key", ""), blob_url=cached.get("locator"))
        if not raw_bytes:
            return jsonify({"error": "Uploaded recipient file expired. Please upload it again."}), 404
    else:
        if "names_file" not in request.files:
            return jsonify({"error": "No recipient file was provided."}), 400
        f = request.files["names_file"]
        if not f or not f.filename:
            return jsonify({"error": "Please select a recipient file."}), 400
        filename = secure_filename(f.filename) or f.filename
        raw_bytes = f.read()
        upload_id = uuid.uuid4().hex
        rec_key = f"recipients/{upload_id}_{filename}"
        rec_locator = STORAGE.put_bytes(rec_key, raw_bytes)
        rec_meta = {
            "upload_id": upload_id,
            "filename": filename,
            "path": str(RECIPIENTS_DIR / f"{upload_id}_{filename}"),
            "storage_key": rec_key,
            "locator": rec_locator,
            "created_at": time.time(),
        }
        with STATE_LOCK:
            RECIPIENT_UPLOADS[upload_id] = rec_meta
            save_meta("recipients", upload_id, rec_meta)

    try:
        result = extract_recipients_from_file_bytes(
            filename=filename,
            raw_bytes=raw_bytes,
            sheet=sheet,
            column=column,
            source=source,
            json_field=json_field,
        )
        result["upload_id"] = upload_id
        raw_names = result["names"]
        _, dup_count = combine_and_deduplicate_names(raw_names, [])
        result["count"] = len(raw_names)
        result["unique_count"] = len(raw_names) - dup_count
        result["duplicate_count"] = dup_count
        result.setdefault("empty_rows", 0)
        return jsonify(result)
    except RuntimeError as exc:
        return jsonify({"error": str(exc), "missing_dependency": "tesseract"}), 422
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/render-sample-preview", methods=["POST"])
def render_sample_preview():
    """Render a live PNG preview of page 1 with a sample name placed in the selected area or placeholder."""
    template_id = request.form.get("template_id", "").strip()
    if not template_id:
        return jsonify({"error": "Missing template_id."}), 400

    with STATE_LOCK:
        meta = TEMPLATES.get(template_id) or load_meta("templates", template_id)
    if not meta:
        return jsonify({"error": "Template not found or expired."}), 404

    template_bytes = STORAGE.get_bytes(meta.get("storage_key", f"templates/{template_id}.pdf"), blob_url=meta.get("locator"))
    if not template_bytes:
        return jsonify({"error": "Template not found or expired."}), 404
    sample_name = request.form.get("sample_name", "Priya Sharma").strip() or "Priya Sharma"
    auto_fit = request.form.get("auto_fit", "true").lower() != "false"
    preserve_style = request.form.get("preserve_style", "true").lower() != "false"
    text_color = request.form.get("text_color", "#1A1A1A").strip() or "#1A1A1A"
    alignment = request.form.get("alignment", "center").strip().lower() or "center"

    font_size_override = None
    raw_override = request.form.get("font_size_override", "").strip()
    if raw_override:
        try:
            val = float(raw_override)
            if 6.0 <= val <= 144.0:
                font_size_override = val
        except ValueError:
            pass

    selection_box = None
    raw_box = request.form.get("selection_box", "").strip()
    if raw_box:
        try:
            selection_box = json.loads(raw_box)
        except json.JSONDecodeError:
            return jsonify({"error": "Invalid selection_box JSON."}), 400

    custom_font_bytes = None
    font_file = request.files.get("font")
    if font_file and font_file.filename:
        custom_font_bytes = font_file.read()

    font_id = request.form.get("font_id", "").strip() or None
    bold = request.form.get("bold", "false").lower() == "true"
    italic = request.form.get("italic", "false").lower() == "true"
    try:
        letter_spacing = max(-4.0, min(20.0, float(request.form.get("letter_spacing", "0") or 0)))
    except ValueError:
        letter_spacing = 0.0
    try:
        letter_spacing = max(-4.0, min(20.0, float(request.form.get("letter_spacing", "0") or 0)))
    except ValueError:
        letter_spacing = 0.0

    try:
        rendered_pdf = personalize_single_certificate(
            template_bytes=template_bytes,
            recipient_name=sample_name,
            custom_font_bytes=custom_font_bytes,
            auto_fit=auto_fit,
            preserve_style=preserve_style,
            font_size_override=font_size_override,
            selection_box=selection_box,
            text_color_hex=text_color,
            alignment=alignment,
            font_id=font_id,
            bold=bold,
            italic=italic,
            letter_spacing=letter_spacing,
        )
        doc = fitz.open(stream=rendered_pdf, filetype="pdf")
        try:
            p_idx = int(selection_box.get("page_index", 0)) if selection_box else 0
            if p_idx < 0 or p_idx >= len(doc):
                p_idx = 0
            pix = doc[p_idx].get_pixmap(dpi=150, alpha=False)
            png_bytes = pix.tobytes("png")
        finally:
            doc.close()
        return send_file(io.BytesIO(png_bytes), mimetype="image/png", as_attachment=False)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/fonts", methods=["GET"])
def list_fonts():
    """Return all available real TTF/OTF fonts grouped by category, plus uploaded custom fonts."""
    cleanup_stale_files()
    fonts = []
    for entry in CURATED_FONT_CATALOG:
        reg_path = _pick_existing_path(entry["variants"].get("regular"))
        if not reg_path:
            continue
        fonts.append({
            "id": entry["id"],
            "name": entry["name"],
            "category": entry["category"],
            "is_custom": False,
            "has_bold": bool(_pick_existing_path(entry["variants"].get("bold"))),
            "has_italic": bool(_pick_existing_path(entry["variants"].get("italic"))),
            "file_url": f"/api/fonts/{entry['id']}/file",
        })

    for meta in list_meta("fonts"):
        fid = meta.get("id")
        if fid and meta.get("path") and Path(meta["path"]).exists():
            fonts.append({
                "id": fid,
                "name": meta["name"],
                "category": "Custom Uploaded",
                "is_custom": True,
                "has_bold": False,
                "has_italic": False,
                "file_url": f"/api/fonts/{fid}/file",
            })

    return jsonify({
        "categories": FONT_CATEGORIES + (["Custom Uploaded"] if any(f["is_custom"] for f in fonts) else []),
        "fonts": fonts,
    })


@app.route("/api/fonts/<font_id>/file", methods=["GET"])
def serve_font_file(font_id: str):
    """Serve the actual TTF/OTF font file for browser @font-face rendering."""
    variant = request.args.get("variant", "regular").strip().lower()
    bold = variant in ("bold", "bold_italic")
    italic = variant in ("italic", "bold_italic")

    with STATE_LOCK:
        custom_meta = CUSTOM_FONTS.get(font_id) or load_meta("fonts", font_id)
    if custom_meta:
        ext = Path(custom_meta.get("filename", ".ttf")).suffix.lower()
        mime = "font/otf" if ext == ".otf" else "font/ttf"
        f_bytes = STORAGE.get_bytes(custom_meta.get("storage_key", f"fonts/{font_id}{ext}"), blob_url=custom_meta.get("locator"))
        if f_bytes:
            return send_file(io.BytesIO(f_bytes), mimetype=mime, as_attachment=False)

    font_bytes, _, _ = resolve_font_bytes(font_id=font_id, bold=bold, italic=italic)
    if not font_bytes:
        return jsonify({"error": "Font not found."}), 404

    return send_file(io.BytesIO(font_bytes), mimetype="font/ttf", as_attachment=False)


@app.route("/upload-font", methods=["POST"])
def upload_custom_font():
    """Validate and register an uploaded TTF/OTF font so it appears in the Live Font Gallery."""
    cleanup_stale_files()
    if "font" not in request.files:
        return jsonify({"error": "No font file was provided."}), 400

    font_file = request.files["font"]
    if not font_file or not font_file.filename:
        return jsonify({"error": "Please select a .ttf or .otf font file."}), 400

    safe_name = secure_filename(font_file.filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_FONT_EXTENSIONS:
        return jsonify({"error": "Unsupported font format. Please upload a .ttf, .otf, .woff, or .woff2 file."}), 400

    raw_font_bytes = font_file.read()
    if not raw_font_bytes:
        return jsonify({"error": "The uploaded font file is empty."}), 400
    if len(raw_font_bytes) > MAX_FONT_BYTES:
        return jsonify({"error": f"Font file exceeds {format_bytes(MAX_FONT_BYTES)} limit."}), 400

    try:
        font_bytes, display_name = normalize_font_bytes(raw_font_bytes, ext)
        if not display_name or display_name == "Custom Font":
            display_name = Path(safe_name).stem
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    stored_ext = ".otf" if ext == ".otf" else ".ttf"
    font_id = f"custom_{uuid.uuid4().hex[:16]}"
    font_key = f"fonts/{font_id}{stored_ext}"
    font_locator = STORAGE.put_bytes(font_key, font_bytes, content_type="font/otf" if stored_ext == ".otf" else "font/ttf")

    font_meta = {
        "id": font_id,
        "path": str(FONTS_DIR / f"{font_id}{stored_ext}"),
        "storage_key": font_key,
        "locator": font_locator,
        "filename": f"{Path(safe_name).stem}{stored_ext}",
        "name": display_name,
        "size_bytes": len(font_bytes),
        "created_at": time.time(),
    }
    with STATE_LOCK:
        CUSTOM_FONTS[font_id] = font_meta
        save_meta("fonts", font_id, font_meta)

    return jsonify({
        "id": font_id,
        "name": display_name,
        "filename": safe_name,
        "size_formatted": format_bytes(len(font_bytes)),
        "category": "Custom Uploaded",
        "is_custom": True,
        "file_url": f"/api/fonts/{font_id}/file",
    })


@app.route("/remove-template", methods=["POST"])
def remove_template():
    """Remove a previously uploaded temporary template."""
    data = request.get_json(silent=True) or {}
    template_id = str(data.get("template_id", "")).strip()
    if template_id:
        with STATE_LOCK:
            meta = TEMPLATES.pop(template_id, None) or load_meta("templates", template_id)
            delete_meta("templates", template_id)
        if meta:
            path = Path(meta["path"])
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    pass
    return jsonify({"removed": True})


@app.route("/preview", methods=["POST"])
def preview_recipients():
    """Validate recipient inputs (text + TXT/CSV), deduplicate, and return summary."""
    cleanup_stale_files()

    if request.is_json:
        payload = request.get_json(silent=True) or {}
        names_text = str(payload.get("names_text", ""))
        names_file = None
    else:
        names_text = request.form.get("names_text", "")
        names_file = request.files.get("names_file")

    manual_names = parse_names_from_text(names_text)
    imported_names: list[str] = []

    if names_file and names_file.filename:
        raw_bytes = names_file.read()
        parsed, err = parse_names_from_file(names_file.filename, raw_bytes)
        if err:
            return jsonify({"error": err}), 400
        imported_names = parsed

    if not manual_names and not imported_names:
        return jsonify({
            "error": "No recipient names provided. Enter names in the text area or upload a TXT/CSV file."
        }), 400

    combined_names, duplicates_removed = combine_and_deduplicate_names(manual_names, imported_names)
    if not combined_names:
        return jsonify({"error": "No valid recipient names found after parsing."}), 400

    if len(combined_names) > MAX_RECIPIENTS_PER_JOB:
        return jsonify({
            "error": (
                f"Job limit exceeded: {len(combined_names)} unique recipients found, "
                f"maximum allowed per job is {MAX_RECIPIENTS_PER_JOB}. "
                "Please split into multiple batches so no records are lost."
            ),
            "code": "LIMIT_EXCEEDED",
            "max_recipients": MAX_RECIPIENTS_PER_JOB,
            "provided": len(combined_names),
        }), 400

    return jsonify({
        "names": combined_names,
        "manual_count": len(manual_names),
        "imported_count": len(imported_names),
        "duplicates_removed": duplicates_removed,
        "total_unique": len(combined_names),
        "unicode_count": sum(1 for n in combined_names if not is_ascii(n)),
        "long_names_count": sum(1 for n in combined_names if len(n) > 28),
    })


def _process_job_chunk(job_id: str, chunk_size: int = BATCH_CHUNK_SIZE) -> dict:
    """Process up to `chunk_size` remaining certificates for a chunked generation job."""
    with STATE_LOCK:
        job = JOBS.get(job_id) or load_meta("jobs", job_id)
        batch_cfg = load_meta("batch_cfg", job_id)
    if not job or not batch_cfg:
        raise KeyError("Job or batch configuration not found.")

    if job.get("cancelled") or job.get("status") == "cancelled":
        job["status"] = "cancelled"
        job["stage"] = "cancelled"
        with STATE_LOCK:
            JOBS[job_id] = job
            save_meta("jobs", job_id, job)
        return _build_job_snapshot(job)

    names: list[str] = batch_cfg["names"]
    next_index = int(batch_cfg.get("next_index", 0))
    total = len(names)

    if next_index >= total:
        return _build_job_snapshot(job)

    # Load template & optional custom font bytes from storage
    tpl_key = batch_cfg["template_key"]
    tpl_locator = batch_cfg.get("template_locator")
    template_bytes = STORAGE.get_bytes(tpl_key, blob_url=tpl_locator)
    if not template_bytes:
        raise FileNotFoundError("Template bytes for chunked job are unavailable.")

    custom_font_bytes = None
    if batch_cfg.get("custom_font_key"):
        custom_font_bytes = STORAGE.get_bytes(
            batch_cfg["custom_font_key"], blob_url=batch_cfg.get("custom_font_locator")
        )

    job["stage"] = "preparing_template" if next_index == 0 else "generating"
    ctx = PreparedTemplateContext(
        template_bytes=template_bytes,
        custom_font_bytes=custom_font_bytes,
        auto_fit=batch_cfg["auto_fit"],
        preserve_style=batch_cfg["preserve_style"],
        font_size_override=batch_cfg["font_size_override"],
        selection_box=batch_cfg["selection_box"],
        text_color_hex=batch_cfg["text_color_hex"],
        alignment=batch_cfg["alignment"],
        font_id=batch_cfg["font_id"],
        bold=batch_cfg["bold"],
        italic=batch_cfg["italic"],
        letter_spacing=batch_cfg["letter_spacing"],
    )

    zip_path = ZIPS_DIR / f"{job_id}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    zip_key = f"zips/{job_id}.zip"

    # If resuming on a fresh serverless instance, pull partial ZIP from Blob if present
    if next_index > 0 and STORAGE.use_blob and not zip_path.exists() and job.get("zip_locator"):
        existing_zip = STORAGE.get_bytes(zip_key, blob_url=job.get("zip_locator"))
        if existing_zip:
            zip_path.write_bytes(existing_zip)

    used_filenames = set(batch_cfg.get("used_filenames", []))
    failures = list(job.get("failures", []))
    individual_pdfs = list(job.get("individual_pdfs", []))
    generated_count = int(job.get("generated_count", 0))
    processed_count = int(job.get("processed", 0))
    store_individual = (not STORAGE.use_blob) and (total <= 200)

    end_index = min(total, next_index + chunk_size)
    chunk_names = names[next_index:end_index]
    zip_mode = "a" if (next_index > 0 and zip_path.exists()) else "w"
    chunk_start = time.monotonic()
    actual_end_index = next_index

    job["stage"] = "generating"
    with zipfile.ZipFile(zip_path, zip_mode, compression=zipfile.ZIP_DEFLATED) as zf:
        for name in chunk_names:
            if actual_end_index > next_index and (time.monotonic() - chunk_start) >= MAX_BATCH_DURATION_SEC:
                break
            if _is_job_cancelled(job_id):
                job["cancelled"] = True
                job["status"] = "cancelled"
                job["stage"] = "cancelled"
                with STATE_LOCK:
                    JOBS[job_id] = job
                    save_meta("jobs", job_id, job)
                return _build_job_snapshot(job)
            try:
                pdf_bytes = generate_from_context(ctx, name)
                out_name = make_unique_pdf_filename(batch_cfg["filename_prefix"], name, used_filenames)
                zf.writestr(out_name, pdf_bytes)
                pdf_key = None
                pdf_locator = None
                if store_individual:
                    pdf_key = f"generated_pdfs/{job_id}/{out_name}"
                    pdf_locator = STORAGE.put_bytes(pdf_key, pdf_bytes, content_type="application/pdf")
                individual_pdfs.append({
                    "name": name,
                    "filename": out_name,
                    "key": pdf_key,
                    "locator": pdf_locator,
                })
                generated_count += 1
            except Exception as exc:
                failures.append({"name": name, "error": str(exc)})
            processed_count += 1
            actual_end_index += 1
            job["current_name"] = name

    batch_cfg["next_index"] = actual_end_index
    batch_cfg["used_filenames"] = list(used_filenames)

    is_done = actual_end_index >= total
    zip_locator = job.get("zip_locator")
    zip_size = zip_path.stat().st_size if zip_path.exists() else 0

    if generated_count > 0 and zip_path.exists() and (STORAGE.use_blob or is_done):
        if is_done:
            job["stage"] = "creating_zip"
        if STORAGE.use_blob:
            zip_locator = STORAGE.put_bytes(zip_key, zip_path.read_bytes(), content_type="application/zip")
        else:
            zip_locator = str(zip_path)

    job["processed"] = processed_count
    job["generated_count"] = generated_count
    job["failed_count"] = len(failures)
    job["failures"] = failures
    job["individual_pdfs"] = individual_pdfs
    job["zip_size_bytes"] = zip_size
    job["zip_locator"] = zip_locator

    if is_done:
        final_status = "completed" if generated_count > 0 else "failed"
        job["status"] = final_status
        job["stage"] = "completed" if final_status == "completed" else "failed"
        job["zip_path"] = str(zip_path) if generated_count > 0 else None
        job["zip_key"] = zip_key if generated_count > 0 else None
        job["completed_at"] = time.time()
        # Clean up temporary template/font copies for this completed job
        for tmp_key in (batch_cfg.get("template_key"), batch_cfg.get("custom_font_key")):
            if tmp_key:
                try:
                    STORAGE.delete(tmp_key, blob_url=batch_cfg.get("template_locator"))
                except Exception:
                    pass
    else:
        job["status"] = "processing"
        job["stage"] = "generating"

    with STATE_LOCK:
        JOBS[job_id] = job
        save_meta("jobs", job_id, job)
        save_meta("batch_cfg", job_id, batch_cfg)

    return _build_job_snapshot(job)


@app.route("/generate", methods=["POST"])
def generate_certificates():
    """Generate personalized PDF certificates and package them into a ZIP file."""
    cleanup_stale_files()

    template_id = request.form.get("template_id", "").strip()
    template_bytes: bytes | None = None
    template_filename = "template.pdf"

    if template_id:
        with STATE_LOCK:
            meta = TEMPLATES.get(template_id) or load_meta("templates", template_id)
        if meta:
            loaded_bytes = STORAGE.get_bytes(meta.get("storage_key", f"templates/{template_id}.pdf"), blob_url=meta.get("locator"))
            if loaded_bytes:
                template_bytes = loaded_bytes
                template_filename = meta["filename"]

    if template_bytes is None and "template" in request.files:
        tfile = request.files["template"]
        if tfile and tfile.filename:
            if not tfile.filename.lower().endswith(".pdf"):
                return jsonify({"error": "Template must be a .pdf file."}), 400
            template_bytes = tfile.read()
            template_filename = secure_filename(tfile.filename)
            is_valid, err_msg, _, _, _ = validate_pdf_bytes(template_bytes)
            if not is_valid:
                return jsonify({"error": err_msg}), 400

    if template_bytes is None:
        return jsonify({"error": "No valid certificate template found. Please upload a PDF template first."}), 400

    # Parse names from JSON array, names_text, and/or names_file
    raw_names_json = request.form.get("names_json", "").strip()
    manual_names: list[str] = []
    imported_names: list[str] = []

    if raw_names_json:
        try:
            loaded = json.loads(raw_names_json)
            if isinstance(loaded, list):
                manual_names = [str(item).strip() for item in loaded if str(item).strip()]
        except json.JSONDecodeError:
            return jsonify({"error": "Invalid recipient list format."}), 400
    else:
        manual_names = parse_names_from_text(request.form.get("names_text", ""))
        names_file = request.files.get("names_file")
        if names_file and names_file.filename:
            parsed, err = parse_names_from_file(names_file.filename, names_file.read())
            if err:
                return jsonify({"error": err}), 400
            imported_names = parsed

    names, duplicates_removed = combine_and_deduplicate_names(manual_names, imported_names)
    if not names:
        return jsonify({"error": "Please enter or import at least one valid recipient name."}), 400

    if len(names) > MAX_RECIPIENTS_PER_JOB:
        return jsonify({
            "error": (
                f"Maximum recipients per job is {MAX_RECIPIENTS_PER_JOB}, but you provided {len(names)}. "
                "Process the first batch and then run the remaining recipients in additional batches."
            ),
            "code": "LIMIT_EXCEEDED",
            "max_recipients": MAX_RECIPIENTS_PER_JOB,
            "provided": len(names),
        }), 400

    # Optional custom font validation (TTF, OTF, WOFF, WOFF2)
    custom_font_bytes: bytes | None = None
    font_file = request.files.get("font")
    if font_file and font_file.filename:
        font_ext = Path(font_file.filename).suffix.lower()
        if font_ext not in ALLOWED_FONT_EXTENSIONS:
            return jsonify({"error": "Unsupported font format. Please upload a .ttf, .otf, .woff, or .woff2 font file."}), 400
        raw_font_bytes = font_file.read()
        if not raw_font_bytes:
            return jsonify({"error": "The uploaded font file is empty."}), 400
        if len(raw_font_bytes) > MAX_FONT_BYTES:
            return jsonify({"error": f"Font file exceeds {format_bytes(MAX_FONT_BYTES)} limit."}), 400
        try:
            custom_font_bytes, _ = normalize_font_bytes(raw_font_bytes, font_ext)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    filename_prefix = request.form.get("filename_prefix", "certificate").strip() or "certificate"
    auto_fit = request.form.get("auto_fit", "true").lower() != "false"
    preserve_style = request.form.get("preserve_style", "true").lower() != "false"

    font_size_override = None
    raw_override = request.form.get("font_size_override", "").strip()
    if raw_override:
        try:
            val = float(raw_override)
            if 6.0 <= val <= 144.0:
                font_size_override = val
        except ValueError:
            return jsonify({"error": "Custom font size must be a number between 6 and 144."}), 400

    selection_box = None
    raw_box = request.form.get("selection_box", "").strip()
    if raw_box:
        try:
            parsed_box = json.loads(raw_box)
            if isinstance(parsed_box, dict) and all(k in parsed_box for k in ("x0", "y0", "x1", "y1")):
                selection_box = parsed_box
        except json.JSONDecodeError:
            return jsonify({"error": "Invalid selection_box coordinates."}), 400

    # Ensure either {{NAME}} placeholder exists OR manual selection_box is provided
    check_doc = fitz.open(stream=template_bytes, filetype="pdf")
    try:
        has_placeholder = bool(extract_placeholder_locations(check_doc))
    finally:
        check_doc.close()

    if not has_placeholder and not selection_box:
        return jsonify({
            "error": (
                "No {{NAME}} placeholder was found in this PDF. Please draw a selection box "
                "over the blank recipient-name area on the template preview before generating."
            )
        }), 400

    text_color_hex = request.form.get("text_color", "").strip() or None
    alignment = request.form.get("alignment", "center").strip().lower() or "center"
    font_id = request.form.get("font_id", "").strip() or None
    bold = request.form.get("bold", "false").lower() == "true"
    italic = request.form.get("italic", "false").lower() == "true"
    try:
        letter_spacing = max(-4.0, min(20.0, float(request.form.get("letter_spacing", "0") or 0)))
    except ValueError:
        letter_spacing = 0.0

    job_id = uuid.uuid4().hex
    download_token = secrets.token_urlsafe(24)
    initial_job = {
        "job_id": job_id,
        "download_token": download_token,
        "status": "processing",
        "stage": "preparing_template",
        "cancelled": False,
        "template_filename": template_filename,
        "total": len(names),
        "processed": 0,
        "generated_count": 0,
        "failed_count": 0,
        "duplicates_removed": duplicates_removed,
        "current_name": "",
        "failures": [],
        "zip_path": None,
        "zip_size_bytes": 0,
        "created_at": time.time(),
        "error": None,
    }
    with STATE_LOCK:
        JOBS[job_id] = initial_job
        save_meta("jobs", job_id, initial_job)

    allowed, retry_after = check_rate_limit("generate")
    if not allowed:
        return jsonify({"error": f"Rate limit exceeded. Retry in {retry_after}s."}), 429

    use_chunked = request.form.get("chunked", "false").lower() == "true"
    if use_chunked:
        tpl_key = f"tmp/{job_id}_tpl.bin"
        tpl_locator = STORAGE.put_bytes(tpl_key, template_bytes, content_type="application/octet-stream")
        font_key = None
        font_locator = None
        if custom_font_bytes:
            font_key = f"tmp/{job_id}_font.bin"
            font_locator = STORAGE.put_bytes(font_key, custom_font_bytes, content_type="application/octet-stream")
        batch_cfg = {
            "job_id": job_id,
            "template_key": tpl_key,
            "template_locator": tpl_locator,
            "custom_font_key": font_key,
            "custom_font_locator": font_locator,
            "names": names,
            "filename_prefix": filename_prefix,
            "auto_fit": auto_fit,
            "preserve_style": preserve_style,
            "font_size_override": font_size_override,
            "selection_box": selection_box,
            "text_color_hex": text_color_hex,
            "alignment": alignment,
            "font_id": font_id,
            "bold": bold,
            "italic": italic,
            "letter_spacing": letter_spacing,
            "next_index": 0,
            "used_filenames": [],
        }
        with STATE_LOCK:
            save_meta("batch_cfg", job_id, batch_cfg)
        snapshot = _process_job_chunk(job_id, chunk_size=BATCH_CHUNK_SIZE)
        snapshot["chunked"] = True
        return jsonify(snapshot), (200 if snapshot["status"] != "processing" else 202)

    # On Vercel Serverless Functions, background threads are terminated after response;
    # execute synchronously unless chunked mode is used.
    run_async = (request.form.get("async", "false").lower() == "true") and (not IS_VERCEL)
    if run_async:
        worker = threading.Thread(
            target=run_generation_job,
            args=(
                job_id,
                template_bytes,
                names,
                custom_font_bytes,
                filename_prefix,
                auto_fit,
                preserve_style,
                font_size_override,
                selection_box,
                text_color_hex,
                alignment,
                font_id,
                bold,
                italic,
                letter_spacing,
            ),
            daemon=True,
        )
        worker.start()
        return jsonify({
            "job_id": job_id,
            "status": "processing",
            "stage": "preparing_template",
            "total": len(names),
            "processed": 0,
            "remaining": len(names),
            "percent": 0.0,
        }), 202

    # Synchronous execution
    run_generation_job(
        job_id,
        template_bytes,
        names,
        custom_font_bytes,
        filename_prefix,
        auto_fit,
        preserve_style,
        font_size_override,
        selection_box,
        text_color_hex,
        alignment,
        font_id,
        bold,
        italic,
        letter_spacing,
    )

    with STATE_LOCK:
        job_data = dict(JOBS.get(job_id, {}))

    if job_data.get("status") == "failed" and job_data.get("generated_count", 0) == 0:
        return jsonify({
            "error": job_data.get("error") or "Failed to generate any certificates.",
            "failures": job_data.get("failures", []),
        }), 500

    return jsonify(_build_job_snapshot(job_data))


@app.route("/generate-batch/<job_id>", methods=["POST"])
def generate_batch_step(job_id: str):
    """Process the next chunk of certificates for an active chunked generation job."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return jsonify({"error": "Invalid job ID."}), 400
    cleanup_stale_files(exclude_job_id=job_id)
    try:
        snapshot = _process_job_chunk(job_id, chunk_size=BATCH_CHUNK_SIZE)
        snapshot["chunked"] = True
        return jsonify(snapshot)
    except KeyError:
        return jsonify({"error": "Job not found or expired."}), 404
    except OSError as exc:
        logger.exception("Storage/OS error during chunked batch step for job %s", job_id)
        if getattr(exc, "errno", None) == errno.ENOSPC:
            cleanup_stale_files()
            return jsonify({
                "error": (
                    "Serverless temporary storage (/tmp) is full for this batch size. "
                    "Please try a smaller batch or configure Vercel Blob storage."
                )
            }), 507
        return jsonify({"error": f"Storage error during batch generation: {exc}"}), 500
    except Exception:
        logger.exception("Chunked batch step failed for job %s", job_id)
        _update_job_state(
            job_id,
            flush=True,
            status="failed",
            stage="failed",
            error="An unexpected error occurred during batch generation.",
        )
        return jsonify({"error": "An unexpected error occurred during batch generation."}), 500


@app.route("/job/<job_id>/files", methods=["GET"])
def list_job_files(job_id: str):
    """Return paginated individual PDF download links for large completed jobs."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return jsonify({"error": "Invalid job ID."}), 400
    with STATE_LOCK:
        job = JOBS.get(job_id) or load_meta("jobs", job_id)
    if not job:
        return jsonify({"error": "Job not found or expired."}), 404

    page = max(1, int(request.args.get("page", "1") or 1))
    per_page = min(200, max(10, int(request.args.get("per_page", "50") or 50)))
    q = (request.args.get("q", "") or "").strip().lower()
    token = job.get("download_token", "")
    all_indiv = job.get("individual_pdfs", [])
    if q:
        filtered = [item for item in all_indiv if q in item.get("name", "").lower() or q in item.get("filename", "").lower()]
    else:
        filtered = all_indiv

    total = len(filtered)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    start = (page - 1) * per_page
    items = [
        {
            "name": item["name"],
            "filename": item["filename"],
            "url": f"/download/{job_id}/file/{item['filename']}?token={token}",
        }
        for item in filtered[start : start + per_page]
    ]
    return jsonify({
        "job_id": job_id,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
        "items": items,
    })


@app.route("/cancel/<job_id>", methods=["POST"])
def cancel_generation_job(job_id: str):
    """Mark an active generation job as cancelled."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return jsonify({"error": "Invalid job ID."}), 400
    with STATE_LOCK:
        job = JOBS.get(job_id) or load_meta("jobs", job_id)
        if not job:
            return jsonify({"error": "Job not found or expired."}), 404
        if job.get("status") in ("completed", "failed", "cancelled"):
            return jsonify(_build_job_snapshot(job))
        job["cancelled"] = True
        job["status"] = "cancelled"
        job["stage"] = "cancelled"
        JOBS[job_id] = job
        save_meta("jobs", job_id, job)
    return jsonify(_build_job_snapshot(job))


@app.route("/progress/<job_id>", methods=["GET"])
def job_progress(job_id: str):
    """Return real-time generation progress for an active or completed job."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return jsonify({"error": "Invalid job ID."}), 400

    with STATE_LOCK:
        job = JOBS.get(job_id) or load_meta("jobs", job_id)
        if not job:
            return jsonify({"error": "Job not found or expired."}), 404
        snapshot = _build_job_snapshot(job)
    return jsonify(snapshot)


@app.route("/download/<job_id>", methods=["GET"])
def download_zip(job_id: str):
    """Authorize token and stream the generated ZIP file from private storage."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return jsonify({"error": "Invalid download ID."}), 400

    with STATE_LOCK:
        job = JOBS.get(job_id) or load_meta("jobs", job_id)
        if not job or not (job.get("zip_key") or job.get("zip_path")):
            return jsonify({"error": "Certificate archive not found or expired."}), 404
        expected_token = job.get("download_token", "")
        provided_token = request.args.get("token", "")
        if expected_token and not hmac.compare_digest(provided_token, expected_token):
            return jsonify({"error": "Unauthorized download token."}), 403
        zip_key = job.get("zip_key", f"zips/{job_id}.zip")
        zip_locator = job.get("zip_locator")

    zip_bytes = STORAGE.get_bytes(zip_key, blob_url=zip_locator)
    if not zip_bytes:
        return jsonify({"error": "Certificate archive has expired or is unavailable."}), 404

    if DELETE_AFTER_DOWNLOAD:
        STORAGE.delete(zip_key, blob_url=zip_locator)
        with STATE_LOCK:
            JOBS.pop(job_id, None)
            delete_meta("jobs", job_id)

    return send_file(
        io.BytesIO(zip_bytes),
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"personalized_certificates_{job_id[:8]}.zip",
    )


@app.route("/download/<job_id>/file/<filename>", methods=["GET"])
def download_individual_pdf(job_id: str, filename: str):
    """Authorize token and stream an individual personalized PDF certificate."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return jsonify({"error": "Invalid job ID."}), 400

    safe_file = secure_filename(filename)
    if not safe_file or not safe_file.lower().endswith(".pdf"):
        return jsonify({"error": "Invalid PDF filename."}), 400

    with STATE_LOCK:
        job = JOBS.get(job_id) or load_meta("jobs", job_id)
        if not job:
            return jsonify({"error": "Job not found or expired."}), 404
        expected_token = job.get("download_token", "")
        provided_token = request.args.get("token", "")
        if expected_token and not hmac.compare_digest(provided_token, expected_token):
            return jsonify({"error": "Unauthorized download token."}), 403
        matched = next((p for p in job.get("individual_pdfs", []) if p.get("filename") == safe_file), None)
        if not matched:
            return jsonify({"error": "Certificate file not found in this job."}), 404
        job_zip_key = job.get("zip_key", f"zips/{job_id}.zip")
        job_zip_locator = job.get("zip_locator")

    pdf_bytes = None
    if matched.get("key"):
        pdf_bytes = STORAGE.get_bytes(matched["key"], blob_url=matched.get("locator"))
    if not pdf_bytes and job_zip_key:
        zip_bytes = STORAGE.get_bytes(job_zip_key, blob_url=job_zip_locator)
        if zip_bytes:
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                if safe_file in zf.namelist():
                    pdf_bytes = zf.read(safe_file)
    if not pdf_bytes:
        return jsonify({"error": "Certificate file has expired or is unavailable."}), 404

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=safe_file,
    )


@app.errorhandler(400)
def handle_bad_request(err):
    return jsonify({"error": getattr(err, "description", "Bad request.")}), 400


@app.errorhandler(404)
def handle_not_found(_err):
    return jsonify({"error": "Requested endpoint or resource was not found."}), 404


@app.errorhandler(405)
def handle_method_not_allowed(_err):
    return jsonify({"error": "HTTP method is not allowed for this endpoint."}), 405


@app.errorhandler(413)
def handle_file_too_large(_err):
    return jsonify({"error": "Uploaded file(s) exceed the maximum allowed request size."}), 413


@app.errorhandler(500)
def handle_internal_error(_err):
    logger.exception("Unhandled 500 internal server error on %s", request.path)
    return jsonify({"error": "Internal server error while processing your request. Please try again."}), 500


@app.errorhandler(Exception)
def handle_unhandled_exception(err):
    from werkzeug.exceptions import HTTPException
    if isinstance(err, HTTPException):
        return jsonify({"error": err.description or err.name}), err.code or 500
    logger.exception("Unhandled exception on %s", request.path)
    return jsonify({"error": "An unexpected server error occurred. Please try again."}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
