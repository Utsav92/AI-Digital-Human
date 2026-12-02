"""Speech recognition providers.

``MLXWhisperASR`` runs Whisper locally on Apple Silicon (Metal) through mlx-whisper.
Partial transcripts are produced by re-decoding an overlapping window of the in-progress
utterance; the final transcript decodes the whole utterance once VAD reports its end.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from backend.config.settings import Settings

LANGUAGE = "en"  # project is English only; pinning skips Whisper's language detection


@dataclass
class Transcript:
    text: str
    language: str | None
    language_prob: float | None = None
    avg_logprob: float | None = None
    no_speech_prob: float | None = None


class ASRProvider(Protocol):
    name: str

    def transcribe(self, audio16k: np.ndarray, partial: bool = False) -> Transcript: ...


_HALLUCINATIONS = re.compile(
    r"^(thank you( for watching)?[.!]?|thanks for watching[.!]?|you|bye[.!]?|\.+|subtitles by.*|"
    r"please subscribe.*|字幕.*|ご視聴ありがとうございました.*)$", re.I)


def is_probable_hallucination(t: Transcript, audio_s: float) -> bool:
    """Whisper is known to emit stock phrases on noise/silence. Filter the obvious ones."""
    txt = t.text.strip()
    if not txt:
        return True
    if t.no_speech_prob is not None and t.no_speech_prob > 0.6 and (t.avg_logprob or 0) < -1.0:
        return True
    if audio_s < 1.5 and _HALLUCINATIONS.match(txt):
        return True
    return False


class MLXWhisperASR:
    name = "mlx_whisper"

    def __init__(self, model: str) -> None:
        import mlx_whisper  # noqa: F401  (import check)
        self.model = model
        self._warm = False

    def warmup(self) -> None:
        self.transcribe(np.zeros(16000, np.float32))
        self._warm = True

    def transcribe(self, audio16k: np.ndarray, partial: bool = False) -> Transcript:
        import mlx_whisper
        if audio16k.dtype == np.int16:
            audio16k = audio16k.astype(np.float32) / 32768.0
        res = mlx_whisper.transcribe(
            audio16k.astype(np.float32),
            path_or_hf_repo=self.model,
            language=LANGUAGE,
            temperature=0.0 if partial else (0.0, 0.2, 0.4),
            condition_on_previous_text=False,
            without_timestamps=True,
            verbose=None,
        )
        segs = res.get("segments") or []
        avg_lp = float(np.mean([s.get("avg_logprob", 0.0) for s in segs])) if segs else None
        nsp = float(np.max([s.get("no_speech_prob", 0.0) for s in segs])) if segs else None
        return Transcript(text=(res.get("text") or "").strip(), language=res.get("language"),
                          avg_logprob=avg_lp, no_speech_prob=nsp)


class OpenAIASR:
    """Cloud ASR. Only used when ADH_ALLOW_CLOUD_AUDIO=true because it uploads mic audio."""
    name = "openai"

    def __init__(self, model: str = "whisper-1") -> None:
        from openai import OpenAI
        self.client = OpenAI()
        self.model = model

    def transcribe(self, audio16k: np.ndarray, partial: bool = False) -> Transcript:
        import io
        import soundfile as sf
        buf = io.BytesIO()
        sf.write(buf, audio16k, 16000, format="WAV", subtype="PCM_16")
        buf.name = "audio.wav"
        buf.seek(0)
        r = self.client.audio.transcriptions.create(model=self.model, file=buf, language=LANGUAGE)
        return Transcript(text=r.text.strip(), language=LANGUAGE)


def make_asr(s: Settings) -> ASRProvider:
    if s.asr_provider == "mlx_whisper":
        return MLXWhisperASR(s.asr_model)
    if s.asr_provider == "openai":
        if not s.allow_cloud_audio:
            raise RuntimeError("ADH_ASR_PROVIDER=openai uploads microphone audio; set ADH_ALLOW_CLOUD_AUDIO=true to allow it")
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY is not set")
        return OpenAIASR()
    raise ValueError(f"unknown ASR provider {s.asr_provider!r}")
