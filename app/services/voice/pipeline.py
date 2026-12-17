"""STT -> Agent -> TTS orchestration. Contains NO business logic: the agent is
reached only through the AgentPort interface."""
from typing import Protocol

from pydantic import BaseModel

from .audio_utils import AudioError, AudioInfo
from .stt_service import SarvamSTTService, STTResult
from .store import VoiceStore
from .tts_service import SarvamTTSService, TTSResult


class AgentReply(BaseModel):
    text: str
    session_id: str
    language: str | None = None
    data: dict = {}          # structured part request / suppliers / etc. for the website


class AgentPort(Protocol):
    async def handle_text(self, *, session_id: str | None, text: str, language_code: str | None,
                          input_method: str, user_id: str | None = None,
                          location: tuple[float, float] | None = None) -> AgentReply: ...


class EchoAgent:
    """Placeholder until the PartsFinder agent (phase 2) exists."""

    async def handle_text(self, *, session_id, text, language_code, input_method, user_id=None, location=None) -> AgentReply:
        return AgentReply(text=f"I heard: {text}", session_id=session_id or "unassigned", language=language_code)


class VoicePipeline:
    def __init__(self, stt: SarvamSTTService, tts: SarvamTTSService, agent: AgentPort, store: VoiceStore):
        self.stt, self.tts, self.agent, self.store = stt, tts, agent, store

    async def transcribe(self, audio: bytes, info: AudioInfo, session_id: str | None,
                         mode: str, language_code: str) -> STTResult:
        path = await self.store.save_audio(session_id, "stt", audio, info.mime)
        try:
            res = await self.stt.transcribe(audio, info, mode, language_code)
        except AudioError as e:
            await self.store.record(session_id=session_id, kind="stt", status="failed",
                                    error_code=e.code, storage_path=path)
            raise
        await self.store.record(session_id=session_id, kind="stt", status="ok", language=res.language_code,
                                model=res.model, transcript=res.transcript, storage_path=path,
                                provider_request_id=res.request_id, duration_ms=res.processing_ms)
        return res

    async def speak(self, text: str, language: str | None, speaker: str | None,
                    session_id: str | None) -> TTSResult:
        res = await self.tts.synthesize(text, language, speaker)
        import base64
        path = await self.store.save_audio(session_id, "tts", base64.b64decode(res.audio_b64), res.mime)
        await self.store.record(session_id=session_id, kind="tts", status="ok", language=res.language,
                                model=res.model, storage_path=path, provider_request_id=res.request_id,
                                duration_ms=res.processing_ms)
        return res

    async def converse(self, audio: bytes, info: AudioInfo, session_id: str | None,
                       mode: str, language_code: str, speaker: str | None,
                       user_id: str | None = None, location: tuple[float, float] | None = None) -> dict:
        stt = await self.transcribe(audio, info, session_id, mode, language_code)
        reply = await self.agent.handle_text(session_id=session_id, text=stt.transcript,
                                             language_code=stt.language_code, input_method="voice",
                                             user_id=user_id, location=location)
        out: dict = {"session_id": reply.session_id, "transcription": stt.model_dump(),
                     "agent": reply.model_dump(), "tts": None, "tts_error": None}
        try:  # TTS failure must never lose the text answer
            out["tts"] = (await self.speak(reply.text, reply.language or stt.language_code,
                                           speaker, reply.session_id)).model_dump()
        except AudioError as e:
            out["tts_error"] = {"code": e.code, "message": e.message}
        return out
