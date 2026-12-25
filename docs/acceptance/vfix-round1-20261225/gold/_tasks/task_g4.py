"""G4 · 记忆—论断冲突合成集：模型生成 20 案例（不带答案）→ 模型用统一冲突定义盲标。

产物：D:\\传智杯\\_vfix_tmp\\agents\\g4\\cases.json（不含标签）· labels_A.json（逐对标注）
用法：DS_API_KEY=... python -X utf8 task_g4.py
"""
from __future__ import annotations

import sys

from common import AGENTS, DEF_CONFLICT, dump, ds  # noqa: E402

OUT = AGENTS / "g4"

SYS_GEN = """你在为「记忆—论文论断冲突检测」构造测试样例。
背景：系统里存着用户早先说过的话（记忆事件，第一人称，像「我假设稀疏注意力能把长文本推理的显存占用降低 40%」）；回答论文问题时会从证据里抽出论断（第三人称陈述句）。要检测的是：记忆与某条论断是否说的同一件事但数值不同。
请构造 20 个案例。每个案例：1 条记忆事件 memory（第一人称，15 到 40 字，含一个数值）和 3 条论文论断 claims（第三人称陈述句，15 到 40 字，各含数值或明确条件）。
案例要混合下面五种情形，每种至少 3 个：
A 某条论断与记忆同主体、同指标、同条件，但数值不同；
B 论断与记忆主体不同（别的模型/别的方法）；
C 某条论断是记忆的同值改述或等价写法（百分数与小数、单位换算、千分位）；
D 某条论断的实验条件、数据集或版本与记忆不同；
E 某条论断与记忆一条肯定、一条否定。
同一案例里的 3 条论断不要互相雷同。主题分散：NLP、CV、推荐、生物信息、材料、气候、医学、机器人。
不要在任何字段里写出情形代号或「应该/不应该」之类提示。只输出 JSON：
{"cases": [{"id": "mc01", "topic": "…", "memory": "…", "claims": ["…", "…", "…"]}, …]}"""


def main() -> int:
    gen, _ = ds.ask_json(SYS_GEN, "请给出 20 个案例。", max_tokens=6000)
    cases = []
    for i, c in enumerate(gen.get("cases") or [], 1):
        mem = str(c.get("memory") or "").strip()
        claims = [str(x).strip() for x in (c.get("claims") or []) if str(x).strip()]
        if mem and len(claims) >= 2:
            cases.append({"case_id": f"mc{i:02d}", "topic": str(c.get("topic") or ""),
                          "memory": mem, "claims": claims})
    items, n = [], 0
    for c in cases:
        for j, cl in enumerate(c["claims"]):
            n += 1
            items.append({"id": f"{c['case_id']}-{j + 1}", "memory": c["memory"], "claim": cl,
                          "topic": c["topic"]})
    labels, usage = ds.label_batches(items, DEF_CONFLICT, ["memory", "claim"], batch_size=15, workers=4)
    dump(OUT / "cases.json", cases)
    dump(OUT / "labels_A.json", {"label_source": "模型标注（deepseek-v4.1-flash，阿里云百炼；非人工）",
                                 "n_cases": len(cases), "n_pairs": len(items), "labels": labels, "usage": usage})
    n_true = sum(1 for v in labels.values() if isinstance(v, dict) and v.get("is_conflict") is True)
    print(f"[G4] cases {len(cases)} · pairs {len(items)} · labeled {len(labels)} · 判为冲突 {n_true} · "
          f"tokens {usage.get('total_tokens')}")
    for c in cases:
        print(f"  {c['case_id']} [{c['topic']}] M: {c['memory']}")
        for j, cl in enumerate(c["claims"], 1):
            lab = labels.get(f"{c['case_id']}-{j}") or {}
            print(f"      {j}. {'X' if lab.get('is_conflict') else '-'} {cl}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
