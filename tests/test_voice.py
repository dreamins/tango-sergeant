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
    soft_tail = np.concatenate([core, tone(0.05, 0.5 * 10 ** (-42 / 20))])  # quiet consonant
    kept = dsp.trim_silence(padded(soft_tail, 0.2, 0.2), SR, pad_ms=0)
    assert len(kept) / SR == pytest.approx(0.45, abs=0.012)  # -42 dB tail survives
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
    pad = BUILTIN["call"].pad_ms / 1000
    assert clip.duration == pytest.approx(0.5 / speed + 2 * pad, abs=0.015)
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


def utterance(words: list[float], gap: float = 0.12) -> np.ndarray:
    parts = [np.zeros(int(0.1 * SR), np.float32)]
    for w in words:
        parts += [tone(w), np.zeros(int(gap * SR), np.float32)]
    return np.concatenate(parts)


def test_split_words_cuts_at_pauses():
    x = utterance([0.3, 0.25, 0.4, 0.3])
    parts = dsp.split_words(x, SR, [4, 3, 5, 5], pad_ms=10)
    assert parts is not None and len(parts) == 4
    for p, w in zip(parts, [0.3, 0.25, 0.4, 0.3], strict=True):
        assert len(p) / SR == pytest.approx(w + 0.02, abs=0.015)
        assert abs(p[0]) < 1e-3 and abs(p[-1]) < 1e-3  # faded edges


def test_split_words_rejects_implausible_cuts():
    assert dsp.split_words(utterance([0.3, 0.3]), SR, [1, 1, 1]) is None  # too few pauses
    assert dsp.split_words(utterance([0.1, 0.9]), SR, [10, 1]) is None  # lengths disagree
    assert len(dsp.split_words(utterance([0.3]), SR, [1])) == 1


class SentenceBackend(StubBackend):
    """Fake TTS that speaks each word of a sentence as a tone, with pauses between words."""

    def synth(self, text: str, voice: str, speed: float, lang: str):
        self.calls += 1
        words = text.split()
        parts = [np.zeros(int(0.15 * SR), np.float32)]
        for w in words:
            parts += [tone(0.1 * len(w) / speed), np.zeros(int(0.15 * SR), np.float32)]
        return np.concatenate(parts), SR


def test_group_is_one_synthesis_cut_into_words(tmp_path: Path):
    backend = SentenceBackend()
    store = ClipStore(backend, tmp_path)
    texts = ["FIVE", "SIX", "SEVEN", "EIGHT"]
    clips, fresh = store.get_group(texts, PERSONA, "count")
    assert backend.calls == 1 and fresh == 4
    assert [c.text for c in clips] == texts
    assert clips[2].duration > clips[1].duration  # SEVEN. is longer than SIX.
    for c in clips:
        assert (tmp_path / c.file).exists()
    store.save()
    again, fresh2 = ClipStore(backend, tmp_path).get_group(texts, PERSONA, "count")
    assert fresh2 == 0 and backend.calls == 1 and again == clips


def test_group_falls_back_to_single_words(tmp_path: Path):
    backend = StubBackend()  # one tone for the whole sentence: no pauses to cut at
    store = ClipStore(backend, tmp_path)
    clips, fresh = store.get_group(["BACK", "SIDE"], PERSONA, "call")
    assert len(clips) == 2 and fresh == 2
    assert backend.calls == 3  # the sentence, then each word on its own


def test_texts_with_a_pause_inside_are_not_cut_from_one_sentence(tmp_path: Path):
    # "Left, side" pauses at its comma: a cut at the longest pauses could land mid-call
    backend = SentenceBackend()
    store = ClipStore(backend, tmp_path)
    texts = ["Left, forward", "Right, side", "Left, close"]
    clips, fresh = store.get_group(texts, PERSONA, "call")
    assert [c.text for c in clips] == texts and fresh == 3
    assert backend.calls == 3  # each call on its own, no sentence synthesis
