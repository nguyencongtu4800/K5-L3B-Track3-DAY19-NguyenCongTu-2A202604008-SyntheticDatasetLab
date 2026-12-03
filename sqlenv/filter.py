"""Chấm lại toàn bộ data/runs.jsonl bằng verifier (không gọi API), lọc và đếm.

Ra:
  data/kept.jsonl       lượt PASS, đã bỏ trùng (cùng seed + cùng SQL sau chuẩn hoá khoảng trắng/hoa thường)
  data/rejected.jsonl   mọi lượt FAIL kèm lý do
  data/stats.json       số liệu cho README

Chạy:  python filter.py [--model MODEL]
"""
import argparse
import json
import os
import re
from collections import Counter, defaultdict

from env import reset, verify


def apply_truncation(v: dict, finish_reason) -> dict:
    """Lượt FAIL mà model bị cắt vì hết max_tokens (finish_reason == 'length') -> lý do 'truncated'.
    Tách khỏi no_sql/sql_error để không lẫn "hết token" với "viết SQL sai". PASS thì giữ nguyên."""
    if not v["passed"] and finish_reason == "length":
        v = {**v, "reason": f"truncated ({v['reason']})"}
    return v


def norm_sql(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default="data/runs.jsonl")
    ap.add_argument("--model", help="chỉ lấy lượt của model này")
    ap.add_argument("--out-dir", default="data", help="thư mục ghi kept/rejected/stats")
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)

    runs = [json.loads(l) for l in open(a.runs, encoding="utf-8")]
    if a.model:
        runs = [r for r in runs if r["model"] == a.model]

    kept, rejected, seen = [], [], set()
    reasons, dup = Counter(), 0
    per_task = defaultdict(list)
    per_level = defaultdict(lambda: [0, 0])
    per_tpl = defaultdict(lambda: [0, 0])
    mismatch = 0
    for r in runs:
        # chấm lại, không tin cột 'passed' đã lưu
        v = apply_truncation(verify(reset(r["seed"], r["template"]), r["output"]), r.get("finish_reason"))
        mismatch += v["passed"] != r["passed"]
        reason = re.sub(r" \(.*", "", v["reason"]).split(":")[0]
        reasons[reason] += 1
        per_task[(r["model"], r["seed"])].append(v["passed"])
        per_level[r["level"]][0] += v["passed"]
        per_level[r["level"]][1] += 1
        per_tpl[r["template"]][0] += v["passed"]
        per_tpl[r["template"]][1] += 1
        if v["passed"]:
            key = (r["seed"], norm_sql(v["sql"]))
            if key in seen:
                dup += 1
                continue
            seen.add(key)
            kept.append({"seed": r["seed"], "template": r["template"], "level": r["level"],
                         "question": r["question"], "prompt": r["prompt"], "sql": v["sql"], "model": r["model"]})
        else:
            rejected.append({"seed": r["seed"], "attempt": r["attempt"], "template": r["template"],
                             "question": r["question"], "output": r["output"], "sql": v["sql"],
                             "reason": v["reason"], "model": r["model"]})

    mixed = sum(1 for o in per_task.values() if any(o) and not all(o))
    all_pass = sum(1 for o in per_task.values() if all(o))
    all_fail = sum(1 for o in per_task.values() if not any(o))
    n_pass = sum(reasons[k] for k in reasons if k == "ok")
    stats = {
        "models": sorted({r["model"] for r in runs}),
        "runs_total": len(runs),
        "pass": n_pass,
        "fail": len(runs) - n_pass,
        "pass_rate": round(n_pass / len(runs), 3) if runs else None,
        "kept_after_dedupe": len(kept),
        "duplicates_dropped": dup,
        "fail_reasons": {k: c for k, c in reasons.most_common() if k != "ok"},
        "tasks": len(per_task),
        "tasks_mixed_pass_fail": mixed,
        "tasks_all_pass": all_pass,
        "tasks_all_fail": all_fail,
        "pass_rate_by_level": {f"L{k}": f"{p}/{n}" for k, (p, n) in sorted(per_level.items())},
        "pass_rate_by_template": {k: f"{p}/{n}" for k, (p, n) in sorted(per_tpl.items())},
        "stored_verdict_mismatch": mismatch,
    }
    with open(os.path.join(a.out_dir, "kept.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in kept)
    with open(os.path.join(a.out_dir, "rejected.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rejected)
    with open(os.path.join(a.out_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)

    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print("\nMột mẫu bị loại cho mỗi lý do:")
    shown = set()
    for x in rejected:
        r = re.sub(r" \(.*", "", x["reason"]).split(":")[0]
        if r not in shown:
            shown.add(r)
            print(f"- [{x['reason']}] seed {x['seed']} ({x['template']}): {(x['sql'] or x['output'] or '')[:160]!r}")


if __name__ == "__main__":
    main()
