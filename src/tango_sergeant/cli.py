"""Tango Sergeant command line.

Typical flow for a new recording:

  tango search "di sarli bahia blanca"   # pick a video id
  tango track add <id>                    # download, build grid, write check.mp3, register
  (listen to out/<id>/check.mp3; fix with `tango beats <id> --shift/--mode` if needed)
  tango track approve <id>
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

import numpy as np
import soundfile as sf
import typer

from . import audio, choreo, encode, fetch, sync, tracks
from . import beats as beats_mod
from . import compile as compile_mod
from .choreo.load import LoadError
from .choreo.sheet import describe, render_sheet
from .grid import PHRASE_LEN, Grid
from .paths import out_dir, track_dir
from .voice.personas import load_personas, personas_path

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
track_app = typer.Typer(
    no_args_is_help=True, help="Manage the track registry (choreo/tracks.yaml)."
)
app.add_typer(track_app, name="track")

ModeOption = Annotated[
    str | None, typer.Option(help="auto | keep | half | double. Saved per track.")
]
ShiftOption = Annotated[
    int | None, typer.Option(help="Move phrase starts by N counts. Saved per track.")
]
FreeOption = Annotated[
    list[str] | None,
    typer.Option(
        "--free",
        help="Mark a passage free, as START-END seconds (repeatable). Saved per track; "
        "widened to whole phrases.",
    ),
]
ClearFreeOption = Annotated[
    bool, typer.Option("--clear-free", help="Forget passages marked free by hand.")
]
PhraseAtOption = Annotated[
    list[float] | None,
    typer.Option(
        "--phrase-at",
        help="A time (seconds) where you hear a phrase start: phrases in that stretch of the "
        "song snap to it (repeatable, one per stretch between free spans). Saved per track.",
    ),
]
ClearPhraseAtOption = Annotated[
    bool, typer.Option("--clear-phrase-at", help="Forget phrase starts marked by hand.")
]


def _parse_spans(values: list[str] | None) -> list[tuple[float, float]] | None:
    if not values:
        return None
    spans = []
    for value in values:
        try:
            a, b = (float(x) for x in value.split("-"))
        except ValueError as exc:
            raise _fail(f"--free expects START-END in seconds, got {value!r}") from exc
        if b <= a:
            raise _fail(f"--free span ends before it starts: {value!r}")
        spans.append((a, b))
    return spans


def _fail(message: str) -> typer.Exit:
    typer.secho(message, fg=typer.colors.RED, err=True)
    return typer.Exit(1)


def _report(grid: Grid) -> None:
    if not grid.phrases:
        typer.echo(f"{grid.tempo:.1f} counts/min, no phrases found")
        return
    q = grid.quality
    typer.echo(
        f"{grid.tempo:.1f} counts/min ({grid.tempo / 2:.1f} walking steps/min), "
        f"{len(grid.beats)} counts, {len(grid.phrases)} phrases of {PHRASE_LEN}, "
        f"{len(grid.sections)} sections, first phrase at {grid.phrases[0]:.2f} s"
    )
    if q:
        colours = {"good": typer.colors.GREEN, "check": typer.colors.YELLOW}
        v = q.get("verdict", "?")
        free_s = sum(b - a for a, b in grid.free)
        typer.echo(
            f"steadiness {q['steadiness']:.1%}, bar agreement {q['bar_agreement']:.0%}, "
            f"{len(grid.free)} free spans ({free_s:.0f} s, {q.get('free_fraction', 0):.0%})"
        )
        typer.secho(f"suitable for drilling: {v}", fg=colours.get(v, typer.colors.RED), bold=True)
        for warning in q.get("warnings", []):
            typer.secho(f"  ! {warning}", fg=typer.colors.YELLOW)


def _analyse(
    track_id: str,
    mode: str | None,
    shift: int | None,
    free: list[str] | None = None,
    clear_free: bool = False,
    phrase_at: list[float] | None = None,
    clear_phrase_at: bool = False,
) -> Grid:
    if mode is not None and mode not in ("auto", "keep", "half", "double"):
        raise _fail(f"unknown mode: {mode}")
    spans = _parse_spans(free)
    try:
        grid = beats_mod.analyse(
            track_dir(track_id),
            mode,  # type: ignore[arg-type]
            shift,
            add_free=spans,
            clear_free=clear_free,
            phrase_at=phrase_at,
            clear_phrase_at=clear_phrase_at,
        )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    _report(grid)
    return grid


def _write_check(track_id: str) -> Path:
    directory = track_dir(track_id)
    try:
        grid = beats_mod.load_grid(directory)
        signal, sr = audio.load(directory / beats_mod.SOURCE)
    except (ValueError, FileNotFoundError) as exc:
        raise _fail(str(exc)) from exc
    target = directory / "check.mp3"
    partial = directory / "check.partial.mp3"
    # The clicks are mixed into the same file, so MP3 encoder delay cannot misalign them.
    mix = audio.render_check(signal, sr, grid.beats, grid.phrases, grid.free)
    sf.write(str(partial), mix, sr, format="MP3", subtype="MPEG_LAYER_III")
    for stale in directory.glob("check-*.mp3"):  # copies from earlier locked writes
        if _unlocked(stale):
            stale.unlink(missing_ok=True)
    try:
        partial.replace(target)
    except PermissionError:
        # The old file is open in a player (Windows locks it): write a fresh copy beside it.
        n = 1
        while (directory / f"check-{n}.mp3").exists():
            n += 1
        target = directory / f"check-{n}.mp3"
        partial.replace(target)
        typer.secho(
            "check.mp3 is open in another program; wrote a fresh copy instead",
            fg=typer.colors.YELLOW,
        )
    (directory / "check.wav").unlink(missing_ok=True)
    return target


def _unlocked(path: Path) -> bool:
    try:
        with path.open("r+b"):
            return True
    except PermissionError:
        return False


def _register(track_id: str, grid: Grid) -> tracks.Track | None:
    """Add a track to the registry, or update its measurements."""
    meta_path = track_dir(track_id) / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return tracks.upsert(
        tracks.Track(
            id=track_id,
            title=meta.get("title", ""),
            duration=meta.get("duration"),
            tempo=grid.tempo,
            verdict=grid.quality.get("verdict", ""),
            warnings=list(grid.quality.get("warnings", [])),
        )
    )


def _is_registered(track_id: str) -> bool:
    return any(t.id == track_id for t in tracks.load())


@app.command()
def search(query: str, limit: Annotated[int, typer.Option("--limit", "-n")] = 5) -> None:
    """List candidate videos for a query. Nothing is downloaded."""
    try:
        candidates = fetch.search(query, limit)
    except subprocess.CalledProcessError as exc:
        raise _fail(f"search failed: {exc.stderr.strip()[-500:]}") from exc
    for c in candidates:
        minutes = f"{int(c.duration // 60)}:{int(c.duration % 60):02d}" if c.duration else "?"
        typer.echo(
            f"https://www.youtube.com/watch?v={c.id}  {minutes:>6}  {c.title}  [{c.channel or '?'}]"
        )


@app.command("fetch")
def fetch_cmd(video_id: str) -> None:
    """Download a video's audio into the output directory."""
    try:
        meta = fetch.download(video_id, track_dir(video_id))
    except (ValueError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    except subprocess.CalledProcessError as exc:
        raise _fail(f"download failed: {exc.stderr.strip()[-500:]}") from exc
    typer.echo(f"{meta['id']}  {meta['title']}  ({meta['duration']} s)")


ref_app = typer.Typer(
    no_args_is_help=True,
    help="Study a dance lesson video: download it, then read it as timestamped contact sheets.",
)
app.add_typer(ref_app, name="ref")


@ref_app.command("fetch")
def ref_fetch(
    video_id: str,
    height: Annotated[int, typer.Option(help="Highest resolution, pixels.")] = 480,
) -> None:
    """Download a lesson video into out/ref/<id>/ (count it with `tango fetch` and `tango
    beats` on the same id)."""
    from .reference import ref_dir

    try:
        meta = fetch.download_video(video_id, ref_dir(video_id), height)
    except (ValueError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    except subprocess.CalledProcessError as exc:
        raise _fail(f"download failed: {exc.stderr.strip()[-500:]}") from exc
    typer.echo(
        f"{meta['id']}  {meta['title']}  [{meta['channel']}]  {meta['duration']} s, "
        f"{meta['height']}p {meta['fps']} fps, {meta['bytes'] / 1e6:.1f} MB"
    )


@ref_app.command("captions")
def ref_captions(
    video_ids: Annotated[list[str], typer.Argument(help="One or more lesson video ids.")],
    pause: Annotated[float, typer.Option(help="Seconds between two requests.")] = 20.0,
    retries: Annotated[int, typer.Option(help="Rounds of asking again for refused ones.")] = 3,
    again: Annotated[bool, typer.Option(help="Fetch even those already fetched.")] = False,
) -> None:
    """What the teacher says in lesson videos, as text with timestamps (YouTube's captions, or
    its automatic speech-to-text), into out/ref/<id>/captions.<lang>.txt. Several at once go
    one at a time with a pause between, skip those already fetched, and ask again later for
    those the host refused (it refuses many requests in a row). For study only: never
    committed or published."""
    import time

    from .reference import ref_dir

    def fetched(vid: str) -> bool:
        if again:
            return False
        if not any(ref_dir(vid).glob("captions.*.txt")):
            fetch.captions_text(ref_dir(vid))  # downloaded before, never turned into text
        return any(ref_dir(vid).glob("captions.*.txt"))

    try:
        todo = list(dict.fromkeys(v for v in video_ids if not fetched(v)))
    except ValueError as exc:
        raise _fail(str(exc)) from exc
    for vid in sorted(set(video_ids) - set(todo)):
        typer.echo(f"{vid}: already fetched")
    missing: dict[str, str] = {}  # no captions at all: asking again will not help
    wait = pause
    for round_ in range(retries + 1):
        refused: dict[str, str] = {}
        for n, vid in enumerate(todo):
            if n or round_:
                time.sleep(wait)
            try:
                files = fetch.download_captions(vid, ref_dir(vid))
            except RuntimeError as exc:
                missing[vid] = str(exc)
                typer.echo(f"{vid}: {exc}")
                continue
            except subprocess.CalledProcessError as exc:
                said = (exc.stderr or "").strip().splitlines()
                refused[vid] = said[-1][:200] if said else f"exit {exc.returncode}"
                typer.echo(f"{vid}: refused ({refused[vid]})")
                continue
            for f in files:
                lines = f.read_text(encoding="utf-8").count("\n")
                typer.echo(f"wrote {f.as_posix()} ({lines} lines)")
        todo = list(refused)
        if not todo:
            break
        wait = pause * 3 ** (round_ + 1)
        if round_ < retries:
            typer.echo(f"{len(todo)} refused: asking again in {wait:.0f} s, then one by one")
    if todo or missing:
        raise _fail(
            f"{len(todo)} refused after {retries} rounds ({', '.join(todo) or 'none'}); "
            f"{len(missing)} without captions ({', '.join(missing) or 'none'})"
        )


@ref_app.command("channel")
def ref_channel(
    source: Annotated[
        str, typer.Argument(help="The channel's id (UC...) or handle (@name), or any video of it.")
    ],
    match: Annotated[
        str | None, typer.Option(help="Only titles matching this (a regex, case ignored).")
    ] = None,
) -> None:
    """List every upload of a lesson channel, to find its lessons on a figure, into
    out/ref/channels/<channel>.tsv (id, seconds, title). For study only: never committed or
    published."""
    import re

    from .paths import out_dir

    try:
        if source.startswith(("@", "UC")) and len(source) != 11:
            channel = name = source
        else:
            channel, name = fetch.channel_of(source)
        videos = fetch.channel_videos(channel)
        pattern = re.compile(match, re.IGNORECASE) if match else None
    except (ValueError, RuntimeError, re.error) as exc:
        raise _fail(str(exc)) from exc
    except subprocess.CalledProcessError as exc:
        raise _fail(f"listing failed: {exc.stderr.strip()[-500:]}") from exc
    table = out_dir() / "ref" / "channels" / f"{channel}.tsv"
    table.parent.mkdir(parents=True, exist_ok=True)
    rows = [f"{v.id}\t{v.duration or ''}\t{v.title}" for v in videos]
    table.write_text("id\tseconds\ttitle\n" + "\n".join(rows) + "\n", encoding="utf-8")
    shown = [v for v in videos if pattern is None or pattern.search(v.title)]
    for v in shown:
        secs = f"{v.duration:.0f}" if v.duration else "?"
        typer.echo(f"{v.id}  {secs:>5} s  {v.title}")
    typer.echo(f"{len(shown)} of {len(videos)} videos of {name}; all in {table.as_posix()}")


@ref_app.command("sheet")
def ref_sheet(
    video_id: str,
    start: Annotated[float, typer.Option(help="Seconds into the video.")] = 0.0,
    duration: Annotated[float, typer.Option(help="Seconds.")] = 6.0,
    fps: Annotated[float, typer.Option(help="Frames a second.")] = 2.0,
    feet: Annotated[bool, typer.Option(help="The lower half of the frame, unscaled.")] = False,
    columns: Annotated[int, typer.Option(help="Frames across a sheet.")] = 4,
    rows: Annotated[int, typer.Option(help="Frames down a sheet.")] = 3,
    crop: Annotated[
        str | None,
        typer.Option(help="x:y:w:h in the video's pixels: that region, 640 px wide (hands, grip)."),
    ] = None,
    name: Annotated[str | None, typer.Option(help="Sheet file stem.")] = None,
) -> None:
    """Write timestamped contact sheets to out/ref/<id>/sheets/."""
    from .reference import contact_sheet

    try:
        sheets = contact_sheet(
            video_id, start, duration, fps, feet, columns, rows, name=name, crop=crop
        )
    except (ValueError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    except subprocess.CalledProcessError as exc:
        raise _fail(f"ffmpeg failed: {exc.stderr.strip()[-500:]}") from exc
    for sheet in sheets:
        typer.echo(sheet)


@app.command()
def beats(
    track_id: str,
    mode: ModeOption = None,
    shift: ShiftOption = None,
    free: FreeOption = None,
    clear_free: ClearFreeOption = False,
    phrase_at: PhraseAtOption = None,
    clear_phrase_at: ClearPhraseAtOption = False,
) -> None:
    """Detect the count grid, write beats.json and report its quality.

    For a registered track this also rewrites check.mp3 and updates the registry.
    """
    grid = _analyse(track_id, mode, shift, free, clear_free, phrase_at, clear_phrase_at)
    if _is_registered(track_id):
        _register(track_id, grid)
        typer.echo(f"wrote {_write_check(track_id).as_posix()}")


@app.command()
def check(track_id: str) -> None:
    """Write check.mp3: the music with clicks on counts and phrase starts.

    Free spans have no clicks; a falling tone marks their start, a rising tone the resume point.
    """
    typer.echo(f"wrote {_write_check(track_id).as_posix()}")


@app.command("inspect")
def inspect_cmd(
    track_id: str,
    at: Annotated[float, typer.Option(help="Centre time in seconds.")],
    span: Annotated[float, typer.Option(help="Seconds either side.")] = 4.0,
) -> None:
    """Show tracker beats, repairs and phrase marks around a time, to diagnose a grid by ear."""
    try:
        rows = beats_mod.inspect(track_dir(track_id), max(0.0, at - span), at + span)
    except (ValueError, FileNotFoundError) as exc:
        raise _fail(str(exc)) from exc
    for r in rows:
        interval = f"{r['interval']:.3f}" if r.get("interval") else "     "
        marks = " ".join(m for m in ("downbeat", "phrase") if r.get(m))
        typer.echo(f"{r['time']:8.2f}  {r['kind']:<8}  {interval}  {marks}")


def _encode(track_id: str) -> None:
    try:
        measured = encode.encode_music(track_dir(track_id))
    except (RuntimeError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise _fail(f"encoding failed: {exc}") from exc
    typer.echo(
        f"wrote {(track_dir(track_id) / encode.MUSIC).as_posix()} "
        f"(measured offset {measured:+.2f} ms, limit {encode.MAX_OFFSET_MS:.0f} ms)"
    )


@app.command("encode")
def encode_cmd(track_id: str) -> None:
    """Write music.opus for the app and verify it has no timing offset against the grid."""
    _encode(track_id)


@track_app.command("add")
def track_add(video_id: str, mode: ModeOption = None, shift: ShiftOption = None) -> None:
    """Download, analyse, write check.mp3 and register a track as pending."""
    if not (track_dir(video_id) / beats_mod.SOURCE).exists():
        fetch_cmd(video_id)
    grid = _analyse(video_id, mode, shift)
    entry = _register(video_id, grid)
    _encode(video_id)
    target = _write_check(video_id)
    typer.echo(f"wrote {target.as_posix()}")
    typer.echo(
        f"registered as {entry.status if entry else 'pending'}. Listen to the check file: low "
        "click = count, high click = phrase start, falling/rising tone = free span start/end. "
        f"Then run `tango track approve {video_id}`, or fix with `tango beats {video_id} "
        "--shift N / --mode ... / --free START-END`."
    )


def _set(track_id: str, status: tracks.Status) -> None:
    try:
        entry = tracks.set_status(track_id, status)
    except KeyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"{entry.id}  {entry.title}: {entry.status}")


@track_app.command("approve")
def track_approve(track_id: str) -> None:
    """Mark a track's grid as checked by ear."""
    _set(track_id, "approved")


@track_app.command("reject")
def track_reject(track_id: str) -> None:
    """Mark a track as unusable for drilling."""
    _set(track_id, "rejected")


@track_app.command("list")
def track_list() -> None:
    """Show the registry, slow to fast."""
    for t in tracks.load():
        tempo = f"{t.tempo:6.1f}" if t.tempo else "     ?"
        flag = f"  ({len(t.warnings)} warnings)" if t.warnings else ""
        typer.echo(f"{t.id}  {tempo}  {t.status:<8}  {t.verdict or '?':<5}  {t.title}{flag}")


choreo_app = typer.Typer(
    no_args_is_help=True, help="Check and inspect choreography (choreo/figures.yaml, drills.yaml)."
)
app.add_typer(choreo_app, name="choreo")


def _library() -> choreo.Library:
    try:
        return choreo.load_library()
    except LoadError as exc:
        raise _fail(str(exc)) from exc


@choreo_app.command("check")
def choreo_check(
    warnings: Annotated[bool, typer.Option(help="Also list incomplete content.")] = False,
) -> None:
    """Validate every figure, sequence and rule. Exits 1 on errors."""
    lib = _library()
    problems = choreo.validate(lib)
    errors = [p for p in problems if p.level == "error"]
    shown = problems if warnings else errors
    for p in shown:
        colour = typer.colors.RED if p.level == "error" else typer.colors.YELLOW
        typer.secho(str(p), fg=colour)
    unverified = sum(1 for f in lib.figures.values() if not f.verified)
    typer.echo(
        f"{len(lib.figures)} figures ({unverified} unverified), {len(lib.sequences)} sequences, "
        f"{len(lib.rules)} rules: {len(errors)} errors, {len(problems) - len(errors)} warnings"
    )
    if errors:
        raise typer.Exit(1)


@choreo_app.command("show")
def choreo_show(
    sequence: str,
    pad: Annotated[bool, typer.Option(help="Pad to the next phrase boundary.")] = True,
) -> None:
    """List a sequence's steps with their counts."""
    lib = _library()
    if sequence not in lib.sequences:
        raise _fail(f"unknown sequence {sequence!r}; known: {', '.join(lib.sequences) or 'none'}")
    try:
        steps = choreo.expand_sequence(lib.sequences[sequence], lib.figures)
    except KeyError as exc:
        raise _fail(f"unknown figure {exc}; run `tango choreo check`") from exc
    if pad:
        steps = choreo.pad_to_phrase(steps)
    for s in steps:
        mark = "" if s.verified else "  [unverified]"
        figure = s.figure or ("padding" if s.padding else "-")
        typer.echo(
            f"{s.start + 1:>3}  {s.step.count}  {figure:<22} "
            f"L: {describe(s.step.leader):<26} F: {describe(s.step.follower):<26} "
            f"{s.step.cue.short}{mark}"
        )


@app.command("footwork-sheet")
def footwork_sheet(
    out: Annotated[Path, typer.Option(help="Where to write the HTML sheet.")] = Path(
        "out/footwork-sheet.html"
    ),
    all_figures: Annotated[
        bool, typer.Option("--all", help="Include figures already verified.")
    ] = False,
) -> None:
    """Write a printable checklist of footwork to confirm with the teacher."""
    lib = _library()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_sheet(lib, include_verified=all_figures), encoding="utf-8")
    typer.echo(f"wrote {out.as_posix()} (open it in a browser and print)")


voice_app = typer.Typer(no_args_is_help=True, help="Render voice clips (choreo/personas.yaml).")
app.add_typer(voice_app, name="voice")

COUNT_IN = ["FIVE", "SIX", "SEVEN", "EIGHT"]
REST_SLOT = 1.9  # seconds a between-rep line can last at 125 counts/min
SAMPLE = [
    ("call_relaxed", "IN"),
    ("call_relaxed", "OUT"),
    ("call_relaxed", "BACK"),
    ("call_relaxed", "SIDE"),
    ("call_relaxed", "CROSS"),
    ("announce", "NEXT: BACK OCHOS. FOUR OF THEM."),
]


def _personas() -> dict:
    found = load_personas()
    if not found:
        raise _fail(f"no personas in {personas_path().as_posix()}")
    return found


def _persona(name: str):
    found = _personas()
    if name not in found:
        raise _fail(f"unknown persona {name!r}; known: {', '.join(found)}")
    return found[name]


def _store():
    from .voice.backend import KokoroBackend
    from .voice.render import ClipStore

    return ClipStore(KokoroBackend())


@voice_app.command("voices")
def voice_voices() -> None:
    """List the available TTS voices."""
    try:
        typer.echo(" ".join(_store().backend.voices()))
    except RuntimeError as exc:
        raise _fail(str(exc)) from exc


@voice_app.command("say")
def voice_say(
    text: str,
    persona: Annotated[str, typer.Option(help="Persona id from personas.yaml.")] = "sergei",
    kind: Annotated[str, typer.Option(help="call | count | announce | line | explain")] = "call",
) -> None:
    """Render one clip and print where it is and how long it lasts."""
    store = _store()
    try:
        clip, fresh = store.get(text, _persona(persona), kind)
    except (RuntimeError, ValueError) as exc:
        raise _fail(str(exc)) from exc
    store.save()
    state = "rendered" if fresh else "cached"
    typer.echo(f"{state}: {(store.root / clip.file).as_posix()}  {clip.duration:.3f} s")


@voice_app.command("render")
def voice_render(
    persona: Annotated[list[str] | None, typer.Option(help="Persona id(s); default: all.")] = None,
) -> None:
    """Render every clip the drills need (cached clips are skipped)."""
    store = _store()
    chosen = [_persona(p) for p in persona] if persona else list(_personas().values())
    lib = _library()
    for p in chosen:
        found: dict = {}
        fresh = 0
        try:
            for seq in lib.sequences.values():
                steps = choreo.pad_to_phrase(choreo.expand_sequence(seq, lib.figures))
                clips, new = compile_mod.collect_clips(store, p, steps, lib)
                found.update(clips)
                fresh += new
            for lines in p.lines.values():
                for line in lines:
                    _, new = store.get(line, p, "line")
                    found[("line", line)] = new
                    fresh += new
        except (RuntimeError, ValueError) as exc:
            raise _fail(str(exc)) from exc
        store.save()
        typer.echo(f"{p.id}: {len(found)} clips ({fresh} rendered now)")
        # The rest slot between repetitions is 4 counts minus the gap: ~1.9 s at 125 counts/min.
        long = [
            (clip.duration, text)
            for text in p.lines.get("between_reps", [])
            for clip in [store.get(text, p, "line")[0]]
            if clip.duration > REST_SLOT
        ]
        if long:
            typer.secho(
                f"  ! {len(long)} between-rep lines exceed {REST_SLOT} s and will only play "
                "on slower tracks: " + "; ".join(f"{t!r} {d:.1f} s" for d, t in sorted(long)[-5:]),
                fg=typer.colors.YELLOW,
            )


@voice_app.command("sample")
def voice_sample(
    out: Annotated[Path, typer.Option(help="Directory for the sample files.")] = Path(
        "out/voice/samples"
    ),
) -> None:
    """Write one MP3 per persona: count-in, calls, an announcement and their lines."""
    store = _store()
    out.mkdir(parents=True, exist_ok=True)
    for p in _personas().values():
        items = SAMPLE + [("line", line) for lines in p.lines.values() for line in lines[:3]]
        parts = []
        sr = 24000
        for kind, text in items:
            clip, _ = store.get(text, p, kind)
            audio, sr = store.decode(clip)
            gap = 0.25 if kind == "count" else 0.6
            parts += [audio, np.zeros(int(gap * sr), dtype=np.float32)]
        store.save()
        target = out / f"{p.id}.mp3"
        sf.write(str(target), np.concatenate(parts), sr, format="MP3", subtype="MPEG_LAYER_III")
        typer.echo(f"wrote {target.as_posix()}  ({p.name}: {p.voice})")


@app.command()
def build(
    track: Annotated[str, typer.Option(help="Track id (see `tango track list`).")],
    drill: Annotated[str, typer.Option(help="Sequence id from drills.yaml.")],
    reps: Annotated[int, typer.Option(min=1, help="Repetitions to place on the track.")] = 4,
    half: Annotated[bool, typer.Option(help="Steps on every other count (half time).")] = False,
    persona: Annotated[
        list[str] | None, typer.Option(help="Persona id(s) to include; default: all.")
    ] = None,
    lead: Annotated[float, typer.Option(help="Seconds between a call's end and its count.")] = (
        compile_mod.DEFAULT_LEAD
    ),
    rest: Annotated[int, typer.Option(min=1, help="Rest phrases between repetitions.")] = 1,
) -> None:
    """Compile a drill onto a track: render the voice clips and write the timeline for the app."""
    directory = track_dir(track)
    try:
        grid = beats_mod.load_grid(directory)
    except (ValueError, FileNotFoundError) as exc:
        raise _fail(str(exc)) from exc
    lib = _library()
    errors = [p for p in choreo.validate(lib) if p.level == "error"]
    if errors:
        raise _fail(
            "choreography has errors; run `tango choreo check`:\n" + "\n".join(map(str, errors))
        )
    if drill not in lib.sequences:
        raise _fail(f"unknown sequence {drill!r}; known: {', '.join(lib.sequences) or 'none'}")
    chosen = {p: _persona(p) for p in persona} if persona else _personas()

    steps = choreo.pad_to_phrase(choreo.expand_sequence(lib.sequences[drill], lib.figures))
    store = _store()
    voices = compile_mod.Voices(personas=chosen)
    for pid, p in chosen.items():
        try:
            voices.clips[pid], _ = compile_mod.collect_clips(store, p, steps, lib)
        except (RuntimeError, ValueError) as exc:
            raise _fail(str(exc)) from exc
    store.save()

    meta_path = directory / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    info = {"id": track, "title": meta.get("title", ""), "music": encode.MUSIC}
    try:
        timeline = compile_mod.compile_drill(
            grid,
            lib,
            drill,
            voices,
            reps=reps,
            half=half,
            lead=lead,
            track=info,
            rest_phrases=rest,
        )
    except compile_mod.CompileError as exc:
        raise _fail(str(exc)) from exc
    target = directory / "drills" / f"{drill}{'-half' if half else ''}.json"
    compile_mod.write_timeline(timeline, target)
    if not (directory / encode.MUSIC).exists():
        _encode(track)
    from .serve import write_index

    write_index()
    _export_figures()
    for warning in timeline["warnings"]:
        typer.secho(f"  ! {warning}", fg=typer.colors.YELLOW)
    d = timeline["drill"]
    typer.echo(
        f"wrote {target.as_posix()}: {d['reps']} reps of {d['counts_per_rep']} counts, "
        f"personas: {', '.join(timeline['personas'])}"
    )


@app.command("transcript")
def transcript_cmd(
    track: Annotated[str, typer.Option(help="Track id.")],
    drill: Annotated[str, typer.Option(help="Sequence id (built with `tango build`).")],
    persona: Annotated[str, typer.Option(help="Persona id.")] = "ana",
    level: Annotated[str, typer.Option(help="L0-L3 for every figure.")] = "L1",
    role: Annotated[str, typer.Option(help="leader or follower")] = "leader",
    half: Annotated[bool, typer.Option(help="Use the half-time build.")] = False,
    out: Annotated[Path | None, typer.Option(help="Write to this file instead.")] = None,
    layer: Annotated[str, typer.Option(help="steps, or torso: the chest cues.")] = "steps",
) -> None:
    """Print what the voice says and the screen shows, count by count, for a built drill."""
    from .transcript import transcript

    path = track_dir(track) / "drills" / f"{drill}{'-half' if half else ''}.json"
    if not path.exists():
        raise _fail(f"no build at {path.as_posix()}; run `tango build` first")
    timeline = json.loads(path.read_text(encoding="utf-8"))
    try:
        text = "\n".join(transcript(timeline, persona, level, role, layer)) + "\n"
    except ValueError as exc:
        raise _fail(str(exc)) from exc
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        typer.echo(f"wrote {out.as_posix()}")
    else:
        typer.echo(text, nl=False)


@app.command()
def preview(
    track: Annotated[str, typer.Option(help="Track id.")],
    drill: Annotated[str, typer.Option(help="Sequence id (built with `tango build`).")],
    persona: Annotated[str, typer.Option(help="Persona id.")] = "sergei",
    level: Annotated[str, typer.Option(help="Familiarity level: L1, L2 or L3.")] = "L1",
    half: Annotated[bool, typer.Option(help="Use the half-time build.")] = False,
    role: Annotated[str, typer.Option(help="leader or follower")] = "leader",
    layer: Annotated[str, typer.Option(help="steps, or torso: the chest cues.")] = "steps",
) -> None:
    """Mix a built drill into an MP3: music ducked under the voice, as the app will play it."""
    from . import mix
    from .voice.render import voice_dir

    directory = track_dir(track)
    path = directory / "drills" / f"{drill}{'-half' if half else ''}.json"
    if not path.exists():
        raise _fail(f"no build at {path.as_posix()}; run `tango build` first")
    timeline = json.loads(path.read_text(encoding="utf-8"))
    try:
        mixed, sr, placed = mix.render(
            timeline,
            directory / beats_mod.SOURCE,
            voice_dir(),
            persona,
            level,
            role=role,
            layer=layer,
        )
    except ValueError as exc:
        raise _fail(str(exc)) from exc
    suffix = "-torso" if layer == "torso" else ""
    target = path.with_name(f"{path.stem}-{persona}-{level}-{role}{suffix}.mp3")
    sf.write(str(target), mixed, sr, format="MP3", subtype="MPEG_LAYER_III")
    kinds = {k: sum(1 for p in placed if p.kind == k) for k in mix.PRIORITY}
    typer.echo(
        f"wrote {target.as_posix()}: "
        + ", ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in kinds.items())
    )


EXPLAIN_PERSONA = "ana"  # SPEC section 8: default voice for L0 explanations


def _export_figures(voice: bool = True) -> Path:
    from . import export

    lib = _library()
    data = export.figure_data(lib)
    if voice:
        found = _personas()
        persona = found.get(EXPLAIN_PERSONA) or next(iter(found.values()))
        try:
            export.add_explain_clips(data, _store(), persona)
        except RuntimeError as exc:
            raise _fail(str(exc)) from exc
    return export.write_figures(data)


@app.command("export")
def export_cmd(
    voice: Annotated[bool, typer.Option(help="Render spoken explanations.")] = True,
) -> None:
    """Write out/figures.json for the app (Glossary, Learn, quiz) with spoken explanations."""
    target = _export_figures(voice)
    typer.echo(f"wrote {target.as_posix()}")


@app.command()
def serve(
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8765,
    host: Annotated[
        str, typer.Option(help="Interface; keep localhost and expose with `tailscale serve`.")
    ] = "127.0.0.1",
    pack: Annotated[
        bool,
        typer.Option(help="Offer the drill pack at /pack/ for the app to download (SPEC 11)."),
    ] = False,
    allow_origin: Annotated[
        list[str] | None,
        typer.Option(
            help="A web page allowed to download the drill pack (also local/allow-origins.txt)."
        ),
    ] = None,
) -> None:
    """Serve the app and the built drills (expose with: tailscale serve --bg <port>)."""
    from . import serve as serve_mod
    from .pack import allowed_origins
    from .paths import out_dir

    index = serve_mod.write_index()
    count = len(json.loads(index.read_text(encoding="utf-8"))["builds"])
    origins = allowed_origins(allow_origin) if pack else set()
    server = serve_mod.make_server(host, port, serve_mod.app_dir(), out_dir(), origins, pack)
    typer.echo(f"serving http://{host}:{port}/ ({count} builds); Ctrl+C to stop")
    if pack:
        typer.echo(f"drill pack at /pack/, for pages from: {', '.join(sorted(origins))}")
        typer.echo(
            "the pack holds your recordings: for your own devices and the partner you dance with; "
            "never a public address"
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


@app.command("pack")
def pack_show(
    files: Annotated[bool, typer.Option(help="List every file in the pack.")] = False,
    file: Annotated[
        bool,
        typer.Option(
            "--file",
            help="Write the pack as one file, out/pack/<name>.tangopack (Add from file).",
        ),
    ] = False,
    drill: Annotated[
        list[str] | None, typer.Option(help="Only this sequence's builds (repeatable).")
    ] = None,
    track: Annotated[
        list[str] | None, typer.Option(help="Only builds on this track (repeatable).")
    ] = None,
    name: Annotated[str, typer.Option(help="The file's name, without .tangopack.")] = "drills",
    site: Annotated[
        bool,
        typer.Option(
            "--site",
            help="Write the full app with every drill and its music as static files, out/site, "
            "for an unlisted HTTPS address of your own (never `tango pages`).",
        ),
    ] = False,
) -> None:
    """Show the drill pack `tango serve --pack` offers: the owner's drills with their music, for
    the app to download onto the owner's own devices (never published). With --file, write it
    as one file to carry to a device that cannot reach the computer."""
    from .apk import ApkError
    from .pack import EXTENSION, allowed_origins, choose, manifest, report, write_file, write_site
    from .paths import out_dir

    if site:
        try:
            dest, build = write_site()
        except ApkError as err:
            typer.echo(f"error: {err}", err=True)
            raise typer.Exit(1) from err
        count = sum(1 for p in dest.rglob("*") if p.is_file())
        typer.echo(f"wrote {dest}: build {build}, {count} files")
        typer.echo(
            "it holds your recordings: an unlisted HTTPS address with directory listing off, "
            "for your own devices, your partner or your teacher; never a public one"
        )
        return
    try:
        m, blobs = manifest()
    except ApkError as err:
        typer.echo(f"error: {err}", err=True)
        raise typer.Exit(1) from err
    m = choose(m, drill, track)
    if not m["builds"]:
        typer.echo("error: no build matches --drill / --track", err=True)
        raise typer.Exit(1)
    typer.echo(
        report(m, {f["sha256"]: blobs[f["sha256"]] for b in m["builds"] for f in b["files"]})
    )
    if file:
        dest = write_file(m, blobs, out_dir() / "pack" / f"{name}{EXTENSION}")
        typer.echo(f"wrote {dest} ({dest.stat().st_size / 2**20:.1f} MB)")
        typer.echo(
            "it holds your recordings: for your own devices and the partner you dance with; "
            "don't share it"
        )
        return
    typer.echo(f"pages that may download it: {', '.join(sorted(allowed_origins()))}")
    if files:
        for b in m["builds"]:
            for f in b["files"]:
                typer.echo(f"  {f['size'] / 1024:8.0f} KB  {f['sha256'][:12]}  {f['path']}")


@app.command()
def screenshots(
    dest: Annotated[Path, typer.Option(help="Where the PNGs go.")] = Path("docs/img"),
) -> None:
    """Screenshots of the app's figure cards for the README (headless Chrome; after `export`)."""
    from .screenshots import SHOTS, capture

    for path, shot in zip(capture(dest), SHOTS, strict=True):
        typer.echo(f"wrote {path.as_posix()}  ({shot.caption})")


apk_app = typer.Typer(
    invoke_without_command=True,
    help="The Android app (SPEC 11): an APK with the drills inside, for your own phone only.",
)
app.add_typer(apk_app, name="apk")


@apk_app.callback()
def apk_build(
    ctx: typer.Context,
    install: Annotated[
        bool, typer.Option(help="Install on the phone attached by USB (adb install -r).")
    ] = False,
    track: Annotated[list[str] | None, typer.Option(help="Only this track (repeatable).")] = None,
    drill: Annotated[list[str] | None, typer.Option(help="Only this drill (repeatable).")] = None,
    persona: Annotated[
        list[str] | None, typer.Option(help="Only this persona (repeatable).")
    ] = None,
    store: Annotated[
        bool,
        typer.Option(
            "--store",
            help="The music-free preview app for Google Play, as out/apk/*.aab (no recordings).",
        ),
    ] = False,
    from_pages: Annotated[
        Path | None,
        typer.Option(
            "--from-pages",
            help="With --store: build from this checkout of the published site (gh-pages) "
            "instead of out/, so Play gets exactly what the site serves (the `play` workflow).",
        ),
    ] = None,
) -> None:
    """Pack the built drills and the app, build and sign out/apk/tango-sergeant.apk; with
    --store, the separate music-free preview app as an app bundle for Google Play."""
    if ctx.invoked_subcommand is not None:
        return
    from . import apk

    try:
        if store and (track or drill or persona):
            raise apk.ApkError(
                "--store holds no drills: --track, --drill and --persona do not apply"
            )
        if from_pages is not None and not store:
            raise apk.ApkError("--from-pages builds the store app: add --store")
        if from_pages is not None:
            content = apk.untag_site(from_pages, out_dir() / "apk" / "site-out")
            pack = apk.collect_store(out=content)
        elif store:
            pack = apk.collect_store()
        else:
            pack = apk.collect(tracks=track, drills=drill, personas=persona)
        typer.echo(apk.report(pack))
        made = apk.make_key(key=apk.STORE_KEY if store else apk.APP_KEY)
        path = apk.build(pack, install=install, log=typer.echo)
    except apk.ApkError as err:
        typer.echo(f"error: {err}", err=True)
        raise typer.Exit(1) from err
    typer.echo(f"wrote {path.as_posix()} ({path.stat().st_size / 2**20:.1f} MB)")
    if store:
        typer.echo("The preview app, without music: for Google Play (internal testing).")
        return
    typer.echo("It holds the recordings: for your own phone only; never upload or share it.")
    if made:
        typer.echo("A new signing key was made: export your progress before installing over.")


@apk_app.command("setup")
def apk_setup(
    accept_licence: Annotated[
        bool,
        typer.Option(
            "--accept-licence", help="You have read the Android SDK licence and accept it."
        ),
    ] = False,
) -> None:
    """Install the JDK, Node and the Android SDK tools into local/tools/apk/ (pinned), make the
    signing key in local/keys/ and the wrapper's packages. Shows the SDK licence until you
    accept it with --accept-licence."""
    from . import apk

    try:
        apk.setup(accept=accept_licence, log=typer.echo)
    except apk.ApkError as err:
        typer.echo(f"error: {err}", err=True)
        raise typer.Exit(1) from err
    typer.echo("ready: `uv run tango apk --install` (USB debugging on) or copy the APK over")


@app.command()
def pages(
    publish: Annotated[
        bool, typer.Option(help="Push the site to the gh-pages branch (GitHub Pages).")
    ] = False,
    without: Annotated[
        list[str] | None,
        typer.Option(help="Leave this clip out (its card shows no 3D) until it passes the checks."),
    ] = None,
) -> None:
    """The public preview without music: stage the app, figures, sequences and the couple into
    out/pages/; with --publish, replace the gh-pages branch with it.

    A publish goes out only when every clip's files come from one solve, the content, motion
    values and code as committed and pushed would solve it the same, and no body bone jumps; it
    then waits until GitHub serves the new build and compares every file with what was staged."""
    from . import pages as site
    from . import release
    from .anim.blender_run import anim_out, rig_metrics
    from .apk import ApkError
    from .paths import out_dir

    dest = out_dir() / "pages"
    try:
        pack = site.collect(without=without or ())
        names = release.clip_names(pack.files)
        problems = release.mixed_clips(anim_out(), names) + release.jumpy_clips(anim_out(), names)
        problems += release.uncleared_clips(anim_out(), names)
        if publish:
            problems = release.unpublished_sources() + problems
            # Solved as the render solves: with the characters' measured sizes.
            metrics = rig_metrics()
            if metrics is None:
                problems.append("no rig metrics: bake the characters first (tango anim setup)")
            else:
                motion = _motion(metrics)
                problems += release.stale_clips(anim_out(), names, _library(), motion)
        for line in problems:
            typer.secho(f"FAIL {line}", fg=typer.colors.RED)
        build = site.stage(pack, dest)
        typer.echo(
            f"staged build {build}: {len(pack.files) + 3} files, {pack.size() / 2**20:.1f} MB, "
            f"{len(pack.figures)} figures, {len(names)} clips, voices: {', '.join(pack.personas)}"
            f"{', without ' + ', '.join(pack.without) if pack.without else ''} -> {dest.as_posix()}"
        )
        if not publish:
            if problems:
                typer.echo(f"{len(problems)} problem(s): --publish would refuse")
            return
        if problems:
            typer.secho(f"not published: {len(problems)} problem(s)", fg=typer.colors.RED)
            raise typer.Exit(1)
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
        site.publish(dest, f"Preview site from {head}, build {build}\n", log=typer.echo)
        wrong = release.verify_live(dest, release.site_url(), build, log=typer.echo)
        for line in wrong:
            typer.secho(f"FAIL live: {line}", fg=typer.colors.RED)
        if wrong:
            raise typer.Exit(1)
        typer.echo(f"live: {release.site_url()} serves build {build}, every file as staged")
    except ApkError as err:
        typer.echo(f"error: {err}", err=True)
        raise typer.Exit(1) from err


anim_app = typer.Typer(
    no_args_is_help=True,
    help="Motion solver (docs/SOLVER.md): footwork to poses for the couple, choreo/motion.yaml.",
)
app.add_typer(anim_app, name="anim")


def _solve_one(lib: choreo.Library, name: str, motion):
    """Solve a sequence or a figure by id, without stopping on errors (they are reported)."""
    from .anim.pose import sample
    from .anim.solve import SolveError, solve_drill, solve_figure

    try:
        if name in lib.sequences:
            couple = solve_drill(lib.sequences[name], lib, motion, strict=False)
        elif name in lib.figures:
            couple = solve_figure(lib.figures[name], motion, strict=False, lib=lib)
        else:
            known = ", ".join([*lib.sequences, *lib.figures])
            raise _fail(f"unknown sequence or figure {name!r}; known: {known}")
    except SolveError as exc:
        raise _fail(str(exc)) from exc
    return couple, sample(couple, motion)


def _motion(rig_metrics: Path | None):
    from .anim.params import load_motion

    try:
        return load_motion(rig_metrics=rig_metrics)
    except Exception as exc:  # pydantic or YAML error: say which file
        raise _fail(f"choreo/motion.yaml: {exc}") from exc


RigOption = Annotated[
    Path | None, typer.Option(help="rig_metrics.json measured from the rig (P7).")
]
SetOption = Annotated[
    list[str] | None,
    typer.Option(
        "--set",
        help="Try a motion value without editing motion.yaml (repeatable), e.g. "
        "steps.stride.S=0.45 or hips.reach_support=0.97.",
    ),
]


def _with(motion, sets: list[str] | None):
    """``motion`` with ``key.path=value`` overrides, validated as motion.yaml would be."""
    if not sets:
        return motion
    import yaml

    data = motion.model_dump(by_alias=True)  # flow.from, as motion.yaml spells it
    for item in sets:
        key, eq, raw = item.partition("=")
        if not eq or not key:
            raise _fail(f"--set {item!r}: write it as key.path=value")
        *path, last = key.split(".")
        here = data
        for part in path:
            if not isinstance(here, dict) or part not in here:
                raise _fail(f"--set {item!r}: no {part!r} in motion.yaml")
            here = here[part]
        if not isinstance(here, dict) or last not in here:
            raise _fail(f"--set {item!r}: no {last!r} in motion.yaml")
        here[last] = yaml.safe_load(raw)
    try:
        return type(motion).model_validate(data)
    except Exception as exc:
        raise _fail(f"--set: {exc}") from exc


StepOption = Annotated[
    list[str] | None,
    typer.Option(
        "--step",
        help="Try a figure's step without editing figures.yaml (repeatable): "
        "figure.index.role.field=value, the index from 0, e.g. forward_ochos.0.leader.open=0.05.",
    ),
]


def _with_steps(lib, items: list[str] | None):
    """``lib`` with figure steps changed, validated as figures.yaml would be."""
    if not items:
        return lib
    import yaml

    figures = dict(lib.figures)
    for item in items:
        key, eq, raw = item.partition("=")
        parts = key.split(".")
        if not eq or len(parts) != 4 or not parts[1].isdigit():
            raise _fail(f"--step {item!r}: write it as figure.index.role.field=value")
        name, index, role, field = parts[0], int(parts[1]), parts[2], parts[3]
        if name not in figures:
            raise _fail(f"--step {item!r}: no figure {name!r}")
        data = figures[name].model_dump(exclude_unset=True)
        steps = data.get("steps", [])
        if index >= len(steps):
            raise _fail(f"--step {item!r}: {name} has {len(steps)} steps")
        if role not in ("leader", "follower") or steps[index].get(role) is None:
            raise _fail(f"--step {item!r}: step {index} has no {role!r}")
        steps[index][role][field] = yaml.safe_load(raw)
        try:
            figures[name] = type(figures[name]).model_validate(data)
        except Exception as exc:
            raise _fail(f"--step {item!r}: {exc}") from exc
    import dataclasses

    return dataclasses.replace(lib, figures=figures)


@anim_app.command("solve")
def anim_solve(
    name: str,
    out: Annotated[
        Path, typer.Option(help="Output directory (never the app's out/anim: bake for that).")
    ] = Path("out/solve"),
    rig: RigOption = None,
) -> None:
    """Write <name>.poses.json, <name>.steps.json and <name>.plan.svg for a sequence or figure."""
    from .anim.blender_run import anim_out
    from .anim.checks import check
    from .anim.output import plan_svg, poses_json, steps_json

    if out.resolve() == anim_out().resolve():
        raise _fail("out/anim is the app's: its files come only from a bake (tango anim render)")
    lib = _library()
    motion = _motion(rig)
    couple, poses = _solve_one(lib, name, motion)
    report = check(couple, poses, motion)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        f"{name}.poses.json": poses_json(poses, motion),
        f"{name}.steps.json": steps_json(couple, motion),
        f"{name}.plan.svg": plan_svg(couple, poses),
    }
    for filename, text in files.items():
        (out / filename).write_text(text, encoding="utf-8")
    _print_report(report)
    typer.echo(f"wrote {', '.join((out / f).as_posix() for f in files)}")
    if not report.ok:
        raise typer.Exit(1)


@anim_app.command("setup")
def anim_setup() -> None:
    """Install portable Blender, MPFB2 and the character asset packs into local/tools/.

    Downloads from blender.org, extensions.blender.org and makehumancommunity.org (about 1.3 GB),
    each checked against a pinned SHA-256. Nothing is installed system-wide. Safe to re-run.
    """
    from .anim.blender_run import BlenderError, setup

    try:
        exe = setup(log=typer.echo)
    except BlenderError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"ready: {exe}")


@anim_app.command("characters")
def anim_characters(
    still: Annotated[bool, typer.Option(help="Also render a still of both dancers.")] = False,
) -> None:
    """Build the two dancers (out/anim/characters/) and measure their bodies for the solver."""
    from .anim.blender_run import BlenderError, build_characters, measure_heads

    try:
        target = build_characters(still=still)
        measure_heads(log=typer.echo)
    except BlenderError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"wrote {target.as_posix()}/characters.blend, rig_metrics.json and heads.json")
    if still:
        typer.echo(f"still: {target.as_posix()}/characters.png")


