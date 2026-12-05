# input-route-replay

Replays a timed keyboard route into a Windows game window and takes timed screenshots, for repeatable benchmark runs.

`route-replay` reads a route (a JSON timeline of key presses, with repeating cycles), waits until the game is ready, sends the keys as hardware scan codes with `SendInput`, and saves a screenshot of the window at fixed route times. Two runs of the same route walk the same path and take their pictures at the same places, so frame times and pictures from build A and build B can be compared.

> **Use it only with your own builds and single-player games.** Do **not** use it with online games or games that have anti-cheat: injected input can break their rules and get an account banned.

## Why this exists

This tool comes from a long effort to speed up a large D3D12 renderer (a translation layer). The hardest lesson was not about the GPU at all:

- **Hand-played benchmark routes are not repeatable.** Two runs of the *same* build, played by hand, differed by several percent just because the player walked a slightly different path, looked a different way, or stood still longer. Many "wins" and "regressions" of 1 to 3 ms were only the route.
- **Scripted routes are.** A fixed timeline of key presses (forward, turn, back, a small camera step, again) gives the same kind of scene every run. Then a base run before and after a test run (A, B, A) shows the real noise, and a change has to beat that.
- **Pictures need fixed moments, too.** Graphics bugs that come and go (tiles, black dots, blur) can only be compared when shot *N* of run A and shot *N* of run B are taken at the same route time. Screenshots are moved off the moments where keys go down or up, so a picture does not land on a key change. (A key may still be held while the picture is taken.)
- **A stopped script must never leave a key held.** A key stuck down sends the character into a wall for the rest of the run, or keeps a car driving into the sea. Every key-down here has a hard hold limit, and all keys are let go on every way out.

## Features

- **Route timeline in JSON:** `down`, `up` and `tap` (with `hold_ms`) events, plus **cycles** that repeat a pattern every N seconds (for example a 16 s cycle: forward + left, back + right, a camera step).
- **Start when ready:** wait for a window title, a file, a new line in a log file, or a delay (in order, with a timeout).
- **Max duration** for every run.
- **Hold limit (default 2.5 s):** a watchdog thread lets go of any key that was not refreshed within the limit. Long holds are re-sent every `hold_limit / 2` (like keyboard auto-repeat), so they work, but a stalled replayer never leaves a key down.
- **All keys up on exit:** at the end, on errors, on Ctrl+C and Ctrl+Break (`try/finally`, `atexit`, signal handler), and when the console window is closed or Windows logs off or shuts down (a console control handler lets go of the keys before Windows ends the process).
- **Foreground only:** key-downs are sent only while the target window is in front (`GetForegroundWindow`, checked on every pass and again right before each key-down). If you switch away, every held key is let go and the route clock stops; when the window is back, held keys are pressed again and the route continues where it stopped.
- **One target window:** if several windows match the title (the game, a browser tab, a folder of the same name), the run refuses to start and lists them.
- **Timed screenshots** of the window's inside (Pillow `ImageGrab`), every N seconds and/or at given times, each **moved off the moments where keys go down or up**; a CSV per run with route time, wall time and window title (many games show FPS in the title). A run never overwrites or mixes with an earlier run of the same tag unless you pass `--overwrite`.
- **Dry run** (`plan`, `run --dry-run`): prints the full timeline and checks the route, sends nothing.
- **Clear errors:** every problem in a route file is reported at once, with its place (`cycles[0].events[2]`).
- **`record`** (optional): records key timings with a low-level keyboard hook into a route file, only while the target window is in front.

## Requirements

- Windows 10 or 11 for `run`, `record` and `windows` (`plan`, `run --dry-run` and the tests work on any OS).
- Python 3.10 or newer.
- Pillow (installed automatically) for screenshots.
- A game that reads the keyboard while its window is in front. `SendInput` scan codes normally reach DirectInput, Raw Input and window messages alike.

## Installation

```
git clone https://github.com/M-Rocchinotti/input-route-replay.git
cd input-route-replay
python -m pip install .
```

For development and tests:

```
python -m pip install -e ".[test]"
python -I -m pytest
```

## Configuration

A route is one JSON file. Times are in seconds (`t`, `*_s`), hold lengths in milliseconds (`hold_ms`, `*_ms`). Paths inside it are relative to the route file's folder.

