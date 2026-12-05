"""The route-replay command line."""

from __future__ import annotations

import argparse
import atexit
import glob
import json
import re
import signal
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from . import __version__
from .keys import KEYS, UnknownKeyError, parse_key
from .plan import format_plan
from .route import Route, RouteError, WindowMatch, load_route
from .timeline import Timeline, TimelineError, build_timeline

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_START_TIMEOUT, EXIT_INTERRUPTED = 0, 1, 2, 3, 130


def _err(message: str) -> None:
    print(f"route-replay: {message}", file=sys.stderr)


def _find_target(api, match: WindowMatch):
    """The one window that matches, or None after printing why (none, or several)."""
    found = api.find_all(match)
    if len(found) == 1:
        return found[0]
    if not found:
        _err(f"no window whose {match.describe()} (see 'route-replay windows')")
    else:
        _err(f"{len(found)} windows whose {match.describe()}; make the match narrower "
             "(a longer title part, or 'exact' or 'regex' in the route):")
        for w in found:
            print(f'  "{w.title}"', file=sys.stderr)
    return None


def _earlier_shots(shots_dir: Path, tag: str) -> list[Path]:
    """Files of an earlier run with the same tag (they would be overwritten or mixed)."""
    if not shots_dir.is_dir():
        return []
    picture = re.compile(rf"{re.escape(tag)}-\d+\.png")
    return sorted(p for p in shots_dir.glob(f"{glob.escape(tag)}-*")
                  if p.name == f"{tag}-shots.csv" or picture.fullmatch(p.name))


def _load(path: str, window: str | None) -> tuple[Route, Timeline]:
    route = load_route(path)
    if window:
        route = replace(route, window=WindowMatch(window))
    return route, build_timeline(route)


def cmd_plan(args: argparse.Namespace) -> int:
    route, timeline = _load(args.route, args.window)
    if args.json:
        data = {
            "name": route.name,
            "duration_s": timeline.duration,
            "hold_limit_s": timeline.hold_limit_s,
            "actions": [{"t": a.t, "key": a.key.name, "action": a.kind}
                        for a in timeline.actions if args.refresh or a.kind != "refresh"],
            "shots": [{"index": s.index, "planned_s": s.planned, "at_s": s.at, "busy": s.busy}
                      for s in timeline.shots],
        }
        print(json.dumps(data, indent=2))
    else:
        print(format_plan(route, timeline, until=args.until, show_refresh=args.refresh))
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    route, timeline = _load(args.route, args.window)
    if args.dry_run:
        print(format_plan(route, timeline, until=args.until, show_refresh=args.refresh))
        print("\ndry run: nothing was sent")
        return EXIT_OK
    if route.window is None:
        _err("no target window: set 'window' in the route or pass --window "
             "(input is only sent while that window is in front)")
        return EXIT_USAGE

    from .replayer import Replayer
    from .waiters import StartTimeout, wait_for_start
    from .winapi import IS_WINDOWS, WinApi, WindowBackend, install_console_close_handler, make_dpi_aware

    if not IS_WINDOWS:
        _err("'run' needs Windows ('plan' and 'run --dry-run' work everywhere)")
        return EXIT_USAGE
    tag = args.tag or datetime.now().strftime("%Y%m%d-%H%M%S")
    shots_dir = Path(args.shots_dir) if timeline.shots else None
    if shots_dir is not None and not args.overwrite:
        earlier = _earlier_shots(shots_dir, tag)
        if earlier:
            _err(f"{shots_dir} already has {len(earlier)} files of tag '{tag}' "
                 f"({earlier[0].name}, ...); use another --tag or --overwrite")
            return EXIT_USAGE

    make_dpi_aware()
    api = WinApi()
    if not args.no_wait and route.start_when:
        try:
            wait_for_start(route.start_when, timeout_s=route.start_timeout_s, find_window=api.find)
        except StartTimeout as exc:
            _err(str(exc))
            return EXIT_START_TIMEOUT
    window = _find_target(api, route.window)
    if window is None:
        return EXIT_FAILED

    replayer = Replayer(timeline, WindowBackend(api, window), shots_dir=shots_dir, tag=tag,
                        max_pause_s=route.max_pause_s, verbose=args.verbose)
    atexit.register(replayer.all_up)
    close_handler = install_console_close_handler(replayer.all_up)  # noqa: F841 (kept alive)
    if hasattr(signal, "SIGBREAK"):  # Ctrl+Break
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    print(f'target: "{window.title}"  route: {route.name}  {timeline.duration:g} s, '
          f"{len(timeline.shots)} shots -> {shots_dir or '(none)'}  tag: {tag}")
    print("input is sent only while the target window is in front; Ctrl+C stops and lets go of all keys")
    try:
        result = replayer.run()
    except KeyboardInterrupt:
        print("interrupted: all keys let go")
        return EXIT_INTERRUPTED
    shots_ok = sum(1 for s in result.shots if s.path)
    print(f"{result.ended}: {result.route_time:.1f} s of route, {result.downs} downs, {result.ups} ups, "
          f"{result.refreshes} refreshes, {result.pauses} pauses, "
          f"{result.watchdog_releases} watchdog releases, {shots_ok}/{len(timeline.shots)} shots")
    return EXIT_OK if result.ended == "finished" else EXIT_FAILED


