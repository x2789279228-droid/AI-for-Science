# 轮次后专项补做（2026-12-21）

> 单轮验收（[`../test-round-20261220/`](../test-round-20261220/README.md)）通过后，把 12-20 质量复核列出的
> 「有自动化锚点但本轮无证据」的用例逐项补跑。每项的原始产物与驱动脚本都在本目录；
> **数字看各子目录的日志 / JSON，用例结果由 `scripts/build_test_report.py --backfill` 按证据写入，本文件不另抄结果表。**
> 约定：重任务串行；需要库的脚本一律指向 `data-real` 的隔离副本（`run_post_round.sh` 开头创建），
> 不碰 dev 栈正在用的 `data/`；大体积中间产物落在被忽略的 `scripts/runs/post-round-20261221/`。

## 一、索引

| 子目录 / 文件 | 用例 | 做了什么 | 结论 |
|---|---|---|---|
| `gitleaks/` | TC-SYS-S012（P0） | 官方 gitleaks v8.30.1 单文件二进制（SHA256 与 release checksums 一致，放仓库外）：同一段假密钥 diff 对三份配置做阳性对照；全历史 `detect`；全历史 patch 流过 `stdin`；`.env` 真实凭据值在全历史与入库文件里做固定串匹配 | 修复配置后全历史 0 泄漏（DEF-S5-10） |
| `hooks/` | TC-SYS-D006 | 直接调用 `.git/hooks/{pre-commit,pre-push}`（与真实 commit / push 用的是同一份，已比对逐字节一致）：正例、ruff 负例、密钥样式负例、pre-push 实跑 | 4 项全部符合预期，探针无残留；另有一次真实提交被拦的记录，见第 9 点 |
| `eval-temporal/` | TC-CHT-F012 / F013 / E006（P0） | `eval_gold.py --profile full --only temporal --goldset scripts/goldset_temporal.json`：9 正例 + 2 反例，各跑特性开 / 关两轮（真 LLM 问答） | 时序三项门禁全过 |
| `eval-longdoc/` | TC-CHT-E007 / TC-EVAL-E013（P1） | `eval_gold.py --profile fast --goldset-core scripts/goldset_longdoc.json`：10 题，引文逐字 = 严格口径（`strict_recall_at5`） | 达线 |
| `eval-memory-clean/` | TC-MEM-E002（P2） | `seed_memory_demo.py`（固定种子 42）重新生成干净种子库，再跑 `eval_memory.py` | **不达预期**（DEF-S5-11） |
| `eval-memory-on-existing-seed/` | （对照，不进用例结果） | 同一评测直接跑在 `api/data/seed_mem` 上 | 该库已被 12-19 的 A/B 复跑改写（37 → 40 事件），结果不可比 |
| `copilot-live/` | TC-CPL-E001（P2） | `copilot_live.py`：真 LLM 写作框架全链路（隔离副本） | 自动断言全过；另留 5 项人工抽检清单未做 |
| `qa-latency/` | TC-SYS-P003（P1） | `qa_latency.py` 只读汇总演示库 `qa_logs`（窗口 24h / 7d / 30d，按 doc_mode、model 分列） | 基线已出 |
| `bench-retrieval/` | TC-SYS-P004（P1） | `bench_retrieval.py`：50 轮 × 6 相位（隔离副本）。首跑 AttributeError，修补脚本后重跑 | 基线已出 |
| `embed-throughput/` | TC-SYS-P002（P2） | `measure_embed_throughput.py --max-batches 60`：真实 DocIR 只读，直连 embeddings 端点 | 基线已出 |
| `api/scripts/evidence_manifest.json` | TC-EVAL-E015（P3） | `eval_evidence_manifest.py`，在证据入库后的提交上生成 | 见用例库 |
| `compat/` | TC-SYS-C002（P1）/ C003 / C004（P3）/ C006（P2） | 浏览器与视口兼容矩阵：Edge channel 走全量 49 条；Firefox / WebKit（`playwright install` 后）与平板视口 768×1024 各跑 preflight + theme + supplement + acceptance 子集；临时 config 随证据入库 | Edge 48 过（1 条复跑过）、Firefox 44/44、WebKit 44/44、平板 42/44 |
| `docker/` | TC-SYS-D003（P0）/ C011（P1）/ D008（P1 部分） | compose 隔离起栈（API→18100 web→13000、数据挂 data-real 隔离副本，不碰 dev 栈）：两镜像构建、smoke_web 9/9、web 首页 HTTP 200、down 干净；构建过程同时实证 `uv sync --frozen` / `pnpm install --frozen-lockfile` | 全过（首次 web GET 的 HTTP 000 为启动竞态，补验第 2 次探测 200，见 `docker_web_check_20261221.log`） |
| `post_round_steps.log`、`run_post_round.sh`、`backfill_args.sh` | — | 串行驱动及其逐步退出码；回填用的完整证据参数 | — |

