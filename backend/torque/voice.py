"""
Server-side speech-to-text with faster-whisper (optional: pip install -r requirements-voice.txt).

Browsers with built-in speech recognition (Chrome, Edge) don't need this. Firefox and many iPhones send a
recording here instead. The model is loaded once, on first use, and never on the event loop.
"""
from __future__ import annotations

import importlib.util
import os
import tempfile
import threading

from .settings import MAX_AUDIO_BYTES

_model = None
_model_lock = threading.Lock()
SUFFIX = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/mpeg": ".mp3",
          "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/aac": ".aac"}


class VoiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _load_model():
    from faster_whisper import WhisperModel
    # CPU unless asked: a GPU without the CUDA libraries makes every transcription fail
    return WhisperModel(os.getenv("WHISPER_MODEL", "base"), device=os.getenv("WHISPER_DEVICE", "cpu"), compute_type="int8")


def model():
    """The Whisper model, loaded once per process (several requests may arrive together)."""
    global _model
    with _model_lock:
        if _model is None:
            _model = _load_model()
        return _model


def check_upload(content_type: str | None, size: int):
    kind = (content_type or "").split(";")[0].strip().lower()
    if not kind.startswith("audio/"):
        raise VoiceError(415, "Please send an audio recording.")
    if size > MAX_AUDIO_BYTES:
        raise VoiceError(413, "Recording too long (10 MB at most).")
    if not available():
        raise VoiceError(501, "Server-side Whisper isn't installed (pip install -r requirements-voice.txt). "
                              "Type the message instead.")


def transcribe(data: bytes, content_type: str | None, language: str | None = None) -> str:
    """Blocking: call it from a worker thread. language: "hi" or "en" (a hint; anything else = detect)."""
    kind = (content_type or "").split(";")[0].strip().lower()
    with tempfile.NamedTemporaryFile(suffix=SUFFIX.get(kind, ".audio"), delete=False) as f:
        f.write(data)
    try:
        segments, _ = model().transcribe(f.name, language=language if language in ("hi", "en") else None,
                                         vad_filter=True)
        return " ".join(s.text for s in segments).strip()
    finally:
        os.unlink(f.name)
