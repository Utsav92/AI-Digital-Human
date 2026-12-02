"""Interchangeable streaming LLM providers.

All providers implement ``stream(messages, system, cancel) -> AsyncIterator[str]``.
``messages`` uses the common chat shape ``[{"role": "user"|"assistant", "content": str}]``.

Providers:
  mlx            local MLX model (Qwen / Llama / Mistral / Gemma MLX conversions), Apple Silicon
  anthropic      Claude via the official Anthropic SDK
  openai         OpenAI via the official OpenAI SDK
  openai_compat  any OpenAI-compatible server: llama.cpp server, vLLM, Ollama, LM Studio,
                 Gemini's OpenAI-compatible endpoint, Qwen/Mistral hosted APIs
"""
from __future__ import annotations

import asyncio
import os
import threading
from typing import AsyncIterator, Protocol

from backend.config.settings import Settings


class LLMProvider(Protocol):
    name: str
    model: str
    local: bool

    def stream(self, messages: list[dict], system: str, cancel: asyncio.Event) -> AsyncIterator[str]: ...


class MLXProvider:
    """Runs mlx-lm generation on one dedicated thread and bridges tokens to asyncio."""
    name = "mlx"
    local = True

    def __init__(self, model: str, max_tokens: int, temperature: float, executor) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.executor = executor  # single-thread executor shared by all MLX work
        self._lm = None
        self._tok = None

    def _load(self):
        if self._lm is None:
            from mlx_lm import load
            self._lm, self._tok = load(self.model)
        return self._lm, self._tok

    def warmup(self) -> None:
        """Load weights AND run one short generation: the first generate call compiles Metal
        kernels (~0.9 s measured), which would otherwise land on the user's first turn."""
        from mlx_lm import generate
        lm, tok = self._load()
        prompt = tok.apply_chat_template([{"role": "system", "content": "You are brief."},
                                          {"role": "user", "content": "Say hi."}],
                                         add_generation_prompt=True, tokenize=False)
        generate(lm, tok, prompt, max_tokens=4)

    async def stream(self, messages: list[dict], system: str, cancel: asyncio.Event) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        DONE = object()

        def run():
            try:
                from mlx_lm import stream_generate
                from mlx_lm.sample_utils import make_sampler
                lm, tok = self._load()
                chat = [{"role": "system", "content": system}] + messages
                prompt = tok.apply_chat_template(chat, add_generation_prompt=True, tokenize=False)
                sampler = make_sampler(temp=self.temperature, top_p=0.9)
                for r in stream_generate(lm, tok, prompt, max_tokens=self.max_tokens, sampler=sampler):
                    if stop.is_set():
                        break
                    if r.text:
                        loop.call_soon_threadsafe(q.put_nowait, r.text)
            except Exception as e:  # surfaced to the caller
                loop.call_soon_threadsafe(q.put_nowait, e)
            finally:
                loop.call_soon_threadsafe(q.put_nowait, DONE)

        fut = loop.run_in_executor(self.executor, run)
        try:
            while True:
                get = asyncio.ensure_future(q.get())
                cw = asyncio.ensure_future(cancel.wait())
                done, _ = await asyncio.wait({get, cw}, return_when=asyncio.FIRST_COMPLETED)
                if cw in done:
                    get.cancel()
                    break
                cw.cancel()
                item = get.result()
                if item is DONE:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            stop.set()
            # Don't block the event loop on the worker; it exits at the next token.
            fut.add_done_callback(lambda f: f.exception())


class AnthropicProvider:
    name = "anthropic"
    local = False

    def __init__(self, model: str, max_tokens: int, effort: str) -> None:
        import anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort

    async def stream(self, messages: list[dict], system: str, cancel: asyncio.Event) -> AsyncIterator[str]:
        # Claude Opus 5.5 always thinks adaptively; low effort keeps voice latency down.
        # Server-side fallbacks retry on another model if a safety classifier declines.
        async with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=messages,
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            async for text in stream.text_stream:
                if cancel.is_set():
                    break
                yield text
            if not cancel.is_set():
                final = await stream.get_final_message()
                if final.stop_reason == "refusal":
                    yield " I can't help with that one."


class OpenAICompatProvider:
    name = "openai_compat"
    local = False

    def __init__(self, model: str, max_tokens: int, temperature: float, base_url: str | None = None,
                 api_key: str | None = None, name: str = "openai_compat") -> None:
        from openai import AsyncOpenAI
        self.client = AsyncOpenAI(base_url=base_url or None, api_key=api_key or os.environ.get("OPENAI_API_KEY", "none"))
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.name = name
        self.local = bool(base_url and ("127.0.0.1" in base_url or "localhost" in base_url))

    async def stream(self, messages: list[dict], system: str, cancel: asyncio.Event) -> AsyncIterator[str]:
        resp = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}] + messages,
            max_completion_tokens=self.max_tokens,
            stream=True,
        )
        try:
            async for chunk in resp:
                if cancel.is_set():
                    break
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
        finally:
            await resp.close()


def make_llm(s: Settings, mlx_executor) -> LLMProvider:
    p = s.llm_provider
    if p == "mlx":
        return MLXProvider(s.llm_model, s.llm_max_tokens, s.llm_temperature, mlx_executor)
    if p == "anthropic":
        return AnthropicProvider(s.anthropic_model, s.llm_max_tokens, s.anthropic_effort)
    if p == "openai":
        return OpenAICompatProvider(s.openai_model, s.llm_max_tokens, s.llm_temperature, name="openai")
    if p == "openai_compat":
        if not s.llm_base_url:
            raise ValueError("ADH_LLM_BASE_URL is required for openai_compat")
        key = os.environ.get(s.llm_api_key_env) if s.llm_api_key_env else None
        return OpenAICompatProvider(s.llm_model, s.llm_max_tokens, s.llm_temperature, s.llm_base_url, key)
    raise ValueError(f"unknown LLM provider {p!r}")
