"""Key combinations and typed characters as QEMU qcodes."""

from __future__ import annotations

import pytest

from wintage.keys import keys_for_char, parse_combo, send_key_arguments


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


def test_send_key_arguments() -> None:
    assert send_key_arguments(("ctrl", "c"), 40) == {
        "keys": [{"type": "qcode", "data": "ctrl"}, {"type": "qcode", "data": "c"}],
        "hold-time": 40,
    }
