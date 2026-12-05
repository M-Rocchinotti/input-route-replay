"""Playing a timeline into a window, with the safety rules.

- Key-downs are sent only while the target window is in front: the foreground is checked on
  every pass and again right before each key-down. When the window is not in front, every held
  key is let go and the route clock stops; when it is back, held keys are pressed again and the
  route goes on where it stopped. (Windows sends input to whatever window is in front at the
  moment of the call, so a switch within the few microseconds between the check and the call
  cannot be ruled out.)
- A watchdog thread lets go of any key whose last down or refresh is older than the hold limit,
  so a replayer that stalls never leaves a key held down.
- When the run ends for any reason (done, error, Ctrl+C), every key of the route is let go.
"""

from __future__ import annotations

import csv
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from .keys import Key
from .timeline import ShotMark, Timeline


class Backend(Protocol):
    def key(self, key: Key, down: bool) -> None: ...
    def foreground(self) -> bool: ...
    def alive(self) -> bool: ...
    def title(self) -> str: ...
    def screenshot(self, path: Path) -> tuple[int, int]: ...


@dataclass
class ShotResult:
    mark: ShotMark
    route_t: float
    path: Path | None
    title: str
    error: str = ""


@dataclass
class RunResult:
    ended: str = "finished"  # finished | window closed | paused too long | interrupted | error
    route_time: float = 0.0
    downs: int = 0
    ups: int = 0
    refreshes: int = 0
    pauses: int = 0
    watchdog_releases: int = 0
    shots: list[ShotResult] = field(default_factory=list)


