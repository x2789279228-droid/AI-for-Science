"""起草 goldset_kg.json（多篇实体题，约 20 道；reviewed_by 留空待复核，复核前不进 gates）。
只读 real 快照：每题按「论文 → 锚点实体 / 关键词」在该论文里找证据块，引文逐字取自块文本。"""
from __future__ import annotations

import json
import re
import sqlite3
import sys

DB = r"D:\传智杯\_kgraph_probe\real\scholar.db"
OUT = r"D:\传智杯\scholar-agent\api\scripts\goldset_kg.json"
SEL = {"attention": "attention is all you need", "bert": "bert:", "roberta": "roberta", "xlnet": "xlnet",
       "albert": "albert", "electra": "electra", "bart": "bart", "gpt3": "language models are few-shot",
       "vit": "an image is worth", "lora": "lora", "flash": "flashattention", "longformer": "longformer",
       "bigbird": "big bird", "reformer": "reformer", "scaling": "scaling laws",
       "preln": "layer normalization", "megatron": "megatron", "deberta": "deberta", "t5": "exploring the limits"}

# (id, question, {selector: (entity names, keyword regex)})
Q = [
    ("kg_nsp_bert_roberta", "BERT 与 RoBERTa 在下一句预测（next sentence prediction）上的取舍有何不同？",
     {"bert": (["next sentence prediction"], r"next sentence"), "roberta": (["next sentence prediction"], r"NSP|next.?sentence")}),
    ("kg_pretrain_albert_electra", "ALBERT 与 ELECTRA 的预训练目标各是什么？",
     {"albert": (["sentence-order prediction", "masked language modeling"], r"SOP|sentence.order|masked"),
      "electra": (["replaced token detection"], r"replaced token|RTD")}),
    ("kg_longdoc_attention_longformer_bigbird", "Longformer 与 BigBird 分别用什么注意力机制处理长序列？",
     {"longformer": (["sliding window attention", "global attention"], r"sliding.window|global attention"),
      "bigbird": (["sparse attention", "global attention"], r"sparse|global|random")}),
    ("kg_postln_preln_warmup", "Post-LN 与 Pre-LN 结构对学习率 warm-up 的依赖有何不同？",
     {"preln": (["learning rate warmup", "Pre-LN Transformer"], r"warm.?up|Post-LN"),
      "bert": (["layer normalization", "learning rate warmup"], r"warm.?up|LayerNorm|layer normalization")}),
    ("kg_gpt3_roberta_adaptation", "GPT-3 的 in-context learning 与 RoBERTa 的微调方式有何本质区别？",
     {"gpt3": (["in-context learning"], r"in-context|without.*fine.?tun|no gradient"),
      "roberta": (["RoBERTa", "masked language modeling"], r"fine.?tun")}),
    ("kg_lora_gpt3_optimizer", "LoRA 相比 GPT-3 的全量微调，在优化器状态上能节省多少？",
     {"lora": (["LoRA"], r"Adam|optimizer"), "gpt3": (["GPT-3", "fine-tuning"], r"fine.?tun")}),
    ("kg_deberta_bert_attention", "DeBERTa 相比 BERT 在注意力机制上做了哪些改进？",
     {"deberta": (["DeBERTa", "disentangled attention"], r"disentangled"), "bert": (["BERT", "self-attention"], r"attention")}),
    ("kg_xlnet_bart_pretraining", "XLNet 与 BART 的预训练目标分别是什么？",
     {"xlnet": (["permutation language modeling"], r"permutation"), "bart": (["denoising"], r"denoising|noising")}),
    ("kg_megatron_bert_scale", "Megatron-LM 与 BERT-Base 的模型规模差多少？",
     {"megatron": (["Megatron-LM"], r"billion|8\.3|parameters"), "bert": (["BERT"], r"110M|340M|parameters")}),
    ("kg_vit_transformer_image", "ViT 如何把 Transformer 从 NLP 迁移到图像识别？",
     {"vit": (["ViT", "Transformer"], r"patch|image")}),
    ("kg_reformer_longformer_memory", "Reformer 和 Longformer 分别靠什么把注意力的内存开销降下来？",
     {"reformer": (["Reformer"], r"LSH|reversible|memory"), "longformer": (["Longformer"], r"linear|memory|sliding")}),
    ("kg_scaling_gpt3_params", "GPT-3 的参数规模与 scaling laws 的结论如何对应？",
     {"gpt3": (["GPT-3"], r"175B|parameters"), "scaling": (["scaling"], r"power law|power-law|loss")}),
    ("kg_flash_longformer_attention", "FlashAttention 与 Longformer 在注意力计算上的加速思路有何不同？",
     {"flash": (["FlashAttention"], r"IO|exact attention|memory"), "longformer": (["Longformer"], r"sliding|linear")}),
    ("kg_t5_bart_texttotext", "T5 与 BART 都用 text-to-text 框架，二者的预训练任务有何不同？",
     {"t5": (["T5"], r"text-to-text|denoising|span"), "bart": (["BART"], r"text-to-text|denoising|noising")}),
    ("kg_electra_gan_discriminator", "ELECTRA 为什么被比作 GAN？它的判别器替换了 BERT 的什么模块？",
     {"electra": (["replaced token detection", "ELECTRA"], r"GAN|discriminator|generator"),
      "bert": (["masked language modeling"], r"MLM|masked")}),
    ("kg_albert_bert_sharing", "ALBERT 相比 BERT-Base 在参数共享上做了什么改变？",
     {"albert": (["ALBERT"], r"shar|cross.layer"), "bert": (["BERT"], r"parameters|layers")}),
    ("kg_gpt3_bert_direction", "GPT-3 与 BERT 的语言模型方向性有什么不同？",
     {"gpt3": (["autoregressive language modeling"], r"autoregressive|left.to.right|bidirectional"),
      "bert": (["masked language modeling"], r"bidirectional")}),
    ("kg_vit_imagenet_resnet", "ViT 与 ResNet 在 ImageNet 上的对比结果如何？",
     {"vit": (["ImageNet", "ViT"], r"ResNet|BiT|accuracy")}),
    ("kg_lora_gpt3_175b", "LoRA 在 GPT-3 175B 上可训练参数的占比是多少？",
     {"lora": (["LoRA"], r"175B|10,000|10k|0\.01|orders of magnitude")}),
    ("kg_bigbird_reformer_complexity", "BigBird 与 Reformer 处理长上下文的计算复杂度有何差异？",
     {"bigbird": (["BigBird"], r"linear|O\(n\)|quadratic"), "reformer": (["Reformer"], r"LSH|O\(L log L\)|O\(n log n\)|complexity")}),
    ("kg_t5_adafactor_bert_adam", "T5 用的 Adafactor 与 BERT 用的 Adam 优化器有什么区别？",
     {"t5": (["Adafactor"], r"Adafactor"), "bert": (["Adam"], r"Adam")}),
    ("kg_bert_roberta_masked_lm", "BERT 与 RoBERTa 的掩码语言建模在训练数据上的主要差异是什么？",
     {"bert": (["masked language modeling", "BookCorpus"], r"BooksCorpus|corpus|billion"),
      "roberta": (["masked language modeling"], r"160GB|10x|data")}),
]


