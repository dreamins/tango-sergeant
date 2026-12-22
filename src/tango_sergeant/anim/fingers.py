"""How the fingers move against their hands, from a baked anim file (SOLVER 17.18).

The anim file holds each bone's turn in the world, in which a finger carried by a turning hand
and a finger twitching on a still hand look the same. Here each finger and thumb joint is read
against its parent bone (the hand for the first joint): its turn from one anim sample to the
next, the share of samples in which some joint of the hand moves, each joint's widest range
over the clip, and the twitches (a turn there and back within a quarter count).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .compare import read_bones

FINGERS = ("index", "middle", "ring", "pinky", "thumb")
# role, side, what the hand does in the embrace
HANDS = (
    ("leader", "r", "his right (her back)"),
    ("leader", "l", "his left (grip)"),
    ("follower", "r", "her right (grip)"),
    ("follower", "l", "her left (his shoulder)"),
)
MOVING_DEG = 1.0  # a joint "moves" in a sample when it turns more than this against its parent
TWITCH_DEG = 2.0  # a turn this large or more that goes back within half of itself next sample


def joints(s: str) -> list[tuple[str, str]]:
    """A hand's finger and thumb joints, each with its parent bone, (joint, parent)."""
    out = []
    for f in FINGERS:
        for j in (1, 2, 3):
            out.append((f"{f}_0{j}_{s}", f"hand_{s}" if j == 1 else f"{f}_0{j - 1}_{s}"))
    return out


def _mul(a, b):
    """Quaternion products (w, x, y, z), element-wise over the leading axes."""
    import numpy as np

    aw, ax, ay, az = np.moveaxis(a, -1, 0)
    bw, bx, by, bz = np.moveaxis(b, -1, 0)
    return np.stack(
        (
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ),
        axis=-1,
    )


def _conj(q):
    import numpy as np

    return q * np.array([1.0, -1.0, -1.0, -1.0])


def _angle(a, b):
    """Degrees between unit quaternions, element-wise."""
    import numpy as np

    return np.degrees(2 * np.arccos(np.abs((a * b).sum(axis=-1)).clip(0, 1)))


def local_rotations(bones, s: str):
    """Each joint of hand ``s`` against its parent, per sample: (samples x joints x 4), and the
    joints' names. The anim file holds world turns from rest, so a joint's turn against its
    parent changes exactly as parent^-1 * joint does."""
    import numpy as np

    names = []
    out = []
    for joint, parent in joints(s):
        if joint not in bones.names or parent not in bones.names:
            continue
        q_j = bones.rot[:, bones.names.index(joint)]
        q_p = bones.rot[:, bones.names.index(parent)]
        out.append(_mul(_conj(q_p), q_j))
        names.append(joint)
    if not out:
        return np.zeros((bones.rot.shape[0], 0, 4)), names
    return np.stack(out, axis=1), names


@dataclass
class HandMoves:
    """One hand of one clip: how its finger joints move against their parents."""

    hand: str
    samples: int
    largest: float = 0.0  # degrees between two anim samples, any joint
    largest_joint: str = ""
    largest_count: float = 0.0
    largest_finger: float = 0.0  # the four fingers' joints
    largest_thumb: float = 0.0
    moving: float = 0.0  # share of samples with some joint over MOVING_DEG
    moving_2: float = 0.0  # the same over 2 degrees (SOLVER 17.18's first table)
    widest: float = 0.0  # a joint's widest range over the clip, degrees
    widest_joint: str = ""
    twitches: list[tuple[str, float, float]] = field(default_factory=list)  # joint, count, deg
    turns: object = None  # samples-1 x joints, degrees
    names: list[str] = field(default_factory=list)


def hand_moves(bones, s: str, hand: str, spc: float, u0: float) -> HandMoves:
    """The measure of SOLVER 17.18, item 1, for one hand."""
    import numpy as np

    rot, names = local_rotations(bones, s)
    n = rot.shape[0]
    out = HandMoves(hand, n, names=names)
    if n < 2 or not names:
        out.turns = np.zeros((max(n - 1, 0), len(names)))
        return out
    turn = _angle(rot[1:], rot[:-1])  # (n-1) x joints
    out.turns = turn
    k, j = np.unravel_index(turn.argmax(), turn.shape)
    out.largest = float(turn[k, j])
    out.largest_joint = names[j]
    out.largest_count = u0 + (k + 1) / spc
    thumb = [i for i, nm in enumerate(names) if nm.startswith("thumb")]
    fingers = [i for i in range(len(names)) if i not in thumb]
    out.largest_finger = float(turn[:, fingers].max()) if fingers else 0.0
    out.largest_thumb = float(turn[:, thumb].max()) if thumb else 0.0
    out.moving = float((turn > MOVING_DEG).any(axis=1).mean())
    out.moving_2 = float((turn > 2.0).any(axis=1).mean())
    for i, nm in enumerate(names):
        q = rot[:, i]
        widest = float(_angle(q[:, None, :], q[None, :, :]).max())
        if widest > out.widest:
            out.widest, out.widest_joint = widest, nm
    if n >= 3:
        back = _angle(rot[2:], rot[:-2])  # from sample k to k+2
        for k, i in zip(*np.nonzero(turn[:-1] >= TWITCH_DEG), strict=True):
            if back[k, i] <= turn[k, i] / 2:
                out.twitches.append((names[i], u0 + (k + 1) / spc, float(turn[k, i])))
    return out


