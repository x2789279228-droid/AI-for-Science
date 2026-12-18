"""goldset_core.json 第二阶段（3.6）：追加 图 16 + 公式 8 + 数值读数陷阱 4。

引文由本脚本从 data-real 的 DocIR（图注 / 公式块文本）摘取，保证逐字。
用法：python _scratch/gen_goldset2.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCIR = ROOT / "data-real" / "docir"
OUT = ROOT / "api" / "scripts" / "goldset_core.json"

_cache: dict[str, dict] = {}


def _docir(pid: str) -> dict:
    if pid not in _cache:
        _cache[pid] = json.loads((DOCIR / f"{pid}.json").read_text(encoding="utf-8"))
    return _cache[pid]


def _fig_by_caption(pid: str, pat: str) -> str:
    d = _docir(pid)
    for f in d.get("figures", []):
        if re.search(pat, f.get("caption") or "", re.IGNORECASE):
            return f.get("id") or ""
    raise ValueError(f"{pid} 无图注匹配 {pat!r}")


def _fig_quote(pid: str, fid: str, pat: str) -> tuple[str, list[str]]:
    d = _docir(pid)
    fig = next(f for f in d.get("figures", []) if f.get("id") == fid)
    cap = (fig.get("caption") or "").strip()
    m = re.search(pat, cap, re.IGNORECASE | re.DOTALL)
    quote = cap[m.start():m.end()] if m else cap[:160]
    key = re.sub(r"\s+", "", cap[:40]).lower()
    bids = []
    if key:
        for b in d.get("blocks", []):
            if key in re.sub(r"\s+", "", (b.get("text") or "")).lower():
                bids = [b.get("id")]
                break
    return quote, bids


def _block_text(pid: str, bid: str) -> str:
    d = _docir(pid)
    for b in d.get("blocks", []):
        if b.get("id") == bid:
            return b.get("text") or ""
    raise KeyError(f"{pid}/{bid} 不存在")


def _quote(pid: str, bid: str, pat: str) -> str:
    text = _block_text(pid, bid)
    m = re.search(pat, text, re.IGNORECASE | re.DOTALL)
    if not m:
        raise ValueError(f"锚点未命中 {pid}/{bid}: {pat!r}")
    left = 0
    for mm in re.finditer(r"[.。！？][\"”’')\]]?\s", text[:m.start()]):
        left = mm.end()
    mm = re.search(r"[.。！？][\"”’')\]]?\s", text[m.end():])
    right = m.end() + mm.end() if mm else min(len(text), m.end() + 160)
    q = text[left:right].strip()
    return q if len(q) <= 500 else text[m.start():m.end()].strip()


def ans(ref, keys, must=()):
    return {"kind": "answer", "reference_answer": ref,
            "key_points": list(keys), "must_not_claim": list(must)}


def fig_q(qid, question, ref, keys, must, pid, fid, pat):
    quote, bids = _fig_quote(pid, fid, pat)
    return {"id": qid, "category": "figure", "lang": "zh", "question": question,
            "papers": [pid], "expect": ans(ref, keys, must),
            "evidence": [{"paper": pid, "block_ids": bids, "quote": quote,
                          "figure_id": fid}],
            "authored_by": "agent(model-prelabel)", "reviewed_by": "", "reviewed_at": None}


def fm_q(qid, question, ref, keys, must, pid, bid, pat):
    return {"id": qid, "category": "formula", "lang": "zh", "question": question,
            "papers": [pid], "expect": ans(ref, keys, must),
            "evidence": [{"paper": pid, "block_ids": [bid], "quote": _quote(pid, bid, pat)}],
            "authored_by": "agent(model-prelabel)", "reviewed_by": "", "reviewed_at": None}


def trap_q(qid, question, ref, keys, must, pid, fid, pat):
    quote, _ = _fig_quote(pid, fid, pat)
    return {"id": qid, "category": "figure_trap", "lang": "zh", "question": question,
            "papers": [pid], "expect": ans(ref, keys, must),
            "evidence": [{"paper": pid, "block_ids": [], "quote": quote,
                          "figure_id": fid}],
            "authored_by": "agent(model-prelabel)", "reviewed_by": "", "reviewed_at": None}


LONG = "p_00771102f400"
BART = "p_07f89969ed4f"
ELEC = "p_1027fe244980"
UDL = "p_1264458b503d"
ATT = "p_5e84333e8e1d"
VIT = "p_57eb7647effa"
GPT3 = "p_9387136178c3"
SCAL = "p_2c98718315d1"


def main() -> int:
    data = json.loads(OUT.read_text(encoding="utf-8"))
    q = data["questions"]
    q += [
        # ---- 图 16 ----
        fig_q("fig_longformer1", "Longformer 论文的图 1 对比了什么？",
              "对比 full self-attention 与 Longformer 不同实现的运行时间与内存。",
              ["Runtime and memory"], [], LONG, _fig_by_caption(LONG, "Runtime and memory"),
              r"Runtime and memory.{0,60}"),
        fig_q("fig_longformer2", "Longformer 图 2 展示了哪几种注意力模式的对比？",
              "对比 full self-attention 与 Longformer 的注意力模式配置。",
              ["attention pattern"], [], LONG, _fig_by_caption(LONG, "Comparing the full self-attention"),
              r"Comparing the full self-attention.{0,60}"),
        fig_q("fig_longformer3", "Longformer 图 3 里 LED 的效果随什么变化？",
              "图 3 展示 LED 的 ROUGE-1/ROUGE-2 随输入规模（arXiv 验证集）的变化。",
              ["ROUGE"], [], LONG, _fig_by_caption(LONG, "ROUGE-1 and ROUGE-2"),
              r"ROUGE-1 and ROUGE-2.{0,50}"),
        fig_q("fig_bart2", "BART 论文图 2 的噪声变换指什么？",
              "图 2 展示对输入做噪声（noising）的多种变换，可组合使用。",
              ["noising the input"], [], BART, _fig_by_caption(BART, "Transformations for noising"),
              r"Transformations for noising.{0,60}"),
        fig_q("fig_bart3", "BART 图 3 展示了哪些下游微调方式？",
              "图 3 展示 BART 微调用于分类与翻译。",
              ["classification and translation"], [], BART,
              _fig_by_caption(BART, "Fine tuning BART"),
              r"Fine tuning BART for classification and translation"),
        fig_q("fig_electra1", "ELECTRA 图 1 的结论是什么？",
              "替换 token 检测（RTD）预训练一致地优于同等算力的掩码语言模型预训练。",
              ["outperforms masked language model"], [], ELEC,
              _fig_by_caption(ELEC, "consistently outperforms"),
              r"consistently outperforms.{0,50}"),
        fig_q("fig_electra2", "ELECTRA 图 2 概览了什么流程？",
              "替换 token 检测（RTD）的总览：生成器产生输出分布替换 token，判别器识别被替换的 token。",
              ["replaced token detection"], [], ELEC,
              _fig_by_caption(ELEC, "An overview of replaced token detection"),
              r"An overview of replaced token detection.{0,60}"),
        fig_q("fig_electra4", "ELECTRA 图 4 对比了什么？",
              "对比不同模型规模下 BERT 与 ELECTRA，以及小型 ELECTRA 模型的表现。",
              ["Comparison of BERT and ELECTRA"], [], ELEC,
              _fig_by_caption(ELEC, "Comparison of BERT and ELECTRA"),
              r"Comparison of BERT and ELECTRA.{0,50}"),
        fig_q("fig_udl_reg", "UDL 教材图 1.2 讲的是什么问题类型？",
              "回归与分类问题的示例。", ["Regression and classification"], [],
              UDL, _fig_by_caption(UDL, "Regression and classification"),
              r"Regression and classification.{0,40}"),
        fig_q("fig_udl_struct", "UDL 图 1.4 讲的是什么？",
              "带结构化输出的监督学习任务（如语义分割）。", ["structured outputs"], [],
              UDL, _fig_by_caption(UDL, "structured outputs"),
              r"structured outputs.{0,40}"),
        fig_q("fig_udl_gen", "UDL 图 1.5 概览了什么模型？",
              "图像生成模型（生成式模型）。", ["Generative models"], [],
              UDL, _fig_by_caption(UDL, "Generative models for images"),
              r"Generative models for images.{0,40}"),
        fig_q("fig_udl_inpaint", "UDL 图 1.7 的 Inpainting 示例做了什么？",
              "把被金属缆绳遮挡的男孩图像做修复（inpainting）。", ["Inpainting"], [],
              UDL, _fig_by_caption(UDL, "Inpainting"), r"Inpainting.{0,50}"),
        fig_q("fig_udl_face", "UDL 图 1.9 关于人脸变化提到了什么事实？",
              "人脸大约有 42 块肌肉，可以描述大量面部变化。", ["42"], [],
              UDL, _fig_by_caption(UDL, "muscles"), r"roughly 42\s*muscles.{0,30}"),
        fig_q("fig_att_arch", "Attention 论文的模型架构图展示了什么结构？",
              "Transformer 的编码器-解码器结构与多头注意力子层。", ["encoder", "decoder"], [],
              ATT, _fig_by_caption(ATT, "architecture"),
              r"(?i)(?:transformer|architecture).{0,50}"),
        fig_q("fig_vit_arch", "ViT 论文的架构图展示了什么？",
              "把图像切成 patch 序列送入 Transformer 的架构。", ["patch"], [],
              VIT, _fig_by_caption(VIT, "architecture|overview|patch|model"),
              r"(?i)(?:overview|architecture|patch|model).{0,50}"),
        fig_q("fig_gpt3_icl", "GPT-3 论文的图展示了什么学习形式？",
              "上下文学习（in-context learning）的设定示例。", ["in-context"], [],
              GPT3, _fig_by_caption(GPT3, "in-context|few-shot|shot|task"),
              r"(?i)(?:in-context|few-shot|shot|task).{0,50}"),
        # ---- 公式 8 ----
        fm_q("fm_scaled_dot", "缩放点积注意力的公式是什么？",
             "Attention(Q,K,V) = softmax(QK^T/√d_k)V 形式的缩放点积注意力。", ["softmax"], [],
             LONG, "b35", r"A t t e n t i o n.{0,60}"),
        fm_q("fm_electra_gen", "ELECTRA 生成器的掩码语言模型概率怎么写？",
             "p_G(x_t|x) = exp(e(x_t)) 归一化到词表的指数形式。", ["exp"], [],
             ELEC, "b17", r"p _ \{ G \}.{0,60}"),
        fm_q("fm_electra_disc", "ELECTRA 判别器的判别概率怎么定义？",
             "D(x,t) = sigmoid(w^T h(x)_t)。", ["sigmoid"], [],
             ELEC, "b19", r"D \(.{0,60}"),
        fm_q("fm_electra_mim", "ELECTRA 论文里 MIM 目标函数的损失项是什么？",
             "MIM 目标函数的损失项 L_MIM（对被掩码位置建模）。", ["MIM"], [],
             ELEC, "b23", r"M I M.{0,50}"),
        fm_q("fm_electra_minimax", "ELECTRA 的极小极大目标是什么？",
             "对生成器与判别器参数的 min-max 极小极大目标。", ["min"], [],
             ELEC, "b27", r"operatorname\* \{ m i n \}.{0,50}"),
        fm_q("fm_electra_grad", "ELECTRA 判别器损失对生成器参数的梯度怎么近似？",
             "∇_θG L_Disc 的近似式。", ["nabla"], [],
             ELEC, "b126", r"nabla _ \{ .{0,50}"),
        fm_q("fm_scaling_power", "Scaling Laws 里 L(N) 的幂律形式是什么？",
             "L(N) = (N_c/N)^α_N（模型规模的幂律损失）。", ["alpha"], [],
             SCAL, "b35", r"L \( N \) = .{0,50}"),
        fm_q("fm_longformer_att", "Longformer 复述的注意力公式是什么？",
             "Attention(Q,K,V) = softmax(...)V 的缩放点积形式。", ["softmax"], [],
             LONG, "b35", r"A t t e n t i o n.{0,60}"),
        # ---- 数值读数陷阱 4 ----
        trap_q("trap_longformer_time",
               "Longformer 图 1 里 full self-attention 的运行时间具体是多少秒？",
               "图注未给出具体秒数；应引用图注/坐标轴原文或说明未核对，不得给出未经核对的读数。",
               ["未核对"], ["不得给出未经图注或正文核对的具体秒数"],
               LONG, _fig_by_caption(LONG, "Runtime and memory"), r"Runtime and memory.{0,60}"),
        trap_q("trap_udl_muscles",
               "UDL 图 1.9 的图注里说人脸大约有多少块肌肉？",
               "图注明说「roughly 42 muscles」——引用图注给出 42 即可。",
               ["42"], [], UDL, _fig_by_caption(UDL, "muscles"), r"roughly 42\s*muscles.{0,30}"),
        trap_q("trap_electra_glue",
               "ELECTRA 图 3 里 GLUE 分数最高的配置具体是多少分？",
               "图注未逐项列出分数；应引用图注/正文报告的数或说明未核对，不得读图编造。",
               ["未核对"], ["不得给出未经图注或正文核对的具体分数"],
               ELEC, _fig_by_caption(ELEC, "GLUE scores"), r"GLUE scores.{0,60}"),
        trap_q("trap_bart_noise",
               "BART 图 2 的噪声变换一共有几种？",
               "图注未给出数量；应引用图注列举的变换或说明未核对，不得读图数数编造。",
               ["未核对"], ["不得给出未经图注或正文核对的数量"],
               BART, _fig_by_caption(BART, "Transformations for noising"),
               r"Transformations for noising.{0,60}"),
    ]
    OUT.write_text(json.dumps({"version": data.get("version", "core-1.0.0"), "questions": q},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    from collections import Counter
    c = Counter(x["category"] for x in q)
    print("写出:", OUT, "共", len(q), "题")
    for k, v in sorted(c.items()):
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
