"""Image validation + optional Supabase Storage (private bucket, signed URLs)."""
import asyncio
import uuid

from app.core.config import Settings
from app.core.errors import AppError

_MIME = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def sniff_image(d: bytes) -> str | None:
    if d[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
        return "webp"
    return None


def validate_image(data: bytes, max_bytes: int) -> tuple[str, str]:
    if not data:
        raise AppError("empty_image", "No image received.", 422)
    if len(data) > max_bytes:
        raise AppError("image_too_large", f"Image exceeds {max_bytes // 1_000_000} MB.", 413)
    fmt = sniff_image(data)
    if not fmt:
        raise AppError("unsupported_image", "Use a JPEG, PNG or WebP image.", 415)
    return fmt, _MIME[fmt]


class MediaStore:
    def __init__(self, settings: Settings):
        self.s = settings
        self.enabled = bool(settings.supabase_url and settings.supabase_service_key)
        self._c = None

    def _sb(self):
        if self._c is None:
            from supabase import create_client
            self._c = create_client(self.s.supabase_url, self.s.supabase_service_key)
        return self._c

    async def upload(self, session_id: str, data: bytes, fmt: str, mime: str) -> str | None:
        if not self.enabled:
            return None
        path = f"{session_id}/{uuid.uuid4().hex}.{fmt}"
        try:
            await asyncio.to_thread(lambda: self._sb().storage.from_(self.s.image_bucket).upload(path, data, {"content-type": mime}))
            return path
        except Exception as exc:  # noqa: BLE001
            raise AppError("storage_failed", "Could not store the image.", 502) from exc

    async def signed_url(self, path: str | None, ttl_s: int = 300) -> str | None:
        if not (self.enabled and path):
            return None
        try:
            r = await asyncio.to_thread(lambda: self._sb().storage.from_(self.s.image_bucket).create_signed_url(path, ttl_s))
            return r.get("signedURL") or r.get("signedUrl")
        except Exception:  # noqa: BLE001
            return None
