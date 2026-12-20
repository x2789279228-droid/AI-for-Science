#!/usr/bin/env bash
# git 钩子验证（TC-SYS-D006）：直接调用 .git/hooks 下的钩子脚本——与真实 commit / push 时 git 调用的是同一份。
# 正例 + 两个负例（ruff 违规、密钥样式）+ pre-push 实跑；输出 `[HOOK] <项> exit=<n>` 行供证据层读取。
# 探针文件只进暂存区、不提交，跑完即清；结束前自检无残留。
# 用法（仓库根目录，Git Bash）：bash docs/acceptance/test-round-20261221/hooks/run_hooks_check.sh
set -u
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT" || exit 2
PRE_COMMIT="$ROOT/.git/hooks/pre-commit"
PRE_PUSH="$ROOT/.git/hooks/pre-push"

echo "git $(git --version | cut -d' ' -f3-) · HEAD $(git rev-parse --short HEAD) · $(date '+%Y-%m-%d %H:%M:%S')"
for h in pre-commit pre-push; do
  if [ ! -f "$ROOT/.git/hooks/$h" ]; then
    echo "[HOOK] $h 未安装（make hooks）"
    exit 2
  fi
  if cmp -s "$ROOT/scripts/hooks/$h" "$ROOT/.git/hooks/$h"; then
    echo "[HOOK] $h 已安装且与 scripts/hooks/$h 逐字节一致"
  else
    echo "[HOOK] $h 与 scripts/hooks/$h 不一致"
  fi
done

# 1) pre-commit 正例：暂存一个 ruff 干净的 api/ 下文件
P1=api/tests/_hook_probe_clean.py
printf 'def _probe() -> int:\n    return 1\n' > "$P1"
git add -- "$P1"
bash "$PRE_COMMIT" >/dev/null 2>&1
echo "[HOOK] pre-commit 正例 exit=$?"

# 2) pre-commit 负例·ruff：未使用的导入（F401）
printf 'import os\n' > "$P1"
git add -- "$P1"
OUT="$(bash "$PRE_COMMIT" 2>&1)"
echo "[HOOK] pre-commit 负例·ruff exit=$?"
echo "$OUT" | sed 's/^/    | /'
git rm --cached -q -- "$P1"
rm -f "$P1"

# 3) pre-commit 负例·密钥样式：AKIA + 16 位大写字母数字（钩子自带兜底正则）
# 假 key 在运行时由两段拼接（不写成完整字面量）：否则本脚本自己会被 pre-commit 的兜底正则拦下——
# 2026-12-21 提交证据时就真的被拦了一次，见 real_commit_blocked.log。
P2=hook_probe_secret.txt
printf 'aws_access_key_id = %s\n' 'AKIA''ABCDEFGHIJKLMNOP' > "$P2"
git add -- "$P2"
OUT="$(bash "$PRE_COMMIT" 2>&1)"
echo "[HOOK] pre-commit 负例·密钥样式 exit=$?"
echo "$OUT" | sed 's/^/    | /'
git rm --cached -q -- "$P2"
rm -f "$P2"

# 4) pre-push 实跑：ruff（app/ tests/）+ vitest run + tsc --noEmit
T0=$(date +%s)
OUT="$(bash "$PRE_PUSH" 2>&1)"
CODE=$?
echo "[HOOK] pre-push 实跑 exit=$CODE（耗时 $(( $(date +%s) - T0 ))s）"
echo "$OUT" | tail -n 20 | sed 's/^/    | /'

# 5) 自检：探针不得残留
if git status --porcelain | grep -q "hook_probe"; then
  echo "[HOOK] 探针残留：有（需清理）"
  exit 3
fi
echo "[HOOK] 探针残留：无"
