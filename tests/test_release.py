"""Only working versions go out: one solve per clip, no bone jumps, every file cache-tagged."""

import base64
import json

import numpy as np
from typer.testing import CliRunner

from tango_sergeant import pages, release
from tango_sergeant.anim.output import fingerprint
from tango_sergeant.cli import app


def clip(anim, name, poses="{}", steps_source="same", baked="same", rot=None, bones=None):
    (anim / f"{name}.poses.json").write_text(poses, encoding="utf-8")
    own = fingerprint(poses)
    bones = bones or ["pelvis", "index_01_l"]
    if rot is None:
        rot = np.tile([32767, 0, 0, 0], (3, len(bones), 1)).astype("<i2")
    pelvis = base64.b64encode(np.zeros(3 * rot.shape[0], dtype="<f4").tobytes()).decode()
    roles = {
        r: {"bones": bones, "rot": base64.b64encode(rot.tobytes()).decode(), "pelvis": pelvis}
        for r in ("leader", "follower")
    }
    doc = {
        "roles": roles,
        "source": own if baked == "same" else baked,
        "samples_per_count": 15,
        "u0": 0.0,
    }
    (anim / f"{name}.anim.json").write_text(json.dumps(doc), encoding="utf-8")
    steps = {"steps": [], "source": own if steps_source == "same" else steps_source}
    (anim / f"{name}.steps.json").write_text(json.dumps(steps), encoding="utf-8")


def test_a_clip_from_one_solve_passes(tmp_path):
    clip(tmp_path, "walk_in")
    assert release.mixed_clips(tmp_path, ["walk_in"]) == []


def test_steps_from_another_solve_fail(tmp_path):
    clip(tmp_path, "cruzada", steps_source="0123456789abcdef")
    assert "different solves" in release.mixed_clips(tmp_path, ["cruzada"])[0]


def test_files_without_a_fingerprint_fail(tmp_path):
    clip(tmp_path, "salida", baked=None)
    assert "no fingerprint" in release.mixed_clips(tmp_path, ["salida"])[0]


def test_a_body_bone_flipping_in_one_sample_fails(tmp_path):
    rot = np.tile([32767, 0, 0, 0], (3, 2, 1)).astype("<i2")
    rot[2, 0] = [0, 0, 32767, 0]  # the pelvis turns 180 degrees in one sample
    clip(tmp_path, "bad", rot=rot)
    problems = release.jumpy_clips(tmp_path, ["bad"])
    assert [p.split(" turns")[0] for p in problems] == [
        "bad: the leader's pelvis",
        "bad: the follower's pelvis",
    ]


HAND = ["pelvis", "hand_l", "index_01_l"]


def _quat(deg: float, axis: int) -> list[int]:
    h = np.radians(deg) / 2
    q = [np.cos(h), 0.0, 0.0, 0.0]
    q[axis] = np.sin(h)
    return [round(v * 32767) for v in q]


def test_a_finger_turning_with_its_hand_passes(tmp_path):
    """SOLVER 17.18, item 6: a hand turning 30 degrees a sample carries its fingers; the finger
    does not move against it."""
    rot = np.array(
        [[_quat(0, 1), _quat(30 * k, 3), _quat(30 * k, 3)] for k in range(3)], dtype="<i2"
    )
    clip(tmp_path, "ok", rot=rot, bones=HAND)
    assert release.jumpy_clips(tmp_path, ["ok"]) == []


def test_a_finger_turning_10_degrees_against_its_hand_fails(tmp_path):
    rot = np.array([[_quat(0, 1), _quat(0, 3), _quat(10 * k, 1)] for k in range(3)], dtype="<i2")
    clip(tmp_path, "bad", rot=rot, bones=HAND)
    problems = release.jumpy_clips(tmp_path, ["bad"])
    assert len(problems) == 2  # his left hand and her left hand, each named
    assert problems[0].startswith("bad: his left's index_01_l turns 10 degrees against its")
    assert "her left" in problems[1] and "(sample 1, count 0.07)" in problems[1]


def test_clip_names_from_pack_assets():
    assets = [
        "out/anim/seq1.anim.json",
        "out/anim/seq1.steps.json",
        "out/anim/couple.glb",
        "app.js",
    ]
    assert release.clip_names(assets) == ["seq1"]


def test_module_imports_carry_the_build_and_three_is_left_alone():
    code = (
        'import { a } from "./motion.js";\n'
        'const m = await import("./couple.js");\n'
        'import * as THREE from "three";\n'
        'import { G } from "./vendor/three/examples/jsm/loaders/GLTFLoader.js";\n'
        '<script type="module" src="app.js"></script>'
    )
    out = pages._tag_modules(code, "b1")
    assert 'from "./motion.js?v=b1"' in out
    assert 'import("./couple.js?v=b1")' in out
    assert 'src="app.js?v=b1"' in out
    assert 'from "three"' in out and 'GLTFLoader.js"' in out


def test_staged_site_tags_every_clip_file_with_its_content_and_names_its_build(tmp_path):
    src = tmp_path / "src"
    (src / "anim").mkdir(parents=True)
    (src / "anim" / "walk_in.anim.json").write_text("{}", encoding="utf-8")
    (src / "anim" / "walk_in.steps.json").write_text("[]", encoding="utf-8")
    figures = {
        "figures": {
            "walk_in": {"anim": "anim/walk_in.anim.json", "anim_steps": "anim/walk_in.steps.json"}
        }
    }
    (src / "figures.json").write_text(json.dumps(figures), encoding="utf-8")
    (src / "index.html").write_text('<head></head><script src="app.js"></script>', "utf-8")
    pack = pages.Pack(library={"builds": []})
    pack.files = {
        "out/figures.json": src / "figures.json",
        "out/anim/walk_in.anim.json": src / "anim" / "walk_in.anim.json",
        "out/anim/walk_in.steps.json": src / "anim" / "walk_in.steps.json",
        "index.html": src / "index.html",
    }
    dest = tmp_path / "site"
    build = pages.stage(pack, dest)
    staged = json.loads((dest / "out" / "figures.json").read_text(encoding="utf-8"))
    anim = staged["figures"]["walk_in"]["anim"]
    assert anim == f"anim/walk_in.anim.json?v={pages.file_hash(src / 'anim' / 'walk_in.anim.json')}"
    assert json.loads((dest / "stamp").read_text(encoding="utf-8"))["stamp"] == build
    assert f'<meta name="build" content="{build}" />' in (dest / "index.html").read_text("utf-8")


def test_solve_never_writes_into_the_apps_folder():
    result = CliRunner().invoke(app, ["anim", "solve", "walk_in", "--out", "out/anim"])
    assert result.exit_code != 0
    assert "out/anim is the app's" in result.output


def test_the_freshness_check_solves_as_the_render_does():
    """The render solves with the characters' measured sizes; a check with the defaults called
    every fresh clip changed (2026-12-08)."""
    import inspect

    from tango_sergeant import cli

    src = inspect.getsource(cli.pages)
    assert "rig_metrics()" in src and "_motion(metrics)" in src
    assert "_motion(None)" not in src
