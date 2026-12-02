"""Speech synthesis. English only (project decision).

Default: Kokoro-82M (Apache-2.0), American English voices, runs locally on CPU at ~0.08x
real time on an M5 Pro. The provider interface stays so another English TTS (e.g. a cloud
voice) can be swapped in without touching the Unreal client.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Iterator, Protocol

import numpy as np


@dataclass
class TTSChunk:
    audio: np.ndarray  # float32 mono
    sample_rate: int
    text: str
    phonemes: str | None = None  # IPA when the engine exposes it (drives lip-sync)
    segments: list | None = None  # exact (start_s, end_s, phoneme) timing when the engine predicts durations


class TTSProvider(Protocol):
    name: str

    def synthesize(self, text: str, voice: str | None = None, gender: str = "male") -> Iterator[TTSChunk]: ...


KOKORO_VOICES = {"female": "af_heart", "male": "am_michael"}


class KokoroTTS:
    name = "kokoro"

    def __init__(self, device: str = "cpu") -> None:
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        self.device = device
        self._pipe = None
        self._lock = threading.Lock()

    def _pipeline(self):
        from kokoro import KModel, KPipeline
        with self._lock:
            if self._pipe is None:
                model = KModel(repo_id="hexgrad/Kokoro-82M").to(self.device).eval()
                self._pipe = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M", model=model)
            return self._pipe

    def warmup(self) -> None:
        for _ in self.synthesize("Hello."):
            pass

    def synthesize(self, text: str, voice: str | None = None, gender: str = "male") -> Iterator[TTSChunk]:
        from backend.facial_animation.visemes import segments_from_durations
        pipe = self._pipeline()
        with self._lock:
            results = list(pipe(text, voice=voice or KOKORO_VOICES.get(gender, KOKORO_VOICES["male"]), speed=1.0))
        for r in results:
            if r.audio is None:
                continue
            segs = None
            if r.pred_dur is not None and r.phonemes:
                segs = segments_from_durations(r.phonemes, r.pred_dur, pipe.model.vocab)
            yield TTSChunk(audio=r.audio.detach().cpu().numpy().astype(np.float32), sample_rate=24000,
                           text=r.graphemes, phonemes=r.phonemes, segments=segs)


def make_tts(provider: str = "kokoro", device: str = "cpu") -> TTSProvider:
    if provider == "kokoro":
        return KokoroTTS(device)
    raise ValueError(f"unknown TTS provider {provider!r}")
