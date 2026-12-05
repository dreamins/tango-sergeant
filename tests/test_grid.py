import numpy as np
import pytest

from tango_sergeant import audio
from tango_sergeant.grid import (
    PHRASE_LEN,
    Activations,
    bar_downbeats,
    build_grid,
    departures,
    double,
    fit_counts,
    free_spans,
    halve,
    in_spans,
    music_start,
    normalise,
    phase_changes,
    phrase_starts,
    regularise,
    section_starts,
    segmented_phrases,
    tempo_of,
    verdict,
)


def clicks(tempo: float, n: int, start: float = 0.0) -> np.ndarray:
    return start + np.arange(n) * 60.0 / tempo


def test_tempo():
    assert tempo_of(clicks(120, 50)) == pytest.approx(120)


def test_double_inserts_midpoints():
    out = double(np.array([0.0, 1.0, 2.0]))
    assert out.tolist() == [0.0, 0.5, 1.0, 1.5, 2.0]


def test_halve_keeps_the_half_with_downbeats():
    beats = clicks(240, 32)
    downbeats = beats[1::8]
    out = halve(beats, downbeats)
    assert tempo_of(out) == pytest.approx(120)
    assert set(np.round(downbeats, 6)) <= set(np.round(out, 6))


@pytest.mark.parametrize("raw_tempo", [60, 120, 240])
def test_auto_normalises_to_one_octave(raw_tempo):
    beats = clicks(raw_tempo, 64)
    assert tempo_of(normalise(beats, beats[::4])) == pytest.approx(120)


def test_manual_modes():
    beats = clicks(120, 64)
    assert tempo_of(normalise(beats, beats[::4], "keep")) == pytest.approx(120)
    assert tempo_of(normalise(beats, beats[::4], "double")) == pytest.approx(240)
    assert tempo_of(normalise(beats, beats[::4], "half")) == pytest.approx(60)
    with pytest.raises(ValueError):
        normalise(beats, beats[::4], "sideways")  # type: ignore[arg-type]


def test_regularise_fills_a_half_time_stretch():
    counts = clicks(120, 80)
    # The tracker follows the walking pulse for 20 counts in the middle.
    raw = np.concatenate([counts[:30], counts[30:50:2], counts[50:]])
    fixed = regularise(raw)
    assert len(fixed) == len(counts)
    assert np.allclose(fixed, counts)


def test_regularise_removes_a_spurious_beat():
    counts = clicks(120, 40)
    raw = np.sort(np.append(counts, counts[17] + 0.12))
    assert np.allclose(regularise(raw), counts)


def test_regularise_follows_slow_tempo_drift():
    intervals = np.linspace(0.48, 0.56, 60)  # gradual ritardando
    counts = np.concatenate([[0.0], np.cumsum(intervals)])
    assert np.allclose(regularise(counts), counts)


def test_phrase_phase_is_a_majority_vote():
    counts = clicks(120, 64)
    downbeats = np.append(counts[2::4], counts[5])  # one misplaced downbeat early on
    downbeats.sort()
    assert phrase_starts(counts, downbeats, 0.0)[0] == pytest.approx(counts[2])


def test_phase_change_is_located():
    counts = clicks(120, 96)
    # Downbeats every 4 counts, but one count is "lost" at count 50: phase moves by 1.
    downbeats = np.concatenate([counts[0:50:4], counts[53::4]])
    changes = phase_changes(counts, downbeats)
    assert len(changes) == 1
    assert 24.0 <= changes[0] <= 30.0


def test_steady_grid_has_no_phase_change():
    counts = clicks(120, 96)
    assert phase_changes(counts, counts[1::4]) == []


FPS = 50


def confidence(times: np.ndarray, n_frames: int, height: float = 1.0) -> np.ndarray:
    """Synthetic beat confidence: narrow peaks at the given times."""
    curve = np.full(n_frames, 0.02)
    frames = np.arange(n_frames) / FPS
    for t in times:
        curve = np.maximum(curve, height * np.exp(-0.5 * ((frames - t) / 0.02) ** 2))
    return curve


def test_fit_counts_follows_clean_peaks():
    truth = clicks(120, 60, start=1.0)
    fitted = fit_counts(confidence(truth, 32 * FPS), FPS, period=0.5)
    inside = fitted[(fitted >= truth[0] - 0.01) & (fitted <= truth[-1] + 0.01)]
    assert len(inside) == len(truth)
    assert np.max(np.abs(inside - truth)) < 0.012


def test_fit_counts_keeps_phase_through_an_ambiguous_passage():
    truth = clicks(120, 80, start=1.0)
    # From count 30 to 45 the music is legato: weak peaks on the beat, slightly
    # stronger ones half a count off (what the tracker latched onto).
    strong = np.concatenate([truth[:30], truth[45:]])
    curve = confidence(strong, 42 * FPS)
    curve = np.maximum(curve, confidence(truth[30:45], 42 * FPS, height=0.3))
    curve = np.maximum(curve, confidence(truth[30:45] + 0.25, 42 * FPS, height=0.4))
    fitted = fit_counts(curve, FPS, period=0.5)
    middle = fitted[(fitted > truth[30] - 0.1) & (fitted < truth[44] + 0.1)]
    assert len(middle) == 15
    assert np.max(np.abs(middle - truth[30:45])) < 0.03


