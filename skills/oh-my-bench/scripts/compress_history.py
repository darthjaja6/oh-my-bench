#!/usr/bin/env python3
"""Compress local coding-agent history into one readable JSON record per session.

  compress_history.py --out WS/history [--since YYYY-MM-DD]

Auto-discovers every parser plugin in `scripts/sources/*.py` (excluding `_*.py`). To add
support for another coding harness, drop a single `<harness>.py` file in `scripts/sources/`
implementing `iter_sessions(home: Path, wanted)` -> `(session_id, files, parse_fn)` where
`parse_fn()` returns `(record_dict, turns_list)` or `None`.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

from common import read_json, write_json

HOME = Path.home()
SOURCES_DIR = Path(__file__).resolve().parent / "sources"
FORMAT = 3  # bump when the compressed format changes, so cached sessions are rebuilt


def load_sources() -> list:
    modules = []
    for path in sorted(SOURCES_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"sources.{path.stem}", path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            modules.append(mod)
    return modules


def compact_polling(turns: list[dict]) -> None:
    """Replace runs of polling steps with one counter step."""
    for turn in turns:
        out = []
        for step in turn["steps"]:
            if step["kind"] == "polling":
                if out and out[-1]["kind"] == "polling_count":
                    out[-1]["count"] += 1
                else:
                    out.append({"kind": "polling_count", "count": 1})
            else:
                out.append(step)
        for i, step in enumerate(out, 1):
            step["step"] = i
        turn["steps"] = out


def mark_forks(sessions: list[dict]) -> None:
    """A session whose first user turns replay an earlier session's is marked as its fork."""
    ordered = sorted(sessions, key=lambda s: s["record"].get("start") or "")
    for i, s in enumerate(ordered):
        s["record"].pop("fork_of", None)
        s["record"].pop("replayed_turns", None)
        texts = [t["user"] for t in s["turns"]]
        best, origin = 0, None
        for earlier in ordered[:i]:
            prior = [t["user"] for t in earlier["turns"]]
            k = 0
            while k < min(len(texts), len(prior)) and texts[k] == prior[k]:
                k += 1
            if k >= 2 and k > best:
                best, origin = k, earlier["record"]["id"]
        if origin:
            s["record"]["fork_of"], s["record"]["replayed_turns"] = origin, best
            for t in s["turns"][:best]:
                t["replayed"], t["steps"] = True, []


def cache_key(files: list[Path]) -> list[int]:
    primary = files[0].stat()
    return [FORMAT, primary.st_size, int(primary.st_mtime)] + sorted(p.stat().st_size for p in files[1:])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--since", help="YYYY-MM-DD, inclusive")
    parser.add_argument("--exclude-cwd", action="append", default=[str(HOME / ".oh-my-bench")])
    args = parser.parse_args()
    out_dir = args.out / "compressed"
    out_dir.mkdir(parents=True, exist_ok=True)
    old = (
        {s["id"]: s for s in (read_json(args.out / "sessions.json") or {}).get("sessions", [])}
        if (args.out / "sessions.json").is_file()
        else {}
    )

    def wanted(cwd: str | None, start: str | None) -> bool:
        return not any((cwd or "").startswith(x) for x in args.exclude_cwd) and (
            not args.since or (start or "")[:10] >= args.since
        )

    sessions, seen_sids = [], set()
    for mod in load_sources():
        for sid, files, parse_fn in mod.iter_sessions(HOME, wanted):
            if sid in seen_sids:
                continue
            seen_sids.add(sid)
            key = cache_key(files)
            cached = out_dir / f"{sid}.json"
            prev = old.get(sid)
            if prev and prev.get("key") == key and "fork_of" not in prev and cached.is_file():
                if wanted(prev.get("project"), prev.get("start")):
                    sessions.append({"record": prev, "turns": read_json(cached)["turns"], "cached": True})
                continue
            try:
                parsed = parse_fn()
            except Exception as exc:  # one unreadable log must not stop the whole run
                print(f"skipped {files[0]}: {type(exc).__name__}: {exc}", file=sys.stderr)
                continue
            if not parsed:
                continue
            record, turns = parsed
            record["id"] = sid
            if turns and wanted(record.get("project"), record.get("start")):
                record["key"] = key
                sessions.append({"record": record, "turns": turns})

    mark_forks(sessions)
    records_out = []
    for s in sessions:
        if not s.get("cached"):
            compact_polling(s["turns"])
        r = s["record"]
        r["turns"] = len(s["turns"])
        r["steps"] = sum(len(t["steps"]) for t in s["turns"])
        times = [
            ts
            for t in s["turns"]
            for ts in (t.get("time"), *(st.get("time") for st in t["steps"]))
            if ts
        ]
        r["end"] = max(times, default=r["start"] or "")
        write_json(out_dir / f"{r['id']}.json", {"session": r["id"], "turns": s["turns"]})
        records_out.append(r)
    records_out.sort(key=lambda r: r["start"] or "")
    write_json(args.out / "sessions.json", {"sessions": records_out})
    size = sum(f.stat().st_size for f in out_dir.glob("*.json"))
    by_agent = dict(sorted(Counter(r["agent"] for r in records_out).items()))
    print(json.dumps({
        "sessions": len(records_out),
        "by_agent": by_agent,
        "forks": sum("fork_of" in r for r in records_out),
        "turns": sum(r["turns"] for r in records_out),
        "compressed_mb": round(size / 1e6, 1),
        "out": str(args.out),
    }))


if __name__ == "__main__":
    main()
