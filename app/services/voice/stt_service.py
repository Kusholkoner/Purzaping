"""Sarvam Speech-to-Text (REST). Independent of the agent - swap providers by
re-implementing `transcribe()` with the same STTResult."""
import time

from pydantic import BaseModel

from app.core.config import Settings
from .audio_utils import AudioError, AudioInfo, normalize_transcript
from .retry import call_with_retry

VALID_MODES = {"transcribe", "translate", "verbatim", "translit", "codemix"}
DEFAULT_KEYTERMS = [
    "SKF", "FAG", "NSK", "NTN", "Schneider", "Siemens", "Crompton", "Fenner",
    "Kirloskar", "6205", "6204", "2RS", "ZZ", "contactor", "bearing",
    "solenoid", "gearbox", "coupler", "gasket", "relay",
]


class STTResult(BaseModel):
    transcript: str            # normalized
    raw_transcript: str        # exactly what the provider returned
    language_code: str | None
    request_id: str | None = None
    model: str
    mode: str
    processing_ms: int
    confidence: float | None = None  # provider does not currently expose one; kept for future


class SarvamSTTService:
    def __init__(self, settings: Settings, client=None):
        self.s = settings
        if client is None:
            from sarvamai import AsyncSarvamAI
            client = AsyncSarvamAI(api_subscription_key=settings.sarvam_api_key)
        self.client = client

    async def transcribe(
        self, audio: bytes, info: AudioInfo, mode: str = "transcribe", language_code: str = "unknown",
        keyterms: list[str] | None = None,
    ) -> STTResult:
        if mode not in VALID_MODES:
            raise AudioError("invalid_mode", f"mode must be one of {sorted(VALID_MODES)}", 422)
        t0 = time.perf_counter()
        used_model = self.s.sarvam_stt_model
        terms = keyterms if keyterms is not None else DEFAULT_KEYTERMS
        kwargs = {
            "file": (f"audio.{info.fmt}", audio, info.mime),
            "model": used_model,
            "mode": mode,
            "language_code": language_code or "unknown",
        }
        try:
            resp = await call_with_retry(lambda: self.client.speech_to_text.transcribe(**kwargs, keyterms=terms))
        except AudioError as exc:
            if exc.code == "provider_rejected" and used_model != "saaras:v3":
                used_model = "saaras:v3"
                resp = await call_with_retry(lambda: self.client.speech_to_text.transcribe(
                    **{**kwargs, "model": used_model}))
            else:
                raise
        raw = (getattr(resp, "transcript", "") or "").strip()
        if not raw:
            raise AudioError("no_speech", "Could not recognise any speech. Please try again or type your request.")
        return STTResult(
            transcript=normalize_transcript(raw),
            raw_transcript=raw,
            language_code=getattr(resp, "language_code", None),
            request_id=getattr(resp, "request_id", None),
            model=used_model,
            mode=mode,
            processing_ms=int((time.perf_counter() - t0) * 1000),
        )