class Replayer:
    def __init__(
        self,
        timeline: Timeline,
        backend: Backend,
        *,
        shots_dir: Path | None = None,
        tag: str = "run",
        max_pause_s: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = print,
        tick_s: float = 0.01,
        watchdog_thread: bool = True,
        verbose: bool = False,
    ):
        self.timeline = timeline
        self.backend = backend
        self.shots_dir = shots_dir
        self.tag = tag
        self.max_pause_s = max_pause_s
        self.clock = clock
        self.sleep = sleep
        self.log = log
        self.tick_s = tick_s
        self.use_watchdog_thread = watchdog_thread
        self.verbose = verbose
        self.result = RunResult()
        self._held: dict[Key, float] = {}  # key -> deadline (clock time)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._csv_started = False  # the first shot of a run starts a new CSV file

    # --- key state -------------------------------------------------------------------------

    def held_keys(self) -> list[Key]:
        with self._lock:
            return sorted(self._held, key=lambda k: k.name)

    def _press(self, key: Key, kind: str) -> None:
        with self._lock:
            self.backend.key(key, True)
            self._held[key] = self.clock() + self.timeline.hold_limit_s
        if kind == "refresh":
            self.result.refreshes += 1
        else:
            self.result.downs += 1

    def _release(self, key: Key) -> None:
        with self._lock:
            self.backend.key(key, False)
            self._held.pop(key, None)
        self.result.ups += 1

    def release_overdue(self, now: float) -> list[Key]:
        """Let go of every key whose hold limit has run out. Returns those keys."""
        released = []
        with self._lock:
            for key, deadline in list(self._held.items()):
                if now >= deadline:
                    try:
                        self.backend.key(key, False)
                    finally:
                        del self._held[key]
                    released.append(key)
        for key in released:
            self.result.watchdog_releases += 1
            self.log(f"watchdog: let go of {key.name} (held past the "
                     f"{self.timeline.hold_limit_s:g} s hold limit without a refresh)")
        return released

    def all_up(self) -> None:
        """Let go of every key the route uses (also keys this run does not think are held)."""
        with self._lock:
            for key in self.timeline.keys:
                try:
                    self.backend.key(key, False)
                except Exception as exc:  # keep letting go of the other keys
                    self.log(f"could not let go of {key.name}: {exc}")
            self._held.clear()

    def _watchdog(self) -> None:
        while not self._stop.wait(0.05):
            try:
                self.release_overdue(time.monotonic())
            except Exception as exc:
                self.log(f"watchdog error: {exc}")

    # --- run --------------------------------------------------------------------------------

    def _pause(self, route_t: float) -> float | None:
        """Wait until the target is in front again. Returns the paused seconds, or None to stop."""
        held = self.held_keys()
        for key in held:
            self._release(key)
        self.result.pauses += 1
        self.log(f"{route_t:8.2f} s  paused: the target window is not in front"
                 + (f" (let go of {' '.join(k.name for k in held)})" if held else ""))
        start = self.clock()
        while not self.backend.foreground():
            if not self.backend.alive():
                self.result.ended = "window closed"
                return None
            if self.clock() - start > self.max_pause_s:
                self.result.ended = "paused too long"
                self.log(f"stopped: the target window was not in front for {self.max_pause_s:g} s")
                return None
            self.sleep(0.1)
        paused = self.clock() - start
        for key in held:
            self._press(key, "down")
        self.log(f"{route_t:8.2f} s  resumed after {paused:.1f} s"
                 + (f" (pressed {' '.join(k.name for k in held)} again)" if held else ""))
        return paused

    def _shot(self, mark: ShotMark, route_t: float) -> None:
        title = ""
        try:
            title = self.backend.title()
        except Exception:
            pass
        if self.shots_dir is None:
            self.result.shots.append(ShotResult(mark, route_t, None, title, "no shots folder"))
            return
        path = self.shots_dir / f"{self.tag}-{mark.index:02d}.png"
        try:
            width, height = self.backend.screenshot(path)
        except Exception as exc:
            self.result.shots.append(ShotResult(mark, route_t, None, title, str(exc)))
            self.log(f"{route_t:8.2f} s  shot {mark.index:02d} FAILED: {exc}")
            return
        self.result.shots.append(ShotResult(mark, route_t, path, title))
        self.log(f"{route_t:8.2f} s  shot {mark.index:02d} -> {path} ({width}x{height})"
                 + (f" | {title}" if title else ""))
        self._append_csv(mark, route_t, path, width, height, title)

    def _append_csv(self, mark: ShotMark, route_t: float, path: Path, width: int, height: int,
                    title: str) -> None:
        csv_path = self.shots_dir / f"{self.tag}-shots.csv"
        new = not self._csv_started
        self._csv_started = True
        with csv_path.open("w" if new else "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if new:
                writer.writerow(["index", "planned_s", "route_s", "time", "file", "width",
                                 "height", "window_title"])
            writer.writerow([mark.index, f"{mark.at:.3f}", f"{route_t:.3f}",
                             datetime.now().isoformat(timespec="milliseconds"), path.name,
                             width, height, title])

    def run(self) -> RunResult:
        actions = self.timeline.actions
        shots = self.timeline.shots
        duration = self.timeline.duration
        ai = si = 0
        paused_total = 0.0
        route_t = 0.0
        start = self.clock()
        watchdog = None
        if self.use_watchdog_thread:
            watchdog = threading.Thread(target=self._watchdog, name="key-watchdog", daemon=True)
            watchdog.start()
        try:
            while True:
                route_t = self.clock() - start - paused_total
                if not self.backend.alive():
                    self.result.ended = "window closed"
                    self.log(f"{route_t:8.2f} s  stopped: the target window is gone")
                    break
                if not self.backend.foreground():
                    paused = self._pause(route_t)
                    if paused is None:
                        break
                    paused_total += paused
                    continue
                if route_t >= duration:
                    break
                while ai < len(actions) and actions[ai].t <= route_t:
                    action = actions[ai]
                    if action.kind != "up" and not self.backend.foreground():
                        break  # the window lost the focus: the next pass pauses
                    ai += 1
                    if action.kind == "up":
                        self._release(action.key)
                    else:
                        self._press(action.key, action.kind)
                    if self.verbose and action.kind != "refresh":
                        self.log(f"{route_t:8.2f} s  {action.key.name} {action.kind}")
                if si < len(shots) and shots[si].at <= route_t:
                    self._shot(shots[si], route_t)
                    si += 1
                self.release_overdue(self.clock())
                upcoming = [duration]
                if ai < len(actions):
                    upcoming.append(actions[ai].t)
                if si < len(shots):
                    upcoming.append(shots[si].at)
                wait = min(upcoming) - route_t
                self.sleep(min(max(wait, 0.0), self.tick_s))
        except KeyboardInterrupt:
            self.result.ended = "interrupted"
            raise
        except Exception:
            self.result.ended = "error"
            raise
        finally:
            self._stop.set()
            if watchdog is not None:
                watchdog.join(timeout=1.0)
            self.all_up()
            self.result.route_time = min(route_t, duration)
        return self.result
