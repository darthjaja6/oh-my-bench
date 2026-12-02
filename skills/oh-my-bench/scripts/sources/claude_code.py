"""History source plugin for Claude Code (`~/.claude/projects/*/*.jsonl`)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from sources._util import INJECTED, MESSAGE_CHARS, clip, clip_output, records, text_of


def claude_session(path: Path):
    turns, calls, current, cwd, start = [], {}, None, "", ""
    for offset, item in records(path):
        if item.get("isSidechain") or item.get("isMeta"):
            continue
        cwd = cwd or item.get("cwd", "")
        when = item.get("timestamp", "")
        start = start or when
        content = (item.get("message") or {}).get("content")
        if item.get("type") == "user":
            if isinstance(content, list) and any(b.get("type") == "tool_result" for b in content):
                for b in content:
                    step = calls.get(b.get("tool_use_id")) if b.get("type") == "tool_result" else None
                    if step:
                        out = b.get("content")
                        body = text_of(out) if isinstance(out, list) else str(out or "")
                        if step["kind"] == "subagent":
                            step["result"] = clip(body, MESSAGE_CHARS)
                        else:
                            step["output"] = clip_output(body)
                        step["error"] = bool(b.get("is_error"))
                continue
            images = sum(b.get("type") == "image" for b in content) if isinstance(content, list) else 0
            text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text_of(content), flags=re.S).strip()
            if not text or text.startswith(INJECTED):
                continue
            if text.startswith("[Request interrupted by user"):
                if current:
                    current["steps"].append({"kind": "turn_aborted", "time": when, "offset": offset})
                continue
            current = {"turn": len(turns) + 1, "time": when, "user": text, "images": images, "offset": offset, "steps": []}
            turns.append(current)
        elif item.get("type") == "assistant" and isinstance(content, list) and current:
            for b in content:
                if b.get("type") == "text" and b.get("text", "").strip():
                    current["steps"].append({"kind": "message", "text": clip(b["text"], MESSAGE_CHARS), "time": when, "offset": offset})
                elif b.get("type") == "tool_use":
                    name, args = b.get("name", ""), b.get("input") or {}
                    step = {"kind": "tool", "tool": name, "time": when, "offset": offset}
                    if name == "Bash":
                        step["command"] = args.get("command")
                    elif name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                        step["kind"], step["files"] = "edit", [{"file": args.get("file_path")}]
                    elif name in ("Task", "Agent"):
                        step["kind"], step["name"] = "subagent", args.get("description")
                        step["task"] = clip(args.get("prompt"), 800)
                    else:
                        step["args"] = clip(json.dumps(args, ensure_ascii=False), 300)
                    calls[b.get("id")] = step
                    current["steps"].append(step)
    return turns, cwd, start


def iter_sessions(home: Path, wanted):
    """Yield `(session_id, files_for_cache_key, parse_fn)` for Claude Code sessions."""
    for path in sorted((home / ".claude/projects").glob("*/*.jsonl")):
        sid = path.stem

        def parse(p=path, session_id=sid):
            turns, cwd, start = claude_session(p)
            if not turns:
                return None
            record = {"id": session_id, "agent": "claude-code", "project": cwd, "start": start, "raw": str(p)}
            return record, turns

        yield sid, [path], parse
