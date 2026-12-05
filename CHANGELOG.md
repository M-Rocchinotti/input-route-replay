# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-05

### Added
- Route files (JSON): `down`, `up` and `tap` events, repeating cycles, start conditions
  (window, file, log line, delay), max duration, hold limit, screenshot plan.
- Route checking that reports every problem at once with its place.
- Timeline expansion: cycles, merging of overlapping presses, refresh key-downs at half the
  hold limit, screenshot marks moved off key changes.
- `route-replay run`: scan-code input with `SendInput`, only while the target window is in
  front (pauses and resumes the route clock otherwise), watchdog thread for the hold limit,
  all keys let go on every exit (finally, atexit, Ctrl+C, Ctrl+Break), window screenshots with
  Pillow and a CSV per run.
- `route-replay plan` and `run --dry-run` (text or JSON), `windows`, `keys`, and `record`
  (low-level keyboard hook, only while the target window is in front).
- Example routes and pytest tests (no real input is sent by the tests).
