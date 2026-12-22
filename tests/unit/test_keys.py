"""Key combinations and typed characters as QEMU qcodes."""

from __future__ import annotations

import pytest

from wintage.keys import key_events, keys_for_char, parse_combo, seen_down


@pytest.mark.parametrize(
    ("combo", "keys"),
    [
        ("ret", ("ret",)),
        ("Enter", ("ret",)),
        ("ctrl-alt-delete", ("ctrl", "alt", "delete")),
        ("ctrl-alt-del", ("ctrl", "alt", "delete")),
        ("alt-f4", ("alt", "f4")),
        ("shift-tab", ("shift", "tab")),
        ("win", ("meta_l",)),
        ("prtsc", ("print",)),
    ],
)
def test_combos(combo: str, keys: tuple[str, ...]) -> None:
    assert parse_combo(combo) == keys


@pytest.mark.parametrize("combo", ["", "ctrl-", "-x", "ctrl--alt"])
def test_bad_combos(combo: str) -> None:
    with pytest.raises(ValueError, match="bad key combination"):
        parse_combo(combo)


@pytest.mark.parametrize(
    ("char", "keys"),
    [
        ("a", ("a",)),
        ("Z", ("shift", "z")),
        ("7", ("7",)),
        (" ", ("spc",)),
        ("\n", ("ret",)),
        (":", ("shift", "semicolon")),
        ("\\", ("backslash",)),
        ("?", ("shift", "slash")),
        ('"', ("shift", "apostrophe")),
    ],
)
def test_characters(char: str, keys: tuple[str, ...]) -> None:
    assert keys_for_char(char) == keys


@pytest.mark.parametrize("char", ["ж", "é", "ab", ""])
def test_characters_without_a_us_key(char: str) -> None:
    with pytest.raises(ValueError, match=r"no key|one character"):
        keys_for_char(char)


def test_key_events_keep_the_order() -> None:
    assert key_events(("ctrl", "c"), down=True) == {
        "events": [
            {"type": "key", "data": {"down": True, "key": {"type": "qcode", "data": "ctrl"}}},
            {"type": "key", "data": {"down": True, "key": {"type": "qcode", "data": "c"}}},
        ]
    }


@pytest.mark.parametrize(
    ("keys", "flags", "seen"),
    [
        (("ctrl", "esc"), 0b0100, True),
        (("ctrl", "esc"), 0b1000, False),
        (("ctrl", "alt", "delete"), 0b0100, False),
        (("ctrl", "alt", "delete"), 0b1100, True),
        (("shift", "tab"), 0b0010, True),
        (("meta_l", "r"), 0, True),  # the BIOS has no flag for it
    ],
)
def test_the_guest_has_seen_the_keys(keys: tuple[str, ...], flags: int, *, seen: bool) -> None:
    assert seen_down(keys, flags) is seen