def cmd_windows(args: argparse.Namespace) -> int:
    from .winapi import IS_WINDOWS, WinApi

    if not IS_WINDOWS:
        _err("'windows' needs Windows")
        return EXIT_USAGE
    for w in WinApi().windows():
        print(w.title)
    return EXIT_OK


def cmd_keys(args: argparse.Namespace) -> int:
    for key in sorted(KEYS.values(), key=lambda k: (k.extended, k.scan)):
        code = f"0xE0{key.scan:02X}" if key.extended else f"0x{key.scan:02X}"
        print(f"{key.name:<16} {code}")
    print("\nAny other scan code: SC:0x1E, extended SC:0xE048. Aliases: ESCAPE RETURN SHIFT CTRL "
          "ALT PGUP PGDN DEL INS CAPS")
    return EXIT_OK


def cmd_record(args: argparse.Namespace) -> int:
    from .record import events_to_route, record_keys
    from .winapi import IS_WINDOWS, WinApi

    if not IS_WINDOWS:
        _err("'record' needs Windows")
        return EXIT_USAGE
    try:
        stop_key = parse_key(args.stop_key)
    except UnknownKeyError as exc:
        _err(str(exc))
        return EXIT_USAGE
    api = WinApi()
    match = WindowMatch(args.window)
    window = _find_target(api, match)
    if window is None:
        return EXIT_FAILED
    print(f'recording keys pressed while "{window.title}" is in front')
    events, stop_t = record_keys(api, window.hwnd, stop_key=stop_key, max_s=args.max_s)
    out = Path(args.out)
    route = events_to_route(events, stop_t=stop_t, name=out.stem, window=match)
    out.write_text(json.dumps(route, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}: {len(route['events'])} presses in {stop_t:.1f} s "
          f"(check it with: route-replay plan {out})")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="route-replay",
        description="Replay a timed keyboard route into a Windows game window and take timed "
                    "screenshots, for repeatable benchmark runs.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_plan_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("route", help="route file (JSON)")
        p.add_argument("--window", help="target window title (part of it); overrides the route")
        p.add_argument("--until", type=float, help="list only lines up to this time (seconds)")
        p.add_argument("--refresh", action="store_true", help="also list the refresh key-downs")

    p = sub.add_parser("plan", help="check a route and print its timeline (sends nothing)")
    add_plan_options(p)
    p.add_argument("--json", action="store_true", help="print the timeline as JSON")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("run", help="play a route into the target window")
    add_plan_options(p)
    p.add_argument("--dry-run", action="store_true", help="print the plan and send nothing")
    p.add_argument("--shots-dir", default="shots", help="folder for screenshots (default: shots)")
    p.add_argument("--tag", help="file name start for screenshots (default: date and time)")
    p.add_argument("--overwrite", action="store_true",
                   help="replace the screenshots and CSV of an earlier run with the same tag")
    p.add_argument("--no-wait", action="store_true", help="skip the route's start_when conditions")
    p.add_argument("--verbose", action="store_true", help="log every key down and up")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("windows", help="list window titles (to pick a target)")
    p.set_defaults(func=cmd_windows)

    p = sub.add_parser("keys", help="list key names and scan codes")
    p.set_defaults(func=cmd_keys)

    p = sub.add_parser("record", help="record key timings into a route file")
    p.add_argument("out", help="route file to write (JSON)")
    p.add_argument("--window", required=True,
                   help="target window title (part of it); only keys pressed while it is in front "
                        "are recorded")
    p.add_argument("--stop-key", default="F12", help="key that ends the recording (default: F12)")
    p.add_argument("--max-s", type=float, default=600.0, help="longest recording (default: 600 s)")
    p.set_defaults(func=cmd_record)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except RouteError as exc:
        _err("the route is not valid:")
        for problem in exc.problems:
            print(f"  {problem}", file=sys.stderr)
        return EXIT_USAGE
    except TimelineError as exc:
        _err(str(exc))
        return EXIT_USAGE
    except KeyboardInterrupt:  # for example while waiting for the start conditions
        _err("interrupted")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