| Field | Default | Meaning |
|---|---|---|
| `name` | file name | Name shown in the plan. |
| `window` | none | Target window: a title part (`"My Game"`) or `{"title": "...", "match": "contains" \| "exact" \| "regex"}`. Required for `run` (or pass `--window`). |
| `start_when` | start at once | One condition or a list, waited for in order: `{"window": "My Game"}`, `{"file": "ready.flag"}`, `{"log_line": {"path": "game.log", "contains": "level loaded"}}`, `{"delay_s": 5}`. Log lines count only when written after the wait began; every log is read on every pass, also while an earlier condition is still pending. UTF-8 and UTF-16 (with a byte order mark) logs work, and a log that is rewritten, truncated or deleted and made again is read from the start. |
| `start_timeout_s` | 600 | Give up waiting (exit code 3). |
| `max_duration_s` | required | Route length, at most 86400 (one day). Holds are cut here. |
| `hold_limit_ms` | 2500 | Hard limit for a key held without a refresh (200 to 60000). |
| `max_pause_s` | 120 | Stop if the window is not in front for this long. |
| `events` | `[]` | `{"t": 1.0, "key": "W", "action": "down"}`, `{"t": 3.0, "key": "W", "action": "up"}`, `{"t": 4, "key": "SPACE", "action": "tap", "hold_ms": 100}` (`hold_ms` alone means a tap; a tap without `hold_ms` lasts 100 ms). Every `down` needs an `up`. A key is held for at least 1 ms. |
| `cycles` | `[]` | `{"period_s": 16, "start_s": 0, "count": null, "events": [...]}`: the events (times inside the cycle) repeat every `period_s` until `max_duration_s` or `count` rounds. A hold may not run past the end of its cycle. |
| `shots` | none | `{"every_s": 30, "first_s": 30, "at_s": [12.5], "clear_ms": 500, "step_ms": 250, "max_shift_s": 5, "avoid_keys": ["J"]}`: a shot that falls within `clear_ms` of a key down or up (of `avoid_keys`, default every key) moves later in `step_ms` steps (at least 10), at most `max_shift_s` (at most 60). Only downs and ups count: a shot can still fall inside a long hold. At most 10000 shots per route. |

