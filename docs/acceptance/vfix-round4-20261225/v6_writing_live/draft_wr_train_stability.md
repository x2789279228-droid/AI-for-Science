# Transformer 训练稳定性：学习率预热与归一化位置

## Introduction

Transformer 训练通常依赖精心设计的学习率预热阶段以保障早期稳定性[E1]。该机制通过在初始化阶段抑制输出层附近参数的大梯度更新，避免优化发散[E1][E3]。归一化位置同样影响梯度行为：Post-LN 在残差块间放置层归一化，导致初始化时输出层附近梯度幅值偏大[E1]；而 Pre-LN 将归一化置于残差块内部，使梯度在初始化阶段保持良好尺度[E7]。现有研究尚未明确区分两种架构对预热的依赖差异，Pre-LN 仍被沿用预热策略[E2]。


### 待核对（未获证据支撑，已移出正文）
- 本研究旨在揭示为何归一化位置的改变会显著影响预热长度与训练崩溃风险之间的关系。（原因：正文未定位到原句，改写未能落地；最近证据：E1）

## Method

### Method
量化指标包含初始化阶段各层梯度范数、激活方差与损失震荡幅度，其中梯度范数通过分层统计与跨规模对比刻画梯度分布特征[E4]。基于实验观察提出简化耦合模型：Post-LN输出层梯度期望偏大，需预热抑制大学习率引发的不稳定；Pre-LN梯度分布更平稳，可安全移除预热阶段[E2][E7]。


### 待核对（未获证据支撑，已移出正文）
- 采用控制变量实验设计，固定模型规模与优化器配置，仅切换归一化位置（Pre-LN/Post-LN）与预热长度，独立测量二者对训练稳定性的影响。（原因：改写后仍无有效证据锚点；最近证据：E3）〔已尝试改写：「采用控制变量实验设计，固定模型规模与优化器配置，仅切换归一化位置（Pre-LN/Post-LN）与预热长度，独立测量二者对训练稳定性的影响。」，仍未过本地复核〕

## Experiments

### 4. Experiments
We compare Pre-LN and Post-LN Transformers under matched base configurations. Post-LN BERT requires 10k warm-up steps with lr_max=1e-4, while Pre-LN BERT can train without warm-up from 3e-4 [E1]. Post-LN diverges at 3e-4 without warm-up, confirming gradient-scale sensitivity [E1]. Gradient-norm plots show Pre-LN layers remain better behaved than Post-LN [E4]. Downstream curves indicate Pre-LN without warm-up reaches comparable validation loss and BLEU with less tuning [E8].

## Conclusion

本研究通过均值场理论揭示了Transformer训练中学习率预热与归一化位置的核心关联：Post-LN架构在初始化时输出层附近参数梯度幅值过大，直接采用大学习率会导致训练不稳定，预热阶段通过逐步提升学习率缓解了该问题[E1][E8]。Pre-LN架构的初始化梯度行为更优，可安全移除预热阶段，在IWSLT14德英翻译等任务上取得与Post-LN相当的性能[E5][E6]。该结论为实践者提供了明确的架构选择指导：若需简化超参数调优流程，可优先采用Pre-LN架构以摆脱对预热策略的依赖[E2]。


### 待核对（未获证据支撑，已移出正文）
- 在更大规模模型或视觉、语音等其他模态上的稳定性规律仍需进一步拓展验证（原因：改写后仍无有效证据锚点；最近证据：E7）〔已尝试改写：「在更大规模模型或视觉、语音等其他模态上的稳定性规律，仍需进一步拓展验证。」，仍未过本地复核〕

## References

（正文暂未引用任何白名单文献）