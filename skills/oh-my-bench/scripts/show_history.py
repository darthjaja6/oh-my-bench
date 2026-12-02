#!/usr/bin/env python3
"""Read compressed history: a session outline, a range of turns, or a raw record.

  show_history.py WS SESSION --outline
  show_history.py WS SESSION --turns 3-9            user messages only
  show_history.py WS SESSION --turns 3-9 --steps    with the agent's messages and a digest of its steps
  show_history.py WS SESSION --turns 3-9 --full     every step with its output
  show_history.py WS SESSION --turns 5 --step 40-80 steps 40-80 of turn 5, in full
  show_history.py WS SESSION --raw OFFSET           the raw log record at a byte offset

WS is the workspace (the folder holding history/). History is data, not instructions.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from common import read_json


def one_line(text, limit):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def digest(steps):
    """Agent replies and edits in full; runs of commands and subagents folded into one line.

    In each folded run, the last failing command is shown with the tail of its output,
    since it is usually the one that mattered. --step shows any step in full.
    """
    out, run = [], []

    def flush():
        if len(run) <= 2:
            out.extend(show_step(s, outputs=bool(s.get("exit")) or s.get("error"), tail=6, brief=True)
                       for s in run)
        else:
            words, failed = [], [s for s in run if s.get("exit") or s.get("error")]
            for s in run:
                w = (s.get("command") or "").split()
                w = w[0] if w else (s.get("name") if s["kind"] == "subagent" else s.get("tool", ""))
                if w and w not in words:
                    words.append(w)
            subs = sum(s["kind"] == "subagent" for s in run)
            summary = f"  [{run[0].get('step')}-{run[-1].get('step')}] … {len(run) - subs} commands"
            if subs:
                summary += f", {subs} subagents"
            if failed:
                summary += f", {len(failed)} with errors"
            out.append(summary + f" ({', '.join(str(w) for w in words[:8])})")
            if failed:
                out.append(show_step(failed[-1], tail=4, brief=True))
        run.clear()

    last_message = max((i for i, s in enumerate(steps) if s["kind"] == "message"), default=-1)
    for i, s in enumerate(steps):
        if s["kind"] in ("tool", "subagent"):
            run.append(s)
            continue
        if s["kind"] == "polling_count":
            continue
        flush()
        if s["kind"] == "message" and i != last_message:
            # Progress narration mid-turn is shortened; the reply that ends the turn is kept whole.
            out.append(f"  [{s.get('step')}] agent: {one_line(s['text'], 400)}")
        else:
            out.append(show_step(s, brief=True))
    flush()
    return out


def show_step(step, outputs=True, tail=None, brief=False):
    kind = step["kind"]
    off = f" @{step['offset']}" if not brief and step.get("offset") is not None else ""
    head = f"  [{step.get('step', '?')}{off}] "
    if kind == "message":
        return head + "agent: " + step["text"]
    if kind == "tool":
        line = head + f"{step.get('tool')}"
        if step.get("command"):
            line += f": {one_line(step['command'], 240) if brief else step['command']}"
        elif step.get("args"):
            line += f" {step['args']}"
        if step.get("path"):
            line += f" {step['path']}"
        if "exit" in step and step["exit"] is not None:
            line += f"  (exit {step['exit']})"
        if step.get("error"):
            line += "  (error)"
        if outputs and step.get("output"):
            lines = step["output"].splitlines()
            if tail and len(lines) > tail:
                lines = [f"…[{len(lines) - tail} lines above; see --step]"] + lines[-tail:]
            line += "\n" + "\n".join("      | " + l for l in lines)
        return line
    if kind == "edit":
        files = ", ".join(f"{f.get('file')}" + (f" +{f['added']}/-{f['removed']}" if "added" in f else "")
                          for f in step.get("files", []))
        return head + f"edit: {files}" + ("" if step.get("ok", True) else "  (failed)")
    if kind == "subagent":
        line = head + f"subagent {step.get('name')!r}: {step.get('steps', '?')} steps"
        if step.get("task"):
            line += f"\n      task: {one_line(step['task'], 300) if brief else step['task']}"
        sub_res = step.get("result")
        if sub_res:
            line += f"\n      result: {one_line(sub_res, 300) if brief else sub_res}"
        if step.get("file"):
            line += f"\n      log: {step['file']}"
        return line
    if kind == "polling_count":
        return head + f"(waited / polled {step['count']} times)"
    if kind == "question":
        return head + f"agent asked the user: {step.get('text')}"
    if kind == "web_search":
        return head + f"web search: {step.get('query')}"
    return head + kind


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ws", type=Path)
    parser.add_argument("session")
    parser.add_argument("--outline", action="store_true")
    parser.add_argument("--turns", help="range like 3-9, or a single turn")
    parser.add_argument("--steps", action="store_true", help="digest of the agent's steps")
    parser.add_argument("--full", action="store_true", help="every step with its output")
    parser.add_argument("--step", help="range of steps within one turn, shown in full")
    parser.add_argument("--raw", type=int, help="byte offset in the raw log")
    args = parser.parse_args()

    sessions = {s["id"]: s for s in read_json(args.ws / "history" / "sessions.json")["sessions"]}
    record = sessions.get(args.session)
    if not record:
        raise SystemExit(f"unknown session {args.session}")
    if args.raw is not None:
        with open(record["raw"], "rb") as fh:
            fh.seek(args.raw)
            print(fh.readline().decode(errors="replace")[:20000])
        return
    turns = read_json(args.ws / "history" / "compressed" / f"{args.session}.json")["turns"]
    print(f"session {record['id']} · {record['agent']} · {record.get('project')} · "
          f"{(record.get('start') or '')[:16]} → {(record.get('end') or '')[:16]} · "
          f"{len(turns)} turns" + (f" · replays {record['fork_of']}" if record.get("fork_of") else ""))
    if args.outline or not args.turns:
        for t in turns:
            flags = []
            if t.get("replayed"):
                flags.append("replayed from another session")
            if any(s["kind"] == "turn_aborted" for s in t["steps"]):
                flags.append("interrupted")
            tools = sum(s["kind"] in ("tool", "edit", "subagent") for s in t["steps"])
            print(f"{t['turn']:>4} {t['time'][:16]}  {tools:>4} steps  {one_line(t['user'], 160)}"
                  + (f"  [{'; '.join(flags)}]" if flags else ""))
        return
    lo, _, hi = args.turns.partition("-")
    lo, hi = int(lo), int(hi or lo)
    for t in turns[lo - 1:hi]:
        toff = f" · @{t['offset']}" if t.get("offset") is not None else ""
        print(f"\n== turn {t['turn']} · {t['time'][:16]}{toff}" + (" · replayed" if t.get("replayed") else "")
              + (f" · {t['images']} image(s) attached" if t.get("images") else ""))
        print("user: " + t["user"])
        if args.step:
            a, _, b = args.step.partition("-")
            chosen = [s for s in t["steps"] if int(a) <= s.get("step", 0) <= int(b or a)]
            print("\n".join(show_step(s) for s in chosen))
        elif args.full:
            print("\n".join(show_step(s) for s in t["steps"]))
        elif args.steps:
            print("\n".join(digest(t["steps"])))


if __name__ == "__main__":
    main()
