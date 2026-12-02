#!/usr/bin/env python3
"""Self-test an OhMyBench Harbor task via `harbor lint` and `harbor run`.

  try_task.py TASK_DIR                     run start, reference, and all probes (clears stale tried/)
  try_task.py TASK_DIR --qa-pass           same, and write tried/<task>.json when all checks pass
  try_task.py TASK_DIR --only PROBE_NAME   run one probe and print its result
  try_task.py TASK_DIR --attempt DIR       run an ad-hoc attempt directory against deterministic checks.py

Layout around TASK_DIR (`benchmarks/<pattern>/tasks/<task-id>`):
  benchmarks/<pattern>/tasks/<task-id>/          pure Harbor task directory
  benchmarks/<pattern>/probes/<task-id>/
    probes.json                                  {"probes": [{"name", "kind", "why", "caught_by": [...]}]}
    <probe-name>/solve.sh
  benchmarks/<pattern>/tried/<task-id>.json      written only by `try_task.py TASK_DIR --qa-pass`

Score thresholds:
  untouched start (`nop`):       < 0.30
  reference (`oracle`):         == 1.00 (>= 0.999), non-no-op, clean exit 0
  `wrong` probe:                 < 0.50, clean exit 0
  `minor` (flawed-acceptable):  >= 0.50, clean exit 0
  `valid` alternative:          >= 0.95, clean exit 0
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterable
from pathlib import Path

from common import find_harbor, read_json, write_json

SCRIPTS_DIR = Path(__file__).resolve().parent
RUNTIMES_DIR = SCRIPTS_DIR.parent / "runtimes"
IMAGE_PREFIX = "oh-my-bench-"
START_MAX, WRONG_MAX, MINOR_MIN, VALID_MIN = 0.3, 0.5, 0.5, 0.95


def task_companion_paths(task_dir: Path) -> tuple[Path, Path]:
    pattern_dir = task_dir.parent.parent
    return pattern_dir / "probes" / task_dir.name, pattern_dir / "tried" / f"{task_dir.name}.json"


def sync_verifier_assets(task_dir: Path) -> None:
    tests_dir = task_dir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SCRIPTS_DIR / "gradelib.py", tests_dir / "gradelib.py")
    if (task_dir / "instruction.md").is_file():
        shutil.copyfile(task_dir / "instruction.md", tests_dir / "instruction.md")
    test_sh = tests_dir / "test.sh"
    if not test_sh.is_file():
        test_sh.write_text("#!/usr/bin/env bash\nset -euo pipefail\npython3 /tests/gradelib.py\n")
    for script in (test_sh, task_dir / "solution" / "solve.sh"):
        if script.is_file():
            script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    if not root.is_dir():
        return h.hexdigest()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        dp = Path(dirpath)
        entries = sorted([*(dp / d for d in dirnames if (dp / d).is_symlink()), *(dp / f for f in filenames)])
        for path in entries:
            rel = path.relative_to(root).as_posix().encode()
            if path.is_symlink():
                h.update(b"L" + rel + b"\0" + os.readlink(path).encode("utf-8", "surrogateescape") + b"\0")
            elif path.is_file():
                mode_flag = b"X" if (path.stat().st_mode & stat.S_IXUSR) else b"F"
                h.update(mode_flag + rel + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()


def folder_hash(task_dir: Path, probes_dir: Path | None = None) -> str:
    """Content hash of everything in the Harbor task folder and its probes folder."""
    if probes_dir is None:
        probes_dir, _ = task_companion_paths(task_dir)
    h = hashlib.sha256()
    for label, root in (("task", task_dir), ("probes", probes_dir)):
        if root and root.is_dir():
            h.update(f"{label}:{tree_digest(root)}".encode())
    return h.hexdigest()


def parse_dockerfile_runtimes(df: Path) -> tuple[set[str], list[str]]:
    """Return `(stacks, problems)` for `FROM oh-my-bench-<stack>:1` lines in `df`."""
    stacks: set[str] = set()
    problems: list[str] = []
    known = {p.stem for p in RUNTIMES_DIR.glob("*.Dockerfile")}
    for line in df.read_text(errors="replace").splitlines():
        m = re.match(r"^\s*FROM\s+(?:--\S+\s+)*oh-my-bench-([a-z0-9-]+):(\S+)", line, flags=re.I)
        if m:
            stack, rev = m.group(1).lower(), m.group(2)
            if rev != "1":
                problems.append(f"unsupported runtime tag ':{rev}' in {line.strip()!r} (expected ':1')")
            elif stack not in known:
                problems.append(f"unknown runtime stack '{IMAGE_PREFIX}{stack}:1' (available: {sorted(known)})")
            else:
                stacks.add(stack)
        elif re.match(r"^\s*FROM\s+(?:--\S+\s+)*oh-my-bench-", line, flags=re.I):
            problems.append(f"runtime FROM line must specify tag ':1' ({line.strip()!r})")
    return stacks, problems


def ensure_task_runtimes(dockerfile_paths: Iterable[Path]) -> list[str]:
    """Build any `FROM oh-my-bench-<stack>:1` base image referenced by the given Dockerfiles."""
    needed: set[str] = set()
    for df in dockerfile_paths:
        if not df.is_file():
            continue
        stacks, problems = parse_dockerfile_runtimes(df)
        if problems:
            raise RuntimeError(f"{df}: {'; '.join(problems)}")
        needed.update(stacks)
    if not needed:
        return []
    lock_path = Path(tempfile.gettempdir()) / "oh-my-bench-runtimes.lock"
    with lock_path.open("w") as lock_fh:
        fcntl.flock(lock_fh, fcntl.LOCK_EX)
        built = []
        for stack in sorted(needed):
            tag = f"{IMAGE_PREFIX}{stack}:1"
            src = RUNTIMES_DIR / f"{stack}.Dockerfile"
            want_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            insp = subprocess.run(
                ["docker", "image", "inspect", "--format", '{{index .Config.Labels "oh-my-bench.dockerfile.sha256"}}', tag],
                capture_output=True, text=True,
            )
            if insp.returncode != 0 or insp.stdout.strip() != want_sha:
                subprocess.run(
                    ["docker", "build", "-t", tag, "--label", f"oh-my-bench.dockerfile.sha256={want_sha}",
                     "-f", str(src), str(RUNTIMES_DIR)],
                    check=True, timeout=3600,
                )
            built.append(tag)
        return built


def lint_harbor_task(task_dir: Path) -> list[str]:
    harbor = find_harbor()
    r = subprocess.run([harbor, "lint", "--json", str(task_dir)], capture_output=True, text=True)
    try:
        findings = json.loads(r.stdout) if r.stdout.strip() else []
    except ValueError:
        return [f"harbor lint failed: {(r.stdout + r.stderr).strip()[-400:]}"]
    if r.returncode != 0 and not findings:
        return [f"harbor lint exited {r.returncode}: {(r.stdout + r.stderr).strip()[-400:]}"]
    return [f"{f.get('rule')}: {f.get('message')}" for f in findings]


def run_harbor_trial(task_dir: Path, agent_name: str, fail_rubric: str, probe_dir: Path | None = None) -> dict:
    harbor = find_harbor()
    scratch_root = Path.home() / ".oh-my-bench" / "tmp" / f"try-{uuid.uuid4().hex[:10]}"
    scratch_root.mkdir(parents=True, exist_ok=True)
    try:
        target_task = task_dir
        if probe_dir is not None:
            target_task = scratch_root / task_dir.name
            shutil.copytree(task_dir, target_task, symlinks=True)
            shutil.rmtree(target_task / "solution", ignore_errors=True)
            shutil.copytree(probe_dir, target_task / "solution", symlinks=True)
            sync_verifier_assets(target_task)

        jobs_dir = scratch_root / "jobs"
        cfg_path = scratch_root / "job.json"
        write_json(cfg_path, {
            "job_name": "try",
            "jobs_dir": str(jobs_dir),
            "n_concurrent_trials": 1,
            "n_attempts": 1,
            "retry": {"max_retries": 0},
            "environment": {"type": "docker"},
            "verifier": {
                "env": {
                    "OHMYBENCH_RUBRIC_MODE": "synthetic",
                    "OHMYBENCH_FAIL_RUBRIC": fail_rubric,
                },
            },
            "tasks": [{"path": str(target_task)}],
            "agents": [{"name": agent_name}],
        })
        env = {**os.environ, "HARBOR_TELEMETRY": "off"}
        try:
            proc = subprocess.run(
                [harbor, "run", "-y", "-q", "--config", str(cfg_path)],
                env=env,
                capture_output=True,
                text=True,
                timeout=1800,
            )
        except subprocess.TimeoutExpired:
            return {
                "score": None,
                "ok_exec": False,
                "checks": [],
                "failing": [],
                "has_reply": False,
                "work_hash": "",
                "note": "harbor run timed out after 1800s",
            }
        trial_results = sorted((jobs_dir / "try").glob("*/result.json"))
        if not trial_results:
            tail = (proc.stdout + proc.stderr)[-600:]
            return {
                "score": None,
                "ok_exec": False,
                "checks": [],
                "failing": [],
                "has_reply": False,
                "work_hash": "",
                "note": f"harbor produced no trial result (exit {proc.returncode}): {tail}",
            }
        trial_dir = trial_results[0].parent
        trial = read_json(trial_results[0])
        exc = trial.get("exception_info")
        rewards = (trial.get("verifier_result") or {}).get("rewards") or {}
        score = rewards.get("reward")
        details_path = trial_dir / "verifier" / "details.json"
        details = read_json(details_path) if details_path.is_file() else {}
        checks = details.get("checks") or []
        rubric = details.get("rubric") or []
        failing_ids = [c["id"] for c in checks + rubric if float(c.get("passed", 0.0)) < 0.999]

        notes = []
        ok_exec = True
        if exc:
            ok_exec = False
            notes.append(f"{exc.get('exception_type')}: {str(exc.get('exception_message', ''))[:300]}")
        exit_code_file = trial_dir / "agent" / "exit-code.txt"
        if exit_code_file.is_file():
            code_str = exit_code_file.read_text().strip()
            if code_str != "0":
                ok_exec = False
                oracle_log = trial_dir / "agent" / "oracle.txt"
                log_tail = oracle_log.read_text(errors="replace")[-300:] if oracle_log.is_file() else ""
                notes.append(f"solve.sh exited {code_str}: {log_tail}")

        return {
            "score": float(score) if score is not None else None,
            "ok_exec": ok_exec,
            "checks": checks,
            "failing": failing_ids,
            "has_reply": bool((details.get("reply_excerpt") or "").strip()),
            "work_hash": tree_digest(trial_dir / "artifacts" / "work"),
            "note": "; ".join(notes),
        }
    finally:
        shutil.rmtree(scratch_root, ignore_errors=True)


def validate_probes(
    probes_dir: Path,
    task_name: str,
    rubric_ids: set[str],
    require_all_kinds: bool = True,
) -> tuple[dict[str, dict], list[str]]:
    probes_file = probes_dir / "probes.json"
    if not probes_file.is_file():
        return {}, [f"missing probes/{task_name}/probes.json"]
    probes_raw = read_json(probes_file)
    problems: list[str] = []
    if not isinstance(probes_raw, dict) or not isinstance(probes_raw.get("probes"), list):
        return {}, [f"probes/{task_name}/probes.json must be {{\"probes\": [...]}}"]
    probes_list = [p for p in probes_raw["probes"] if isinstance(p, dict)]
    if len(probes_list) != len(probes_raw["probes"]):
        problems.append("every probe entry in probes.json must be an object")
    probes: dict[str, dict] = {}
    for p in probes_list:
        pname = p.get("name")
        pkind = p.get("kind")
        if not isinstance(pname, str) or not pname.strip():
            problems.append(f"probe entry missing valid name: {p!r}")
            continue
        if pname in probes:
            problems.append(f"duplicate probe name {pname!r} in probes.json")
            continue
        if pkind not in ("wrong", "minor", "valid"):
            problems.append(f"probe {pname!r} has invalid kind {pkind!r} (expected wrong, minor, or valid)")
        if not (probes_dir / pname / "solve.sh").is_file():
            problems.append(f"probe {pname} needs probes/{task_name}/{pname}/solve.sh")
        caught = p.get("caught_by")
        if caught is None:
            caught = []
        if not isinstance(caught, list) or not all(isinstance(r, str) for r in caught):
            problems.append(f"probe {pname} caught_by must be a list of rubric item ids")
        else:
            if pkind == "valid" and caught:
                problems.append(f"valid probe {pname} must have caught_by = []")
            for r in caught:
                if r not in rubric_ids:
                    problems.append(f"probe {pname} caught_by unknown rubric item {r}")
        probes[pname] = p
    if require_all_kinds and not {"wrong", "minor", "valid"} <= {p.get("kind") for p in probes.values()}:
        problems.append(f"needs at least one wrong, one minor, and one valid probe in probes/{task_name}/probes.json")
    return probes, problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--qa-pass", action="store_true")
    mode.add_argument("--only")
    mode.add_argument("--attempt", type=Path)
    args = parser.parse_args()

    task_dir = args.task.resolve()
    if not (task_dir / "task.toml").is_file():
        raise SystemExit(f"not a Harbor task directory (missing task.toml): {task_dir}")
    probes_dir, tried_path = task_companion_paths(task_dir)
    ensure_task_runtimes([task_dir / "environment" / "Dockerfile"])

    spec_path = task_dir / "tests" / "spec.json"
    if not spec_path.is_file():
        raise SystemExit(f"missing tests/spec.json: {spec_path}")
    spec_raw = read_json(spec_path)
    checks_list = (spec_raw.get("checks") or []) if isinstance(spec_raw, dict) else []
    rubric_list = (spec_raw.get("rubric") or []) if isinstance(spec_raw, dict) else []
    rubric_ids = {c.get("id") for c in rubric_list if isinstance(c, dict) and c.get("id")}

    if args.attempt:
        if not checks_list:
            raise SystemExit("task has no deterministic checks in tests/spec.json; --attempt only tests checks.py")
        attempt_dir = args.attempt.resolve()
        if not (attempt_dir / "solve.sh").is_file():
            raise SystemExit(f"attempt directory needs solve.sh: {attempt_dir}")
        res = run_harbor_trial(task_dir, "oracle", "*", attempt_dir)
        failing_checks = [c["id"] for c in res["checks"] if float(c.get("passed", 0.0)) < 0.999]
        print(json.dumps({
            "attempt": str(attempt_dir),
            "ok_exec": res["ok_exec"],
            "checks": res["checks"],
            "failing_checks": failing_checks,
            "note": res["note"],
        }, indent=2))
        return

    probes, probe_meta_problems = validate_probes(
        probes_dir, task_dir.name, rubric_ids, require_all_kinds=not args.only
    )

    if args.only:
        if probe_meta_problems:
            raise SystemExit("; ".join(probe_meta_problems))
        if args.only not in probes:
            raise SystemExit(f"unknown probe {args.only!r}; known: {sorted(probes)}")
        p = probes[args.only]
        fail_csv = ",".join(p.get("caught_by") or [])
        res = run_harbor_trial(task_dir, "oracle", fail_csv, probes_dir / p["name"])
        print(json.dumps({
            "probe": p["name"],
            "score": res["score"],
            "ok_exec": res["ok_exec"],
            "failing": res["failing"],
            "note": res["note"],
        }, indent=2))
        return

    sync_verifier_assets(task_dir)
    problems = lint_harbor_task(task_dir) + probe_meta_problems
    report: dict = {"hash": folder_hash(task_dir, probes_dir)}

    start_res = run_harbor_trial(task_dir, "nop", "*")
    report["start"] = {"score": start_res["score"], "failing": start_res["failing"], "note": start_res["note"]}
    if not start_res["ok_exec"]:
        problems.append(f"untouched start failed to run cleanly: {start_res['note']}".strip())
    elif start_res["score"] is None or start_res["score"] >= START_MAX:
        problems.append(f"untouched start scores {start_res['score']} (must be below {START_MAX}) {start_res['note']}".strip())

    ref_res = run_harbor_trial(task_dir, "oracle", "")
    report["reference"] = {"score": ref_res["score"], "failing": ref_res["failing"], "note": ref_res["note"]}
    if not ref_res["ok_exec"]:
        problems.append(f"reference solve.sh failed to execute cleanly: {ref_res['note']}".strip())
    elif ref_res["work_hash"] == start_res["work_hash"] and not ref_res["has_reply"]:
        problems.append("reference solve.sh is a no-op (changed no files in /work and printed no reply)")
    elif ref_res["score"] is None or ref_res["score"] < 0.999:
        problems.append(f"reference scores {ref_res['score']}, failing {ref_res['failing']} {ref_res['note']}".strip())

    report["probes"] = []
    for p in probes.values():
        caught = p.get("caught_by")
        if (caught is not None and not isinstance(caught, list)) or not (probes_dir / p["name"] / "solve.sh").is_file():
            continue
        fail_csv = ",".join(str(x) for x in (caught or []))
        res = run_harbor_trial(task_dir, "oracle", fail_csv, probes_dir / p["name"])
        report["probes"].append({
            "name": p["name"],
            "kind": p.get("kind"),
            "score": res["score"],
            "failing": res["failing"],
            "note": res["note"],
        })
        kind = p.get("kind")
        score = res["score"]
        if kind not in ("wrong", "minor", "valid"):
            continue
        if not res["ok_exec"]:
            problems.append(f"{kind} probe {p['name']} solve.sh crashed or failed: {res['note']}".strip())
        elif res["work_hash"] == start_res["work_hash"] and not res["has_reply"]:
            problems.append(f"{kind} probe {p['name']} solve.sh is a no-op (changed no files in /work and printed no reply)")
        elif kind == "valid":
            if score is None or score < VALID_MIN:
                problems.append(f"valid attempt {p['name']} scores {score} (must be >= {VALID_MIN}); failing {res['failing']} {res['note']}".strip())
        elif kind == "minor":
            if score is None or score < MINOR_MIN:
                problems.append(f"minor attempt {p['name']} scores {score} (must be >= {MINOR_MIN}); failing {res['failing']} {res['note']}".strip())
        elif score is None or score >= WRONG_MAX:
            problems.append(f"wrong attempt {p['name']} scores {score} (must be < {WRONG_MAX})".strip())

    report["ok"] = not problems
    report["problems"] = problems
    if args.qa_pass and not problems:
        write_json(tried_path, report)
    else:
        tried_path.unlink(missing_ok=True)
    print(json.dumps(report, indent=2))
    sys.exit(0 if not problems else 1)


if __name__ == "__main__":
    main()