@anim_app.command("chest")
def anim_chest() -> None:
    """Measure the built dancers' chests into out/anim/characters/rig_metrics.json: the front
    of the chest against the pelvis, for the lean (SOLVER 4.5, 20.13 item 26). `tango anim
    characters` does it too; run this once for characters built before it did."""
    from .anim.blender_run import BlenderError, measure_chest

    try:
        target = measure_chest(log=typer.echo)
    except BlenderError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"wrote {target.as_posix()}")


@anim_app.command("heads")
def anim_heads() -> None:
    """Measure the built dancers' heads and upper bodies for `tango anim check`'s head line
    (SOLVER 20.12, item 5): out/anim/characters/heads.json. `tango anim characters` does it
    too; run this once for characters built before it did."""
    from .anim.blender_run import BlenderError, measure_heads

    try:
        path = measure_heads(log=typer.echo)
    except BlenderError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"wrote {path.as_posix()}")


@anim_app.command("model")
def anim_model(
    triangles: Annotated[int, typer.Option(help="Triangle budget per dancer.")] = 50_000,
    texture: Annotated[int, typer.Option(help="Largest texture side, pixels.")] = 1024,
) -> None:
    """Export both dancers as out/anim/couple.glb for the app's 3D view (after each build)."""
    from .anim.blender_run import BlenderError, anim_out, export_model

    try:
        path = export_model(anim_out() / "couple.glb", triangles, texture, log=typer.echo)
    except BlenderError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"wrote {path.as_posix()} ({path.stat().st_size / 1e6:.1f} MB)")


