"""Render an OhMyBench report summary as one self-contained HTML page (stdlib only).

The page reads like the benchmark section of a model-release post: a headline chart,
one small bar chart per kind of work, and a few lines saying what the numbers mean.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from html import escape

PALETTE = ["#5B5BD6", "#12A38A", "#E09A2C", "#D9506A", "#8B6BD6", "#5F7187", "#3E9A4D", "#C9579A"]
INK, MUTE, GHOST = "#0f172a", "#64748b", "#cbd5e1"
REPO_URL = "https://github.com/darthjaja6/oh-my-bench"
REPO_LABEL = "github.com/darthjaja6/oh-my-bench"
# Chart viewBox widths match their rendered pixel widths in the 1072px content area,
# so text sizes stay the same in every chart.
CONTENT_W = 1072


def full_name(label: str) -> str:
    """`codex:openai/gpt-5` -> `gpt-5 (codex)`."""
    agent, _, model = label.partition(":")
    return f"{model.split('/')[-1]} ({agent})" if model else label


def display_names(models: list[str]) -> dict[str, tuple[str, str]]:
    """(name, harness) per model, e.g. ('claude-sonnet-4-5', 'via claude-code')."""
    base: dict[str, tuple[str, str]] = {}
    for m in models:
        agent, _, model = m.partition(":")
        if model:
            base[m] = (re.sub(r"-\d{8}$", "", model.split("/")[-1]), f"via {agent}")
        else:
            base[m] = (agent, "")
    name_counts = Counter(name for name, _ in base.values())
    full_counts = Counter(full_name(m) for m in models)
    out: dict[str, tuple[str, str]] = {}
    for m in models:
        name, sub = base[m]
        if name_counts[name] == 1:
            out[m] = (name, sub)
        elif full_counts[full_name(m)] == 1:
            out[m] = (full_name(m), "")
        else:
            out[m] = (m, "")
    return out


def stripes(color: str) -> tuple[str, str]:
    """SVG pattern definition and fill reference for a striped (partial) bar."""
    pid = f"st{color[1:]}"
    return (
        f'<pattern id="{pid}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        f'<rect width="6" height="6" fill="{color}" fill-opacity="0.3"/><rect width="3" height="6" fill="{color}"/></pattern>',
        f"url(#{pid})",
    )


def leaders(values: dict[str, float], tie: float) -> list[str]:
    best = max(values.values())
    return [m for m, v in values.items() if best - v <= tie]


def split_id(name: str, limit: int) -> list[str]:
    """Break a model id after a hyphen into at most two lines of about `limit` characters."""
    lines = [""]
    for part in name.split("-"):
        if lines[-1] and len(lines[-1]) + 1 + len(part) > limit:
            lines[-1] += "-"
            lines.append(part)
        else:
            lines[-1] += f"-{part}" if lines[-1] else part
    if len(lines) > 2:
        lines = [lines[0], "-".join(lines[1:])]
    if len(lines[-1]) > limit:
        lines[-1] = lines[-1][: limit - 1] + "…"
    return lines


def vchart(bars: list[dict], tie: float | None, width: int, height: int, labels: bool) -> str:
    """Vertical bar chart. Each bar: model, color, value (0-100 or None = not run), text, flag, name, sub.

    `tie` is the tie threshold used to bold the leaders; None means no leader is declared.
    """
    left, right, top = 34, 10, 26
    bottom = 88 if labels else 10
    plot_w, plot_h = width - left - right, height - top - bottom
    base = top + plot_h
    slot = min(plot_w / len(bars), 210 if labels else 84)
    x0 = left + (plot_w - slot * len(bars)) / 2
    bar_w = min(66.0, slot * 0.6)
    narrow = slot < 56
    y_of = lambda v: base - plot_h * v / 100  # noqa: E731

    defs = "".join(stripes(b["color"])[0] for b in bars if b["flag"] and b["value"] is not None)
    out = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img"><defs>{defs}</defs>']
    for v in (25, 75, 100):
        out.append(f'<line x1="{left}" y1="{y_of(v):.1f}" x2="{width - right}" y2="{y_of(v):.1f}" stroke="#eef2f7"/>')
    for v in (0, 50, 100):
        out.append(f'<text x="{left - 8}" y="{y_of(v) + 4:.1f}" text-anchor="end" class="tick">{v}</text>')
    out.append(f'<line x1="{left}" y1="{y_of(50):.1f}" x2="{width - right}" y2="{y_of(50):.1f}" stroke="#94a3b8" stroke-dasharray="4 4"/>')

    ran = {b["model"]: b["value"] for b in bars if b["value"] is not None}
    lead = leaders(ran, tie) if tie is not None and len(ran) > 1 else []
    for i, b in enumerate(bars):
        cx = x0 + slot * i + slot / 2
        x = cx - bar_w / 2
        tip = escape(f"{full_name(b['model'])}: {b['text'] if b['value'] is not None else 'not run'}")
        out.append(f"<g><title>{tip}</title>")
        if b["value"] is None:
            out.append(f'<rect x="{x:.1f}" y="{base - 16}" width="{bar_w:.1f}" height="16" rx="4" fill="none" '
                       f'stroke="{GHOST}" stroke-dasharray="3 3"/>')
            if not narrow:
                out.append(f'<text x="{cx:.1f}" y="{base - 24}" text-anchor="middle" class="note">not run</text>')
        else:
            y = y_of(b["value"]) if b["value"] > 0 else base - 2
            fill = stripes(b["color"])[1] if b["flag"] else b["color"]
            cls = "val" + (" lead" if b["model"] in lead or len(bars) == 1 else "") + (" sm" if narrow else "")
            out.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{base - y:.1f}" rx="5" fill="{fill}"/>'
                f'<text x="{cx:.1f}" y="{y - 8:.1f}" text-anchor="middle" class="{cls}">'
                f'{escape(b["text"])}{"*" if b["flag"] else ""}</text>'
            )
        if labels:
            lines = split_id(b["name"], max(8, int(slot / 8.5)))
            for k, t in enumerate(lines):
                out.append(f'<text x="{cx:.1f}" y="{base + 20 + 18 * k}" text-anchor="middle" class="name">{escape(t)}</text>')
            for k, t in enumerate(b["sub"].split(" · ") if b["sub"] else []):
                out.append(f'<text x="{cx:.1f}" y="{base + 20 + 18 * len(lines) + 16 * k}" text-anchor="middle" '
                           f'class="note">{escape(t)}</text>')
        out.append("</g>")
    out.append(f'<line x1="{left}" y1="{base}" x2="{width - right}" y2="{base}" stroke="{GHOST}"/></svg>')
    return "".join(out)


def wrap(text: str, limit: int = 56) -> list[str]:
    if len(text) <= limit:
        return [text]
    cut = text.rfind(" ", 0, limit)
    cut = cut if cut > 0 else limit
    return [text[:cut], text[cut:].strip()]


def hchart(rows: list[dict], color: str, width: int) -> str:
    """Horizontal bar chart for a single model. Each row: label, note, value (0-100 or None), text, strong, flag."""
    label_w, right, top = 450, 70, 30
    plot_w = width - label_w - right
    x_of = lambda v: label_w + plot_w * v / 100  # noqa: E731
    defs = stripes(color)[0] if any(r["flag"] for r in rows) else ""
    body, y = [], top
    for i, r in enumerate(rows):
        lines = wrap(r["label"])
        h = 42 if len(lines) == 1 else 58
        cy = y + h / 2
        cls = "name strong" if r["strong"] else "name"
        first_y = cy + 5 - 9 * (len(lines) - 1)
        spans = "".join(f'<tspan x="0" y="{first_y + 18 * k:.1f}">{escape(t)}</tspan>' for k, t in enumerate(lines))
        note = f'<tspan class="note" dx="8">{escape(r["note"])}</tspan>' if r["note"] else ""
        body.append(f'<text class="{cls}">{spans}{note}</text>')
        if r["value"] is None:
            body.append(f'<rect x="{label_w}" y="{cy - 12:.1f}" width="60" height="24" rx="5" fill="none" '
                        f'stroke="{GHOST}" stroke-dasharray="3 3"/>'
                        f'<text x="{label_w + 70}" y="{cy + 5:.1f}" class="note">not run</text>')
        else:
            w = max(2.0, plot_w * r["value"] / 100)
            fill = stripes(color)[1] if r["flag"] else color
            body.append(
                f'<rect x="{label_w}" y="{cy - 12:.1f}" width="{w:.1f}" height="24" rx="5" fill="{fill}"/>'
                f'<text x="{label_w + w + 10:.1f}" y="{cy + 5:.1f}" class="val lead">{escape(r["text"])}{"*" if r["flag"] else ""}</text>'
            )
        y += h
        if i == 0:
            body.append(f'<line x1="0" y1="{y + 7}" x2="{width - right}" y2="{y + 7}" stroke="#eef2f7"/>')
            y += 14
    height = y + 8
    grid = []
    for v in (0, 50, 100):
        grid.append(f'<text x="{x_of(v):.1f}" y="{top - 12}" text-anchor="middle" class="tick">{v}</text>')
    grid.append(f'<line x1="{x_of(100):.1f}" y1="{top - 4}" x2="{x_of(100):.1f}" y2="{height - 8}" stroke="#eef2f7"/>')
    grid.append(f'<line x1="{x_of(50):.1f}" y1="{top - 4}" x2="{x_of(50):.1f}" y2="{height - 8}" stroke="#94a3b8" stroke-dasharray="4 4"/>')
    grid.append(f'<line x1="{label_w}" y1="{top - 4}" x2="{label_w}" y2="{height - 8}" stroke="{GHOST}"/>')
    return (f'<svg class="chart" viewBox="0 0 {width} {height}" role="img"><defs>{defs}</defs>'
            + "".join(grid) + "".join(body) + "</svg>")


def heat(score: float) -> str:
    return f"hsl({round(score * 130)}, 65%, 90%)"


def join_names(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def build_html(summary: dict, tie_eps: float) -> str:
    """`tie_eps` is the report's tie threshold on the 0-1 score scale."""
    models = summary["models"]
    total = summary["total_tasks"]
    patterns = summary["patterns"]
    overall = summary["overall"]
    colors = {m: PALETTE[i % len(PALETTE)] for i, m in enumerate(models)}
    names = display_names(models)
    tie = tie_eps * 100
    counts = {p["tasks_in_pattern"] for p in patterns.values()}
    short = [m for m in models if overall[m]["attempted"] < total]
    errored = [m for m in models if overall[m]["errors"]]
    flagged = set(short) | set(errored)

    notes = [f"{names[m][0]} ran {overall[m]['attempted']} of {total} tasks; skipped tasks count as 0" for m in short]
    notes += [f"{names[m][0]} hit errors on {overall[m]['errors']} task{'s' if overall[m]['errors'] != 1 else ''} (scored 0)"
              for m in errored]
    footnote = ""
    if notes:
        tail = " Overall averages are therefore not like-for-like." if short else ""
        footnote = f'<p class="foot">* {escape("; ".join(notes))}.{tail}</p>'
    hint = '<p class="foot">Score 0–100 per task, averaged · higher is better · dashed line = pass (50).</p>'

    if len(models) == 1:
        m = models[0]
        rows = [{"label": "All tasks", "note": "", "value": overall[m]["mean"] * 100,
                 "text": f"{overall[m]['mean'] * 100:.0f}", "strong": True, "flag": m in flagged}]
        for p in patterns.values():
            n = p["tasks_in_pattern"]
            rows.append({"label": p["name"], "note": f"{n} tasks" if len(counts) > 1 else "",
                         "value": p["means"][m] * 100 if p["attempted"][m] else None,
                         "text": f"{p['means'][m] * 100:.0f}", "strong": False, "flag": 0 < p["attempted"][m] < n})
        name, sub = names[m]
        headline = ""
        body = (
            f'<section><div class="card hero"><div class="card-title">{escape(name)} '
            f'<span class="sub">{escape(sub)} · passed {overall[m]["accepted"]} of {total} tasks</span></div>'
            f'{hchart(rows, colors[m], CONTENT_W - 50)}{footnote}{hint}</div></section>'
        )
    else:
        hero_bars = [{"model": m, "color": colors[m], "value": overall[m]["mean"] * 100,
                      "text": f"{overall[m]['mean'] * 100:.0f}", "flag": m in flagged, "name": names[m][0],
                      "sub": " · ".join(x for x in (names[m][1], f"{overall[m]['accepted']}/{total} passed") if x)}
                     for m in models]
        hero = vchart(hero_bars, None if short else tie, CONTENT_W - 50, 340, labels=True)

        cols = min(len(patterns), 3 if len(models) >= 4 else 4)
        if len(patterns) in (5, 6, 9):
            cols = 3
        card_w = int((CONTENT_W - 16 * (cols - 1)) / cols - 42)
        cards, wins, ties, missing_kinds, missing_models = [], {}, 0, 0, set()
        for p in patterns.values():
            n = p["tasks_in_pattern"]
            complete = all(p["attempted"][m] == n for m in models)
            bars = [{"model": m, "color": colors[m], "value": p["means"][m] * 100 if p["attempted"][m] else None,
                     "text": f"{p['means'][m] * 100:.0f}", "flag": 0 < p["attempted"][m] < n,
                     "name": names[m][0], "sub": ""} for m in models]
            chip = ""
            if complete:
                top = leaders({m: p["means"][m] * 100 for m in models}, tie)
                if len(top) > 1:
                    ties += 1
                    chip = '<span class="chip">tie</span>'
                else:
                    wins[top[0]] = wins.get(top[0], 0) + 1
            else:
                missing_kinds += 1
                missing_models.update(m for m in models if p["attempted"][m] < n)
            foot = [f"{n} tasks"] if len(counts) > 1 else []
            foot += [f"{names[m][0]} ran {p['attempted'][m]}/{n}" for m in models if 0 < p["attempted"][m] < n]
            foot_html = f'<div class="card-foot">{escape(" · ".join(foot))}</div>'
            cards.append(
                f'<div class="card"><div class="card-title" title="{escape(p["description"])}">{escape(p["name"])}{chip}</div>'
                f'{vchart(bars, tie if complete else None, card_w, 190, labels=False)}{foot_html}</div>'
            )

        ranked = sorted(wins.items(), key=lambda x: -x[1])
        parts = [f"{names[m][0]} leads in {k} kind{'s' if k != 1 else ''} of work" if i == 0 else f"{names[m][0]} in {k}"
                 for i, (m, k) in enumerate(ranked)]
        line = ", ".join(parts)
        if ties:
            line += f"{'; ' if line else ''}{ties} {'is a tie' if ties == 1 else 'are ties'}"
        line = line + "." if line else ""
        if missing_kinds:
            who = join_names(sorted(names[m][0] for m in missing_models))
            line += (f" {missing_kinds} kind{'s' if missing_kinds != 1 else ''} not compared: {who} "
                     f"did not run all of those tasks.")
        if not short:
            best = leaders({m: overall[m]["mean"] * 100 for m in models}, tie)
            top = (f"Highest average: {names[best[0]][0]} ({overall[best[0]]['mean'] * 100:.0f})." if len(best) == 1
                   else f"Overall: {join_names([names[m][0] for m in best])} are tied.")
            line = f"{top} {line}"
        headline = f'<p class="headline">{escape(line.strip())}</p>' if line else ""

        legend = "".join(f'<span class="key"><i style="background:{colors[m]}"></i>{escape(names[m][0])}</span>' for m in models)
        each = ""
        if len(counts) == 1:
            k = next(iter(counts))
            each = f" · {k} task{'s' if k != 1 else ''} each"
        body = (
            f'<section><div class="card hero"><div class="card-title">Average score</div>{hero}{footnote}{hint}</div></section>'
            f'<section><h2>By kind of work</h2><p class="hint">Average score per kind of work{each}.</p>'
            f'<div class="legend">{legend}</div>'
            f'<div class="grid" style="grid-template-columns:repeat({cols},1fr)">{"".join(cards)}</div></section>'
        )

    excluded = summary.get("excluded_patterns") or []
    not_measured = ""
    if excluded:
        items = "".join(f"<li><b>{escape(e['name'])}</b> — {escape(e['reason'])}</li>" for e in excluded)
        not_measured = f'<section><h2>Not measured</h2><ul class="muted">{items}</ul></section>'

    failing = {}
    for t in summary["trials"]:
        failing[(t["pattern"], t["task"], t["model"])] = [
            i["id"] for i in t["checks"] + t["rubric"] if float(i.get("passed", 0)) < 0.999
        ]
    rows_html, current = [], None
    for row in summary["task_matrix"]:
        if row["pattern"] != current:
            current = row["pattern"]
            rows_html.append(f'<tr class="group"><td colspan="{len(models) + 1}">{escape(row["pattern_name"])}</td></tr>')
        cells = []
        for m in models:
            if row["raw_scores"].get(m) is not None:
                s = row["scores"][m]
                bad = failing.get((row["pattern"], row["task"], m)) or []
                tip = "missed: " + ", ".join(bad) if bad else "all checks passed"
                cells.append(f'<td class="num" style="background:{heat(s)}" title="{escape(tip)}">{s * 100:.0f}</td>')
            elif row["errors"].get(m):
                cells.append(f'<td class="num err" title="{escape(row["errors"][m])}">error</td>')
            else:
                cells.append('<td class="num na">—</td>')
        rows_html.append(f'<tr><td>{escape(row["title"])}</td>{"".join(cells)}</tr>')
    head = "".join(f'<th class="num" title="{escape(full_name(m))}">{escape(names[m][0])}</th>' for m in models)

    meta = [f"{total} tasks", f"{len(patterns)} kinds of work", f"{len(models)} model{'s' if len(models) != 1 else ''}"]
    if excluded:
        meta.append(f"{len(excluded)} kind{'s' if len(excluded) != 1 else ''} not measured")
    meta.append(date.today().isoformat())

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Your agent benchmark</title>
<style>
* {{ box-sizing:border-box; }}
body {{ margin:0; background:#f8fafc; color:{INK}; font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif; }}
main {{ max-width:1120px; margin:0 auto; padding:56px 24px 72px; }}
h1 {{ font-size:34px; letter-spacing:-.02em; margin:0 0 10px; }}
h2 {{ font-size:20px; margin:0 0 4px; letter-spacing:-.01em; }}
.lead {{ font-size:17px; color:#334155; max-width:760px; margin:0; }}
.meta {{ color:{MUTE}; font-size:13px; margin:12px 0 0; }}
.meta a {{ color:#475569; text-decoration:none; border-bottom:1px solid #cbd5e1; }}
.meta a:hover {{ color:{INK}; border-bottom-color:{INK}; }}
.headline {{ font-size:15px; font-weight:600; margin:14px 0 0; max-width:820px; }}
section {{ margin-top:40px; }}
.hint {{ color:{MUTE}; margin:10px 0 16px; font-size:13.5px; }}
.legend {{ display:flex; flex-wrap:wrap; gap:18px; margin:0 0 14px; font-size:14px; }}
.key i {{ display:inline-block; width:11px; height:11px; border-radius:3px; margin-right:7px; vertical-align:-1px; }}
.grid {{ display:grid; gap:16px; }}
.card {{ background:#fff; border:1px solid #e2e8f0; border-radius:14px; padding:18px 20px 14px; display:flex; flex-direction:column; }}
.grid .card .chart {{ margin-top:auto; }}
.hero {{ padding:22px 24px 16px; }}
.card-title {{ font-weight:650; font-size:15.5px; }}
.hero .card-title {{ font-size:17px; }}
.sub {{ color:{MUTE}; font-weight:400; font-size:14px; margin-left:6px; }}
.chip {{ margin-left:8px; font-size:11.5px; font-weight:500; color:{MUTE}; background:#f1f5f9; border-radius:999px; padding:2px 8px; vertical-align:2px; }}
.card-foot {{ color:{MUTE}; font-size:12px; min-height:18px; }}
.foot {{ color:{MUTE}; font-size:12.5px; margin:4px 0 0; }}
.chart {{ width:100%; height:auto; display:block; margin:8px 0 4px; }}
.chart .val {{ font-size:15px; font-weight:500; fill:{MUTE}; }}
.chart .val.lead {{ font-weight:650; fill:{INK}; }}
.chart .val.sm {{ font-size:13px; }}
.chart .tick {{ font-size:12px; fill:#94a3b8; }}
.chart .name {{ font-size:15px; fill:{INK}; }}
.chart .name.strong {{ font-weight:650; }}
.chart .note {{ font-size:12.5px; fill:#94a3b8; font-weight:400; }}
.how {{ display:grid; grid-template-columns:1fr 1fr; gap:32px; font-size:13px; color:{MUTE}; max-width:860px; }}
.how b {{ display:block; color:{INK}; margin-bottom:2px; font-size:13.5px; }}
details {{ background:#fff; border:1px solid #e2e8f0; border-radius:14px; padding:14px 18px; }}
summary {{ cursor:pointer; font-weight:600; }}
table {{ width:100%; border-collapse:collapse; margin-top:14px; font-size:13.5px; }}
th, td {{ padding:7px 10px; border-bottom:1px solid #e2e8f0; text-align:left; }}
th {{ color:{MUTE}; font-weight:600; }}
.num {{ text-align:center; width:130px; font-variant-numeric:tabular-nums; }}
td.num {{ border-radius:6px; border:3px solid #fff; }}
tr.group td {{ font-weight:650; padding-top:18px; }}
.err {{ color:#b91c1c; }} .na {{ color:{MUTE}; }}
.muted {{ color:{MUTE}; font-size:14px; padding-left:18px; }}
@media (max-width:760px) {{ .how, .grid {{ grid-template-columns:1fr !important; }} }}
</style></head><body><main>
<h1>Your agent benchmark</h1>
<p class="lead">How well do AI agents handle the work you actually give them? Each task recreates a kind of job from
your coding-agent history, focusing on where agents struggled, and is scored automatically in a sandbox.</p>
<p class="meta">{escape(" · ".join(meta))} · Built with <a href="{REPO_URL}" target="_blank" rel="noopener noreferrer">{REPO_LABEL}</a></p>
{headline}
{body}
{not_measured}
<section><div class="how">
<div><b>Built from your history</b>Tasks copy the shape and pitfalls of your past jobs, using made-up code and data instead of your files.</div>
<div><b>How it's scored</b>A fresh container tests what the agent changed, and an LLM judge grades written answers against a key. The score is the weighted share of checks met; missing a core requirement keeps a task below 50.</div>
</div></section>
<section><details><summary>All {total} tasks</summary>
<table><thead><tr><th>Task</th>{head}</tr></thead><tbody>{"".join(rows_html)}</tbody></table>
<p class="hint">Hover a score to see which checks were missed.</p></details></section>
</main></body></html>
"""
