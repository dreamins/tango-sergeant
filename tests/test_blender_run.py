"""The Blender tooling that runs outside Blender (package P7)."""

from __future__ import annotations

import hashlib
import json

import pytest

from tango_sergeant.anim import blender_run
from tango_sergeant.anim.blender_run import (
    BlenderError,
    Download,
    _licence,
    dancers,
    fetch,
    frozen_scripts,
    scripts_dir,
)


def test_licence_header_of_a_makeclothes_asset(tmp_path):
    f = tmp_path / "x.mhclo"
    f.write_text("# Exported from MakeClothes (TM)\n# author Someone\n# license CC_by\nname x\n")
    assert _licence(f) == ("Someone", "CC BY")


def test_licence_header_of_a_system_asset(tmp_path):
    f = tmp_path / "x.mhmat"
    f.write_text(
        "# This asset was explicitly released as CC0 in september 2020.\n"
        "# Copyright (C) 2020 Example AB\n"
    )
    assert _licence(f) == ("2020 Example AB", "CC0")


def test_fetch_refuses_a_wrong_checksum(tmp_path, monkeypatch):
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")
    item = Download(src.as_uri(), "0" * 64, "file.bin")
    with pytest.raises(BlenderError, match="does not match"):
        fetch(item, tmp_path / "into", lambda _: None)
    assert not (tmp_path / "into" / "file.bin").exists()
    good = Download(src.as_uri(), hashlib.sha256(b"payload").hexdigest(), "file.bin")
    assert fetch(good, tmp_path / "into", lambda _: None).read_bytes() == b"payload"


def test_find_blender_prefers_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("TANGO_BLENDER", str(tmp_path / "blender.exe"))
    assert blender_run.find_blender() == tmp_path / "blender.exe"
    monkeypatch.delenv("TANGO_BLENDER")
    monkeypatch.setenv("TANGO_TOOLS", str(tmp_path / "none"))
    with pytest.raises(BlenderError, match="tango anim setup"):
        blender_run.find_blender()


def test_dancers_wear_shoes_last():
    for role in dancers().values():
        assert "shoes" in role["clothes"][-1] or "booties" in role["clothes"][-1]


def test_rig_metrics_with_extras_load_as_solver_measurements(tmp_path):
    from tango_sergeant.anim.params import load_motion

    path = tmp_path / "rig_metrics.json"
    doc = {"leader": {"leg": 0.86}, "follower": {"leg": 0.78}, "measured": {"leader": {}}}
    path.write_text(json.dumps(doc))
    motion = load_motion(rig_metrics=path)
    assert (motion.rig.leader.leg, motion.rig.follower.leg) == (0.86, 0.78)


def test_a_bake_uses_the_scripts_as_they_were_when_it_started():
    # Blender reads bake.py anew for each clip: an edit during a long bake must not reach it.
    copy = frozen_scripts()
    assert frozen_scripts() == copy and copy != scripts_dir()
    assert (copy / "bake.py").read_bytes() == (scripts_dir() / "bake.py").read_bytes()