@anim_app.command("licences")
def anim_licences(
    out: Annotated[Path, typer.Option(help="Where to write the list.")] = Path(
        "app/assets/LICENSES.md"
    ),
) -> None:
    """List every asset the dancers use with its author and licence (CC BY needs attribution)."""
    from .anim.blender_run import licences

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(licences(), encoding="utf-8")
    typer.echo(f"wrote {out.as_posix()}")


def _render_names(lib: choreo.Library, names: list[str] | None) -> list[str]:
    """The clips ``tango anim render`` makes: the names given, else every figure that is not
    hidden (SOLVER 20.8, 5: a hidden figure is rendered only when named)."""
    if names:
        return list(names)
    return [name for name, figure in lib.figures.items() if not figure.hidden]


def _print_gate(out: Path, stem: str) -> None:
    """After a bake: the publish gate on the clip (its motion jumps and limbs left in the
    partner), and beside it his resting arm's largest turn a sample (SOLVER 20.13, item 18)."""
    from . import release
    from .anim.fingers import his_arm_line, his_arm_turns, rows_lines

    problems = release.jumpy_clips(out, [stem]) + release.uncleared_clips(out, [stem])
    typer.echo("gate: " + ("; ".join(problems) if problems else "clean"))
    typer.echo(his_arm_line(his_arm_turns(out / f"{stem}.anim.json")))
    for line in rows_lines(out / f"{stem}.anim.json", out / f"{stem}.rows.json"):
        typer.echo(line)  # SOLVER 20.13 item 27, step 0


