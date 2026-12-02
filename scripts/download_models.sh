#!/usr/bin/env bash
# Downloads the default local model set into the Hugging Face cache (~/.cache/huggingface).
# Sizes are approximate. Override with env vars to pick other repos.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
ASR=${ADH_ASR_MODEL:-mlx-community/whisper-large-v3-turbo}        # ~1.6 GB, MIT
LLM=${ADH_LLM_MODEL:-mlx-community/Qwen3-4B-Instruct-2507-4bit}  # ~2.3 GB, Apache-2.0
TTS=${ADH_TTS_MODEL:-hexgrad/Kokoro-82M}                          # ~0.35 GB, Apache-2.0
for repo in "$ASR" "$LLM" "$TTS"; do
  echo "==> $repo"
  $PY -c "from huggingface_hub import snapshot_download as s; print(s('$repo'))"
done
