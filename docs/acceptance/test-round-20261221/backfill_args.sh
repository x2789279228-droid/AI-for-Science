# 用例结果回填的完整证据参数（source 后使用；全部为仓库内相对路径，在仓库根目录执行）。
#   . docs/acceptance/test-round-20261221/backfill_args.sh
#   api/.venv/Scripts/python.exe scripts/build_test_report.py --backfill --dry-run $EV_ARGS
# 证据层 scripts/test_evidence.py 按「锚点 → 日志 / JSON」逐条判定；没有证据的锚点保持原格并列在输出末尾。
R=docs/acceptance/test-round-20261220/attempt-010337     # 12-21 单轮验收（一次全 PASS 的那一轮）
S=docs/acceptance/tiered-index-s0                        # 12-18 ~ 20 的留底
P=docs/acceptance/test-round-20261221                    # 12-21 轮次后专项补做
EV_ARGS="--pytest-log $R/pytest.log --pytest-serial-log $R/pytest.log \
--vitest-log $R/web_vitest.log --e2e-log $R/e2e_strict.log \
--eval-json $S/eval-full-after/eval_gold.json \
--eval-fast-json $R/eval-fast/eval_gold.json --eval-fast-log $R/eval_fast.log \
--official-log $R/official_cases.log --build-log $R/web_build.log --serial-summary $R/summary.json \
--ab-json docs/acceptance/round9-20261219-ab/ab_eval.json \
--p57-json docs/acceptance/parse-matrix-reverify-20261219/parse_report.json \
--drill-log $S/restore_drill_20261220.log --smoke-log $S/smoke_web_20261220.log \
--eval-temporal-json $P/eval-temporal/eval_gold.json \
--eval-longdoc-json $P/eval-longdoc/eval_gold.json \
--eval-memory-json $P/eval-memory-clean/eval_memory.json \
--copilot-log $P/copilot-live/copilot_live.stdout.log \
--qa-latency-json $P/qa-latency/qa_latency.json \
--bench-retrieval-json $P/bench-retrieval/bench_retrieval.json \
--embed-throughput-json $P/embed-throughput/embed_throughput.json \
--hooks-log $P/hooks/hooks.log \
--gitleaks-log $P/gitleaks/gitleaks.log --gitleaks-json $P/gitleaks/gitleaks_report.json \
--gitleaks-control-log $P/gitleaks/control_repo_config.log \
--smoke-docker-log $P/docker/smoke_docker_20261221.log --docker-log $P/docker/docker_web_check_20261221.log \
--manifest-json api/scripts/evidence_manifest.json"
export EV_ARGS
