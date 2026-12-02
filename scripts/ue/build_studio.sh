#!/usr/bin/env bash
# Rebuild /Game/Environments/L_Studio from scripts/ue/build_studio.py (generated content only).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
UE=${UE_ROOT:-$HOME/EUreal/UE_5.8}
rm -f "$ROOT/UnrealProject/Content/Environments/L_Studio.umap"
"$UE/Engine/Binaries/Mac/UnrealEditor-Cmd" "$ROOT/UnrealProject/DigitalHuman.uproject" -run=pythonscript \
  -script="$ROOT/scripts/ue/build_studio.py" -unattended -nosplash -abslog="$ROOT/logs/ue_studio.log" > /dev/null 2>&1 || true
grep -E "DH_STUDIO|LogPython: Error" "$ROOT/logs/ue_studio.log" | grep -v LogInit | sed 's/^.*\]\[ *[0-9]*\]//'
