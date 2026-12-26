# 修复五轮 · HANDOFF（2026-12-26）

> 对照方案：`docs/评审整改方案-扣分点修复-20261226.md`。本文记录本轮改了什么、决策依据、证据位置、
> 未做/需人工的事项；测试数字以 `docs/acceptance/latest-verify/summary.md`（自动生成）为准。

## 1. 决策记录（用户授权「自主决策、性能优先」）

| 决策点 | 决定 | 依据 |
|---|---|---|
| `MEMORY_CONFLICT_LLM` 默认开/关 | **默认关**（`MEMORY_CONFLICT_LLM=1` 显式开启） | 性能优先：带记忆回答多少 1 次 LLM 调用；与 README 既有「默认关」口径一致。round4 曾临时默认开，本轮回退并同步 `config.py`/`.env.example`/`docs/api.md`/契约金样/单测 |
| 嵌入平台切换（第 05 项） | **不切换**，保留现方舟 `doubao-embedding-vision`（2048 维）；执行第 06 项 | 阿里云百炼 compatible-mode 初测 `qwen3.7-text-embedding-flash`（1024 维）批 20 达 536 条/分钟，但随后账户 `Arrearage`（欠费）全部 400，无法完成稳定性与检索 A/B；本地 fastembed `multilingual-e5-large` CPU 实测 ≈0.9 条/秒（≈54 条/分钟），不更快。详见 `embed-ab/DECISION.md`、`embed-probe/*.json` |
| eval deep 档 | **本轮不跑**（≈101 分钟），只跑 auto 全量 + 离线复判 | 方案 §2 可裁剪项；P1-1 的口径/金标影响用 `P1-1_rejudge.*`（auto/deep 归档答案、旧/新判卷×旧/新金标）验证 |
| 官方 3.2b 真素材 | **本轮真实重跑**：`3/3 PASS（2026-12-26 本轮真素材重跑，总耗时 2762s：3.1 真素材 v7/v1 score=0.97、3.2a 真素材 mineru OCR 覆盖 0.933/公式 6/表 4、3.2b UDL 真素材 1539s · engine=pymupdf · toc=181 · 页数 537 · 峰值内存 715.1MB · 正文块最大页 119(<120) · 目录层 132 条 · 750 chunks）` | 用户最终要求闭环官方 3.2b；使用 `D:/传智杯/downloads/udl/UnderstandingDeepLearning_02_09_26_C.pdf` 真素材（非 fixture 兜底），命令 `cd api && uv run python scripts/run_official_cases.py`（本机等价 venv python），输出覆盖 `latest-verify/official_cases.log` |
| 数据包 Release | **不上传公开 GitHub Release（用户 2026-12-26 明确确认裁剪该项）**；本地已打包并校验 `scripts/runs/scholar-demo-data-20261226.zip`（183.1MB，sha256 见 `.sha256`），作为交付包/私有发放，`fetch_demo_data.py --zip` 已验证可离线导入 | 仓库 public 且数据含官方真素材/UDL 教材，用户确认不上传公开 Release；不影响本地交付包与克隆后本地 zip 导入路径 |
| 阿里云 key 轮换 | **本轮不执行轮换；用户 2026-12-26 确认提交资料前自行在阿里云百炼控制台完成** | 本轮只做仓库卫生核查（`.env` 未入 git、无真实密钥入库），轮换属于控制台人工操作 |

## 2. 逐项改动与证据

