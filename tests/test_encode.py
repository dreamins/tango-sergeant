import shutil
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from tango_sergeant import encode

SR = 48000


def noise_bursts(seconds: float = 8.0, seed: int = 1) -> np.ndarray:
    """Music-like test signal: short noise bursts at irregular times."""
    rng = np.random.default_rng(seed)
    x = np.zeros(int(seconds * SR), dtype=np.float32)
    for t in np.cumsum(rng.uniform(0.2, 0.6, 30)):
        start = int(t * SR)
        if start + 2000 < len(x):
            x[start : start + 2000] += rng.normal(0, 0.3, 2000) * np.hanning(2000)
    return x


def test_offset_measures_a_known_delay():
    x = noise_bursts()
    delayed = np.concatenate([np.zeros(int(0.012 * SR), dtype=np.float32), x])
    assert encode.offset_ms(x, delayed, SR) == pytest.approx(12.0, abs=0.1)
    assert encode.offset_ms(delayed, x, SR) == pytest.approx(-12.0, abs=0.1)
    assert encode.offset_ms(x, x, SR) == pytest.approx(0.0, abs=0.05)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_opus_round_trip_has_no_offset(tmp_path: Path):
    stereo = np.stack([noise_bursts(), noise_bursts(seed=2)], axis=1)
    sf.write(str(tmp_path / "source.wav"), stereo, SR)
    measured = encode.encode_music(tmp_path)
    assert (tmp_path / encode.MUSIC).exists()
    assert abs(measured) <= encode.MAX_OFFSET_MS
