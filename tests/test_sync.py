"""`tango sync check` (SPEC 11, "Two phones in sync"; P18 item 2) on synthetic recordings.

Acceptance: with a known offset and drift, noise added and one train 12 dB under the other, it
returns the offset within 1 ms and the drift within 0.5 ms per minute. No real recording is used.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf
from typer.testing import CliRunner

from tango_sergeant import sync
from tango_sergeant.cli import app

SR = 48000
PERIOD = 0.5
QUIET = 10 ** (-12 / 20)  # 12 dB under


def recording(
    offset_ms: float,
    drift_ms_per_min: float,
    *,
    seconds: float = 120.0,
    quiet: str = "joiner",
    noise: float = 0.03,
    seed: int = 0,
    bang: bool = True,
) -> tuple[np.ndarray, float]:
    """A recording of the two click trains and the true mean offset (joiner - host, ms).

    The host clicks every PERIOD from an odd start; the joiner is offset by ``offset_ms`` at the
    first click and drifts away linearly. Click times fall between samples. White noise, a
    50 Hz hum, a few lost clicks and one loud bang (heard in both bands at once) are added.
    """
    rng = np.random.default_rng(seed)
    n = int((seconds + 1.0) * SR)
    signal = rng.normal(0.0, noise, n) + 0.05 * np.sin(2 * np.pi * 50.0 * np.arange(n) / SR)
    host = 0.3712 + PERIOD * np.arange(int(seconds / PERIOD))
    joiner = host + (offset_ms + drift_ms_per_min * (host - host[0]) / 60.0) / 1000.0
    lost = rng.choice(len(host), 3, replace=False)
    loud, soft = (1.0, QUIET)
    host_gain, joiner_gain = (loud, soft) if quiet == "joiner" else (soft, loud)
    sync.add_clicks(signal, SR, sync.HOST_HZ, np.delete(host, lost[:2]), 0.5 * host_gain)
    sync.add_clicks(signal, SR, sync.JOINER_HZ, np.delete(joiner, lost[2:]), 0.5 * joiner_gain)
    if bang:
        at = int((host[len(host) // 3] + PERIOD / 2) * SR)
        signal[at : at + 3] += 0.9
    true_mean = float(np.mean(np.delete(joiner - host, lost)) * 1000.0)
    return signal, true_mean


@pytest.mark.parametrize(
    ("offset_ms", "drift", "quiet"),
    [
        (23.4, 0.0, "joiner"),
        (-41.7, 3.0, "host"),
        (0.3, -2.5, "joiner"),  # the clicks overlap and the offset crosses zero
        (187.25, 1.2, "host"),  # an untapped Bluetooth set
    ],
)
def test_known_offset_and_drift_are_recovered(offset_ms, drift, quiet):
    signal, true_mean = recording(offset_ms, drift, quiet=quiet, seed=int(abs(offset_ms)))
    result = sync.measure(signal, SR)
    assert abs(result.mean_ms - true_mean) < 1.0, (result.mean_ms, true_mean)
    assert abs(result.drift_ms_per_min - drift) < 0.5, result.drift_ms_per_min
    assert result.pairs >= 230
    # Every click is found; the bang may pass for a click in the quieter band, never in both.
    assert result.host_clicks + result.joiner_clicks in (238 + 239, 238 + 239 + 1)
    assert result.max_dev_ms < 0.5 + abs(drift)  # nothing but clicks in the offsets


def test_a_steady_run_is_reported_steady():
    signal, true_mean = recording(12.0, 0.0, seconds=60.0, seed=7)
    result = sync.measure(signal, SR)
    assert result.max_dev_ms < 0.5 and result.jitter_ms < 0.2
    text = sync.report(result)
    assert "within 5 ms of its mean all run: yes" in text
    assert "within the goal" in text


def test_a_drifting_run_is_not_steady():
    signal, _ = recording(10.0, 4.0, seconds=180.0, seed=3, bang=False)
    result = sync.measure(signal, SR)
    assert abs(result.drift_ms_per_min - 4.0) < 0.5
    assert result.max_dev_ms > 5.0
    assert "all run: no" in sync.report(result)


def test_verdicts_follow_the_spec():
    assert sync.verdict(-19.0).startswith("within the goal")
    assert sync.verdict(29.0).startswith("accepted")
    assert sync.verdict(45.0).startswith("not accepted")
    assert sync.verdict(-60.0).startswith("out of step")


def test_one_train_missing_is_an_error():
    rng = np.random.default_rng(1)
    signal = rng.normal(0.0, 0.01, 20 * SR)
    sync.add_clicks(signal, SR, sync.HOST_HZ, 0.2 + PERIOD * np.arange(30), 0.5)
    with pytest.raises(sync.SyncError, match="2500 Hz"):
        sync.measure(signal, SR)


def test_the_command_reads_a_wav(tmp_path):
    signal, true_mean = recording(-17.5, 0.8, seconds=40.0, seed=11)
    path = tmp_path / "both.wav"
    sf.write(path, np.stack([signal, signal], axis=1) * 0.5, SR, subtype="PCM_16")
    runner = CliRunner()
    result = runner.invoke(app, ["sync", "check", str(path), "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert abs(data["mean_ms"] - true_mean) < 1.0
    assert len(data["offsets_ms"]) == data["pairs"]
    text = runner.invoke(app, ["sync", "check", str(path)])
    assert text.exit_code == 0 and "offset (joiner - host): mean -1" in text.output
    missing = runner.invoke(app, ["sync", "check", str(tmp_path / "none.wav")])
    assert missing.exit_code == 1
