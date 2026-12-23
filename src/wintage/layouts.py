"""Keyboard layouts: which keys type a character in each, and which keys choose it.

The keys are QEMU's (see :mod:`wintage.keys`), named after a US keyboard: in the Russian layout
the key ``q`` types "й".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from wintage.keys import RUSSIAN_KEYS, US_KEYS

if TYPE_CHECKING:
    from collections.abc import Mapping

    Strokes = tuple[str, ...]

ALT_SHIFT, CTRL_SHIFT = "alt-shift", "ctrl-shift"
LANGUAGE, LANGUAGES = 0x3FF, 0x80  # the part of a code that names one, and more than there are
SWITCHES = (ALT_SHIFT, CTRL_SHIFT)  # Windows goes to the next layout with one of them


@dataclass(frozen=True)
class Layout:
    """A keyboard layout."""

    name: str
    code: int  # as Windows writes it: the language twice, if the layout is that language's own
    keys: Mapping[str, Strokes] = field(default_factory=dict, compare=False, repr=False)
    dos: str = ""  # the combination that chooses it with DOS's own driver, `keyb ru`


US = Layout("English (US)", 0x04090409, US_KEYS, "ctrl-shift")
RUSSIAN = Layout("Russian", 0x04190419, RUSSIAN_KEYS, "ctrl_r-shift_r")
LAYOUTS = (US, RUSSIAN)


def layout_of(code: int) -> Layout:
    """Return a layout by its code; one that is not known types nothing."""
    known = next((layout for layout in LAYOUTS if layout.code == code), None)
    return known or Layout(f"layout {code:08x}", code)


def is_code(code: int) -> bool:
    """Tell whether this can be the code of a layout at all, or is something else."""
    language, layout = code & 0xFFFF, code >> 16
    if not 0 < language & LANGUAGE < LANGUAGES:
        return False
    # its own layout, that of another language, or a special one
    return 0 < layout & LANGUAGE < LANGUAGES or layout >> 12 in (0xE, 0xF)


def check_text(text: str) -> None:
    """Raise a ValueError if a character is in no layout."""
    for char in text:
        if not any(char in layout.keys for layout in LAYOUTS):
            raise ValueError(f"no key types {char!r}: only English (US) and Russian are known")
