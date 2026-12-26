# 修复五轮 · SUMMARY（2026-12-26）

> 对应整改方案：`docs/评审整改方案-扣分点修复-20261226.md`。数字以 `docs/acceptance/latest-verify/summary.md`
> （`api/scripts/write_evidence.py` 自动生成）与本目录证据文件为准。

## 1. 扣分点 → 处理 → 证据

| 扣分点 | 处理结果 | 证据 |
|---|---|---|
| P0-1 GitHub main 停在 11-23 | 已在 `12655ffc` push（本轮之前）；本轮 10 个修复提交推送后 `git ls-remote origin refs/heads/main` = 本地 main（`git rev-list --left-right --count origin/main...main` = 0 0） | 见 §3 推送核对 |
| P0-2 证据过期（1354 vs 1757；official 11-15） | 重写 `write_evidence.py`（并行汇总识别、`--seal` 内容指纹、CRLF 归一、禁手写数字守卫）；`latest-verify` 清理旧 checklist/PNG/旧 web 日志；本轮重跑全量门禁并重新渲染 README/evidence.ts/summary；official 本轮真素材重跑 3/3（总 2762s；3.2b 1539s · engine=pymupdf · toc=181 · 峰值 715.1MB） | `latest-verify/{pytest,vitest,playwright,build,tsc,ruff,contrast,official_cases}.log`、`latest-verify/summary.md`、`latest-verify/seal.json`、`web/lib/evidence.ts`、`api/tests/test_write_evidence.py`、`api/tests/test_no_handwritten_test_counts.py` |
| P0-3 克隆无演示语料 | `Makefile demo` 缺 data-real 非 0 退出指引；`demo-data` + `fetch_demo_data.py`（Release/本地 zip、sha256、路径护栏）；`downloads_dir.py` 解耦 4 脚本硬编码；`pack_demo_data.py` 打 zip + sha256 + manifest | `scripts/runs/scholar-demo-data-20261226.{zip,sha256,manifest.json}`（183.1MB / 577 files / sha256 `20ba555cbdf4ccc3…`）、`api/tests/test_downloads_dir.py`、`docs/如何运行.md`、`README.md` |
| P1-1 eval temporal 0.0 / table 0.667 / formula 0.75 | `goldset_core.json` → `core-1.1.1`（twin_09 补 kind；ELECTRA MIM/minimax 与 att_enfr 按 DocIR/PDF 复核）；`verify_goldset.py` 校验 kind；`eval_gold.py` 输出 `correct_judged_n`/`small_sample`；`eval_judge.yaml` 1.1.0 判分规则；`rejudge_archive.py` 离线复判（180 次调用：auto 71→79，deep 70→77 正确；所有类别最终不低于旧基线）；终跑残余两门禁修复（`fb412ba2`）：fuse floor 后时间窗归一（`in_window_evidence_ratio` 0.55→达标）、每步保底撞块退取次优（compare Q3 BERT 110M/340M 入包） | `api/scripts/goldset_core.json`、`docs/acceptance/eval-spec.md` §11、`P1-1_rejudge.md/json`、`docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`、`api/tests/test_eval_core.py`、`api/tests/test_verify_goldset.py`、`api/app/agents/nodes/fuse.py`、`api/tests/test_fuse_step_floor.py`、`api/tests/test_retrieve_time_window.py` |
| P1-2 541 页长书约 26–46 分钟 | 第 05 项实测：阿里云 compatible-mode 初测 536 条/min（batch20）但账户欠费 400，无法切换；本地 fastembed 0.9 条/s 不更快 → 不切换，保留方舟并如实披露耗时（2026-12-26 3.2b 真素材实测 1539s≈26 分钟，限流高峰 2790s≈46 分钟）；第 06 项：同步段嵌入每 24 条上报「建索引 k/M 批」，进度 0.92→0.97 | `embed-ab/DECISION.md`、`embed-probe/batch8.json`、`embed-probe/batch20.json`、`api/app/library/pipeline.py:245-265`、`api/app/rag/indexing/embeddings.py:199-266`、`api/app/rag/indexing/indexer.py:151-222`、`api/app/config.py:174-180`、`README.md` |
| P1-3 重排默认跳过 / 外部工具默认关 | 文档按档说明（deep 默认仅深度思考档 Qwen3-Reranker-8B；普通档跳过；on/auto 语义；`SCHOLAR_REACT_EXTERNAL=0` 默认）；`fuse.py` trace 补 `rerank_model/rerank_candidates/rerank_ms`；演示脚本新增「检索全链路」节并移除手写测试数 | `README.md`、`docs/agent-graph.md`、`docs/演示脚本-纵向拓展.md`、`docs/落地架构说明.md`、`docs/时序生态-改造清单.md`、`api/app/agents/nodes/fuse.py`、`.env.example` |
| P1-4 校验叙事 | 统一「标注式不回写」口径：Verifier 只判证据充分性；claim L1-L4 后验标注、仅引用格式非法才回环重生成；graph 走元数据；更新文档与 UI 文案（TracePanel / InsightCards / useGraphInsights / insights 注释）；`MEMORY_CONFLICT_LLM` 默认回退为关（性能优先） | `P1-4_wording.md`、`README.md`、`docs/架构图.md`、`docs/落地架构说明.md`、`web/components/chat/TracePanel.tsx`、`web/components/graph/InsightCards.tsx`、`api/app/config.py:235-240` |
| P2-1 GitHub 复现分 | 统一称「复现风险分（启发式）」，写明 0.4 stars 档 +0.4 活跃度 +0.2 许可证、推荐权重 0.15；工具 prompt 不改 | `web/app/discover/page.tsx`、`web/lib/api/discover.ts`、`docs/api.md` |
| P2-2 PDF 阅读器 | 新增 `PdfScroller`：全页占位 + 当前页 ±1 渲染 + 中线页判定 + 宽高比竞态/回跳修复；pdf / pdf-bilingual 左栏连续滚动；右栏译文「上一页/下一页」跨页联动 + 首个可定位块锚定；页码 URL `?page=` 同步；纯函数单测 3 条 + Playwright 新 2 条（㉜/㉝） | `web/components/reader/PdfScroller.tsx`、`web/features/reader/pdf-scroller.ts`、`web/components/reader/{Panes,ReaderView}.tsx`、`web/components/PdfAnchored.tsx`、`web/features/reader/__tests__/pdf-scroller.test.ts`、`web/e2e/acceptance.spec.ts`、`e2e_reader_subset.log`（8/8） |
| P2-3 密钥 | 仓库卫生核查完成（`.env` 未入库、无 sk- 命中、DASHSCOPE 当前为空）；轮换为人工待办（历史对话暴露记录见 round4 SUMMARY） | `P2-3_security.md` |

