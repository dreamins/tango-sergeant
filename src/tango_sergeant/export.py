"""Figure data for the app (Glossary, Learn mode, quiz, WHAT?): ``out/figures.json``.

Includes every figure's name, explanation, calls, reference clips and both
roles' footwork per step, and, when a voice store is given, the spoken
explanation clips (SPEC section 7: Ana is the default voice for L0).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .choreo import ExpandedStep, Library, expand_sequence, pad_to_phrase
from .choreo.model import SYSTEM_LINES, FigureRef, HoldItem, Sequence
from .choreo.sheet import describe
from .compile import role_texts
from .grid import PHRASE_LEN
from .paths import out_dir

FIGURES = "figures.json"
MODEL = "couple.glb"
EXPLAIN_ORDER = (
    "meaning",  # what the name means (SPEC 7)
    "what",
    "leader_does",
    "follower_does",
    "how_to_lead",
    "how_to_follow",
    "common_mistakes",
    "how_to_remember_direction",
)


def figure_data(lib: Library, out: Path | None = None) -> dict:
    anim = (out or out_dir()) / "anim"
    figures = {}
    for fid, fig in lib.figures.items():
        if fig.hidden:  # not shown until it is settled (choreo.validate: no sequence uses it)
            continue
        figures[fid] = {
            "id": fid,
            "name": fig.name,
            "aliases": fig.aliases,
            "verified": fig.verified,
            "system": fig.system,
            "system_line": SYSTEM_LINES[fig.system],  # under the name (SPEC section 5)
            "lead_in": fig.lead_in,  # its clip begins with this figure (SOLVER 16)
            "counts": fig.counts,
            "explain": fig.explain.model_dump(),
            "calls": {
                "l1": fig.calls.l1,
                "l2": fig.calls.l2 or fig.name.upper(),
                "tip": fig.calls.tip.model_dump(),
            },
            "clips": [c.model_dump() for c in fig.clips],
            "steps": [
                {
                    "count": s.count,
                    "counts": s.counts,
                    "cue": s.cue.short,
                    "text": s.cue.long or s.cue.short,
                    "lead": s.lead.model_dump(),
                    "feel": s.feel.model_dump(),
                    "leader": describe(s.leader),
                    "follower": describe(s.follower),
                    "verified": s.verified,
                    "note": s.note,
                    # Each role's L1 line, as the voice says it ("Left, rock"): shown on the
                    # sequence card and in a copied note (SPEC 11).
                    "l1": _l1_lines(lib, fid, i),
                }
                for i, s in enumerate(fig.steps)
            ],
            "explain_clips": {},
        }
        # The 3D couple (tango anim render): the motion the app plays live, and the rendered
        # preview, shown where the live view cannot run.
        figures[fid].update(_anim_files(anim, fid))
    sequences = {
        sid: {
            "id": sid,
            "name": seq.name or sid,
            "figures": sorted(
                {item.figure for item in seq.items if hasattr(item, "figure")},
                key=list(lib.figures).index,
            ),
            **sequence_card(seq, lib),
        }
        for sid, seq in lib.sequences.items()
    }
    for sid in sequences:
        sequences[sid].update(_anim_files(anim, sid))
        # A drill's header names the system when all its figures are parallel (SPEC section 5).
        systems = {lib.figures[f].system for f in sequences[sid]["figures"]}
        if systems and "cross" not in systems:
            sequences[sid]["system_line"] = SYSTEM_LINES["parallel"]
    data = {"version": 1, "figures": figures, "sequences": sequences}
    if (anim / MODEL).exists():
        data["model"] = f"anim/{MODEL}"  # tango anim model
    return data


def _l1_lines(lib: Library, fid: str, i: int) -> dict[str, str]:
    """Step ``i`` of figure ``fid`` as each role's voice says it at L1 (compile.role_texts)."""
    s = ExpandedStep(index=i, start=0, step=lib.figures[fid].steps[i], figure=fid, step_in_figure=i)
    return {r: role_texts(s, lib, r)[0] for r in ("leader", "follower")}


def sequence_card(seq: Sequence, lib: Library) -> dict:
    """What the sequence card shows besides the motion (SPEC 11, "The sequence card"): its items
    in order, each with how many steps it is in the expanded sequence (so the app can tell which
    item a step of the bake belongs to), the owner's lines and how each item was read, its length,
    and whether it and every figure in it are checked by a teacher."""
    items = []
    for item in seq.items:
        if isinstance(item, FigureRef):
            fig = lib.figures[item.figure]
            entry = {"figure": item.figure, "reps": item.reps, "steps": item.reps * len(fig.steps)}
        elif isinstance(item, HoldItem):
            entry = {"hold": item.hold, "steps": item.hold}
        else:
            entry = {"own_steps": len(item.steps), "steps": len(item.steps)}
        items.append({**entry, "note": item.note})
    steps = expand_sequence(seq, lib.figures)
    counts = steps[-1].end if steps else 0
    padded = pad_to_phrase(steps)
    used = {i["figure"] for i in items if "figure" in i}
    return {
        "items": items,
        "notes": list(seq.notes),
        "verified": seq.verified and all(lib.figures[f].verified for f in used),
        "counts": counts,
        "phrases": (padded[-1].end if padded else 0) // PHRASE_LEN,
        "fingerprint": sequence_fingerprint(padded),
    }


def sequence_fingerprint(steps: list[ExpandedStep]) -> str:
    """What a drill made from the sequence depends on: its steps, feet and counts. A drill pack
    records it per build, and the app refuses a build whose sequence here differs (SPEC 11,
    "Drill packs"): its music and calls would not match the couple's steps."""
    rows = [
        [s.figure, s.step_in_figure, s.counts, describe(s.step.leader), describe(s.step.follower)]
        for s in steps
    ]
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()[:16]


def _anim_files(anim: Path, name: str) -> dict[str, str]:
    files = {}
    if (anim / f"{name}.anim.json").exists() and (anim / f"{name}.steps.json").exists():
        files["anim"] = f"anim/{name}.anim.json"
        files["anim_steps"] = f"anim/{name}.steps.json"
    if (anim / f"{name}.mp4").exists():
        files["video"] = f"anim/{name}.mp4"
    return files


def add_explain_clips(data: dict, store, persona) -> int:
    """Render each explanation paragraph with ``persona``; returns how many were rendered now."""
    fresh = 0
    for fig in data["figures"].values():
        for field in EXPLAIN_ORDER:
            text = fig["explain"].get(field, "").strip()
            if not text:
                continue
            clip, new = store.get(text, persona, "explain")
            fresh += new
            fig["explain_clips"][field] = {"file": clip.file, "duration": clip.duration}
        fig["explain_persona"] = persona.id
    store.save()
    return fresh


def write_figures(data: dict, out: Path | None = None) -> Path:
    out = out or out_dir()
    out.mkdir(parents=True, exist_ok=True)
    target = out / FIGURES
    target.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return target
