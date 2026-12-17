"""LLM provider interface + Gemini REST implementation (swap by implementing LLM)."""
import base64
import json
import logging
import re
from typing import Protocol

import httpx

from app.core.config import Settings
from app.core.errors import AppError

log = logging.getLogger("llm")
_FALLBACK_MODEL = "gemini-3.5-flash-lite"


class LLM(Protocol):
    async def json(self, prompt: str, image: tuple[bytes, str] | None = None) -> dict: ...
    async def text(self, prompt: str) -> str: ...


class GeminiLLM:
    def __init__(self, settings: Settings):
        self.s = settings
        self.model = settings.google_model or _FALLBACK_MODEL

    def _url(self, model: str) -> str:
        return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    async def _call(self, parts: list[dict], as_json: bool) -> str:
        if not self.s.gemini_api_key:
            raise AppError("llm_not_configured", "GEMINI_API_KEY is not set.", 503)
        cfg: dict = {"temperature": 0}
        if as_json:
            cfg["responseMimeType"] = "application/json"
        last = None
        model = self.model
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=30) as c:
                    r = await c.post(self._url(model), headers={"x-goog-api-key": self.s.gemini_api_key},
                                     json={"contents": [{"parts": parts}], "generationConfig": cfg})
                if r.status_code == 404 and model != _FALLBACK_MODEL:
                    log.warning("Gemini model %s returned 404; falling back to %s", model, _FALLBACK_MODEL)
                    model = _FALLBACK_MODEL
                    self.model = _FALLBACK_MODEL
                    continue
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    last = r.status_code
                    import asyncio; await asyncio.sleep(0.7 * (attempt + 1)); continue
                r.raise_for_status()
                return r.json()["candidates"][0]["content"]["parts"][0]["text"]
            except (httpx.TransportError, KeyError, IndexError) as exc:
                last = type(exc).__name__
                if attempt == 2:
                    break
            except httpx.HTTPStatusError as exc:
                raise AppError("llm_error", f"LLM request failed ({exc.response.status_code}).", 502) from exc
        raise AppError("llm_error", f"LLM unavailable ({last}).", 502)

    async def json(self, prompt, image=None) -> dict:
        parts: list[dict] = [{"text": prompt}]
        if image:
            parts.append({"inline_data": {"mime_type": image[1], "data": base64.b64encode(image[0]).decode()}})
        raw = await self._call(parts, as_json=True)
        raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        try:
            out = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AppError("llm_bad_output", "LLM did not return valid JSON.", 502) from exc
        if isinstance(out, list) and len(out) == 1 and isinstance(out[0], dict):
            out = out[0]
        if not isinstance(out, dict):
            raise AppError("llm_bad_output", "LLM returned unexpected JSON.", 502)
        return out

    async def text(self, prompt: str) -> str:
        return (await self._call([{"text": prompt}], as_json=False)).strip()