@anim_app.command("render")
def anim_render(
    names: Annotated[
        list[str] | None,
        typer.Argument(help="Sequences or figures; default: every figure that is not hidden."),
    ] = None,
    mp4: Annotated[bool, typer.Option(help="Render a preview video (0.5 s per count).")] = True,
    glb: Annotated[bool, typer.Option(help="Export the baked couple as glTF for the app.")] = False,
    still: Annotated[
        list[float] | None,
        typer.Option(help="Also render a still at this count (repeatable): <name>.c<count>.png."),
    ] = None,
    worst_still: Annotated[
        bool,
        typer.Option(
            help="Also render a still at the clip's worst moment: a resting hand, an embracing "
            "arm or the joined hands deepest in the partner (SOLVER 17.2), from the view that "
            "shows it unless --view is given: <name>.<view>.worst.png."
        ),
    ] = False,
    view: Annotated[
        str | None,
        typer.Option(
            help="Camera for the stills: side, other, embrace, embrace_other, top, "
            "behind_leader, behind_follower, feet, feet_other, faces, faces_other, hand, grip, "
            "shoulder, back_hand or right_hand (his resting hand from behind her and from his "
            "right, following the couple) (default: side; the worst still, its own). Several, "
            "comma-separated: the stills from each, in one bake (the worst still from the first)."
        ),
    ] = None,
    despite_checks: Annotated[
        bool,
        typer.Option(
            help="Bake a clip whose motion checks fail, to look at it: the failures are still "
            "printed and the command still exits 1."
        ),
    ] = False,
    sets: SetOption = None,
    steps: StepOption = None,
    trace: Annotated[
        bool,
        typer.Option(
            help="Print the embrace every quarter count: where each resting hand is along its "
            "track, how far each arm is from the partner, and what the bake moved."
        ),
    ] = False,
    tag: Annotated[
        str | None,
        typer.Option(
            help="The files are <name>-<tag>.*, beside the app's, never in place of them "
            '(with --set the tag is "try" unless given).'
        ),
    ] = None,
) -> None:
    """Solve with the characters' measurements, bake onto them and render out/anim/<name>.mp4."""
    from .anim.blender_run import BlenderError, anim_out, bake, rig_metrics
    from .anim.checks import check
    from .anim.output import fingerprint, poses_json, steps_json

    views = (
        "side",
        "other",
        "embrace",
        "embrace_other",
        "top",
        "behind_leader",
        "behind_follower",
        "feet",
        "feet_other",
        "faces",
        "faces_other",
        "hand",
        "grip",
        "shoulder",
        "back_hand",
        "right_hand",
    )
    for one in view.split(",") if view else []:
        if one not in views:
            raise _fail(f"unknown view {one!r}: one of {', '.join(views)}")
    metrics = rig_metrics()
    if metrics is None:
        raise _fail("no characters yet: run `tango anim characters`")
    lib = _with_steps(_library(), steps)
    motion = _with(_motion(metrics), sets)
    if (sets or steps) and tag is None:
        tag = "try"
    if tag is not None and not re.fullmatch(r"[a-z0-9_]+", tag):
        raise _fail(f"--tag {tag!r}: letters, digits, - and _ only")
    if despite_checks and tag is None:
        raise _fail("--despite-checks needs --tag: a clip that fails never replaces the app's")
    out = anim_out()
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for name in _render_names(lib, names):
        couple, poses = _solve_one(lib, name, motion)
        report = check(couple, poses, motion)
        _print_report(report)
        if not report.ok:
            failed += 1
            if not despite_checks:
                continue
        # Not a dot: the bake names its files by swapping the last suffix.
        stem = f"{name}-{tag}" if tag else name
        # Baked aside and swapped in whole: the app's folder never holds a clip half from one
        # solve and half from another, and a failed bake leaves the last good one.
        staging = out / ".staging" / stem
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        text = poses_json(poses, motion)
        poses_path = staging / f"{stem}.poses.json"
        poses_path.write_text(text, encoding="utf-8")
        (staging / f"{stem}.steps.json").write_text(
            steps_json(couple, motion, fingerprint(text)), encoding="utf-8"
        )
        try:
            bake(
                poses_path,
                staging / stem,
                mp4=mp4,
                glb=glb,
                stills=still,
                view=view or "auto",
                log=typer.echo,
                trace=trace,
                worst_still=worst_still,
            )
        except BlenderError as exc:
            # The maps of SOLVER 17.8 and 17.10 are kept: a bake that stops for want of a home
            # stops so that its map can be read.
            for kept in staging.glob("*.maps.txt"):
                os.replace(kept, out / kept.name)
                typer.echo(f"kept {(out / kept.name).as_posix()}")
            shutil.rmtree(staging, ignore_errors=True)
            raise _fail(f"{name}: {exc}") from exc
        if not (staging / f"{stem}.anim.json").exists():
            # Blender can end without an error and without baking (a script that does not
            # compile): the clip is not swapped in, the last good one stays.
            shutil.rmtree(staging, ignore_errors=True)
            raise _fail(f"{name}: Blender ended without baking (no anim file was written)")
        made = sorted(staging.iterdir())
        for f in made:
            os.replace(f, out / f.name)
        shutil.rmtree(staging, ignore_errors=True)
        typer.echo(f"wrote {', '.join((out / f.name).as_posix() for f in made)}")
        _print_gate(out, stem)
    if failed:
        done = "rendered anyway" if despite_checks else "not rendered"
        typer.secho(f"{failed} {done}: the motion checks failed", fg=typer.colors.RED)
        raise typer.Exit(1)


