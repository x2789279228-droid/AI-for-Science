"""G1 · 冲突金标草稿：归档真实对抽样（确定性）+ 模型构造对 + 模型标注（labels_A）。

产物目录：D:\\传智杯\\_vfix_tmp\\agents\\g1\\
  items.json      —— 待判定的对（不含标签；主会话据此独立出 labels_B）
  labels_A.json   —— deepseek-v4.1-flash 的标注
  constructed_raw.json —— 模型构造对的原始输出（便于审阅）
用法：DS_API_KEY=... python -X utf8 task_g1.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from common import DEF_CONFLICT as DEF, KINDS, dump  # noqa: E402
from common import ds  # noqa: E402

OUT = Path(r"D:\传智杯\_vfix_tmp\agents\g1")
OUT.mkdir(parents=True, exist_ok=True)
BEFORE = Path(r"D:\传智杯\scholar-agent-perf-closeout\docs\acceptance\vfix-round1-20261225\before.json")


def main() -> int:
    before = json.loads(BEFORE.read_text(encoding="utf-8"))
    # 1) 归档真实对：每道题取前 3 对（确定性），并强制纳入 EN-FR 41.0 对 41.8 那一对
    arch: list[dict] = []
    for q in before["conflicts"]["per_question"]:
        for p in q["pairs"][:3]:
            arch.append({"source": "archive", "question": q["question"],
                         "text_a": p["text_a"], "text_b": p["text_b"]})
    for q in before["conflicts"]["per_question"]:
        for p in q["pairs"]:
            pair = {p["text_a"], p["text_b"]}
            if any("41.0" in t for t in pair) and any("41.8" in t for t in pair):
                if not any(x["text_a"] == p["text_a"] and x["text_b"] == p["text_b"] for x in arch):
                    arch.append({"source": "archive", "question": q["question"],
                                 "text_a": p["text_a"], "text_b": p["text_b"]})
    # 2) 构造对：8 类各 2 对（items.json 已存在则复用，保证标注员 B 的标签对应的条目不变）
    reuse = (OUT / "items.json").exists()
    if reuse:
        items = json.loads((OUT / "items.json").read_text(encoding="utf-8"))
        n_con = sum(1 for x in items if x.get("source") == "constructed")
        gen, usage_gen = {}, {}
    else:
        sys_gen = (
            "你在为一个「学术问答系统的论断冲突检测」构造测试样例。写出 16 对论断，覆盖下面 8 个类别，每类恰好 2 对："
            + "、".join(KINDS) + "。\n"
            "要求：句子要像真实回答里的论断句——中英混杂、带数值或型号，主体是论文里的方法、模型、指标；"
            "每对 15 到 40 个字；不要无意义的句子；同类别的两对要用不同的主体和指标。"
            "same_subject_value_diff 这一类必须是同一主体、同一指标、同一条件，但数值不同。"
            '只输出一个 JSON 对象：{"pairs": [{"text_a": "…", "text_b": "…", "kind": "<类别>"}, …]}')
        gen, usage_gen = ds.ask_json(sys_gen, "请给出 16 对。", max_tokens=16000)
        (OUT / "constructed_raw.json").write_text(
            json.dumps(gen, ensure_ascii=False, indent=1), encoding="utf-8")
        con = [{"source": "constructed", "question": "", "text_a": p["text_a"], "text_b": p["text_b"]}
               for p in gen.get("pairs", []) if p.get("text_a") and p.get("text_b")]
        items = []
        for i, x in enumerate(arch + con, 1):
            items.append({"id": f"cf{i:02d}", **x})
        n_con = len(con)
        (OUT / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    # 3) 标注（labels_A）
    labels, usage = ds.label_batches(items, DEF, ["question", "text_a", "text_b"], batch_size=14, workers=4)
    out = {"annotator": "deepseek-v4.1-flash（阿里云百炼）", "label_source": "模型标注（非人工）",
           "n": len(items), "labels": labels, "usage": usage}
    (OUT / "labels_A.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    n_true = sum(1 for v in labels.values() if isinstance(v, dict) and v.get("is_conflict") is True)
    print(f"[G1] archive {len(arch)} · constructed {n_con} · labeled {len(labels)} · "
          f"model judged conflict {n_true} · tokens {usage.get('total_tokens')} + gen {usage_gen.get('total_tokens')}")
    from collections import Counter
    print("      kinds:", dict(Counter((v or {}).get("kind") for v in labels.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
