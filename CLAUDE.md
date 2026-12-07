# Tango Sergeant

Asked only to set the app up on this machine, not to work on it? Follow `docs/SETUP.md` and skip the
rest of this file.

Read `docs/PLAN.md` before doing anything. It assigns every work package to a model.

**Model check, every session:** find the package your task belongs to, compare its owner (Fable or Opus)
with the model you are running as. If they differ, do not start: tell the user which model owns it and to
switch with `/model`, or to tell you to proceed anyway.

- Product spec: `docs/SPEC.md`. Motion solver design: `docs/SOLVER.md`. Handoff notes: `docs/HANDOFF.md`.
- Nothing personal is ever committed: no people's or studio names, machine names, home-directory paths
  or email addresses, in files, commit messages or commit metadata. `local/` and `out/` are gitignored.
- The pre-commit hook runs `scripts/check_private.py`. Never bypass it.
- The repository is public (owner decision, 2026-12-07): everything committed is world-readable.
  Ask before any change of visibility. `tango pages` publishes the music-free preview; nothing built
  from a recording is ever published.
- Dance content (`choreo/figures.yaml`, `choreo/drills.yaml`) starts `verified: false`. Do not present
  guessed footwork as certain, and do not alter footwork to make a test pass: escalate per the plan.
- Python 3.12 via `uv`. Run `uv run pytest` and `uv run ruff check .` before committing.
