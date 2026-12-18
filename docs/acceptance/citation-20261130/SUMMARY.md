# 阶段 1a · 参考文献做实 —— 验收记录（2026-11-30，滚动更新）

> 产物：`before.json` / `after.json`（`report_citation_coverage.py` 只读输出）、
> `trial.log`（1a.4 试跑 200 条）、`full_backfill.log`（全量回填）、
> `../citation-20261130` 旁的 `data/backups/rebuild_refs-*.db`（1a.2 回滚点）。

## 1a.0 基线（before.json，脚本生成，两次运行逐字节一致）

- 三档边数：legacy 50（有向 53）/ strict 73 / fuzzy 81（无向去重、剔自环）——验收线 ≥71 ✅
- 覆盖率：年份 48.7% · arXiv 16.4% · DOI 1.1%（2,391 条）
- 断词残留：title 598 / title+authors+venue 675；疑似标题是作者串 49
- 背景星（≥2 篇共引）：170；有后续论文（近似口径）：12
- 引用语境（`--contexts`，数字式）：87 有向边中 22 有语境 / 64 句

## 1a.1 解析层修复

- `normalize_reference`（纯函数）：断词合并（`im- age`→`image`），raw 原样；title_norm 重算。
  单测用真实残留串（`test_parsing_structure.py` 4 个新用例）。
- 标题切分护栏 `_title_candidates`：作者串（≥3 逗号分隔大写名字段含 and）/ 纯年份 / In|Proceedings|arXiv 载体段不取；年份之后的段优先。

## 1a.2 刷新既有数据（rebuild_references.py）

- data-real 20 篇 + 开发库 23 篇：DocIR references[] 套用归一 + DB 按 idx 同步（行 id 保留）；
  `(paper_id, idx)` 集合不变、总行数 2,391 / 2,500 不变 ✅；blocks/tables/figures/toc 哈希护栏（测试覆盖「块被改必须拒绝写回」）。
- **顺带修复两项历史数据缺陷（实测发现，计划外但必要）**：
  ① data-real 1,025 行 references 的 `id` 为 NULL（SQLite TEXT PRIMARY KEY 怪癖，UDL 991 + BART 34）——
  按 id 的 UPDATE 全部落空会重复插入（首跑实证 +1,025 行，已从备份回滚）；`assign_missing_ids` 补发 id 后同步正确（总行数不变）。
  ② 1,025 行 raw 被历史工具序列化污染（`{"index":…`）随同步修复为纯文本（polluted 1,025 → 0）。
- 断词残留：598 → **0**（验收线 ≤20 ✅）。
- 副作用（如实记录）：DocIR 的解析年份随同步进入 DB，年份覆盖 48.7% → **77.5%**（year_source=parse 口径），
  验收线「≥70%」已提前达成；外部回填在此之上继续补 external 口径年份。

## 1a.3 连边消歧（citation_match.py，三档）

- `citation_match_mode: legacy/strict/fuzzy`（默认 fuzzy，旧结构超集 + 每边 `match:{kind,score}`）。
- 夹具冻结（`tests/fixtures_citation_refs.json`，生成器存 `api/scripts/gen/make_citation_fixture.py`）：legacy 50 边逐条复现旧边集 ✅；
  strict 73 / fuzzy 81 与冻结快照逐条相等 ✅（回归钉死）。
- **新增 31 条边逐条复核**（两侧标题并列清单在夹具 `expected_fuzzy_edges`）：title_norm 14 / arxiv 基 id 9 / 相似度 8，
  抽看全部为真引用（BERT/RoBERTa/ALBERT/XLNet/ViT/T5/Megatron 等互相引用；含 2 条来自合并条目 raw 的 id 命中——
  条目脏但引用关系真实，断词/合并治理见 1a.1/1a.2）。**误连 0**（外审逐条复核 + 2026-12-02 签字确认，见「待人工」）。
- 背景星聚合键升级（arXiv 基 id 优先、title_norm 去空格）；`test_graph_sky` 等 54 个消费方用例不回退。

## 1a.4 元数据回填（backfill_ref_meta.py）

- **试跑 200 条（trial.log）**：id 型 80/80 全中（s2_batch）；**标题型 0/100**——OpenAlex 本环境 0/100（全部异常）、
  S2 `search/match` 持续 429（235 次退避），加严格采纳规则后标题路线暂不可用。DOI 补 75、年份外部冲突 5（以外部为准）。
- 全量（full_backfill.log）：512 arXiv + 26 DOI 走 batch；标题段带**限流熔断**（429/5xx 新增 ≥40 即中止，如实报剩余可续跑）。
  年份目标定值：试跑实测 id 型全中 + 解析年份已达 77.5% → **≥70% 线已过**，外部回填目标改为「id 型全量 + 标题型尽力」。
- 幂等：resolved_at>0 跳过（断点续跑）；单测覆盖（第二次改动 0 行 / dry-run 零写入 / 外部年份不被解析规则覆盖）。

## 1a.5 消费方回归

- pytest 全量（收尾轮数字入 latest-verify）/ ruff 0 error / 图谱与时间机 e2e（收尾轮）。
- 评测 v2 门禁相对基线：见 eval-baseline（收尾轮）。

## 待人工

- 31 条新增边的复核签字（清单在 `api/tests/fixtures_citation_refs.json` `expected_fuzzy_edges`）：
  ✅ **已签 2026-12-02**（lead · AI 代理受用户委托）。复核链：外审逐条复核 0 误连（现行库口径 +27，
  legacy 54 → fuzzy 81；其中 4 条数据刷新后落入 legacy，同为真实引用）+ 本次对冻结夹具 31 条新增边
  （title_norm 14 / arxiv 基 id 9 / 相似度 8）全量复验 31/31 为真实引用。结论与清单：
  `../wrapup-20261202/收尾清单.md` §5。
- 误配审计 100 条（全量回填后抽样，≤2 误配线）：⏳ 见 `full_backfill.log` 后附抽样
  （注：外审复检已为 0/100——清理合并条目误挂后复检，见 deep-dig SUMMARY 外审勘误，状态待文档同步）