@anim_app.command("compare")
def anim_compare(
    names: Annotated[
        list[str] | None, typer.Argument(help="Sequences or figures; default: every figure.")
    ] = None,
    sets: SetOption = None,
    before: Annotated[
        str | None,
        typer.Option(
            help="Compare baked files instead, bone by bone: <name>-<before>.anim.json against "
            "--after's (SOLVER 17.16: feet, pelvis, her arm and the grip hands identical, his "
            "hand_r and lowerarm_r within 0.5 degrees). Nothing is baked."
        ),
    ] = None,
    after: Annotated[
        str | None,
        typer.Option(help="With --before: the tag of the bake after (default: the app's files)."),
    ] = None,
) -> None:
    """Bake each clip as motion.yaml has it and with --set, and compare how long each
    embracing arm is inside the partner (SOLVER 13.4). Exits 1 if any clip is worse beyond
    the tolerance. The trial bakes are deleted afterwards. With --before, two bakes on disk are
    compared bone by bone instead."""
    from .anim.blender_run import BlenderError, anim_out, bake, rig_metrics
    from .anim.checks import check
    from .anim.compare import ARMS, arm_times, worse
    from .anim.output import poses_json, steps_json

    if before is not None:
        _compare_bones(names, before, after)
        return
    if after is not None:
        raise _fail("--after needs --before")
    if not sets:
        raise _fail("nothing to compare: give at least one --set or --before")
    metrics = rig_metrics()
    if metrics is None:
        raise _fail("no characters yet: run `tango anim characters`")
    lib = _library()
    base = _motion(metrics)
    tried = _with(base, sets)
    out = anim_out()
    out.mkdir(parents=True, exist_ok=True)
    bad = 0
    for name in names or list(lib.figures):
        measured = []
        for tag, motion in (("cmp_before", base), ("cmp_after", tried)):
            couple, poses = _solve_one(lib, name, motion)
            report = check(couple, poses, motion)
            stem = f"{name}-{tag}"
            poses_path = out / f"{stem}.poses.json"
            poses_path.write_text(poses_json(poses, motion), encoding="utf-8")
            (out / f"{stem}.steps.json").write_text(steps_json(couple, motion), encoding="utf-8")
            lines: list[str] = []
            try:
                bake(poses_path, out / stem, mp4=False, log=lines.append)
            except BlenderError as exc:
                raise _fail(f"{name}: {exc}") from exc
            finally:
                for f in out.glob(f"{stem}.*"):
                    f.unlink()
            measured.append(arm_times(lines))
            if not report.ok:
                typer.secho(f"{name} ({tag}): the motion checks fail", fg=typer.colors.YELLOW)
        before, after = measured
        cells = [
            f"{arm} {before[arm][0]:.2f}->{after[arm][0]:.2f} counts, "
            f"{before[arm][1]:.1f}->{after[arm][1]:.1f} cm"
            for arm in ARMS
            if arm in before and arm in after
        ]
        found = worse(before, after)
        typer.echo(f"{name}: {'; '.join(cells)}")
        for line in found:
            typer.secho(f"  worse {line}", fg=typer.colors.RED)
        bad += bool(found)
    if bad:
        typer.secho(f"{bad} clip(s) worse with {' '.join(sets)}", fg=typer.colors.RED)
        raise typer.Exit(1)
    typer.echo(f"no clip worse with {' '.join(sets)}")


