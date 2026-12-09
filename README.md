# Tango Sergeant

A practice partner for Argentine tango that you listen to instead of look at.

You put the phone in your pocket, put in your earphones and dance. Real tango music plays, and a voice
tells you what comes next, just early enough to do it: "Forward... side... close." There is a soft tick
on every step, so you always know where the count is. You keep your eyes on the floor and your partner,
not on a screen.

It works for leaders and followers. Each hears their own steps.

| | | | |
|---|---|---|---|
| ![The walk, seen from behind you](docs/img/card-behind.png) | ![The cruzada from the side](docs/img/card-couple.png) | ![Her feet in the cross](docs/img/card-feet.png) | ![The salida from above, with footprints](docs/img/card-floor.png) |
| The walk, from behind you | The cruzada, from the side | Her feet in the cross | The salida from above |

## Who it is for

Beginners and improvers who have learned some figures in class and want to drill them at home or at a
practica until they come without thinking: the walk, the salida, the cruzada, the resolution, and so on.

## How a practice session goes

1. **Pick a drill.** A drill is a short sequence of figures, set to a real recording.
2. **Tell it what you know.** The first time, it asks how well you know each figure. A figure you don't
   know yet is explained before you start.
3. **Dance.** Figures you are still learning are called step by step; figures you know are called only by
   name. New sequences start at half speed and speed up once you dance them cleanly twice in a row.
4. **Rate the run** as Clean, Sloppy or Lost. The app adjusts how much it says and how fast it goes.

### While you dance, without looking

- **Lost?** Say so with **WHAT?** (or double-press your headset button). At the end of the phrase the
  music pauses, the figure is explained, and the repetition starts again.
- **Pause and resume** with a single headset press.
- **Pocket lock** ignores accidental touches; hold for a second to unlock.

### Voices

Five coaches with different personalities: a hard drill master, a precise ballet mistress, a warm
Argentine milonguero, a calm encouraging coach and a loud, comic drill sergeant. Pick the one you like to
listen to.

## Getting it on your phone

The app is an Android app file (APK) with your music and drills inside. The quickest way to set
it up is to let a coding agent do it. Clone this repository, open your agent in it (Claude Code, for
example) and say:

> Set up Tango Sergeant for me, following docs/SETUP.md.

The agent installs the tools, renders the voices, downloads a recording you choose and finds its
counts, builds a drill and builds the app. It stops to ask you what only you can decide: which
music, which voice, whether the clicks sit on the beat (you listen to a check file), whether to
download the 3D couple, and the Android SDK licence. You install the app over USB, or by copying the
file to the phone and opening it. It then needs neither the computer nor a network. New music or
drills mean a new APK, installed over the old one; your levels are kept.

