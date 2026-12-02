# 阶段 1b · 出向引用意图 —— 验收记录（2026-11-30）

> 阶段定义：`docs/深挖工程-总方案.md` §3（1b.1）；入向演变（1b.2）按规模闸门**挂起**
> （重启条件：库内有引用语境的边 ≥ 100 或语境 ≥ 300 句，`report_citation_coverage.py
> --contexts` 每新增 50 篇复测；当前 22 边 / 64 句【数字式口径】）。

## 交付物

| 项 | 位置 | 状态 |
|---|---|---|
| 意图五档分类（同一次 LLM 调用替换旧三档输出） | `app/agents/insights.py` `classify_citations`；`prompts/insights.yaml` `system_intent`（v1.2.0） | ✅ |
| 旧三档由意图映射（uses/compares/critiques→substantive）+ `_CLASS_WEIGHT` 按意图取权 | `insights.py` `INTENT_TO_CLASS`/`_INTENT_WEIGHT` | ✅ |
| 规则兜底补线索词（we compare / outperforms / following / adopt / limitation of / unlike…） | `insights.py` `_rule_intent`（`_rule_class` 保留兼容） | ✅ |
| 落库 `citation_intents`（(paper_id, idx, prompt_version) upsert，取代 600s 缓存过期重算） | `db.py` SCHEMA + `classify_citations` 读写 | ✅ |
| 阅读器 References 面板意图标签 | `web/app/reader/[id]/page.tsx` 意图 chip + `ref-quality` 接口 `intent` 字段 | ✅（tsc 0 错） |
| `/graph` 边权按意图取 | 边权走 `_INTENT_WEIGHT[intent]` | ✅ |
| 预标金标 120 句（分层） | `api/scripts/citation_intent_gold.json`（`prelabel_source: 模型预标`，`reviewed_by` 留空） | ✅ |

## 数字（脚本生成）

- 语料引用语句扫描：1,572 句 → 分层抽 120（`build_intent_gold.py`，LLM 预标 120 / 规则兜底 0）。
- 落库复用：同 prompt_version 第二次分类 **0 次 LLM 调用**（`test_citation_intents_persisted_and_reused`）；
  对应方案「重复调用 −80%」口径——过去 7 天开发库 `cite_classify` 1,644 次多为过期重算，现在每个版本 1 次。
- 测试：`tests/test_insights.py` 26 过（含意图线索词 + 落库复用新增 2 例；三个原分类用例不回退，
  mock 适配新查询与意图契约）。

## 待人工（不代劳，方案 0.5）

| 项 | 量 | 状态 |
|---|---|---|
| `citation_intent_gold.json` 盲审复核 | 120 句 | ✅ 2026-12-02 人工盲审 120/120（`human_intent` + `reviewed_by` 已回填） |
| macro-F1 ≥ 0.70 / κ ≥ 0.60 验收 | — | ✅ 人工 vs 模型预标：一致 111/120，**macro-F1=0.744、κ=0.897** 双线达标 |
| e2e「参考文献面板出现意图标签」 | 1 条 | ⏳ 随收尾轮 e2e 一并补（前端 chip 已落） |

## 已知限制

- 落库为条目级（首条提及的意图）：同一条引用的多处提及在**复用**时共享该意图（新算时逐提及独立）。
- macro-F1 对模型预标的自评是循环口径，已如实标注；授权性结论必须等人工复核。
