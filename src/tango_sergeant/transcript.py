"""A readable account of a built drill: what the voice says and what the screen shows, on which
count. For reviewing a build without the phone, and for usability reviews."""

from __future__ import annotations

import bisect

from . import mix


def _count_label(beats: list[float], phrases: list[float], t: float) -> str:
    b = bisect.bisect_right(beats, t + 1e-6) - 1
    p = bisect.bisect_right(phrases, t + 1e-6) - 1
    if b < 0 or p < 0:
        return "  -"
    start = bisect.bisect_right(beats, phrases[p] + 1e-6) - 1
    return f"{(b - start) % 8 + 1:3d}"


def transcript(timeline: dict, persona: str, level: str | dict, role: str = "leader") -> list[str]:
    beats, phrases = timeline["grid"]["beats"], timeline["grid"]["phrases"]
    half = timeline["drill"]["half_time"]
    cues = mix.plan(timeline, persona, level, role=role)
    call_ends = {round(c.end, 3) for c in cues if c.kind == "call"}
    call_starts = {round(c.start, 3) for c in cues if c.kind == "call"}
    rows: list[tuple[float, int, str]] = [
        (c.start, 0, f"VOICE  {c.text!r}  ({c.duration:.2f} s, {c.kind})") for c in cues
    ]
    for e in timeline["events"]:
        if e["type"] == "step":
            beat = "S" if e["counts"] >= 2 else "Q"
            what = f"[figure: {e['figure']}]" if e["figure"] else "[wait]"
            chant = e["mode"] == "chant"
            hit = (
                round(e["call_start"], 3) in call_starts
                if chant
                else round(e["call_end"], 3) in call_ends
            )
            called = ("  (on the count)" if chant else "") if hit else "  (no call)"
            rows.append(
                (e["time"], 1, f"STEP   {e['cue'][role]:<10} {e[role]:<32} {beat}  {what}{called}")
            )
        elif e["type"] == "free":
            rows.append((e["from"], 1, f"FREE   until {e['until']:.1f} s"))
    rows.sort()
    out = [
        f"# {timeline['drill']['sequence']} on {timeline['track'].get('title', '')} "
        f"({timeline['grid']['tempo']:.0f} counts/min{', half time' if half else ''}), "
        f"persona {persona}, level {level}, role {role}",
        "# time    count  what",
    ]
    for t, _, text in rows:
        out.append(f"{t // 60:02.0f}:{t % 60:05.2f} {_count_label(beats, phrases, t)}    {text}")
    return out
