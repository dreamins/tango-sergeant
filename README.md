# Tango Sergeant

Drill Argentine tango sequences to real recordings. The pipeline finds the count grid of a track, fits a
sequence onto it, calls each step in a drill-sergeant voice timed to land just before its count, and
shows a 3D animated couple dancing the figure in time with the music. The app runs on an Android phone.

Everything runs locally on CPU. No paid APIs.

- Product spec: [`docs/SPEC.md`](docs/SPEC.md)
- Motion solver design: [`docs/SOLVER.md`](docs/SOLVER.md)
- Work plan and status: [`docs/PLAN.md`](docs/PLAN.md)

## Status

Early. Stage 1 (count grid) is written and unit-tested; it has not yet been run on real recordings.

## Install

Requires [uv](https://docs.astral.sh/uv/), `ffmpeg` and `yt-dlp` on your PATH. Python 3.12 is installed
by uv automatically.

```sh
uv sync                     # tool and dev dependencies
uv sync --extra analysis    # adds PyTorch and the beat tracker
```

## Use

Adding a new recording:

```sh
uv run tango search "orchestra title"     # candidate links; nothing is downloaded
uv run tango track add <video_id>         # download, build the count grid, write check.mp3
                                          # and music.opus, register it in choreo/tracks.yaml
uv run tango track approve <video_id>     # after checking by ear (or: track reject)
uv run tango track list                   # the registry, slow to fast
```

`track add` prints a quality report: how steady the grid is, how well the tracker's bar starts agree
with the phrases, where it repaired the grid (the tracker often follows the walking pulse through
legato passages), and warnings with the times to listen to.

Listen to `out/<id>/check.mp3`: a low click marks every count, a high click marks the start of every
8-count phrase. If the grid is wrong, correct it; the check file and registry update automatically:

```sh
uv run tango beats <video_id> --mode double   # tracker locked onto the walking pulse
uv run tango beats <video_id> --mode half     # tracker locked onto double time
uv run tango beats <video_id> --shift 2       # phrases start 2 counts later
uv run tango beats <video_id> --free 60-75    # passage flows off the count: drill pauses there
uv run tango beats <video_id> --phrase-at 32.5  # you hear a phrase start ("ONE") at 32.5 s
uv run tango inspect <video_id> --at 88       # counts, tracker beats and phrase marks around 88 s
```

Corrections are saved per track and tracker output is cached, so re-running is instant.

Passages where the music leaves a steady count (rubato) are detected and saved as **free spans** of whole
phrases: the check file goes silent there, with a falling tone where a span starts and a rising tone where
drilling resumes. The quality report rates each track `good`, `check` or `avoid` for drilling.

`music.opus` is the clean music the app plays. Every encode is decoded again and cross-correlated with the
source; an offset above 5 ms against the grid is an error.

### Counts

One **count** is one quick step (roughly 100-140 per minute). A slow is two counts, which is one walking
pulse. A phrase is 8 counts.

### Choreography and voice

```sh
uv run tango choreo check --warnings      # validate figures, sequences and the teacher's rules
uv run tango choreo show seq2_cadencias   # a sequence's steps on their counts
uv run tango footwork-sheet               # printable checklist for the teacher (out/footwork-sheet.html)

uv sync --extra voice                     # local text-to-speech (Kokoro, CPU); models download on first use
uv run tango voice sample                 # one demo MP3 per persona in out/voice/samples/
uv run tango voice render                 # every clip the drills need, cached by content
uv run tango voice say "BACK!" --persona sarge --kind call

uv run tango build --track yh1uOMeyijA --drill seq1_basics --reps 4   # timeline for the app
uv run tango preview --track yh1uOMeyijA --drill seq1_basics --persona sarge --level L1   # hear it
```

### The app on the phone

```sh
uv run tango serve                 # app + built drills on http://127.0.0.1:8765/
tailscale serve --bg 8765          # HTTPS on the tailnet; open the printed URL in Chrome on the phone
```

In Chrome, use "Add to home screen" to install it. A drill plays offline once it has been played
online. If the dots look early or late against the music, adjust "Screen timing" in Settings.

File formats: [`docs/CHOREO.md`](docs/CHOREO.md). Personas, voices and prosody: `choreo/personas.yaml`.

## Data layout

| Path | Contents | Committed |
|---|---|---|
| `src/`, `tests/`, `scripts/` | The tool | yes |
| `choreo/` | Figures, sequences, personas, approved tracks | yes |
| `docs/` | Spec, solver design, plan | yes |
| `out/` | Downloaded audio, grids, check files, voice clips, baked animation | no |
| `local/` | Privacy denylist, voice reference clips, exported progress | no |

Set `TANGO_OUT` to move the output directory.

Downloaded recordings are for personal practice only. Do not publish `out/`.

## Development

```sh
uv sync
git config core.hooksPath .githooks       # privacy check on every commit and commit message
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run python scripts/check_private.py
```

The privacy check fails if files, commit messages or commit metadata contain home-directory paths,
email addresses other than noreply and example addresses, or any term listed in `local/denylist.txt`
(one per line, case-insensitive; the file itself is never committed).

## Licence

MIT. Third-party models are downloaded at first run under their own licences and are not redistributed.
