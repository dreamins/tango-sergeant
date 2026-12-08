"""Figure data for the app (Glossary, Learn mode, quiz, WHAT?): ``out/figures.json``.

Includes every figure's name, explanation, calls, reference clips and both
roles' footwork per step, and, when a voice store is given, the spoken
explanation clips (SPEC section 7: Ana is the default voice for L0).
"""

from __future__ import annotations

import json
from pathlib import Path

from .choreo import Library
from .choreo.model import SYSTEM_LINES
from .choreo.sheet import describe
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
                }
                for s in fig.steps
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
