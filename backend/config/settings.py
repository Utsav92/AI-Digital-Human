"""Runtime configuration. Every provider is chosen by environment variable so models can be
swapped without touching the Unreal client (see .env.example)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ADH_", env_file=ROOT / ".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8765
    # Required for any non-loopback connection. Loopback clients may connect without it.
    auth_token: str = ""

    # --- speech recognition ---
    asr_provider: str = "mlx_whisper"  # mlx_whisper | openai
    asr_model: str = "mlx-community/whisper-large-v3-turbo"
    asr_partial_interval_ms: int = 600  # how often partial transcripts are re-decoded
    asr_partial_window_s: float = 8.0  # overlapping window re-decoded for partials

    # --- VAD / turn taking ---
    vad_threshold: float = 0.5
    vad_min_silence_ms: int = 550  # end-of-utterance silence
    vad_min_speech_ms: int = 200
    vad_speech_pad_ms: int = 200
    barge_in_min_speech_ms: int = 250  # user speech needed to interrupt the avatar

    # --- LLM ---
    llm_provider: str = "mlx"  # mlx | anthropic | openai | openai_compat
    llm_model: str = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
    llm_base_url: str = ""  # for openai_compat (llama.cpp server, vLLM, Ollama, Gemini OpenAI endpoint)
    llm_api_key_env: str = ""  # name of the env var that holds the key for openai_compat
    llm_max_tokens: int = 400
    llm_temperature: float = 0.7
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "low"  # conversational latency matters more than depth here
    openai_model: str = "gpt-5-mini"

    # --- TTS ---
    tts_provider: str = "kokoro"
    kokoro_device: str = "cpu"  # cpu | mps

    # --- persona --- (English only: ASR is pinned to English, TTS voices are English)
    default_persona: str = "assistant"
    default_voice_gender: str = "male"  # Kokoro am_michael; "female" = af_heart

    # --- privacy ---
    allow_cloud_audio: bool = False  # never send mic audio to a cloud provider unless true
    allow_cloud_vision: bool = False
    data_dir: Path = ROOT / "data"

    # --- transport ---
    max_inbound_queue: int = 256
    heartbeat_interval_s: float = 5.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
