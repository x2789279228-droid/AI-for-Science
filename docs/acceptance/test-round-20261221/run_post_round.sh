#!/usr/bin/env bash
# 轮次后专项补做（串行）：长文档题库 → 干净种子的记忆消融 → copilot 真模型 → 检索微基准 → 嵌入吞吐。
# 用法（仓库根目录，Git Bash；约 20 分钟）：
#   bash docs/acceptance/test-round-20261221/run_post_round.sh
# 每步的完整 stdout 落在 docs/acceptance/test-round-20261221/<项>/<项>.stdout.log；
# 大体积中间产物（隔离库副本、临时目录）落在被忽略的 scripts/runs/post-round-20261221/。
# 需要库的脚本一律指向隔离副本（data-real 的拷贝），不碰 dev 栈正在用的 data/。
set -u
ROOT="$(git -C "$(dirname "$0")/../.." rev-parse --show-toplevel)"
ACC="$ROOT/docs/acceptance/test-round-20261221"
RUN="$ROOT/scripts/runs/post-round-20261221"
ISO="$RUN/_isolated"          # data-real 的隔离副本（SQLite 备份接口 + docir/uploads/tool_cache 整目录）
cd "$ROOT/api" || exit 2
mkdir -p "$RUN/tmp"

# 隔离副本：与 eval_gold._setup_isolation 同口径
if [ ! -f "$ISO/scholar.db" ]; then
  mkdir -p "$ISO"
  .venv/Scripts/python.exe - "$ROOT/data-real" "$ISO" <<'PY'
import shutil, sqlite3, sys
from pathlib import Path
src, iso = Path(sys.argv[1]), Path(sys.argv[2])
s = sqlite3.connect(f"file:{(src / 'scholar.db').as_posix()}?mode=ro", uri=True)
d = sqlite3.connect(iso / "scholar.db")
s.backup(d)
s.close()
d.close()
for sub in ("docir", "uploads", "tool_cache", "figures"):
    if (src / sub).is_dir():
        shutil.copytree(src / sub, iso / sub, dirs_exist_ok=True)
print("isolated copy ready:", iso)
PY
fi

step() {   # step <名称> <日志文件> <命令...>
  local name="$1" logf="$2" t0
  shift 2
  t0=$(date +%s)
  { echo "\$ $*"; echo "\$ cwd=$(pwd) · HEAD $(git rev-parse --short HEAD) · start $(date '+%Y-%m-%d %H:%M:%S')"; "$@" 2>&1
    echo "exit=$? · end $(date '+%Y-%m-%d %H:%M:%S') · $(( $(date +%s) - t0 ))s"; } >> "$logf" 2>&1
  echo "[STEP] $name $(tail -n 1 "$logf" | sed -n 's/^\(exit=[0-9]*\).*/\1/p')"
}
py() { env -u PYTHONHOME -u PYTHONPATH PYTHONUTF8=1 "$@"; }

echo "== post-round steps · HEAD $(git rev-parse --short HEAD) · $(date '+%Y-%m-%d %H:%M:%S')"
mkdir -p "$ACC/eval-longdoc" "$ACC/eval-memory-clean" "$ACC/copilot-live" "$ACC/bench-retrieval" "$ACC/embed-throughput"

# 1) 长文档题库 10 题（检索档；引文逐字 = 严格口径 strict_recall_at5）
step longdoc "$ACC/eval-longdoc/eval_longdoc.stdout.log" \
  py .venv/Scripts/python.exe scripts/eval_gold.py --profile fast \
  --goldset-core scripts/goldset_longdoc.json --out "$RUN/eval-longdoc"
cp -p "$RUN/eval-longdoc/eval_gold.json" "$ACC/eval-longdoc/eval_gold.json" 2>/dev/null

# 2) 记忆消融（r7 口径回归）：先用固定种子重新生成一份干净的种子库，再评测
step seed-clean "$ACC/eval-memory-clean/seed_memory.stdout.log" \
  py .venv/Scripts/python.exe scripts/seed_memory_demo.py --data-dir "$RUN/seed_mem_clean" --out "$RUN/seed_gold_clean"
step memory-clean "$ACC/eval-memory-clean/eval_memory.stdout.log" \
  py .venv/Scripts/python.exe scripts/eval_memory.py --data-dir "$RUN/seed_mem_clean" \
  --gold "$RUN/seed_gold_clean/seed_gold.json" --out "$RUN/eval-memory-clean"
for f in eval_memory.json eval_report.md; do cp -p "$RUN/eval-memory-clean/$f" "$ACC/eval-memory-clean/$f" 2>/dev/null; done
cp -p "$RUN/seed_gold_clean/seed_gold.json" "$ACC/eval-memory-clean/seed_gold.json" 2>/dev/null

# 3) copilot 真模型验收（写作框架全链路；隔离副本）
step copilot-live "$ACC/copilot-live/copilot_live.stdout.log" \
  py SCHOLAR_DATA_DIR="$ISO" .venv/Scripts/python.exe scripts/copilot_live.py --out "$ACC/copilot-live"

# 4) 检索层微基准（50 轮 × 5 相位；隔离副本）
step bench-retrieval "$ACC/bench-retrieval/bench_retrieval.stdout.log" \
  py SCHOLAR_DATA_DIR="$ISO" .venv/Scripts/python.exe scripts/bench_retrieval.py \
  --out "$ACC/bench-retrieval/bench_retrieval.json"

# 5) 嵌入吞吐（真实 DocIR 只读；临时目录重定向，避开系统临时目录）
step embed-throughput "$ACC/embed-throughput/embed_throughput.stdout.log" \
  py TEMP="$RUN/tmp" TMP="$RUN/tmp" TMPDIR="$RUN/tmp" .venv/Scripts/python.exe scripts/measure_embed_throughput.py \
  --paper p_1264458b503d --from-page 120 --max-batches 60 --out "$ACC/embed-throughput/embed_throughput.json"

echo "== done $(date '+%Y-%m-%d %H:%M:%S')"
