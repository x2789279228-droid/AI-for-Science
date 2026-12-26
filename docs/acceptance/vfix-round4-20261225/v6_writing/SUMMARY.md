# V6 · 长文可验证写作 —— 后端流水收口（2026-12-25/26，vfix-round4）

V6 收口四件事：**省调用**（每节「抽取论断 + 判定支撑」合并为一次调用；改写只做一轮
批量 + 本地复核）、**待核对清单**（D1 已拍板：改写后仍不支撑的句子移出正文单列）、
**断点续跑**（F4 已有，本轮补齐失败→resume 的桩测试与口径核对）、**评测集与脚本**
（goldset_writing.json 10 任务 + eval_writing.py --dry/--live）。前端（提纲确认 →
起草 → 每节状态与覆盖 → 导出 MD）已由 765ed4cc 完成，后端接口**只增不改**、前端无感。

## 1. 做了什么

| 件 | 内容 | 文件 |
|---|---|---|
| 合并校验 | `_check_section`：一次 `copilot_writing_check` 调用完成「拆原子论断 + 判 support(yes/partial/no)」（schema `_SectionClaimSpec/SectionCheckSpec` 自包含在 copilot.py——llm/schemas.py 不在改动范围）；本地零 LLM 补齐 L2 引文子串（只本地对齐，不做 LLM 重抽，如实标 `quote_status=unverified`）与 L3 数值（复用 `rag/verify.check_numbers` 同一函数）；诚实缺失声明（「X 未被报告」判 no）→ `absent`，不算未支持。调用失败 → `section_check_failed`，该节不产 coverage、不触发改写——不假装绿色 | `app/agents/copilot.py` |
| 一轮改写 | `_rewrite_batch`：所有未支持句**一次**批量调用（module 仍是 `copilot_writing_rewrite`）；本地复核：①改写句须有有效 [E#] 锚点 ②数值须在所引证据内（零 LLM）。过 → `supported + semantic_status=unchecked`（机械校验过、语义未复判——与 rag/verify 判卷缺席时的既有标注口径一致）；数值未过 → `needs_check` 黄标留在正文；仍无锚点 → 维持 unsupported 进待核对。**每节 LLM 预算 = 起草 1 + 校验 1 + 改写 ≤1 = ≤3**（验收线） | 同上 |
| 待核对（D1） | `_move_pending`：仍 unsupported 的句子**移出正文**（改写句精确移除 / 原句按句定位移除；定位不到不强删，`removed=false` + guardrail `pending_remove_missing` 如实标注）。每条带：原因码（rewrite_local_check_failed / rewrite_target_missing / no_evidence_anchor）+ 最近的证据编号（support 锚点优先，无锚点取相似度最高证据）。claims 保留原条目（status=unsupported + `pending_review=true`）——不算通过、也不静默丢弃 | 同上 |
| 导出 MD | `_pending_md`：待核对清单以 `### 待核对（未获证据支撑，已移出正文）` 附在每节后，逐句带原因/最近证据/已尝试改写。前端导出 content_md 原样生效 | 同上 |
| 篇幅目标 | 只增字段 `target_words`（WritingBody 可选 100–20000）：plan 落库进 outline，draft 提示词按节均摊（`篇幅目标：本节约 N 字`）；不传时提示词与旧版逐字节一致 | `copilot.py` + `copilot_routes.py` |
| 续跑 | F4 已就位（租约 409 / 15min 接管 / 每节落库 status=partial）；本轮核对口径并把测试桩迁到合并校验调用（第 3 节起草抛异常 → 前两节落库 → resume 字节一致、0 重复调用，API 级） | `copilot_routes.py`（未动语义）+ 测试 |
| 提示词钉版 | copilot.yaml 1.0.0 → **1.1.0**：新增 `system_copilot_section_check`（合并校验，含 strict 档）；钉住 `system_copilot_plan / system_copilot_section_v6 / system_copilot_rewrite` 内置文案（行为零变化，可审计） | `app/prompts/copilot.yaml` |
| 评测集 | 10 个写作任务（2–4 篇库内论文，题目/目标字数/要点变体，`authored_by: agent(design)`，basis 对回 goldset_core 条目） | `scripts/goldset_writing.json` |
| 评测脚本 | `--dry`（金标校验 + 桩模型跑通全流水，0 次真实调用）/ `--live`（`eval_gold._setup_isolation` 先于 import app；qa_logs 审计前缀归集调用数与每节耗时；**独立判卷**用未改动的 V1 总线路径 verify_artifact 对每节终稿重判，每节 +2 次调用单独计数）；指标：调用数/时延 p50 与最大/句子支撑率/待核对句数/要点覆盖率/每节状态/篇幅偏差；验收线逐条判定 | `scripts/eval_writing.py` |

**没有新增 settings 开关**（合并校验是写作节唯一语义校验、不受 `semantic_judge` 约束——
关掉它写作节就完全无校验；该开关继续管辖 answer 路径，行为已在 docstring 注明），
`.env.example` 无需新注释行。

## 2. 接口新增字段（只增不改，供前端对齐）

- `POST /api/copilot/writing/plan` 请求体：`target_words?: int（100–20000，可选）`；
- `GET /writing/{id}` / SSE final 的 sections[]：`pending_review: [{text, reason, evidence, rewritten, removed}]`（References 节无此键）、coverage 新增 `pending_review_n` 与 `rewritten_n`（旧键全部保留）；
- claims[] 条目新增 `pending_review / pending_reason / removed_from_body / rewritten / rewrite_attempted / semantic_status / quote_status / unverified_numbers`（可选，旧字段不动）；
- 校验失败的节无 coverage 键（前端 coverageLine 已按 null 兜底）。

## 3. 测试与离线数字

单测（0 次真实 LLM；`cd api && pytest`）：

```
tests/test_copilot_verify.py (14) + tests/test_writing_resume.py (6)
  + tests/test_copilot.py (26) → 46 passed
tests/test_routes_gaps.py 同跑 → 合计 60 passed
ruff（copilot.py / copilot_routes.py / eval_writing.py / 两测试文件）→ All checks passed!
```

覆盖：合并校验单调用且旧 llm_claims/judge 路径 0 次、一轮改写不循环、改写句本地复核
三态（supported+unchecked / needs_check / 待核对）、待核对迁移与「最近的证据编号」、
导出 MD 清单、check 失败诚实降级、缺失声明 absent、R# 白名单消毒、续跑字节一致
+0 重复调用（agent 级 + API 级）、并发租约 409、stale 租约接管、target_words 落库与
提示词注入、每节 seal（type=writing_section，不入论断图谱）。

--dry 离线数字（`eval_writing.json`，**合成数据 / 桩模型**——只证明金标结构、流水完整
与指标口径，不代表真实质量）：

- 10/10 任务跑通；每任务 13 次调用（plan 1 + 每节 3：起草/校验/改写各 ≤1），
  **每节调用 ≤3 达标**；每节状态 done 100%、每节证据 ≥3 比例 1.0；
- 正文口径自检未支持率 0.0（待核对 40 句全部成功移出）、引用覆盖 1.0、无效引用 0；
- 待核对路径（改写→本地复核不过→移出→清单）在 dry 桩下全程走通。

## 4. 证据等级

- goldset：`agent(design)`（设计标签；要点变体对回 goldset_core 已验条目，人工复核栏为空——不冒充人工）；
- --dry 数字：合成（桩模型），仅口径验证；
- --live 数字（未支持率/时延/篇幅/要点命中）：**待主控真跑**后才有；
- 独立判卷：复用未改动的 V1 总线（llm_claims→verify_claims），与流水的合并校验互为第二意见。

## 5. 验收线逐条判定（方针 V6 节末）

| 验收线 | 判定 |
|---|---|
| 独立判卷未支持率 ≤0.10（10 任务） | **待真跑**（--live + 独立判卷已实现） |
| 自检未支持率 ≤0.05 | dry 达标（0.0，合成）；**真值待真跑** |
| 引用覆盖 ≥0.90 | dry 达标（1.0，合成）；**真值待真跑** |
| 无效引用 0 | dry 达标（程序性复核消毒兜底）；真值待真跑 |
| 每节证据 ≥3 条比例 100% | dry 达标（1.0）；真值待真跑 |
| 篇幅目标 ±20% | **待真跑**（target_words 已进提示词，dry 桩稿不具代表性） |
| 续跑：第 2 节后杀掉，恢复后前两节字节相同、0 次 LLM | **达标**（单测/API 级桩测试覆盖：`test_kill_at_section3_resume_keeps_first_two_sections` 等，0 次真实调用） |
| 每节 LLM 调用 ≤3 | **达标**（流水结构保证：1+1+≤1；dry 实测每节 3） |
| 每节 ≤30s、整篇 ≤5min | **待真跑**（--live 按节计时已实现） |
| 人工看 3 份产出（结构/连贯/有据/有用 ≥3/5） | **待人工**——`draft_*.md` 10 份已存档本目录供评阅（dry 版为桩稿，人工评阅应基于 --live 产物重跑后） |
| 前端四态/覆盖卡/导出可用；e2e 绿 | 前端已完成（765ed4cc，不属本轮）；接口只增不改，`coverageLine`/`sectionBadge` 兼容新字段 |
| `writing_drafts` 迁移幂等 | F4 已达标（幂等 ALTER，旧行零变化，本轮未动） |

## 6. 缺口（不冒充，如实登记）

1. **全部真跑指标待主控执行**（见 §7 命令行）；--dry 的支撑率/要点命中/篇幅是桩值，无质量含义；
2. 人工 3 份评阅未做（需 --live 产物）；
3. 合并校验失败时该节无 coverage 且不触发改写（预算内的诚实降级）——若真跑出现较多
   `section_check_failed`，应回头查提示词/模型输出形状，而不是加调用；
4. 改写句本地复核过了也只标 `supported + semantic_status=unchecked`（一轮预算内不做
   语义复判）——「自检未支持率」因此天然偏低，独立判卷线（≤0.10）才是质量口径；
5. DOCX 导出仍未决策未引入（方针明确先决策不默认加）；
6. 合同测试 `test_import_surface_contract` 当前在共享工作区红：新增 `app.memory.graph`
   （tests/test_memory_conflict.py）与 `app.textutil`（scripts/audit_memory_write.py）——
   均来自 V8 记忆冲突工作流的未提交文件，**与本轮无关**（本轮新增文件的 app.* 导入
   全部已在金样并集内）；
7. 跨节一致性仍只标记不合并（`check_cross_section` 未动，方针口径）。

## 7. 真跑命令行（主控执行；cd api 后）

```bash
cd api
TMPDIR=/d/传智杯/scholar-agent-perf-closeout/data-scratch/tmp TEMP=$TMPDIR TMP=$TMPDIR \
PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -X utf8 scripts/eval_writing.py \
  --out ../docs/acceptance/vfix-round4-20261225/v6_writing_live --live
# 省每节 2 次判卷调用（跳过独立判卷）：加 --no-independent
```

（隔离库由脚本内 `eval_gold._setup_isolation` 建在 --out 目录下，先于 import app。）

## 8. 复现单测

```bash
cd api
TMPDIR=/d/传智杯/scholar-agent-perf-closeout/data-scratch/tmp TEMP=$TMPDIR TMP=$TMPDIR \
PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -X utf8 -m pytest -q -p no:cacheprovider \
  tests/test_copilot_verify.py tests/test_writing_resume.py tests/test_copilot.py
```
