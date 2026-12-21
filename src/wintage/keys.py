"""Keyboard input as QEMU key codes ("qcodes"), for a guest with the US layout.

A key combination is written with dashes: ``ret``, ``esc``, ``ctrl-alt-delete``,
``alt-f4``, ``shift-tab``. Names are QEMU's qcodes; a few friendlier aliases are accepted.
Typing text maps each character to the keys a US keyboard needs for it. Other layouts
(the Russian one, for example) need the guest switched first and are not mapped here.
"""

from __future__ import annotations

ALIASES = {
    "enter": "ret",
    "return": "ret",
    "space": "spc",
    "escape": "esc",
    "del": "delete",
    "ins": "insert",
    "pageup": "pgup",
    "pagedown": "pgdn",
    "win": "meta_l",
    "control": "ctrl",
    "printscreen": "print",
    "prtsc": "print",
}

_PLAIN = {
    " ": "spc",
    "\n": "ret",
    "\t": "tab",
    "-": "minus",
    "=": "equal",
    "[": "bracket_left",
    "]": "bracket_right",
    "\\": "backslash",
    ";": "semicolon",
    "'": "apostrophe",
    "`": "grave_accent",
    ",": "comma",
    ".": "dot",
    "/": "slash",
}

_SHIFTED = {
    "!": "1",
    "@": "2",
    "#": "3",
    "$": "4",
    "%": "5",
    "^": "6",
    "&": "7",
    "*": "8",
    "(": "9",
    ")": "0",
    "_": "minus",
    "+": "equal",
    "{": "bracket_left",
    "}": "bracket_right",
    "|": "backslash",
    ":": "semicolon",
    '"': "apostrophe",
    "~": "grave_accent",
    "<": "comma",
    ">": "dot",
    "?": "slash",
}


def parse_combo(combo: str) -> tuple[str, ...]:
    """Split ``ctrl-alt-delete`` into qcodes held together, applying the aliases."""
    names = [part.strip().lower() for part in combo.split("-")]
    if not combo or any(not name for name in names):
        raise ValueError(f"bad key combination: {combo!r}")
    return tuple(ALIASES.get(name, name) for name in names)


def keys_for_char(char: str) -> tuple[str, ...]:
    """Return the qcodes that type one character on a US keyboard."""
    if len(char) != 1:
        raise ValueError(f"one character expected, got {char!r}")
    if char.isascii() and (char.islower() or char.isdigit()):
        return (char,)
    if char.isascii() and char.isupper():
        return ("shift", char.lower())
    if char in _PLAIN:
        return (_PLAIN[char],)
    if char in _SHIFTED:
        return ("shift", _SHIFTED[char])
    raise ValueError(f"no key on a US keyboard types {char!r}")


def send_key_arguments(keys: tuple[str, ...], hold_ms: int) -> dict[str, object]:
    """Arguments of QMP ``send-key`` for keys pressed together."""
    return {
        "keys": [{"type": "qcode", "data": key} for key in keys],
        "hold-time": hold_ms,
    }
