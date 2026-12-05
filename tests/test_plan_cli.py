import json
import shutil
from pathlib import Path

import pytest

from route_replay.cli import main
from route_replay.plan import format_plan
from route_replay.route import parse_route
from route_replay.timeline import build_timeline

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

MENU = {
    "name": "menu",
    "window": "My Game",
    "start_when": {"delay_s": 3},
    "max_duration_s": 12,
    "events": [
        {"t": 0.0, "key": "ENTER", "action": "tap", "hold_ms": 150},
        {"t": 3.0, "key": "W", "action": "down"},
        {"t": 4.5, "key": "SPACE", "action": "tap"},
        {"t": 7.0, "key": "W", "action": "up"},
    ],
    "shots": {"at_s": [7.0, 10.0]},
}


def test_dry_run_text_lists_actions_and_moved_shots():
    route = parse_route(MENU)
    text = format_plan(route, build_timeline(route))
    assert text.splitlines() == [
        "route: menu",
        'target window: title contains "My Game"',
        "start when: 3 s pass (give up after 600 s)",
        "max duration: 12 s   hold limit: 2.5 s (held keys are re-sent every 1.25 s)",
        "keys: ENTER SPACE W",
        "timeline: 3 downs, 3 ups, 3 refreshes, 2 shots, 1 moved off key changes",
        "",
        "     t (s)  key        action",
        "     0.000  ENTER      down",
        "     0.150  ENTER      up",
        "     3.000  W          down",
        "     4.500  SPACE      down",
        "     4.600  SPACE      up",
        "     7.000  W          up",
        "     7.500             shot 01  (moved from 7.000)",
        "    10.000             shot 02",
    ]


def test_plan_until_and_refresh_lines():
    route = parse_route(MENU)
    text = format_plan(route, build_timeline(route), until=4.0, show_refresh=True)
    assert "     4.250  W          refresh" not in text
    assert "     4.250  W          refresh" in format_plan(route, build_timeline(route),
                                                           show_refresh=True)
    assert text.endswith("... 8 more lines after 4 s")


def test_cli_plan_example(capsys, monkeypatch):
    monkeypatch.chdir(EXAMPLES)
    assert main(["plan", "strafe-loop.json", "--until", "1"]) == 0
    out = capsys.readouterr().out
    assert "a new line in game.log contains \"level loaded\"" in out
    assert "     0.500  W          down" in out


def test_cli_plan_json(capsys):
    assert main(["plan", str(EXAMPLES / "menu-taps.json"), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["actions"][0] == {"t": 0.0, "key": "ENTER", "action": "down"}
    assert [s["at_s"] for s in data["shots"]] == [7.5, 10.0]


def test_cli_run_dry_run_sends_nothing(capsys, monkeypatch):
    import route_replay.winapi as winapi

    monkeypatch.setattr(winapi, "WinApi", lambda: pytest.fail("dry run touched Windows"))
    assert main(["run", str(EXAMPLES / "menu-taps.json"), "--dry-run"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("dry run: nothing was sent")


def test_cli_reports_every_problem_with_exit_2(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"max_duration_s": 5, "events": [
        {"t": 0, "key": "Q", "action": "down"}, {"t": 1, "key": "XX", "action": "tap"}]}),
        encoding="utf-8")
    assert main(["plan", str(bad)]) == 2
    err = capsys.readouterr().err
    assert "the route is not valid" in err
    assert "never comes up" in err and "unknown key 'XX'" in err


def test_cli_run_needs_a_target_window(tmp_path, capsys):
    route = dict(MENU)
    del route["window"]
    path = tmp_path / "r.json"
    path.write_text(json.dumps(route), encoding="utf-8")
    assert main(["run", str(path)]) == 2
    assert "no target window" in capsys.readouterr().err


def test_cli_window_option_overrides_the_route(tmp_path, capsys):
    shutil.copy(EXAMPLES / "menu-taps.json", tmp_path / "m.json")
    assert main(["plan", str(tmp_path / "m.json"), "--window", "Other"]) == 0
    assert 'title contains "Other"' in capsys.readouterr().out


def test_cli_keys(capsys):
    assert main(["keys"]) == 0
    out = capsys.readouterr().out
    assert "W                0x11" in out and "UP               0xE048" in out


def test_examples_are_valid():
    for path in EXAMPLES.glob("*.json"):
        assert main(["plan", str(path), "--until", "0"]) == 0
