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

# QEMU's names (QKeyCode) for the keys of a PC keyboard.
KEYS = frozenset(
    [
        *"abcdefghijklmnopqrstuvwxyz0123456789",
        *(f"f{number}" for number in range(1, 13)),
        *(f"kp_{digit}" for digit in range(10)),
        *_PLAIN.values(),
        *("kp_add", "kp_subtract", "kp_multiply", "kp_divide", "kp_decimal", "kp_enter"),
        *("shift", "shift_r", "ctrl", "ctrl_r", "alt", "alt_r", "meta_l", "meta_r", "menu"),
        *("esc", "backspace", "insert", "delete", "home", "end", "pgup", "pgdn"),
        *("up", "down", "left", "right", "caps_lock", "num_lock", "scroll_lock"),
        *("print", "sysrq", "pause", "less"),
    ]
)

BIOS_SHIFT_FLAGS = 0x417  # a byte the BIOS, DOS and Windows 9x keep: which of these keys are down
_SHIFT_FLAGS = {
    "shift": 0b0011,  # the right one, the left one
    "shift_r": 0b0011,
    "ctrl": 0b0100,
    "ctrl_r": 0b0100,
    "alt": 0b1000,
    "alt_r": 0b1000,
}


def parse_combo(combo: str) -> tuple[str, ...]:
    """Split ``ctrl-alt-delete`` into qcodes held together, applying the aliases."""
    names = [part.strip().lower() for part in combo.split("-")]
    if not combo or any(not name for name in names):
        raise ValueError(f"bad key combination: {combo!r}")
    keys = tuple(ALIASES.get(name, name) for name in names)
    if unknown := [key for key in keys if key not in KEYS]:
        raise ValueError(
            f"no key {unknown[0]!r} in {combo!r}; there are: {', '.join(sorted(KEYS))}"
        )
    return keys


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


def key_events(keys: tuple[str, ...], *, down: bool) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that press or release keys, in this order."""
    return {
        "events": [
            {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": key}}}
            for key in keys
        ]
    }


def button_events(button: str, *, down: bool) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that press or release a mouse button."""
    return {"events": [{"type": "btn", "data": {"button": button, "down": down}}]}


def move_events(dx: int, dy: int) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that move the mouse, both ways at once."""
    ways = (("x", dx), ("y", dy))
    return {"events": [{"type": "rel", "data": {"axis": axis, "value": way}} for axis, way in ways]}


def seen_down(keys: tuple[str, ...], flags: int) -> bool:
    """Tell from the BIOS shift flags whether the guest knows that shift, ctrl, alt are down."""
    return all(_SHIFT_FLAGS[key] & flags for key in keys if key in _SHIFT_FLAGS)