## 2. 终轮门禁（2026-12-26）

- ruff `check .`：0 error
- pytest（`pytest_parallel.py`，6 进程）：**1769 passed / 0 failed / 0 errors / 4 skipped**（较首轮 +1：新增撞块退取单测）
- vitest：**269 passed**；tsc 0 错；eslint 0 错；next build exit 0
- Playwright e2e：**62 passed / 1 skipped**（total 63；skipped 为 57「真实后端 /api/chat」——测试后端未配 LLM key，`health.llm.available=false`；其余含新增 ㉜/㉝ 全过）
- 对比度门禁：FAIL=0 · PASS
- eval（full / auto / `--goldset scripts/goldset_temporal.json`）：**23/23 gates**（`git_head=fb412ba2`、`dirty=false`；`compare_ok=true`，gold_cell_acc 1.0 / cell_quote_provenance 1.0 / missing_honest 1.0 / unsupported 0.03；`temporal`：`window_pipeline_acc=1.0`、`window_parse_acc=1.0`、`negative_no_window=1.0`、`in_window_evidence_ratio=1.0`（8 道多篇题全 1.0；改动前基线 None 仍为 off 轮命中 on 轮 answer_cache 的原口径）；`correct_judged` 无 `temporal` 项，各项 figure 1.0/16、figure_trap 0.75/4、formula 0.875/8、multi_hop 1.0/8、paraphrase 0.818/11、single_hop 0.933/30、table 0.833/6；`dev_qa_logs.leaked=false`）
- 终跑残余修复（`fb412ba2`）：`fuse.py` floor 后时间窗再归一（窗内/未知优先，不足从 raw results 补窗内）→ temporal 占比 0.55→1.0；每步保底撞块退取该步次优未入选块 → compare Q3 BERT 110M/340M 入包、Q3 gold 2/2（temporal-only 复核与最终 full-auto 均通过）
- 离线复判（归档答案，旧/新判卷×旧/新金标）：auto 71→79 判对，deep 70→77 判对；详见 `P1-1_rejudge.md`
- 3.2b 官方用例（真素材 UDL 541 页，本轮重跑覆盖 `latest-verify/official_cases.log`）：**3/3 PASS**（2026-12-26 本轮真素材重跑，总耗时 2762s；3.1 真素材 v7/v1 score=0.97；3.2a 真素材 mineru OCR 覆盖 0.933/公式 6/表 4；3.2b UDL 真素材 1539s · engine=pymupdf · toc=181 · 页数 537 · 峰值内存 715.1MB · 正文块最大页 119(<120) · 目录层 132 条 · 750 chunks）

## 3. 关键决策与未做

见 `HANDOFF.md` §1/§4：`MEMORY_CONFLICT_LLM` 默认关；阿里云 key 欠费不切嵌入；eval deep 不跑；官方 3.2b 本轮已真素材重跑；Release 经用户 2026-12-26 确认不上传公开（裁剪该项，本地 zip 交付包可用）；key 轮换由用户提交资料前自行完成（本轮裁剪）。
