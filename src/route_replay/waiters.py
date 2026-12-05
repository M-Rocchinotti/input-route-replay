"""Waiting for the moment a run starts: a window, a file, a log line or a delay, in order."""

from __future__ import annotations

import codecs
import os
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .plan import describe_condition
from .route import Condition, DelayCondition, FileCondition, LogLineCondition, WindowCondition


class StartTimeout(TimeoutError):
    pass


class LogWatcher:
    """Finds a text in lines added to a log file after the watcher was made.

    Handles a file that does not exist yet, lines written in pieces, a last line without a line
    end, UTF-8 and UTF-16 (with a byte order mark), and a file that was truncated, deleted and
    made again, or rewritten from the start (then it reads from the start again). A rewrite is
    seen when the file gets smaller, when it is a different file (new file id or creation time),
    or when the bytes at its start are no longer the ones read before.
    """

    _HEAD = 64  # bytes kept from the start of the file to notice a rewrite

    def __init__(self, path: Path, contains: str):
        self.path = path
        self.contains = contains
        self._reset()
        stat = self._stat()
        if stat is not None:  # lines already in the file do not count
            self._identity = _identity(stat)
            self._head = self._read(0, min(stat.st_size, self._HEAD))
            self._encoding = _encoding(self._head)
            self._offset = stat.st_size

    def _reset(self) -> None:
        self._offset = 0
        self._identity: tuple | None = None
        self._head = b""
        self._encoding = "utf-8"
        self._decoder = None
        self._pending = ""  # the text after the last line end

    def _stat(self) -> os.stat_result | None:
        try:
            return self.path.stat()
        except OSError:
            return None

    def _read(self, offset: int, size: int) -> bytes:
        if size <= 0:
            return b""
        try:
            with self.path.open("rb") as f:
                f.seek(offset)
                return f.read(size)
        except OSError:
            return b""

    def _replaced(self, stat: os.stat_result) -> bool:
        if stat.st_size < self._offset:
            return True
        if self._identity is not None and _identity(stat) != self._identity:
            return True
        return bool(self._head) and self._read(0, len(self._head)) != self._head

    def found(self) -> bool:
        stat = self._stat()
        if stat is None:
            return False
        if self._replaced(stat):
            self._reset()
        if self._identity is None:
            self._identity = _identity(stat)
        if stat.st_size == self._offset:
            return False
        chunk = self._read(self._offset, stat.st_size - self._offset)
        if not chunk:
            return False
        if self._offset < self._HEAD:
            self._head = (self._head + chunk)[:self._HEAD]
            if self._offset == 0:
                self._encoding = _encoding(chunk)
        self._offset += len(chunk)
        if self._decoder is None:
            self._decoder = codecs.getincrementaldecoder(self._encoding)(errors="replace")
        lines = (self._pending + self._decoder.decode(chunk)).split("\n")
        # The last piece may be a line still being written; it is kept for the next read and
        # also searched now, so a last line without a line end is found too.
        self._pending = lines[-1]
        return any(self.contains in line for line in lines)


def _identity(stat: os.stat_result) -> tuple:
    """Which file this is: a new file at the same path gets a new id or creation time."""
    born = getattr(stat, "st_birthtime_ns", None)
    if born is None and sys.platform == "win32":
        born = stat.st_ctime_ns  # the creation time on Windows
    return (stat.st_dev, stat.st_ino, born)


def _encoding(head: bytes) -> str:
    if head.startswith(codecs.BOM_UTF16_LE):
        return "utf-16-le"
    if head.startswith(codecs.BOM_UTF16_BE):
        return "utf-16-be"
    return "utf-8"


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

    Every log watcher starts reading when this function is called and is read on every pass,
    so a log line written while an earlier condition is still being waited for is not missed,
    even when the log is rewritten later.
    """
    conditions = list(conditions)
    watchers = {i: LogWatcher(c.path, c.contains) for i, c in enumerate(conditions)
                if isinstance(c, LogLineCondition)}
    seen: set[int] = set()  # log conditions whose line has been written

    def read_logs() -> None:
        for i, watcher in watchers.items():
            if i not in seen and watcher.found():
                seen.add(i)

    deadline = clock() + timeout_s
    for i, cond in enumerate(conditions):
        log(f"waiting until {describe_condition(cond)}")
        delay_end = clock() + cond.seconds if isinstance(cond, DelayCondition) else None
        while True:
            read_logs()
            if isinstance(cond, WindowCondition):
                met = find_window(cond.match) is not None
            elif isinstance(cond, FileCondition):
                met = cond.path.exists()
            elif isinstance(cond, LogLineCondition):
                met = i in seen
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
