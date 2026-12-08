"""Printable footwork checklist (``tango footwork-sheet``).

One table per figure with both roles' footwork per step and a tick box, so the
owner can confirm or correct each step with the teacher. Unverified figures
come first; teaching texts and L1 call scripts are listed for review too.
"""

from __future__ import annotations

from datetime import date
from html import escape

from .load import Library
from .model import SYSTEM_LINES, Figure, RoleStep, Step

CSS = """
body { font: 11pt/1.35 system-ui, sans-serif; margin: 1.5cm; color: #111; }
h1 { font-size: 18pt; margin: 0 0 .2em; }
h2 { font-size: 13pt; margin: 1.4em 0 .3em; break-after: avoid; }
.meta { color: #555; margin-bottom: 1em; }
.badge { font-size: 8.5pt; padding: 1px 6px; border-radius: 3px; vertical-align: middle; }
.unverified { background: #fde7c7; color: #7a4300; }
.verified { background: #d6f0dc; color: #135c25; }
table { border-collapse: collapse; width: 100%; break-inside: avoid; }
th, td { border: 1px solid #bbb; padding: 3px 6px; text-align: left; vertical-align: top; }
th { background: #f2f2f2; font-weight: 600; }
td.tick { width: 1.6em; }
.note { color: #555; font-style: italic; }
.torso { color: #333; font-size: 9pt; }
.meaning { margin: -.6em 0 1em; }
dl { margin: .4em 0 0; } dt { font-weight: 600; } dd { margin: 0 0 .3em 1em; }
.fix { height: 1.6em; border-bottom: 1px solid #bbb; margin-top: .4em; }
@media print { body { margin: 1cm; } a { color: inherit; text-decoration: none; } }
"""


def describe(rs: RoleStep | None) -> str:
    if rs is None or rs.action == "hold":
        return "hold"
    parts = [rs.foot or "", rs.action]
    if rs.cross:
        parts.append(rs.cross)
    if rs.dir:
        parts.append(rs.dir)
    if rs.pivot:
        parts.append(f"pivot {rs.pivot.degrees:+g}°")
    if rs.turn:
        parts.append(f"turn {rs.turn:+g}°")
    if not rs.transfers:
        parts.append("(no weight)")
    if rs.partner_side != "inside":
        parts.append(rs.partner_side.replace("-", " "))
    if rs.lower:
        parts.append(f"lower {rs.lower:g} m")
    return " ".join(p for p in parts if p)


def _torso(step: Step) -> str:
    """The torso cues under a step, for the teacher to confirm with the footwork."""
    lines = [
        f'<div class="torso">{who}: <b>{escape(c.short)}</b> {escape(c.long)}</div>'
        for who, c in (("lead", step.lead), ("feel", step.feel))
        if c
    ]
    return "".join(lines)


def _row(i: int, step: Step, call: str) -> str:
    note = f'<div class="note">notes: {escape(step.note)}</div>' if step.note else ""
    return (
        f"<tr><td>{i}</td><td>{step.count}</td>"
        f"<td>{escape(describe(step.leader))}</td><td>{escape(describe(step.follower))}</td>"
        f"<td><b>{escape(step.cue.short)}</b> {escape(step.cue.long)}{_torso(step)}{note}</td>"
        f"<td>{escape(call)}</td><td class='tick'>☐</td></tr>"
    )


def _figure(fig: Figure) -> str:
    badge = (
        '<span class="badge verified">verified</span>'
        if fig.verified
        else '<span class="badge unverified">unverified</span>'
    )
    calls = fig.calls.l1 + [""] * (len(fig.steps) - len(fig.calls.l1))
    rows = "".join(_row(i, s, calls[i - 1]) for i, s in enumerate(fig.steps, start=1))
    start = f"start: leader on {fig.start.leader}, follower on {fig.start.follower}"
    explain = "".join(
        f"<dt>{escape(k.replace('_', ' '))}</dt><dd>{escape(v)}</dd>"
        for k, v in fig.explain.model_dump().items()
        if v.strip() and k != "meaning"  # the meaning goes under the heading
    )
    meaning = fig.explain.meaning.strip()
    aliases = f" · also called {escape(', '.join(fig.aliases))}" if fig.aliases else ""
    return (
        f"<h2>{escape(fig.name)} {badge}</h2>"
        f'<div class="system">{escape(SYSTEM_LINES[fig.system])}</div>'
        f'<div class="meta">{escape(fig.id)} · {fig.counts} counts · {escape(start)}{aliases}</div>'
        + (f'<p class="meaning">{escape(meaning)}</p>' if meaning else "")
        + "<table><tr><th>#</th><th>Count</th><th>Leader</th><th>Follower</th><th>Cue</th>"
        f"<th>L1 call</th><th>OK</th></tr>{rows}</table>"
        + (f"<dl>{explain}</dl>" if explain else "")
        + '<div class="fix">Corrections:</div>'
    )


def render_sheet(lib: Library, include_verified: bool = False) -> str:
    figures = sorted(lib.figures.values(), key=lambda f: (f.verified, f.name.lower()))
    if not include_verified:
        figures = [f for f in figures if not f.verified or any(not s.verified for s in f.steps)]
    body = "".join(_figure(f) for f in figures) or "<p>Nothing left to verify.</p>"
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>Footwork to verify</title><style>{CSS}</style></head><body>"
        "<h1>Footwork to verify</h1>"
        f'<div class="meta">{len(figures)} figures · printed {date.today().isoformat()} · '
        "tick each step that matches what the teacher teaches; write corrections below "
        "each table.</div>"
        f"{body}</body></html>"
    )
