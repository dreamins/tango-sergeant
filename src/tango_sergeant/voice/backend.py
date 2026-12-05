"""Text-to-speech backends. Kokoro (local ONNX, CPU) is the default."""

from __future__ import annotations

from typing import Protocol

import numpy as np

from . import models


class Backend(Protocol):
    name: str

    def synth(self, text: str, voice: str, speed: float, lang: str) -> tuple[np.ndarray, int]: ...

    def voices(self) -> list[str]: ...


class KokoroBackend:
    """Kokoro-82M through kokoro-onnx. The model loads on first use (~1 s)."""

    def __init__(self, model: str = "kokoro-int8") -> None:
        self.name = model
        self._model_key = model
        self._engine = None

    def _load(self):
        if self._engine is None:
            try:
                from kokoro_onnx import Kokoro
            except ImportError as exc:
                raise RuntimeError("Voice needs the voice extra: uv sync --extra voice") from exc
            self._engine = Kokoro(
                str(models.ensure(self._model_key)), str(models.ensure("kokoro-voices"))
            )
        return self._engine

    def synth(self, text: str, voice: str, speed: float, lang: str) -> tuple[np.ndarray, int]:
        samples, sr = self._load().create(text, voice=voice, speed=speed, lang=lang)
        return np.asarray(samples, dtype=np.float32), int(sr)

    def voices(self) -> list[str]:
        return sorted(self._load().get_voices())
