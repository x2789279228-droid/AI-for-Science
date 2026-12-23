#!/bin/bash
# 重排矩阵守卫链：串行、每步校验端点行、完成写标记
cd "D:/传智杯/_rr_trial"
P="D:/传智杯/scholar-agent/api/.venv/Scripts/python.exe"
run() {  # run <axis> <rr> <expect-model-substring>
  local out; out=$("$P" run_rr.py "$1" "$2" 2>&1)
  echo "$out" | grep -a "^\[rr" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-230
  if ! echo "$out" | grep -qa "model=$3"; then echo "STEP-FAIL $1/$2: endpoint mismatch" >> chain_rr.status; fi
}
: > chain_rr.status
run ark zhipu "bigmodel"
run ark bge "bge-reranker-v2-m3"
run ark probge "Pro/BAAI/bge-reranker-v2-m3"
run ark qwen8 "Qwen3-Reranker-8B"
"$P" build_pool.py bge 2>&1 | grep -a "^\[pool" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-220
run bge zhipu "bigmodel"
run bge bge "bge-reranker-v2-m3"
run bge probge "Pro/BAAI/bge-reranker-v2-m3"
run bge qwen8 "Qwen3-Reranker-8B"
if [ -s chain_rr.status ]; then echo "CHAIN_FAILED"; else echo "CHAIN_OK" > chain_rr.status; echo "CHAIN_OK"; fi