def main() -> int:
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    papers = {r["id"]: dict(r) for r in c.execute("SELECT id, title FROM papers WHERE status='active'")}
    pid_of = {}
    for sel, prefix in SEL.items():
        hit = next((p for p in papers.values() if (p["title"] or "").lower().startswith(prefix)), None)
        if hit:
            pid_of[sel] = hit["id"]
    ents: dict[str, list[str]] = {}
    for r in c.execute("SELECT id, name, aliases_json FROM kg_entities"):
        names = [r["name"], *json.loads(r["aliases_json"] or "[]")]
        ents[r["id"]] = names
    name_to_ids: dict[str, list[str]] = {}
    for eid, names in ents.items():
        for n in names:
            name_to_ids.setdefault(n.lower(), []).append(eid)

    def window(text: str, rx: str, names: list[str], width: int = 240) -> str:
        flat = re.sub(r"\s+", " ", text)
        m = re.search(rx, flat, re.IGNORECASE)
        if not m:
            for n in names:
                m = re.search(re.escape(n), flat, re.IGNORECASE)
                if m:
                    break
        if not m:
            return flat[:width]
        s = max(0, m.start() - width // 3)
        return flat[s:s + width]

    out = []
    for qid, question, spec in Q:
        ev, found = [], []
        for sel, (names, rx) in spec.items():
            pid = pid_of.get(sel)
            if not pid:
                continue
            eids = [e for n in names for e in name_to_ids.get(n.lower(), [])]
            rows = []
            if eids:
                ph = ",".join("?" * len(eids))
                rows = c.execute(
                    f"SELECT DISTINCT ch.id, ch.text, ch.block_ids, ch.section_path FROM kg_mentions m "
                    f"JOIN chunks ch ON ch.id=m.chunk_id WHERE m.paper_id=? AND m.entity_id IN ({ph}) "
                    f"ORDER BY ch.page", (pid, *eids)).fetchall()
            kw = re.compile(rx, re.IGNORECASE)
            best = next((r for r in rows if kw.search(r["text"] or "")), None) or \
                next((r for r in rows if any(n.lower() in (r["text"] or "").lower() for n in names)), None)
            if best is None:
                like = rx.replace(".?", "_").split("|")[0]
                alt = c.execute("SELECT id, text, block_ids, section_path FROM chunks WHERE paper_id=? "
                                "AND kind='detail' AND text LIKE ? ORDER BY page LIMIT 20", (pid, f"%{like}%")).fetchall()
                best = next((r for r in alt if kw.search(r["text"] or "")), None)
            if best is None:
                print(f"  [miss] {qid} / {sel}")
                continue
            ev.append({"paper": pid, "block_ids": json.loads(best["block_ids"] or "[]"),
                       "quote": window(best["text"], rx, names)})
            found.append(sel)
        if len(found) < 2 and len(spec) >= 2:
            print(f"  [drop] {qid}: only {found}")
            continue
        out.append({"id": qid, "category": "kg_multi", "lang": "zh", "question": question,
                    "papers": [pid_of[s] for s in spec if s in pid_of], "expect": {"kind": "answer", "reference_answer": ""},
                    "evidence": ev, "found_papers": found,
                    "authored_by": "script(四通道检索-GraphRAG 改造)", "reviewed_by": "", "reviewed_at": None,
                    "review_note": "草案：引文逐字取自块文本，但题目与证据未经人工复核——复核时请补 reference_answer 并核对每条引文。"})
        print(f"  [ok]   {qid}: {found}")
    doc = {"version": "draft-0.1", "note": "多篇实体题草案（图通道 / 篇级先验评测用）。reviewed_by 为空 = 未经人工复核，不进正式 gates。",
           "questions": out}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(f"wrote {len(out)} questions → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
