"""Key combinations and typed characters as QEMU qcodes."""

from __future__ import annotations

import pytest

from wintage.keys import RUSSIAN_KEYS, US_KEYS, key_events, parse_combo, russian_letter, seen_down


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
        ("alt-ф", ("alt", "a")),
        ("Ж", ("semicolon",)),
        ("ctrl-ё", ("ctrl", "grave_accent")),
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
    assert US_KEYS[char] == keys


def test_every_character_of_a_keyboard_is_known() -> None:
    printable = {chr(code) for code in range(0x20, 0x7F)} | {"\n", "\t"}
    assert set(US_KEYS) == printable
    letters = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
    signs = ' \n\t0123456789!"№;%:?*()-_=+\\/.,'  # as Windows 98 and DOS typed them, seen in both
    assert set(RUSSIAN_KEYS) == {*letters, *letters.upper(), *signs}


@pytest.mark.parametrize("table", [US_KEYS, RUSSIAN_KEYS])
def test_no_two_characters_have_the_same_keys(table: dict[str, tuple[str, ...]]) -> None:
    assert len(set(table.values())) == len(table)


def test_the_russian_signs_lie_where_they_are_printed() -> None:
    signs = {'"': "2", "№": "3", ";": "4", ":": "6", "?": "7", "/": "backslash", ",": "slash"}
    assert {sign: RUSSIAN_KEYS[sign] for sign in signs} == {
        sign: ("shift", key) for sign, key in signs.items()
    }


def test_the_russian_letters_lie_where_they_are_printed() -> None:
    row = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./"
    typed = "".join(
        next(char for char, keys in RUSSIAN_KEYS.items() if keys == US_KEYS[key]) for key in row
    )
    assert typed == "ёйцукенгшщзхъфывапролджэячсмитьбю."


@pytest.mark.parametrize(
    ("combo", "russian"),
    [("alt-ф", True), ("Ж", True), ("alt-a", False), ("ret", False), ("shift-1", False)],
)
def test_a_key_may_be_named_by_a_russian_letter(combo: str, *, russian: bool) -> None:
    assert russian_letter(combo) is russian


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
