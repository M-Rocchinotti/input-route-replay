import json

import pytest

from route_replay.keys import KEYS
from route_replay.route import (
    DelayCondition,
    FileCondition,
    LogLineCondition,
    Press,
    RouteError,
    WindowCondition,
    load_route,
    parse_route,
)


def problems(data) -> list[str]:
    with pytest.raises(RouteError) as info:
        parse_route(data)
    return info.value.problems


def test_minimal_route_with_tap_down_up():
    route = parse_route({
        "max_duration_s": 10,
        "events": [
            {"t": 1, "key": "W", "action": "down"},
            {"t": 2, "key": "SPACE", "action": "tap", "hold_ms": 50},
            {"t": 4, "key": "W", "action": "up"},
        ],
    })
    assert set(route.presses) == {Press(KEYS["W"], 1.0, 4.0), Press(KEYS["SPACE"], 2.0, 2.05)}
    assert route.hold_limit_ms == 2500


def test_hold_ms_alone_means_tap():
    route = parse_route({"max_duration_s": 5, "events": [{"t": 0, "key": "A", "hold_ms": 300}]})
    assert route.presses == (Press(KEYS["A"], 0.0, 0.3),)


def test_event_without_action_or_hold_is_a_problem():
    found = problems({"max_duration_s": 5, "events": [{"t": 0, "key": "A"}]})
    assert any("'action' must be" in p for p in found)


def test_all_problems_are_reported_at_once():
    found = problems({
        "max_duration_s": 5,
        "speed": 2,
        "events": [
            {"t": 0, "key": "NOPE", "action": "tap"},
            {"t": -1, "key": "A", "action": "tap"},
            {"t": 1, "key": "B", "action": "down"},
        ],
    })
    text = "\n".join(found)
    assert "unknown field 'speed'" in text
    assert "events[0]: unknown key 'NOPE'" in text
    assert "events[1]: 't' must be at least 0" in text
    assert "events[2]: B goes down at 1 s and never comes up" in text


def test_down_while_down_and_up_without_down():
    found = problems({"max_duration_s": 9, "events": [
        {"t": 1, "key": "W", "action": "down"},
        {"t": 2, "key": "W", "action": "down"},
        {"t": 3, "key": "W", "action": "up"},
        {"t": 4, "key": "S", "action": "up"},
    ]})
    text = "\n".join(found)
    assert "W goes down at 2 s but is already down since 1 s" in text
    assert "S goes up at 4 s but is not down" in text


def test_max_duration_is_required():
    assert any("'max_duration_s' is required" in p
               for p in problems({"events": [{"t": 0, "key": "A", "hold_ms": 5}]}))


def test_route_without_presses_is_a_problem():
    assert any("no key presses" in p for p in problems({"max_duration_s": 3}))


def test_cycle_hold_past_its_period_is_a_problem():
    found = problems({"max_duration_s": 60, "cycles": [
        {"period_s": 4, "events": [{"t": 3, "key": "W", "hold_ms": 1500}]}]})
    assert any("past the end of the 4 s cycle" in p for p in found)


def test_cycle_count_must_be_positive_whole_number():
    found = problems({"max_duration_s": 60, "cycles": [
        {"period_s": 4, "count": 0, "events": [{"t": 0, "key": "W", "hold_ms": 100}]}]})
    assert any("'count' must be a whole number" in p for p in found)


def test_hold_limit_bounds():
    assert any("hold_limit_ms" in p for p in problems(
        {"max_duration_s": 5, "hold_limit_ms": 50, "events": [{"t": 0, "key": "A", "hold_ms": 5}]}))


def test_shot_time_past_the_end_is_a_problem():
    found = problems({"max_duration_s": 5, "events": [{"t": 0, "key": "A", "hold_ms": 5}],
                      "shots": {"at_s": [5]}})
    assert any("shot at 5 s is not before max_duration_s" in p for p in found)


def test_start_conditions_and_relative_paths(tmp_path):
    data = {
        "max_duration_s": 5,
        "window": {"title": "^Game", "match": "regex"},
        "start_when": [{"window": "Game"}, {"file": "ready.flag"},
                       {"log_line": {"path": "logs/game.log", "contains": "ready"}},
                       {"delay_s": 2}],
        "events": [{"t": 0, "key": "A", "hold_ms": 5}],
    }
    path = tmp_path / "r.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    route = load_route(path)
    assert route.name == "r"
    assert route.window.matches("Game 60 fps") and not route.window.matches("My Game")
    win, flag, log, delay = route.start_when
    assert isinstance(win, WindowCondition) and win.match.matches("my game")
    assert isinstance(flag, FileCondition) and flag.path == tmp_path.resolve() / "ready.flag"
    assert isinstance(log, LogLineCondition) and log.path == tmp_path.resolve() / "logs" / "game.log"
    assert delay == DelayCondition(2.0)


def test_single_start_condition_without_list():
    route = parse_route({"max_duration_s": 5, "start_when": {"delay_s": 1},
                         "events": [{"t": 0, "key": "A", "hold_ms": 5}]})
    assert route.start_when == (DelayCondition(1.0),)


def test_start_condition_with_two_kinds_is_a_problem():
    found = problems({"max_duration_s": 5, "start_when": [{"delay_s": 1, "file": "x"}],
                      "events": [{"t": 0, "key": "A", "hold_ms": 5}]})
    assert any("exactly one of" in p for p in found)


