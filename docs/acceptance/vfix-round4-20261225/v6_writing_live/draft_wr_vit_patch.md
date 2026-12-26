# 视觉 Transformer 如何用图像块序列做分类

## Introduction

传统卷积神经网络（CNN）虽主导视觉任务，但其结构依赖局部归纳偏置，且现有视觉注意力研究多依附于CNN框架，未摆脱卷积结构的固有限制[E3]。受自然语言处理中Transformer的成功启发[R49][R14][R50][R51][R6]，视觉Transformer（ViT）将图像拆分为固定尺寸的图像块序列，直接输入标准Transformer编码器[E1][E6]。这种设计无需引入图像特定的归纳偏置，仅通过初始分块步骤处理二维结构[E5]。尽管ViT在图像分类中表现优异且训练成本更低[E3]，但仍面临跨任务迁移、自监督预训练效果不足及模型规模扩展等关键挑战[E7]。

## Method

### 3. Method
ViT将图像切分为固定尺寸图像块并展平为序列，序列长度与块尺寸平方成反比，小块尺寸会显著提升计算开销[E3]。模型采用可学习位置编码注入空间位置信息，消融实验表明其与正弦编码性能几乎无差异[E5]。自注意力在图像块序列上的计算复杂度随序列长度二次增长，可通过局部邻域注意力、稀疏注意力等方案降低计算成本[E8]。


### 待核对（未获证据支撑，已移出正文）
- ViT将图像切分为固定尺寸图像块并展平为序列（原因：论断无证据锚点，无法定向改写；最近证据：E1）〔原句未能从正文移出，请人工处理〕

## Experiments

本节在ImageNet、ImageNet-21k等基准上开展实验[E1]，结果显示JFT预训练的ViT在各数据集上精度优于ResNet基线且预训练算力更低[E2]。位置编码消融表明，移除位置嵌入后模型性能大幅下降，而不同编码方式差异极小[E5]。


### 待核对（未获证据支撑，已移出正文）
- 注意力头数消融显示，最优配置下全局依赖捕捉能力最佳（原因：正文未定位到原句，改写未能落地；最近证据：E8）

## Conclusion

本研究验证了纯Transformer直接处理图像块序列完成分类的可行性，其核心优势在于摆脱对卷积网络的依赖，大规模预训练后迁移至中小规模基准时，性能优于同规模卷积网络且训练算力成本更低[E2]。该思路的现存局限是，在中等规模数据集上无强正则化训练时，因缺乏卷积固有的局部性、平移不变性归纳偏置，性能略逊于同规模残差网络[E1]。


### 待核对（未获证据支撑，已移出正文）
- 这种将视觉信号转化为序列建模的范式，为跨模态统一视觉基础模型的发展提供了可复用的技术路径。（原因：改写后仍无有效证据锚点；最近证据：E2）〔已尝试改写：「这种将视觉信号转化为序列建模的范式，为跨模态统一视觉基础模型的发展提供了可复用的技术路径。」，仍未过本地复核〕
- 未来可从序列建模维度优化：改进位置嵌入设计、适配视觉序列的注意力机制，弥补原生Transformer在视觉任务上的归纳偏置短板。（原因：改写后仍无有效证据锚点；最近证据：E1）〔已尝试改写：「未来可从序列建模维度优化：改进位置嵌入设计、适配视觉序列的注意力机制，弥补原生Transformer在视觉任务上的归纳偏置短板。」，仍未过本地复核〕

## References

[R6] Language models are few-shot learners. Tom B Brown, Benjamin Mann, Nick Ryder, Melanie Subbiah, Jared Kaplan, Prafulla Dhariwal, Arvind Neelakantan, Pranav Shyam, Girish Sastry, Amanda Askell, et al. (2020)
[R14] BERT: Pre-training of deep bidirectional transformers for language understanding. Jacob Devlin, Ming-Wei Chang, Kenton Lee, and Kristina Toutanova. (2019). In NAACL
[R49] Attention Is All You Need. (2017). Advances in Neural Information Processing Systems 30 (NeurIPS 2017). arXiv:1706.03762
[R50] RoBERTa: A Robustly Optimized BERT Pretraining Approach. (2019). JOIV : International Journal on Informatics Visualization. arXiv:1907.11692
[R51] Exploring the Limits of Transfer Learning with a Unified
Text-to-Text Transformer. (2019). arXiv:1910.10683