"""Command line entry point: ``tango``."""

from __future__ import annotations

import subprocess
from typing import Annotated

import soundfile as sf
import typer

from . import audio, fetch
from . import beats as beats_mod
from .grid import PHRASE_LEN
from .paths import track_dir

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)


def _fail(message: str) -> typer.Exit:
    typer.secho(message, fg=typer.colors.RED, err=True)
    return typer.Exit(1)


@app.command()
def search(query: str, limit: Annotated[int, typer.Option("--limit", "-n")] = 5) -> None:
    """List candidate videos for a query. Nothing is downloaded."""
    try:
        candidates = fetch.search(query, limit)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        raise _fail(f"search failed: {exc}") from exc
    for c in candidates:
        minutes = f"{int(c.duration // 60)}:{int(c.duration % 60):02d}" if c.duration else "?"
        typer.echo(f"{c.id}  {minutes:>6}  {c.title}  [{c.channel or '?'}]")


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
    mode: Annotated[
        str | None, typer.Option(help="auto | keep | half | double. Saved per track.")
    ] = None,
    shift: Annotated[
        int | None, typer.Option(help="Move phrase starts by N counts. Saved per track.")
    ] = None,
) -> None:
    """Detect the count grid and write beats.json."""
    if mode is not None and mode not in ("auto", "keep", "half", "double"):
        raise _fail(f"unknown mode: {mode}")
    try:
        grid = beats_mod.analyse(track_dir(track_id), mode, shift)  # type: ignore[arg-type]
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(
        f"{grid.tempo:.1f} counts/min ({grid.tempo / 2:.1f} walking steps/min), "
        f"{len(grid.beats)} counts, {len(grid.phrases)} phrases of {PHRASE_LEN}, "
        f"{len(grid.sections)} sections, first phrase at {grid.phrases[0]:.2f} s"
        if grid.phrases
        else f"{grid.tempo:.1f} counts/min, no phrases found"
    )


@app.command()
def check(track_id: str) -> None:
    """Write check.wav: the music with clicks on counts and phrase starts."""
    directory = track_dir(track_id)
    try:
        grid = beats_mod.load_grid(directory)
        signal, sr = audio.load(directory / beats_mod.SOURCE)
    except (ValueError, FileNotFoundError) as exc:
        raise _fail(str(exc)) from exc
    target = directory / "check.wav"
    sf.write(str(target), audio.render_check(signal, sr, grid.beats, grid.phrases), sr)
    typer.echo(f"wrote {target.as_posix()}")


if __name__ == "__main__":
    app()
