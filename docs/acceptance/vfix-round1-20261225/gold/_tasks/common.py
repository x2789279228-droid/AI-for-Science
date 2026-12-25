"""子代理任务共用的定义与路径（密钥不在此处，只在环境变量 DS_API_KEY）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, r"D:\传智杯\_vfix_tmp")
import ds_client as ds  # noqa: E402,F401

AGENTS = Path(r"D:\传智杯\_vfix_tmp\agents")
DEV_DATA = Path(r"D:\传智杯\scholar-agent\data")
REAL_DATA = Path(r"D:\传智杯\scholar-agent\data-real")
WT = Path(r"D:\传智杯\scholar-agent-perf-closeout")

KINDS = ["same_subject_value_diff", "paraphrase_same_value", "unit_equiv", "version_diff",
         "condition_diff", "cross_entity", "negation", "different_metric"]

DEF_CONFLICT = """你在为「论断冲突检测」标注金标。给你成对的论断，判断它们是否构成冲突。

is_conflict 为 true，当且仅当：两条论断说的是同一主体、同一指标、同一条件（数据集、设置、版本、时间都一样），但给出的值不同——读者应该被提醒把这两句并排看。
下面这些都算 false：
- 主体不同（base 对 big；BERT 对 RoBERTa；ByteNet 对 GNMT）
- 同一个值的改述（数值相同或等价）
- 写法不同但数值等价（88.55% 与 0.8855；1,000 与 1000；3.5 与 3.50）
- 版本不同、时间不同（论文 v1 与 v2；2018 与 2019 的结果）
- 实验条件不同（batch size、embedding size、数据集划分、有无参数共享）
- 一条肯定、一条否定（「降低了」对「未降低」）
- 指标不同（层数对参数量）
kind 从这些里选一个最贴切的：same_subject_value_diff / paraphrase_same_value / unit_equiv / version_diff / condition_diff / cross_entity / negation / different_metric。
reason 用一句话（不超过 30 字）说明判断依据。只依据定义判断，不要猜测任何程序的规则。"""


def dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
