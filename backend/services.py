"""Process-wide model services. Models are loaded once and shared by all sessions.

All MLX work (Whisper + local LLM) runs on one dedicated thread: Metal command queues are
not safe to drive from several Python threads at once, and serialising also bounds peak
unified memory. TTS (PyTorch / system speech) has its own thread.
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from backend.config.settings import Settings
from backend.llm.providers import make_llm
from backend.speech_recognition.asr import make_asr
from backend.speech_synthesis.tts import make_tts

log = logging.getLogger("adh.services")


class Services:
    def __init__(self, s: Settings) -> None:
        self.s = s
        self.mlx_exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx")
        self.tts_exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")
        self.asr = make_asr(s)
        self.llm = make_llm(s, self.mlx_exec)
        self.tts = make_tts(s.tts_provider, s.kokoro_device)
        self.vision = None  # Phase 4
        self.load_times: dict[str, float] = {}

    async def run_mlx(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.mlx_exec, fn, *args)

    async def run_tts(self, fn):
        return await asyncio.get_running_loop().run_in_executor(self.tts_exec, fn)

    def warmup(self) -> None:
        t = time.perf_counter()
        if hasattr(self.asr, "warmup"):
            self.mlx_exec.submit(self.asr.warmup).result()
        self.load_times["asr_s"] = round(time.perf_counter() - t, 2)
        t = time.perf_counter()
        if hasattr(self.llm, "warmup"):
            self.mlx_exec.submit(self.llm.warmup).result()
        self.load_times["llm_s"] = round(time.perf_counter() - t, 2)
        t = time.perf_counter()
        self.tts_exec.submit(self.tts.warmup).result()
        self.load_times["tts_s"] = round(time.perf_counter() - t, 2)
        log.info("warmup done %s", self.load_times)

    def describe(self) -> dict:
        return {
            "asr": {"provider": self.asr.name, "model": getattr(self.asr, "model", None)},
            "llm": {"provider": self.llm.name, "model": self.llm.model, "local": self.llm.local},
            "tts": self.tts.name, "language": "en",
            "vision": None,
            "load_times": self.load_times,
        }
