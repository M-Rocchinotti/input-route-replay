import time

import pytest

from route_replay import timeline as tl
from route_replay.keys import KEYS
from route_replay.route import Press, ShotPlan, parse_route
from route_replay.timeline import (
    build_actions,
    build_timeline,
    expand_presses,
    merge_presses,
)

W, A = KEYS["W"], KEYS["A"]


def route(**data):
    data.setdefault("max_duration_s", 60)
    return parse_route(data)


def seq(actions):
    return [(a.t, a.key.name, a.kind) for a in actions]


def test_tap_becomes_down_then_up():
    t = build_timeline(route(events=[{"t": 1, "key": "W", "hold_ms": 200}]))
    assert seq(t.actions) == [(1.0, "W", "down"), (1.2, "W", "up")]


def test_overlapping_presses_merge_touching_presses_stay_apart():
    merged = merge_presses([Press(W, 0, 2), Press(W, 1, 3), Press(W, 3, 4), Press(A, 1, 2)])
    assert sorted((p.key.name, p.start, p.end) for p in merged) == [
        ("A", 1, 2), ("W", 0, 3), ("W", 3, 4)]


def test_up_comes_before_down_at_the_same_time():
    actions = build_actions([Press(W, 0, 1), Press(W, 1, 2)], hold_limit_s=10)
    assert seq(actions) == [(0, "W", "down"), (1, "W", "up"), (1, "W", "down"), (2, "W", "up")]


def test_long_hold_gets_refreshes_at_half_the_limit():
    actions = build_actions([Press(W, 0.5, 8.0)], hold_limit_s=2.5)
    assert seq(actions) == [(0.5, "W", "down"), (1.75, "W", "refresh"), (3.0, "W", "refresh"),
                            (4.25, "W", "refresh"), (5.5, "W", "refresh"), (6.75, "W", "refresh"),
                            (8.0, "W", "up")]


@pytest.mark.parametrize("limit", [0.2, 1.0, 2.5, 7.0])
def test_no_key_goes_unrefreshed_longer_than_the_hold_limit(limit):
    """The watchdog lets go of a key after `limit` without a down or refresh. A route must never
    rely on a gap that long, or the key would be let go in the middle of a hold."""
    r = route(max_duration_s=100, hold_limit_ms=limit * 1000, cycles=[{"period_s": 16, "events": [
        {"t": 0.5, "key": "W", "hold_ms": 7500}, {"t": 3, "key": "W", "hold_ms": 4000},
        {"t": 9, "key": "S", "hold_ms": 6000}]}])
    t = build_timeline(r)
    last: dict = {}
    for a in t.actions:
        if a.kind == "up":
            assert a.t - last.pop(a.key) <= limit / 2 + 1e-6
        else:
            if a.kind == "refresh":
                assert a.t - last[a.key] <= limit / 2 + 1e-6
            last[a.key] = a.t
    assert not last, "every down has an up"


def test_cycles_repeat_until_max_duration_and_holds_are_cut():
    r = route(max_duration_s=10, cycles=[{"period_s": 4, "events": [
        {"t": 0, "key": "A", "hold_ms": 100}, {"t": 1, "key": "W", "hold_ms": 3000}]}])
    presses = sorted((p.key.name, p.start, p.end) for p in expand_presses(r))
    assert presses == [("A", 0, 0.1), ("A", 4, 4.1), ("A", 8, 8.1),
                       ("W", 1, 4), ("W", 5, 8), ("W", 9, 10)]


def test_cycle_count_and_start():
    r = route(max_duration_s=100, cycles=[{"start_s": 10, "period_s": 5, "count": 2,
                                           "events": [{"t": 1, "key": "A", "hold_ms": 100}]}])
    assert [p.start for p in expand_presses(r)] == [11, 16]


def test_actions_are_sorted_and_end_with_all_keys_up():
    t = build_timeline(route(max_duration_s=20, events=[
        {"t": 5, "key": "A", "hold_ms": 100}, {"t": 0, "key": "W", "hold_ms": 30000}]))
    times = [a.t for a in t.actions]
    assert times == sorted(times)
    assert t.actions[-1] == tl.Action(20.0, W, "up")
    assert [k.name for k in t.keys] == ["A", "W"]


def test_huge_route_is_refused(monkeypatch):
    monkeypatch.setattr(tl, "MAX_ACTIONS", 1000)
    r = route(max_duration_s=1000, cycles=[{"period_s": 0.5, "events": [
        {"t": 0, "key": "A", "hold_ms": 100}]}])
    with pytest.raises(tl.TimelineError):
        build_timeline(r)



def test_too_many_shots_is_an_error_not_a_hang():
    start = time.monotonic()
    with pytest.raises(tl.TimelineError, match=str(tl.MAX_SHOTS)):
        tl.plan_shots(ShotPlan(every_s=0.01), [], duration=86400)
    assert time.monotonic() - start < 2.0


def test_up_always_comes_after_its_down():
    actions = build_actions([Press(KEYS["W"], 1.0, 1.0000001)], 2.5)
    assert [(a.kind, a.t) for a in actions] == [("down", 1.0), ("up", 1.000001)]
