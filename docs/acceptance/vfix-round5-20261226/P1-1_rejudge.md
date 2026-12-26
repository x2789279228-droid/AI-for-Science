# P1-1 离线复判 · 归档答案（旧/新判卷 × 旧/新金标）

- 生成时间：2026-12-26 11:55:47
- 归档：`D:\传智杯\scholar-agent\docs\acceptance\vfix-round4-20261225\final_eval`（auto / deep 的 `per_question` core_answer）
- 旧金标：`12655ffc` 的 `api/scripts/goldset_core.json`；新金标：`D:\传智杯\scholar-agent\api\scripts\goldset_core.json`（core-1.1.1）
- 旧判卷提示词：1.0.0；新判卷提示词：1.1.0；判卷模型：`qwen3.7-plus`
- 实际 LLM 判卷调用：180 次（旧判卷×旧金标用归档结果；新旧金标完全相同的题复用新判卷调用；新金标 kind≠answer 的题两格排除）

## 1. 分类判对率（每类带 n；n<3 标「样本过小，仅列示」）

### auto

| 类别 | n | 旧判卷×旧金标 | 新判卷×旧金标 | 旧判卷×新金标 | 新判卷×新金标 | 备注 |
|---|---|---|---|---|---|---|
| figure | 13/16 = 0.812 | 16/16 = 1.0 | 13/16 = 0.812 | 16/16 = 1.0 |  |
| figure_trap | 3/4 = 0.75 | 3/4 = 0.75 | 3/4 = 0.75 | 3/4 = 0.75 |  |
| formula | 6/8 = 0.75 | 7/8 = 0.875 | 7/8 = 0.875 | 7/8 = 0.875 |  |
| multi_hop | 7/8 = 0.875 | 8/8 = 1.0 | 7/8 = 0.875 | 8/8 = 1.0 |  |
| paraphrase | 10/11 = 0.909 | 11/11 = 1.0 | 10/11 = 0.909 | 11/11 = 1.0 |  |
| single_hop | 28/30 = 0.933 | 28/30 = 0.933 | 28/30 = 0.933 | 28/30 = 0.933 |  |
| table | 4/6 = 0.667 | 6/6 = 1.0 | 5/6 = 0.833 | 6/6 = 1.0 |  |
| temporal | 0/1 = 0.0 ⚠ 小样本 | 1/1 = 1.0 ⚠ 小样本 | — | — | 样本过小，仅列示 |

### deep

| 类别 | n | 旧判卷×旧金标 | 新判卷×旧金标 | 旧判卷×新金标 | 新判卷×新金标 | 备注 |
|---|---|---|---|---|---|---|
| figure | 12/16 = 0.75 | 15/16 = 0.938 | 12/16 = 0.75 | 15/16 = 0.938 |  |
| figure_trap | 3/4 = 0.75 | 3/4 = 0.75 | 3/4 = 0.75 | 3/4 = 0.75 |  |
| formula | 6/8 = 0.75 | 7/8 = 0.875 | 6/8 = 0.75 | 7/8 = 0.875 |  |
| multi_hop | 8/8 = 1.0 | 8/8 = 1.0 | 8/8 = 1.0 | 8/8 = 1.0 |  |
| paraphrase | 8/11 = 0.727 | 10/11 = 0.909 | 8/11 = 0.727 | 10/11 = 0.909 |  |
| single_hop | 28/30 = 0.933 | 28/30 = 0.933 | 28/30 = 0.933 | 28/30 = 0.933 |  |
| table | 5/6 = 0.833 | 6/6 = 1.0 | 6/6 = 1.0 | 6/6 = 1.0 |  |
| temporal | 0/1 = 0.0 ⚠ 小样本 | 1/1 = 1.0 ⚠ 小样本 | — | — | 样本过小，仅列示 |

## 2. 逐行翻转表（四格结果不全相同或金标有变更的题）

