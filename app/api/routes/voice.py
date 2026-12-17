import base64
from functools import lru_cache

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import deps
from app.core.config import Settings, get_settings
from app.core.security import User, get_current_user
from app.services.voice.audio_utils import AudioError, validate_audio
from app.services.voice.pipeline import AgentPort, VoicePipeline
from app.services.voice.store import VoiceStore
from app.services.voice.stt_service import SarvamSTTService
from app.services.voice.tts_service import SarvamTTSService

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


def get_agent() -> AgentPort:
    return deps.get_services().agent


@lru_cache
def _pipeline_parts():
    s = get_settings()
    return SarvamSTTService(s), SarvamTTSService(s), VoiceStore(s)


def get_pipeline() -> VoicePipeline:
    stt, tts, store = _pipeline_parts()
    return VoicePipeline(stt, tts, get_agent(), store)


def _loc(lat, lng):
    return (lat, lng) if lat is not None and lng is not None else None


async def read_valid(file: UploadFile, s: Settings):
    data = await file.read(s.voice_max_audio_bytes + 1)
    return data, validate_audio(data, s.voice_max_audio_bytes, s.voice_sync_max_seconds)


@router.post("/stt")
async def stt(
    file: UploadFile = File(...), session_id: str | None = Form(None), mode: str = Form("transcribe"),
    language_code: str = Form("unknown"), forward_to_agent: bool = Form(False),
    lat: float | None = Form(None), lng: float | None = Form(None),
    s: Settings = Depends(get_settings), p: VoicePipeline = Depends(get_pipeline),
    user: User = Depends(get_current_user),
):
    data, info = await read_valid(file, s)
    res = await p.transcribe(data, info, session_id, mode, language_code)
    body = {"status": "ok", "session_id": session_id, "transcription": res.transcript,
            "language": res.language_code, "confidence": res.confidence, "request_id": res.request_id,
            "model": res.model, "mode": res.mode, "processing_ms": res.processing_ms,
            "audio": {"format": info.fmt, "duration_s": info.duration_s}}
    if forward_to_agent:
        reply = await p.agent.handle_text(session_id=session_id, text=res.transcript, language_code=res.language_code,
                                          input_method="voice", user_id=user.id, location=_loc(lat, lng))
        body["agent"] = reply.model_dump()
        body["session_id"] = reply.session_id
    return body


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    language_code: str | None = None
    speaker: str | None = None
    session_id: str | None = None
    response_format: str = Field("json", pattern="^(json|audio)$")


@router.post("/tts")
async def tts(req: TTSRequest, p: VoicePipeline = Depends(get_pipeline), user: User = Depends(get_current_user)):
    res = await p.speak(req.text, req.language_code, req.speaker, req.session_id)
    if req.response_format == "audio":
        return Response(base64.b64decode(res.audio_b64), media_type=res.mime,
                        headers={"X-Language": res.language, "X-Model": res.model})
    return {"status": "ok", "audio_base64": res.audio_b64, "mime": res.mime, "language": res.language,
            "speaker": res.speaker, "model": res.model, "request_id": res.request_id,
            "processing_ms": res.processing_ms}


@router.post("/converse")
async def converse(
    file: UploadFile = File(...), session_id: str | None = Form(None), mode: str = Form("transcribe"),
    language_code: str = Form("unknown"), speaker: str | None = Form(None),
    lat: float | None = Form(None), lng: float | None = Form(None),
    s: Settings = Depends(get_settings), p: VoicePipeline = Depends(get_pipeline),
    user: User = Depends(get_current_user),
):
    data, info = await read_valid(file, s)
    return await p.converse(data, info, session_id, mode, language_code, speaker, user.id, _loc(lat, lng))


def audio_error_handler(_, exc: AudioError):
    return JSONResponse(status_code=exc.status, content={
        "status": "error", "error": {"code": exc.code, "message": exc.message}, "fallback": exc.fallback})
