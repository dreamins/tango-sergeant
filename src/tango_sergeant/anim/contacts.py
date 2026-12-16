"""The bake's SOLVER 17.2 measures across clips: how far each embracing limb and the joined hands
go into the partner, read from each clip's anim file (``contacts``), as one table."""

from __future__ import annotations

import json
from pathlib import Path

# 17.6, step 2: the limits the solved arms must meet in every clip (cm, share, counts).
LIMITS = {"arm": 0.5, "hand": 0.5, "grip": 0.3, "tip_off": 3.0}
HEAD = (
    "| clip | her arm | her hand | her palm on | his arm | his hand | his palm on | grip | "
    "her arm under | fails | lift jumps | untrusted |"
)


def read(anim: Path, name: str, tag: str | None = None) -> dict | None:
    """A clip's contact table, or None (not baked, or baked before 17.2)."""
    path = anim / f"{name}{'-' + tag if tag else ''}.anim.json"
    if not path.exists():
        return None
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    return doc.get("contacts") or None


def row(name: str, t: dict) -> str:
    def limb(who: str) -> list[str]:
        x = t[who]
        return [
            f"{x['arm']:.1f} @ {x['arm_at']:.2f}",
            f"{x['hand']:.1f} @ {x['hand_at']:.2f}",
            f"{x['palm_on']} % (off {x['off_longest']:.2f} c, {x['off_most']:.1f} cm)",
        ]

    cells = [name, *limb("her"), *limb("his"), f"{t['grip']:.1f}", f"{t['under']:.2f} c"]
    cells += [str(t.get(key, "-")) for key in ("clear_fail", "lift_jumps", "untrusted")]
    return "| " + " | ".join(cells) + " |"


def table(anim: Path, names: list[str], tag: str | None = None) -> list[str]:
    """Markdown lines: one row per clip (cm deepest @ count; counts c)."""
    lines = [HEAD, HEAD_RULE]
    missing = []
    readers: dict[str, list[str]] = {}
    for name in names:
        t = read(anim, name, tag)
        if t is None:
            missing.append(name)
            continue
        lines.append(row(name, t))
        readers.setdefault(t.get("her", {}).get("reader", "the probe"), []).append(name)
    if missing:
        lines.append(f"not measured: {', '.join(missing)}")
    # SOLVER 20.13, item 15: the palm and the fingertip are read on the partner's posed mesh by
    # the bake; read from the anim files alone, they are taken as the bake wrote them.
    for reader, clips in readers.items():
        lines.append(
            f"palm on and fingertip off as the bake read them, on {reader}: {', '.join(clips)}"
        )
    return lines


HEAD_RULE = "|" + "---|" * (HEAD.count("|") - 1)
