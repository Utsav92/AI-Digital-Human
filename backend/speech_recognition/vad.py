"""Silero VAD (ONNX) wrapped in an utterance segmenter.

Feed 16 kHz int16/float audio of any chunk size; the segmenter emits events:
  ("speech_start", t_s) when speech has lasted ``min_speech_ms``
  ("speech_end", t_s, utterance_audio) after ``min_silence_ms`` of silence
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np

SR = 16000
WIN = 512  # Silero needs exactly 512 samples per call at 16 kHz (32 ms)

_model = None
_model_lock = threading.Lock()


def _load_model():
    global _model
    with _model_lock:
        if _model is None:
            from silero_vad import load_silero_vad
            _model = load_silero_vad(onnx=True)
        return _model


class SileroVAD:
    """Stateful per-stream VAD. Not thread-safe; one instance per session."""

    def __init__(self) -> None:
        import copy
        # The ONNX wrapper keeps recurrent state on the object, so each session needs its own copy.
        self.model = copy.copy(_load_model())
        self.model.reset_states()

    def reset(self) -> None:
        self.model.reset_states()

    def prob(self, window_f32: np.ndarray) -> float:
        import torch
        return float(self.model(torch.from_numpy(window_f32), SR).item())


@dataclass
class UtteranceSegmenter:
    threshold: float = 0.5
    min_speech_ms: int = 200
    min_silence_ms: int = 550
    speech_pad_ms: int = 200
    max_utterance_s: float = 30.0
    vad: SileroVAD = field(default_factory=SileroVAD)

    def __post_init__(self) -> None:
        self._pending = np.zeros(0, np.float32)
        self._pre = np.zeros(0, np.float32)  # pre-roll kept while idle
        self._utt: list[np.ndarray] = []
        self.in_speech = False  # confirmed speech
        self._speech_run = 0  # consecutive speech windows
        self._silence_run = 0
        self.samples_seen = 0
        self.last_prob = 0.0

    @property
    def current_utterance(self) -> np.ndarray:
        return np.concatenate(self._utt) if self._utt else np.zeros(0, np.float32)

    def reset(self) -> None:
        self.vad.reset()
        self.__post_init__()

    def feed(self, audio: np.ndarray) -> list[tuple]:
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        self._pending = np.concatenate([self._pending, audio.astype(np.float32)])
        events: list[tuple] = []
        win_ms = WIN * 1000 / SR
        pad = int(self.speech_pad_ms * SR / 1000)
        while self._pending.size >= WIN:
            w, self._pending = self._pending[:WIN], self._pending[WIN:]
            self.samples_seen += WIN
            p = self.vad.prob(w)
            self.last_prob = p
            t = self.samples_seen / SR
            is_speech = p >= self.threshold
            # hysteresis: once in speech, require a lower prob to count as silence
            is_silence = p < max(self.threshold - 0.15, 0.05)
            if not self.in_speech:
                self._pre = np.concatenate([self._pre, w])[-(pad + WIN * 16):]
                if is_speech:
                    self._speech_run += 1
                    if self._speech_run * win_ms >= self.min_speech_ms:
                        self.in_speech = True
                        self._silence_run = 0
                        self._utt = [self._pre.copy()]
                        self._pre = np.zeros(0, np.float32)
                        events.append(("speech_start", t))
                else:
                    self._speech_run = 0
            else:
                self._utt.append(w)
                self._silence_run = self._silence_run + 1 if is_silence else 0
                dur = sum(x.size for x in self._utt) / SR
                if self._silence_run * win_ms >= self.min_silence_ms or dur >= self.max_utterance_s:
                    utt = self.current_utterance
                    # trim most of the trailing silence, keep speech_pad
                    trim = max(0, int(self._silence_run * WIN) - pad)
                    if trim:
                        utt = utt[:-trim]
                    events.append(("speech_end", t, utt))
                    self.in_speech = False
                    self._speech_run = 0
                    self._silence_run = 0
                    self._utt = []
        return events
