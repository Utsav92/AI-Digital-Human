#!/usr/bin/env bash
# Build the Unreal editor target (default) or the game target with UE 5.8 on macOS.
#   scripts/ue_build.sh                 # DigitalHumanEditor
#   scripts/ue_build.sh DigitalHuman    # game
# Close any running editor for this project first (UBT refuses to relink a loaded module).
set -euo pipefail
UE=${UE_ROOT:-$HOME/EUreal/UE_5.8}
PROJ="$(cd "$(dirname "$0")/../UnrealProject" && pwd)/DigitalHuman.uproject"
TARGET=${1:-DigitalHumanEditor}
"$UE/Engine/Build/BatchFiles/Mac/Build.sh" "$TARGET" Mac Development -Project="$PROJ" -NoHotReload -WaitMutex
