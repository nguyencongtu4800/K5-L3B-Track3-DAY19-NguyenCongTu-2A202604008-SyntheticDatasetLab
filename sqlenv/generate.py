"""Cho model chạy trong environment: N task x k lượt, ghi mọi lượt vào data/runs.jsonl.

API key: biến môi trường OPENROUTER_API_KEY, hoặc dòng OPENROUTER_API_KEY=... trong file .env (đã gitignore).

Ví dụ:
  python generate.py --n-tasks 10 --k 3                       # đo pass rate thử
  python generate.py --n-tasks 44 --k 4                       # chạy chính
  python generate.py --model reference --n-tasks 5 --k 1      # không gọi API, kiểm pipeline

Chạy lại cùng lệnh sẽ bỏ qua các lượt (model, seed, attempt) đã có: dừng giữa chừng không mất dữ liệu.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

from env import reference_solution, reset, verify
from filter import apply_truncation

API_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "liquid/lfm-3-1.7b:free"
SYSTEM = "You are a careful SQLite expert. Answer with a single SQL query only."


def load_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        for path in (".env", os.path.join("..", ".env")):
            if os.path.exists(path):
                for line in open(path, encoding="utf-8"):
                    if line.strip().startswith("OPENROUTER_API_KEY="):
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        sys.exit("Thiếu OPENROUTER_API_KEY (đặt biến môi trường hoặc ghi vào sqlenv/.env)")
    return key


def call_openrouter(key, model, prompt, temperature, max_tokens, retries=5):
    body = {"model": model, "temperature": temperature, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    headers = {"Authorization": f"Bearer {key}", "X-Title": "lab19-sqlenv"}
    wait = 10
    for attempt in range(retries):
        try:
            r = requests.post(API_URL, headers=headers, json=body, timeout=120)
        except requests.RequestException as e:
            err = f"network: {e}"
        else:
            if r.status_code == 200:
                data = r.json()
                if "choices" in data and data["choices"]:
                    ch = data["choices"][0]
                    return ch["message"].get("content") or "", data.get("usage"), ch.get("finish_reason"), None
                err = f"bad_response: {str(data)[:300]}"
            else:
                err = f"http_{r.status_code}: {r.text[:300]}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    return None, None, None, err  # lỗi không thử lại được (401, 400, 402...)
        print(f"    lỗi ({err[:120]}), chờ {wait}s rồi thử lại", flush=True)
        time.sleep(wait)
        wait *= 2
    return None, None, None, err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL, help="id model OpenRouter, hoặc 'reference'")
    ap.add_argument("--n-tasks", type=int, default=10)
    ap.add_argument("--start-seed", type=int, default=0)
    ap.add_argument("--k", type=int, default=3, help="số lượt mỗi task")
    ap.add_argument("--temperature", type=float, default=0.8)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--delay", type=float, default=4.0, help="giây giữa hai lần gọi (free tier ~20 req/phút)")
    ap.add_argument("--out", default="data/runs.jsonl")
    a = ap.parse_args()

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    done = set()
    if os.path.exists(a.out):
        for line in open(a.out, encoding="utf-8"):
            r = json.loads(line)
            done.add((r["model"], r["seed"], r["attempt"]))
    key = None if a.model == "reference" else load_key()

    n_new = n_pass = n_err = n_invalid = 0
    with open(a.out, "a", encoding="utf-8") as out, \
            open(os.path.join(os.path.dirname(a.out) or ".", "api_errors.jsonl"), "a", encoding="utf-8") as errlog:
        for seed in range(a.start_seed, a.start_seed + a.n_tasks):
            task = reset(seed)
            if not task.valid:
                n_invalid += 1
                print(f"seed {seed}: task hỏng ({task.invalid_reason}), bỏ qua")
                continue
            for att in range(a.k):
                if (a.model, seed, att) in done:
                    continue
                if a.model == "reference":
                    content, usage, finish, err = reference_solution(task), None, "stop", None
                else:
                    content, usage, finish, err = call_openrouter(key, a.model, task.prompt, a.temperature, a.max_tokens)
                    time.sleep(a.delay)
                if err is not None:
                    n_err += 1
                    errlog.write(json.dumps({"model": a.model, "seed": seed, "attempt": att, "error": err,
                                             "time": datetime.now(timezone.utc).isoformat()},
                                            ensure_ascii=False) + "\n")
                    print(f"seed {seed} #{att}: API lỗi, không ghi vào runs ({err[:100]})")
                    if err.startswith(("http_401", "http_402", "http_404")):
                        sys.exit("Lỗi không thử lại được, dừng.")
                    continue
                v = apply_truncation(verify(task, content), finish)
                rec = {"model": a.model, "seed": seed, "attempt": att, "template": task.template,
                       "level": task.level, "question": task.question, "prompt": task.prompt,
                       "output": content, "sql": v["sql"], "passed": v["passed"], "reason": v["reason"],
                       "temperature": a.temperature, "max_tokens": a.max_tokens,
                       "finish_reason": finish, "usage": usage,
                       "time": datetime.now(timezone.utc).isoformat()}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                out.flush()
                n_new += 1
                n_pass += v["passed"]
                print(f"seed {seed:3d} #{att} L{task.level} {task.template:22s} "
                      f"{'PASS' if v['passed'] else 'FAIL'}  {v['reason']}", flush=True)
    print(f"\nLần chạy này: {n_new} lượt mới, {n_pass} PASS, {n_err} lỗi API (không tính), "
          f"{n_invalid} task hỏng bỏ qua. Thống kê đầy đủ: python filter.py")


if __name__ == "__main__":
    main()