| profile | id | 类别 | 金标变更 | 旧判×旧金 | 新判×旧金 | 旧判×新金 | 新判×新金 | 新判卷理由 / 判卷失败 |
|---|---|---|---|---|---|---|---|---|
| auto | sh_zh_attn | single_hop | 否 | 部分 | 错 | 部分 | 错 | 候选回答详细描述了通用注意力、缩放点积注意力和多头注意力的计算过程，但完全未覆盖参考答案中关于自注意力（self-attention）及其通过常数次顺序执行操作连接位置这一核心要点。 |
| auto | tb_att_enfr | table | 是 | 部分 | 对 | 对 | 对 | 候选回答覆盖了关键要点 41.8，并指出了论文内部的不一致性，符合参考答案要求。 |
| auto | tb_gpt3_lambada | table | 否 | 部分 | 对 | 部分 | 对 | 候选回答准确包含了关键要点 76.2，且未违反禁止论断。 |
| auto | mh_roberta_changes | multi_hop | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确指出了移除 NSP 损失这一关键要点，并正确关联了句子采样方式（FULL-SENTENCES），覆盖了所有 key_points 且未违反 must_not_claim。 |
| auto | twin_09 | temporal | 是 | 部分 | 对 | 排除(kind=time_window) | 排除(kind=time_window) | 由于 key_points 为空且无 must_not_claim 限制，候选回答未违反任何禁止项，故判定为 correct。 |
| auto | fig_longformer2 | figure | 否 | 部分 | 对 | 部分 | 对 | 候选回答覆盖了参考答案中关于对比全自注意力与Longformer注意力模式的核心要点，且未违反禁止论断。 |
| auto | fig_udl_face | figure | 否 | 部分 | 对 | 部分 | 对 | 候选回答准确覆盖了关键要点“42块肌肉”，且未违反禁止论断。 |
| auto | fig_gpt3_icl | figure | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确提到了“上下文学习”，覆盖了核心要点 in-context，且未违反禁止论断。 |
| auto | fm_electra_mim | formula | 是 | 部分 | 对 | 对 | 对 | 候选回答给出的公式与参考答案语义等价，覆盖了 log p_G 和 i∈m 两个关键要点，且未违反禁止论断。 |
| auto | fm_electra_minimax | formula | 是 | 错 | 错 | 错 | 错 | 候选回答错误地声称 ELECTRA 使用极小极大（min-max）目标且生成器进行对抗训练以最大化判别器损失，这违反了参考答案中明确指出的“不是 min-max 极小极大目标”及“生成器以最大似然而非对抗方式训练”的核心事实。 |
| auto | par_xlnet_backbone | paraphrase | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确指出了 XLNet 的核心包含对 Transformer-XL 的集成，覆盖了关键要点。 |
| deep | sh_zh_attn | single_hop | 否 | 部分 | 错 | 部分 | 错 | 候选回答详细描述了注意力机制的具体数学计算步骤，但完全未覆盖参考答案中关于自注意力连接方式（常数次顺序执行操作）的关键要点。 |
| deep | tb_att_enfr | table | 是 | 部分 | 对 | 对 | 对 | 候选回答覆盖了关键要点 41.8，并指出了论文内部的不一致性，符合参考答案要求。 |
| deep | twin_09 | temporal | 是 | 部分 | 对 | 排除(kind=time_window) | 排除(kind=time_window) | 由于key_points为空且无must_not_claim限制，候选回答提供了相关且合理的背景信息，未违反任何约束，判定为正确。 |
| deep | par_gpu | paraphrase | 否 | 部分 | 错 | 部分 | 错 | 候选回答明确声称文档未说明较小变体的芯片数量，从而未能提供参考答案中要求的“8 NVIDIA P100 GPUs”这一关键信息，属于核心要点缺失。 |
| deep | fig_longformer2 | figure | 否 | 部分 | 对 | 部分 | 对 | 候选回答覆盖了全自注意力和Longformer注意力模式配置这一核心要点，并提供了更详细的子模式说明，未违反禁止论断。 |
| deep | fig_electra4 | figure | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确指出了ELECTRA与BERT的对比，覆盖了核心要点，且未违反禁止论断。 |
| deep | fig_udl_face | figure | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确提到了“42块肌肉”，覆盖了关键要点，且未违反禁止论断。 |
| deep | fig_gpt3_icl | figure | 否 | 部分 | 错 | 部分 | 错 | 候选回答虽然提到了few-shot等具体案例，但未明确提及核心要点“in-context learning”（上下文学习），导致关键术语缺失。 |
| deep | fm_electra_mim | formula | 是 | 部分 | 对 | 部分 | 对 | 候选回答覆盖了 key_points 中的 log p_G 和 i∈m，且公式结构与参考答案语义等价，虽存在符号命名差异（MIM, maxied），但未违反 must_not_claim 且核心数学表达正确。 |
| deep | fm_electra_minimax | formula | 是 | 部分 | 错 | 部分 | 错 | 候选回答在结尾错误地声称文档未说明最终的 min-max 形式目标，这与事实（及参考答案指出的非 min-max 性质）相悖，构成了核心信息的错误论断，尽管其主体公式正确。 |
| deep | trap_bart_noise | figure_trap | 否 | 部分 | 错 | 部分 | 错 | 候选回答违反了 must_not_claim，给出了未经图注或正文核对的具体数量（如“五种”、“3种”），尽管最终结论是未明确，但中间过程包含了禁止的论断。 |
| deep | par_xlnet_backbone | paraphrase | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确指出了XLNet以Transformer-XL为基础/骨干，覆盖了关键要点。 |
| deep | par_megatron_bert | paraphrase | 否 | 部分 | 对 | 部分 | 对 | 候选回答明确指出了3.9B这一关键要点，虽然额外提及了3.8B的不一致记录并表达了不确定性，但核心答案已覆盖且未违反禁止论断。 |

## 3. 翻转统计

- auto · old_judge_old_gold：n=84 · 判对=71 · 判卷失败=0
- auto · new_judge_old_gold：n=84 · 判对=80 · 判卷失败=0
- auto · old_judge_new_gold：n=83 · 判对=73 · 判卷失败=0
- auto · new_judge_new_gold：n=83 · 判对=79 · 判卷失败=0
- deep · old_judge_old_gold：n=84 · 判对=70 · 判卷失败=0
- deep · new_judge_old_gold：n=84 · 判对=78 · 判卷失败=0
- deep · old_judge_new_gold：n=83 · 判对=71 · 判卷失败=0
- deep · new_judge_new_gold：n=83 · 判对=77 · 判卷失败=0

