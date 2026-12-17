"""Optional Supabase persistence for voice media + metadata. No-ops when disabled."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from app.core.config import Settings


class VoiceStore:
    def __init__(self, settings: Settings):
        self.s = settings
        self.enabled = bool(settings.supabase_url and settings.supabase_service_key)
        self._client = None

    def _sb(self):
        if self._client is None:
            from supabase import create_client
            self._client = create_client(self.s.supabase_url, self.s.supabase_service_key)
        return self._client

    async def save_audio(self, session_id: str | None, kind: str, data: bytes, mime: str) -> str | None:
        """Returns storage path, or None if storage is off/failed (never blocks the request)."""
        if not (self.enabled and self.s.voice_store_audio):
            return None
        path = f"{session_id or 'nosession'}/{kind}/{uuid.uuid4().hex}"
        try:
            await asyncio.to_thread(
                lambda: self._sb().storage.from_(self.s.voice_bucket).upload(path, data, {"content-type": mime})
            )
            return path
        except Exception as exc:  # noqa: BLE001
            print(f"[voice-store] upload failed: {type(exc).__name__}")
            return None

    async def signed_url(self, path: str, ttl_s: int = 300) -> str | None:
        if not (self.enabled and path):
            return None
        try:
            res = await asyncio.to_thread(
                lambda: self._sb().storage.from_(self.s.voice_bucket).create_signed_url(path, ttl_s))
            return res.get("signedURL") or res.get("signedUrl")
        except Exception:  # noqa: BLE001
            return None

    async def record(self, **row) -> None:
        if not self.enabled:
            return
        row["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=self.s.voice_retention_hours)).isoformat()
        try:
            await asyncio.to_thread(lambda: self._sb().table("voice_events").insert(row).execute())
        except Exception as exc:  # noqa: BLE001
            print(f"[voice-store] insert failed: {type(exc).__name__}")
