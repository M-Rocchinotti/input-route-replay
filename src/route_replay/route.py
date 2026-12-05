"""Reading and checking a route file (JSON).

A route is a timeline of key presses relative to the moment the run starts. Every problem in
the file is collected and reported at once, with the place it was found ("cycles[0].events[2]").
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .keys import Key, UnknownKeyError, parse_key

DEFAULT_HOLD_LIMIT_MS = 2500
DEFAULT_TAP_MS = 100
MIN_HOLD_MS = 1  # shorter holds would round to a down and an up at the same time
MAX_DURATION_S = 86400  # one day


class RouteError(ValueError):
    """The route file is not valid. `problems` lists every problem found."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("\n".join(problems))


@dataclass(frozen=True)
class Press:
    """A key held from `start` to `end` (seconds)."""

    key: Key
    start: float
    end: float


@dataclass(frozen=True)
class WindowMatch:
    text: str
    mode: str = "contains"  # contains | exact | regex

    def matches(self, title: str) -> bool:
        if self.mode == "exact":
            return title == self.text
        if self.mode == "regex":
            return re.search(self.text, title) is not None
        return self.text.lower() in title.lower()

    def describe(self) -> str:
        verb = {"contains": "contains", "exact": "is", "regex": "matches"}[self.mode]
        return f'title {verb} "{self.text}"'


@dataclass(frozen=True)
class WindowCondition:
    match: WindowMatch


@dataclass(frozen=True)
class FileCondition:
    path: Path


@dataclass(frozen=True)
class LogLineCondition:
    path: Path
    contains: str


@dataclass(frozen=True)
class DelayCondition:
    seconds: float


Condition = WindowCondition | FileCondition | LogLineCondition | DelayCondition


@dataclass(frozen=True)
class Cycle:
    """`presses` (times inside one cycle) repeated every `period_s` from `start_s`."""

    start_s: float
    period_s: float
    count: int | None
    presses: tuple[Press, ...]


@dataclass(frozen=True)
class ShotPlan:
    every_s: float | None = None
    first_s: float | None = None
    at_s: tuple[float, ...] = ()
    clear_ms: float = 500.0
    step_ms: float = 250.0
    max_shift_s: float = 5.0
    avoid_keys: frozenset[str] | None = None  # None = every key


@dataclass(frozen=True)
class Route:
    name: str
    max_duration_s: float
    hold_limit_ms: float = DEFAULT_HOLD_LIMIT_MS
    window: WindowMatch | None = None
    start_when: tuple[Condition, ...] = ()
    start_timeout_s: float = 600.0
    max_pause_s: float = 120.0
    presses: tuple[Press, ...] = ()
    cycles: tuple[Cycle, ...] = ()
    shots: ShotPlan = field(default_factory=ShotPlan)
    source: Path | None = None


