import csv
import threading
import time
from pathlib import Path

import pytest

from route_replay.keys import KEYS
from route_replay.replayer import Replayer
from route_replay.route import Press
from route_replay.timeline import ShotMark, Timeline, build_actions

W, A = KEYS["W"], KEYS["A"]


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now = round(self.now + max(seconds, 0.001), 9)


class FakeBackend:
    """Records key changes; the foreground and the window can be switched by time."""

    def __init__(self, clock, *, background=(), closed_at=None):
        self.clock = clock
        self.background = background  # (from, to) clock intervals without focus
        self.closed_at = closed_at
        self.sent = []  # (clock time, key name, down)
        self.down = set()

    def key(self, key, down):
        assert down is False or self.foreground(), "a key went down while not in front"
        self.sent.append((round(self.clock(), 3), key.name, down))
        (self.down.add if down else self.down.discard)(key.name)

    def foreground(self):
        return not any(a <= self.clock() < b for a, b in self.background)

    def alive(self):
        return self.closed_at is None or self.clock() < self.closed_at

    def title(self):
        return "Game | 60 fps"

    def screenshot(self, path):
        return (640, 360)


def make_timeline(presses, duration, limit=2.5, shots=()):
    return Timeline(tuple(build_actions(list(presses), limit)), tuple(shots), duration, limit)


def replayer(timeline, backend, clock, **kw):
    logs = []
    r = Replayer(timeline, backend, clock=clock, sleep=clock.sleep, log=logs.append,
                 watchdog_thread=False, **kw)
    return r, logs


def test_plays_downs_refreshes_and_ups_on_time():
    clock = FakeClock()
    backend = FakeBackend(clock)
    r, _ = replayer(make_timeline([Press(W, 0.5, 3.0), Press(A, 1.0, 1.1)], 4.0), backend, clock)
    result = r.run()
    timed = [s for s in backend.sent if s[0] < 4.0]
    assert timed == [(0.5, "W", True), (1.0, "A", True), (pytest.approx(1.1, abs=0.011), "A", False),
                     (pytest.approx(1.75, abs=0.011), "W", True), (3.0, "W", False)]
    assert result.ended == "finished" and result.downs == 2 and result.refreshes == 1
    assert result.route_time == 4.0
    assert backend.down == set()


def test_every_route_key_is_let_go_at_the_end_even_after_an_error():
    clock = FakeClock()
    backend = FakeBackend(clock)

    def broken_title():
        raise RuntimeError("boom")

    backend.screenshot = lambda path: (_ for _ in ()).throw(KeyboardInterrupt())
    backend.title = broken_title
    tl = make_timeline([Press(W, 0.0, 9.0), Press(A, 0.0, 9.0)], 10.0,
                       shots=[ShotMark(1, 1.0, 1.0)])
    r, _ = replayer(tl, backend, clock, shots_dir=Path("unused"))
    with pytest.raises(KeyboardInterrupt):
        r.run()
    assert r.result.ended == "interrupted"
    assert backend.down == set()
    assert backend.sent[-2:] == [(1.0, "A", False), (1.0, "W", False)]


def test_pauses_while_the_window_is_not_in_front_and_resumes_the_route():
    clock = FakeClock()
    backend = FakeBackend(clock, background=[(1.0, 4.0)])
    r, logs = replayer(make_timeline([Press(W, 0.5, 2.0)], 3.0), backend, clock)
    result = r.run()
    w = [(t, down) for t, name, down in backend.sent if name == "W"]
    assert w[0] == (0.5, True)
    assert w[1] == (1.0, False)  # let go when the focus left
    assert w[2][1] is True and w[2][0] == pytest.approx(4.0, abs=0.11)  # pressed again
    up_time = [t for t, down in w[3:] if not down][0]
    assert up_time == pytest.approx(5.0, abs=0.12)  # route time 2.0 = wall 5.0 (3 s paused)
    assert result.pauses == 1 and result.ended == "finished"
    assert any("paused" in line and "W" in line for line in logs)


def test_too_long_a_pause_stops_the_run():
    clock = FakeClock()
    backend = FakeBackend(clock, background=[(1.0, 1e9)])
    r, _ = replayer(make_timeline([Press(W, 0.5, 2.0)], 3.0), backend, clock, max_pause_s=5)
    assert r.run().ended == "paused too long"
    assert backend.down == set()


def test_closed_window_stops_the_run():
    clock = FakeClock()
    backend = FakeBackend(clock, closed_at=1.5)
    r, _ = replayer(make_timeline([Press(W, 0.5, 9.0)], 10.0), backend, clock)
    result = r.run()
    assert result.ended == "window closed"
    assert result.route_time == pytest.approx(1.5, abs=0.02)
    assert backend.down == set()


