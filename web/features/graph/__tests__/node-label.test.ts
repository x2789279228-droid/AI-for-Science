import { describe, expect, it } from "vitest";
import { nodeLabel } from "../node-label";

describe("nodeLabel", () => {
  it("简称不在标题里的篇目按标题特征给出通用简称", () => {
    expect(nodeLabel("AN IMAGE IS WORTH 16X16 WORDS: TRANSFORMERS FOR IMAGE RECOGNITION AT SCALE"))
      .toBe("ViT");
    expect(nodeLabel("Language Models are Few-Shot Learners")).toBe("GPT-3");
    expect(nodeLabel("Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer"))
      .toBe("T5");
    expect(nodeLabel("Understanding Deep Learning")).toBe("UDL");
    expect(nodeLabel("On Layer Normalization in the Transformer Architecture")).toBe("PreLN");
    expect(nodeLabel("Attention Is All You Need")).toBe("Attention");
  });

  it("冒号前的短名优先于词典子串（RoBERTa 不会被 BERT 抢走）", () => {
    expect(nodeLabel("RoBERTa: A Robustly Optimized BERT Pretraining Approach")).toBe("RoBERTa");
    expect(nodeLabel("BERT: Pre-training of Deep Bidirectional Transformers")).toBe("BERT");
    expect(nodeLabel("LORA: LOW-RANK ADAPTATION OF LARGE LAN- GUAGE MODELS")).toBe("LORA");
    expect(nodeLabel("JVT: JUST VIDEO TRANSFORMER MAKES PIXEL-SPACE VIDEO DIFFUSION SIMPLE"))
      .toBe("JVT");
  });

  it("词典缩写按子串命中；长标题退化成整词、不劈词、不带悬空虚词", () => {
    expect(nodeLabel("Scaling Laws for Neural Language Models")).toBe("Scaling Laws");
    const label = nodeLabel("Training Really Large Language Models For Many Different Downstream Tasks");
    expect(label.length).toBeLessThanOrEqual(20);
    expect(label).toBe("Training Really");
    expect(label.endsWith(" ")).toBe(false);
    expect(nodeLabel("A Study of Attention")).toBe("A Study of Attention");
  });

  it("中文标题取前 10 字；空标题给空串", () => {
    expect(nodeLabel("深度学习综述：从基础到前沿的全面回顾")).toBe("深度学习综述：从基础");
    expect(nodeLabel("   ")).toBe("");
  });
});
