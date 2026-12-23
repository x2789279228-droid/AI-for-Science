"""实体图测试夹具：三篇互有关联的论文 + 块（种子实体 + 一个只有规则档能发现的数据集）。

不走解析管线——实体图只读 papers / chunks 两张表，直接播行。语料里的三段「不该参与」的文本
是刻意的：p2 的 References 段、p3 的许可证样板段都堆满实体名，用来验证接地过滤。
"""
from __future__ import annotations

from app import db

P_PRELN, P_ROBERTA, P_VIT = "kgp_preln", "kgp_roberta", "kgp_vit"
PIDS = (P_PRELN, P_ROBERTA, P_VIT)
TITLES = {P_PRELN: "On Layer Normalization in the Pre-LN Transformer",
          P_ROBERTA: "RoBERTa: A Robustly Optimized BERT Pretraining Approach",
          P_VIT: "An Image is Worth 16x16 Words: Transformers for Image Recognition"}

# (section_path, text)
BODY: dict[str, list[tuple[str, str]]] = {
    P_PRELN: [
        ("1 Introduction",
         ("Pre-LN Transformers train faster than Post-LN. We study the Transformer with layer "
          "normalization and learning rate warmup on the WQX-Bench dataset.")),
        ("2 Method",
         ("Our Pre-LN Transformer applies layer normalization before each sub-layer. With Pre-LN "
          "the learning rate warmup is unnecessary. Dropout keeps regularization.")),
        ("3 Experiments",
         "On the WQX-Bench dataset the Pre-LN Transformer with BERT initialization converges faster."),
    ],
    P_ROBERTA: [
        ("1 Introduction",
         ("RoBERTa is a robustly optimized BERT pre-training approach. RoBERTa improves masked "
          "language modeling on the GLUE benchmark.")),
        ("3 Experiments",
         ("RoBERTa is evaluated on the WQX-Bench dataset, on SQuAD and on GLUE. RoBERTa removes "
          "next sentence prediction.")),
        ("References",
         "BERT Devlin et al. 2019. RoBERTa Liu et al. 2019. GLUE Wang et al. 2018. ViT Dosovitskiy 2020."),
    ],
    P_VIT: [
        ("1 Introduction",
         ("The Vision Transformer (ViT) applies a Transformer directly to image patches. ViT is "
          "pre-trained on ImageNet.")),
        ("2 Method",
         ("ViT uses multi-head attention and layer normalization. The Transformer encoder processes "
          "patch embeddings.")),
        ("License",
         "This work is licensed under CC BY 4.0. ViT Transformer BERT RoBERTa."),
    ],
}
ABSTRACTS = {P_PRELN: "We study layer normalization placement in Transformer training.",
             P_ROBERTA: "A replication study of BERT pre-training with more data and longer training.",
             P_VIT: "A Transformer applied directly to sequences of image patches."}
EXCLUDED_SECTIONS = ("References", "License")


def seed_corpus() -> tuple[str, ...]:
    with db.tx() as c:
        for i, pid in enumerate(PIDS):
            c.execute(
                "INSERT OR REPLACE INTO papers(id,title,arxiv_id,file_path,file_hash,page_count,"
                "docir_path,version,supersedes,created_at,meta_json,doc_type,status,abstract,pub_year)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, TITLES[pid], "", f"data/uploads/{pid}.pdf", f"h_{pid}", 3, "", "", "",
                 1730000000.0 + i, "{}", "paper", "active", ABSTRACTS[pid], 2019 + i))
            for seq, (section, text) in enumerate(BODY[pid]):
                c.execute("INSERT OR REPLACE INTO chunks(id,paper_id,seq,text,page,section_path,kind)"
                          " VALUES(?,?,?,?,?,?,?)",
                          (f"{pid}_c{seq}", pid, seq, text, seq, section, "detail"))
    return PIDS


def wipe_corpus() -> None:
    """清夹具论文 + 全部实体图行（实体图是全库派生，测试之间不共享）。"""
    with db.tx() as c:
        ph = ",".join("?" * len(PIDS))
        c.execute(f"DELETE FROM chunks WHERE paper_id IN ({ph})", PIDS)
        c.execute(f"DELETE FROM papers WHERE id IN ({ph})", PIDS)
    wipe_kg_tables()


def wipe_kg_tables() -> None:
    with db.tx() as c:
        for t in ("kg_mentions", "kg_entities", "kg_edges", "kg_papers", "kg_communities", "graph_adj"):
            c.execute(f"DELETE FROM {t}")


def only_papers(corpus: tuple[dict, list[dict]], pids: tuple[str, ...]) -> tuple[dict, list[dict]]:
    """把 _load_corpus 的结果收窄到指定论文——会话库里其他用例留下的论文不进本次构建。"""
    papers, body = corpus
    return ({p: v for p, v in papers.items() if p in pids},
            [c for c in body if c["paper_id"] in pids])
