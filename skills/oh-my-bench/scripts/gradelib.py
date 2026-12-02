#!/usr/bin/env python3
"""Harbor verifier driver and behaviour-check helpers for OhMyBench tasks (stdlib only).

Copy this file into each task's `tests/gradelib.py` and invoke it from `tests/test.sh`:

    #!/usr/bin/env bash
    set -euo pipefail
    python3 /tests/gradelib.py

When a task has deterministic behaviour checks, put them in `tests/checks.py`:

    import sys; sys.path.insert(0, "/tests")
    from gradelib import Checks, run, locate

    c = Checks()
    with c.check("fix_holds"):
        code, out = run("python3 -m tool --input /tests/hidden/case1.json")
        c.score = 1.0 if code == 0 and "expected" in out else 0.0
    c.report()

`gradelib.py` reads `/tests/spec.json`, runs `/tests/checks.py` (if `checks` is non-empty),
evaluates `rubric` items against `judge_files` + the agent's final reply staged at
`/logs/artifacts/agent/trajectory.json` (or `oracle.txt`) by `[[verifier.collect]]`,
computes the weighted + gated score, and writes `/logs/verifier/details.json` and
`/logs/verifier/reward.json`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import time
import traceback
import urllib.request
from pathlib import Path

TESTS_DIR = Path("/tests")
WORK_DIR = Path("/work")
COLLECTED_AGENT_LOGS = Path("/logs/artifacts/agent")
VERIFIER_LOGS = Path("/logs/verifier")

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv"}
MAX_FILE_BYTES = 32_000
MAX_TOTAL_FILE_BYTES = 160_000
MAX_REPLY_CHARS = 48_000


class Checks:
    """Collects deterministic check results; an uncaught exception scores that check 0."""

    def __init__(self):
        self.results = []
        self.score = None
        self.note = ""

    @contextlib.contextmanager
    def check(self, check_id):
        self.score, self.note = None, ""
        try:
            yield self
        except Exception as exc:
            self.score = 0.0
            self.note = f"{type(exc).__name__}: {exc}"[:300] + " " + traceback.format_exc()[-300:]
        value = 0.0 if self.score is None else max(0.0, min(1.0, float(self.score)))
        self.results.append({"id": check_id, "passed": value, "note": self.note[:500]})

    def report(self):
        print(json.dumps({"checks": self.results}))


def run(cmd, cwd="/work", timeout=120, env=None):
    """Run a command; returns (exit code, stdout + stderr). Never raises on failure."""
    try:
        r = subprocess.run(
            cmd,
            shell=isinstance(cmd, str),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as exc:
        return -9, f"timed out after {timeout}s: {exc}"


def _within_root(path: Path, root_resolved: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root_resolved)
    except OSError:
        return False


def locate(pattern, root="/work", exclude=()):
    """Files under `root` at any depth matching glob `pattern`, skipping SKIP_DIRS and `exclude`."""
    skip = {*SKIP_DIRS, *exclude}
    root_path = Path(root)
    if not root_path.is_dir():
        return []
    root_resolved = root_path.resolve()
    return sorted(
        p for p in root_path.rglob(pattern)
        if _within_root(p, root_resolved)
        and p.is_file()
        and not skip.intersection(p.relative_to(root_path).parts[:-1])
    )


def task_score(spec, results):
    """Weighted mean across all items in spec, multiplied by any failed item's gate."""
    items = list(spec.get("checks") or []) + list(spec.get("rubric") or [])
    if not items:
        return None
    missing = [i["id"] for i in items if i["id"] not in results]
    if missing:
        raise KeyError(f"Missing item results: {missing}")
    got = {i["id"]: max(0.0, min(1.0, float(results[i["id"]]))) for i in items}
    total = sum(i["weight"] for i in items)
    score = sum(i["weight"] * got[i["id"]] for i in items) / total
    for item in items:
        if "gate" in item and got[item["id"]] < 0.999:
            score *= item["gate"]
    return round(score, 4)


def _message_text(msg) -> str:
    if isinstance(msg, str):
        return msg.strip()
    if isinstance(msg, list):
        parts = []
        for part in msg:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        return "\n".join(parts).strip()
    return ""


def read_agent_reply(collected_dir: Path = COLLECTED_AGENT_LOGS) -> tuple[str, str, bool]:
    """Return (source_kind, final_reply_text, logs_staged)."""
    traj_path = collected_dir / "trajectory.json"
    if traj_path.is_file():
        data = json.loads(traj_path.read_text(errors="replace"))
        steps = (data.get("steps") or []) if isinstance(data, dict) else []
        for step in reversed(steps):
            if isinstance(step, dict) and step.get("source") == "agent":
                text = _message_text(step.get("message"))
                if text:
                    return "trajectory", text[-MAX_REPLY_CHARS:], True
        return "trajectory", "", True
    oracle_path = collected_dir / "oracle.txt"
    if oracle_path.is_file():
        return "oracle", oracle_path.read_text(errors="replace").strip()[-MAX_REPLY_CHARS:], True
    return "empty", "", collected_dir.is_dir()


