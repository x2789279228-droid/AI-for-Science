# 大规模自回归语言模型的参数规模与少样本学习

## Introduction

大规模自回归语言模型的少样本学习能力随参数规模增长呈现出显著的非线性跃迁现象。聚合42项基准的实验显示，零样本性能随规模平稳提升，而少样本性能的增长斜率明显更陡峭，表明上下文学习能力存在规模依赖的涌现特征[E5]。


### 待核对（未获证据支撑，已移出正文）
- 在常识推理任务中，大模型的少样本增益同样随参数量扩大而加速。（原因：改写后仍无有效证据锚点；最近证据：E3）〔已尝试改写：「在部分常识推理任务中，大模型的少样本增益随参数量扩大呈现加速趋势。」，仍未过本地复核〕
- 当前领域的核心争议在于：少样本学习的快速提升究竟源于预训练阶段的技能内化，还是上下文示例的临时适配。（原因：改写后仍无有效证据锚点；最近证据：E2）〔已尝试改写：「当前领域存在核心争议：少样本学习的快速提升究竟源于预训练阶段的技能内化，还是上下文示例的临时适配。」，仍未过本地复核〕
- 不同任务的规模敏感度存在差异：知识推理类任务对参数规模的依赖最强。（原因：改写后仍无有效证据锚点；最近证据：E3）〔已尝试改写：「不同任务的规模敏感度存在差异，知识推理类任务对参数规模的依赖较强。」，仍未过本地复核〕

## Method

### Method
本研究采用控制变量实验框架，在统一Transformer架构下，固定训练数据规模与优化器配置[R37][R58]，仅调整模型参数量构建梯度，分离参数规模对少样本学习的独立影响[E2]。所有模型统一采用零样本、单样本、少样本标准化评估协议，按任务标准选用F1、BLEU或精确匹配指标，公开测试集优先报告测试结果，私有测试集统一报告开发集结果[E5]。引入跨规模聚合准确率趋势分析、训练集污染度量化指标，刻画参数规模变化时的性能演变与数据干扰特征[E7][E8]。

## Experiments

### 4. Experiments
Across 42 accuracy benchmarks, few-shot performance rises faster than zero-shot as model size grows [E2]. On SuperGLUE, larger models gain more from context examples than smaller ones [E4]. On a simple symbol-removal task, larger models also use in-context information more efficiently [E8]. Yet GPT-3-scale models remain costly to run, raising latency and deployment trade-offs [E7].

## Conclusion

本研究系统验证了大规模自回归语言模型的参数规模与少样本学习能力的正相关关系，在3个数量级的参数扩展范围内，少样本性能随模型规模提升的增速显著快于零样本设置[E2][E4]。当前实验未观测到明确的边际递减饱和阈值，仅损失曲线存在轻微弯曲迹象[E4]。该规律表明，在少样本部署场景下，适度扩大参数规模可有效降低样本需求、提升任务表现[E5][E8]。未来仍需进一步验证规模效应的理论机制，以及更大参数规模下的性能变化趋势[E4][E6]。

## References

[R37] Adam: A method for stochastic optimization. Kingma, D. P. (2014). arXiv preprint. arXiv:1412.6980. 10.48550/arXiv.1412.6980
[R58] Kingma and Jimmy Ba. [KB14]Diederik P. (2014). Adam: A method for stochastic optimization, , 1412.6980. 7