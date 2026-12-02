#!/usr/bin/env bash
# Run the Unreal avatar offscreen and Pixel Stream it to the backend, then open
#   http://127.0.0.1:8765/avatar
# The backend (python -m backend.main) must already be running: it hosts the signalling relay.
set -euo pipefail
UE=${UE_ROOT:-$HOME/EUreal/UE_5.8}
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOSTPORT=${ADH_HOSTPORT:-127.0.0.1:8765}
RES_X=${RES_X:-1280}
RES_Y=${RES_Y:-720}
mkdir -p "$ROOT/logs"
exec "$UE/Engine/Binaries/Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor" \
  "$ROOT/UnrealProject/DigitalHuman.uproject" -game -RenderOffscreen \
  -ResX="$RES_X" -ResY="$RES_Y" -ForceRes -DHNoHud \
  -PixelStreamingConnectionURL="ws://$HOSTPORT/ps/streamer" -PixelStreamingID=vampire \
  -log "$@"