Prefer to do it yourself? The same steps are in [docs/SETUP.md](docs/SETUP.md), and every command is
in [Preparing music and drills](#preparing-music-and-drills) below.

If the steps feel early or late against the music (common with Bluetooth earphones), adjust **Screen
timing** in Settings.

## What is ready and what is coming

- **Ready, being tried out:** the music, counting, voice calls, levels, WHAT? and pocket use.
- **Drafts:** the footwork of every figure is written down but not yet checked by a teacher; such figures
  are marked as unverified in the app.
- **New, being polished:** a 3D couple dances each figure on its card, and the drill on the drill
  screen in time with the music. Watch from behind you, from the side, at the feet, or from above with
  footprints, and fade out the partner. Arms and posture are still being tuned; turn the couple off in
  Settings to save battery.

Details: [product spec](docs/SPEC.md) and [plan and status](docs/PLAN.md).

## Good to know

- Everything runs on your own computer and phone. No accounts, no paid services, nothing uploaded.
- Recordings are downloaded for your personal practice only. Don't share them.
- The APK contains those recordings: it is for your own phone only. Never upload or share it.

---

## Preparing music and drills

The commands behind [docs/SETUP.md](docs/SETUP.md), for doing it by hand. It needs a computer with
[uv](https://docs.astral.sh/uv/), `ffmpeg` and `yt-dlp` on the PATH (uv installs Python 3.12 itself).

```sh
uv sync --extra analysis --extra voice    # the tool, the beat tracker and the local voice
```

### One count, explained

One **count** is one quick step (roughly 100-140 a minute). A slow step takes two counts, one walking
pulse. A phrase is 8 counts.

### Adding a recording

```sh
uv run tango search "orchestra title"     # candidate links; nothing is downloaded
uv run tango track add <video_id>         # download, find the counts, write a check file
uv run tango track approve <video_id>     # after checking by ear (or: track reject)
uv run tango track list                   # every track, slow to fast
```

Listen to `out/<id>/check.mp3`: a low click on every count, a high click at the start of every phrase.
`track add` prints a report with any places worth listening to and rates the track `good`, `check` or
`avoid` for drilling. Passages where the music stops keeping a steady count are found and left silent;
the drill pauses through them. If the counting is off, correct it:

```sh
uv run tango beats <video_id> --mode double   # it followed the walking pulse: count twice as fast
uv run tango beats <video_id> --mode half     # it counted twice too fast
uv run tango beats <video_id> --shift 2       # phrases start 2 counts later
uv run tango beats <video_id> --free 60-75    # the music flows freely there: pause the drill
uv run tango beats <video_id> --phrase-at 32.5  # a phrase starts ("ONE") at 32.5 s
uv run tango inspect <video_id> --at 88       # what was found around 88 s
```

### Building drills and the app

```sh
uv run tango voice render                 # the voice clips (cached; models download on first use)
uv run tango build --track <video_id> --drill seq1 --reps 3          # normal speed
uv run tango build --track <video_id> --drill seq1 --reps 3 --half   # half speed (build both)
uv run tango export                       # figures and their explanations for the app
uv run tango apk setup                    # once: JDK, Node, Android SDK tools, signing key (~1 GB)
uv run tango apk --install                # out/apk/tango-sergeant.apk, onto the phone over USB
uv run tango serve                        # preview in a browser on the computer: http://127.0.0.1:8765/
```

`tango apk` packs every approved track with built drills and every voice built for it; `--track`,
`--drill` and `--persona` narrow it. Without a cable, copy `out/apk/tango-sergeant.apk` to the phone
and open it (Android asks once to allow installing from that source).

To hear or read a drill on the computer first:

```sh
uv run tango preview --track <video_id> --drill seq1 --persona ana --level L1 --half   # an MP3
uv run tango transcript --track <video_id> --drill seq1 --level L1 --role follower     # as text
uv run tango voice sample                 # one demo per voice in out/voice/samples/
```

### Figures and sequences

Figures, drills and voices are plain YAML files in `choreo/`; the formats are in
[`docs/CHOREO.md`](docs/CHOREO.md).

```sh
uv run tango choreo check --warnings      # check figures, sequences and the teacher's rules
uv run tango choreo show seq2             # a sequence's steps on their counts
uv run tango footwork-sheet               # a printable checklist for a teacher to review
```

---

## For developers

Design documents: [spec](docs/SPEC.md), [motion solver](docs/SOLVER.md), [plan](docs/PLAN.md),
[handoff notes](docs/HANDOFF.md).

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

### The 3D couple

```sh
uv run tango anim check                   # solve every figure and drill, run the motion tests
uv run tango anim solve <name>            # poses, steps and a floor plan in out/anim/
uv run tango anim setup                   # portable Blender, MPFB2 and the character assets (~1.3 GB)
uv run tango anim characters --still      # build both dancers and measure them for the solver
uv run tango anim render                  # a preview video of every figure (out/anim/<name>.mp4)
uv run tango anim render seq1 --no-mp4     # a drill's motion for the app, without the video
uv run tango anim model                   # out/anim/couple.glb: both dancers for the app's 3D view
uv run tango anim licences                # app/assets/LICENSES.md: every asset's author and licence
uv run tango screenshots                  # docs/img/: the README's pictures (headless Chrome)
```

Render every figure and every drill's sequence, run `tango anim model` once, then `tango export`:
the cards and the drill screen then show the live couple (three.js, vendored in `app/vendor/`).

`setup` downloads from blender.org, extensions.blender.org and makehumancommunity.org into
`local/tools/`, checks every file against a pinned SHA-256 and installs nothing system-wide. The
dancers' look (body sliders, hair, clothes, shoes) is in `src/tango_sergeant/anim/blender/dancers.json`.

| Path | Contents | Committed |
|---|---|---|
| `src/`, `tests/`, `scripts/` | The tool | yes |
| `app/` | The app's web files | yes |
| `mobile/` | The Android wrapper (Capacitor) | yes |
| `choreo/` | Figures, sequences, voices, approved tracks, motion parameters | yes |
| `docs/` | Spec, solver design, plan | yes |
| `out/` | Downloaded audio, count grids, check files, voice clips, animation, the APK | no |
| `local/` | Privacy denylist, voice reference clips, build tools, the app's signing key | no |

Keep a copy of `local/keys/`: without that key a new APK will not install over the old one, and the
app has to be uninstalled first, which loses your levels (export them first).

### The preview on Google Play

The music-free preview is also a separate app on Google Play (internal testing), built by the
`play` workflow from the published site and nothing else: `gh workflow run play` after
`tango pages --publish`. It is signed with its own upload key (`local/keys/store-signing.json`,
made by `tango apk setup`; never the key of your own APK) and needs three repository secrets:
`STORE_KEYSTORE_B64` and `STORE_KEY_PASSWORD` for that key, `PLAY_SERVICE_ACCOUNT_JSON` for a
service account with release rights in the Play Console. `tango apk --store --from-pages <gh-pages
checkout>` makes the same bundle locally.

Set `TANGO_OUT` to move the output directory. `music.opus` encodes are checked against the count grid;
an offset above 5 ms is an error.

## Licence

MIT. Third-party models are downloaded at first run under their own licences and are not redistributed.
