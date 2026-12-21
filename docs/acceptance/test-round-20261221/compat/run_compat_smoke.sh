#!/usr/bin/env bash
# 兼容矩阵冒烟（TC-SYS-C003 Firefox / C004 WebKit / C006 平板视口 768×1024）。
# 三组串行，每组跑同一子集：0-preflight + theme + supplement + acceptance（34 条，除 pages.spec 的页面巡检）。
# 各组日志落 docs/acceptance/test-round-20261221/compat/<组>/；临时 config 在跑完后归档同目录。
set -u
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT/web" || exit 2
T="$ROOT/scripts/runs/compat_tmp"
mkdir -p "$T"
SPECS=(e2e/0-preflight.spec.ts e2e/theme.spec.ts e2e/supplement.spec.ts e2e/acceptance.spec.ts)

run_group() {  # run_group <目录名> <config> <额外参数...>
  local dir="$1" cfg="$2"; shift 2
  mkdir -p "$ROOT/docs/acceptance/test-round-20261221/compat/$dir"
  cp -p "$cfg" "$ROOT/docs/acceptance/test-round-20261221/compat/$dir/"
  echo "\$ TEMP/TMP/TMPDIR 重定向 · E2E_STRICT=1 · config=$(basename "$cfg") $* · specs: ${SPECS[*]}"
  echo "\$ HEAD $(git -C "$ROOT" rev-parse --short HEAD) · $(date '+%Y-%m-%d %H:%M:%S')"
  TEMP="$T" TMP="$T" TMPDIR="$T" E2E_STRICT=1 \
    node node_modules/@playwright/test/cli.js test --config "$cfg" --reporter=list "$@" "${SPECS[@]}" 2>&1
  echo "exit=$? · end $(date '+%Y-%m-%d %H:%M:%S')"
}

{
  echo "== 兼容矩阵冒烟 · $(date '+%Y-%m-%d %H:%M:%S') · 子集 = preflight(1) + theme(6) + supplement(7) + acceptance(20) = 34 条"
  run_group firefox playwright.ffwebkit.config.ts --project=firefox-smoke
  run_group webkit playwright.ffwebkit.config.ts --project=webkit-smoke
  run_group tablet playwright.tablet.config.ts
} > "$ROOT/docs/acceptance/test-round-20261221/compat/compat_smoke_20261221.log" 2>&1
echo "driver exit=$?" >> "$ROOT/docs/acceptance/test-round-20261221/compat/compat_smoke_20261221.log"