| 序号 | 扣分点 | 处理 | 证据 |
|---|---|---|---|
| 01 | P1-4 校验叙事 | 统一「标注式不回写」：Verifier 只判证据充分性；claim L1-L4 只标注、仅引用格式非法才回环重生成；graph 走元数据不做 claim 校验；同步 README / 架构图 / 落地架构 / TracePanel / InsightCards / useGraphInsights / insights API 注释 | `P1-4_wording.md`；`api/app/agents/nodes/verifier.py:50-51`、`responder.py`、`verification/bus.py:21-42` |
| 02 | P1-3 重排/外部工具 | 文档按档写明：默认 `RERANK_MODE=deep` 仅深度思考档走 Qwen3-Reranker-8B，普通档跳过；`RERANK_MODE=on` 可全量；`SCHOLAR_REACT_EXTERNAL` 默认 0；fuse trace 补 `rerank_model/rerank_candidates/rerank_ms` 与摘要；演示脚本新增「检索全链路」节并去掉手写测试数字 | `README.md`、`docs/agent-graph.md`、`docs/演示脚本-纵向拓展.md`、`api/app/agents/nodes/fuse.py:138-190`、`.env.example` |
| 03 | P2-1 GitHub 复现分 | 界面/文档统一为「复现风险分（启发式）」，写明 0.4×stars 档位 + 0.4×活跃度 + 0.2×许可证、仅占推荐总分 0.15；不改工具 prompt | `web/app/discover/page.tsx`、`web/lib/api/discover.ts`、`docs/api.md` |
| 04 | P1-1 eval | `goldset_core.json` `core-1.1.1`：`twin_09` 补 `kind=time_window`；`fm_electra_mim/minimax`、`tb_att_enfr` 按 DocIR 原文复核（MIM 系 MLM OCR 误读；ELECTRA 为联合最小化非 min-max；Transformer EN-FR 表 41.8 vs 正文 41.0）；`verify_goldset.py` 加 `expect.kind` 必填/temporal/compare 校验 + 单测；`eval_gold.py` 输出 `correct_judged_n`/`small_sample`；`prompts/eval_judge.yaml` 1.1.0（correctness 只看 key_points 覆盖与 must_not_claim，extra_claims 仅列示，公式语义等价即覆盖）；新增 `rejudge_archive.py` 离线复判；终跑残余门禁修复见 §3（fuse 时间窗归一 + 每步保底撞块退取） | `api/scripts/goldset_core.json`、`eval_gold.py`、`eval_judge.py`、`verify_goldset.py`、`api/app/prompts/eval_judge.yaml`、`api/tests/test_eval_core.py`、`api/tests/test_verify_goldset.py`、`P1-1_rejudge.md/json`、`docs/acceptance/eval-spec.md` §11、`api/app/agents/nodes/fuse.py`、`api/tests/test_fuse_step_floor.py`、`api/tests/test_retrieve_time_window.py` |
| 05 | P1-2 嵌入平台 | 探针与决策见 §1；保留旧引擎；`measure_embed_throughput.py --batch`、`backfill_embeddings.py` 批大小随 `EMBED_BATCH_SIZE`；`.env.example` 补 compatible-mode / fastembed 示例与坑 | `embed-ab/DECISION.md`、`embed-probe/batch8.json`、`embed-probe/batch20.json` |
| 06 | P1-2 长书进度（条件项） | 同步段嵌入每 24 条更新 `jobs.progress/message`（0.92→0.97，「建索引 第 k/M 批（done/total 条）」）；`_embed_texts` 支持可选 `progress(done,total)`；`_embed_columns` 兼容测试 stub；前端既有 `useLibrary` 轮询直接显示 | `api/app/library/pipeline.py:245-265`、`api/app/rag/indexing/embeddings.py:199-266`、`api/app/rag/indexing/indexer.py:151-222` |
| 07 | P2-2 PDF 连续滚动/跨页联动 | 新增 `PdfScroller`（全页占位撑高、当前页 ±1 渲染、中线页判定 IO+scroll rAF、宽高比校正防竞态、imperative `scrollToPage`）；pdf/pdf-bilingual 左栏替换；右栏译文标题加「上一页/下一页」并回定位首个可定位块；URL `?page=` 同步；纯函数单测 + 2 条新 e2e（㉜/㉝） | `web/components/reader/PdfScroller.tsx`、`web/features/reader/pdf-scroller.ts`、`Panes.tsx`、`ReaderView.tsx`、`PdfAnchored.tsx`（新增可选 onSize）、`web/features/reader/__tests__/pdf-scroller.test.ts`、`web/e2e/acceptance.spec.ts`、`e2e_reader_subset.log`（8/8） |
| 08 | P0-3 克隆可演示 | `Makefile demo` 缺 data-real 非 0 退出并打印指引；新增 `demo-data` 目标；`api/scripts/downloads_dir.py`（env→仓库根→上级）解耦 4 个脚本硬编码；`fetch_demo_data.py`（Release latest 资产 / 本地 zip，sha256 校验、路径穿越护栏）；`scripts/pack_demo_data.py`（zip+sha256+manifest，剔除 backups/log/shm/wal）；`.gitignore` 加 `downloads/`；文档补「获取演示数据」 | `Makefile`、`api/scripts/downloads_dir.py`、`fetch_demo_data.py`、`scripts/pack_demo_data.py`、`api/scripts/{run_official_cases,fetch_corpus,downloads_manifest,accept_real_materials}.py`、`docs/如何运行.md`、`README.md`、`api/tests/test_downloads_dir.py`；本地包 `scripts/runs/scholar-demo-data-20261226.{zip,sha256,manifest.json}` |
| 09 | P0-2 证据脚本 | `parse_pytest` 优先认「并行合计：」；`pytest_parallel` 汇总带 failed/errors/skipped；`--seal` 内容指纹（源码+3 日志，CRLF→LF）+ 无 seal 回退 mtime；`test_no_handwritten_test_counts.py` 守卫四入口；`latest-verify` 清掉 11-15 checklist/png/旧 web 日志；`如何运行.md` 去掉 509 与虚假 4/6min；`--eval-json` 必须显式（文件头说明） | `api/scripts/write_evidence.py`、`pytest_parallel.py`、`api/tests/test_write_evidence.py`、`api/tests/test_no_handwritten_test_counts.py`、`docs/acceptance/round-20261115/checklist.md` |
| 10 | 终轮门禁 | 见 §3 | `docs/acceptance/latest-verify/` 全量日志 + `docs/acceptance/eval-20261226-r1/full-auto/` |
| 11 | 推送/复验/发布 | 已 push 至 `origin/main`（`git rev-list --left-right --count origin/main...main` = 0 0）；公网全新克隆复验：缺数据 `demo` 守卫非 0 退出并打印指引；`fetch_demo_data.py --zip` sha256 校验通过并解压 577 文件；解压后 API `/api/papers` 返回 20 篇（首篇 docir/pdf 200）；`write_evidence.py --eval-json ...` 输出 `stale:false`/`dirty:false`/`commit=当前 HEAD`；Release 待授权见 §4 | `clone-verify-20261226` 复验记录（见 §4）；`scripts/runs/scholar-demo-data-20261226.{zip,sha256,manifest.json}` |
| 12 | 密钥 | 仓库卫生核查（`.env` 未入库、无 sk- 命中）；待人工轮换 | `P2-3_security.md` |

