import shutil
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from tango_sergeant.cli import app

FIXTURES = Path(__file__).parent / "fixtures" / "choreo"
runner = CliRunner()


@pytest.fixture
def choreo_env(tmp_path: Path, monkeypatch) -> Path:
    for name in ("figures.yaml", "drills.yaml"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    monkeypatch.setenv("TANGO_CHOREO", str(tmp_path))
    return tmp_path


def test_check_passes_on_valid_library(choreo_env):
    result = runner.invoke(app, ["choreo", "check"])
    assert result.exit_code == 0, result.output
    assert "0 errors" in result.output


def test_check_fails_on_errors(choreo_env):
    drills = choreo_env / "drills.yaml"
    data = yaml.safe_load(drills.read_text(encoding="utf-8"))
    data["sequences"]["basic"]["items"].pop()  # drop the weight change after closing
    drills.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    result = runner.invoke(app, ["choreo", "check"])
    assert result.exit_code == 1
    assert "closing must be followed by change" in result.output


def test_show_pads_to_the_phrase(choreo_env):
    result = runner.invoke(app, ["choreo", "show", "basic"])
    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert lines[-1].split()[0] == "16" and "WAIT" in lines[-1]


def test_show_unknown_sequence(choreo_env):
    result = runner.invoke(app, ["choreo", "show", "nope"])
    assert result.exit_code == 1


def test_footwork_sheet(choreo_env, tmp_path: Path):
    target = tmp_path / "sheet.html"
    result = runner.invoke(app, ["footwork-sheet", "--out", str(target)])
    assert result.exit_code == 0, result.output
    assert "Footwork to verify" in target.read_text(encoding="utf-8")
