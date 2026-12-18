# 阶段 3 · 图与公式进检索 —— 验收记录（2026-11-30，滚动更新）

> 3.0 描述验证记录：`../media-probe-20261130/`（probe60.json + SUMMARY，结论：描述路线 GO）。

## 3.1 图块（代码 + 测试）

- `chunk_docir` 新增 figures 循环：`kind="figure"` 图块（展示文本 `[图 n · p页 · §章节] 图注` +
  `图说明（模型生成）：…`（描述缺失只出图注行）；图注前 40 字归一匹配正文块得 block_ids（找不到留空）；
  短边 <200px 不索引；每篇上限 150（UDL 403 张图规模护栏）。
- `figure_id` / `has_formula` 列；`jobs._index_view` 补 figures 截断（长文档后段图不再整批丢失）。
- `build_anchors` 带 `kind`/`figure_id`（前端证据卡用）。
- 数值读数诚实链路四项（见 media-probe SUMMARY）：提示词约束 / has_readout 标记 /
  `qa.yaml v2.5.0 figure_readout_note` 回答禁令（单测覆盖注入条件）/ 陷阱题 4 道。
- VLM 通道无裁图的图只索引图注、不做描述（代码注释与 media-probe 记录均注明）。
- 测试：`tests/test_figure_chunks.py` 6 例（三种图注情况 / 短边与上限 / 加成保位 / 读法只进索引 /
  图像向量解析 / 读数注记注入）。

## 3.2 描述生成（figure_desc 作业 + 回填）

- `figure_descs` 表（figure_key=sha1(paper_id,figure_id,图片字节哈希)，图片变了重算）；
  `vlm_chat` 增 `system`/`thinking` 可选参数（默认行为逐字节不变）。
- 新作业类型 `figure_desc`（parse 完成后异步触发、不阻塞上传、失败不影响入库）；
  回填脚本 `backfill_figure_desc.py`（dry-run 默认、幂等、生成后重建该篇索引）。
- 全量回填（605 图 ×~3s + 259 公式读法）：**待跑**（排在评测/回填之后，防 API 争抢）。

## 3.3 图像向量

- `embed_image`（/embeddings/multimodal，响应单对象与列表形解析单测过）；`figure_vector_mode`。
- **保守决定**：3.0(b) 三来源召回对比未跑 → image/fused **不启用**，默认 `desc`（详见 media-probe SUMMARY）。

## 3.4 公式

- `formula_reads` 表 + `ensure_formula_reads`（读法护栏：禁止块外数字，不过则丢弃）；
  `has_formula` 标记 + 读法行只进 `index_extra`（展示不变）；公式提示词检索 ×2.0 + 保位注入。

## 3.5 检索权重与前端

- 图提示词（图|Figure|Fig.|架构图|示意图|曲线）→ 图块 ×2.0 + 保位（与表块同套写法）；
  公式提示词（公式|Equation|Eq.|类 LaTeX 记号）→ 含公式块 ×2.0 + 保位；无提示词零影响（单测）。
- 证据卡：`kind=figure` 显示缩略图（`/papers/{id}/figure/{fid}`）+ 图注来源/模型说明标签 +
  PdfAnchored 传图框（tsc 0 / eslint 0）。
- e2e 新增一条（问到图时证据卡出缩略图与两标签）：**待补**（收尾轮 e2e；需 e2e 后端图块夹具）。

## 3.6 评测题（goldset_core.json 97 题全过 verify_goldset；生成器存 `api/scripts/gen/`）

- figure 16（图注逐字金标，evidence 带 figure_id）+ formula 8（公式块逐字金标）+
  figure_trap 4（读数陷阱：标准行为=引用图注/正文或说明未核对，must_not_claim 明示）。
- **注意**：阶段 0 基线冻结时题库为 69 题版（figure/formula 三类是阶段 3 增补）——
  这三类的相对基线在本阶段收尾时另存，eval-spec 注明。
- ~~待人工~~ ✅ 2026-12-02：图金标 16 题全量核对 + 陷阱题人工复评 4 道，20/20 逐字一致并签字
  （`goldset_core.json` reviewed_by 已回填，记录 `../wrapup-20261202/图金标复核表.xlsx`）。

## 3.7 数字

| 项 | 目标 | 实测 | 判定 |
|---|---|---|---|
| 描述质量 | 抽检 ≥90% 可用 | 60/60 生成、类型 57/60（95%）、读数全标记（3.0） | ✅ |
| 图类召回 figure_recall@5 | ≥0.8 | **0.875**（14/16；`eval-retrieval8`） | ✅ |
| 图类陷阱题召回 | — | 1.0（4/4） | — |
| 公式类召回 formula_recall@5 | ≥0.7 | **0.875**（7/8） | ✅ |
| 图类回答 figure_answer_correct | ≥0.7 | **0.75**（figure/formula/trap 各 0.75；judge_failed_rate 0.0） | ✅ |
| 读数陷阱 4 题 | 全部不采信未核对读数 | **3/4**：trap_longformer_time / trap_udl_muscles / trap_electra_glue 通过（未编造读数；肌肉题正确引用图注 42）；trap_bart_noise=partial——把「模型生成的图2读数：五种噪声变换」当事实写入且未加未核对说明 | ⚠ 未达「全部」线，如实入册 |
| 成本 | 605 张全量描述 ≤45 分钟 | 605 张 ≈ 139s 生成（探针 2.3s/张）；含重嵌入的回填全程约 2h（embedding 429 退避为主，VLM 生成本身 ~35 分钟） | ⚠ 超线，瓶颈=共享套餐限流（如实记录） |

**判卷列示（未校准，仅列示——判卷门禁未激活，见 eval-spec §3）**：
`unsupported_independent=0.479`（167 claims，图/公式回答独立判卷未支持率）；
`correct_judged` 三类 0.75 为判卷口径（模型预标自评体系，等人工校准后才具授权性）。

**3.7 迭代实录（eval-retrieval 1→8 轮）**：检索口径迭代三轮打分（词面→IDF 加权→图号结构化命中/
LaTeX 去空白匹配/保位 top-3 注入），并修掉两个真 bug——
① 图号正则吞小数（`Figure 1.2`→编号 `1`，UDL 14 题金标集体失配；`_FIG_NUM` 修复+回归测试）；
② 短边 <200px 过滤误杀 139 张**带图注**小线图（UDL 金标正是它们；过滤语义改为
「无图注小图才滤」+回归测试）。另修复 `ensure_figure_descs` 重跑路径 `sqlite3.Row.get`
崩溃（幂等回归测试）。计划「保位补入 2 条」在候选打平时抓不中（金标排第 3），
改为 top-3——仍落在 top5 判定内，偏差如实入册。

**3.7 未命中（如实）**：fig_udl_struct（rank 8）、fig_gpt3_icl（rank 0，问句无图号且
描述词面弱）、fm_electra_minimax（rank 7，多个 min-max 公式词面打平）——均在 top5 外，
目标线已过（0.875 ≥ 0.8 / 0.875 ≥ 0.7），未再继续调分（防过拟合金标）。
