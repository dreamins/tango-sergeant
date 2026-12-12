"""Compare two bakes of a clip.

By how long the embracing arms are inside the partner: the bake prints, per arm, the counts
spent more than 2 cm into the partner and the deepest depth held for a quarter count (SOLVER
13.4). A change to the embrace passes when neither is worse than before in any clip, within a
tolerance; more time over 2 cm is worse only with a held depth deeper by TIME_NEEDS_CM too.

By their bones (SOLVER 17.16, "nothing else changes"): two anim files of a clip, sample by
sample, each group of bones held to how far it may turn from the bake before.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from pathlib import Path

ARMS = ("her left", "his right")
# The bake's line since SOLVER 17.2 (the partner's arms counted too), and the line before it.
LINE = re.compile(
    r"(?:contact (her left|his right) arm: .*?; ([\d.]+) counts over .* held "
    r"|arm in time, (her left|his right): ([\d.]+) counts more than .* deepest held )"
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
            arm, time = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            found[arm] = (float(time), float(m.group(5)))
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


# -- bones ---------------------------------------------------------------------------------------

QUANT = 32767  # app/motion.js: rotations are int16 over this
# Equal to the quantisation of the anim file: a rotation stored twice differs by up to about
# 0.01 degree.
SAME_DEG = 0.05
FINGERS = ("thumb", "index", "middle", "ring", "pinky")


def _hand(s: str):
    return lambda b: b == f"hand_{s}" or (b.startswith(FINGERS) and b.endswith(f"_{s}"))


# (name, role or None for both, which bones, the most degrees a bone may differ from the bake
# before): SOLVER 17.16's acceptance 4 as ruled after item 0. The groups do not share a bone;
# "the rest" is every other bone, reported with no limit.
GROUPS = (
    ("feet", None, lambda b: b.startswith(("thigh_", "calf_", "foot_", "ball_")), SAME_DEG),
    ("pelvis", None, lambda b: b == "pelvis", SAME_DEG),
    ("his resting arm", "leader", lambda b: b in ("hand_r", "lowerarm_r"), 0.5),
    (
        "her resting arm",
        "follower",
        lambda b: b.endswith("_l") and (b.startswith(("upperarm_", "lowerarm_")) or _hand("l")(b)),
        SAME_DEG,
    ),
    ("his grip hand", "leader", _hand("l"), SAME_DEG),
    ("her grip hand", "follower", _hand("r"), SAME_DEG),
)
REST = "the rest"
SAME_M = 1e-5  # the pelvis's place, metres


@dataclass
class Bones:
    """One role of an anim file: bone names, rotations (samples x bones x w,x,y,z, unit) and the
    pelvis's place per sample (metres)."""

    names: list[str]
    rot: object  # numpy array
    pelvis: object


def read_bones(path: Path) -> dict[str, Bones]:
    """role -> its bones, from an anim file (``<name>.anim.json``)."""
    import numpy as np

    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    out = {}
    for role, r in doc["roles"].items():
        names = r["bones"]
        q = np.frombuffer(base64.b64decode(r["rot"]), dtype="<i2").astype(float) / QUANT
        q = q.reshape(-1, len(names), 4)
        q /= np.linalg.norm(q, axis=2, keepdims=True)
        pelvis = np.frombuffer(base64.b64decode(r["pelvis"]), dtype="<f4").reshape(-1, 3)
        out[role] = Bones(names, q, pelvis.astype(float))
    return out


def _angle(a, b):
    """Degrees between unit quaternions, element-wise over the last axis."""
    import numpy as np

    return np.degrees(2 * np.arccos(np.abs((a * b).sum(axis=-1)).clip(0, 1)))


def turns(bones: Bones, name: str):
    """How far one bone turns between consecutive samples, degrees."""
    k = bones.names.index(name)
    return _angle(bones.rot[1:, k], bones.rot[:-1, k])


@dataclass
class GroupDiff:
    group: str
    limit: float
    deg: float  # the most any of its bones differs, at any sample
    bone: str
    role: str
    sample: int
    samples: int  # samples where some bone of the group differs by more than SAME_DEG

    @property
    def ok(self) -> bool:
        return self.deg <= self.limit


def compare_bones(before: Path, after: Path, groups=GROUPS) -> tuple[list[GroupDiff], float]:
    """Each group's largest difference between two bakes of a clip (``groups``, then REST), and
    the pelvis's largest move between them (metres). The files must have the same samples and
    bones."""
    import numpy as np

    a, b = read_bones(before), read_bones(after)
    for r in a:
        if r not in b or a[r].names != b[r].names or a[r].rot.shape != b[r].rot.shape:
            raise ValueError(f"{after.name}: the {r}'s bones or samples differ from {before.name}")
    rest = (REST, None, None, float("inf"))
    out = []
    for group, role, takes, limit in (*groups, rest):
        worst = GroupDiff(group, limit, 0.0, "", "", 0, 0)
        differs = np.zeros(a[next(iter(a))].rot.shape[0], dtype=bool)
        for r in a if role is None else [role]:
            if takes is None:  # the rest: no group of this role takes it
                taken = [
                    k
                    for k, n in enumerate(a[r].names)
                    if not any(g[2](n) for g in groups if g[1] in (None, r))
                ]
            else:
                taken = [k for k, n in enumerate(a[r].names) if takes(n)]
            if not taken:
                continue
            d = _angle(a[r].rot[:, taken], b[r].rot[:, taken])
            differs |= (d > SAME_DEG).any(axis=1)
            s, k = np.unravel_index(d.argmax(), d.shape)
            if d[s, k] > worst.deg:
                worst = GroupDiff(group, limit, float(d[s, k]), a[r].names[taken[k]], r, int(s), 0)
        worst.samples = int(differs.sum())
        out.append(worst)
    moved = max(float(np.abs(a[r].pelvis - b[r].pelvis).max()) for r in a)
    return out, moved