class _Checker:
    """Collects problems while reading a JSON object."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def fail(self, where: str, message: str) -> None:
        self.problems.append(f"{where}: {message}" if where else message)

    def obj(self, value: Any, where: str, allowed: set[str]) -> dict:
        if not isinstance(value, dict):
            self.fail(where, f"must be an object, got {type(value).__name__}")
            return {}
        for name in sorted(set(value) - allowed):
            self.fail(where, f"unknown field {name!r} (allowed: {', '.join(sorted(allowed))})")
        return value

    def number(self, data: dict, name: str, where: str, *, default: Any = None,
               minimum: float | None = None, above: float | None = None,
               maximum: float | None = None) -> Any:
        if name not in data or data[name] is None:
            if default is _REQUIRED:
                self.fail(where, f"{name!r} is required")
                return None
            return default
        value = data[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self.fail(where, f"{name!r} must be a number, got {value!r}")
            return default if default is not _REQUIRED else None
        if not _finite(value):
            # NaN passes every comparison below, and an endless number never ends a loop
            self.fail(where, f"{name!r} must be a finite number, got {value!r}")
            return default if default is not _REQUIRED else None
        if minimum is not None and value < minimum:
            self.fail(where, f"{name!r} must be at least {minimum}, got {value}")
        if above is not None and value <= above:
            self.fail(where, f"{name!r} must be more than {above}, got {value}")
        if maximum is not None and value > maximum:
            self.fail(where, f"{name!r} must be at most {maximum}, got {value}")
        return float(value)

    def text(self, data: dict, name: str, where: str, *, required: bool = False) -> str | None:
        value = data.get(name)
        if value is None:
            if required:
                self.fail(where, f"{name!r} is required")
            return None
        if not isinstance(value, str) or not value:
            self.fail(where, f"{name!r} must be a non-empty string, got {value!r}")
            return None
        return value

    def key(self, value: Any, where: str) -> Key | None:
        try:
            return parse_key(value)
        except UnknownKeyError as exc:
            self.fail(where, str(exc))
            return None


_REQUIRED = object()


def _finite(value: int | float) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:  # an int too large for a float
        return False


_EVENT_FIELDS = {"t", "key", "action", "hold_ms"}


def _read_events(chk: _Checker, events: Any, where: str) -> list[Press]:
    """Turn down/up/tap events into presses. A down must be followed by an up of the same key."""
    if events is None:
        return []
    if not isinstance(events, list):
        chk.fail(where, "must be a list of events")
        return []
    presses: list[Press] = []
    edges: list[tuple[float, int, Key, str, str]] = []  # (t, order, key, action, where)
    for i, raw in enumerate(events):
        at = f"{where}[{i}]"
        data = chk.obj(raw, at, _EVENT_FIELDS)
        if not data:
            continue
        t = chk.number(data, "t", at, default=_REQUIRED, minimum=0)
        key = chk.key(data.get("key"), at)
        action = data.get("action", "tap" if "hold_ms" in data else None)
        if action not in ("down", "up", "tap"):
            chk.fail(at, f"'action' must be 'down', 'up' or 'tap', got {action!r}")
            continue
        if action != "tap" and "hold_ms" in data:
            chk.fail(at, "'hold_ms' only goes with action 'tap'")
        if t is None or key is None:
            continue
        if action == "tap":
            hold = chk.number(data, "hold_ms", at, default=DEFAULT_TAP_MS, minimum=MIN_HOLD_MS)
            if hold:
                presses.append(Press(key, t, t + hold / 1000.0))
        else:
            edges.append((t, 0 if action == "up" else 1, key, action, at))

    # Ups sort before downs at the same time, so "up at 2, down at 2" lets go and presses again.
    edges.sort(key=lambda e: (e[0], e[1]))
    same_time_downs: set[int] = set()  # downs already reported with their up
    down_at: dict[Key, tuple[float, str]] = {}
    for n, (t, _order, key, action, at) in enumerate(edges):
        if action == "down":
            if n in same_time_downs:
                continue
            if key in down_at:
                chk.fail(at, f"{key.name} goes down at {t:g} s but is already down since "
                             f"{down_at[key][0]:g} s ({down_at[key][1]})")
            else:
                down_at[key] = (t, at)
        elif key in down_at:
            start, _ = down_at.pop(key)
            if (t - start) * 1000.0 >= MIN_HOLD_MS - 1e-6:
                presses.append(Press(key, start, t))
            else:
                chk.fail(at, f"{key.name} is held for less than {MIN_HOLD_MS} ms "
                             f"({start:g} s to {t:g} s)")
        else:
            twin = _same_time_down(edges, n)
            if twin is not None:
                same_time_downs.add(twin)
                chk.fail(at, f"{key.name} goes up at the same time it goes down ({t:g} s)")
            else:
                chk.fail(at, f"{key.name} goes up at {t:g} s but is not down")
    for key, (t, at) in down_at.items():
        chk.fail(at, f"{key.name} goes down at {t:g} s and never comes up "
                     "(add an 'up' event or use 'tap' with 'hold_ms')")
    return presses


def _same_time_down(edges: list[tuple[float, int, Key, str, str]], n: int) -> int | None:
    """Index of a down of the same key at the same time as the up at `n` (sorted after it)."""
    t, key = edges[n][0], edges[n][2]
    for m in range(n + 1, len(edges)):
        if edges[m][0] != t:
            break
        if edges[m][2] == key and edges[m][3] == "down":
            return m
    return None


def _read_window(chk: _Checker, value: Any, where: str) -> WindowMatch | None:
    if value is None:
        return None
    if isinstance(value, str):
        if not value:
            chk.fail(where, "must not be empty")
            return None
        return WindowMatch(value)
    data = chk.obj(value, where, {"title", "match"})
    title = chk.text(data, "title", where, required=True)
    mode = data.get("match", "contains")
    if mode not in ("contains", "exact", "regex"):
        chk.fail(where, f"'match' must be 'contains', 'exact' or 'regex', got {mode!r}")
        return None
    if mode == "regex" and title:
        try:
            re.compile(title)
        except re.error as exc:
            chk.fail(where, f"bad regex {title!r}: {exc}")
            return None
    return WindowMatch(title, mode) if title else None


def _read_conditions(chk: _Checker, value: Any, base: Path) -> list[Condition]:
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    out: list[Condition] = []
    for i, raw in enumerate(items):
        at = f"start_when[{i}]"
        data = chk.obj(raw, at, {"window", "file", "log_line", "delay_s"})
        if len(data) != 1:
            if data:
                chk.fail(at, "give exactly one of 'window', 'file', 'log_line', 'delay_s' "
                             "(use a list for several, they are waited for in order)")
            continue
        kind, arg = next(iter(data.items()))
        if kind == "window":
            match = _read_window(chk, arg, f"{at}.window")
            if match:
                out.append(WindowCondition(match))
        elif kind == "file":
            if isinstance(arg, str) and arg:
                out.append(FileCondition(base / arg))
            else:
                chk.fail(at, "'file' must be a path")
        elif kind == "log_line":
            line = chk.obj(arg, f"{at}.log_line", {"path", "contains"})
            path = chk.text(line, "path", f"{at}.log_line", required=True)
            contains = chk.text(line, "contains", f"{at}.log_line", required=True)
            if path and contains:
                out.append(LogLineCondition(base / path, contains))
        else:
            seconds = chk.number(data, "delay_s", at, minimum=0)
            if seconds is not None:
                out.append(DelayCondition(seconds))
    return out


def _read_cycles(chk: _Checker, value: Any) -> list[Cycle]:
    if value is None:
        return []
    if not isinstance(value, list):
        chk.fail("cycles", "must be a list")
        return []
    out = []
    for i, raw in enumerate(value):
        at = f"cycles[{i}]"
        data = chk.obj(raw, at, {"start_s", "period_s", "count", "events", "name"})
        if not data:
            continue
        start = chk.number(data, "start_s", at, default=0.0, minimum=0)
        period = chk.number(data, "period_s", at, default=_REQUIRED, above=0)
        count = data.get("count")
        if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
            chk.fail(at, f"'count' must be a whole number of 1 or more, got {count!r}")
            count = None
        presses = _read_events(chk, data.get("events"), f"{at}.events")
        if not presses and "events" in data:
            chk.fail(at, "has no key presses")
        if period:
            for p in presses:
                if p.end > period + 1e-9:
                    chk.fail(at, f"{p.key.name} is held until {p.end:g} s, past the end of the "
                                 f"{period:g} s cycle (the next round would overlap)")
        if period is not None and start is not None:
            out.append(Cycle(start, period, count, tuple(presses)))
    return out


def _read_shots(chk: _Checker, value: Any) -> ShotPlan:
    if value is None:
        return ShotPlan()
    where = "shots"
    data = chk.obj(value, where, {"every_s", "first_s", "at_s", "clear_ms", "step_ms",
                                  "max_shift_s", "avoid_keys"})
    every = chk.number(data, "every_s", where, above=0)
    first = chk.number(data, "first_s", where, minimum=0)
    at_s = data.get("at_s", [])
    if not isinstance(at_s, list) or any(
            isinstance(x, bool) or not isinstance(x, (int, float)) or not _finite(x) or x < 0
            for x in at_s):
        chk.fail(where, "'at_s' must be a list of times (finite seconds, 0 or more)")
        at_s = []
    avoid = data.get("avoid_keys")
    avoid_names = None
    if avoid is not None:
        if not isinstance(avoid, list):
            chk.fail(where, "'avoid_keys' must be a list of key names")
        else:
            keys = [chk.key(k, f"{where}.avoid_keys") for k in avoid]
            avoid_names = frozenset(k.name for k in keys if k)
    return ShotPlan(
        every_s=every,
        first_s=first,
        at_s=tuple(float(x) for x in at_s),
        clear_ms=chk.number(data, "clear_ms", where, default=500.0, minimum=0),
        step_ms=chk.number(data, "step_ms", where, default=250.0, minimum=10),
        max_shift_s=chk.number(data, "max_shift_s", where, default=5.0, minimum=0, maximum=60),
        avoid_keys=avoid_names,
    )


_TOP_FIELDS = {"name", "description", "window", "start_when", "start_timeout_s", "max_pause_s",
               "max_duration_s", "hold_limit_ms", "events", "cycles", "shots"}


def parse_route(data: Any, *, base: Path = Path("."), source: Path | None = None,
                name: str = "route") -> Route:
    """Check a route already read from JSON. Raises RouteError with every problem found."""
    chk = _Checker()
    if not isinstance(data, dict):
        raise RouteError([f"a route must be a JSON object, got {type(data).__name__}"])
    data = chk.obj(data, "", _TOP_FIELDS)
    max_duration = chk.number(data, "max_duration_s", "", default=_REQUIRED, above=0,
                              maximum=MAX_DURATION_S)
    hold_limit = chk.number(data, "hold_limit_ms", "", default=float(DEFAULT_HOLD_LIMIT_MS),
                            minimum=200, maximum=60000)
    route_name = data.get("name", name)
    if not isinstance(route_name, str):
        chk.fail("", f"'name' must be a string, got {route_name!r}")
        route_name = name
    window = _read_window(chk, data.get("window"), "window")
    start_when = _read_conditions(chk, data.get("start_when"), base)
    start_timeout = chk.number(data, "start_timeout_s", "", default=600.0, above=0)
    max_pause = chk.number(data, "max_pause_s", "", default=120.0, above=0)
    presses = _read_events(chk, data.get("events"), "events")
    cycles = _read_cycles(chk, data.get("cycles"))
    shots = _read_shots(chk, data.get("shots"))
    if not presses and not cycles:
        chk.fail("", "the route has no key presses (add 'events' or 'cycles')")
    if max_duration:
        for t in shots.at_s:
            if t >= max_duration:
                chk.fail("shots", f"shot at {t:g} s is not before max_duration_s ({max_duration:g} s)")
    if chk.problems:
        raise RouteError(chk.problems)
    return Route(
        name=route_name,
        max_duration_s=max_duration,
        hold_limit_ms=hold_limit,
        window=window,
        start_when=tuple(start_when),
        start_timeout_s=start_timeout,
        max_pause_s=max_pause,
        presses=tuple(presses),
        cycles=tuple(cycles),
        shots=shots,
        source=source,
    )


def load_route(path: str | Path) -> Route:
    """Read and check a route file. Paths inside it are relative to the file's folder."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise RouteError([f"cannot read {path}: {exc.strerror or exc}"]) from None
    try:
        data = json.loads(text, parse_constant=_refuse_constant)
    except json.JSONDecodeError as exc:
        raise RouteError([f"{path}: not valid JSON: {exc.msg} at line {exc.lineno}, "
                          f"column {exc.colno}"]) from None
    except _NonFiniteError as exc:
        raise RouteError([f"{path}: {exc.name} at line {_line_of_constant(text, exc.name)} is not "
                          "allowed (use a finite number)"]) from None
    return parse_route(data, base=path.resolve().parent, source=path, name=path.stem)


class _NonFiniteError(ValueError):
    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


def _refuse_constant(name: str) -> float:
    """json.loads reads NaN, Infinity and -Infinity by default; a route must not contain them."""
    raise _NonFiniteError(name)


# A JSON string (skipped) or one of the constants json.loads accepts outside standard JSON.
_CONSTANT_RE = re.compile(r'"(?:\\.|[^"\\])*"|(-?Infinity|NaN)')


def _line_of_constant(text: str, name: str) -> int:
    for match in _CONSTANT_RE.finditer(text):
        if match.group(1) == name:
            return text.count("\n", 0, match.start()) + 1
    return 0