def collect_judge_files(patterns: list[str], root: Path = WORK_DIR) -> str:
    """Read workspace files matched by `judge_files` globs, newest files first."""
    for pat in patterns or []:
        if not isinstance(pat, str) or not pat.strip() or pat.startswith("/") or ".." in Path(pat).parts:
            raise ValueError(f"judge_files pattern must be a relative path glob, got {pat!r}")
    if not patterns or not root.is_dir():
        return "(none)"
    root_resolved = root.resolve()
    matched: dict[Path, float] = {}
    for pat in patterns:
        candidates = (
            locate(pat, root)
            if "/" not in pat
            else (
                p for p in root.glob(pat)
                if _within_root(p, root_resolved)
                and p.is_file()
                and not SKIP_DIRS.intersection(p.relative_to(root).parts[:-1])
            )
        )
        for path in candidates:
            try:
                matched[path] = path.stat().st_mtime
            except OSError:
                continue
    if not matched:
        return "(no matching files found in /work)"
    ordered = sorted(matched, key=lambda p: (-matched[p], str(p.relative_to(root))))
    chunks, used = [], 0
    for path in ordered:
        rel = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            continue
        snippet = raw[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
        if len(raw) > MAX_FILE_BYTES:
            snippet += f"\n... [truncated after {MAX_FILE_BYTES} bytes]"
        block = f"=== WORKSPACE FILE: {rel} ===\n{snippet}\n"
        if used + len(block) > MAX_TOTAL_FILE_BYTES:
            chunks.append(f"... [remaining files omitted after {MAX_TOTAL_FILE_BYTES} bytes]")
            break
        chunks.append(block)
        used += len(block)
    return "\n".join(chunks) if chunks else "(no readable text files matched)"


def _parse_verdict(raw_text: str) -> tuple[float, str]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    candidates = [cleaned]
    candidates.extend(reversed(re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)))
    candidates.extend(reversed(re.findall(r"\{[^{}]*\}", cleaned)))
    brace = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if brace:
        candidates.append(brace.group(0))
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and "passed" in obj:
                passed = obj["passed"]
                val = 1.0 if passed is True else (0.0 if passed is False else float(passed))
                return max(0.0, min(1.0, val)), str(obj.get("reason", ""))[:600]
        except (ValueError, TypeError):
            continue
    raise ValueError(f"Judge response did not contain valid JSON with 'passed': {cleaned[:300]}")


