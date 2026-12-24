# V9 · 译文保真与句级对齐 —— 确定性层落地（2026-12-24）

纵向拓展方针 V9 的本轮增量：check_fidelity / align_sentences / check_term_consistency
（纯规则零 LLM，≤20ms/块）+ 翻译流水内嵌 + translations 迁移。**50 对块级金标 /
100 对句级对齐标注轮、SSE fidelity 事件、阅读器句级联动/术语卡、导出报告未做**
（缺口登记）。

## 1. 落地内容

| 件 | 内容 |
|---|---|
| check_fidelity | 数字多重集（引用标记 `[n]` 数字排除，引用计数单独查；全角归一/千分位剥除）、否定出现性（ZH 标记计数 vs EN 词界标记计数）、实体集合（arXiv id/DOI/带连字符型号/数量级 token）、引用计数、术语覆盖 → warnings[{code,detail,severity}] + fidelity_ok（无 high）。**不阻断交付**（format_ok 仍只管占位符——V9 注意事项） |
| align_sentences | 标点切分 + 顺序贪心，**不强行 1:1**：pairs[{src,dst,confidence}]（长度比×数量差联合置信度）+ unmatched_src/dst（阅读器人工纠正依据） |
| check_term_consistency | 逐块术语表命中→译法在场检查；报覆盖率与缺失清单（缺术语≠错误） |
| 流水内嵌 | `_one` 在 restore 后跑 fidelity+alignment，_store 落 fidelity_json/fidelity_ok/alignment_json |
| 迁移 | translations +3 列（幂等 ALTER；旧行 NULL=未测，如实口径） |

## 2. 测试（8 例，0 次 LLM）

干净对通过 / 数字丢失 high / 否定翻转 high / 实体丢失 high / 引用计数 medium
（不清 fidelity_ok）/ 术语缺失 medium / **性能 ≤20ms/块**（1500 字双检查断言）/
对齐不强行 1:1（3↔2 句 → 2 pairs + unmatched_src）。
既有翻译回归 22 passed（缓存/占位符/术语路径零变化）。

## 3. 已知缺口

1. **50 对块级金标 / 100 对句级对齐标注轮未做**——检出能力（P/R ≥0.80/0.70、
   数字保留 ≥0.98 等）的真值评测待标注，现仅「检出示例」单测；
2. SSE fidelity 事件与导出报告未做（fidelity_json 落库已可查）；
3. 阅读器句级悬停联动、术语卡（覆盖率/冲突展示）未做——对齐数据面已落库；
4. 中文数字（「八」vs「8」）归一化未实现（方案：先做阿拉伯数字，中文数字另议——
   如实按方案范围执行）；
5. 延迟实测仅单测断言（合成 1500 字），真实块分布待生产数据。

## 4. 复现

```bash
cd api && python -m pytest tests/test_translate_fidelity.py -q
```
