"""History source plugin for OpenAI Codex (`~/.codex/sessions` and `archived_sessions`)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from sources._util import INJECTED, MESSAGE_CHARS, POLLING, clip, clip_output, records, text_of


def parse_exec_output(text: str):
    """Exit code and output from a Codex exec / exec_command result."""
    exits, outputs = [], []
    for m in re.finditer(r'\{"chunk_id".*?\}(?=\s*$|\s*\{"chunk_id")', text, flags=re.S | re.M):
        try:
            chunk = json.loads(m.group(0))
            exits.append(chunk.get("exit_code"))
            outputs.append(chunk.get("output", ""))
        except json.JSONDecodeError:
            continue
    if not outputs:
        code = re.search(r"(?:Process exited with code|Exit code:)\s*(-?\d+)", text)
        exits = [int(code.group(1))] if code else []
        outputs = [text.split("Output:\n", 1)[-1]]
    exit_code = next((e for e in exits if e not in (0, None)), exits[0] if exits else None)
    return exit_code, "\n".join(o for o in outputs if o)


def patch_files(patch: str | None) -> list[dict]:
    files, current = [], None
    for line in (patch or "").splitlines():
        m = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)", line)
        if m:
            current = {"file": m.group(2).strip(), "change": m.group(1).lower(), "added": 0, "removed": 0}
            files.append(current)
        elif current and line.startswith("+") and not line.startswith("+++"):
            current["added"] += 1
        elif current and line.startswith("-") and not line.startswith("---"):
            current["removed"] += 1
    return files


def codex_meta(path: Path) -> dict | None:
    for _, item in records(path):
        return item.get("payload", {}) if item.get("type") == "session_meta" else None
    return None


def codex_subagent_summary(path: Path, meta: dict) -> dict:
    """Name, step count, and final result of one subagent session."""
    steps, final, started = 0, "", meta.get("subagent_history_start_ordinal") is None
    first = last = ""
    for _, item in records(path):
        p = item.get("payload") or {}
        kind = p.get("type") if isinstance(p, dict) else None
        if item.get("type") == "response_item" and kind == "agent_message":
            started = True  # task prompt: history before it is copied from parent
            continue
        if not started:
            continue
        first = first or item.get("timestamp", "")
        last = item.get("timestamp", last)
        if item.get("type") == "response_item" and kind in ("custom_tool_call", "function_call", "local_shell_call"):
            if p.get("name") not in POLLING:
                steps += 1
        elif item.get("type") == "event_msg" and kind == "task_complete":
            final = p.get("last_agent_message") or final
    raw_src = meta.get("source")
    sub = raw_src.get("subagent") if isinstance(raw_src, dict) else None
    source = sub.get("thread_spawn", {}) if isinstance(sub, dict) else {}
    return {
        "name": (source.get("agent_path") or meta.get("agent_path") or (sub if isinstance(sub, str) else "")).rsplit("/", 1)[-1],
        "nickname": meta.get("agent_nickname"),
        "steps": steps,
        "result": clip(final, MESSAGE_CHARS),
        "start": first,
        "end": last,
        "file": str(path),
    }


def link_subagents(turns: list[dict], children: list[dict]) -> None:
    """Attach each child summary to the spawn step with the same name, in order."""
    remaining = sorted(children, key=lambda c: c["start"] or "")
    for turn in turns:
        for step in turn["steps"]:
            if step["kind"] != "subagent":
                continue
            match = next((c for c in remaining if c["name"] == step.get("name")), None)
            if match is None and remaining:
                match = remaining[0]
            if match:
                remaining.remove(match)
                step.update({k: match[k] for k in ("steps", "result", "file")})


def codex_session(path: Path, children: list[dict]) -> list[dict]:
    """Turns with their steps for one top-level Codex session."""
    events, calls = [], {}
    has_user_events = False
    for offset, item in records(path):
        t = item.get("type")
        p = item.get("payload") or {}
        if not isinstance(p, dict):
            continue
        kind = p.get("type")
        when = item.get("timestamp", "")
        if t == "event_msg" and kind == "user_message":
            has_user_events = True
            images = len(p.get("images") or []) + len(p.get("local_images") or [])
            events.append(("user_event", {"time": when, "text": p.get("message", ""), "images": images, "offset": offset}))
        elif t == "response_item" and kind == "message" and p.get("role") == "user":
            content = p.get("content") or []
            images = sum(isinstance(c, dict) and c.get("type") == "input_image" for c in content)
            events.append(("user_item", {"time": when, "text": text_of(content).strip(), "images": images, "offset": offset}))
        elif t == "event_msg" and kind == "agent_message":
            events.append(("step", {"kind": "message", "text": clip(p.get("message"), MESSAGE_CHARS), "time": when, "offset": offset}))
        elif t == "response_item" and kind in ("custom_tool_call", "function_call", "local_shell_call"):
            name = p.get("name") or kind
            step = {"kind": "tool", "tool": name, "time": when, "offset": offset}
            raw = p.get("input") if kind == "custom_tool_call" else p.get("arguments")
            if kind == "local_shell_call":
                step["command"] = " ".join((p.get("action") or {}).get("command") or [])
            elif name == "exec":
                cmds = [json.loads(f'"{c}"') for c in re.findall(r'"?\bcmd"?\s*:\s*"((?:[^"\\]|\\.)*)"', raw or "")]
                step["command"] = "\n".join(cmds) if cmds else clip(raw, 800)
            elif name == "apply_patch":
                step["kind"], step["files"] = "edit", patch_files(raw)
            else:
                try:
                    args = json.loads(raw or "{}")
                except json.JSONDecodeError:
                    args = {}
                if name in ("exec_command", "shell", "run"):
                    cmd = args.get("cmd") or args.get("command")
                    step["command"] = " ".join(cmd) if isinstance(cmd, list) else cmd
                elif name == "spawn_agent":
                    step["kind"], step["name"] = "subagent", args.get("task_name") or args.get("agent_name")
                elif name == "view_image":
                    step["path"] = args.get("path")
                elif name == "request_user_input_async":
                    step["kind"] = "question"
                    step["text"] = clip(json.dumps(args.get("questions"), ensure_ascii=False), 800)
                elif name in POLLING:
                    step["kind"] = "polling"
                else:
                    step["args"] = clip(raw, 300)
            calls[p.get("call_id")] = step
            events.append(("step", step))
        elif t == "response_item" and kind in ("custom_tool_call_output", "function_call_output", "local_shell_call_output"):
            step = calls.get(p.get("call_id"))
            if not step or step["kind"] in ("polling", "subagent", "question"):
                continue
            out = p.get("output")
            out = text_of(out) if isinstance(out, list) else str(out or "")
            if step["kind"] == "edit":
                step["ok"] = "Success" in out
            else:
                step["exit"], body = parse_exec_output(out)
                step["output"] = clip_output(body)
        elif t == "event_msg" and kind == "web_search_end":
            events.append(("step", {"kind": "web_search", "query": p.get("query"), "time": when, "offset": offset}))
        elif t == "event_msg" and kind in ("turn_aborted", "context_compacted", "thread_rolled_back"):
            events.append(("step", {"kind": kind, "time": when, "offset": offset}))
        elif t == "event_msg" and kind == "mcp_tool_call_end":
            inv = p.get("invocation") or {}
            events.append(("step", {"kind": "tool", "tool": f"mcp:{inv.get('server')}/{inv.get('tool')}", "time": when, "offset": offset}))

    user_kind = "user_event" if has_user_events else "user_item"
    turns, seen, current = [], set(), None
    for kind, data in events:
        if kind == user_kind:
            text = data["text"].strip()
            if not text or text.startswith(INJECTED) or (user_kind == "user_item" and text in seen):
                continue
            seen.add(text)
            current = {"turn": len(turns) + 1, "time": data["time"], "user": text, "images": data["images"], "offset": data["offset"], "steps": []}
            turns.append(current)
        elif kind == "step" and current:
            current["steps"].append(data)
    link_subagents(turns, children)
    return turns


def iter_sessions(home: Path, wanted):
    """Yield `(session_id, files_for_cache_key, parse_fn)` for top-level Codex sessions."""
    top, subs = {}, {}
    for root in (home / ".codex/sessions", home / ".codex/archived_sessions"):
        for path in sorted(root.glob("**/*.jsonl")):
            meta = codex_meta(path)
            if not meta or "id" not in meta:
                continue
            source = meta.get("source")
            if isinstance(source, dict):
                sub = source.get("subagent")
                spawn = sub.get("thread_spawn", {}) if isinstance(sub, dict) else {}
                parent = meta.get("parent_thread_id") or spawn.get("parent_thread_id")
                if parent:
                    subs.setdefault(parent, []).append((path, meta))
            elif source != "exec" and wanted(meta.get("cwd"), meta.get("timestamp")):
                top[meta["id"]] = (path, meta)

    for sid, (path, meta) in top.items():
        child_files = subs.get(sid, [])
        files = [path, *(p for p, _ in child_files)]

        def parse(p=path, m=meta, cf=child_files, session_id=sid):
            children = [codex_subagent_summary(cp, cm) for cp, cm in cf]
            turns = codex_session(p, children)
            if not turns:
                return None
            record = {
                "id": session_id,
                "agent": "codex",
                "project": m.get("cwd"),
                "start": m.get("timestamp"),
                "raw": str(p),
                "subagent_files": len(cf),
            }
            return record, turns

        yield sid, files, parse
