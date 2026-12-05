from route_replay.keys import KEYS
from route_replay.route import ShotPlan
from route_replay.timeline import Action, plan_shots

W, J = KEYS["W"], KEYS["J"]


def edges(*items):
    return [Action(t, key, kind) for t, key, kind in items]


def test_marks_every_n_seconds_before_the_end():
    marks = plan_shots(ShotPlan(every_s=30), [], duration=100)
    assert [(m.index, m.at) for m in marks] == [(1, 30), (2, 60), (3, 90)]


def test_first_s_and_explicit_times_merge():
    marks = plan_shots(ShotPlan(every_s=10, first_s=0, at_s=(5.0, 10.0)), [], duration=25)
    assert [m.planned for m in marks] == [0, 5, 10, 20]


def test_mark_moves_off_a_key_change():
    # edge 0.2 s after the mark: 30.0, 30.25 and 30.5 are within 0.5 s, 30.75 is clear
    marks = plan_shots(ShotPlan(at_s=(30.0,), clear_ms=500, step_ms=250),
                       edges((30.2, W, "down")), duration=60)
    (m,) = marks
    assert m.at == 30.75 and m.planned == 30.0 and m.moved and not m.busy


def test_edge_exactly_at_the_clear_distance_is_fine():
    (m,) = plan_shots(ShotPlan(at_s=(30.0,), clear_ms=500), edges((30.5, W, "up")), duration=60)
    assert m.at == 30.0 and not m.moved


def test_an_edge_just_before_the_mark_also_counts():
    (m,) = plan_shots(ShotPlan(at_s=(10.0,), clear_ms=500, step_ms=500),
                      edges((9.9, W, "up")), duration=60)
    assert m.at == 10.5


def test_refreshes_are_not_key_changes():
    (m,) = plan_shots(ShotPlan(at_s=(10.0,)), edges((10.0, W, "refresh")), duration=60)
    assert m.at == 10.0


def test_only_avoided_keys_count():
    acts = edges((15.1, J, "down"), (15.22, J, "up"), (16.5, W, "down"))
    plan = ShotPlan(at_s=(15.0, 16.5), clear_ms=500, step_ms=500, avoid_keys=frozenset({"J"}))
    first, second = plan_shots(plan, acts, duration=60)
    assert first.at == 16.0  # J changes at 15.1 and 15.22; W at 16.5 does not count
    assert second.at == 16.5


def test_no_quiet_moment_keeps_the_planned_time_and_says_so():
    busy = edges(*[(10 + i * 0.3, W, "down" if i % 2 == 0 else "up") for i in range(40)])
    (m,) = plan_shots(ShotPlan(at_s=(10.0,), max_shift_s=2.0), busy, duration=60)
    assert m.busy and m.at == 10.0


def test_a_mark_is_never_moved_past_the_end():
    (m,) = plan_shots(ShotPlan(at_s=(9.8,), clear_ms=500), edges((9.9, W, "up")), duration=10)
    assert m.busy and m.at == 9.8


def test_strafe_cycle_camera_step_is_avoided():
    # the 16 s cycle from examples/strafe-loop.json: a shot due at 240 s (=15 x 16) lands right
    # after the camera step at 239.1-239.82 s and moves on.
    acts = []
    for c in range(16):
        for k in range(3):
            t = c * 16 + 15.1 + k * 0.3
            acts += edges((round(t, 6), J, "down"), (round(t + 0.12, 6), J, "up"))
    plan = ShotPlan(every_s=30, clear_ms=500, step_ms=500, avoid_keys=frozenset({"J"}))
    marks = {m.planned: m.at for m in plan_shots(plan, sorted(acts, key=lambda a: a.t), 300)}
    assert marks[240.0] == 240.5
    assert marks[30.0] == 30.0
