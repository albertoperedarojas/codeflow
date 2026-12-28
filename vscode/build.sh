#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -sm)" != "Darwin arm64" ]]; then
  echo 'This build targets Apple silicon Macs.' >&2
  exit 1
fi
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
out="$PWD/vscode/code-flow-local-darwin-arm64.vsix"
if [[ -n "${MARKETPLACE_PUBLISHER:-}" ]]; then
  if [[ ! "$MARKETPLACE_PUBLISHER" =~ ^[a-zA-Z0-9][a-zA-Z0-9-]*$ ]]; then
    echo 'Invalid Marketplace publisher ID.' >&2
    exit 1
  fi
  out="$PWD/vscode/wonderland-codeflow-3d-darwin-arm64.vsix"
fi
mkdir -p "$stage/package/bin"
cp vscode/{package.json,extension.js,README.md,logo-v2.png} flow-visualizer.html LICENSE "$stage/package/"
if [[ -n "${MARKETPLACE_PUBLISHER:-}" ]]; then
  python3 - "$stage/package/package.json" "$MARKETPLACE_PUBLISHER" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
manifest = json.loads(path.read_text())
manifest.update(name="wonderland-codeflow-3d", displayName="CodeFlow 3D", publisher=sys.argv[2])
manifest.pop("private", None)
manifest.update(license="MIT", repository={"type": "git", "url": "https://github.com/albertoperedarojas/codeflow.git"})
manifest["files"].append("LICENSE")
path.write_text(json.dumps(manifest, indent=2) + "\n")
PY
fi
cp -R visualizer "$stage/package/visualizer"
uv run --no-project --python 3.13 --with pyinstaller==6.22.3 pyinstaller \
  --onefile --name code-flow-scanner --workpath "$stage/work" \
  --specpath "$stage" --distpath "$stage/package/bin" scan.py
dotnet build csharp/CodeFlow.csproj -c Release --nologo
mkdir -p "$stage/package/bin/csharp"
cp csharp/bin/Release/net10.0/{*.dll,*.deps.json,*.runtimeconfig.json} "$stage/package/bin/csharp/"
cd "$stage/package"
npx --yes --package @vscode/vsce@3.6.2 vsce package --target darwin-arm64 \
  --no-dependencies --allow-missing-repository --out "$out"