def _compare_bones(names: list[str] | None, before: str, after: str | None) -> None:
    """`tango anim compare --before`: two bakes of each clip, bone by bone."""
    from .anim.blender_run import anim_out
    from .anim.compare import SAME_M, compare_bones, read_bones, turns

    out = anim_out()
    lib = _library()

    def path(name: str, tag: str | None) -> Path:
        return out / (f"{name}-{tag}.anim.json" if tag else f"{name}.anim.json")

    pairs = [
        (name, path(name, before), path(name, after))
        for name in names or [*lib.figures, *lib.sequences]
    ]
    if not names:
        pairs = [p for p in pairs if p[1].exists() and p[2].exists()]
    if not pairs:
        raise _fail(f"no clip is baked both with --tag {before} and {after or 'for the app'}")
    bad = 0
    for name, a, b in pairs:
        for f in (a, b):
            if not f.exists():
                raise _fail(f"{name}: {f.name} is not baked")
        try:
            groups, moved = compare_bones(a, b)
        except ValueError as exc:
            raise _fail(str(exc)) from exc
        his = {tag: read_bones(f)["leader"] for tag, f in ((before, a), (after or "app", b))}
        typer.echo(
            f"{name}: pelvis moved {moved * 100:.3f} cm; his hand_r / lowerarm_r turn up to "
            + ", ".join(
                f"{turns(r, 'hand_r').max():.0f} / {turns(r, 'lowerarm_r').max():.0f} deg a "
                f"sample ({tag})"
                for tag, r in his.items()
            )
        )
        for g in groups:
            where = (
                f" ({g.role}'s {g.bone} at sample {g.sample}, {g.samples} samples)" if g.deg else ""
            )
            limit = "" if g.limit == float("inf") else f" (limit {g.limit:g})"
            line = f"  {g.group}: {g.deg:.2f} deg{limit}{where}"
            if g.ok:
                typer.echo(line)
            else:
                typer.secho(line, fg=typer.colors.RED)
        failed = [g for g in groups if not g.ok] or ([] if moved <= SAME_M else ["pelvis"])
        bad += bool(failed)
    if bad:
        typer.secho(f"{bad} clip(s) differ beyond the limits", fg=typer.colors.RED)
        raise typer.Exit(1)
    typer.echo("every clip within the limits")


