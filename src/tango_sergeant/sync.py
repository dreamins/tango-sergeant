"""Two phones in sync: measure a recording of their two click trains (SPEC 11, `tango sync check`).

For acceptance both phones play a click run on the shared clock, each at its own pitch, the host
at HOST_HZ and the joiner at JOINER_HZ, and the computer records them through one microphone.
This module finds every click of each train and reports the offset between the trains: its
mean, its spread and its drift over the run.

How a click is found. Each train is cut out of the recording by a narrow band around its pitch
(a Gaussian, zero phase, the same width for both), whose magnitude is the train's envelope. A
click's time is where its envelope first rises through half of that click's own peak. The two
trains are filtered alike and timed alike, so whatever this adds to a click's time it adds to
both trains, and the offset does not depend on how loud either train is.

The click the phones play (item 1 builds it from this): a sine at the phone's pitch, a 4 ms
raised-cosine rise, then a decay with a 15 ms time constant, 80 ms long. 1000 and 2500 Hz are
far enough apart that neither band hears the other, and 2500 is not a harmonic of 1000.

The offset is joiner minus host: positive when the joiner's click is heard later.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

HOST_HZ = 1000.0
JOINER_HZ = 2500.0
BAND_HZ = 150.0  # the band's standard deviation: about 1 ms of smear in time
RISE_S = 0.004
DECAY_S = 0.015
CLICK_S = 0.08

# SPEC 11: goal 20 ms at the ears, accepted 30 ms, and over 50 ms the app says so; on the
# loudspeakers the offset stays within 5 ms of its own mean (acceptance 2).
GOAL_MS = 20.0
ACCEPTED_MS = 30.0
OUT_OF_STEP_MS = 50.0
STEADY_MS = 5.0

_MIN_GAP_S = 0.15  # two clicks of one train are never closer than this
_PEAK_WINDOW_S = 0.03  # a click's peak comes within this of the envelope crossing the threshold


class SyncError(Exception):
    """The recording cannot be measured: no clicks at a pitch, or too few in step."""


@dataclass
class Result:
    host_hz: float
    joiner_hz: float
    host_clicks: int
    joiner_clicks: int
    times: list[float] = field(default_factory=list)  # the host's click times kept, s
    offsets: list[float] = field(default_factory=list)  # joiner minus host at each, ms
    dropped: int = 0  # pairs left out as outliers
    mean_ms: float = 0.0
    sd_ms: float = 0.0
    max_dev_ms: float = 0.0  # the farthest any offset is from the mean
    drift_ms_per_min: float = 0.0
    jitter_ms: float = 0.0  # the spread left once the drift is taken out

    @property
    def pairs(self) -> int:
        return len(self.offsets)

    @property
    def duration_s(self) -> float:
        return self.times[-1] - self.times[0] if self.times else 0.0

    def as_dict(self) -> dict:
        return {
            "host_hz": self.host_hz,
            "joiner_hz": self.joiner_hz,
            "host_clicks": self.host_clicks,
            "joiner_clicks": self.joiner_clicks,
            "pairs": self.pairs,
            "dropped": self.dropped,
            "duration_s": round(self.duration_s, 3),
            "mean_ms": round(self.mean_ms, 3),
            "sd_ms": round(self.sd_ms, 3),
            "max_dev_ms": round(self.max_dev_ms, 3),
            "drift_ms_per_min": round(self.drift_ms_per_min, 3),
            "jitter_ms": round(self.jitter_ms, 3),
            "times": [round(t, 5) for t in self.times],
            "offsets_ms": [round(o, 3) for o in self.offsets],
        }


def click_wave(sr: int, freq: float, start: float, gain: float = 1.0) -> tuple[int, np.ndarray]:
    """One click starting at ``start`` seconds (any fraction of a sample): its first sample's
    index and its samples."""
    first = math.ceil(start * sr)
    n = np.arange(first, first + int(CLICK_S * sr) + 1)
    tau = n / sr - start
    rise = 0.5 * (1.0 - np.cos(np.pi * np.clip(tau, 0.0, RISE_S) / RISE_S))
    decay = np.exp(-np.clip(tau - RISE_S, 0.0, None) / DECAY_S)
    wave = gain * rise * decay * np.sin(2.0 * np.pi * freq * tau)
    return first, wave


def add_clicks(signal: np.ndarray, sr: int, freq: float, times, gain: float = 1.0) -> None:
    """Add a click at each of ``times`` (seconds) to a mono ``signal``, in place."""
    for t in times:
        first, wave = click_wave(sr, freq, float(t), gain)
        if first >= len(signal):
            continue
        end = min(len(signal), first + len(wave))
        signal[first:end] += wave[: end - first]


def load(path: Path) -> tuple[np.ndarray, int]:
    """A recording as mono float64 and its sample rate. What soundfile cannot read (an m4a from
    a phone, say) is decoded by ffmpeg when it is on the PATH."""
    try:
        signal, sr = sf.read(str(path), dtype="float64", always_2d=True)
    except RuntimeError as err:  # soundfile's errors are RuntimeErrors
        if shutil.which("ffmpeg") is None:
            raise SyncError(
                f"cannot read {path.name} ({err}); install ffmpeg or record WAV"
            ) from err
        signal, sr = _decode(path)
    return signal.mean(axis=1), int(sr)


def _decode(path: Path) -> tuple[np.ndarray, int]:
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "recording.wav"
        run = subprocess.run(
            [shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-i", str(path), str(wav)],
            capture_output=True,
            text=True,
        )
        if run.returncode != 0:
            raise SyncError(f"ffmpeg cannot read {path.name}: {run.stderr.strip()[-300:]}")
        return sf.read(str(wav), dtype="float64", always_2d=True)


def envelope(signal: np.ndarray, sr: int, freq: float, band: float = BAND_HZ) -> np.ndarray:
    """The magnitude of the signal in a Gaussian band around ``freq``, zero phase, sample by
    sample. Worked in overlapping blocks so a long recording needs little memory."""
    n = len(signal)
    margin = int(0.1 * sr)
    step = 1 << 20
    size = 1 << math.ceil(math.log2(step + 3 * margin))
    f = np.fft.fftfreq(size, 1.0 / sr)
    gain = np.where(f > 0, 2.0 * np.exp(-0.5 * ((f - freq) / band) ** 2), 0.0)
    out = np.empty(n, dtype=np.float32)
    for start in range(0, n, step):
        lo = max(0, start - margin)
        hi = min(n, start + step + margin)
        y = np.abs(np.fft.ifft(np.fft.fft(signal[lo:hi], size) * gain))
        end = min(n, start + step)
        out[start:end] = y[start - lo : end - lo]
    return out


def onsets(env: np.ndarray, sr: int) -> np.ndarray:
    """The time of every click in one train's envelope, in seconds."""
    frame = max(1, int(0.005 * sr))
    frames = env[: len(env) // frame * frame].reshape(-1, frame).max(axis=1)
    if frames.size == 0:
        return np.empty(0)
    noise = max(float(np.median(frames)), 1e-9 * float(frames.max()), 1e-12)
    loud = frames[frames > 10.0 * noise]
    if loud.size == 0:
        return np.empty(0)
    threshold = math.sqrt(noise * float(np.median(loud)))
    above = env > threshold
    edges = np.flatnonzero(above[1:] & ~above[:-1]) + 1
    gap = int(_MIN_GAP_S * sr)
    window = int(_PEAK_WINDOW_S * sr)
    times, peaks = [], []
    last = -gap
    for e in edges:
        if e - last < gap:
            continue
        last = e
        top = e + int(np.argmax(env[e : e + window]))
        peak = float(env[top])
        half = 0.5 * peak
        k = top
        floor = max(0, e - window)
        while k > floor and env[k] >= half:
            k -= 1
        if env[k] >= half:  # never fell below half: not a clean click
            continue
        a, b = float(env[k]), float(env[k + 1])
        times.append((k + (half - a) / (b - a)) / sr)
        peaks.append(peak)
    if not times:
        return np.empty(0)
    times_a, peaks_a = np.array(times), np.array(peaks)
    return times_a[peaks_a >= 0.25 * np.median(peaks_a)]


def pair(host: np.ndarray, joiner: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each host click with the joiner click nearest to it, where each is the other's nearest
    and they are less than half the host's click period apart: (host times, offsets in s)."""
    if len(host) < 2 or len(joiner) < 1:
        return np.empty(0), np.empty(0)
    half = 0.5 * float(np.median(np.diff(host)))

    def nearest(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
        if len(dst) == 1:
            return np.zeros(len(src), dtype=int)
        i = np.clip(np.searchsorted(dst, src), 1, len(dst) - 1)
        return np.where(np.abs(dst[i - 1] - src) <= np.abs(dst[i] - src), i - 1, i)

    j = nearest(host, joiner)
    back = nearest(joiner, host)
    keep = (back[j] == np.arange(len(host))) & (np.abs(joiner[j] - host) < half)
    return host[keep], joiner[j][keep] - host[keep]


def measure(
    signal: np.ndarray, sr: int, host_hz: float = HOST_HZ, joiner_hz: float = JOINER_HZ
) -> Result:
    """Find both trains in a mono recording and report the offset between them."""
    host = onsets(envelope(signal, sr, host_hz), sr)
    joiner = onsets(envelope(signal, sr, joiner_hz), sr)
    for name, hz, found in (("host", host_hz, host), ("joiner", joiner_hz, joiner)):
        if len(found) < 2:
            raise SyncError(f"no click train at {hz:g} Hz (the {name}'s pitch)")
    times, offsets = pair(host, joiner)
    if len(times) < 5:
        raise SyncError(
            f"only {len(times)} clicks are in step: are the trains within half a click apart?"
        )
    t = times - times[0]
    ms = offsets * 1000.0
    keep = np.ones(len(ms), dtype=bool)
    for _ in range(2):
        slope, intercept = np.polyfit(t[keep] / 60.0, ms[keep], 1)
        residual = ms - (slope * t / 60.0 + intercept)
        spread = 1.4826 * float(np.median(np.abs(residual[keep] - np.median(residual[keep]))))
        keep = np.abs(residual) <= max(6.0 * spread, 1.0)
    slope, intercept = np.polyfit(t[keep] / 60.0, ms[keep], 1)
    kept = ms[keep]
    mean = float(kept.mean())
    residual = kept - (slope * t[keep] / 60.0 + intercept)
    return Result(
        host_hz=host_hz,
        joiner_hz=joiner_hz,
        host_clicks=len(host),
        joiner_clicks=len(joiner),
        times=[float(x) for x in times[keep]],
        offsets=[float(x) for x in kept],
        dropped=int((~keep).sum()),
        mean_ms=mean,
        sd_ms=float(kept.std()),
        max_dev_ms=float(np.abs(kept - mean).max()),
        drift_ms_per_min=float(slope),
        jitter_ms=float(residual.std()),
    )


def check(path: Path, host_hz: float = HOST_HZ, joiner_hz: float = JOINER_HZ) -> Result:
    signal, sr = load(path)
    return measure(signal, sr, host_hz, joiner_hz)


def verdict(mean_ms: float) -> str:
    """The SPEC's words for an offset at the ears."""
    off = abs(mean_ms)
    if off <= GOAL_MS:
        return f"within the goal ({GOAL_MS:g} ms)"
    if off <= ACCEPTED_MS:
        return f"accepted (within {ACCEPTED_MS:g} ms)"
    if off <= OUT_OF_STEP_MS:
        return f"not accepted (over {ACCEPTED_MS:g} ms)"
    return f"out of step (over {OUT_OF_STEP_MS:g} ms): the app says so"


def report(result: Result) -> str:
    minutes, seconds = divmod(round(result.duration_s), 60)
    steady = "yes" if result.max_dev_ms <= STEADY_MS else "no"
    return "\n".join(
        [
            f"clicks: {result.host_clicks} at {result.host_hz:g} Hz (host), "
            f"{result.joiner_clicks} at {result.joiner_hz:g} Hz (joiner); {result.pairs} in "
            f"step over {minutes}:{seconds:02d}"
            + (f", {result.dropped} left out as outliers" if result.dropped else ""),
            f"offset (joiner - host): mean {result.mean_ms:+.1f} ms, sd {result.sd_ms:.1f} ms, "
            f"at most {result.max_dev_ms:.1f} ms from the mean",
            f"drift: {result.drift_ms_per_min:+.2f} ms per minute "
            f"(sd {result.jitter_ms:.1f} ms around it)",
            f"within {STEADY_MS:g} ms of its mean all run: {steady}",
            f"at the ears: {verdict(result.mean_ms)}",
        ]
    )
