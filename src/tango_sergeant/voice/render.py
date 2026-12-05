"""Render voice clips with a content-addressed cache and an index for the app.

A clip's key is a hash of everything that affects its sound (text, voice,
language, prosody, backend). Clips are stored as Ogg Opus at
``out/voice/<persona>/<key>.opus``; ``out/voice/clips.json`` maps keys to
file, text, kind and the exact audible duration used for call timing.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from .backend import Backend
from .dsp import process
from .personas import Persona

CACHE_VERSION = 1


def voice_dir() -> Path:
    return Path(os.environ.get("TANGO_OUT", "out")) / "voice"


@dataclass(frozen=True)
class Clip:
    key: str
    persona: str
    kind: str
    text: str
    file: str  # relative to the voice directory, forward slashes
    duration: float  # seconds of audible sound after trimming


def clip_key(text: str, persona: Persona, kind: str, backend: str) -> str:
    material = {
        "v": CACHE_VERSION,
        "text": text,
        "voice": persona.voice,
        "lang": persona.lang,
        "prosody": persona.for_kind(kind).to_dict(),
        "backend": backend,
    }
    blob = json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


class ClipStore:
    def __init__(self, backend: Backend, root: Path | None = None) -> None:
        self.backend = backend
        self.root = root or voice_dir()
        self.index_path = self.root / "clips.json"
        self.index: dict[str, dict] = (
            json.loads(self.index_path.read_text(encoding="utf-8"))
            if self.index_path.exists()
            else {}
        )

    def get(self, text: str, persona: Persona, kind: str) -> tuple[Clip, bool]:
        """The clip for ``text``, rendering it if not cached. Returns (clip, rendered_now)."""
        key = clip_key(text, persona, kind, self.backend.name)
        cached = self.index.get(key)
        if cached and (self.root / cached["file"]).exists():
            return Clip(**cached), False
        prosody = persona.for_kind(kind)
        raw, sr = self.backend.synth(text, persona.voice, prosody.speed, persona.lang)
        audio = process(raw, sr, prosody)
        rel = f"{persona.id}/{key}.opus"
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(target), audio, sr, format="OGG", subtype="OPUS")
        clip = Clip(key, persona.id, kind, text, rel, round(len(audio) / sr, 4))
        self.index[key] = asdict(clip)
        return clip, True

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        ordered = dict(sorted(self.index.items(), key=lambda kv: (kv[1]["persona"], kv[1]["text"])))
        self.index_path.write_text(
            json.dumps(ordered, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def decode(self, clip: Clip) -> tuple[np.ndarray, int]:
        audio, sr = sf.read(str(self.root / clip.file), dtype="float32")
        return audio, sr