## 二、需要如实说明的几点

1. **gitleaks 门禁此前是空转的（DEF-S5-10）。** 仓库原来的 `.gitleaks.toml` 只有豁免、没有 `[[rules]]`，
   而 gitleaks 8.24.0 与 8.30.1（两版源码均已核对，`cmd/root.go::initConfig`）只要仓库里有配置文件就只读该文件、
   不再继承内置规则。`control_before_fix.log` 是实证：同一段假 AWS 密钥 diff，
   内置默认规则检出（`control_default_rules.log`，exit 1），原配置不检出（exit 0）。修复见 `.gitleaks.toml`：
   `[extend] useDefault = true`（键名是 extend，单数）+ 对历史提交里的测试占位值按字面值豁免 + 测试行加 `gitleaks:allow`。
   启用规则后全历史只命中过那一处占位值，没有真实密钥。`detect` 报「208 commits scanned」而不是 211：
   全历史 211 个提交里有 1 个纯删除提交和 2 个 stash 内部提交没有可扫描 diff；`stdin` 那一遍覆盖全部 211 个提交的 patch 流，
   且不套路径豁免、连删除行也扫，比 `detect` 更严。`detect` 在本机要加 `--no-textconv`：gitleaks 起的 git 子进程里
   `sh.exe` 无法创建 msys 命名对象（与 DEF-S5-4 同类的本机限制），其余参数与 gitleaks 默认的一致。
2. **记忆消融不达 r7 口径（DEF-S5-11）。** 干净种子库（37 事件，金标与 r7 的逐项同构）上，假设召回、矛盾检出、
   hit@5 都维持，但陈旧查询「现在长文本显存优化该用什么方案？」的 top-k 全部是金标要求回避的陈旧结论
   （`eval_memory.json` 的 `primary.staleness[0].avoid_leak`，r7 为 0）。未定位根因，未修。
   另：`api/data/seed_mem` 已不是 r7 当时的数据（12-19 的记忆 A/B 复跑在它上面写过，事件 37 → 40），在其上跑出的数字不能当回归结论。
3. **时序评测日志里另有两项 `core_*` FAIL，不是指标回归。** `--only temporal` 模式下，核心题库 temporal 类 11 题
   在隔离语料里全部没有可解析证据（`core_retrieval.overall.n = 0`，`skipped = 11`），两项 `core_*` 门禁按 0.0 记 FAIL——
   是评测脚本在「无样本」时的记账口径问题。时序三项门禁与 `eval-temporal/eval_gold.json` 的 `temporal` 段为准。
4. **`bench_retrieval.py` 自 R7 拆包后启动即报错。** 它引用的 `indexing._query_vec_cache` 已迁到 `app.rag.indexing.dense`
   （`indexing/__init__.py` 只再导出函数），`AttributeError` 发生在计时开始前——检索延迟基线自那之后一直无法产出。
   修补只改了引用位置（`from app.rag.indexing import dense as _dense`），不改口径；`bench_retrieval.stdout.log` 抬头有说明。
