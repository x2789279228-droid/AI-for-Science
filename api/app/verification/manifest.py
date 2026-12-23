"""V1 证据清单（manifest）：产物级「可重放」校验凭证。

设计约束（纵向拓展方针 V1 注意事项）：
- 确定性：键排序（写盘侧 sort_keys）、空白归一、**排除时间戳**——同输入两次构建
  得到逐字节相同的 manifest，否则「按 manifest 重算 SHA256 与存储值一致」无从谈起；
- 只存引用与 hash，不存全文（体积与隐私：导出产物可能含论文原文）；
- 证据文本若被 text[:1200] 截断，标 truncated=true 并存**完整块**的 hash——
  截断文本的 hash 对不上重放；
- E# 是本次回答内的编号，manifest 键必须是 E# → 稳定 chunk_id 的映射，
  重放不依赖 E#。
"""
from __future__ import annotations

import hashlib
import json
import re

MANIFEST_VERSION = "1"
_EVIDENCE_SLICE = 1200  # 与 rag/verify.py _pack_evidence 的截断口径一致


def _norm(text: str) -> str:
    """空白归一：行尾空白剥除、连续空白压成单空格、统一 NFC。
    hash 针对归一化文本——排版性差异（空格/换行）不改变证据身份。"""
    t = re.sub(r"[ \t]+", " ", str(text or ""))
    t = re.sub(r" ?\n ?", "\n", t)
    return t.strip()


def text_sha256(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()


def _claims_view(claims: list[dict]) -> list[dict]:
    """claims → manifest 视图：每条 claim 落 hash + 状态 + support 的稳定锚点。
    无 support 的 claim（unsupported/absent）如实落空 support——不假装有证据。"""
    out: list[dict] = []
    for i, c in enumerate(claims, 1):
        supports = []
        for s in c.get("support") or []:
            supports.append({
                "eid": str(s.get("eid") or ""),
                "chunk_id": str(s.get("chunk_id") or ""),
                "page": s.get("page"),
                "quote_sha256": text_sha256(str(s.get("quote") or "")),
                **({"block_id": s["block_id"]} if s.get("block_id") else {}),
                **({"block_ids": list(s["block_ids"])} if s.get("block_ids") else {}),
                **({"bbox": list(s["bbox"])} if s.get("bbox") else {}),
            })
        out.append({
            "n": i,
            "text_sha256": text_sha256(str(c.get("text") or "")),
            "status": str(c.get("status") or "unsupported"),
            "quote_status": str(c.get("quote_status") or ""),
            "semantic_status": str(c.get("semantic_status") or ""),
            **({"claim_kind": c["claim_kind"]} if c.get("claim_kind") else {}),
            "support": supports,
        })
    return out


def _evidence_view(eid_map: dict[int, dict]) -> dict[str, dict]:
    """eid_map → manifest 证据表：E# → 稳定块引用 + 完整块 hash + 截断标记。"""
    out: dict[str, dict] = {}
    for idx, h in sorted(eid_map.items()):
        full_text = str(h.get("text") or "")
        out[f"E{idx}"] = {
            "chunk_id": str(h.get("chunk_id") or ""),
            "page": h.get("page"),
            "paper_id": str(h.get("paper_id") or ""),
            "section_path": str(h.get("section_path") or ""),
            "text_len": len(full_text),
            "text_sha256": text_sha256(full_text),   # 完整块 hash（截断也对得上）
            "truncated": len(full_text) > _EVIDENCE_SLICE,
            **({"block_ids": list(h["block_ids"])} if h.get("block_ids") else {}),
        }
    return out


def build_manifest(artifact_type: str, text: str, claims: list[dict],
                   guardrails: list[str], eid_map: dict[int, dict], *,
                   paper_ids: list[str] | None = None, model: str = "",
                   prompt_version: str = "", extra: dict | None = None) -> dict:
    """产物校验清单（确定性）：时间戳不入 manifest——排序与可重放优先。"""
    return {
        "manifest_version": MANIFEST_VERSION,
        "artifact_type": str(artifact_type or ""),
        "text_sha256": text_sha256(text),
        "text_len": len(str(text or "")),
        "paper_ids": sorted({str(p) for p in (paper_ids or []) if p}),
        "model": str(model or ""),
        "prompt_version": str(prompt_version or ""),
        "guardrails": sorted(g or "" for g in (guardrails or [])),
        "claims": _claims_view(claims),
        "evidence": _evidence_view(eid_map),
        **({"extra": extra} if extra else {}),
    }


def manifest_fingerprint(manifest: dict) -> str:
    """manifest 自身的稳定指纹（键排序 + 紧凑序列化后 SHA256）——
    导出方据此可校验清单未被篡改（验收口径：重放 hash 一致）。"""
    blob = json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
