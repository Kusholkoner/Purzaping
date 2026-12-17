"""Offline tests (fake Sarvam client) + opt-in live tests.
Run:  pytest -q                         (offline)
      LIVE=1 AUDIO_EN=a.wav pytest -q   (adds live STT/TTS; prints latency)"""
import base64, io, os, wave

import pytest
from fastapi.testclient import TestClient

from app.api.routes import voice
from app.core.config import get_settings
from app.main import app
from app.services.voice import audio_utils as au
from app.services.voice.pipeline import EchoAgent, VoicePipeline
from app.services.voice.store import VoiceStore
from app.services.voice.stt_service import SarvamSTTService
from app.services.voice.tts_service import SarvamTTSService


def make_wav(seconds=1.0, rate=16000) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return b.getvalue()


class Obj:
    def __init__(self, **k): self.__dict__.update(k)


class FakeSarvam:
    def __init__(self, transcript="I need 6 2 0 5 bearing", fail=False):
        self.transcript, self.fail = transcript, fail
        self.speech_to_text = Obj(transcribe=self._stt)
        self.text_to_speech = Obj(convert=self._tts)

    async def _stt(self, **kw):
        return Obj(transcript=self.transcript, language_code="en-IN", request_id="r1")

    async def _tts(self, **kw):
        if self.fail:
            e = RuntimeError("boom"); e.status_code = 400; raise e
        return Obj(audios=[base64.b64encode(make_wav(0.2)).decode()], request_id="t1")


@pytest.fixture
def client():
    s = get_settings(); fake = FakeSarvam()
    p = VoicePipeline(SarvamSTTService(s, fake), SarvamTTSService(s, fake), EchoAgent(), VoiceStore(s))
    app.dependency_overrides[voice.get_pipeline] = lambda: p
    yield TestClient(app), fake
    app.dependency_overrides.clear()


def test_validation():
    with pytest.raises(au.AudioError) as e: au.validate_audio(b"", 1000, 30)
    assert e.value.code == "empty_audio"
    with pytest.raises(au.AudioError) as e: au.validate_audio(b"notaudio" * 10, 1000, 30)
    assert e.value.code == "unsupported_format"
    with pytest.raises(au.AudioError) as e: au.validate_audio(make_wav(31), 10**7, 30)
    assert e.value.code == "audio_too_long" and e.value.fallback == "batch"


def test_normalize_keeps_part_numbers():
    assert au.normalize_transcript("need 6 2 0 5 bearing, qty 10 5") == "need 6205 bearing, qty 10 5"
    assert au.normalize_transcript("SKF 6205-2RS") == "SKF 6205-2RS"


def test_split_and_merge():
    assert all(len(c) <= 50 for c in au.split_text("Hello there. " * 20, 50))
    assert au.merge_wavs([make_wav(.1), make_wav(.1)])[:4] == b"RIFF"


def test_stt_endpoint(client):
    c, _ = client
    r = c.post("/api/v1/voice/stt", files={"file": ("a.wav", make_wav(), "audio/wav")}, data={"forward_to_agent": "true"})
    j = r.json(); assert r.status_code == 200
    assert j["transcription"] == "I need 6205 bearing" and "agent" in j


def test_stt_bad_file(client):
    c, _ = client
    r = c.post("/api/v1/voice/stt", files={"file": ("a.txt", b"hello world", "text/plain")})
    assert r.status_code == 415 and r.json()["fallback"] == "text_input"


def test_tts_endpoint(client):
    c, _ = client
    r = c.post("/api/v1/voice/tts", json={"text": "Bearing found 2 km away.", "language_code": "en-IN"})
    assert r.status_code == 200 and r.json()["language"] == "en-IN"
    r = c.post("/api/v1/voice/tts", json={"text": "hi", "response_format": "audio"})
    assert r.headers["content-type"] == "audio/wav"


def test_converse_tts_failure_keeps_text(client):
    c, fake = client; fake.fail = True
    r = c.post("/api/v1/voice/converse", files={"file": ("a.wav", make_wav(), "audio/wav")})
    j = r.json(); assert r.status_code == 200
    assert j["agent"]["text"] and j["tts"] is None and j["tts_error"]["code"] == "provider_rejected"


live = pytest.mark.skipif(not os.getenv("LIVE"), reason="set LIVE=1 and SARVAM_API_KEY")


@live
@pytest.mark.parametrize("env", ["AUDIO_EN", "AUDIO_HI", "AUDIO_MR", "AUDIO_HINGLISH"])
def test_live_stt(env):
    path = os.getenv(env)
    if not path: pytest.skip(f"{env} not set")
    import asyncio
    s = get_settings(); data = open(path, "rb").read()
    info = au.validate_audio(data, s.voice_max_audio_bytes, s.voice_sync_max_seconds)
    mode = "codemix" if env == "AUDIO_HINGLISH" else "transcribe"
    res = asyncio.run(SarvamSTTService(s).transcribe(data, info, mode))
    print(f"\n[{env}] {res.processing_ms}ms lang={res.language_code} -> {res.transcript}")
    assert res.transcript


@live
@pytest.mark.parametrize("lang,text", [("en-IN", "I found three shops near you with a 6205 bearing."),
                                       ("hi-IN", "आपके पास तीन दुकानों में 6205 बेयरिंग मिली है।")])
def test_live_tts(lang, text):
    import asyncio
    res = asyncio.run(SarvamTTSService(get_settings()).synthesize(text, lang))
    print(f"\n[{lang}] {res.processing_ms}ms speaker={res.speaker} bytes={len(res.audio_b64)}")
    assert base64.b64decode(res.audio_b64)[:4] == b"RIFF"