def clip_moves(path: Path) -> list[HandMoves]:
    """Every hand of a baked clip (``<name>.anim.json``)."""
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    spc, u0 = float(doc["samples_per_count"]), float(doc["u0"])
    roles = read_bones(path)
    return [
        hand_moves(roles[role], s, hand, spc, u0)
        for role, s, hand in HANDS
        if role in roles and f"hand_{s}" in roles[role].names
    ]


# SOLVER 17.19, 4d: the resting arms, each bone against its parent.
ARMS = (("leader", "r", "his right arm"), ("follower", "l", "her left arm"))
ARM_BONES = ("upperarm", "lowerarm", "hand")
ARM_PARENTS = {"upperarm": "clavicle", "lowerarm": "upperarm", "hand": "lowerarm"}
ARM_SHARE_DEG = 2.0  # the share of samples a bone turns more than this against its parent


@dataclass
class BoneMoves:
    """One arm bone of one clip against its parent: SOLVER 17.19's arm rows."""

    bone: str
    largest: float  # degrees between two anim samples
    largest_count: float
    over: float  # share of samples over ARM_SHARE_DEG
    backs: list[tuple[float, float]]  # there and back (17.18's twitch): count, degrees


def arm_moves(path: Path) -> list[tuple[str, list[BoneMoves]]]:
    """The two resting arms of a baked clip: upper arm against the clavicle, forearm against
    the upper arm, hand against the forearm."""
    import numpy as np

    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    spc, u0 = float(doc["samples_per_count"]), float(doc["u0"])
    roles = read_bones(path)
    out = []
    for role, s, arm in ARMS:
        bones = roles.get(role)
        if bones is None:
            continue
        rows = []
        for b in ARM_BONES:
            name, parent = f"{b}_{s}", f"{ARM_PARENTS[b]}_{s}"
            if name not in bones.names or parent not in bones.names:
                continue
            q_p = bones.rot[:, bones.names.index(parent)]
            rot = _mul(_conj(q_p), bones.rot[:, bones.names.index(name)])
            if rot.shape[0] < 2:
                continue
            turn = _angle(rot[1:], rot[:-1])
            k = int(turn.argmax())
            backs = []
            if rot.shape[0] >= 3:
                back = _angle(rot[2:], rot[:-2])
                for i in np.nonzero(turn[:-1] >= TWITCH_DEG)[0]:
                    if back[i] <= turn[i] / 2:
                        backs.append((u0 + (i + 1) / spc, float(turn[i])))
            rows.append(
                BoneMoves(
                    name,
                    float(turn[k]),
                    u0 + (k + 1) / spc,
                    float((turn > ARM_SHARE_DEG).mean()),
                    backs,
                )
            )
        out.append((arm, rows))
    return out


def describe_arm(arm: str, rows: list[BoneMoves]) -> str:
    """One line for a resting arm."""
    parts = [
        f"{r.bone} {r.largest:.1f} (@ {r.largest_count:.2f}), over {ARM_SHARE_DEG:g} in "
        f"{r.over * 100:.0f} %, there and back {len(r.backs)}"
        for r in rows
    ]
    return f"{arm}, against the parent: " + "; ".join(parts)


HIS_ARM = ("hand_r", "lowerarm_r", "upperarm_r")  # SOLVER 20.13, item 18, as 17.17 named them
ARM_SAMPLE_MOST = 35.0  # 17.17's acceptance for them, degrees an anim sample (the gate is 45)


def his_arm_turns(path: Path) -> dict[str, tuple[float, float]]:
    """SOLVER 20.13, item 18: his resting arm's bones (HIS_ARM), each one's largest turn against
    its parent between two anim samples (degrees) and its count, as ``arm_moves`` reads them."""
    rows = dict(arm_moves(path)).get(ARMS[0][2], [])
    return {r.bone: (r.largest, r.largest_count) for r in rows if r.bone in HIS_ARM}


