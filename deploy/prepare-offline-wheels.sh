#!/usr/bin/env bash
# 生成 API 离线构建物料：api/requirements-prod.txt + api/wheelhouse/ + api/wheelhouse.sha256
# 依赖：uv（可用 UV_BIN 指定）、带 packaging 与 pip 的 Python（默认自动找 api/.venv 或 PATH）。
# 用法：bash deploy/prepare-offline-wheels.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API="$ROOT/api"

UV_BIN="${UV_BIN:-$(command -v uv || true)}"
if [ -z "$UV_BIN" ]; then
  for c in \
    "$API/.venv/bin/uv" \
    "$API/.venv/Scripts/uv.exe" \
    "$HOME/.local/bin/uv" \
    "$HOME/.cargo/bin/uv" \
    "$HOME/AppData/Local/hermes/bin/uv.exe" \
    "/c/Users/${USER:-Admin}/AppData/Local/hermes/bin/uv.exe"; do
    if [ -x "$c" ]; then UV_BIN="$c"; break; fi
  done
fi
if [ -z "$UV_BIN" ]; then
  echo "ERROR: 找不到 uv；请安装 uv 或设置 UV_BIN=/path/to/uv" >&2
  exit 1
fi

PY=""
for c in \
  "${PYTHON_BIN:-}" \
  "$API/.venv/bin/python" \
  "$API/.venv/Scripts/python.exe" \
  "$(command -v python3 2>/dev/null || true)" \
  "$(command -v python 2>/dev/null || true)"; do
  if [ -n "$c" ] && [ -x "$c" ] && "$c" -c 'import packaging, pip' >/dev/null 2>&1; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "ERROR: 找不到同时带 packaging 与 pip 的 Python；可设置 PYTHON_BIN 或先 uv sync" >&2
  exit 1
fi

TMP_EXPORT="$(mktemp "${TMPDIR:-/tmp}/scholar-requirements-export.XXXXXX.txt")"
trap 'rm -f "$TMP_EXPORT"' EXIT

cd "$API"
"$UV_BIN" export --frozen --no-dev --extra sandbox --no-emit-project \
  --no-hashes --no-header --no-annotate -o "$TMP_EXPORT"
"$PY" "$ROOT/deploy/filter_linux_requirements.py" "$TMP_EXPORT" "$API/requirements-prod.txt"
rm -rf "$API/wheelhouse"
mkdir -p "$API/wheelhouse"

"$PY" -m pip download -r "$API/requirements-prod.txt" -d "$API/wheelhouse" \
  --only-binary=:all: --no-deps \
  --platform manylinux_2_28_x86_64 \
  --platform manylinux_2_17_x86_64 \
  --platform manylinux2014_x86_64 \
  --platform manylinux_2_5_x86_64 \
  --platform linux_x86_64 \
  --python-version 312 --implementation cp --abi cp312

( cd "$API/wheelhouse" && sha256sum *.whl > ../wheelhouse.sha256 )
echo "offline wheels ready: $(ls "$API/wheelhouse"/*.whl | wc -l) files, $(du -sh "$API/wheelhouse" | cut -f1)"
