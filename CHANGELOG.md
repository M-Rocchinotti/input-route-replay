# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-05

### Added
- Route files (JSON): `down`, `up` and `tap` events, repeating cycles, start conditions
  (window, file, log line, delay), max duration, hold limit, screenshot plan.
- Route checking that reports every problem at once with its place. Numbers must be finite
  (`NaN` and `Infinity` are refused with their line), holds last at least 1 ms, and route
  length (one day), shots (10000) and shot shifting have upper limits.
- Timeline expansion: cycles, merging of overlapping presses, refresh key-downs at half the
  hold limit, screenshot marks moved off the moments where keys go down or up.
- Start conditions read every log on every pass; logs may be UTF-8 or UTF-16, end without a
  line end, or be rewritten, truncated or made again.
- `route-replay run`: scan-code input with `SendInput`, key-downs only while the target window
  is in front (checked again right before each key-down; pauses and resumes the route clock
  otherwise), a unique target window (refuses when several match), watchdog thread for the
  hold limit, all keys let go on every exit (finally, atexit, Ctrl+C, Ctrl+Break, and a console
  control handler for closing the console, logoff and shutdown), window screenshots with
  Pillow and a CSV per run, `--overwrite` needed to reuse a tag.
- `route-replay plan` and `run --dry-run` (text or JSON), `windows`, `keys`, and `record`
  (low-level keyboard hook, only while the target window is in front).
- Example routes and pytest tests (no real input is sent by the tests).
