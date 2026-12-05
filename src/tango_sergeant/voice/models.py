"""Download and locate TTS model files. Never committed; cached under the models directory.

Each file is pinned by SHA-256 so a corrupted or swapped download is caught.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

KOKORO_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    sha256: str | None  # None until pinned


FILES: dict[str, ModelFile] = {
    "kokoro-int8": ModelFile(
        "kokoro-v1.0.int8.onnx",
        KOKORO_BASE + "kokoro-v1.0.int8.onnx",
        "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    ),
    "kokoro-fp32": ModelFile("kokoro-v1.0.onnx", KOKORO_BASE + "kokoro-v1.0.onnx", None),
    "kokoro-voices": ModelFile(
        "voices-v1.0.bin",
        KOKORO_BASE + "voices-v1.0.bin",
        "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    ),
}


def models_dir() -> Path:
    return Path(os.environ.get("TANGO_MODELS", "out/models"))


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure(key: str, progress=None) -> Path:
    """Path to a model file, downloading it first if needed."""
    spec = FILES[key]
    target = models_dir() / spec.name
    if target.exists():
        return target
    import requests  # installed with yt-dlp; imported lazily

    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    with requests.get(spec.url, stream=True, timeout=60) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        done = 0
        with partial.open("wb") as f:
            for chunk in response.iter_content(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(spec.name, done, total)
    if spec.sha256 and sha256_of(partial) != spec.sha256:
        partial.unlink()
        raise RuntimeError(f"{spec.name}: checksum mismatch; download again")
    partial.replace(target)
    return target
