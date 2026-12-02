"""Shared helpers for drop-in session history parsers (Python 3.11+ stdlib only)."""

from __future__ import annotations

import json

INJECTED = ("<", "# AGENTS.md", "# CLAUDE.md", "Caveat:")
POLLING = {
    "wait", "wait_agent", "sleep", "list_agents", "get_goal", "update_plan",
    "write_stdin", "followup_task", "send_message", "interrupt_agent",
}
MESSAGE_CHARS, OUTPUT_HEAD, OUTPUT_TAIL, OUTPUT_CHARS = 2000, 15, 8, 1500


def clip(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 15] + " …[clipped]"


def clip_output(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    if len(lines) > OUTPUT_HEAD + OUTPUT_TAIL:
        hidden = len(lines) - OUTPUT_HEAD - OUTPUT_TAIL
        lines = lines[:OUTPUT_HEAD] + [f"…[{hidden} lines omitted]…"] + lines[-OUTPUT_TAIL:]
    out = "\n".join(lines)
    if len(out) > OUTPUT_CHARS:
        out = out[: OUTPUT_CHARS // 2] + "\n…[clipped]…\n" + out[-OUTPUT_CHARS // 2 :]
    return out


def records(path):
    """Yield (byte offset, parsed JSON dict) for each line of a JSONL file."""
    offset = 0
    with open(path, "rb") as fh:
        for raw in fh:
            try:
                obj = json.loads(raw.decode("utf-8", errors="replace"))
                if isinstance(obj, dict):
                    yield offset, obj
            except ValueError:
                pass
            offset += len(raw)


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") in ("input_text", "output_text", "text"):
            parts.append(c.get("text", ""))
    return "\n".join(parts)
