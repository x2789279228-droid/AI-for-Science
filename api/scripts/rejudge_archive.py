#!/usr/bin/env python
"""修复五轮（P1-1）离线复判归档答案：不跑管线，只换判卷规则 / 金标。

口径：
  - 归档答案：docs/acceptance/vfix-round4-20261225/final_eval/{auto,deep}/eval_gold.json
    的 per_question 里 tag=core_answer 的 answer 原文（问答管线原输出）；
  - 旧金标：基线提交（默认 12655ffc）的 api/scripts/goldset_core.json；
    新金标：当前 scripts/goldset_core.json；
  - 旧判卷提示词：基线提交的 api/app/prompts/eval_judge.yaml（version 1.0.0）；
    新判卷提示词：当前 app/prompts/eval_judge.yaml（version 1.1.0）；
  - 四格：(旧判卷×旧金标) 直接用归档结果（不调 LLM）；其余三格调 LLM。
    新旧金标对某题完全相同时复用调用，只补一格新判卷；
  - 本题新金标 kind 不是 answer（如 twin_09 补成 time_window）时，新金标两格记
    excluded_kind:<kind>（与 core_answer_metrics 跳过 time_window 的口径一致）。

用法（在 api/ 下，判卷模型走 env 覆盖，不写 .env）：
  python scripts/rejudge_archive.py --model qwen3.7-plus --workers 4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "api"

COMBOS = ("old_judge_old_gold", "new_judge_old_gold",
          "old_judge_new_gold", "new_judge_new_gold")


def _git_show(ref: str, path: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(ROOT), "show", f"{ref}:{path}"],
        text=True, encoding="utf-8")


def _load_prompt(yaml_text: str) -> tuple[str, str]:
    data = yaml.safe_load(yaml_text)
    return data["variants"]["default"]["system_answer"], str(data.get("version", "?"))


def _gold_view(entry: dict) -> dict:
    exp = entry.get("expect") or {}
    return {
        "question": entry.get("question", ""),
        "reference_answer": exp.get("reference_answer", ""),
        "key_points": exp.get("key_points") or [],
        "must_not_claim": exp.get("must_not_claim") or [],
        # eval_gold.core_answer_metrics：缺失 kind 默认按普通问答题判（旧口径）
        "kind": exp.get("kind") or "answer",
    }


def _sig(gv: dict) -> str:
    return json.dumps(gv, ensure_ascii=False, sort_keys=True)


def _user_text(gv: dict, candidate: str) -> str:
    return (
        f"<question>{gv['question']}</question>\n"
        f"<reference>{gv['reference_answer']}</reference>\n"
        f"<key_points>{'; '.join(gv['key_points']) or '（无）'}</key_points>\n"
        f"<must_not_claim>{'; '.join(gv['must_not_claim']) or '（无）'}</must_not_claim>\n"
        f"<candidate>{candidate}</candidate>\n"
        "请输出判定 JSON。"
    )


def _call_judge(system_prompt: str, version: str, gv: dict, candidate: str,
                model: str) -> dict:
    """一次判卷调用（与 eval_judge.judge_answer 同契约；audit=False 不写 qa_logs）。"""
    from app.llm.client import chat_json_validated
    from app.llm.schemas import JudgeAnswer

    user = _user_text(gv, candidate)
    try:
        res = chat_json_validated(
            [{"role": "system", "content": system_prompt},
             {"role": "user", "content": user}],
            JudgeAnswer, retries=1, module="eval_judge",
            audit_prompt=user[:200], prompt_version=version,
            model=model, temperature=0, max_tokens=1024,
            thinking="disabled", audit=False)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "judge_failed": True,
                "error": f"{type(e).__name__}: {e}", "prompt_version": version}
    if res is None:
        return {"ok": False, "judge_failed": True,
                "error": "judge_failed：返回未通过契约校验（畸形/缺字段）",
                "prompt_version": version}
    return {"ok": True, "judge_failed": False, "prompt_version": version,
            "correctness": res["correctness"],
            "missing_points": res.get("missing_points") or [],
            "extra_claims": res.get("extra_claims") or [],
            "reason": res.get("reason") or ""}


def _agg(rows: list[dict], combo: str) -> dict:
    cats: dict[str, list[str]] = {}
    for r in rows:
        v = r.get(combo)
        if not isinstance(v, dict):
            continue
        if v.get("excluded"):
            continue
        cat = r.get("category", "")
        if v.get("ok"):
            cats.setdefault(cat, []).append(str(v.get("correctness") or ""))
        else:
            cats.setdefault(cat, []).append("judge_failed")
    out = {}
    for cat, vs in sorted(cats.items()):
        n = len(vs)
        correct = sum(1 for x in vs if x == "correct")
        out[cat] = {
            "n": n,
            "correct": correct,
            "rate": round(correct / n, 3) if n else None,
            "small_sample": n < 3,
            "failed": sum(1 for x in vs if x == "judge_failed"),
        }
    return out


def _fmt_cell(cell: dict | None) -> str:
    if not cell:
        return "—"
    if cell.get("excluded"):
        return f"排除({cell.get('excluded')})"
    if cell.get("judge_failed"):
        return "判卷失败"
    res = cell.get("correctness", "?")
    return {"correct": "对", "partial": "部分", "incorrect": "错"}.get(res, res)


def _main() -> int:
    ap = argparse.ArgumentParser(description="P1-1 离线复判归档答案（旧/新判卷 × 旧/新金标）")
    ap.add_argument("--baseline-ref", default="12655ffc")
    ap.add_argument("--archive-dir",
                    default=str(ROOT / "docs/acceptance/vfix-round4-20261225/final_eval"))
    ap.add_argument("--new-goldset", default=str(API / "scripts/goldset_core.json"))
    ap.add_argument("--new-prompt", default=str(API / "app/prompts/eval_judge.yaml"))
    ap.add_argument("--out-md",
                    default=str(ROOT / "docs/acceptance/vfix-round5-20261226/P1-1_rejudge.md"))
    ap.add_argument("--out-json",
                    default=str(ROOT / "docs/acceptance/vfix-round5-20261226/P1-1_rejudge.json"))
    ap.add_argument("--profiles", default="auto,deep")
    ap.add_argument("--model", default="")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="调试：每题最多 N 条")
    args = ap.parse_args()

    old_gold = json.loads(_git_show(args.baseline_ref, "api/scripts/goldset_core.json"))
    old_entries = old_gold.get("questions") or old_gold
    new_gold = json.loads(Path(args.new_goldset).read_text(encoding="utf-8"))
    new_entries = new_gold.get("questions") or new_gold
    old_by_q = {e["question"]: e for e in old_entries}
    new_by_id = {e["id"]: e for e in new_entries}

    old_sys, old_ver = _load_prompt(
        _git_show(args.baseline_ref, "api/app/prompts/eval_judge.yaml"))
    new_sys, new_ver = _load_prompt(Path(args.new_prompt).read_text(encoding="utf-8"))
    from app.config import settings
    model = args.model or settings.eval_judge_model or settings.llm_model
    if not model:
        print("缺少判卷模型：传 --model 或配置 EVAL_JUDGE_MODEL / LLM_MODEL", file=sys.stderr)
        return 2

    # 先构造任务（去重），再并发调用
    items: list[dict] = []
    unique: dict[tuple[str, str, str], dict] = {}
    call_no = 0
    for prof in [p.strip() for p in args.profiles.split(",") if p.strip()]:
        arch = json.loads((Path(args.archive_dir) / prof / "eval_gold.json")
                          .read_text(encoding="utf-8"))
        old_rows = {r["id"]: r for r in (arch.get("core_answer") or {}).get("judge_rows") or []
                    if r.get("category") not in ("abstain_in_corpus", "abstain_ood")}
        answers = [x for x in (arch.get("per_question") or [])
                   if x.get("tag") == "core_answer"]
        if args.limit:
            answers = answers[:args.limit]
        for a in answers:
            q = a.get("question") or ""
            old_e = old_by_q.get(q)
            if old_e is None:
                continue
            eid = old_e["id"]
            new_e = new_by_id.get(eid)
            if new_e is None:
                continue
            old_gv, new_gv = _gold_view(old_e), _gold_view(new_e)
            changed = _sig(old_gv) != _sig(new_gv)
            oo_row = old_rows.get(eid) or {}
            oo = ({"ok": bool(oo_row.get("ok")), "judge_failed": bool(oo_row.get("judge_failed")),
                   "correctness": oo_row.get("correctness"),
                   "prompt_version": oo_row.get("prompt_version"),
                   "missing_points": oo_row.get("missing_points") or [],
                   "extra_claims": oo_row.get("extra_claims") or [],
                   "reason": oo_row.get("reason") or ""}
                  if oo_row else {"ok": False, "judge_failed": True,
                                  "error": "archive_missing", "prompt_version": old_ver})

            def need(judge: str, gv: dict, q_text: str, candidate: str, tag: str) -> dict:
                nonlocal call_no
                if gv["kind"] != "answer":
                    return {"excluded": f"kind={gv['kind']}"}
                key = (judge, _sig(gv), q_text,
                       hashlib.sha1(candidate.encode("utf-8")).hexdigest()[:16])
                if key not in unique:
                    call_no += 1
                    unique[key] = {"judge": judge, "gv": gv, "candidate": candidate,
                                   "key": tag}
                return {"__task__": key}

            answer_text = a.get("answer") or ""
            row = {"profile": prof, "id": eid, "category": old_e.get("category", ""),
                   "gold_changed": changed, "question": q, "answer": answer_text,
                   "old_question": old_gv["question"], "new_question": new_gv["question"]}
            row["old_judge_old_gold"] = oo
            if not changed:
                # 旧金标=新金标：新判卷×旧金标 与 新判卷×新金标 同一输入；
                # 旧判卷×新金标 与归档旧判卷×旧金标 同一输入（直接复用，不重调）。
                row["_new_judge_old_gold"] = need("new", new_gv, q, answer_text,
                                                  f"{prof}:{eid}:new")
                row["_old_judge_new_gold"] = oo
                row["_new_judge_new_gold"] = row["_new_judge_old_gold"]
            else:
                row["_new_judge_old_gold"] = need("new", old_gv, old_gv["question"],
                                                  answer_text, f"{prof}:{eid}:new-old")
                row["_old_judge_new_gold"] = need("old", new_gv, new_gv["question"],
                                                  answer_text, f"{prof}:{eid}:old-new")
                row["_new_judge_new_gold"] = need("new", new_gv, new_gv["question"],
                                                  answer_text, f"{prof}:{eid}:new-new")
            items.append(row)

    print(f"[rejudge] 题目 {len(items)} 条 · 唯一判卷调用 {len(unique)} 次 · model={model} "
          f"old_prompt={old_ver} new_prompt={new_ver}", flush=True)

    results: dict[tuple[str, str, str], dict] = {}
    t0 = time.time()
    if unique:
        def run_one(key_task: tuple[tuple[str, str, str], dict]):
            key, t = key_task
            sys_prompt, version = (old_sys, old_ver) if t["judge"] == "old" else (new_sys, new_ver)
            return key, _call_judge(sys_prompt, version, t["gv"], t["candidate"], model)

        tasks = list(unique.items())
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            futs = [ex.submit(run_one, it) for it in tasks]
            for done, fut in enumerate(futs, 1):
                key, res = fut.result()
                results[key] = res
                if done % 20 == 0 or done == len(futs):
                    print(f"[rejudge] {done}/{len(futs)} · {time.time() - t0:.1f}s", flush=True)

    # 回填任务结果
    for row in items:
        for combo in COMBOS:
            v = row.get(combo)
            if v is None and f"_{combo}" in row:
                v = row.pop(f"_{combo}")
            if isinstance(v, dict) and "__task__" in v:
                v = results.get(v["__task__"], {"ok": False, "judge_failed": True,
                                                "error": "task_missing"})
            row[combo] = v
        for k in [k for k in list(row) if k.startswith("_")]:
            row.pop(k, None)

    profiles = sorted({r["profile"] for r in items})
    agg = {p: {c: _agg([r for r in items if r["profile"] == p], c) for c in COMBOS}
           for p in profiles}

    # JSON 落盘
    out_json = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "baseline_ref": args.baseline_ref,
        "model": model,
        "old_prompt_version": old_ver,
        "new_prompt_version": new_ver,
        "new_goldset_version": new_gold.get("version") if isinstance(new_gold, dict) else "",
        "judge_calls": len(unique),
        "items": [{k: v for k, v in r.items() if k != "answer"} for r in items],
        "aggregate": agg,
    }
    Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_json).write_text(json.dumps(out_json, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    # Markdown 落盘
    L: list[str] = []
    L.append("# P1-1 离线复判 · 归档答案（旧/新判卷 × 旧/新金标）")
    L.append("")
    L.append(f"- 生成时间：{out_json['time']}")
    L.append(f"- 归档：`{args.archive_dir}`（auto / deep 的 `per_question` core_answer）")
    L.append(f"- 旧金标：`{args.baseline_ref}` 的 `api/scripts/goldset_core.json`；"
             f"新金标：`{args.new_goldset}`（{out_json['new_goldset_version']}）")
    L.append(f"- 旧判卷提示词：{old_ver}；新判卷提示词：{new_ver}；判卷模型：`{model}`")
    L.append(f"- 实际 LLM 判卷调用：{len(unique)} 次（旧判卷×旧金标用归档结果；"
             f"新旧金标完全相同的题复用新判卷调用；新金标 kind≠answer 的题两格排除）")
    L.append("")
    L.append("## 1. 分类判对率（每类带 n；n<3 标「样本过小，仅列示」）")
    L.append("")
    for prof in profiles:
        L.append(f"### {prof}")
        L.append("")
        L.append("| 类别 | n | 旧判卷×旧金标 | 新判卷×旧金标 | 旧判卷×新金标 | 新判卷×新金标 | 备注 |")
        L.append("|---|---|---|---|---|---|---|")
        cats = sorted(set().union(*[set(agg[prof][c]) for c in COMBOS]))
        for cat in cats:
            cells = []
            for c in COMBOS:
                cell = agg[prof][c].get(cat)
                if not cell:
                    cells.append("—")
                    continue
                mark = " ⚠ 小样本" if cell["small_sample"] else ""
                cells.append(f"{cell['correct']}/{cell['n']} = {cell['rate']}{mark}")
            note = "样本过小，仅列示" if any(
                (agg[prof][c].get(cat) or {}).get("small_sample") for c in COMBOS) else ""
            L.append(f"| {cat} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} | {note} |")
        L.append("")
    L.append("## 2. 逐行翻转表（四格结果不全相同或金标有变更的题）")
    L.append("")
    L.append("| profile | id | 类别 | 金标变更 | 旧判×旧金 | 新判×旧金 | 旧判×新金 | 新判×新金 | 新判卷理由 / 判卷失败 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    def _outcome(v: object) -> str:
        if not isinstance(v, dict):
            return "missing"
        if v.get("excluded"):
            return f"excluded:{v['excluded']}"
        if v.get("judge_failed"):
            return "judge_failed"
        return str(v.get("correctness") or "?")

    flips = [r for r in items if r.get("gold_changed")
             or len({_outcome(r.get(c)) for c in COMBOS}) > 1]
    for r in flips:
        cells = [_fmt_cell(r.get(c)) for c in COMBOS]
        reasons = []
        for c in ("new_judge_new_gold", "new_judge_old_gold"):
            v = r.get(c)
            if isinstance(v, dict) and v.get("reason"):
                reasons.append(v["reason"])
                break
        failed = [c for c in COMBOS if isinstance(r.get(c), dict) and r[c].get("judge_failed")]
        note = "; ".join(reasons[:1]) or ("判卷失败: " + ",".join(failed) if failed else "")
        note = note.replace("|", "/").replace("\n", " ")[:220]
        L.append(f"| {r['profile']} | {r['id']} | {r['category']} | "
                 f"{'是' if r['gold_changed'] else '否'} | {cells[0]} | {cells[1]} | "
                 f"{cells[2]} | {cells[3]} | {note} |")
    L.append("")
    L.append("## 3. 翻转统计")
    L.append("")
    for prof in profiles:
        for c in COMBOS:
            n = sum(1 for r in items if r["profile"] == prof and isinstance(r.get(c), dict)
                    and not r[c].get("excluded"))
            fails = sum(1 for r in items if r["profile"] == prof and isinstance(r.get(c), dict)
                        and r[c].get("judge_failed"))
            correct = sum(1 for r in items if r["profile"] == prof and isinstance(r.get(c), dict)
                          and r[c].get("correctness") == "correct")
            L.append(f"- {prof} · {c}：n={n} · 判对={correct} · 判卷失败={fails}")
    L.append("")
    Path(args.out_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_md).write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"[rejudge] 写出 {args.out_md} · {args.out_json} · {time.time() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
