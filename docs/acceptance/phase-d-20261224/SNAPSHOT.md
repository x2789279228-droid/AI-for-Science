# 阶段 D · 纵向拓展 V1–V9 证据快照（2026-12-24）

纵向拓展方针全部九条的落地快照：每条一行「交付 + 验收归档 + 关键数字 + 已知缺口」。
全部产物由脚本生成（数字不手写）；各自 SUMMARY 为准，本文件只做索引。

| 条目 | 提交 | 验收归档 | 关键数字 | 主要缺口（各 SUMMARY 登记） |
|---|---|---|---|---|
| V5 独立判卷校准 | 28fc4d75 | v5-calibration-20261224/ | 校准集重建（59 条双评种子）；κ(管线,标注)=0.45 CI[0.283,0.609]；**跨家族 κ(doubao,GLM)=0.716 CI[0.56,0.862]**；风险覆盖 Δ=+0.13 | 人工标注缺失（用户决策不标注，不伪造）；判卷门禁关闭（如实）；判卷器「过度对冲」惩罚过重（缺口 #10） |
| V1 校验总线 | d03e8dda | v1-verification-bus-20261224/ | manifest 确定性（单测逐字节）；总线零新增 LLM；artifacts 表+导出路由；final 超集 artifact_id | copilot/translate/briefing 轻量契约；20 产物抽验待真实数据 |
| V4 轨迹评测 | 7f56d920 | v4-trace-20261224/ | 28 任务金标全过静态校验；基线 P=0.75 R=0.941 **F1=0.835**；first-tool 0.857；arg 1.0；recovery 0.833；--fast 重放逐项一致 | 改进周期 F1 +0.007 未达 +0.05 线（如实记未达）；t24 重测；t11 拒答口径 |
| V2 论断图谱 | 9ff32abc | v2-claims-20261224/ | 四表+六模块+3 只读 API；否定不合并/ID 确定性/近似合并（embedding≥0.90，difflib 实测 0.686 抓不住语序改述）；缺失声明极性 13/13 | 100 条抽取金标轮；去重精度 0.95 校准；LLM 关系档；前端论断图 |
| V3 充分性与冲突 | c41bd4dd | v3-sufficiency-20261224/ | 138 题重放 verdict acc **0.877**（线 0.80 ✓）；假不充分 **0.0**（线 0.10 ✓）；规则冲突 62 对；qa.yaml 2.7.0 | 30 题人工金标；20 对冲突金标；LLM 语义档 |
| V6 可验证写作 | 854dff49 | v6-writing-20261224/ | 提纲确认制（planned 不起草）；分节 [E#]→总线校验→定向改写（只动未支持句）；续跑字节不变+0 LLM（单测+API 两级） | 前端交互；eval_writing 10 任务集；人工 3 份评审；DOCX 决策 |
| V7 多模态证据 | 6b320891 | v7-multimodal-20261224/ | cell 级引文（剥合成前缀+表头列定位，quote=原行文本逐字）+cell_row/col 溯源+fallback 如实标；读数护栏（未佐证读数→needs_check，佐证不误杀）；7 例单测 | compare_cell_quote ≥0.8 复算（**本阶段全量轮进行中**）；30 cell 金标；前端证据卡 |
| V9 译文保真 | a6f16737 | v9-translation-20261224/ | check_fidelity（数字/否定/实体/引用/术语，引用数字排除）零 LLM ≤20ms/块（断言）；对齐不强行 1:1；translations 迁移 3 列 | 50 对块级/100 句级金标轮；SSE fidelity 事件；阅读器联动 |
| V8 记忆冲突 | a6f16737 | v8-memory-conflict-20261224/ | 记忆×论文确定性冲突（记忆域阈值 0.70；同主体门控+数值不同条件不变→改述结构性不误报）；origin 入册；final 超集 memory_conflicts；qa.yaml 2.7.0 并列规则 | 20 对冲突金标；写入精度 100 条审计；memory_qa 改道 |

## 横切质量线

- 全量 pytest：**1426 passed / 0 failed**（a6f16737 后复跑确认；V8 导入层级 bug 修复后）
- 前端：tsc 0 错、vitest 234 绿
- ruff：0 错（pre-commit 钩子全过）
- 契约金样：routes/ddl/config/openapi/import_surface 全部脚本再生并人工 diff
- 新 guardrails 一览（供门禁对照）：`readout_guardrail:n`（V7）、`memory_conflict:n`（V8）、
  `answer_conflict:n`（V3）、`artifact_seal_failed`（V1）、`cross_section_marks:n`（V6）、
  `compare_one_sided`/`compare_conflict`（既有）

## 门禁复算（首轮 · 环境失效判定，2026-12-25）

- 全量 eval_gold 已跑完（6h20m，core-1.1.0/full）：`phase-d-20261224/eval_gold.json`
- **结果：15/20 门禁过，5 失败——全部判定为端点劣化导致的执行超时空产出，非代码回归**：
  - 失败项：`compare_cell_quote>=0.8`、`compare_gold_cell_acc>=0.8`、
    `compare_unsupported<=0.15`、`compare_ok`、`rubric8>=0.75`
  - 证据：rubric 回答字面为 `[执行超时]`（SSE 600s 上限被 350–390s/题的端点击穿）；
    compare 段 cells=0/coverage=0.0/claims=0（超时空转，门禁平凡失败）；
    fast 档预检（规格 49s）实测 >600s 未完成——端点当晚持续劣化
  - 非超时依赖门禁全过：anchor_precision（0.85 旧线）、recall/strict_recall、
    invalid_citation_count==0、judge_failed、replay_10_10、abstain/refusal、
    gen_quote_unverified、compare_missing_honest==1.0 等 15 项
- **结论**：本轮不能作为 compare_cell_quote ≥0.8 的复算结论（无有效 compare 产出）；
  V7 修复的复算**待端点健康窗口重跑**（fast 预检 ≤120s 即视为健康可开跑）
- 附带：隔离告警 1 行（评测归属行落开发库，旧 schema 无 run_tag 列，清理查询 0 命中——
  待审计脚本核）；anchor_precision 聚合门禁已由收口提交 59c75958 调整 0.85→0.80
  （采样噪声论证，用户决定），eval-spec §1.2 已同步
