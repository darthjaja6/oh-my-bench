#!/usr/bin/env python3
"""Summarize Harbor trial runs on an OhMyBench benchmark into a personal model report.

  report.py BENCH_DIR RUN_DIR [RUN_DIR ...] [--out REPORT_MD] [--json REPORT_JSON] [--html REPORT_HTML]

BENCH_DIR is `WS/benchmarks` (containing `<pattern>/core.json` and `<pattern>/tasks/<task-id>/task.toml`).
Each RUN_DIR is a Harbor job folder (or parent of Harbor job folders) containing `*/result.json`.
The visual HTML report is always written (default `WS/report.html`).
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from common import iter_harbor_trials, read_json, read_toml, solver_label, write_json
from report_html import build_html

TIE_EPS = 0.03


def load_workspace_metadata(bench_dir: Path) -> tuple[dict[str, dict], list[dict]]:
    ws = bench_dir.parent
    patterns_by_id: dict[str, dict] = {}
    pfile = ws / "patterns.json"
    if pfile.is_file():
        for p in read_json(pfile)["patterns"]:
            patterns_by_id[p["id"]] = p

    excluded: list[dict] = []
    sfile = ws / "selection.json"
    if sfile.is_file():
        for item in read_json(sfile)["excluded"]:
            pid = item["pattern"]
            pinfo = patterns_by_id.get(pid) or {}
            excluded.append({
                "pattern": pid,
                "name": pinfo.get("name", pid),
                "description": pinfo.get("description", ""),
                "reason": item["reason"],
            })
    return patterns_by_id, excluded


def load_task_catalog(bench_dir: Path, patterns_by_id: dict[str, dict]) -> dict[str, dict]:
    catalog = {}
    pattern_meta: dict[str, tuple[str, str]] = {}
    for toml_path in sorted(bench_dir.glob("*/tasks/*/task.toml")):
        cfg = read_toml(toml_path)
        tsec = cfg["task"]
        meta = cfg["metadata"]
        pattern = meta["pattern"]
        tid = toml_path.parent.name
        key = tsec["name"]
        if pattern not in pattern_meta:
            core = read_json(bench_dir / pattern / "core.json")
            inp_file = bench_dir / pattern / "input.json"
            desc = (patterns_by_id.get(pattern) or {}).get("description") or (
                read_json(inp_file)["pattern"]["description"] if inp_file.is_file() else ""
            )
            pattern_meta[pattern] = (core["name"], desc)
        pname, pdesc = pattern_meta[pattern]
        catalog[key] = {
            "key": key,
            "pattern": pattern,
            "pattern_name": pname,
            "pattern_description": pdesc,
            "task": tid,
            "title": tsec["description"],
        }
    return catalog


def collect_trials(run_dirs: list[Path], catalog: dict[str, dict]) -> list[dict]:
    """Keep the latest Harbor job's trials per (pattern, task, model).

    Failed, timed-out, or unattempted tasks count as 0.0 in model means so a crashing
    or aborted solver never gains survivorship advantage over one that finishes every task.
    """
    latest_job_by_key: dict[tuple[str, str, str], Path] = {}
    grouped: dict[tuple[str, str, str, Path], list[dict]] = defaultdict(list)

    for trial_dir, data in iter_harbor_trials(run_dirs):
        info = catalog.get(data["task_name"])
        if not info:
            continue
        model = solver_label(data)
        rewards = (data.get("verifier_result") or {}).get("rewards") or {}
        score = rewards.get("reward")
        exc = data.get("exception_info")
        details_path = trial_dir / "verifier" / "details.json"
        details = read_json(details_path) if details_path.is_file() else {}
        job_dir = trial_dir.parent
        key = (info["pattern"], info["task"], model)
        latest_job_by_key[key] = job_dir
        grouped[(*key, job_dir)].append({
            "pattern": info["pattern"],
            "pattern_name": info["pattern_name"],
            "task": info["task"],
            "title": info["title"],
            "model": model,
            "raw_score": float(score) if score is not None else None,
            "effective_score": float(score) if score is not None else 0.0,
            "checks": details.get("checks") or [],
            "rubric": details.get("rubric") or [],
            "error": (
                f"{exc.get('exception_type')}: {exc.get('exception_message', '')[:200]}"
                if exc
                else ("missing verifier reward" if score is None else None)
            ),
            "trial_dir": str(trial_dir),
        })

    out = []
    for key, job_dir in sorted(latest_job_by_key.items()):
        attempts = grouped[(*key, job_dir)]
        raw_scores = [a["raw_score"] for a in attempts if a["raw_score"] is not None]
        eff_score = round(sum(a["effective_score"] for a in attempts) / len(attempts), 4)
        raw_mean = round(sum(raw_scores) / len(raw_scores), 4) if raw_scores else None
        last = attempts[-1]
        errors = [a["error"] for a in attempts if a["error"]]
        out.append({
            "pattern": last["pattern"],
            "pattern_name": last["pattern_name"],
            "task": last["task"],
            "title": last["title"],
            "model": last["model"],
            "score": eff_score,
            "raw_score": raw_mean,
            "completed": bool(raw_scores),
            "passed": eff_score >= 0.5,
            "attempts": len(attempts),
            "checks": last["checks"],
            "rubric": last["rubric"],
            "error": "; ".join(errors) if errors else None,
            "trial_dir": last["trial_dir"],
        })
    return out


def winner_text(
    scores_by_model: dict[str, float],
    attempted_by_model: dict[str, int],
    expected_tasks: int,
) -> str:
    if not scores_by_model:
        return "no scores"
    if len(scores_by_model) == 1:
        m, s = next(iter(scores_by_model.items()))
        n = attempted_by_model.get(m, 0)
        suffix = f" ({n}/{expected_tasks} tasks run)" if n < expected_tasks else ""
        return f"{m} ({s:.2f}){suffix}"
    if any(attempted_by_model.get(m, 0) < expected_tasks for m in scores_by_model):
        counts = ", ".join(f"{m}: {attempted_by_model.get(m, 0)}/{expected_tasks}" for m in sorted(scores_by_model))
        return f"incomplete coverage ({counts})"
    ranked = sorted(scores_by_model.items(), key=lambda x: -x[1])
    top = ranked[0][1]
    tied = [m for m, s in ranked if top - s <= TIE_EPS]
    if len(tied) > 1:
        return "tie: " + ", ".join(tied) + f" (~{top:.2f})"
    runner_up = ranked[1][1]
    return f"{ranked[0][0]} (+{top - runner_up:.2f})"


def build_markdown(summary: dict) -> str:
    models = summary["models"]
    total_tasks = summary["total_tasks"]
    lines = ["# Personal Benchmark Report", ""]
    lines.append("## Overall Summary")
    lines.append("")
    lines.append("| Model | Mean Score | Accepted (score >= 0.5) | Completed | Errors |")
    lines.append("|---|---:|---:|---:|---:|")
    for m in models:
        st = summary["overall"][m]
        lines.append(
            f"| `{m}` | {st['mean']:.2f} | {st['accepted']}/{total_tasks} | "
            f"{st['completed']}/{total_tasks} | {st['errors']} |"
        )
    lines.append("")

    lines.append("## By Work Pattern")
    lines.append("")
    header = "| Work Pattern | " + " | ".join(f"`{m}`" for m in models) + " | Best |"
    sep = "|---|" + "|".join("---:" for _ in models) + "|---|"
    lines.extend([header, sep])
    for pinfo in summary["patterns"].values():
        cells = [f"{pinfo['means'][m]:.2f}" for m in models]
        label = f"**{pinfo['name']}**"
        if pinfo.get("description"):
            label += f" — {pinfo['description']}"
        lines.append(f"| {label} | " + " | ".join(cells) + f" | {pinfo['winner']} |")
    lines.append("")

    lines.append("## Per-Task Breakdown")
    lines.append("")
    t_header = "| Work Pattern | Task | " + " | ".join(f"`{m}`" for m in models) + " |"
    t_sep = "|---|---|" + "|".join("---:" for _ in models) + "|"
    lines.extend([t_header, t_sep])
    for row in summary["task_matrix"]:
        cells = []
        for m in models:
            raw = row["raw_scores"].get(m)
            eff = row["scores"].get(m)
            err = row["errors"].get(m)
            if raw is not None:
                cells.append(f"{eff:.2f}")
            elif err:
                cells.append("0.00 (error)")
            else:
                cells.append("—")
        lines.append(f"| {row['pattern_name']} | {row['title']} | " + " | ".join(cells) + " |")
    lines.append("")

    excluded = summary.get("excluded_patterns") or []
    if excluded:
        lines.append("## Not Measured")
        lines.append("")
        for ex in excluded:
            desc = f" ({ex['description']})" if ex.get("description") else ""
            lines.append(f"- **{ex['name']}**{desc}: {ex['reason']}")
        lines.append("")

    errors = [t for t in summary["trials"] if t["error"]]
    if errors:
        lines.append("## Trial Errors")
        lines.append("")
        for e in errors:
            lines.append(f"- **{e['pattern_name']}** — {e['title']} (`{e['model']}`): {e['error']}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bench", type=Path)
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--html", type=Path, help="visual report (default: WS/report.html)")
    args = ap.parse_args()

    bench_dir = args.bench.resolve()
    patterns_by_id, excluded = load_workspace_metadata(bench_dir)
    catalog = load_task_catalog(bench_dir, patterns_by_id)
    if not catalog:
        raise SystemExit(f"no Harbor tasks found under {bench_dir}")
    total_tasks = len(catalog)
    pattern_task_counts = Counter(info["pattern"] for info in catalog.values())
    trials = collect_trials([r.resolve() for r in args.runs], catalog)
    if not trials:
        raise SystemExit(f"no Harbor trials matching {bench_dir} found under {[str(r) for r in args.runs]}")
    models = sorted({t["model"] for t in trials})

    overall = {}
    for m in models:
        mt = [t for t in trials if t["model"] == m]
        overall[m] = {
            "mean": round(sum(t["score"] for t in mt) / total_tasks, 4),
            "accepted": sum(1 for t in mt if t["passed"]),
            "attempted": len(mt),
            "completed": sum(1 for t in mt if t["completed"]),
            "errors": sum(1 for t in mt if t["error"]),
        }

    patterns = {}
    pattern_meta_by_id = {
        info["pattern"]: (info["pattern_name"], info["pattern_description"])
        for info in catalog.values()
    }
    by_pat = defaultdict(list)
    for t in trials:
        by_pat[t["pattern"]].append(t)
    for pid in sorted(pattern_meta_by_id):
        pname, pdesc = pattern_meta_by_id[pid]
        rows = by_pat[pid]
        n_tasks = pattern_task_counts[pid]
        means = {
            m: round(sum(r["score"] for r in rows if r["model"] == m) / n_tasks, 4)
            for m in models
        }
        attempted_by_model = {
            m: sum(1 for r in rows if r["model"] == m)
            for m in models
        }
        patterns[pid] = {
            "name": pname,
            "description": pdesc,
            "tasks_in_pattern": n_tasks,
            "means": means,
            "attempted": attempted_by_model,
            "winner": winner_text(means, attempted_by_model, n_tasks),
        }

    by_task = defaultdict(list)
    for t in trials:
        by_task[(t["pattern"], t["task"])].append(t)
    task_matrix = []
    for info in sorted(catalog.values(), key=lambda x: (x["pattern"], x["task"])):
        rows = by_task[(info["pattern"], info["task"])]
        task_matrix.append({
            "pattern": info["pattern"],
            "pattern_name": info["pattern_name"],
            "task": info["task"],
            "title": info["title"],
            "scores": {r["model"]: r["score"] for r in rows},
            "raw_scores": {r["model"]: r["raw_score"] for r in rows},
            "errors": {r["model"]: r["error"] for r in rows if r["error"]},
        })

    summary = {
        "total_tasks": total_tasks,
        "models": models,
        "overall": overall,
        "patterns": patterns,
        "excluded_patterns": excluded,
        "task_matrix": task_matrix,
        "trials": trials,
    }
    md = build_markdown(summary)
    if args.json:
        write_json(args.json, summary)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(md)
    html_path = args.html or bench_dir.parent / "report.html"
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(build_html(summary, TIE_EPS))
    print(md)
    print(f"\nVisual report: {html_path}")


if __name__ == "__main__":
    main()
