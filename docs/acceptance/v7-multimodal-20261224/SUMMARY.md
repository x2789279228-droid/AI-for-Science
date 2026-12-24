# V7 · 多模态证据校验 —— cell 级溯源 + 引文修正 + 读数护栏（2026-12-24）

纵向拓展方针 V7 的本轮增量（**非检索**——视觉检索通道四次 A/B 不过线，保持关闭）：
表格 cell 级引文修正与溯源、读数程序化护栏、锚点透传。**compare_cell_quote 门禁
复算、30 cell 金标、前端证据卡/PdfAnchored cell 高亮未做**（缺口登记）。

## 1. 落地内容

| 件 | 内容 | 文件 |
|---|---|---|
| 引文修正 | `strip_table_prefix`：剥表格 chunk 合成前缀（`[表格 t…]`/「上文：」行）→ 纯表体——compare 格 quote 不再带前缀（`compare_cell_quote` 门禁 0.78 的败因口径）；**修正引文与测量定义，不放宽门禁** | `app/parsing/tables.py` |
| cell 溯源 | `find_cell`：特征词匹配**表头列** → 命中列首个有值数据行 → (row, col, cell_text, row_text)；quote=原行文本（逐字子串），cell_row/cell_col/cell_text 落格；表头无命中回退表体 + 如实标 `cell_anchor_fallback`（不假装精确） | `tables.py` + `agents/tools/impls.py` |
| 锚点透传 | build_anchors 下发 cell_row/cell_col/cell_text/cell_anchor_fallback（前端 cell 高亮数据面） | `app/rag/answering/compose.py` |
| L2 cell 校验 | verify 的 `_support_evidence_text`：表格 chunk 剥前缀后算覆盖；support 自带 cell_text（compare 格级）时按 cell 文本校验 | `app/rag/verify.py` |
| 读数护栏 | `figure_readout_guard`（纯规则零 LLM）：答案数字 ∩ 被引图块读数（图说明段）−（图注/正文 ∪ 其他被引块）→ `readout_guardrail:n` + 含该数 claim 降 needs_check（状态机不越级）；图注佐证不触发（不误杀） | `app/rag/verify.py` + responder 接线 |
| 过程 | 变量遮蔽 bug：parse_md_table 返回值覆写外层 `rows`（测试当场抓住）——改名 t_head/t_rows 修复 | impls.py |

## 2. 测试（7 例，0 次 LLM）

- 前缀剥离（表体保留、前缀/上文剔除）；表头列定位（BLEU 列 → 27.3/Base 行）；
- align_dimension 表格格引文=原行文本无前缀 + cell 字段落格；回退路径标 fallback；
- 读数护栏：未佐证读数触发（31.7 → needs_check + unverified_readout）；
  正文佐证不触发；图注佐证不触发。

## 3. 已知缺口

1. **compare_cell_quote ≥0.8 复算未做**：需全量评测轮（4.5h）——口径修复已就位，
   下次全量轮验证（验收线：最新全量轮 ≥0.8）；
2. **30 cell 金标（anchor 精度 ≥0.90）未标注**；
3. **compare_gold_cell_acc / figure_trap ==1.0 复测未做**（同 1）；
4. 前端证据卡（缩略图+来源标签+查看原文）与 PdfAnchored cell 高亮未做——
   数据面（锚点字段）已就位；
5. 图证据卡「来源标签（图注/模型读数/正文）」需要 hit 级来源标注——has_readout
   已在 figure_descs，前端接线待做；
6. p50 +≤5% 与 recall/MRR 不变：cell 修正为引文路径改造、无新检索通道（结构性
   满足），数值待全量轮。

## 4. 复现

```bash
cd api
python -m pytest tests/test_table_cell_anchor.py -q
python -m pytest tests/contract/ -q
```
