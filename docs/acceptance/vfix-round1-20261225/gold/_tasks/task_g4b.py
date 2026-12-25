"""G4 补充：再生成 8 个含冲突的合成案例（4 个「记忆与论断句式相同、只换数值」+ 4 个「换一种说法」），
盲标 A。目的：让保守版规则有机会产出预测，精确率才有定义（第一批 5 个冲突对全是改述，规则 0 预测）。

产物：g4/cases_b.json · labels_A_b.json
用法：DS_API_KEY=... python -X utf8 task_g4b.py
"""
from __future__ import annotations

import json
import sys

from common import AGENTS, DEF_CONFLICT as DEF, dump, ds  # noqa: E402

OUT = AGENTS / "g4"
SYS_GEN = """你在为「记忆—论文论断冲突检测」构造测试样例，共 8 个案例。
背景：系统里存着用户早先说过的话（记忆事件，第一人称，像「我记录 ResNet-50 在 ImageNet 上的准确率为 76.1%」）；回答论文问题时会从证据里抽出论断（第三人称陈述句）。
每个案例：1 条记忆事件 memory（第一人称，15 到 40 字，含一个数值）和 3 条论文论断 claims（第三人称陈述句，15 到 40 字）。
要求：每个案例里恰好有 **1 条**论断与记忆构成冲突——同一主体、同一指标、同一条件，但数值不同；另外 2 条论断不构成冲突（主体不同、或数据集/条件不同、或指标不同）。
前 4 个案例：那条冲突论断要与记忆**句式相同、只换数值**（除了人称和数值，其余字词尽量一样，例如「我记录 X 在 Y 上的准确率为 76.1%」对「X 在 Y 上的准确率为 74.3%」）。
后 4 个案例：那条冲突论断要**换一种说法**（语序、句式、指标名的说法不同，但意思相同）。
主题分散，不要和推荐系统、图像分类重复太多。不要写出任何「这是冲突」之类的提示。
只输出 JSON：{"cases": [{"id": "mc21", "topic": "…", "memory": "…", "claims": ["…", "…", "…"]}, …]}"""


def main() -> int:
    if (OUT / "cases_b.json").exists():
        cases = json.loads((OUT / "cases_b.json").read_text(encoding="utf-8"))
    else:
        gen, _ = ds.ask_json(SYS_GEN, "请给出 8 个案例。", max_tokens=8000)
        cases = []
        for i, c in enumerate(gen.get("cases") or [], 21):
            mem = str(c.get("memory") or "").strip()
            claims = [str(x).strip() for x in (c.get("claims") or []) if str(x).strip()]
            if mem and len(claims) == 3:
                cases.append({"case_id": f"mc{i:02d}", "topic": str(c.get("topic") or ""),
                              "memory": mem, "claims": claims})
        dump(OUT / "cases_b.json", cases)
    items = [{"id": f"{c['case_id']}-{j}", "memory": c["memory"], "claim": cl, "topic": c["topic"]}
             for c in cases for j, cl in enumerate(c["claims"], 1)]
    labels, usage = ds.label_batches(items, DEF, ["memory", "claim"], batch_size=8, workers=3, bool_field="is_conflict")
    dump(OUT / "labels_A_b.json", {"label_source": "模型标注（deepseek-v4.1-flash，阿里云百炼；非人工）",
                                   "n_cases": len(cases), "n_pairs": len(items), "labels": labels, "usage": usage})
    print(f"[G4b] cases {len(cases)} · pairs {len(items)} · labeled {len(labels)}")
    for c in cases:
        print(f"  {c['case_id']} [{c['topic']}] M: {c['memory']}")
        for j, cl in enumerate(c["claims"], 1):
            print(f"      {j}. {cl}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