def his_arm_line(turns: dict[str, tuple[float, float]]) -> str:
    """SOLVER 20.13, item 18's line, printed for every clip baked: ``his_arm_turns``."""
    parts = [
        f"{bone} {turns[bone][0]:.1f} (count {turns[bone][1]:.2f})"
        for bone in HIS_ARM
        if bone in turns
    ]
    return "his right arm's largest turn a sample, against the parent (20.13, item 18): " + (
        ", ".join(parts) if parts else "no arm"
    )


ROWS_EITHER = 3  # SOLVER 20.13 item 27, step 0: anim samples either side of the worst


def rows_around(rows: dict, count: float, who: str, either: int = ROWS_EITHER) -> list[str]:
    """SOLVER 20.13 item 27, step 0: a resting hand's rows (``rows``: the bake's rows file)
    at the anim sample whose turn ends at ``count`` and ``either`` anim samples each side: the
    path's t and phi as tabled, the swing added (his room, item 14), in his room or not, the
    wrist's and the elbow's shift from the anim sample before in the partner's chest frame (cm),
    the lift given and found (cm), the last step's reasons, her lie's heading (degrees)."""
    import math

    spc, u0, step = rows["samples_per_count"], rows["u0"], rows["anim_step"]
    per = rows.get(who) or []
    room = set(rows.get("room", ()))
    k0 = round((count - u0) * spc)
    out = []
    for j in range(-either, either + 1):
        k = k0 + j * step
        if not 0 <= k < len(per) or per[k] is None:
            continue
        r, b = per[k], per[k - step] if k - step >= 0 else None

        def moved(key: str, r=r, b=b) -> str:
            if b is None or b.get(key) is None or r.get(key) is None:
                return "-"
            return f"{math.dist(r[key], b[key]) * 100:.1f}"

        def cm(v) -> str:
            return "-" if v is None else f"{v * 100:.1f}"

        phi = "-" if r.get("phi") is None else f"{math.degrees(r['phi']):+.0f}"
        t = "-" if r.get("t") is None else f"{r['t']:+.2f}"
        swing = ""
        if who == "his":
            swing = f" swing room {rows['room_add'][k]:+.0f} item 14 {rows['swing_add'][k]:+.0f}"
        heading = r.get("heading")
        out.append(
            f"{k} ({u0 + k / spc:.2f}) t {t} phi {phi}{swing} "
            + ("in room" if k in room else "no room")
            + f", wrist {moved('wrist')} elbow {moved('elbow')} cm, lift given "
            f"{cm(r.get('given'))} found {cm(r.get('found'))}"
            + ("" if heading is None else f", heading {math.degrees(heading):+.0f}")
            + f" [{', '.join(r.get('why') or []) or '-'}]"
        )
    return out


def rows_lines(anim: Path, rows_file: Path) -> list[str]:
    """SOLVER 20.13 item 27, step 0: for each resting arm, its largest turn a sample (the bone
    and count, ``arm_moves``) and the rows round it (``rows_around``); nothing without rows."""
    if not rows_file.exists():
        return []
    rows = json.loads(rows_file.read_text(encoding="utf-8"))
    lines = []
    whose = {ARMS[0][2]: "his", ARMS[1][2]: "her"}
    for arm, bones in arm_moves(anim):
        who = whose[arm]
        if not bones:
            continue
        worst = max(bones, key=lambda b: b.largest)
        lines.append(
            f"rows round {arm}'s largest turn a sample (20.13 item 27, step 0; {worst.bone} "
            f"{worst.largest:.1f} at {worst.largest_count:.2f}): "
            + " | ".join(rows_around(rows, worst.largest_count, who))
        )
    return lines


def describe(m: HandMoves) -> str:
    """One line for a hand."""
    twitch = ""
    if m.twitches:
        first = ", ".join(f"{j} {d:.0f} @ {c:.2f}" for j, c, d in m.twitches[:3])
        twitch = f" (first: {first})"
    return (
        f"{m.hand}: largest {m.largest:.1f} deg ({m.largest_joint} @ {m.largest_count:.2f}); "
        f"fingers / thumb {m.largest_finger:.1f} / {m.largest_thumb:.1f}; some joint over "
        f"{MOVING_DEG:g} deg in {m.moving * 100:.0f} % of samples (over 2: "
        f"{m.moving_2 * 100:.0f} %); widest range {m.widest:.0f} deg ({m.widest_joint}); "
        f"twitches {len(m.twitches)}{twitch}"
    )