def test_bad_regex_is_a_problem():
    found = problems({"max_duration_s": 5, "window": {"title": "(", "match": "regex"},
                      "events": [{"t": 0, "key": "A", "hold_ms": 5}]})
    assert any("bad regex" in p for p in found)


def test_invalid_json_names_line(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{\n  "max_duration_s": 5,\n}', encoding="utf-8")
    with pytest.raises(RouteError) as info:
        load_route(path)
    assert "not valid JSON" in str(info.value) and "line 3" in str(info.value)


def test_missing_file(tmp_path):
    with pytest.raises(RouteError) as info:
        load_route(tmp_path / "none.json")
    assert "cannot read" in str(info.value)


def test_booleans_are_not_numbers():
    assert any("must be a number" in p for p in problems(
        {"max_duration_s": True, "events": [{"t": 0, "key": "A", "hold_ms": 5}]}))


# --- numbers that are not finite (json.loads reads NaN and Infinity by default) -------------

W_HOLD = [{"t": 1, "key": "W", "action": "down"}, {"t": 9, "key": "W", "action": "up"}]


@pytest.mark.parametrize("data, place", [
    ({"max_duration_s": 10, "hold_limit_ms": float("nan"), "events": W_HOLD}, "'hold_limit_ms'"),
    ({"max_duration_s": 10, "events": [{"t": float("nan"), "key": "W", "action": "tap"}]},
     "events[0]: 't'"),
    ({"max_duration_s": 10, "events": [{"t": 1, "key": "W", "hold_ms": float("nan")}]},
     "events[0]: 'hold_ms'"),
    ({"max_duration_s": float("inf"), "events": W_HOLD}, "'max_duration_s'"),
    ({"max_duration_s": 10, "events": W_HOLD, "start_when": {"delay_s": float("inf")}},
     "'delay_s'"),
    ({"max_duration_s": 10 ** 400, "events": W_HOLD}, "'max_duration_s'"),
])
def test_non_finite_numbers_are_refused(data, place):
    found = problems(data)
    assert any(place in p and "finite" in p for p in found), found


def test_non_finite_shot_times_are_refused():
    found = problems({"max_duration_s": 10, "events": W_HOLD, "shots": {"at_s": [float("nan")]}})
    assert any("'at_s'" in p for p in found)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_route_file_with_nan_or_infinity_is_refused_with_its_line(tmp_path, constant):
    path = tmp_path / "r.json"
    path.write_text('{\n  "name": "NaN in a string is fine",\n  "max_duration_s": 10,\n'
                    f'  "hold_limit_ms": {constant},\n'
                    '  "events": [{"t": 0, "key": "W", "action": "tap"}]\n}\n', encoding="utf-8")
    with pytest.raises(RouteError) as info:
        load_route(path)
    assert info.value.problems == [f"{path}: {constant} at line 4 is not allowed (use a finite number)"]


def test_overflowing_number_in_a_file_is_refused(tmp_path):
    path = tmp_path / "r.json"
    path.write_text('{"max_duration_s": 1e400, "events": [{"t": 0, "key": "W"}]}', encoding="utf-8")
    with pytest.raises(RouteError, match="max_duration_s.*finite"):
        load_route(path)


def test_max_duration_and_shot_limits():
    found = problems({"max_duration_s": 1e7, "events": W_HOLD,
                      "shots": {"every_s": 1, "step_ms": 0.001, "max_shift_s": 1e9}})
    assert any("'max_duration_s' must be at most 86400" in p for p in found)
    assert any("'step_ms' must be at least 10" in p for p in found)
    assert any("'max_shift_s' must be at most 60" in p for p in found)


# --- holds too short to become a down and a later up ----------------------------------------

@pytest.mark.parametrize("hold_ms", [1e-9, 0.0001, 0.5])
def test_tiny_tap_is_refused(hold_ms):
    found = problems({"max_duration_s": 5, "events": [{"t": 1, "key": "W", "hold_ms": hold_ms}]})
    assert any("'hold_ms' must be at least 1" in p for p in found)


def test_one_ms_tap_is_fine():
    route = parse_route({"max_duration_s": 5, "events": [{"t": 1.001, "key": "W", "hold_ms": 1}]})
    assert route.presses[0].end > route.presses[0].start


def test_down_and_up_closer_than_one_ms_is_refused():
    found = problems({"max_duration_s": 5, "events": [
        {"t": 1.0, "key": "W", "action": "down"}, {"t": 1.0000001, "key": "W", "action": "up"}]})
    assert found[0] == "events[1]: W is held for less than 1 ms (1 s to 1 s)"
    assert not any("not down" in p or "never comes up" in p for p in found)


def test_down_and_up_at_the_same_time_get_their_own_message():
    found = problems({"max_duration_s": 5, "events": [
        {"t": 2, "key": "W", "action": "down"}, {"t": 2, "key": "W", "action": "up"}]})
    assert found[0] == "events[1]: W goes up at the same time it goes down (2 s)"
    assert not any("not down" in p or "never comes up" in p for p in found)


def test_let_go_and_press_again_at_the_same_time_is_fine():
    route = parse_route({"max_duration_s": 5, "events": [
        {"t": 1, "key": "W", "action": "down"}, {"t": 2, "key": "W", "action": "up"},
        {"t": 2, "key": "W", "action": "down"}, {"t": 3, "key": "W", "action": "up"}]})
    assert sorted(route.presses, key=lambda p: p.start) == [
        Press(KEYS["W"], 1.0, 2.0), Press(KEYS["W"], 2.0, 3.0)]