def test_release_overdue_lets_go_of_a_key_without_refresh():
    clock = FakeClock()
    backend = FakeBackend(clock)
    r, logs = replayer(make_timeline([Press(W, 0, 1)], 2.0, limit=2.5), backend, clock)
    r._press(W, "down")
    clock.now = 2.4
    assert r.release_overdue(clock()) == []
    clock.now = 2.5
    assert r.release_overdue(clock()) == [W]
    assert backend.down == set() and r.result.watchdog_releases == 1
    assert "watchdog: let go of W" in logs[-1]


def test_watchdog_thread_lets_go_while_the_main_loop_is_stuck(tmp_path):
    """Real time: a screenshot that hangs for 0.6 s must not keep W held past the 0.2 s limit."""
    backend = FakeBackend(time.monotonic)
    released = threading.Event()
    original = backend.key

    def key(k, down):
        original(k, down)
        if not down:
            released.set()

    def stuck_screenshot(path):
        assert released.wait(2.0), "the watchdog did not let go of W"
        return (1, 1)

    backend.key = key
    backend.screenshot = stuck_screenshot
    tl = make_timeline([Press(W, 0.0, 0.5)], 0.6, limit=0.2, shots=[ShotMark(1, 0.01, 0.01)])
    r = Replayer(tl, backend, shots_dir=tmp_path, log=lambda s: None)
    start = time.monotonic()
    r.run()
    assert r.result.watchdog_releases >= 1
    first_up = next(t for t, name, down in backend.sent if name == "W" and not down)
    assert first_up - start < 0.45


def test_shots_are_saved_and_logged_in_csv(tmp_path):
    clock = FakeClock()
    saved = []
    backend = FakeBackend(clock)
    backend.screenshot = lambda path: saved.append(path) or (800, 450)
    tl = make_timeline([Press(W, 0, 1)], 3.0, shots=[ShotMark(1, 1.0, 1.5), ShotMark(2, 2.0, 2.0)])
    r, logs = replayer(tl, backend, clock, shots_dir=tmp_path, tag="base")
    result = r.run()
    assert saved == [tmp_path / "base-01.png", tmp_path / "base-02.png"]
    assert [s.route_t for s in result.shots] == [pytest.approx(1.5, abs=0.011),
                                                 pytest.approx(2.0, abs=0.011)]
    rows = list(csv.DictReader((tmp_path / "base-shots.csv").open(encoding="utf-8")))
    assert [row["file"] for row in rows] == ["base-01.png", "base-02.png"]
    assert rows[0]["window_title"] == "Game | 60 fps" and rows[0]["width"] == "800"
    assert any("shot 01 ->" in line for line in logs)


def test_a_failed_shot_does_not_stop_the_run(tmp_path):
    clock = FakeClock()
    backend = FakeBackend(clock)

    def fail(path):
        raise OSError("no picture")

    backend.screenshot = fail
    tl = make_timeline([Press(W, 0, 1)], 3.0, shots=[ShotMark(1, 1.0, 1.0)])
    r, logs = replayer(tl, backend, clock, shots_dir=tmp_path)
    result = r.run()
    assert result.ended == "finished"
    assert result.shots[0].error == "no picture"
    assert any("FAILED" in line for line in logs)


class FocusFlipBackend(FakeBackend):
    """In front for the check at the top of the loop, gone for the check right before the down."""

    def __init__(self, clock, answers):
        super().__init__(clock)
        self.answers = list(answers)  # foreground() answers in order, then True
        self.last_answer = True

    def foreground(self):
        self.last_answer = self.answers.pop(0) if self.answers else True
        return self.last_answer

    def key(self, key, down):
        assert not down or self.last_answer, "a key went down right after foreground() said no"
        self.sent.append((round(self.clock(), 3), key.name, down))


def test_focus_lost_right_before_a_key_down_sends_nothing():
    clock = FakeClock()
    # pass 1 (t=0): top check yes, down check no -> nothing sent; pass 2: top check no -> pause
    backend = FocusFlipBackend(clock, [True, False, False, False])
    r, logs = replayer(make_timeline([Press(W, 0.0, 1.0)], 2.0), backend, clock)
    result = r.run()
    assert result.ended == "finished" and result.pauses == 1
    w = [(t, down) for t, name, down in backend.sent if name == "W"]
    assert w[0][1] is True and w[0][0] > 0.0  # pressed only after the pause
    assert any("paused" in line for line in logs)


def test_a_second_run_with_the_same_tag_starts_a_new_csv(tmp_path):
    for title in ("first", "second"):
        clock = FakeClock()
        backend = FakeBackend(clock)
        backend.title = lambda title=title: title
        tl = make_timeline([Press(W, 0, 1)], 3.0, shots=[ShotMark(1, 1.0, 1.0), ShotMark(2, 2.0, 2.0)])
        r, _ = replayer(tl, backend, clock, shots_dir=tmp_path, tag="base")
        r.run()
    rows = list(csv.DictReader((tmp_path / "base-shots.csv").open(encoding="utf-8")))
    assert [(row["index"], row["window_title"]) for row in rows] == [("1", "second"), ("2", "second")]
