#!/usr/bin/env python3
"""Developer tool: compare Harbor verifier rewards with blind quality judgements.

  compare.py BENCH RUNS OUT
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

DEV_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = DEV_DIR.parent / "skills" / "oh-my-bench" / "scripts"
sys.path[:0] = [str(DEV_DIR), str(SCRIPTS_DIR)]

from common import iter_harbor_trials, read_json, read_toml, write_json  # noqa: E402
from evaluate import solver_slug  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bench", type=Path)
    ap.add_argument("runs", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    bench, runs, out = a.bench.resolve(), a.runs.resolve(), a.out.resolve()

    bench_tasks: dict[str, tuple[str, str]] = {}
    for toml_path in sorted(bench.glob("*/tasks/*/task.toml")):
        cfg = read_toml(toml_path)
        pattern = cfg["metadata"]["pattern"]
        task = toml_path.parent.name
        tname = cfg["task"]["name"]
        bench_tasks[tname] = (pattern, task)

    latest_job: dict[tuple[str, str], Path] = {}
    grouped: dict[tuple[str, str, Path], list[tuple[float | None, str]]] = defaultdict(list)
    for trial_dir, data in iter_harbor_trials([runs]):
        tname = data["task_name"]
        if tname not in bench_tasks:
            continue
        slug = solver_slug(data)
        rewards = (data.get("verifier_result") or {}).get("rewards") or {}
        job_dir = trial_dir.parent
        latest_job[(tname, slug)] = job_dir
        grouped[(tname, slug, job_dir)].append((rewards.get("reward"), str(trial_dir)))

    harbor_trials: dict[tuple[str, str], tuple[float | None, float, str]] = {}
    for (tname, slug), job_dir in latest_job.items():
        attempts = grouped[(tname, slug, job_dir)]
        last_raw = float(attempts[-1][0]) if attempts[-1][0] is not None else None
        eff_vals = [float(r) if r is not None else 0.0 for r, _ in attempts]
        eff_mean = round(sum(eff_vals) / len(eff_vals), 4)
        harbor_trials[(tname, slug)] = (last_raw, eff_mean, attempts[-1][1])

    rows, reviews = [], []
    for tname, (pattern, task) in bench_tasks.items():
        tdir = out / pattern / task
        rv = tdir / "review.json"
        if rv.is_file():
            reviews.append({"pattern": pattern, "task": task, **read_json(rv)})
        if not tdir.is_dir():
            continue
        for ad in sorted(p for p in tdir.glob("*") if p.is_dir()):
            qfile = ad / "quality.json"
            if not qfile.is_file() or (tname, ad.name) not in harbor_trials:
                continue
            s, _, trial_dir = harbor_trials[(tname, ad.name)]
            if s is None:
                continue
            q = read_json(qfile)
            rows.append({
                "pattern": pattern,
                "task": task,
                "model": ad.name,
                "trial_dir": trial_dir,
                "score": float(s),
                "acceptable": bool(q.get("acceptable")),
                "quality": q.get("quality"),
                "why": q.get("why", ""),
            })

    agree = [r for r in rows if (r["score"] >= 0.5) == r["acceptable"]]
    by = defaultdict(lambda: [0, 0])
    for r in rows:
        by[r["pattern"]][1] += 1
        by[r["pattern"]][0] += r in agree
    print(f"attempts: {len(rows)}  agreement: {len(agree)}/{len(rows)} = {len(agree) / max(1, len(rows)):.0%}")
    print(f"acceptable attempts: {sum(r['acceptable'] for r in rows)}")
    for p, (acc, n) in sorted(by.items()):
        print(f"  {p:32s} {acc}/{n}")
    if reviews:
        n = len(reviews)
        ok = [r for r in reviews if r.get("faithful") and r.get("leak_free") and r.get("user_like_prompt")]
        print(f"tasks reviewed: {n}  faithful+leak-free+user-like: {len(ok)}/{n} = {len(ok) / n:.0%}")
        for r in reviews:
            if r not in ok:
                print(f"  task issue {r['pattern']}/{r['task']}: {r.get('notes', '')[:200]}")
    by_model, by_task = defaultdict(list), defaultdict(dict)
    for (tname, slug), (_, eff_score, _) in harbor_trials.items():
        by_model[slug].append(eff_score)
        by_task[tname][slug] = eff_score
    n_solvers = len(by_model)
    print("mean score per solver: " + ", ".join(f"{m} {sum(v) / len(v):.2f}" for m, v in sorted(by_model.items())))
    full = [k for k, v in by_task.items() if n_solvers >= 2 and len(v) == n_solvers and min(v.values()) >= 0.9]
    print(f"saturated tasks (every solver >= 0.9): {len(full)}/{len(bench_tasks)} = {len(full) / max(1, len(bench_tasks)):.0%}")
    if reviews:
        fair = [r for r in reviews if bool(r.get("fair_difficulty"))]
        print(f"fair difficulty: {len(fair)}/{len(reviews)}")
        for r in reviews:
            if r not in fair:
                print(f"  unfair difficulty {r['pattern']}/{r['task']}: {r.get('notes', '')[:200]}")
    dis = [r for r in rows if r not in agree]
    print("disagreements:")
    for r in dis:
        side = "acceptable but scored low" if r["acceptable"] else "unacceptable but scored high"
        print(f"  {r['pattern']}/{r['task']}/{r['model']}: score {r['score']} — {side}. {r['why'][:160]}")
    write_json(out / "comparison.json", {"rows": rows, "reviews": reviews, "disagreements": dis})


if __name__ == "__main__":
    main()
