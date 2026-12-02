# AI Digital Human

A real-time talking avatar: a MetaHuman in Unreal Engine 5.8 that listens, thinks and answers out
loud with lip-sync, driven by a local Python voice pipeline. It runs on a Mac (Apple Silicon) and
can be watched and talked to in a web browser through Pixel Streaming.

![The vampire avatar in the browser](docs/media/browser_avatar_speaking_1.png)

English only.

## How it works

```
mic (browser or Unreal) ──► Silero VAD ──► Whisper ASR ──► LLM ──► Kokoro TTS ──► audio + ARKit face curves
                                                                                  │
                         browser /avatar ◄── Pixel Streaming (WebRTC) ◄── Unreal 5.8 MetaHuman (Live Link face)
```

- **Backend** (`backend/`, FastAPI on `127.0.0.1:8765`)
  - Speech detection: Silero VAD.
  - Speech recognition: mlx-whisper `large-v3-turbo`.
  - Language model: local `Qwen3-4B-Instruct` via mlx-lm by default; Anthropic or OpenAI-compatible providers are optional.
  - Voice: Kokoro-82M (male voice "Michael" by default).
  - Barge-in, session resume and a latency-metrics endpoint.
  - JSON + binary WebSocket protocol (`backend/websocket/protocol.py`).
- **Lip-sync** (`backend/facial_animation/visemes.py`)
  - Uses Kokoro's predicted duration for each phoneme as exact timing.
  - Shapes blend into each other the way they do in real speech (dominance-based coarticulation), and bilabials always seal the lips.
  - Output: ARKit blendshape curves at 60 fps.
- **Unreal project** (`UnrealProject/`), C++ modules:
  - WebSocket client;
  - mic capture;
  - speech player that keeps the face on the audio clock;
  - face animator that publishes a Live Link subject;
  - gestures;
  - an avatar controller that only runs allow-listed commands;
  - a viewer pawn and HUD.
- **Browser view** (`/avatar`)
  - Unreal streams its picture and voice with Pixel Streaming 2 through a small signalling relay inside the backend (`backend/streaming/signalling.py`).
  - The page's microphone and text box join the avatar's conversation (`backend/websocket/bridge.py`).

## Measured results

Measured on this machine; scripts and raw output are in `evaluation/`.

| What | Result |
|---|---|
| End of speech → first avatar audio | p50 1106 ms, p95 1244 ms |
| TTS first audio | p50 638 ms (misses the 500 ms goal) |
| Interrupt (barge-in) | ~200 ms |
| Unreal self-test, Metal, 1280×720 | 36–38 fps average |
| Lips sealed on p/b/m (old → new lip-sync) | 35% → 100% |
| Jaw timing vs sound (old → new) | 30 ms late → 3 ms |
| Mouth vs sound in recorded stream videos | mouth 0–67 ms ahead of the sound |

## Running it

Requirements: macOS on Apple Silicon, Python 3.12, Unreal Engine 5.8, ffmpeg (for demo videos).

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
scripts/download_models.sh                         # VAD / ASR / LLM / TTS weights
.venv/bin/python -m backend.main                   # backend + web pages on :8765
```

The avatar asset is **not included**: it is a licensed Fab MetaHuman. Install your own
`.mhpkg` with `scripts/ue/install_metahuman.sh <file.mhpkg>`, then build the studio level with
`scripts/ue/build_studio.sh` and the C++ code with `scripts/ue_build.sh`.

```bash
scripts/run_avatar_stream.sh                       # Unreal off-screen, Pixel Streaming to the backend
open http://127.0.0.1:8765/avatar                  # watch and talk to the avatar
RES_X=1080 RES_Y=1920 scripts/run_avatar_stream.sh # portrait (9:16)
```

Demo videos (recorded straight from the stream, with captions):

```bash
.venv/bin/python scripts/make_demo_video.py --questions scripts/demo_questions_ai_future.json \
    --persona vampire --out docs/media/demo.mp4 [--size 1080x1920]
```

Tests: `.venv/bin/python -m pytest -q tests/test_units.py` (the model tests need the downloaded weights:
`-m models`).

## Notes and limits

- The local 4B model can state wrong facts; answers in demo videos are its own opinions.
- The body has no idle animation yet.
- Clients other than this computer (non-loopback) need `ADH_AUTH_TOKEN`, and should go through TLS.
- MetaHuman, Unreal Engine and Pixel Streaming are Epic Games technology, used under their licenses.
