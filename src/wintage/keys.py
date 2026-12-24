"""Keyboard input as QEMU key codes ("qcodes").

A key combination is written with dashes: ``ret``, ``esc``, ``ctrl-alt-delete``,
``alt-f4``, ``shift-tab``. Names are QEMU's qcodes; a few friendlier aliases are accepted.
A Russian letter stands for the key that has it: ``alt-ф`` is ``alt-a``, pressed in the Russian
layout. Which keys type a character is here for both layouts; :mod:`wintage.typist` chooses one.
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

_RUSSIAN = {
    **dict(zip("йцукенгшщзфывапролдячсмить", "qwertyuiopasdfghjklzxcvbnm", strict=True)),
    **{letter: _PLAIN[char] for letter, char in zip("ёхъжэбю", "`[];',.", strict=True)},
}
_SAME = dict(zip("0123456789", "0123456789", strict=True)) | {
    char: _PLAIN[char] for char in " \n\t-=\\"
}
_RUSSIAN_SHIFTED = {
    **{char.upper(): key for char, key in _RUSSIAN.items()},
    **dict(zip('!"№;%:?*()', "1234567890", strict=True)),
    "_": "minus",
    "+": "equal",
    "/": "backslash",
    ",": "slash",
}


def _table(plain: dict[str, str], shifted: dict[str, str]) -> dict[str, tuple[str, ...]]:
    """Return the keys of every character of a layout."""
    keys: dict[str, tuple[str, ...]] = {char: (key,) for char, key in plain.items()}
    return keys | {char: ("shift", key) for char, key in shifted.items()}


_LATIN = "abcdefghijklmnopqrstuvwxyz"
US_KEYS = _table(
    _PLAIN | _SAME | {char: char for char in _LATIN},
    _SHIFTED | {char.upper(): char for char in _LATIN},
)
RUSSIAN_KEYS = _table(_SAME | _RUSSIAN | {".": "slash"}, _RUSSIAN_SHIFTED)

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
    keys = tuple(_RUSSIAN.get(name) or ALIASES.get(name, name) for name in names)
    if unknown := [key for key in keys if key not in KEYS]:
        raise ValueError(
            f"no key {unknown[0]!r} in {combo!r}; there are: {', '.join(sorted(KEYS))}"
        )
    return keys


def russian_letter(combo: str) -> bool:
    """Tell whether a key is named by a Russian letter in a combination."""
    return any(part.strip().lower() in _RUSSIAN for part in combo.split("-"))


def key_events(keys: tuple[str, ...], *, down: bool) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that press or release keys, in this order."""
    return {"events": [_key(key, down=down) for key in keys]}


def button_events(button: str, *, down: bool) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that press or release a mouse button."""
    return {"events": [_button(button, down=down)]}


def call_off_events(button: str, held: tuple[str, ...] = ()) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that end a drag with ``esc``, so nothing is dropped.

    All at once: whatever happens to the connection, the button does not go up without the key.
    The keys held for the drag go up first: ``ctrl-esc`` would open the Start menu.
    """
    keys = [_key(key, down=False) for key in held[::-1]]
    esc = [_key("esc", down=down) for down in (True, False)]
    return {"events": [*keys, *esc, _button(button, down=False)]}


def wheel_events(*, down: bool) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that turn the mouse wheel by one notch."""
    wheel = "wheel-down" if down else "wheel-up"
    return {"events": [_button(wheel, down=pressed) for pressed in (True, False)]}


def _key(key: str, *, down: bool) -> dict[str, object]:
    return {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": key}}}


def _button(button: str, *, down: bool) -> dict[str, object]:
    return {"type": "btn", "data": {"button": button, "down": down}}


def move_events(dx: int, dy: int) -> dict[str, object]:
    """Arguments of QMP ``input-send-event`` that move the mouse, both ways at once."""
    ways = (("x", dx), ("y", dy))
    return {"events": [{"type": "rel", "data": {"axis": axis, "value": way}} for axis, way in ways]}


def seen_down(keys: tuple[str, ...], flags: int) -> bool:
    """Tell from the BIOS shift flags whether the guest knows that shift, ctrl, alt are down."""
    return all(_SHIFT_FLAGS[key] & flags for key in keys if key in _SHIFT_FLAGS)
