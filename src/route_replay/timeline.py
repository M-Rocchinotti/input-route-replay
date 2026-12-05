"""Turning a route into a flat, sorted list of key actions and screenshot marks.

Rules:
- Presses of the same key that overlap are merged into one hold (no "down while down").
- A hold longer than half the hold limit gets "refresh" key-downs every hold_limit / 2 seconds,
  like keyboard auto-repeat. The replayer's watchdog lets go of any key whose last down or
  refresh is older than the hold limit, so a stalled replayer never leaves a key held down.
- Screenshot marks are moved later (in small steps) until no key goes down or up close to them,
  so the picture is not taken at the moment of a key change and does not delay one. (A key may
  still be held while the picture is taken.)
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass

from .keys import Key
from .route import Press, Route, ShotPlan

MAX_ACTIONS = 1_000_000
MAX_SHOTS = 10_000
_TICK = 1e-6  # times are rounded to this
_EPS = 1e-9


@dataclass(frozen=True)
class Action:
    t: float
    key: Key
    kind: str  # "down", "up" or "refresh" (a repeated down while held)


@dataclass(frozen=True)
class ShotMark:
    index: int
    planned: float
    at: float
    busy: bool = False  # no quiet moment found within max_shift_s; taken at the planned time

    @property
    def moved(self) -> bool:
        return abs(self.at - self.planned) > _EPS


@dataclass(frozen=True)
class Timeline:
    actions: tuple[Action, ...]
    shots: tuple[ShotMark, ...]
    duration: float
    hold_limit_s: float

    @property
    def keys(self) -> list[Key]:
        return sorted({a.key for a in self.actions}, key=lambda k: k.name)


class TimelineError(ValueError):
    pass


def expand_presses(route: Route) -> list[Press]:
    """Every press of the route (cycles repeated), cut at max_duration_s."""
    end = route.max_duration_s
    out: list[Press] = list(route.presses)
    for cycle in route.cycles:
        k = 0
        while cycle.count is None or k < cycle.count:
            offset = cycle.start_s + k * cycle.period_s
            if offset >= end:
                break
            out.extend(Press(p.key, offset + p.start, offset + p.end) for p in cycle.presses)
            if len(out) > MAX_ACTIONS:
                raise TimelineError(f"the route expands to more than {MAX_ACTIONS} presses")
            k += 1
    clipped = []
    for p in out:
        if p.start >= end:
            continue
        clipped.append(Press(p.key, p.start, min(p.end, end)))
    return clipped


def merge_presses(presses: list[Press]) -> list[Press]:
    """Overlapping presses of one key become one press. Presses that only touch stay separate."""
    by_key: dict[Key, list[Press]] = {}
    for p in presses:
        by_key.setdefault(p.key, []).append(p)
    merged: list[Press] = []
    for key, items in by_key.items():
        items.sort(key=lambda p: (p.start, p.end))
        current = items[0]
        for p in items[1:]:
            if p.start < current.end - _EPS:
                current = Press(key, current.start, max(current.end, p.end))
            else:
                merged.append(current)
                current = p
        merged.append(current)
    return merged


_ORDER = {"up": 0, "down": 1, "refresh": 2}


def build_actions(presses: list[Press], hold_limit_s: float) -> list[Action]:
    """Down, refresh and up actions for merged presses, sorted (ups before downs at the same time)."""
    refresh = hold_limit_s / 2.0
    actions: list[Action] = []
    for p in presses:
        start = round(p.start, 6)
        # The up must come strictly after the down: at the same time it would sort first and
        # leave the key held until the watchdog lets go.
        end = max(round(p.end, 6), round(start + _TICK, 6))
        actions.append(Action(start, p.key, "down"))
        k = 1
        while p.start + k * refresh < p.end - _EPS:
            actions.append(Action(round(p.start + k * refresh, 6), p.key, "refresh"))
            k += 1
        actions.append(Action(end, p.key, "up"))
    if len(actions) > MAX_ACTIONS:
        raise TimelineError(f"the route expands to more than {MAX_ACTIONS} key actions")
    actions.sort(key=lambda a: (a.t, _ORDER[a.kind], a.key.name))
    return actions


def plan_shots(plan: ShotPlan, actions: list[Action], duration: float) -> list[ShotMark]:
    """Screenshot marks, each moved off key changes (downs and ups of the avoided keys)."""
    planned = set(plan.at_s)
    if plan.every_s:
        t = plan.first_s if plan.first_s is not None else plan.every_s
        k = 0
        while t + k * plan.every_s < duration - _EPS:
            planned.add(round(t + k * plan.every_s, 6))
            k += 1
            if len(planned) > MAX_SHOTS:
                break
    if len(planned) > MAX_SHOTS:
        raise TimelineError(f"the route plans more than {MAX_SHOTS} screenshots "
                            "(raise shots.every_s)")
    edges = sorted(a.t for a in actions if a.kind != "refresh"
                   and (plan.avoid_keys is None or a.key.name in plan.avoid_keys))
    clear = plan.clear_ms / 1000.0
    step = plan.step_ms / 1000.0

    def near_edge(t: float) -> bool:
        i = bisect.bisect_left(edges, t - clear + _EPS)
        return i < len(edges) and edges[i] < t + clear - _EPS

    marks = []
    for index, t in enumerate(sorted(planned), start=1):
        at, busy, k = t, True, 0
        while at < duration - _EPS and at - t <= plan.max_shift_s + _EPS:
            if not near_edge(at):
                busy = False
                break
            k += 1
            at = round(t + k * step, 6)
        marks.append(ShotMark(index, t, t if busy else at, busy))
    return marks


def build_timeline(route: Route) -> Timeline:
    hold_limit_s = route.hold_limit_ms / 1000.0
    presses = merge_presses(expand_presses(route))
    actions = build_actions(presses, hold_limit_s)
    shots = plan_shots(route.shots, actions, route.max_duration_s)
    return Timeline(tuple(actions), tuple(shots), route.max_duration_s, hold_limit_s)
