#!/usr/bin/env bash
# gitleaks 全历史扫描取证（TC-SYS-S012 / DEF-S5-10）。
# 用法（仓库根目录，Git Bash）：
#   GITLEAKS=<gitleaks.exe> BASE=<修复前的提交> bash docs/acceptance/test-round-20261221/gitleaks/run_gitleaks_check.sh
# 工具：官方 release 的单文件二进制（v8.30.1 windows x64），下载后 SHA256 与 release 的 checksums 文件比对一致；
#      放在仓库外，不安装进系统。BASE 用于取修复前的 .gitleaks.toml 做对照。
# 每一步输出 `[GITLEAKS] <项> exit=<n>`；阳性对照 = 一段含假 AWS 密钥样式（官方文档示例值）的 diff。
set -u
G="${GITLEAKS:?need GITLEAKS=<gitleaks.exe>}"
BASE="${BASE:?need BASE=<修复前的提交>}"
ROOT="$(git rev-parse --show-toplevel)"
OUT="$ROOT/docs/acceptance/test-round-20261221/gitleaks"
TMP="${TMPDIR_GITLEAKS:-$ROOT/scripts/runs/gitleaks_tmp}"     # 系统临时目录对本机子进程不可写（DEF-S5-4）
mkdir -p "$OUT" "$TMP"
cd "$ROOT" || exit 2
LOG="$OUT/gitleaks.log"
R="--redact --no-color --no-banner"

say() { echo "[GITLEAKS] $*"; }

{
  say "gitleaks version: $("$G" version)"
  say "HEAD $(git rev-parse --short HEAD) · 全部引用上的提交数 $(git rev-list --all --count) · $(date '+%Y-%m-%d %H:%M:%S')"

  # ---- 阳性对照：同一段假密钥 diff，三份配置各扫一次 ----
  # 假 key 在运行时由两段拼接（不写成完整字面量），否则本脚本自己会被密钥扫描拦下
  printf 'diff --git a/fake.txt b/fake.txt\n+aws_access_key_id = %s\n' 'AKIA''ABCDEFGHIJKLMNOP' > "$TMP/positive_control.txt"
  "$G" stdin $R --verbose < "$TMP/positive_control.txt" > "$OUT/control_default_rules.log" 2>&1
  say "阳性对照·内置默认规则 exit=$?（期望 1 = 检出）"

  git show "$BASE:.gitleaks.toml" > "$OUT/gitleaks.toml.before-fix"
  "$G" stdin --config "$OUT/gitleaks.toml.before-fix" $R --verbose < "$TMP/positive_control.txt" > "$OUT/control_before_fix.log" 2>&1
  say "阳性对照·修复前的仓库配置（$BASE） exit=$?（期望 1；实际 0 = 零规则，扫描空转）"

  "$G" stdin --config .gitleaks.toml $R --verbose < "$TMP/positive_control.txt" > "$OUT/control_repo_config.log" 2>&1
  say "阳性对照·修复后的仓库配置 exit=$?（期望 1）"

  # ---- 全历史：detect（与 gitleaks 默认 git log 参数一致，另加 --no-textconv 避开本机 sh 子进程限制）----
  TEMP="$TMP" TMP="$TMP" TMPDIR="$TMP" "$G" detect --source . --config .gitleaks.toml \
    --log-opts="--full-history --all --diff-filter=tuxdb --no-textconv" \
    $R --report-format json --report-path "$OUT/gitleaks_report.json" --verbose > "$OUT/detect_full_history.log" 2>&1
  say "detect 全历史（修复后的配置） exit=$?（期望 0 = 零泄漏）"
  sed 's/\x1b\[[0-9;]*m//g' "$OUT/detect_full_history.log" | grep -a "commits scanned\|leaks found\|no leaks" | sed 's/^/[GITLEAKS] detect: /'

  # ---- 全历史：patch 流整段过 stdin（不套路径豁免、连删除行也扫，比 detect 更严）----
  git log -p -U0 --full-history --all > "$TMP/full_history.patch" 2>/dev/null
  say "patch 流：$(wc -c < "$TMP/full_history.patch") 字节 · $(grep -c '^commit ' "$TMP/full_history.patch") 个提交"
  "$G" stdin --config .gitleaks.toml $R --report-format json --report-path "$OUT/gitleaks_stdin_report.json" \
    --verbose < "$TMP/full_history.patch" > "$OUT/stdin_full_history.log" 2>&1
  say "stdin 全历史 patch 流 exit=$?（期望 0）"
  rm -f "$TMP/full_history.patch" "$TMP/positive_control.txt"

  # ---- 真实凭据值核对（与本工具规则无关）：.env 里的值在全历史与入库文件里逐个做固定串匹配 ----
  git log -p -U0 --full-history --all > "$TMP/full_history.patch" 2>/dev/null
  env -u PYTHONHOME -u PYTHONPATH PYTHONUTF8=1 api/.venv/Scripts/python.exe "$OUT/check_real_secrets.py" --env .env --patch "$TMP/full_history.patch" > "$OUT/check_real_secrets.log" 2>&1
  say "真实凭据值核对 exit=$?（期望 0 = 0 命中）"
  rm -f "$TMP/full_history.patch"
} 2>&1 | tee "$LOG"
