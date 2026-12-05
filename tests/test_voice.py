from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from tango_sergeant.voice import dsp
from tango_sergeant.voice.personas import BUILTIN, Persona, load_personas
from tango_sergeant.voice.render import ClipStore, clip_key

SR = 24000


def tone(seconds: float, amp: float = 0.5, freq: float = 220.0) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def padded(core: np.ndarray, before: float, after: float) -> np.ndarray:
    return np.concatenate(
        [np.zeros(int(before * SR), np.float32), core, np.zeros(int(after * SR), np.float32)]
    )


class StubBackend:
    """Deterministic fake TTS: a tone whose length depends on the text and speed."""

    name = "stub"

    def __init__(self) -> None:
        self.calls = 0

    def synth(self, text: str, voice: str, speed: float, lang: str):
        self.calls += 1
        return padded(tone(0.1 * len(text) / speed), 0.2, 0.3), SR

    def voices(self) -> list[str]:
        return ["stub_voice"]


PERSONA = Persona(id="p", name="P", voice="stub_voice", prosody=dict(BUILTIN))


def test_trim_removes_silence_and_keeps_pad():
    core = tone(0.4)
    out = dsp.trim_silence(padded(core, 0.3, 0.5), SR, pad_ms=10)
    assert len(out) / SR == pytest.approx(0.4 + 0.02, abs=0.012)
    assert dsp.trim_silence(np.zeros(SR, np.float32), SR).size == 0


def test_compressor_reduces_dynamic_range():
    x = np.concatenate([tone(0.3, 0.05), tone(0.3, 0.9)])
    y = dsp.compress(x, SR, ratio=4.0)
    quiet = np.abs(y[: int(0.3 * SR)]).max()
    loud = np.abs(y[int(0.35 * SR) :]).max()
    assert loud / quiet < 0.9 / 0.05


def test_process_levels_to_peak():
    out = dsp.process(padded(tone(0.3, 0.2), 0.1, 0.1), SR, dsp.Prosody(drive=2.0, peak_db=-1.0))
    assert np.abs(out).max() == pytest.approx(10 ** (-1 / 20), rel=1e-3)


def test_clip_key_depends_on_everything_audible():
    base = clip_key("BACK!", PERSONA, "call", "stub")
    assert base == clip_key("BACK!", PERSONA, "call", "stub")
    assert base != clip_key("SIDE!", PERSONA, "call", "stub")
    assert base != clip_key("BACK!", PERSONA, "explain", "stub")
    assert base != clip_key("BACK!", PERSONA, "call", "other")
    louder = Persona(
        id="p", name="P", voice="stub_voice", prosody={**BUILTIN, "call": dsp.Prosody(peak_db=0)}
    )
    assert base != clip_key("BACK!", louder, "call", "stub")


def test_store_renders_once_and_records_audible_duration(tmp_path: Path):
    backend = StubBackend()
    store = ClipStore(backend, tmp_path)
    clip, fresh = store.get("BACK!", PERSONA, "call")
    assert fresh and backend.calls == 1
    speed = BUILTIN["call"].speed
    assert clip.duration == pytest.approx(0.5 / speed + 0.02, abs=0.015)
    audio, sr = sf.read(str(tmp_path / clip.file), dtype="float32")
    assert sr == SR and len(audio) / sr == pytest.approx(clip.duration, abs=0.01)
    store.save()

    again = ClipStore(backend, tmp_path)
    clip2, fresh2 = again.get("BACK!", PERSONA, "call")
    assert not fresh2 and backend.calls == 1 and clip2 == clip


def test_personas_merge_defaults_and_overrides(tmp_path: Path):
    path = tmp_path / "personas.yaml"
    path.write_text(
        "defaults:\n  call: {speed: 1.2}\n"
        "personas:\n  x:\n    voice: v1\n    prosody:\n      call: {drive: 3.0}\n"
        "    lines:\n      praise: [Good.]\n",
        encoding="utf-8",
    )
    x = load_personas(path)["x"]
    call = x.for_kind("call")
    assert (call.speed, call.drive, call.peak_db) == (1.2, 3.0, BUILTIN["call"].peak_db)
    assert x.for_kind("explain") == BUILTIN["explain"]
    assert x.lines == {"praise": ["Good."]}
    with pytest.raises(ValueError):
        x.for_kind("whisper")


def test_repo_personas_file_loads():
    personas = load_personas(Path(__file__).parent.parent / "choreo" / "personas.yaml")
    assert {"sergei", "ilona", "marco", "ana", "sarge"} <= set(personas)
    assert all(p.voice for p in personas.values())


def test_repo_line_banks_are_complete():
    personas = load_personas(Path(__file__).parent.parent / "choreo" / "personas.yaml")
    for p in personas.values():
        for category in ("between_reps", "correction", "praise"):
            bank = p.lines.get(category, [])
            assert len(bank) >= 30, (p.id, category, len(bank))
            assert len(set(bank)) == len(bank), (p.id, category)
        assert len(p.lines.get("free", [])) >= 8, p.id