## 3. 终轮门禁（本轮代码基线）

- `ruff check .`：0 error（`latest-verify/ruff.log`）
- `pytest_parallel.py`：**1769 passed / 0 failed / 0 errors / 4 skipped**（6 进程；`latest-verify/pytest.log`；较首轮 +1 为新增 `test_step_whose_best_is_shared_falls_back_to_its_next_best`）
  - 修复并行收集竞态：`api/pyproject.toml` 的 `norecursedirs` 排除 `_ses_*`/`pytest-of-*` 运行期目录
  - 两个微基准测试改用 `time.process_time()` 取 3 次最快值（阈值仍 20ms；并行分片抢占不再误报）
  - 修复 `test_memory_worker.py::test_run_once_promotes_proposed_to_active` 对全局 `_tick` 的顺序依赖（P7#2 事件模式 fallback=6）：固定 `memory_warm_fallback_ticks=1`，单测独立运行与并行分片均稳定通过
  - 3.2b 真素材实测后同步耗时注释（`config.py` 仅注释/README/文档：约 26–46 分钟；本轮 1539s，限流高峰 2790s）
- eval 终跑残余修复（`fb412ba2`）：
  - temporal：floor/每面保底在时间窗划分后又把窗外块补回前 8（首跑 `in_window_evidence_ratio=0.55`）→ `fuse.py` 在 floor 后再次稳定归一（窗内/未知优先，不足 8 从 raw results 补窗内块；`temporal-only` 复核 `in_window_evidence_ratio=1.0`，8 道多篇题全部 1.0）
  - compare Q3（模型层数/参数量）：层数、参数量两步的最优块都落到 Table 6，按步保底撞块后整步跳过，`BERTBASE 110M / BERTLARGE 340M` 正文块未进包 → 撞块步退取该步排名最高未入选块（`c_7525…`，含 110M/340M 与 Base/Large），修复后单题 `gold=2/2`
- `pnpm lint` / `npx tsc --noEmit` / `pnpm test:unit`（**269 passed**）/ `pnpm build`：全绿（`eslint.log`/`tsc.log`/`vitest.log`/`build.log`）
- Playwright e2e：**62 passed / 1 skipped**（total 63；跳过为 57「真实后端 /api/chat」——密闭后端未配 LLM key，`health.llm.available=false`；`latest-verify/playwright.log` + `.last-run.json`）；阅读器专项 8/8（`e2e_reader_subset.log`）
- 对比度门禁：`FAIL=0 · PASS`（`latest-verify/contrast.log`）
- `eval_gold.py --profile full --thinking-effort auto --goldset scripts/goldset_temporal.json`（干净工作区，输出先落仓库外再归档）：**23/23 gates**（`git_head=fb412ba2`、`dirty=false`）；`compare_ok=true`（gold_cell_acc 1.0、cell_quote_provenance 1.0、missing_honest 1.0、unsupported 0.03、fabrication false）；`temporal`：`window_pipeline_acc=1.0`、`window_parse_acc=1.0`、`negative_no_window=1.0`、`in_window_evidence_ratio=1.0`（8 道多篇题全 1.0，单篇 1.0；基线 None 为 off 轮命中 on 轮 answer_cache 原口径）；`correct_judged`（figure 1.0/16、figure_trap 0.75/4、formula 0.875/8、multi_hop 1.0/8、paraphrase 0.818/11、single_hop 0.933/30、table 0.833/6；无 temporal 项）；`dev_qa_logs` 前后 39313 行、leaked=false；见 `docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json` 与 `latest-verify/summary.md`（`write_evidence.py --eval-json` 生成）
- `write_evidence.py --seal --eval-json ...`：见 `latest-verify/summary.md` / `seal.json` / `web/lib/evidence.ts`（README EVIDENCE 区块同步）；源码指纹 = `68b64296c5790fe1…`（660 文件），全新克隆实测 `stale:false`

