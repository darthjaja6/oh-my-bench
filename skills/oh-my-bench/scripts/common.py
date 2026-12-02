"""Small helpers shared by the OhMyBench scripts (Python 3.11+ stdlib only)."""

from __future__ import annotations

import json
import os
import shutil
import tomllib
from collections.abc import Iterable
from pathlib import Path


def read_json(path: str | Path):
    return json.loads(Path(path).read_text())


def write_json(path: str | Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def read_toml(path: str | Path) -> dict:
    return tomllib.loads(Path(path).read_text())


def find_harbor() -> str:
    override = os.environ.get("HARBOR_BIN")
    if override:
        return override
    found = shutil.which("harbor")
    if found:
        return found
    raise RuntimeError("harbor CLI not found on PATH (set HARBOR_BIN or install harbor)")


def solver_label(trial: dict) -> str:
    agent = trial.get("agent_info") or {}
    aname = agent.get("name") or "agent"
    mname = (agent.get("model_info") or {}).get("name")
    return f"{aname}:{mname}" if mname else aname


def iter_harbor_trials(run_dirs: Iterable[Path]) -> list[tuple[Path, dict]]:
    """Yield (trial_dir, result_dict) in chronological order so later runs supersede earlier ones."""
    records: list[tuple[str, str, str, Path, dict]] = []
    seen_paths: set[Path] = set()
    skip_subdirs = {"artifacts", "verifier", "agent"}
    for rdir in run_dirs:
        root = Path(rdir)
        if not root.is_dir():
            raise FileNotFoundError(f"run directory not found: {root}")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in skip_subdirs)
            if "result.json" not in filenames:
                continue
            res_path = Path(dirpath) / "result.json"
            resolved = res_path.resolve()
            if resolved in seen_paths:
                dirnames[:] = []
                continue
            data = read_json(resolved)
            if not isinstance(data, dict) or "task_name" not in data or "agent_info" not in data:
                continue
            seen_paths.add(resolved)
            dirnames[:] = []
            records.append((
                str(data.get("started_at") or ""),
                str(data.get("finished_at") or ""),
                str(resolved),
                resolved.parent,
                data,
            ))
    records.sort(key=lambda x: (x[0], x[1], x[2]))
    return [(trial_dir, data) for _, _, _, trial_dir, data in records]
