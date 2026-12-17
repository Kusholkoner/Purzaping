"""Audio validation + text helpers. Pure functions, no provider code."""
import io
import re
import shutil
import subprocess
import wave
from dataclasses import dataclass


class AudioError(Exception):
    """Voice-pipeline error with a stable code the website can branch on."""

    def __init__(self, code: str, message: str, status: int = 422, fallback: str | None = "text_input"):
        super().__init__(message)
        self.code, self.message, self.status, self.fallback = code, message, status, fallback


@dataclass(frozen=True)
class AudioInfo:
    fmt: str
    mime: str
    size: int
    duration_s: float | None  # None when it cannot be measured (non-WAV and no ffprobe)


_MIME = {"wav": "audio/wav", "mp3": "audio/mpeg", "ogg": "audio/ogg",
         "flac": "audio/flac", "webm": "audio/webm", "m4a": "audio/mp4"}


def sniff_format(d: bytes) -> str | None:
    """Detect by magic bytes - never trust the client's filename/content-type."""
    if d[:4] == b"RIFF" and d[8:12] == b"WAVE":
        return "wav"
    if d[:3] == b"ID3" or (len(d) > 1 and d[0] == 0xFF and d[1] & 0xE0 == 0xE0):
        return "mp3"
    if d[:4] == b"OggS":
        return "ogg"
    if d[:4] == b"fLaC":
        return "flac"
    if d[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if d[4:8] == b"ftyp":
        return "m4a"
    return None


def _wav_duration(d: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(d)) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return None


def _ffprobe_duration(d: bytes) -> float | None:
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", "-i", "pipe:0"],
            input=d, capture_output=True, timeout=10,
        )
        return float(out.stdout.decode().strip())
    except Exception:
        return None


def validate_audio(data: bytes, max_bytes: int, max_seconds: float) -> AudioInfo:
    if not data:
        raise AudioError("empty_audio", "No audio was received.")
    if len(data) > max_bytes:
        raise AudioError("audio_too_large", f"Audio exceeds {max_bytes // 1_000_000} MB.", status=413)
    fmt = sniff_format(data)
    if fmt is None:
        raise AudioError("unsupported_format", "Unsupported audio format. Use WAV, MP3, OGG, FLAC, WebM or M4A.", status=415)
    dur = _wav_duration(data) if fmt == "wav" else _ffprobe_duration(data)
    if dur is not None and dur < 0.3:
        raise AudioError("empty_audio", "Audio is too short to contain speech.")
    if dur is not None and dur > max_seconds:
        raise AudioError(
            "audio_too_long",
            f"Audio is {dur:.0f}s; the synchronous limit is {max_seconds:.0f}s. Use the batch endpoint.",
            status=422, fallback="batch",
        )
    return AudioInfo(fmt=fmt, mime=_MIME[fmt], size=len(data), duration_s=dur)


# ---- transcript / speech text helpers ------------------------------------

_SPACED_DIGITS = re.compile(r"(?<!\d)(\d)(?:\s+(\d)){2,}(?!\d)")


def normalize_transcript(text: str) -> str:
    """Light cleanup only. Never rewrites words; part numbers/brands stay as spoken.
    Joins runs of 3+ single spoken digits ('6 2 0 5' -> '6205')."""
    text = " ".join((text or "").split())
    return _SPACED_DIGITS.sub(lambda m: re.sub(r"\s+", "", m.group(0)), text)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", ". ", text, flags=re.MULTILINE)
    return " ".join(text.split())


def split_text(text: str, limit: int) -> list[str]:
    """Split on sentence ends (incl. Hindi danda), packing up to `limit` chars."""
    sentences = re.split(r"(?<=[.!?।])\s+", text.strip())
    chunks, cur = [], ""
    for s in sentences:
        while len(s) > limit:  # pathological long sentence: hard split on words
            cut = s.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if cur:
                chunks.append(cur); cur = ""
            chunks.append(s[:cut].strip()); s = s[cut:].strip()
        if len(cur) + len(s) + 1 <= limit:
            cur = f"{cur} {s}".strip()
        else:
            if cur:
                chunks.append(cur)
            cur = s
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c]


def merge_wavs(parts: list[bytes]) -> bytes:
    if len(parts) == 1:
        return parts[0]
    out = io.BytesIO()
    with wave.open(out, "wb") as dst:
        for i, p in enumerate(parts):
            with wave.open(io.BytesIO(p)) as src:
                if i == 0:
                    dst.setparams(src.getparams())
                dst.writeframes(src.readframes(src.getnframes()))
    return out.getvalue()