## 4. 未做 / 人工 / 环境事实

- **官方 3.2b 真素材重跑**：已在本轮真实重跑并覆盖 `latest-verify/official_cases.log`（真素材 UDL 541 页，非 fixture）；`3/3 PASS（2026-12-26 本轮真素材重跑，总耗时 2762s：3.1 真素材 v7/v1 score=0.97、3.2a 真素材 mineru OCR 覆盖 0.933/公式 6/表 4、3.2b UDL 真素材 1539s · engine=pymupdf · toc=181 · 页数 537 · 峰值内存 715.1MB · 正文块最大页 119(<120) · 目录层 132 条 · 750 chunks）`。后续全量复跑命令不变：`cd api && uv run python scripts/run_official_cases.py`。
- **eval deep 档**：未重跑（约 101 分钟）；离线复判 `P1-1_rejudge.md` 已覆盖 auto/deep 归档答案。
- **阿里云 key**：用户提供的 key 在 `cn-beijing.maas.qianwenaiapi.com/apps/anthropic` 仅支持 Anthropic Chat（无 embeddings）；同 host `/compatible-mode/v1` 初测成功后账户进入 `Arrearage`（欠费 400），无法继续使用；未写入仓库。
- **全新克隆复验（2026-12-26，公网 clone @ `7070c5a2`）**：
  - 无 `data-real/`/`downloads/`（仓库不含演示语料）；`demo` 守卫等价 shell 配方退出 `rc=1` 并打印 `make demo-data` / `DEMO_DATA_ZIP` / `make corpus` 指引（本机无 `make`，按 Makefile 同款配方执行）。
  - `fetch_demo_data.py --zip scripts/runs/scholar-demo-data-20261226.zip`：sha256 `20ba555c…` 校验通过，解压 577 文件到 `data-real/`+`downloads/`（262M+62M）；无 `.env` 也可起服，`/api/papers`=20、首篇 docir 500KB/pdf 1.19MB 均 200，`evidence.ts` corpus 20 篇/2391 refs 一致。
  - `write_evidence.py --eval-json docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`：`stale:false`、`dirty:false`、`commit` 为克隆 HEAD。
  - 排障记录：首次克隆出现 `stale:true`，原因是本机主仓 `scripts/runs/docker-smoke-20261221/compose.override.yml`（被 `.gitignore` 忽略的本地旧产物）仍被源码目录扫描计入指纹而克隆中不存在；已移出到备份，重封 seal（`7070c5a2`）后主仓/克隆源码指纹一致（660 文件，当时 `344291776c00a4ce…`；随后因 3.2b 实测耗时注释与 worker 单测隔离修复，seal 以新指纹 `68b64296c5790fe1…` 重封并再次在克隆验证 `stale:false`）。后续若在本地 `scripts/runs/` 等扫描目录留下 `.py/.yml` 忽略产物，可清理后重 `--seal`，或后续把指纹改为 `git ls-files`（本轮未改源码以免重跑 eval）。
- **Release**：本地 zip 已按 `pack_demo_data.py` 打好并校验（183.1MB，sha256 `20ba555cbdf4ccc3…`）；用户 2026-12-26 明确确认**不上传公开 GitHub Release（裁剪该项）**，以交付包/私有方式发放；`fetch_demo_data.py --zip` 已在全新克隆验证可离线解压并校验。
- **密钥轮换**：`.env` 未入 git；`DASHSCOPE_API_KEY` 当前空；round4 文档记载其曾在对话贴出。用户 2026-12-26 确认**本轮不轮换，提交资料前自行在阿里云百炼控制台删除/禁用并轮换**；仓库卫生核查见 `P2-3_security.md`。
- **环境**：本机 Git Bash 无 `make` / `uv` 可执行；本轮用等价 `api/.venv/Scripts/python.exe` / `ruff.exe` / `pnpm` 直接跑命令，Makefile 配方按同一逻辑维护；赛前在带 `make`/`uv` 的机器上可直接 `make test-fast` / `make verify` / `make demo-data`。
- **GitHub Release 上传**：按用户 2026-12-26 确认**裁剪（不上传公开 Release）**；如后续取得再分发授权，可手动上传 `scripts/runs/scholar-demo-data-20261226.{zip,sha256,manifest.json}`（正文写解压到仓库根、`make demo` 即可）。
