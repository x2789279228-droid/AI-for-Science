"""G1 补充（G1b）：归档真实对补到 ≥25（分层确定性抽样）+ 构造对补足正例与「等价写法」难例，模型标注 A。

产物：D:\\传智杯\\_vfix_tmp\\agents\\g1\\items_b.json · labels_A_b.json · constructed_raw_b.json
用法：DS_API_KEY=... python -X utf8 task_g1b.py   （在 task_g1.py 之后跑）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from common import DEF_CONFLICT as DEF, KINDS, dump, ds  # noqa: E402

OUT = Path(r"D:\传智杯\_vfix_tmp\agents\g1")
BEFORE = Path(r"D:\传智杯\scholar-agent-perf-closeout\docs\acceptance\vfix-round1-20261225\before.json")

SYS_GEN = (
    "你在为一个「学术问答系统的论断冲突检测」构造测试样例，共 26 对。每对是两条独立成句的论断"
    "（15 到 45 个字，中英混杂、带数值，主体是论文里常见的方法/模型/指标，主题分散：NLP、CV、语音、推荐、生物、材料）。\n"
    "前 20 对是**冲突对**：同一主体、同一指标、同一条件，但数值不同。措辞要多样——不要都用同一个句式模板："
    "有的两句句式相同只换数值；有的一句是陈述句、另一句是「X 在 Y 上取得 Z」；有的把条件放在括号里；"
    "有的把指标名换成同义说法（accuracy / 准确率）。每对都要让读者觉得「这两句该并排提醒」。\n"
    "后 6 对是**非冲突对**：数值看上去不同但等价（单位换算如 3.5 天 vs 84 小时、百分数与小数、千分位、"
    "中文数字如 0.5 亿 vs 5000 万、20ms vs 0.02 秒），或者写法不同但数值相同。\n"
    '只输出一个 JSON 对象：{"pairs": [{"text_a": "…", "text_b": "…", "kind": "<same_subject_value_diff 或 unit_equiv 或 paraphrase_same_value>"}, …]}'
    "（其余类别 " + "、".join(KINDS) + " 本次不需要）")


def main() -> int:
    before = json.loads(BEFORE.read_text(encoding="utf-8"))
    pq = before["conflicts"]["per_question"]
    have = {(x["text_a"], x["text_b"]) for x in json.loads((OUT / "items.json").read_text(encoding="utf-8"))}
    # 分层：ALBERT 题每 9 个取 1（≤8）、EN-DE BLEU 题每 2 个取 1（≤8）、其余题全取
    arch: list[dict] = []
    for q in pq:
        pairs, n = q["pairs"], len(q["pairs"])
        step = 9 if n > 30 else (2 if n > 8 else 1)
        for p in pairs[::step]:
            if (p["text_a"], p["text_b"]) not in have and \
                    not any(x["text_a"] == p["text_a"] and x["text_b"] == p["text_b"] for x in arch):
                arch.append({"source": "archive", "question": q["question"],
                             "text_a": p["text_a"], "text_b": p["text_b"]})
    # items_b.json 已存在则复用（标注员 B 的标签已按这份条目写好），只补标注
    if (OUT / "items_b.json").exists():
        items = json.loads((OUT / "items_b.json").read_text(encoding="utf-8"))
        n_arch = sum(1 for x in items if x["source"] == "archive")
        n_con = len(items) - n_arch
    else:
        gen, _ = ds.ask_json(SYS_GEN, "请给出 26 对（前 20 对冲突、后 6 对非冲突）。", max_tokens=16000)
        dump(OUT / "constructed_raw_b.json", gen)
        con = [{"source": "constructed", "question": "", "text_a": p["text_a"], "text_b": p["text_b"]}
               for p in gen.get("pairs", []) if p.get("text_a") and p.get("text_b")]
        items = [{"id": f"cf{100 + i:02d}", **x} for i, x in enumerate(arch + con, 1)]
        n_arch, n_con = len(arch), len(con)
        dump(OUT / "items_b.json", items)
    labels, usage = ds.label_batches(items, DEF, ["question", "text_a", "text_b"], batch_size=10, workers=4,
                                     bool_field="is_conflict")
    dump(OUT / "labels_A_b.json", {"annotator": "deepseek-v4.1-flash（阿里云百炼）",
                                   "label_source": "模型标注（非人工）", "n": len(items), "labels": labels,
                                   "usage": usage})
    n_true = sum(1 for v in labels.values() if isinstance(v, dict) and v.get("is_conflict") is True)
    print(f"[G1b] archive {n_arch} · constructed {n_con} · labeled {sum(1 for v in labels.values() if v)} · "
          f"模型判冲突 {n_true} · tokens {usage.get('total_tokens')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
