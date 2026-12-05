import pytest

from route_replay.keys import KEYS, UnknownKeyError, key_from_code, parse_key


def test_names_are_case_insensitive_and_aliases_work():
    assert parse_key("w") == parse_key("W") == KEYS["W"]
    assert parse_key(" escape ") == KEYS["ESC"]
    assert parse_key("Shift") == KEYS["LSHIFT"]
    assert parse_key("pgdn") == KEYS["PAGEDOWN"]


def test_wasd_scan_codes():
    assert [parse_key(k).scan for k in "WASD"] == [0x11, 0x1E, 0x1F, 0x20]


def test_arrow_keys_are_extended_and_differ_from_numpad():
    up, num8 = parse_key("UP"), parse_key("NUMPAD8")
    assert up.scan == num8.scan == 0x48
    assert up.extended and not num8.extended
    assert up != num8


def test_raw_scan_codes():
    assert parse_key("SC:0x1E") == KEYS["A"]
    assert parse_key("sc:0xE048") == KEYS["UP"]
    raw = parse_key("SC:0x59")
    assert raw.name == "SC:0x59" and raw.scan == 0x59 and not raw.extended


@pytest.mark.parametrize("text", ["", "WW", "SC:zz", "SC:0x00", "SC:0x1234", "SC:0xE0FF", None, 5])
def test_bad_keys_are_rejected(text):
    with pytest.raises(UnknownKeyError):
        parse_key(text)


def test_every_named_key_round_trips_through_its_code():
    for key in KEYS.values():
        assert key_from_code(key.scan, key.extended) == key


def test_no_two_names_share_a_code():
    codes = [(k.scan, k.extended) for k in KEYS.values()]
    assert len(codes) == len(set(codes))