def _print_report(report) -> None:
    m = report.metrics
    typer.echo(
        f"{report.name}: correction {m['correction_max']:.3f} m, hip drop "
        f"{m['leader.hip_drop']:.3f}/{m['follower.hip_drop']:.3f} m, pelvis "
        f"{m['leader.pelvis_speed']:.1f}/{m['follower.pelvis_speed']:.1f} m/s, feet "
        f"{m['leader.foot_speed']:.1f}/{m['follower.foot_speed']:.1f} m/s, pelvises "
        f"{m['pelvis_distance_min']:.2f}-{m['pelvis_distance_max']:.2f} m, clearance "
        f"{m['clearance_min']:.2f} m, "
        + (
            f"shoes {m['shoe_gap_min'] * 100:.1f} cm apart, "
            if math.isfinite(m.get("shoe_gap_min", math.inf))
            else ""
        )
        + f"loop {m['loop_error']:.3f} m, lean "
        f"{m['leader.lean_deg']:.1f}/{m['follower.lean_deg']:.1f} deg"
        + (
            " (by "
            + "/".join(
                "max_lean" if m.get(f"{r}.lean_by_max") else "contact"
                for r in ("leader", "follower")
            )
            + ")"
        )
        + (
            f", chest fronts {m['chest_gap_min'] * 100:.1f} to {m['chest_gap_max'] * 100:.1f} cm"
            if "chest_gap_min" in m
            else ""
        )
        + (
            f", shoulders up to {m['reach_max'] * 100:.1f} cm at count {m['reach_at']:.2f}"
            if "reach_max" in m
            else ""
        )
        + "".join(
            f", {who} hand's place up to {m[f'reach_{who}_max'] * 100:.1f} cm "
            f"(reach {m[f'reach_{who}_limit'] * 100:.1f})"
            for who in ("her", "his")
            if f"reach_{who}_max" in m
        )
        + (
            f", her circle round his turn ({m['circle_steps']:.0f} steps): feet "
            f"{m['circle_from_him'] * 100:.1f} cm from his pelvis and "
            f"{m['circle_apart'] * 100:.1f} apart in the mean, her pelvis "
            f"{m['circle_path'] * 100:.0f} cm"
            if "circle_path" in m
            else ""
        )
        + (
            f", hips turn up to {m['flow_turn_max']:.0f} deg a count, still "
            f"{m['flow_still_max']:.2f} counts"
            if "flow_turn_max" in m
            else ""
        )
        + "".join(
            f", {role}'s free toe in pivots up to {m[k] * 100:.1f} cm"
            for role in ("leader", "follower")
            if (k := f"{role}.pivot_free_toe_max") in m
        )
        + (
            f", still between steps {m['leader.step_still']:.2f}/"
            f"{m['follower.step_still']:.2f} counts"
            if "leader.step_still" in m
            else ""
        )
    )
    for line in report.failures:
        typer.secho(f"  FAIL {line}", fg=typer.colors.RED)
    for line in report.warnings:
        typer.secho(f"  warn {line}", fg=typer.colors.YELLOW)
    for line in report.notes:
        typer.echo(f"  note {line}")


@anim_app.command("contacts")
def anim_contacts(
    names: Annotated[
        list[str] | None, typer.Argument(help="Clips; default: every baked figure and sequence.")
    ] = None,
    tag: Annotated[str | None, typer.Option(help="Read the clips baked with this --tag.")] = None,
) -> None:
    """How far each embracing arm and hand, and the joined hands, go into the partner, per clip
    (SOLVER 17.2), from the baked anim files: cm at the deepest @ its count."""
    from .anim.blender_run import anim_out
    from .anim.contacts import table

    lib = _library()
    for line in table(anim_out(), names or [*lib.figures, *lib.sequences], tag):
        typer.echo(line)


@anim_app.command("fingers")
def anim_fingers(
    names: Annotated[
        list[str] | None, typer.Argument(help="Clips; default: every baked figure and sequence.")
    ] = None,
    tag: Annotated[str | None, typer.Option(help="Read the clips baked with this --tag.")] = None,
    before: Annotated[
        str | None,
        typer.Option(
            help="Also read <name>-<before>.anim.json and print it first, as `compare` has it."
        ),
    ] = None,
) -> None:
    """How the fingers move against their hands, per clip and hand (SOLVER 17.18): each finger
    and thumb joint's turn against its parent bone between two anim samples (the largest, the
    fingers' and the thumb's), the share of samples in which some joint moves, each joint's
    widest range over the clip, and the twitches; and the two resting arms' bones against their
    parents (SOLVER 17.19, 4d): the largest turn, the share over 2 degrees, the there-and-backs."""
    from .anim.blender_run import anim_out
    from .anim.fingers import arm_moves, clip_moves, describe, describe_arm

    out = anim_out()
    lib = _library()

    def path(name: str, t: str | None) -> Path:
        return out / (f"{name}-{t}.anim.json" if t else f"{name}.anim.json")

    clips = names or [n for n in [*lib.figures, *lib.sequences] if path(n, tag).exists()]
    if not clips:
        raise _fail("no clip is baked" + (f" with --tag {tag}" if tag else ""))
    for name in clips:
        bakes = ([(before, path(name, before))] if before else []) + [(tag, path(name, tag))]
        for t, f in bakes:
            if not f.exists():
                raise _fail(f"{name}: {f.name} is not baked")
            typer.echo(f"{name}" + (f" ({t})" if t else " (app)"))
            for m in clip_moves(f):
                typer.echo("  " + describe(m))
            for arm, rows in arm_moves(f):
                typer.echo("  " + describe_arm(arm, rows))


@anim_app.command("arm")
def anim_arm(
    names: Annotated[list[str], typer.Argument(help="Clips.")],
    tags: Annotated[
        str,
        typer.Option(
            help="The bakes to read, oldest first, comma-separated: <name>-<tag>.anim.json; "
            '"app" for <name>.anim.json.'
        ),
    ] = "app",
) -> None:
    """His resting arm's largest turn a sample against the parent, hand_r, lowerarm_r and
    upperarm_r, per clip across bakes (SOLVER 20.13, item 18): a table, with the first bake in
    which each bone is over 35 degrees a sample (17.17's acceptance)."""
    from .anim.blender_run import anim_out
    from .anim.fingers import ARM_SAMPLE_MOST, HIS_ARM, his_arm_turns

    out = anim_out()
    order = [t.strip() for t in tags.split(",") if t.strip()]
    typer.echo("| clip | bone | " + " | ".join(order) + " | first over 35 |")
    typer.echo("|---|---|" + "---|" * len(order) + "---|")
    for name in names:
        found = {}
        for t in order:
            f = out / (f"{name}.anim.json" if t == "app" else f"{name}-{t}.anim.json")
            found[t] = his_arm_turns(f) if f.exists() else None
        for bone in HIS_ARM:
            cells, first = [], "-"
            for t in order:
                v = (found[t] or {}).get(bone)
                cells.append("not baked" if v is None else f"{v[0]:.1f} ({v[1]:.2f})")
                if v is not None and v[0] > ARM_SAMPLE_MOST and first == "-":
                    first = t
            typer.echo(f"| `{name}` | `{bone}` | " + " | ".join(cells) + f" | {first} |")