def judge_rubric_item(item: dict, instruction: str, reply: str, files_blob: str) -> dict:
    model = (os.environ.get("JUDGE_MODEL") or "").strip()
    if not model:
        raise RuntimeError(
            "Task has rubric items, but JUDGE_MODEL is not set in verifier environment."
        )
    base_url = (os.environ.get("JUDGE_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    api_key = (os.environ.get("JUDGE_API_KEY") or "").strip()

    system_prompt = (
        "You are an impartial benchmark grader evaluating one rubric item on an AI agent's completed attempt.\n"
        "Judge substance rather than formatting or wording. Rely strictly on the provided Answer Key, "
        "Criterion, Agent Final Reply, and Workspace Files.\n"
        "Respond with ONLY a valid JSON object: {\"passed\": true or false, \"reason\": \"1-3 concise sentences\"}."
    )
    user_prompt = (
        f"## Task Instruction\n{instruction.strip()}\n\n"
        f"## Rubric Item ({item['id']})\n"
        f"Criterion:\n{item['criterion']}\n\n"
        f"Answer Key:\n{item['key']}\n\n"
        f"## Agent Final Reply\n{reply if reply else '(empty reply)'}\n\n"
        f"## Workspace Files (judge_files)\n{files_blob}\n\n"
        "Return ONLY JSON: {\"passed\": true|false, \"reason\": \"...\"}."
    )
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_completion_tokens": 8192,
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "oh-my-bench/1.0"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    last_err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(f"{base_url}/chat/completions", data=payload, headers=headers)
            with urllib.request.urlopen(req, timeout=300) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
            msg = body["choices"][0]["message"]
            content = msg.get("content") or ""
            passed, reason = _parse_verdict(content)
            return {"id": item["id"], "passed": passed, "note": reason}
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"LLM judge failed for {item['id']}: {last_err}")


def run_deterministic_checks(spec: dict, tests_dir: Path = TESTS_DIR) -> list[dict]:
    declared = spec.get("checks") or []
    if not declared:
        return []
    script = tests_dir / "checks.py"
    if not script.is_file():
        raise RuntimeError("spec.json declares checks, but /tests/checks.py is missing")
    r = subprocess.run(
        ["python3", "-I", str(script)],
        cwd=str(WORK_DIR),
        capture_output=True,
        text=True,
        timeout=1800,
    )
    lines = r.stdout.strip().splitlines()
    try:
        reported = json.loads(lines[-1])["checks"]
    except (IndexError, ValueError, KeyError, TypeError) as exc:
        tail = (f"stdout: {r.stdout[-300:]} stderr: {r.stderr[-300:]}").strip()
        raise RuntimeError(f"checks.py exit {r.returncode}, unreadable output: {tail}") from exc
    if r.returncode != 0:
        tail = (f"stdout: {r.stdout[-300:]} stderr: {r.stderr[-300:]}").strip()
        raise RuntimeError(f"checks.py exited {r.returncode}: {tail}")
    by_id = {c["id"]: c for c in reported}
    missing = [c["id"] for c in declared if c["id"] not in by_id]
    if missing:
        raise RuntimeError(f"checks.py omitted declared check ids: {missing}")
    return [
        {
            "id": c["id"],
            "passed": max(0.0, min(1.0, float(by_id[c["id"]].get("passed", 0.0)))),
            "note": str(by_id[c["id"]].get("note", ""))[:500],
        }
        for c in declared
    ]


def run_rubric(spec: dict, tests_dir: Path = TESTS_DIR) -> tuple[list[dict], str, str]:
    declared = spec.get("rubric") or []
    mode = (os.environ.get("OHMYBENCH_RUBRIC_MODE") or "auto").strip().lower()
    if mode not in ("auto", "synthetic"):
        raise RuntimeError(f"Unsupported OHMYBENCH_RUBRIC_MODE={mode!r} (expected 'auto' or 'synthetic')")
    source_kind, reply, staged = read_agent_reply()
    if not declared:
        return [], source_kind, reply

    if not staged:
        raise RuntimeError(
            "Missing /logs/artifacts/agent in verifier container; ensure task.toml declares "
            "[[verifier.collect]] to stage /logs/agent logs."
        )

    judge_patterns = spec.get("judge_files") or []
    files_blob = collect_judge_files(judge_patterns)
    has_matched_files = files_blob.startswith("=== WORKSPACE FILE:")

    if not reply and not has_matched_files:
        return [
            {"id": r["id"], "passed": 0.0, "note": "empty agent reply and no matching judge_files"}
            for r in declared
        ], "empty", ""

    if mode == "synthetic":
        raw_fail = (os.environ.get("OHMYBENCH_FAIL_RUBRIC") or "").strip()
        fail_all = raw_fail == "*"
        failed = {x.strip() for x in raw_fail.split(",") if x.strip()}
        return [
            {
                "id": r["id"],
                "passed": 0.0 if (fail_all or r["id"] in failed) else 1.0,
                "note": "synthetic fail" if (fail_all or r["id"] in failed) else "synthetic pass",
            }
            for r in declared
        ], "synthetic", reply

    instruction_path = tests_dir / "instruction.md"
    if not instruction_path.is_file():
        raise RuntimeError("spec.json declares rubric items, but /tests/instruction.md is missing")
    instruction = instruction_path.read_text(errors="replace")
    results = [judge_rubric_item(r, instruction, reply, files_blob) for r in declared]
    return results, source_kind, reply


def verify_main() -> None:
    spec = json.loads((TESTS_DIR / "spec.json").read_text())
    checks_res = run_deterministic_checks(spec)
    rubric_res, reply_source, reply = run_rubric(spec)

    all_items = checks_res + rubric_res
    ids = [x["id"] for x in all_items]
    if len(ids) != len(set(ids)):
        raise RuntimeError(f"Duplicate item ids in spec.json: {ids}")

    item_map = {x["id"]: x["passed"] for x in all_items}
    score = task_score(spec, item_map)
    if score is None:
        raise RuntimeError("Task produced None score (no checks or rubric items in spec.json)")

    VERIFIER_LOGS.mkdir(parents=True, exist_ok=True)
    details = {
        "score": score,
        "checks": checks_res,
        "rubric": rubric_res,
        "reply_source": reply_source,
        "reply_excerpt": reply[:1000],
    }
    (VERIFIER_LOGS / "details.json").write_text(json.dumps(details, indent=2, ensure_ascii=False) + "\n")
    (VERIFIER_LOGS / "reward.json").write_text(json.dumps({"reward": score}) + "\n")
    print(json.dumps({"reward": score, "checks": checks_res, "rubric": rubric_res}))


if __name__ == "__main__":
    verify_main()
