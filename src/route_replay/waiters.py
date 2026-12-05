"""Waiting for the moment a run starts: a window, a file, a log line or a delay, in order."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .plan import describe_condition
from .route import Condition, DelayCondition, FileCondition, LogLineCondition, WindowCondition


class StartTimeout(TimeoutError):
    pass


class LogWatcher:
    """Finds a text in lines added to a log file after the watcher was made.

    Handles a file that does not exist yet, lines written in pieces, and a file that was
    truncated or replaced (then it reads from the start again).
    """

    def __init__(self, path: Path, contains: str):
        self.path = path
        self.contains = contains
        self._offset = self._size()
        self._partial = ""

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def found(self) -> bool:
        size = self._size()
        if size < self._offset:
            self._offset, self._partial = 0, ""
        if size == self._offset:
            return False
        try:
            with self.path.open("rb") as f:
                f.seek(self._offset)
                chunk = f.read(size - self._offset)
        except OSError:
            return False
        self._offset += len(chunk)
        text = self._partial + chunk.decode("utf-8", errors="replace")
        lines = text.split("\n")
        self._partial = lines.pop()  # the last piece may be a line still being written
        return any(self.contains in line for line in lines)


def wait_for_start(
    conditions: Iterable[Condition],
    *,
    timeout_s: float,
    find_window: Callable[[object], object | None],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    poll_s: float = 0.25,
    log: Callable[[str], None] = print,
) -> None:
    """Wait for each condition in turn. Raises StartTimeout after `timeout_s` in all.

    Log watchers start reading when this function is called, so a log line written while an
    earlier condition is still being waited for is not missed.
    """
    conditions = list(conditions)
    watchers = {i: LogWatcher(c.path, c.contains) for i, c in enumerate(conditions)
                if isinstance(c, LogLineCondition)}
    deadline = clock() + timeout_s
    for i, cond in enumerate(conditions):
        log(f"waiting until {describe_condition(cond)}")
        delay_end = clock() + cond.seconds if isinstance(cond, DelayCondition) else None
        while True:
            if isinstance(cond, WindowCondition):
                met = find_window(cond.match) is not None
            elif isinstance(cond, FileCondition):
                met = cond.path.exists()
            elif isinstance(cond, LogLineCondition):
                met = watchers[i].found()
            else:
                met = clock() >= delay_end
            if met:
                break
            now = clock()
            if now >= deadline:
                raise StartTimeout(f"gave up after {timeout_s:g} s waiting until "
                                   f"{describe_condition(cond)}")
            wait = poll_s if delay_end is None else min(poll_s, max(delay_end - now, 0.0))
            sleep(min(wait, max(deadline - now, 0.0)) or 0.001)
