"""Compare two bakes of a clip by how long the embracing arms are inside the partner.

The bake prints, per arm, the counts spent more than 2 cm into the partner and the deepest
depth held for a quarter count (SOLVER 13.4). A change to the embrace passes when neither is
worse than before in any clip, within a tolerance; more time over 2 cm is worse only with a
held depth deeper by TIME_NEEDS_CM too.
"""

from __future__ import annotations

import re

ARMS = ("her left", "his right")
LINE = re.compile(
    r"arm in time, (her left|his right): ([\d.]+) counts more than .* deepest held "
    r"[\d.]+ counts ([\d.]+) cm"
)
TOLERANCE_COUNTS = 0.1
TOLERANCE_CM = 0.5
# More time over 2 cm counts only if the held depth is also deeper by this much (SOLVER 13.6):
# an arm sitting on the 2 cm line crosses it often for millimetres.
TIME_NEEDS_CM = 0.2


def arm_times(lines: list[str]) -> dict[str, tuple[float, float]]:
    """arm -> (counts more than 2 cm into the partner, deepest held depth in cm)."""
    found: dict[str, tuple[float, float]] = {}
    for line in lines:
        m = LINE.search(line)
        if m:
            found[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    return found


def worse(
    before: dict[str, tuple[float, float]], after: dict[str, tuple[float, float]]
) -> list[str]:
    """What is worse after than before, beyond the tolerance."""
    out = []
    for arm in ARMS:
        if arm not in before or arm not in after:
            out.append(f"{arm}: not measured")
            continue
        (t0, d0), (t1, d1) = before[arm], after[arm]
        if t1 > t0 + TOLERANCE_COUNTS and d1 > d0 + TIME_NEEDS_CM:
            out.append(f"{arm}: {t1:.2f} counts into the partner, was {t0:.2f}")
        if d1 > d0 + TOLERANCE_CM:
            out.append(f"{arm}: {d1:.1f} cm held, was {d0:.1f}")
    return out
