"""
Storage abstraction supporting:
1. Vercel Blob (when BLOB_READ_WRITE_TOKEN is configured) — private-proxied storage
2. Local / persistent disk storage (STORAGE_ROOT or /tmp/cert-storage on Vercel)
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class StorageBackend:
    """Unified storage interface for templates, fonts, recipients, PDFs, ZIPs, and metadata."""

    def __init__(self, local_root: Path):
        self.local_root = Path(local_root).resolve()
        self.blob_token = os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()
        self.blob_api_base = os.environ.get("BLOB_API_URL", "https://blob.vercel-storage.com").rstrip("/")
        self.use_blob = bool(self.blob_token)

    def _local_path(self, key: str) -> Path:
        clean_key = key.lstrip("/").replace("\\", "/")
        target = (self.local_root / clean_key).resolve()
        if not target.is_relative_to(self.local_root):
            raise ValueError("Invalid storage key path.")
        return target

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        """Store bytes in Vercel Blob (if configured) and/or local storage. Returns storage locator."""
        clean_key = key.lstrip("/").replace("\\", "/")
        if self.use_blob:
            url = f"{self.blob_api_base}/{urllib.parse.quote(clean_key, safe='/')}"
            req = urllib.request.Request(
                url,
                data=data,
                method="PUT",
                headers={
                    "Authorization": f"Bearer {self.blob_token}",
                    "Content-Type": content_type,
                    "x-api-version": "7",
                    "x-add-random-suffix": "0",
                },
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
                return resp_data.get("url", url)

        target = self._local_path(clean_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(target)

    def get_bytes(self, key: str, blob_url: str | None = None) -> bytes | None:
        """Retrieve bytes from Vercel Blob or local storage."""
        if self.use_blob:
            target_url = blob_url or f"{self.blob_api_base}/{urllib.parse.quote(key.lstrip('/'), safe='/')}"
            req = urllib.request.Request(
                target_url,
                method="GET",
                headers={"Authorization": f"Bearer {self.blob_token}"},
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                raise

        target = self._local_path(key)
        if not target.exists():
            return None
        return target.read_bytes()

    def exists(self, key: str, blob_url: str | None = None) -> bool:
        if self.use_blob:
            return self.get_bytes(key, blob_url=blob_url) is not None
        return self._local_path(key).exists()

    def delete(self, key: str, blob_url: str | None = None) -> None:
        if self.use_blob:
            target_url = blob_url or f"{self.blob_api_base}/{urllib.parse.quote(key.lstrip('/'), safe='/')}"
            req = urllib.request.Request(
                f"{self.blob_api_base}/delete",
                data=json.dumps({"urls": [target_url]}).encode("utf-8"),
                method="POST",
                headers={
                    "Authorization": f"Bearer {self.blob_token}",
                    "Content-Type": "application/json",
                    "x-api-version": "7",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=15):
                    pass
            except Exception:
                pass
            return

        target = self._local_path(key)
        if target.exists():
            try:
                target.unlink()
            except OSError:
                pass

    def put_json(self, key: str, payload: dict) -> str:
        return self.put_bytes(
            key,
            json.dumps(payload).encode("utf-8"),
            content_type="application/json",
        )

    def get_json(self, key: str) -> dict | None:
        raw = self.get_bytes(key)
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None