Numbers must be finite: `NaN`, `Infinity` and `-Infinity` (which Python's JSON reader would accept) are refused with their line. Overlapping presses of the same key are merged into one hold. Key names: letters, digits, `F1`..`F12`, `SPACE`, `ENTER`, `ESC`, `TAB`, `LSHIFT`, `LCTRL`, `LALT`, arrows (`UP` ...), `NUMPAD0`.. and more; `route-replay keys` lists them all. Any other scan code: `SC:0x1E`, extended `SC:0xE048`.

The example [`examples/strafe-loop.json`](examples/strafe-loop.json) is the 16 s cycle: forward with a left curve, a pause, back with a right curve, then three short camera taps. On foot it walks a slow curve; in a vehicle it is a three-point turn that keeps gaining ground instead of pushing against a wall. The camera step makes each round see a slightly different view.

Command-line options of `run`: `--window TEXT` (override the target), `--shots-dir DIR` (default `shots`), `--tag NAME` (file name start, default date and time), `--overwrite` (replace the files of an earlier run with the same tag), `--no-wait` (skip `start_when`), `--verbose` (log every key change), `--dry-run`, `--until S`, `--refresh`.

## Usage

Check a route and see its timeline (nothing is sent):

```
> route-replay plan strafe-loop.json --until 16
route: strafe-loop
target window: title contains "My Game"
start when: a window whose title contains "My Game", then a new line in game.log contains "level loaded", then 5 s pass (give up after 600 s)
max duration: 300 s   hold limit: 2.5 s (held keys are re-sent every 1.25 s)
keys: A D J S W
timeline: 130 downs, 130 ups, 206 refreshes, 9 shots, 1 moved off key changes

     t (s)  key        action
     0.500  W          down
     3.000  A          down
     5.000  A          up
     8.000  W          up
     9.000  S          down
    11.000  D          down
    13.000  D          up
    15.000  S          up
    15.100  J          down
    15.220  J          up
    15.400  J          down
    15.520  J          up
    15.700  J          down
    15.820  J          up
... 255 more lines after 16 s
```

A shot that would land on a key change is moved (`run --dry-run` prints the same plan):

```
> route-replay run menu-taps.json --dry-run
...
     4.500  SPACE      down
     4.600  SPACE      up
     7.000  W          up
     7.500             shot 01  (moved from 7.000)
    10.000             shot 02

dry run: nothing was sent
```

Mistakes are reported all at once (exit code 2):

```
> route-replay plan broken.json
route-replay: the route is not valid:
  events[1]: unknown key 'SPCE' (run 'route-replay keys' for the list)
  events[0]: W goes down at 1 s and never comes up (add an 'up' event or use 'tap' with 'hold_ms')
  cycles[0]: D is held until 5 s, past the end of the 4 s cycle (the next round would overlap)
```

Find the window title, then run (start the game first, or let `start_when` wait for it):

```
route-replay windows
route-replay run strafe-loop.json --tag base-a
```

The run prints one line per shot and pause and a summary. Its form (the numbers depend on your game):

```
target: "My Game | 58 fps"  route: strafe-loop  300 s, 9 shots -> shots  tag: base-a
input is sent only while the target window is in front; Ctrl+C stops and lets go of all keys
   30.00 s  shot 01 -> shots\base-a-01.png (1920x1080) | My Game | 58 fps
   41.37 s  paused: the target window is not in front (let go of S)
   41.37 s  resumed after 3.2 s (pressed S again)
   ...
finished: 300.0 s of route, 130 downs, 130 ups, 206 refreshes, 1 pauses, 0 watchdog releases, 9/9 shots
```

Screenshots land in `shots/<tag>-NN.png`, plus `shots/<tag>-shots.csv`. Compare `base-a-03.png`, `test-03.png` and `base-b-03.png` side by side.

A good benchmark order is **base, test, base** (A, B, A) with the same route: the two base runs show how much the numbers move on their own, and a test result has to be outside that range.

Record a route instead of writing it (only keys pressed while the window is in front; F12 stops):

```
route-replay record my-route.json --window "My Game"
route-replay plan my-route.json
```

Exit codes: 0 done, 1 run stopped early (window closed, paused too long) or no single target window (none or several match), 2 bad route or usage (also: files of the same tag exist), 3 start condition timed out, 130 Ctrl+C (also while waiting for the start conditions).

## Project structure

```
src/route_replay/
  keys.py       key names and scan codes (set 1)
  route.py      reading and checking route files
  timeline.py   cycles, merging, hold refreshes, screenshot marks
  plan.py       dry-run text
  waiters.py    start conditions (window, file, log line, delay)
  replayer.py   the run loop: foreground pause, watchdog, all keys up, shots + CSV
  winapi.py     ctypes: windows, foreground, SendInput, window rectangle, ImageGrab
  record.py     low-level keyboard hook recorder
  cli.py        the route-replay command
examples/       strafe-loop.json (16 s cycle), menu-taps.json (explicit events)
tests/          pytest tests (no real input is ever sent)
```

## Troubleshooting

- **Nothing happens in the game.** Check that the target window is in front (the run pauses otherwise) and that `route-replay windows` lists the title you used. Try `--verbose` to see every key change, and a short route with one long `W` hold to test.
- **`SendInput failed ... administrator`.** Windows blocks input from a normal program to a program running as administrator. Run the terminal as administrator too, or the game without it.
- **The target is the console.** Consoles and Windows Terminal often show the command line, which contains the title you typed; they and this process are left out of the window search.
- **`N windows whose title contains ...`.** Another window (a browser tab, a launcher, a folder) has the same title part. Use a longer title part, `{"match": "exact"}` or `"regex"`. If two windows have exactly the same title, close the other one.
- **`already has N files of tag ...`.** An earlier run used the same `--tag`. Pick a new tag (`base-b`) or pass `--overwrite` to replace its pictures and CSV.
- **Screenshots are black.** Some exclusive-fullscreen games cannot be copied from the screen. Use borderless or windowed mode.
- **Screenshots are cut off or too small on a high-DPI screen.** The tool asks Windows for per-monitor DPI awareness; if another wrapper starts Python without it, run `route-replay` directly.
- **A held key stops in the middle of a hold.** The replayer was late by more than the hold limit (for example a very slow screenshot). Raise `hold_limit_ms`; the watchdog log line says when it happened.
- **The route drifts in the game.** That is expected over long runs: physics and frame times differ. Keep runs short (a few minutes), restart from the same save, and use cycles that turn both ways.
- **Killed with Task Manager.** A hard kill cannot run any clean-up. If a key seems stuck afterwards, press and release it once. (Closing the console window is handled: the keys are let go first.)
- **A window switch at the exact moment of a key-down.** The foreground is checked right before each key-down, but Windows sends input to whatever window is in front when the call happens, so a switch in the microseconds between the two cannot be ruled out. Do not type in other windows during a run.

## Version

v0.1.0 (see [CHANGELOG.md](CHANGELOG.md)).

## License

MIT, see [LICENSE](LICENSE). Copyright 2026 M-Rocchinotti.
