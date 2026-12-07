"""Small maths for the solver: easing curves, planar rotation, paths, the hip-height filter."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

Vec = tuple[float, float]


def clamp(t: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if t < lo else hi if t > hi else t


def smoothstep(a: float, b: float, u: float) -> float:
    """0 before ``a``, 1 after ``b``, cubic ease in between (zero slope at both ends)."""
    if b <= a:
        return 1.0 if u >= b else 0.0
    t = clamp((u - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def minjerk(t: float) -> float:
    """Minimum-jerk progress: zero velocity and acceleration at both ends."""
    t = clamp(t)
    return t * t * t * (10.0 - 15.0 * t + 6.0 * t * t)


def progress(a: float, b: float, u: float) -> float:
    """Linear progress of ``u`` through ``[a, b]``, clamped to 0..1."""
    return 1.0 if b <= a else clamp((u - a) / (b - a))


class Monotone:
    """A monotone cubic through knots ``(t[k], h[k])`` (Fritsch-Carlson), zero slope at both
    ends: one smooth curve through given values that never turns back between them. Before the
    first knot it holds the first value, after the last the last."""

    def __init__(self, t: list[float], h: list[float]) -> None:
        if len(t) != len(h) or len(t) < 2 or any(b <= a for a, b in zip(t, t[1:], strict=False)):
            raise ValueError("a monotone curve needs two or more knots at rising times")
        self.t, self.h = list(t), list(h)
        d = [(h[k + 1] - h[k]) / (t[k + 1] - t[k]) for k in range(len(t) - 1)]
        m = [0.0] * len(t)
        for k in range(1, len(t) - 1):
            if d[k - 1] * d[k] > 0:  # harmonic mean of the neighbouring slopes
                w1 = 2 * (t[k + 1] - t[k]) + (t[k] - t[k - 1])
                w2 = (t[k + 1] - t[k]) + 2 * (t[k] - t[k - 1])
                m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])
        self.m = m

    def at(self, u: float) -> float:
        t, h, m = self.t, self.h, self.m
        if u <= t[0]:
            return h[0]
        if u >= t[-1]:
            return h[-1]
        k = max(i for i in range(len(t) - 1) if t[i] <= u)
        span = t[k + 1] - t[k]
        s = (u - t[k]) / span
        s2, s3 = s * s, s * s * s
        return (
            (2 * s3 - 3 * s2 + 1) * h[k]
            + (s3 - 2 * s2 + s) * span * m[k]
            + (-2 * s3 + 3 * s2) * h[k + 1]
            + (s3 - s2) * span * m[k + 1]
        )

    def share(self, k: int) -> Callable[[float], float]:
        """Segment ``k`` (from knot k-1 to knot k) as 0..1: how far it has gone at ``u``."""
        h0, h1 = self.h[k - 1], self.h[k]
        if h1 == h0:
            return lambda u: progress(self.t[k - 1], self.t[k], u)
        return lambda u: clamp((self.at(u) - h0) / (h1 - h0))


def direction(theta: float) -> Vec:
    return (math.cos(theta), math.sin(theta))


def rotate(theta: float, v: Vec) -> Vec:
    c, s = math.cos(theta), math.sin(theta)
    return (c * v[0] - s * v[1], s * v[0] + c * v[1])


def add(a: Vec, b: Vec) -> Vec:
    return (a[0] + b[0], a[1] + b[1])


def sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1])


def scale(v: Vec, k: float) -> Vec:
    return (v[0] * k, v[1] * k)


def lerp(a: Vec, b: Vec, t: float) -> Vec:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def norm(v: Vec) -> float:
    return math.hypot(v[0], v[1])


def dist(a: Vec, b: Vec) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def wrap(angle: float) -> float:
    """Angle in (-pi, pi]."""
    a = math.fmod(angle + math.pi, 2.0 * math.pi)
    if a <= 0.0:
        a += 2.0 * math.pi
    return a - math.pi


def hermite(p0: Vec, p1: Vec, m0: Vec, m1: Vec, t: float) -> Vec:
    t2, t3 = t * t, t * t * t
    h00 = 2 * t3 - 3 * t2 + 1
    h10 = t3 - 2 * t2 + t
    h01 = -2 * t3 + 3 * t2
    h11 = t3 - t2
    return (
        h00 * p0[0] + h10 * m0[0] + h01 * p1[0] + h11 * m1[0],
        h00 * p0[1] + h10 * m0[1] + h01 * p1[1] + h11 * m1[1],
    )


def bezier2(p0: Vec, c: Vec, p2: Vec, t: float) -> Vec:
    a, b, d = (1 - t) * (1 - t), 2 * (1 - t) * t, t * t
    return (a * p0[0] + b * c[0] + d * p2[0], a * p0[1] + b * c[1] + d * p2[1])


def through(p0: Vec, p1: Vec, p2: Vec) -> tuple[Vec, Vec, Vec]:
    """Tangents (at p0, p1, p2) of a Catmull-Rom style curve through three points.

    The tangent at the middle point follows the chord p0 -> p2 and is no longer than the shorter
    neighbouring chord, so the curve never loops when one segment is much shorter than the other.
    """
    m0 = sub(p1, p0)
    m2 = sub(p2, p1)
    chord = sub(p2, p0)
    length = norm(chord)
    if length < 1e-9:
        return m0, (0.0, 0.0), m2
    k = min(norm(m0), norm(m2)) / length
    return m0, scale(chord, k), m2


def erode_smooth(values: np.ndarray, half: int) -> np.ndarray:
    """Low-pass that never rises above the input: a running minimum, then a running mean.

    Each output sample averages minima taken over windows that all contain that sample, so the
    result is at most the input everywhere (hip height then never over-stretches a leg).
    """
    if half <= 0 or len(values) == 0:
        return values.copy()
    padded = np.pad(values, half, mode="edge")
    n = len(values)
    width = 2 * half + 1
    windows = np.lib.stride_tricks.sliding_window_view(padded, width)
    eroded = windows.min(axis=1)  # length n
    padded2 = np.pad(eroded, half, mode="edge")
    smooth = np.lib.stride_tricks.sliding_window_view(padded2, width).mean(axis=1)
    return smooth[:n]
