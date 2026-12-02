#!/usr/bin/env bash
# Install a Fab MetaHuman package (.mhpkg) into the project WITHOUT re-saving its assets.
#   scripts/ue/install_metahuman.sh ~/Downloads/vampire.mhpkg
# The .mhpkg is a zip whose assets reference /Game/CharacterAssemblies/<Name>/...; extracting
# them verbatim to that folder keeps every reference valid. (The engine's headless importer
# re-saves to remap paths, which stripped all material node graphs in a commandlet - see
# docs/STATUS.md.)
set -euo pipefail
PKG=${1:?usage: install_metahuman.sh <file.mhpkg>}
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
"$ROOT/.venv/bin/python" -I - "$PKG" "$ROOT/UnrealProject/Content" <<'PY'
import json, sys, zipfile, os, posixpath
z = zipfile.ZipFile(sys.argv[1]); content = sys.argv[2]
man = json.loads(z.read("Manifest.json"))
obj = man["assetData"]["objectPath"]            # /Game/CharacterAssemblies/<Name>/<Name>/BP_<Name>.BP_<Name>
root = posixpath.dirname(posixpath.dirname(obj))  # /Game/CharacterAssemblies/<Name>
dest = os.path.join(content, root[len("/Game/"):])
n = 0
for i in z.infolist():
    if ".." in i.filename.split("/") or i.filename.startswith("/"):
        raise SystemExit(f"unsafe path in package: {i.filename}")
    if i.filename.endswith((".uasset", ".ubulk", ".uexp", ".uptnl")):
        z.extract(i, dest); n += 1
print(f"installed {man['name']}: {n} files -> {dest}\nblueprint: {obj.split('.')[0]}")
PY
