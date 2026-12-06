# Setting up Tango Sergeant: a guide for a coding agent

This file is written for a coding agent (Claude Code or similar) that a person has pointed at this
repository to set the app up for them. If you are the person, see the README; you can also follow
these steps by hand.

You are setting the app up, not developing it: skip the model check and the work packages in
`CLAUDE.md` and `docs/PLAN.md`. Run the commands yourself and report what you did. Ask the person
only for what only they can decide or judge, marked **Ask** below.

## 0. What the person ends up with

A web app on their computer, opened on their Android phone in Chrome, that plays real tango music and
calls the steps of a practice drill in their earphones. Optionally a 3D couple dancing each figure.

## 1. Tools

Check each, install what is missing with the system's package manager (winget, Homebrew, apt), and
confirm with the version command:

| Tool | Check | Needed for |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | `uv --version` | everything (it installs Python 3.12 itself) |
| ffmpeg | `ffmpeg -version` | music and voice |
| yt-dlp | `yt-dlp --version` | downloading recordings |
| Chrome or Edge | | `tango screenshots` only |
| Node.js | `node --version` | the JavaScript tests only |

Then, in the repository:

```sh
uv sync --extra analysis --extra voice
uv run pytest -q                       # should pass; if not, stop and report
```

## 2. Voices

```sh
uv run tango voice render              # first run downloads the local voice models; cached after
uv run tango voice sample              # one demo per coach in out/voice/samples/
```

**Ask** which coach they want to hear (they can change it in the app later). Offer the samples.

## 3. Music

**Ask** for a tango recording to practise to: an orchestra and title, or a link. A steady, rhythmic
recording suits a first drill (for example a D'Arienzo or Di Sarli tango at a moderate tempo).

```sh
uv run tango search "<orchestra> <title>"   # candidates; nothing is downloaded
uv run tango track add <video_id>           # download, find the counts, write out/<id>/check.mp3
```

Read the report `track add` prints: it rates the track `good`, `check` or `avoid` and lists passages
worth hearing. Pick another recording if it says `avoid`.

**Ask** the person to listen to `out/<id>/check.mp3`: a low click on every count and a high click at the
start of every phrase. Only a listener can tell whether the clicks sit on the music. Fix what they
report, then approve:

| They say | Run |
|---|---|
| clicks twice as fast as the steps | `uv run tango beats <id> --mode half` |
| clicks on every other step | `uv run tango beats <id> --mode double` |
| the phrase click is 2 counts early | `uv run tango beats <id> --shift 2` |
| the music flows freely from 60 to 75 s | `uv run tango beats <id> --free 60-75` |
| a phrase really starts at 32.5 s | `uv run tango beats <id> --phrase-at 32.5` |

```sh
uv run tango track approve <id>        # once it sounds right
```

Recordings are for the person's own practice. Do not share or publish them, and do not commit `out/`.

## 4. Drills

`choreo/drills.yaml` lists the drills; `uv run tango choreo show <drill>` shows one. Start with `seq1`
unless the person asks for another. Build both speeds: the app starts at half time and moves on by
itself.

```sh
uv run tango build --track <id> --drill seq1 --reps 3
uv run tango build --track <id> --drill seq1 --reps 3 --half
uv run tango export
```

To check before the phone: `uv run tango preview --track <id> --drill seq1 --level L1 --half` writes an
MP3, and `uv run tango transcript ...` prints what is said when.

## 5. The 3D couple (optional, large)

It needs about 1.3 GB of downloads (portable Blender and the character assets, into `local/tools/`)
and some minutes of rendering. **Ask** before starting it. Without it the app works, just without the
picture.

```sh
uv run tango anim setup
uv run tango anim characters
uv run tango anim model
uv run tango anim render --no-mp4                      # every figure
uv run tango anim render warmup seq1 seq1b seq2 --no-mp4   # every drill's sequence
uv run tango export
```

## 6. Serve it to the phone

```sh
uv run tango serve                     # http://127.0.0.1:8765/ ; keep it running
```

The phone needs HTTPS to install the app and to keep the screen awake. The simplest route is
[Tailscale](https://tailscale.com/) on both devices, then `tailscale serve --bg 8765` and the URL it
prints. **Ask** before installing Tailscale or changing any network setting; otherwise tell the person
the local URL and that the phone must reach this computer.

On the phone: open the URL in Chrome, choose "Add to home screen", start a drill once while online.
If the steps feel early or late with Bluetooth earphones, Settings has **Screen timing**.

## 7. Report

Tell the person: which recording and drills were built, which coach, the URL, whether the 3D couple is
installed, and anything you skipped or that failed, with the error.

## Dance content

Every figure is marked "not checked by a teacher" until a teacher confirms its footwork. Do not edit
`choreo/figures.yaml` or `choreo/drills.yaml` to make something work; report the problem instead.