def test_fit_counts_bridges_a_gap_in_confidence():
    truth = clicks(120, 60, start=1.0)
    curve = confidence(np.concatenate([truth[:20], truth[32:]]), 32 * FPS)
    fitted = fit_counts(curve, FPS, period=0.5)
    gap = fitted[(fitted > truth[19] + 0.1) & (fitted < truth[32] - 0.1)]
    assert len(gap) == 12


def test_bar_downbeats_pick_the_most_confident_count():
    counts = clicks(120, 16, start=1.0)
    db = confidence(counts[1::4], 10 * FPS)
    assert np.allclose(bar_downbeats(counts, db, FPS), counts[1::4])


def test_departures():
    counts = clicks(120, 20)
    raw = np.concatenate([counts[:8], counts[14:]])
    assert departures(counts, raw) == [(counts[8], counts[13])]
    assert departures(counts, counts) == []


@pytest.mark.parametrize(
    ("steadiness", "agreement", "free_fraction", "has_bars", "expected"),
    [
        (0.03, 0.88, 0.0, True, "good"),
        (0.03, 0.65, 0.0, True, "check"),
        (0.03, 0.88, 0.1, True, "check"),
        (0.03, 0.88, 0.0, False, "check"),
        (0.03, 0.41, 0.0, True, "avoid"),
        (0.03, 0.88, 0.4, True, "avoid"),
        (0.12, 0.88, 0.0, True, "avoid"),
    ],
)
def test_verdict(steadiness, agreement, free_fraction, has_bars, expected):
    assert verdict(steadiness, agreement, free_fraction, has_bars) == expected


def test_free_spans_widen_to_phrases_and_merge():
    phrases = np.arange(0.0, 64.0, 4.0)
    spans = free_spans([(9.0, 9.5), (13.0, 14.0), (40.2, 41.0)], phrases, end=64.0)
    assert spans == [(8.0, 16.0), (40.0, 44.0)]
    assert free_spans([(62.0, 63.0)], phrases, end=64.0) == [(60.0, 64.0)]
    assert free_spans([], phrases, end=64.0) == []


def test_free_spans_one_phrase_apart_are_merged():
    phrases = np.arange(0.0, 64.0, 4.0)
    # Two passages with a single drillable phrase (24-28) between them.
    passages = [(17.0, 23.0), (29.0, 31.0)]
    assert free_spans(passages, phrases, 64.0) == [(16.0, 24.0), (28.0, 32.0)]
    assert free_spans(passages, phrases, 64.0, min_gap=8.0) == [(16.0, 32.0)]
    # Two phrases apart is enough room to drill: kept separate.
    assert free_spans([(17.0, 23.0), (33.0, 35.0)], phrases, 64.0, min_gap=8.0) == [
        (16.0, 24.0),
        (32.0, 36.0),
    ]


def test_free_spans_absorb_short_stretches_at_the_edges():
    phrases = np.arange(0.0, 64.0, 4.0)
    # One phrase before the first span and one after the last: both absorbed.
    spans = free_spans([(5.0, 7.0), (57.0, 59.0)], phrases, 64.0, min_gap=8.0, begin=0.0)
    assert spans == [(0.0, 8.0), (56.0, 64.0)]
    # Two phrases of room at the start: kept.
    assert free_spans([(9.0, 11.0)], phrases, 64.0, min_gap=8.0, begin=0.0) == [(8.0, 12.0)]


def test_in_spans():
    mask = in_spans(np.array([1.0, 2.0, 3.0, 4.0]), [(2.0, 4.0)])
    assert mask.tolist() == [False, True, True, False]


def test_build_grid_marks_free_spans_where_grid_leaves_tracker():
    truth = clicks(120, 96, start=1.0)
    act_beat = confidence(truth, 52 * FPS)
    # The tracker's own picks wander off the grid for a few counts in the middle.
    raw = np.concatenate([truth[:40], truth[40:46] + 0.2, truth[46:]])
    act = Activations(act_beat, confidence(truth[::4], 52 * FPS), FPS)
    times = np.arange(52 * 20) * 0.05
    grid = build_grid(raw, truth[::4], times, np.ones_like(times), act=act)
    assert len(grid.free) == 1
    a, b = grid.free[0]
    assert a <= truth[40] and b > truth[45]
    assert a in grid.phrases and (b in grid.phrases or b == grid.beats[-1])
    assert grid.quality["verdict"] == "check"
    manual = build_grid(
        truth, truth[::4], times, np.ones_like(times), act=act, manual_free=[(30.0, 31.0)]
    )
    assert len(manual.free) == 1 and manual.free[0][0] <= 30.0 < manual.free[0][1]


