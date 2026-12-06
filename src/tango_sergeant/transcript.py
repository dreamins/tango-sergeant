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


def transcript(
    timeline: dict, persona: str, level: str | dict, role: str = "leader", layer: str = "steps"
) -> list[str]:
    beats, phrases = timeline["grid"]["beats"], timeline["grid"]["phrases"]
    half = timeline["drill"]["half_time"]
    cues = mix.plan(timeline, persona, level, role=role, layer=layer)
    calls = {c.tag: c for c in cues if c.kind == "call"}
    ticked = {round(at, 4): pan for at, pan in mix.ticks(timeline, level, role)}

    def tick(at: float) -> str:
        pan = ticked.get(round(at, 4))
        if pan is None:
            return "     "
        return "tick" + ("L" if pan < 0 else "R" if pan > 0 else " ")

    rows: list[tuple[float, int, str]] = [
        (
            c.start,
            0,
            f"VOICE  {c.text!r}  ({c.duration:.2f} s, {c.kind}"
            + (f", {c.mode}" if c.mode else "")
            + (", left" if c.pan < 0 else ", right" if c.pan > 0 else "")
            + ")",
        )
        for c in cues
    ]
    for e in timeline["events"]:
        if e["type"] == "step":
            beat = "S" if e["counts"] >= 2 else "Q"
            what = f"[figure: {e['figure']}]" if e["figure"] else "[wait]"
            c = calls.get(f"step:{e.get('rep', 0)}/{e.get('index', e['key'])}")
            if c is None:
                called = "  (no call)"
            elif abs(c.start - e["time"]) < 1e-6:
                called = "  (on the count)"
            else:
                called = f"  (ends {e['time'] - c.end:.2f} s early)"
            rows.append(
                (
                    e["time"],
                    1,
                    f"STEP   {e['cue'][role]:<10} {e[role]:<32} {beat} {tick(e['time'])} "
                    f"{what}{called}",
                )
            )
        elif e["type"] == "count" and tick(e["at"]).strip():
            rows.append((e["at"], 2, "TICK   (count-in)"))
        elif e["type"] == "free":
            rows.append((e["from"], 1, f"FREE   until {e['until']:.1f} s"))
    rows.sort()
    out = [
        f"# {timeline['drill']['sequence']} on {timeline['track'].get('title', '')} "
        f"({timeline['grid']['tempo']:.0f} counts/min{', half time' if half else ''}), "
        f"persona {persona}, level {level}, role {role}"
        + (", torso layer" if layer == "torso" else ""),
        "# time    count  what",
    ]
    levels = level.values() if isinstance(level, dict) else [level]
    outline = timeline.get("outline_torso") if layer == "torso" else None
    outline = outline or timeline.get("outline")
    if outline and any(lv != "L3" for lv in levels):
        out.insert(1, f"# before the music: VOICE {outline!r}")
    for t, _, text in rows:
        out.append(f"{t // 60:02.0f}:{t % 60:05.2f} {_count_label(beats, phrases, t)}    {text}")
    return out
