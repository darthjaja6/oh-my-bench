#!/usr/bin/env python3
"""Validate each stage's output and perform the deterministic steps between stages.

  stage.py WS jobs [--session ID]   check jobs/<session>.json files; write jobs.json
  stage.py WS merge                 apply merge.json to jobs.json; write jobs-merged.json
  stage.py WS grouping-input        write grouping-input.json (id, task, environment, location)
  stage.py WS patterns              check patterns.json; add size and satisfaction numbers
  stage.py WS selection             check selection.json
  stage.py WS author-input PATTERN          write benchmarks/PATTERN/input.json for the task author
  stage.py WS tasks [PATTERN] [--task ID]   check Harbor task folders, probes, and tries
  stage.py WS runtimes                      build any oh-my-bench-<stack>:1 images referenced by tasks

Exits non-zero and lists every problem when an output does not match its contract.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from common import read_json, read_toml, write_json
from try_task import (
    SCRIPTS_DIR,
    ensure_task_runtimes,
    folder_hash,
    lint_harbor_task,
    parse_dockerfile_runtimes,
    task_companion_paths,
    validate_probes,
)

ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_PATTERNS = 6
MIN_SCORED_JOBS = 5
MIN_TASKS = 5
LEFTOVERS = {"__pycache__", ".pytest_cache", ".benchmarks", ".mypy_cache", ".ruff_cache"}


def fail(problems: list[str]) -> None:
    for p in problems:
        print("problem:", p)
    sys.exit(1 if problems else 0)


def sessions(ws: Path) -> dict[str, dict]:
    return {s["id"]: s for s in read_json(ws / "history" / "sessions.json")["sessions"]}


def turn_count(ws: Path, sid: str) -> int:
    return len(read_json(ws / "history" / "compressed" / f"{sid}.json")["turns"])


def check_location(loc, known: dict, ws: Path, where: str, problems: list[str]) -> None:
    if not isinstance(loc, list) or not loc:
        problems.append(f"{where}: location must be a non-empty list")
        return
    for part in loc:
        if not isinstance(part, dict):
            problems.append(f"{where}: each location entry must be an object")
            continue
        sid, turns = part.get("session"), part.get("turns")
        if sid not in known:
            problems.append(f"{where}: unknown session {sid}")
            continue
        if not (isinstance(turns, list) and len(turns) == 2 and all(isinstance(t, int) for t in turns)
                and 1 <= turns[0] <= turns[1] <= turn_count(ws, sid)):
            problems.append(f"{where}: turns must be [first, last] within the session, got {turns}")


def check_job(job: dict, known: dict, ws: Path, where: str, problems: list[str], merged: bool = False) -> None:
    for field in ("id", "task", "environment", "score_reason"):
        if not isinstance(job.get(field), str) or not job[field].strip():
            problems.append(f"{where}: missing text field {field}")
    s = job.get("satisfaction")
    if s is not None and s not in (1, 2, 3, 4, 5):
        problems.append(f"{where}: satisfaction must be 1-5 or null, got {s!r}")
    check_location(job.get("location"), known, ws, where, problems)
    allowed = {"id", "task", "environment", "location", "satisfaction", "score_reason"}
    if merged:
        allowed.add("merged_from")
    extra = set(job) - allowed
    if extra:
        problems.append(f"{where}: unexpected fields {sorted(extra)}")


def cmd_jobs(ws: Path, only: str | None) -> None:
    known, problems, jobs = sessions(ws), [], []
    todo = [only] if only else [sid for sid, s in known.items()
                                if s.get("replayed_turns", 0) < s.get("turns", 0)]
    for sid in todo:
        path = ws / "jobs" / f"{sid}.json"
        if not path.is_file():
            problems.append(f"{sid}: no jobs/{sid}.json")
            continue
        data = read_json(path)
        if not isinstance(data, dict) or data.get("session") != sid or not isinstance(data.get("jobs"), list):
            problems.append(f"{sid}: file must be {{\"session\": \"{sid}\", \"jobs\": [...]}}")
            continue
        for i, job in enumerate(data["jobs"], 1):
            if not isinstance(job, dict):
                problems.append(f"{sid}: job {i} must be an object")
                continue
            if job.get("id") != f"{sid}-j{i}":
                problems.append(f"{sid}: job {i} must have id {sid}-j{i}")
            check_job(job, known, ws, job.get("id", f"{sid} job {i}"), problems)
            loc = job.get("location")
            if isinstance(loc, list) and any(isinstance(p, dict) and p.get("session") != sid for p in loc):
                problems.append(f"{job.get('id')}: a session's jobs may only point into that session")
        jobs += data["jobs"]
    if only:
        fail(problems)
    if not problems:
        write_json(ws / "jobs.json", {"jobs": jobs})
        print(f"{len(jobs)} jobs from {len(todo)} sessions -> jobs.json")
    fail(problems)


def cmd_merge(ws: Path) -> None:
    known, problems = sessions(ws), []
    jobs = {j["id"]: j for j in read_json(ws / "jobs.json")["jobs"]}
    merge_raw = read_json(ws / "merge.json")
    merges = merge_raw.get("merges") if isinstance(merge_raw, dict) else None
    if not isinstance(merges, list):
        fail(["merge.json must be {\"merges\": [...]} (an empty list is fine)"])
    used, merged = set(), []
    for n, m in enumerate(merges, 1):
        if not isinstance(m, dict):
            problems.append(f"merge {n}: must be an object")
            continue
        ids = m.get("merged_from") or []
        if len(ids) < 2:
            problems.append(f"merge {n}: merged_from needs at least two job ids")
        for jid in ids:
            if jid not in jobs:
                problems.append(f"merge {n}: unknown job {jid}")
            elif jid in used:
                problems.append(f"merge {n}: job {jid} is already in another merge")
            used.add(jid)
        job = {"id": f"m{n}", "task": m.get("task"), "environment": m.get("environment"),
               "location": [p for jid in ids if jid in jobs for p in jobs[jid]["location"]],
               "satisfaction": m.get("satisfaction"), "score_reason": m.get("score_reason"),
               "merged_from": ids}
        check_job(job, known, ws, f"merge {n}", problems, merged=True)
        merged.append(job)
    if problems:
        fail(problems)
    out = [j for jid, j in jobs.items() if jid not in used] + merged
    write_json(ws / "jobs-merged.json", {"jobs": out})
    print(f"{len(jobs)} jobs, {len(merged)} merges -> {len(out)} jobs in jobs-merged.json")


def cmd_grouping_input(ws: Path) -> None:
    jobs = read_json(ws / "jobs-merged.json")["jobs"]
    write_json(
        ws / "grouping-input.json",
        {"jobs": [{k: j[k] for k in ("id", "task", "environment", "location")} for j in jobs]},
    )
    print(f"{len(jobs)} jobs -> grouping-input.json")


def cmd_patterns(ws: Path) -> None:
    jobs = {j["id"]: j for j in read_json(ws / "jobs-merged.json")["jobs"]}
    data = read_json(ws / "patterns.json")
    if not isinstance(data, dict):
        fail(["patterns.json must be a JSON object"])
    problems, seen = [], {}
    patterns = data.get("patterns")
    if not isinstance(patterns, list) or not patterns:
        fail(["patterns.json needs a non-empty \"patterns\" list"])
    ids = set()
    for p in patterns:
        if not isinstance(p, dict):
            problems.append("each pattern entry must be an object")
            continue
        pid = p.get("id", "")
        if not ID.match(pid) or pid in ids:
            problems.append(f"pattern id {pid!r} must be unique kebab-case")
        ids.add(pid)
        for field in ("name", "description"):
            if not isinstance(p.get(field), str) or not p[field].strip():
                problems.append(f"{pid}: missing {field}")
        if re.search(r"\b(cluster|job)s?\b", f"{p.get('name', '')} {p.get('description', '')}", re.I):
            problems.append(f"{pid}: name and description are for the user; avoid 'cluster' and 'job'")
        for jid in p.get("jobs") or []:
            seen.setdefault(jid, []).append(pid)
        if not p.get("jobs"):
            problems.append(f"{pid}: no jobs")
    for jid in data.get("unassigned") or []:
        seen.setdefault(jid, []).append("unassigned")
    for jid in jobs:
        if jid not in seen:
            problems.append(f"job {jid} is in no pattern and not unassigned")
    for jid, where in seen.items():
        if jid not in jobs:
            problems.append(f"unknown job {jid}")
        elif len(where) > 1:
            problems.append(f"job {jid} appears more than once: {where}")
    if problems:
        fail(problems)
    for p in patterns:
        scores = [jobs[j]["satisfaction"] for j in p["jobs"] if jobs[j]["satisfaction"] is not None]
        p["size"] = len(p["jobs"])
        p["scored"] = len(scores)
        p["low_count"] = sum(s <= 2 for s in scores)
        p["low_share"] = round(p["low_count"] / len(scores), 2) if scores else None
    write_json(ws / "patterns.json", data)
    for p in sorted(patterns, key=lambda p: -(p["low_share"] or 0)):
        print(f"{p['id']:40s} scored {p['scored']:>3}  low {p['low_count']} ({p['low_share']})")


def cmd_selection(ws: Path) -> None:
    patterns = {p["id"]: p for p in read_json(ws / "patterns.json")["patterns"]}
    data = read_json(ws / "selection.json")
    if not isinstance(data, dict):
        fail(["selection.json must be a JSON object"])
    problems = []
    raw_sel, raw_exc = data.get("selected"), data.get("excluded")
    if not isinstance(raw_sel, list) or not isinstance(raw_exc, list):
        fail(["selection.json needs 'selected' and 'excluded' lists"])
    sel_list = [s for s in raw_sel if isinstance(s, dict)]
    exc_list = [s for s in raw_exc if isinstance(s, dict)]
    if len(sel_list) != len(raw_sel) or len(exc_list) != len(raw_exc):
        problems.append("every selected and excluded entry must be an object")
    selected = [s.get("pattern") for s in sel_list]
    excluded = [s.get("pattern") for s in exc_list]
    if len(selected) > MAX_PATTERNS:
        problems.append(f"select at most {MAX_PATTERNS} patterns, got {len(selected)}")
    for s in sel_list + exc_list:
        if not isinstance(s.get("reason"), str) or not s["reason"].strip():
            problems.append(f"{s.get('pattern')}: missing reason")
    for pid in selected + excluded:
        if pid not in patterns:
            problems.append(f"unknown pattern {pid}")
    for pid in selected:
        if pid in patterns:
            p = patterns[pid]
            if (p.get("scored") or 0) < MIN_SCORED_JOBS:
                problems.append(f"{pid}: selected pattern needs at least {MIN_SCORED_JOBS} scored jobs, got {p.get('scored')}")
            if (p.get("low_count") or 0) < 1:
                problems.append(f"{pid}: selected pattern needs at least 1 low-scored job (1-2)")
    for pid in patterns:
        if (selected + excluded).count(pid) != 1:
            problems.append(f"pattern {pid} must be either selected or excluded, exactly once")
    fail(problems)


def cmd_author_input(ws: Path, pid: str | None) -> None:
    if not pid:
        fail(["author-input requires a pattern id"])
    patterns = {p["id"]: p for p in read_json(ws / "patterns.json")["patterns"]}
    selected = {s["pattern"] for s in read_json(ws / "selection.json")["selected"]}
    if pid not in selected:
        fail([f"{pid} is not a selected pattern"])
    jobs = {j["id"]: j for j in read_json(ws / "jobs-merged.json")["jobs"]}
    p = patterns[pid]
    write_json(ws / "benchmarks" / pid / "input.json",
               {"pattern": {k: p[k] for k in ("id", "name", "description", "size",
                                               "low_count", "low_share")},
                "jobs": [jobs[j] for j in p["jobs"]]})
    print(f"{len(p['jobs'])} jobs -> benchmarks/{pid}/input.json")


def workspace_hygiene(folder: Path, ws: Path) -> list[str]:
    """Build leftovers and host paths leaked into task files or symlink targets."""
    problems = []
    host = list(dict.fromkeys([str(Path.home()), str(Path.home().resolve()), str(ws)]))
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames.sort()
        dp = Path(dirpath)
        kept_dirs = []
        for d in dirnames:
            p = dp / d
            rel = p.relative_to(folder)
            if p.is_symlink():
                target = os.readlink(p)
                for h in host:
                    if h and h in target:
                        problems.append(f"{rel} symlink target contains a path from the authoring machine ({h})")
                        break
            elif d in LEFTOVERS:
                problems.append(f"build leftover {rel}")
            else:
                kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            path = dp / fname
            rel = path.relative_to(folder)
            if path.is_symlink():
                text = os.readlink(path)
            elif path.is_file() and path.stat().st_size < 20_000_000:
                text = path.read_bytes().decode("utf-8", errors="ignore")
            else:
                continue
            for h in host:
                if h and h in text:
                    problems.append(f"{rel} contains a path from the authoring machine ({h})")
                    break
    return problems


def check_task(folder: Path, pid: str, core: dict, jobs: set[str], ws: Path, problems: list[str]) -> bool:
    before = len(problems)
    where = f"{pid}/{folder.name}"
    if not ID.match(folder.name):
        problems.append(f"{where}: task folder name must be kebab-case")
    toml_path = folder / "task.toml"
    instr_path = folder / "instruction.md"
    spec_path = folder / "tests" / "spec.json"
    if not toml_path.is_file():
        problems.append(f"{where}: missing task.toml")
        return False
    if not instr_path.is_file() or not instr_path.read_text().strip():
        problems.append(f"{where}: missing or empty instruction.md")
    if not spec_path.is_file():
        problems.append(f"{where}: missing tests/spec.json")
        return False

    cfg = read_toml(toml_path)
    spec = read_json(spec_path)
    if not isinstance(spec, dict):
        problems.append(f"{where}: tests/spec.json must be a JSON object")
        return False
    task_sec = cfg.get("task") or {}
    meta = cfg.get("metadata") or {}
    verifier = cfg.get("verifier") or {}

    if task_sec.get("name") != f"{pid}/{folder.name}":
        problems.append(f"{where}: [task].name must be '{pid}/{folder.name}', got {task_sec.get('name')!r}")
    if not isinstance(task_sec.get("description"), str) or not task_sec["description"].strip():
        problems.append(f"{where}: [task].description (short title) is missing")
    if meta.get("pattern") != pid:
        problems.append(f"{where}: [metadata].pattern must be {pid!r}")
    if not isinstance(meta.get("estimated_minutes"), (int, float)) or meta["estimated_minutes"] <= 0:
        problems.append(f"{where}: [metadata].estimated_minutes must be a positive number")
    if "/work" not in (cfg.get("artifacts") or []):
        problems.append(f"{where}: task.toml must include '/work' in artifacts")
    if verifier.get("environment_mode") != "separate":
        problems.append(f"{where}: [verifier].environment_mode must be 'separate'")
    collect_hooks = verifier.get("collect") or []
    if not any("/logs/artifacts/agent" in str(h.get("command") or "") for h in collect_hooks if isinstance(h, dict)):
        problems.append(f"{where}: task.toml must include a [[verifier.collect]] hook staging /logs/agent into /logs/artifacts/agent")

    derived = meta.get("derived_from")
    if not isinstance(derived, list) or not derived:
        problems.append(f"{where}: [metadata].derived_from must be a non-empty list of job ids")
    else:
        for jid in derived:
            if jid not in jobs:
                problems.append(f"{where}: derived_from names unknown job {jid}")

    core_ids = {e["id"] for e in core.get("core_elements", []) if e.get("id")}
    fail_ids = {f["id"] for f in core.get("failure_modes", []) if f.get("id")}
    meta_core = meta.get("core_elements")
    meta_fail = meta.get("failure_modes")
    if not isinstance(meta_core, list) or not meta_core:
        problems.append(f"{where}: [metadata].core_elements must be a non-empty list")
        meta_core = []
    if meta_fail is None:
        meta_fail = []
    elif not isinstance(meta_fail, list):
        problems.append(f"{where}: [metadata].failure_modes must be a list")
        meta_fail = []
    for x in meta_core:
        if x not in core_ids:
            problems.append(f"{where}: core_elements names unknown id {x}")
    for x in meta_fail:
        if x not in fail_ids:
            problems.append(f"{where}: failure_modes names unknown id {x}")
    task_targets = set(meta_core) | set(meta_fail)

    checks = [c for c in (spec.get("checks") or []) if isinstance(c, dict)]
    rubric = [c for c in (spec.get("rubric") or []) if isinstance(c, dict)]
    if len(checks) != len(spec.get("checks") or []) or len(rubric) != len(spec.get("rubric") or []):
        problems.append(f"{where}: each check and rubric entry in tests/spec.json must be an object")
    graded = checks + rubric
    if not graded:
        problems.append(f"{where}: tests/spec.json needs checks or rubric items")
    seen_ids: set[str] = set()
    for c in graded:
        cid = c.get("id")
        if not cid or not isinstance(c.get("weight"), (int, float)) or c["weight"] <= 0:
            problems.append(f"{where}: each check and rubric item needs an id and a positive weight")
        elif cid in seen_ids:
            problems.append(f"{where}: duplicate check/rubric id {cid!r}")
        else:
            seen_ids.add(cid)
        if not c.get("measures") or any(m not in task_targets for m in c["measures"]):
            problems.append(f"{where}: {cid} measures must reference ids listed in task.toml core_elements/failure_modes")
        if "gate" in c and not (isinstance(c["gate"], (int, float)) and 0 <= c["gate"] <= 0.4):
            problems.append(f"{where}: {cid}: gate must be a number from 0 to 0.4")

    measured = {m for c in graded for m in c.get("measures") or []}
    for x in list(meta_core) + list(meta_fail):
        if x not in measured:
            problems.append(f"{where}: lists {x} but no check or rubric item measures it")

    rubric_ids = {c.get("id") for c in rubric}
    for c in rubric:
        if not c.get("criterion") or not c.get("key"):
            problems.append(f"{where}: rubric item {c.get('id')} needs criterion and key")
    if rubric:
        jfiles = spec.get("judge_files")
        if not isinstance(jfiles, list):
            problems.append(f"{where}: rubric items require a judge_files list in tests/spec.json")
        else:
            for pat in jfiles:
                if not isinstance(pat, str) or not pat.strip() or pat.startswith("/") or ".." in Path(pat).parts:
                    problems.append(f"{where}: judge_files entry {pat!r} must be a non-empty relative path glob")
    if checks and not (folder / "tests" / "checks.py").is_file():
        problems.append(f"{where}: checks require tests/checks.py")

    dockerfile = folder / "environment" / "Dockerfile"
    if not dockerfile.is_file():
        problems.append(f"{where}: missing environment/Dockerfile")
    else:
        raw_df = re.sub(
            r"\\\s*\n",
            " ",
            "\n".join(
                ln for ln in dockerfile.read_text(errors="replace").splitlines()
                if not ln.lstrip().startswith("#")
            ),
        )
        df_lines = [ln.strip() for ln in raw_df.splitlines() if ln.strip()]
        last_from = max((i for i, ln in enumerate(df_lines) if re.match(r"^FROM\b", ln, flags=re.IGNORECASE)), default=0)
        final_stage = df_lines[last_from:]
        vol_idx = [
            i for i, ln in enumerate(final_stage)
            if re.match(r'^VOLUME\s+(?:\[\s*"/work"\s*\]|/work)\s*$', ln, flags=re.IGNORECASE)
        ]
        if not vol_idx:
            problems.append(f"{where}: environment/Dockerfile must declare 'VOLUME /work' in the final stage")
        elif any(re.match(r"^(?:COPY|ADD|RUN)\b", ln, flags=re.IGNORECASE) for ln in final_stage[vol_idx[-1] + 1 :]):
            problems.append(f"{where}: environment/Dockerfile must place 'VOLUME /work' after all COPY/ADD/RUN instructions in the final stage")
        rt_stacks, rt_problems = parse_dockerfile_runtimes(dockerfile)
        problems.extend(f"{where}: environment/Dockerfile: {p}" for p in rt_problems)
        if not rt_stacks and not rt_problems:
            problems.append(f"{where}: environment/Dockerfile must build on 'FROM oh-my-bench-<stack>:1'")
    if not (folder / "solution" / "solve.sh").is_file():
        problems.append(f"{where}: missing solution/solve.sh")
    if not (folder / "tests" / "test.sh").is_file():
        problems.append(f"{where}: missing tests/test.sh")

    task_gradelib = folder / "tests" / "gradelib.py"
    if not task_gradelib.is_file():
        problems.append(f"{where}: missing tests/gradelib.py")
    elif task_gradelib.read_bytes() != (SCRIPTS_DIR / "gradelib.py").read_bytes():
        problems.append(f"{where}: tests/gradelib.py is out of date; run try_task.py")

    if rubric:
        task_instr_copy = folder / "tests" / "instruction.md"
        if not task_instr_copy.is_file():
            problems.append(f"{where}: rubric items require tests/instruction.md; run try_task.py")
        elif instr_path.is_file() and task_instr_copy.read_bytes() != instr_path.read_bytes():
            problems.append(f"{where}: tests/instruction.md differs from instruction.md; run try_task.py")

    probes_dir, tried_path = task_companion_paths(folder)
    _, probe_problems = validate_probes(probes_dir, folder.name, rubric_ids)
    problems.extend(f"{where}: {p}" for p in probe_problems)

    problems.extend(f"{where}: {p}" for p in workspace_hygiene(folder, ws))

    tried_fresh = False
    if not tried_path.is_file():
        problems.append(f"{where}: not QA-verified; run QA (try_task.py --qa-pass)")
    else:
        tried = read_json(tried_path)
        if not isinstance(tried, dict) or tried.get("hash") != folder_hash(folder, probes_dir):
            problems.append(f"{where}: changed since QA; run QA again (try_task.py --qa-pass)")
        elif not tried.get("ok"):
            problems.append(f"{where}: try_task.py found problems: {tried.get('problems')}")
        else:
            tried_fresh = True

    if not tried_fresh:
        problems.extend(f"{where}: {p}" for p in lint_harbor_task(folder))

    return len(problems) == before


def cmd_tasks(ws: Path, only: str | None, only_task: str | None = None) -> None:
    if only_task and not only:
        fail(["--task requires a pattern id: stage.py WS tasks PATTERN --task TASK_ID"])
    jobs = {j["id"] for j in read_json(ws / "jobs-merged.json")["jobs"]}
    selected = [s["pattern"] for s in read_json(ws / "selection.json")["selected"]]
    if only and only not in selected:
        fail([f"{only} is not a selected pattern"])
    problems = []
    for pid in [only] if only else selected:
        base = ws / "benchmarks" / pid
        core_path = base / "core.json"
        if not core_path.is_file():
            problems.append(f"{pid}: no core.json")
            continue
        core = read_json(core_path)
        if not isinstance(core, dict):
            problems.append(f"{pid}: core.json must be a JSON object")
            continue
        if core.get("pattern") != pid:
            problems.append(f"{pid}: core.json 'pattern' must be {pid!r}")
        if not isinstance(core.get("name"), str) or not core["name"].strip():
            problems.append(f"{pid}: core.json needs a non-empty 'name'")
        seen_core_ids: set[str] = set()
        for field, job_key in (("core_elements", "evidence"), ("failure_modes", "jobs")):
            entries = core.get(field)
            if not isinstance(entries, list) or not entries:
                problems.append(f"{pid}: core.json needs a non-empty '{field}' list")
                continue
            for x in entries:
                if not isinstance(x, dict):
                    problems.append(f"{pid}: each entry of {field} must be an object")
                    continue
                xid = x.get("id")
                if not xid or not x.get("description"):
                    problems.append(f"{pid}: each entry of {field} needs id and description")
                elif xid in seen_core_ids:
                    problems.append(f"{pid}: duplicate id {xid!r} in core.json")
                else:
                    seen_core_ids.add(xid)
                refs = x.get(job_key)
                if not isinstance(refs, list) or not refs:
                    problems.append(f"{pid}: {field} {xid!r} needs non-empty '{job_key}' job ids")
                else:
                    for jid in refs:
                        if jid not in jobs:
                            problems.append(f"{pid}: {field} {xid!r} names unknown job {jid}")
        if only_task:
            target = base / "tasks" / only_task
            if not target.is_dir():
                problems.append(f"{pid}/{only_task}: task folder does not exist")
            else:
                check_task(target, pid, core, jobs, ws, problems)
                print(f"{pid}/{only_task}: checked")
        else:
            folders = sorted(p for p in (base / "tasks").glob("*") if p.is_dir()) if (base / "tasks").is_dir() else []
            valid_count = sum(check_task(f, pid, core, jobs, ws, problems) for f in folders)
            if valid_count < MIN_TASKS:
                problems.append(f"{pid}: {valid_count} tasks, need at least {MIN_TASKS}")
            print(f"{pid}: {valid_count} tasks")
    fail(problems)


def cmd_runtimes(ws: Path) -> None:
    dockerfiles = sorted((ws / "benchmarks").glob("*/tasks/*/environment/Dockerfile"))
    built = ensure_task_runtimes(dockerfiles)
    print(f"verified {len(built)} runtime stack(s): {', '.join(built) or 'none'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ws", type=Path)
    parser.add_argument("command", choices=["jobs", "merge", "grouping-input", "patterns", "selection",
                                            "author-input", "tasks", "runtimes"])
    parser.add_argument("arg", nargs="?")
    parser.add_argument("--session")
    parser.add_argument("--task")
    a = parser.parse_args()
    ws = a.ws.expanduser().resolve()
    {"jobs": lambda: cmd_jobs(ws, a.session), "merge": lambda: cmd_merge(ws),
     "grouping-input": lambda: cmd_grouping_input(ws), "patterns": lambda: cmd_patterns(ws),
     "selection": lambda: cmd_selection(ws), "author-input": lambda: cmd_author_input(ws, a.arg),
     "tasks": lambda: cmd_tasks(ws, a.arg, a.task), "runtimes": lambda: cmd_runtimes(ws)}[a.command]()


if __name__ == "__main__":
    main()