5. **TC-SYS-P003 不是「首字延迟」。** 系统没有 TTFT 埋点，`qa_logs.latency_ms` 是 qa / chat 模块一次 LLM 调用的总时长。
   用例标题、步骤、锚点已按实际可测对象改写；`qa_latency.py` 的 docstring 与输出第一行都写明了这一点。
   演示库近 30 天的 qa 记录只有 `doc_mode=paper` 一种，「分列」目前只有一列；近 24 小时无样本、近 7 天仅 4 条，均不出分位数。
6. **嵌入吞吐被限流主导。** 60 批全部成功、0 错误，但 429 退避 92 次；「批/分钟」是含退避的有效吞吐，
   单批本身的 p50 约 0.44 s（`embed_throughput.json`）。外推的全程耗时因此明显偏保守。
7. **证据清单脚本的目标路径漂移。** `eval_evidence_manifest.py` 写死的 6 个关键源码路径里，`app/agents/nodes.py` 与
   `app/rag/answering.py` 在 R7 拆包后已不存在，脚本原先静默跳过——清单一直少覆盖这两块。已改为：目录展开为其下全部 `.py`，
   目标不存在时打印告警并记入 manifest 的 `missing_targets`。
8. **`copilot_live` 的人工抽检未做。** 脚本自带 5 项人工抽检清单（`copilot-live/copilot_live/MANUAL_REVIEW.md`），
   属人工项，不在本次范围。
9. **pre-commit 在一次真实提交上拦过一次。** 首次提交本目录时，钩子的兜底正则把两个驱动脚本
   （`run_gitleaks_check.sh`、`run_hooks_check.sh`，当时写有完整的假 key 字面量）当作密钥样式拒掉了
   （`hooks/real_commit_blocked.log`）。处理办法不是绕过钩子，而是把假 key 改成运行时由两段拼接，脚本里不再出现完整字面量。
   注意钩子的兜底正则不认 `gitleaks:allow` 行内标注——标注只对 gitleaks 本体有效。
10. **对外文档的用例规模数字已同步（P6-8 的可机改部分）。** `intro_doc/generate_intro.js`、`techdoc/generate_doc.py`、
    `提交资料/作品文档/README/README.md` 三处源里的 342→1122、19→49、32/35→100 个测试文件已更新（原文件备份在
    仓库外 `_review_scratch/p68_backup_20261221/`）；**二进制成品（作品介绍文档 docx/pdf、techdoc pdf）未重新生成**，
    需要时由负责人跑各自生成器。**未动的叙事口径**：三处源与核对清单里的「金标 17/17 gates」「judge 双 κ 0.856/0.928」、
    `D:\传智杯\答辩演讲稿-边讲边演.md` 的数字——当前事实是 20 项门禁 18 过（未过 2 项同一根因已登记）与判卷门禁未激活
    （等 100 条人工标注），怎么对外表述由负责人定稿。

## 三、复现

```bash
# 仓库根目录，Git Bash；约 20 分钟（嵌入吞吐约 8 分钟）
bash docs/acceptance/test-round-20261221/run_post_round.sh
GITLEAKS=<gitleaks.exe> BASE=<修复前的提交> bash docs/acceptance/test-round-20261221/gitleaks/run_gitleaks_check.sh
bash docs/acceptance/test-round-20261221/hooks/run_hooks_check.sh          # 会短暂暂存两个探针文件，跑完即清
api/.venv/Scripts/python.exe docs/acceptance/test-round-20261221/qa-latency/qa_latency.py \
    --db data/scholar.db --out docs/acceptance/test-round-20261221/qa-latency/qa_latency.json
# 用例结果回填（完整证据参数）
. docs/acceptance/test-round-20261221/backfill_args.sh
api/.venv/Scripts/python.exe scripts/build_test_report.py --backfill --dry-run $EV_ARGS
```
