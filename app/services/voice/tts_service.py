"""Sarvam Text-to-Speech (REST). Returns WAV."""
import base64
import time

from pydantic import BaseModel

from app.core.config import DEFAULT_SPEAKERS, DEFAULT_SPEAKERS_V4, SUPPORTED_TTS_LANGUAGES, Settings
from .audio_utils import AudioError, clean_for_speech, merge_wavs, split_text
from .retry import call_with_retry


class TTSResult(BaseModel):
    audio_b64: str
    mime: str = "audio/wav"
    language: str
    speaker: str
    model: str
    request_id: str | None = None
    processing_ms: int
    spoken_text: str


def resolve_language(code: str | None) -> str:
    return code if code in SUPPORTED_TTS_LANGUAGES else "hi-IN"


def resolve_speaker(language: str, requested: str | None, default: str, model: str = "bulbul:v4-flash") -> str:
    sp = (requested or "").strip().lower()
    is_v4 = model.startswith("bulbul:v4")
    if sp:
        if is_v4 and "_" not in sp:
            return DEFAULT_SPEAKERS_V4.get(language, "shubh_en_narration")
        return sp
    if is_v4:
        return DEFAULT_SPEAKERS_V4.get(language, "shubh_en_narration")
    return DEFAULT_SPEAKERS.get(language) or (default if "_" not in default else "shubh")


class SarvamTTSService:
    def __init__(self, settings: Settings, client=None):
        self.s = settings
        if client is None:
            from sarvamai import AsyncSarvamAI
            client = AsyncSarvamAI(api_subscription_key=settings.sarvam_api_key)
        self.client = client

    async def _convert_chunks(self, chunks: list[str], lang: str, spk: str, model: str):
        wavs: list[bytes] = []
        request_id = None
        for chunk in chunks:
            resp = await call_with_retry(lambda c=chunk: self.client.text_to_speech.convert(
                text=c,
                language_code=lang,
                speaker=spk,
                model=model,
                speech_sample_rate=self.s.sarvam_tts_sample_rate,
                output_audio_codec="wav",
            ))
            audios = getattr(resp, "audios", None) or []
            if not audios:
                raise AudioError("invalid_audio_response", "Speech provider returned no audio.", 502, fallback="text")
            wavs.extend(base64.b64decode(a) for a in audios)
            request_id = request_id or getattr(resp, "request_id", None)
        return wavs, request_id

    async def synthesize(self, text: str, language_code: str | None = None, speaker: str | None = None) -> TTSResult:
        spoken = clean_for_speech(text)
        if not spoken:
            raise AudioError("empty_text", "Nothing to speak.", 422, fallback=None)
        lang = resolve_language(language_code)
        used_model = self.s.sarvam_tts_model
        spk = resolve_speaker(lang, speaker, self.s.sarvam_tts_speaker, used_model)
        t0 = time.perf_counter()
        chunks = split_text(spoken, self.s.tts_chunk_chars)
        try:
            wavs, request_id = await self._convert_chunks(chunks, lang, spk, used_model)
        except AudioError as exc:
            if exc.code == "provider_rejected" and used_model != "bulbul:v3":
                used_model = "bulbul:v3"
                spk = resolve_speaker(lang, speaker, "shubh", used_model)
                wavs, request_id = await self._convert_chunks(chunks, lang, spk, used_model)
            else:
                raise
        try:
            audio = merge_wavs(wavs)
        except Exception as exc:
            raise AudioError("invalid_audio_response", "Provider audio could not be assembled.", 502, fallback="text") from exc
        return TTSResult(
            audio_b64=base64.b64encode(audio).decode(), language=lang, speaker=spk,
            model=used_model, request_id=request_id,
            processing_ms=int((time.perf_counter() - t0) * 1000), spoken_text=spoken,
        )
