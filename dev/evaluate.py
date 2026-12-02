#!/usr/bin/env python3
"""Developer tool: run blind quality evaluation and disagreement analysis over Harbor runs.

  evaluate.py quality BENCH RUNS OUT WS [--jobs 6] [--model opus]
  evaluate.py analyse BENCH RUNS OUT WS [--model opus]
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills" / "oh-my-bench" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from common import iter_harbor_trials, read_toml, solver_label  # noqa: E402

GUIDE = Path(__file__).resolve().parent / "evaluator.md"
SHOW_HISTORY = SCRIPTS_DIR / "show_history.py"


def solver_slug(trial: dict) -> str:
    return solver_label(trial).replace(":", "__").replace("/", "_")


def run_claude(prompt: str, cwd: Path, model: str, timeout: int = 5400) -> None:
    cwd.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["claude", "-p", "--dangerously-skip-permissions", "--model", model, prompt],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    (cwd / "result.txt").write_text(r.stdout[-4000:] + r.stderr[-2000:])
    if r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode} in {cwd}: {(r.stderr or r.stdout)[-300:]}")


def index_trials(runs: Path) -> dict[str, dict[str, Path]]:
    by_task: dict[str, dict[str, Path]] = {}
    for trial_dir, data in iter_harbor_trials([runs]):
        by_task.setdefault(data["task_name"], {})[solver_slug(data)] = trial_dir
    return by_task


def quality(task_dir: Path, trials_for_task: dict[str, Path], bench: Path, out: Path, ws: Path, model: str) -> None:
    cfg = read_toml(task_dir / "task.toml")
    pattern = cfg["metadata"]["pattern"]
    task = task_dir.name
    tdir = out / pattern / task
    missing = {
        slug: str(tpath)
        for slug, tpath in sorted(trials_for_task.items())
        if (tpath / "artifacts" / "work").is_dir() and not (tdir / slug / "quality.json").is_file()
    }
    if not missing and (tdir / "review.json").is_file():
        return
    prompt = (
        f"Read {GUIDE} and do Role 1 (quality evaluator, blind to scores) for one Harbor task.\n\n"
        f"BENCH = {bench}\nOUT = {out}\nWS = {ws}\nSHOW_HISTORY = {SHOW_HISTORY}\n"
        f"Task: {pattern}/{task} (task folder {task_dir}).\n"
        f"Trials to evaluate (slug -> Harbor trial dir): {json.dumps(missing)}\n\n"
        f"Write {tdir}/<slug>/quality.json for each listed trial, and "
        f"{f'{tdir}/review.json for the task' if not (tdir / 'review.json').is_file() else 'no review (already exists)'}. "
        "Respect the must-not-read list strictly."
    )
    run_claude(prompt, out / "_logs" / f"{pattern}--{task}", model)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("role", choices=["quality", "analyse"])
    ap.add_argument("bench", type=Path)
    ap.add_argument("runs", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("ws", type=Path)
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--model", default="opus")
    a = ap.parse_args()
    bench, runs, out, ws = a.bench.resolve(), a.runs.resolve(), a.out.resolve(), a.ws.resolve()
    trials_by_task = index_trials(runs)
    errors = 0
    if a.role == "quality":
        dirs = sorted(p.parent for p in bench.glob("*/tasks/*/task.toml"))
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            futs = []
            for d in dirs:
                tname = read_toml(d / "task.toml")["task"]["name"]
                futs.append(ex.submit(quality, d, trials_by_task.get(tname, {}), bench, out, ws, a.model))
            for f in cf.as_completed(futs):
                try:
                    f.result()
                except Exception as exc:
                    errors += 1
                    print("error:", exc, file=sys.stderr)
    else:
        prompt = (
            f"Read {GUIDE} and do Role 2 (disagreement analyst).\n\n"
            f"BENCH = {bench}\nRUNS = {runs}\nOUT = {out}\nWS = {ws}\nSHOW_HISTORY = {SHOW_HISTORY}\n"
            f"Write {out}/analysis.json as described."
        )
        run_claude(prompt, out / "_logs" / "analysis", a.model, timeout=10800)
    if errors:
        sys.exit(1)
    print("done")


if __name__ == "__main__":
    main()
