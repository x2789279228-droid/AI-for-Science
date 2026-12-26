# 视觉 Transformer 如何用图像块序列做分类

## Introduction

Transformer已成为自然语言处理的标准架构[R49][R14]，但在计算机视觉领域的应用仍受限于与卷积网络结合的注意力机制[E4]。视觉Transformer（ViT）将图像拆分为固定大小的图像块并线性嵌入为序列[E1][E2]，其核心动机是消除对卷积结构的依赖，直接将纯Transformer应用于图像分类任务[E4]。与CNN相比，ViT的优势在于全局自注意力机制和更低的训练计算资源需求[E4]，但缺乏图像特定的归纳偏置，需从头学习空间关系[E3]。


### 待核对（未获证据支撑，已移出正文）
- 关键里程碑包括大规模预训练策略的提出（原因：论断无证据锚点，无法定向改写；最近证据：E1）
- 关键里程碑包括与卷积结构的解耦（原因：论断无证据锚点，无法定向改写；最近证据：E1）〔原句未能从正文移出，请人工处理〕

## Method

### 3. Method
视觉Transformer将图像切分为固定尺寸的图像块，经线性投影得到块嵌入序列，叠加位置嵌入后输入标准Transformer编码器[E7][E8]。自注意力机制通过缩放点积计算查询、键、值的相似度，并行多头注意力可捕捉不同子空间的全局依赖关系[E2]，使网络在浅层即可整合全图信息[E3]。位置编码分为正弦固定编码与可学习嵌入两类，二者性能相近，用于保留图像块的空间位置信息[E4][E5]。编码器由多头自注意力层、层归一化与前馈网络堆叠构成，最终通过分类头完成图像分类[E6][E8]。

## Experiments

### 4. Experiments
在ImageNet、CIFAR-100等标准分类基准上，经JFT-300M预训练的ViT模型性能全面超越ResNet类基线，且预训练计算成本更低[E2]。ViT的序列长度与图像块尺寸的平方成反比，更小的块尺寸会带来更高的计算开销[E5]。当预训练数据规模较小时，大型ViT模型性能弱于BiT ResNet；仅在大规模JFT-300M预训练下，大模型的性能优势才会充分显现[E7][E8]。

## Conclusion

本研究验证了纯Transformer架构可直接处理图像块序列完成分类任务，在多个基准上达到SOTA且训练算力成本更低[E3]。当前仍存在三大待解决问题：一是拓展ViT至检测、分割等其他视觉任务[E4]；二是缩小自监督预训练与大规模监督预训练的性能差距[E4]；三是进一步探索ViT的规模化扩展潜力[E4]。


### 待核对（未获证据支撑，已移出正文）
- 未来可沿上述方向推进，推动纯Transformer架构在计算机视觉领域的更广泛落地（原因：论断无证据锚点，无法定向改写；最近证据：E1）

## References

[R14] BERT: Pre-training of deep bidirectional transformers for language understanding. Jacob Devlin, Ming-Wei Chang, Kenton Lee, and Kristina Toutanova. (2019). In NAACL
[R49] Attention Is All You Need. (2017). Advances in Neural Information Processing Systems 30 (NeurIPS 2017). arXiv:1706.03762