@anim_app.command("sheet")
def anim_sheet(
    name: str,
    start: Annotated[float, typer.Option(help="Seconds into the preview (0.5 s a count).")] = 0.0,
    duration: Annotated[float, typer.Option(help="Seconds.")] = 60.0,
    fps: Annotated[float, typer.Option(help="Frames a second (2: one a count).")] = 2.0,
    feet: Annotated[bool, typer.Option(help="The lower half of the frame, unscaled.")] = False,
    columns: Annotated[int, typer.Option(help="Frames across a sheet.")] = 4,
    rows: Annotated[int, typer.Option(help="Frames down a sheet.")] = 3,
) -> None:
    """Contact sheets of a rendered preview (out/anim/<name>.mp4, from `tango anim render`), to
    set beside a lesson video's sheets from `tango ref sheet`: out/anim/sheets/."""
    from .anim.blender_run import anim_out
    from .reference import video_sheet

    video = anim_out() / f"{name}.mp4"
    if not video.exists():
        raise _fail(f"no preview for {name}: run `tango anim render {name}` first")
    stem = f"{name}_{'feet' if feet else 'full'}_{start:g}s"
    try:
        sheets = video_sheet(
            video, anim_out() / "sheets", stem, start, duration, fps, feet, columns, rows
        )
    except (ValueError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    except subprocess.CalledProcessError as exc:
        if "moov atom not found" in exc.stderr:
            raise _fail(f"{video.name} is not finished: a render is still writing it") from exc
        raise _fail(f"ffmpeg failed: {exc.stderr.strip()[-500:]}") from exc
    for sheet in sheets:
        typer.echo(sheet.as_posix())


@anim_app.command("check")
def anim_check(
    names: Annotated[
        list[str] | None, typer.Argument(help="Sequences or figures; default: all of them.")
    ] = None,
    rig: RigOption = None,
    sets: SetOption = None,
    steps: StepOption = None,
    refit: Annotated[
        bool,
        typer.Option(
            help="Also print, as --step values, the places of hers that would bring the clip's "
            "own corrections to nothing (her foot lands where he wants her whatever the place "
            "says: the place only moves test 13)."
        ),
    ] = False,
) -> None:
    """Solve and run the section 8 checks; print the tuning metrics. Exits 1 on any failure.

    Runs tests 1-8 and 11-13 (8 by solving twice); the golden cases (9) and inconsistent input
    (10) are in the test suite.

    Per line: largest follower correction, hip drop (leader/follower), peak pelvis and ball
    speeds at the fastest track tempo, pelvis to pelvis range, closest ball to a planted partner
    foot, how far apart the partners' shoes are at the nearest (test 7b), and how far the clip
    is from repeating seamlessly.
    """
    from .anim import heads
    from .anim.blender_run import heads_path
    from .anim.checks import check
    from .anim.output import poses_json

    lib = _with_steps(_library(), steps)
    motion = _with(_motion(rig), sets)
    rigs = heads.load(heads_path())
    failed = 0
    for name in names or [*lib.sequences, *lib.figures]:
        couple, poses = _solve_one(lib, name, motion)
        report = check(couple, poses, motion)
        if poses_json(poses) != poses_json(_solve_one(lib, name, motion)[1]):
            report.failures.append("8 determinism: a second solve gives different poses")
        _print_report(report)
        if rigs is not None:
            typer.echo("  " + heads.describe(heads.nearness(poses, rigs)))
        if refit:
            from .anim.solve import refit_places

            for fig, index, (x, y), was in refit_places(couple):
                typer.echo(
                    f"  refit (correction {was * 100:.1f} cm): "
                    f'--step "{fig}.{index}.follower.place={{x: {x:.3f}, y: {y:.3f}}}"'
                )
        failed += not report.ok
    if failed:
        typer.secho(f"{failed} failed", fg=typer.colors.RED)
        raise typer.Exit(1)


sync_app = typer.Typer(
    no_args_is_help=True, help="Two phones in sync (SPEC 11): measure how far apart they are."
)
app.add_typer(sync_app, name="sync")


@sync_app.command("check")
def sync_check(
    recording: Annotated[Path, typer.Argument(help="The computer's recording of both phones.")],
    host_hz: Annotated[float, typer.Option(help="The host phone's click pitch.")] = sync.HOST_HZ,
    joiner_hz: Annotated[
        float, typer.Option(help="The joiner phone's click pitch.")
    ] = sync.JOINER_HZ,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the result and every offset as JSON.")
    ] = False,
) -> None:
    """The offset between the two phones' click trains in a recording: its mean, spread and
    drift over the run (joiner minus host, so positive when the joiner is late).

    Both phones play a click run on the shared clock, each at its own pitch, and the computer
    records them through one microphone: the loudspeakers side by side, or one earpiece of each
    phone at the microphone. WAV or FLAC; other formats need ffmpeg.
    """
    if not recording.exists():
        raise _fail(f"{recording} not found")
    try:
        result = sync.check(recording, host_hz, joiner_hz)
    except sync.SyncError as err:
        raise _fail(str(err)) from err
    typer.echo(json.dumps(result.as_dict()) if as_json else sync.report(result))


@sync_app.command("peer")
def sync_peer(
    port: Annotated[int, typer.Option(help="The port, UDP and HTTP.")] = 47100,
    key: Annotated[
        str | None, typer.Option(help="The session key (12 characters); a new one if not given.")
    ] = None,
    delay_ms: Annotated[
        float, typer.Option(help="Hold every answer this long: to see pairing refuse a slow link.")
    ] = 0.0,
    seconds: Annotated[
        float | None, typer.Option(help="Stop after this long (default: Ctrl+C).")
    ] = None,
) -> None:
    """The computer's end of the clock exchange, for the phone's Sync lab (SPEC 11, P18 stage
    A): type the line it prints into Settings, Two phones, Sync lab, The link. Prints every run
    of round trips the phone makes (least, median, 95th percentile; whether the 8 best agree)
    and, over several runs, the clocks' rate difference and the offset's scatter.

    Over the phone's own hotspot: open it in the Sync lab, join it from this computer, then
    start this; the address to type is the one on the hotspot's network.
    """
    import time

    from . import syncpeer

    session_key = syncpeer.clean_key(key) if key else syncpeer.new_key()
    if len(session_key) != syncpeer.KEY_LENGTH or set(session_key) - set(syncpeer.KEY_ALPHABET):
        raise _fail(f"a key is {syncpeer.KEY_LENGTH} of: {syncpeer.KEY_ALPHABET}")
    peer = syncpeer.Peer(session_key, delay_ms=delay_ms, log=typer.echo)
    try:
        running = syncpeer.Running(peer, port=port)
    except OSError as err:
        raise _fail(f"cannot listen on port {port}: {err}") from err
    addresses = syncpeer.local_addresses() or ["<this computer's address>"]
    typer.echo("Type one of these into the Sync lab (The link), address then key:")
    for a in addresses:
        typer.echo(f"  {a}:{running.port} {syncpeer.show_key(session_key)}")
    typer.echo("Waiting for the phone; Ctrl+C to stop.")
    try:
        end = None if seconds is None else time.monotonic() + seconds
        while end is None or time.monotonic() < end:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        running.close()
        peer.flush(idle_s=0)
        if peer.bad:
            typer.echo(f"{peer.bad} packet(s) dropped: their code did not match the key")


@sync_app.command("pair")
def sync_pair(
    join: Annotated[
        str | None,
        typer.Option(
            help="Dial a phone that shows a code: its link (tangosergeant://pair?...) or the "
            "line under it. Without this, the computer shows the line and waits."
        ),
    ] = None,
    role: Annotated[
        str | None,
        typer.Option(help="host or joiner (default: host when waiting, joiner when dialing)."),
    ] = None,
    port: Annotated[int, typer.Option(help="The port to wait on, UDP and HTTP.")] = 47100,
    key: Annotated[
        str | None, typer.Option(help="The session key (12 characters); a new one if not given.")
    ] = None,
    drill: Annotated[
        str | None, typer.Option(help="As the host: the drill to pick first (track/sequence).")
    ] = None,
    auto: Annotated[
        bool,
        typer.Option(
            help="Answer as a phone would: ready on a drill it has, rated after a run; as the "
            "host, pick a drill and start once the partner is ready."
        ),
    ] = True,
    content: Annotated[
        str | None,
        typer.Option(help="Claim this app content build id (to see pairing refuse another)."),
    ] = None,
    seconds: Annotated[
        float | None, typer.Option(help="Stop after this long (default: quit or Ctrl+C).")
    ] = None,
) -> None:
    """The computer as the partner's phone (SPEC 11, "Two phones in sync"; P18 stage B): pair
    with the app, follow a run, send or receive a drill.

    The app in a browser under `tango serve` (Settings, Two phones in sync, Dance together):
    as the joiner, type the line this prints; as the host, a browser cannot show a code that
    works, so start this with `--role joiner` and type its line on the host screen. A phone in
    the app scans or types this line, or shows its code for `--join`.

    Type commands while it runs: list, drill <track/sequence>, ready, start, pause [rep],
    resume, what <figure> [rep], stop, rate, swap, role leader|follower, learn on|off,
    send <track/sequence>, quit. What a partner sends is kept under out/sync-received/.
    """
    import sys
    import threading
    import time

    from . import syncpair, syncpeer

    out = out_dir()
    role = role or ("joiner" if join else "host")
    if role not in ("host", "joiner"):
        raise _fail("--role is host or joiner")
    if join:
        try:
            code = syncpair.parse_code(join)
        except ValueError as err:
            raise _fail(str(err)) from err
        session_key = code["key"]
    else:
        session_key = syncpeer.clean_key(key) if key else syncpeer.new_key()
        if len(session_key) != syncpeer.KEY_LENGTH or set(session_key) - set(syncpeer.KEY_ALPHABET):
            raise _fail(f"a key is {syncpeer.KEY_LENGTH} of: {syncpeer.KEY_ALPHABET}")
    pair = syncpair.Pair(
        session_key,
        role,
        listener=not join,
        out=out,
        content=content,
        auto=auto,
        log=lambda line: typer.echo(line),
    )
    typer.echo(
        f"This computer is the {role}; app content {pair.content or 'unknown (no figures.json)'}; "
        f"{len(pair.library.builds)} drill build(s) here."
    )
    pair.first_drill = drill
    try:
        if join:
            end = syncpair.Dialer(pair, code["addresses"][0], code["port"])
            typer.echo(f"Dialing {code['addresses'][0]}:{code['port']}...")
        else:
            end = syncpair.Listener(pair, port=port)
            addresses = syncpeer.local_addresses() or ["<this computer's address>"]
            typer.echo("On the other end, Join, and type one of these (or paste the link):")
            for a in addresses:
                typer.echo(f"  {a}:{end.port} {syncpeer.show_key(session_key)}")
            typer.echo(f"  {syncpair.pair_link(addresses, end.port, session_key)}")
            typer.echo(f"  127.0.0.1:{end.port} {syncpeer.show_key(session_key)}  (a browser here)")
    except OSError as err:
        raise _fail(f"cannot open the link: {err}") from err
    done = threading.Event()

    def read_commands() -> None:
        for line in sys.stdin:
            if pair.command(line) == "quit":
                break
        done.set()

    if seconds is None:
        threading.Thread(target=read_commands, daemon=True).start()
    try:
        end_at = None if seconds is None else time.monotonic() + seconds
        while not done.is_set() and (end_at is None or time.monotonic() < end_at):
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        end.close()


if __name__ == "__main__":
    app()