def test_each_segment_between_passages_has_its_own_phrase_phase():
    counts = clicks(120, 96)
    # Bars on count 1 before a passage at counts 30-36, on count 3 after it.
    downbeats = np.concatenate([counts[1:30:4], counts[39::4]])
    passage = [(float(counts[30]), float(counts[36]))]
    phrases, agreement, changes = segmented_phrases(counts, downbeats, passage, 0.0)
    before = phrases[phrases < counts[30]]
    after = phrases[phrases > counts[36]]
    assert before[0] == pytest.approx(counts[1])
    assert after[0] == pytest.approx(counts[39])
    assert agreement == pytest.approx(1.0)
    assert changes == []
    # A single song-wide vote would misplace one of the two segments.
    whole = phrase_starts(counts, downbeats, 0.0)
    assert not (np.isclose(whole, counts[1]).any() and np.isclose(whole, counts[39]).any())


def test_phrase_anchor_overrides_the_vote_in_its_segment_only():
    counts = clicks(120, 96)
    downbeats = counts[1::4]
    passage = [(float(counts[30]), float(counts[36]))]
    phrases, _, _ = segmented_phrases(
        counts, downbeats, passage, 0.0, anchors=[float(counts[5]) + 0.1]
    )
    assert phrases[0] == pytest.approx(counts[5])
    after = phrases[phrases > counts[36]]
    assert (np.round((after - counts[1]) / 0.5) % 4 == 0).all()  # still on the voted bar


def test_check_render_is_silent_in_free_spans_with_edge_tones():
    sr = 8000
    silence = np.zeros((sr * 6, 2), dtype=np.float32)
    counts = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0]
    out = audio.render_check(silence, sr, counts, phrases=[0.5], free=[[2.0, 4.0]])
    assert np.abs(out[int(1.0 * sr) : int(1.05 * sr)]).max() > 0  # click before
    assert np.abs(out[int(2.0 * sr) : int(2.3 * sr)]).max() > 0  # entry tone
    assert np.abs(out[int(2.5 * sr) : int(3.5 * sr)]).max() == 0  # no clicks inside
    assert np.abs(out[int(3.6 * sr) : int(3.9 * sr)]).max() > 0  # resume tone
    assert np.abs(out[int(4.0 * sr) : int(4.05 * sr)]).max() > 0  # click after


def test_music_start_skips_silence():
    times = np.arange(100) * 0.05
    env = np.where(times < 2.0, 0.0, 1.0)
    assert music_start(times, env) == pytest.approx(2.0)


def test_phrases_anchor_on_first_downbeat_after_start():
    counts = clicks(120, 64)
    downbeats = counts[2::4]
    phrases = phrase_starts(counts, downbeats, start_time=0.0)
    assert phrases[0] == pytest.approx(counts[2])
    assert np.allclose(np.diff(phrases), PHRASE_LEN * 0.5)


def test_phrase_shift_moves_anchor_and_wraps():
    counts = clicks(120, 64)
    downbeats = counts[::4]
    assert phrase_starts(counts, downbeats, 0.0, shift=3)[0] == pytest.approx(counts[3])
    assert phrase_starts(counts, downbeats, 0.0, shift=-1)[0] == pytest.approx(counts[7])
    assert phrase_starts(counts, downbeats, 0.0, shift=8)[0] == pytest.approx(counts[0])


def test_phrases_without_downbeats_start_on_first_count():
    counts = clicks(120, 32, start=1.0)
    assert phrase_starts(counts, np.array([]), 0.0)[0] == pytest.approx(1.0)


def test_sections_mark_energy_change():
    counts = clicks(120, 96)
    phrases = counts[::PHRASE_LEN]
    times = np.arange(int(counts[-1] / 0.05)) * 0.05
    env = np.where(times < phrases[6], 0.2, 1.0)
    sections = section_starts(phrases, times, env)
    assert sections.tolist() == pytest.approx([phrases[0], phrases[6]])


def test_build_grid_end_to_end():
    raw = clicks(60, 40, start=1.0)  # tracker locked onto the walking pulse
    times = np.arange(900) * 0.05
    env = np.where(times < 1.0, 0.0, 1.0)
    grid = build_grid(raw, raw[::2], times, env)
    assert grid.tempo == pytest.approx(120)
    assert grid.phrases[0] == pytest.approx(1.0)
    assert set(grid.phrases) <= set(grid.beats)
    assert grid.sections[0] == grid.phrases[0]


def test_check_render_puts_clicks_on_counts():
    sr = 8000
    silence = np.zeros((sr * 2, 2), dtype=np.float32)
    out = audio.render_check(silence, sr, counts=[0.5, 1.0], phrases=[1.0])
    assert out.shape == silence.shape
    assert np.abs(out[: int(0.5 * sr) - 1]).max() == 0
    count_peak = np.abs(out[int(0.5 * sr) : int(0.6 * sr)]).max()
    phrase_peak = np.abs(out[int(1.0 * sr) : int(1.1 * sr)]).max()
    assert 0 < count_peak < phrase_peak


def test_rms_envelope():
    sr = 1000
    x = np.concatenate([np.zeros(sr), np.ones(sr)]).astype(np.float32)[:, None]
    times, env = audio.rms_envelope(x, sr, hop=0.1)
    assert len(times) == 20
    assert env[:10].max() == 0 and env[10:].min() == pytest.approx(1.0)
