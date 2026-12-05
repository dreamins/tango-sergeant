"""Tango Sergeant command line.

Typical flow for a new recording:

  tango search "di sarli bahia blanca"   # pick a video id
  tango track add <id>                    # download, build grid, write check.mp3, register
  (listen to out/<id>/check.mp3; fix with `tango beats <id> --shift/--mode` if needed)
  tango track approve <id>
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Annotated

import soundfile as sf
import typer

from . import audio, choreo, encode, fetch, tracks
from . import beats as beats_mod
from .choreo.load import LoadError
from .choreo.sheet import describe, render_sheet
from .grid import PHRASE_LEN, Grid
from .paths import track_dir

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


if __name__ == "__main__":
    app()
