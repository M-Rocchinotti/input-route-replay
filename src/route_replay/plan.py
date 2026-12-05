"""The dry-run text: what a run would do, without sending anything."""

from __future__ import annotations

from pathlib import Path

from .route import (
    Condition,
    DelayCondition,
    FileCondition,
    LogLineCondition,
    Route,
    WindowCondition,
)
from .timeline import Timeline


def _show(path: Path) -> str:
    """A path relative to the current folder when it is inside it (shorter, no user folders)."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def describe_condition(cond: Condition) -> str:
    if isinstance(cond, WindowCondition):
        return f"a window whose {cond.match.describe()}"
    if isinstance(cond, FileCondition):
        return f"file {_show(cond.path)} exists"
    if isinstance(cond, LogLineCondition):
        return f'a new line in {_show(cond.path)} contains "{cond.contains}"'
    if isinstance(cond, DelayCondition):
        return f"{cond.seconds:g} s pass"
    raise TypeError(cond)


def format_plan(route: Route, timeline: Timeline, *, until: float | None = None,
                show_refresh: bool = False) -> str:
    """The plan as text. `until` limits the listed lines (not the summary) to that time."""
    counts = {"down": 0, "up": 0, "refresh": 0}
    for a in timeline.actions:
        counts[a.kind] += 1
    lines = [f"route: {route.name}"]
    lines.append("target window: " + (route.window.describe() if route.window else
                                      "(none set: input goes to whatever window is in front)"))
    if route.start_when:
        lines.append("start when: " + ", then ".join(describe_condition(c) for c in route.start_when)
                     + f" (give up after {route.start_timeout_s:g} s)")
    else:
        lines.append("start when: at once")
    lines.append(f"max duration: {timeline.duration:g} s   hold limit: {timeline.hold_limit_s:g} s "
                 f"(held keys are re-sent every {timeline.hold_limit_s / 2:g} s)")
    lines.append("keys: " + " ".join(k.name for k in timeline.keys))
    moved = sum(1 for s in timeline.shots if s.moved)
    busy = sum(1 for s in timeline.shots if s.busy)
    shot_note = f", {moved} moved off key changes" if moved else ""
    shot_note += f", {busy} with no quiet moment" if busy else ""
    lines.append(f"timeline: {counts['down']} downs, {counts['up']} ups, {counts['refresh']} refreshes, "
                 f"{len(timeline.shots)} shots{shot_note}")
    lines.append("")
    lines.append(f"{'t (s)':>10}  {'key':<10} action")

    rows: list[tuple[float, int, str]] = []
    for a in timeline.actions:
        if a.kind == "refresh" and not show_refresh:
            continue
        rows.append((a.t, 0, f"{a.t:10.3f}  {a.key.name:<10} {a.kind}"))
    for s in timeline.shots:
        note = ""
        if s.busy:
            note = "  (no quiet moment within reach: taken as planned)"
        elif s.moved:
            note = f"  (moved from {s.planned:.3f})"
        rows.append((s.at, 1, f"{s.at:10.3f}  {'':<10} shot {s.index:02d}{note}"))
    rows.sort(key=lambda r: (r[0], r[1]))
    hidden = 0
    for t, _, text in rows:
        if until is not None and t > until:
            hidden += 1
            continue
        lines.append(text)
    if hidden:
        lines.append(f"... {hidden} more lines after {until:g} s")
    return "\n".join(lines)
