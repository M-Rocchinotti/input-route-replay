import pytest

from route_replay.route import (
    DelayCondition,
    FileCondition,
    LogLineCondition,
    WindowCondition,
    WindowMatch,
)
from route_replay.waiters import LogWatcher, StartTimeout, wait_for_start


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.on_sleep = []  # callables run after each sleep

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds > 0, "never busy-wait"
        self.now += seconds
        for fn in self.on_sleep:
            fn(self.now)


def run(conditions, clock, *, timeout=60.0, windows=()):
    logs = []

    def find_window(match):
        return next((w for w in windows if match.matches(w)), None)

    wait_for_start(conditions, timeout_s=timeout, find_window=find_window, clock=clock,
                   sleep=clock.sleep, log=logs.append)
    return logs


def test_delay_waits_that_long():
    clock = FakeClock()
    run([DelayCondition(3.0)], clock)
    assert clock.now == pytest.approx(3.0)


def test_conditions_are_waited_for_in_order(tmp_path):
    clock = FakeClock()
    flag = tmp_path / "ready.flag"
    clock.on_sleep.append(lambda now: flag.touch() if now >= 2.0 else None)
    logs = run([FileCondition(flag), DelayCondition(1.0)], clock)
    assert clock.now == pytest.approx(3.0)
    assert logs[0].startswith("waiting until file") and logs[1] == "waiting until 1 s pass"


def test_window_condition():
    clock = FakeClock()
    run([WindowCondition(WindowMatch("game"))], clock, windows=["My Game - 60 fps"])
    assert clock.now == 0.0


def test_timeout_names_the_condition(tmp_path):
    clock = FakeClock()
    with pytest.raises(StartTimeout, match="ready.flag"):
        run([FileCondition(tmp_path / "ready.flag")], clock, timeout=5.0)
    assert clock.now == pytest.approx(5.0)


def test_log_line_ignores_old_lines_and_waits_for_whole_lines(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("level loaded (old run)\n", encoding="utf-8")
    watcher = LogWatcher(log, "level loaded")
    assert not watcher.found()
    with log.open("a", encoding="utf-8") as f:
        f.write("level loa")
    assert not watcher.found()  # half a line
    with log.open("a", encoding="utf-8") as f:
        f.write("ded\n")
    assert watcher.found()


def test_log_file_that_appears_later_and_is_truncated(tmp_path):
    log = tmp_path / "game.log"
    watcher = LogWatcher(log, "READY")
    assert not watcher.found()
    log.write_text("x" * 100 + "\n", encoding="utf-8")
    assert not watcher.found()
    log.write_text("READY\n", encoding="utf-8")  # new, shorter file
    assert watcher.found()


def test_log_line_written_during_an_earlier_condition_is_not_missed(tmp_path):
    clock = FakeClock()
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")

    def write_line(now):
        if 1.0 <= now < 1.3:
            with log.open("a", encoding="utf-8") as f:
                f.write("READY\n")

    clock.on_sleep.append(write_line)
    run([DelayCondition(2.0), LogLineCondition(log, "READY")], clock)
    assert clock.now == pytest.approx(2.0)
