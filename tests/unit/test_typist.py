"""The keyboard layout that a letter needs: read, changed, and told when it cannot be."""

from __future__ import annotations

import contextlib
import dataclasses
import struct
from typing import TYPE_CHECKING

import pytest

from wintage.front import Front, Window
from wintage.layouts import RUSSIAN, US, check_text, is_code, layout_of
from wintage.machine import parse_machine
from wintage.typist import HalfTypedError, NotTypedError, choose_layout, press_letter, strokes
from wintage.win9x import TextModeError, WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.typist import Sleep

UKRAINIAN = 0x04220422
KEYB = bytes(0xA9F0) + struct.pack("<cHH3x8s", b"M", 0xAA0, 433, b"KEYB\0.CO") + bytes(433 * 16)


class Guest:
    """A guest with keyboard layouts; what it makes of the keys is in ``typed``."""

    def __init__(self, *codes: int, switch: str = "alt-shift", codepage: str = "cp866") -> None:
        self.machine = dataclasses.replace(
            parse_machine("m", {"qemu": {"memory_mb": 16}}), codepage=codepage
        )
        self.codes = list(codes)  # the first one is on
        self.switch = switch
        self.now = 0.0
        self.lost = 0  # so many presses do nothing
        self.late = 0.0  # so many seconds the change takes
        self.pending: list[tuple[float, Callable[[], None]]] = []
        self.kind = "Notepad"
        self.menu = False
        self.opens = False  # a menu, once a combination is pressed
        self.error: WindowsUnreadError | None = None
        self.breaks: WindowsUnreadError | None = None  # the error, once a combination is pressed
        self.unread = 0  # so many looks fail
        self.unfocused = 0  # so many looks find no window
        self.thread = 1
        self.memory = KEYB
        self.looks = 0
        self.typed = ""
        self.pressed: list[str] = []

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def _settle(self) -> None:
        due = [change for at, change in self.pending if at <= self.now]
        self.pending = [(at, change) for at, change in self.pending if at > self.now]
        for change in due:
            change()

    def front(self) -> Front:
        self.looks += 1
        self._settle()
        if self.error is not None:
            raise self.error
        if self.unread:
            self.unread -= 1
            raise WindowsUnreadError("the lists were being changed")
        if self.unfocused:
            self.unfocused -= 1
            return Front(None, None)
        code = None if self.kind == "tty" else self.codes[0]
        active = Window(self.kind, "a.txt", None)
        return Front(active, None, layout=code, menu=self.menu, thread=self.thread)

    def read_memory(self, address: int, size: int) -> bytes:
        assert (address, size) == (0, 1 << 20)
        return self.memory.ljust(size, b"\0")

    def press(self, combo: str, sleep: Sleep | None = None) -> None:
        assert sleep is not None
        self.pressed.append(combo)
        self.menu = self.menu or self.opens
        self.error = self.error or self.breaks
        in_dos = self.kind == "tty" or isinstance(self.error, TextModeError)
        if in_dos and combo != "alt-shift":  # Windows was there at the last look
            code = {"ctrl-shift": US.code, "ctrl_r-shift_r": RUSSIAN.code}[combo]
            self.codes = [code]
        elif combo == self.switch and self.lost:
            self.lost -= 1
        elif combo == self.switch:
            turned = [*self.codes[1:], self.codes[0]]
            self.pending.append((self.now + self.late, lambda: setattr(self, "codes", turned)))
        sleep(0.6)

    def type(self, text: str) -> str:
        """Type as the machine does; return what the program in the guest gets."""
        for keys in strokes(self, text, self.sleep):
            self._settle()
            layout = layout_of(self.codes[0])
            self.typed += next(char for char, way in layout.keys.items() if way == keys)
        return self.typed


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter(range(10**6))
    monkeypatch.setattr("wintage.typist.time.monotonic", lambda: next(ticks) * 0.05)
    monkeypatch.setattr("wintage.typist.time.sleep", lambda _seconds: None)


@pytest.mark.parametrize("codes", [(US.code, RUSSIAN.code), (RUSSIAN.code, US.code)])
@pytest.mark.parametrize("switch", ["alt-shift", "ctrl-shift"])
@pytest.mark.parametrize("late", [0.0, 1.0, 4.0])
def test_mixed_text_comes_out_as_it_was_given(
    codes: tuple[int, int], switch: str, late: float
) -> None:
    guest = Guest(*codes, switch=switch)
    guest.late = late
    guest.machine = dataclasses.replace(guest.machine, codepage="IBM866")  # the same one
    text = 'Привет, "World"! Счёт №5: [a/b]; ёж.\nцена 10%\tok'
    assert guest.type(text) == text


def test_the_layout_that_is_on_is_kept_as_long_as_it_will_do() -> None:
    guest = Guest(RUSSIAN.code, US.code)
    assert guest.type("да, нет. 5/7") == "да, нет. 5/7"
    assert guest.pressed == []


def test_digits_need_no_look_at_the_guest() -> None:
    guest = Guest(RUSSIAN.code, US.code)
    assert guest.type("10 20\n") == "10 20\n"
    assert guest.looks == 0


def test_after_enter_the_layout_is_looked_at_again() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = ""
    for keys in strokes(guest, "a\na", guest.sleep):
        layout = layout_of(guest.codes[0])
        typed += next(char for char, way in layout.keys.items() if way == keys)
        if keys == ("ret",):  # a window opens, and its program has the other layout
            guest.codes.reverse()
    assert typed == "a\na"


# Value: protects=Windows 98 loses about one Alt+Shift in seven in a window that has just opened
# Value: fails_when=a change that is not seen is taken for a layout that is not there
# Value: why_new=seen in a real Windows, and too seldom for a test there; seam=none; no_claim=why
@pytest.mark.parametrize("switch", ["alt-shift", "ctrl-shift"])
def test_a_combination_that_windows_lost_is_pressed_again(switch: str) -> None:
    guest = Guest(US.code, RUSSIAN.code, switch=switch)
    guest.lost = 1
    assert guest.type("да") == "да"


# Value: protects=a combination that is only late is not pressed twice: the second would undo it
# Value: fails_when=the wait for the change is shorter than the lag of a busy host
# Value: why_new=only the text was compared, and it came right by luck; seam=none; no_claim=load
def test_a_late_combination_is_not_pressed_again() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.late = 4.0
    guest.type("да")
    assert guest.pressed == ["alt-shift"]


@pytest.mark.parametrize("trouble", ["unread", "unfocused"])
def test_a_look_that_fails_during_a_change_is_repeated(trouble: str) -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    setattr(guest, trouble, 3)
    assert next(typed) == RUSSIAN.keys["д"]
    assert guest.pressed == ["alt-shift"]


@pytest.mark.parametrize("error", [WindowsUnreadError("a full disk"), TextModeError("DOS")])
@pytest.mark.parametrize("pressed", [False, True])
def test_a_change_that_cannot_be_seen_is_told(error: WindowsUnreadError, *, pressed: bool) -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "abд", guest.sleep)
    assert [next(typed), next(typed)] == [("a",), ("b",)]
    guest.error, guest.breaks = (None, error) if pressed else (error, None)
    after = " after alt-shift" * pressed
    with pytest.raises(HalfTypedError, match=rf"is on{after}: .*\(typed before it: 2 char"):
        next(typed)
    assert guest.pressed == ["alt-shift"] * pressed


# Value: protects=the rest of a text does not go to a window that came up meanwhile
# Value: fails_when=the layout of any window in front counts as the one that was changed
# Value: why_new=the windows of the other tests never change; seam=none; no_claim=between letters
def test_another_window_that_comes_up_during_a_change_gets_nothing() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    guest.thread = 2
    with pytest.raises(NotTypedError, match=r"'a\.txt' came to the front"):
        next(typed)


def test_a_dos_window_that_comes_up_during_a_change_gets_nothing() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.lost = 10
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    guest.kind, guest.thread = "tty", 2
    with pytest.raises(NotTypedError, match="came to the front"):
        next(typed)
    assert guest.pressed == []


def test_a_menu_that_the_letters_opened_is_not_closed() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    guest.menu = True
    with pytest.raises(NotTypedError, match="would close the open menu"):
        next(typed)
    assert guest.pressed == []


def test_a_window_that_went_away_gets_no_combination() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    guest.unfocused = 10**6
    with pytest.raises(NotTypedError, match="no window has the focus any more"):
        next(typed)
    assert guest.pressed == []


def test_a_change_that_came_by_itself_is_not_undone() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    guest.codes.reverse()
    assert next(typed) == RUSSIAN.keys["д"]
    assert guest.pressed == []


def test_a_layout_that_moves_without_a_change_is_told_too() -> None:
    guest = Guest(RUSSIAN.code, US.code)  # chosen before the typing began
    typed = strokes(guest, "д", guest.sleep)
    next(typed)
    guest.codes.reverse()
    with pytest.raises(HalfTypedError, match="went from Russian to English"):
        next(typed)


def test_a_layout_that_went_away_while_typing_is_told() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "да", guest.sleep)
    next(typed)
    next(typed)
    guest.codes.reverse()
    with pytest.raises(HalfTypedError, match="went from Russian to English"):
        next(typed)


def test_a_window_that_the_text_opened_may_have_another_layout() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typed = strokes(guest, "д", guest.sleep)
    next(typed)
    guest.codes.reverse()
    guest.thread = 2
    assert list(typed) == []


def test_a_third_layout_is_passed_by() -> None:
    guest = Guest(US.code, UKRAINIAN, RUSSIAN.code)
    assert guest.type("aбв") == "aбв"
    assert guest.pressed == ["alt-shift", "alt-shift"]


def test_an_unknown_layout_is_left_for_a_known_one() -> None:
    guest = Guest(UKRAINIAN, US.code)
    assert guest.type("abc") == "abc"


@pytest.mark.parametrize(
    ("codes", "text", "why"),
    [
        ((US.code,), "abж", "'ж': the English (US) layout stays on: neither alt-shift nor ctrl-"),
        ((RUSSIAN.code,), "win", "'w': the Russian layout stays on"),
        (
            (US.code, UKRAINIAN),
            "ж",
            "no Russian layout: alt-shift gives only English (US), layout 04220422",
        ),
    ],
)
def test_a_layout_that_is_not_there_is_told(codes: tuple[int, ...], text: str, why: str) -> None:
    guest = Guest(*codes)
    with pytest.raises(NotTypedError) as caught:
        guest.type(text)
    assert why in str(caught.value)
    assert ("typed before it: 2 characters" in str(caught.value)) is (text == "abж")


def test_an_open_menu_is_not_closed_by_a_change() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.menu = True
    with pytest.raises(NotTypedError, match="would close the open menu"):
        guest.type("ж")
    assert guest.pressed == []


def test_a_menu_that_opens_during_a_change_stops_it() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.lost = 1
    typed = strokes(guest, "aд", guest.sleep)
    next(typed)
    guest.opens = True
    with pytest.raises(NotTypedError, match="would close the open menu"):
        next(typed)
    assert guest.pressed == ["alt-shift"]


@pytest.mark.parametrize("trouble", ["unread", "unfocused"])
def test_a_window_that_only_opens_is_waited_for(trouble: str) -> None:
    guest = Guest(RUSSIAN.code, US.code)
    setattr(guest, trouble, 3)
    assert guest.type("dir") == "dir"


@pytest.mark.parametrize("window", [True, False])
def test_dos_has_a_combination_for_each_layout(*, window: bool) -> None:
    guest = Guest(US.code)
    if window:
        guest.kind = "tty"
    else:
        guest.error = TextModeError("a text mode")
    assert guest.type("dir Мои\ndir") == "dir Мои\ndir"
    assert guest.pressed == ["ctrl_r-shift_r", "ctrl-shift"]


def in_dos() -> Guest:
    guest = Guest(US.code)
    guest.error = TextModeError("a text mode")
    return guest


# Value: protects=DOS is left in the Latin layout, however the typing ends
# Value: fails_when=the way back is left out at the end, or when no more keys are asked for
# Value: why_new=the text of the other test ends in Latin; seam=none; no_claim=a real DOS
@pytest.mark.parametrize("letters", [1, 2, None])
def test_dos_is_left_in_latin(letters: int | None) -> None:
    guest = in_dos()
    typed = strokes(guest, "да", guest.sleep)
    if letters is None:
        list(typed)
    else:
        for _ in range(letters):
            next(typed)
        assert guest.codes == [RUSSIAN.code]
        typed.close()
    assert guest.codes == [US.code]


def test_dos_is_left_in_latin_when_the_change_is_given_up() -> None:
    guest = in_dos()

    def stop(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        next(strokes(guest, "д", stop))
    assert guest.codes == [US.code]


@pytest.mark.parametrize("fails", [False, True])
def test_dos_is_left_in_latin_after_a_russian_combination(*, fails: bool) -> None:
    guest = in_dos()
    seen: list[int] = []

    def press() -> None:
        seen.extend(guest.codes)
        if fails:
            raise KeyboardInterrupt

    with contextlib.suppress(KeyboardInterrupt):
        press_letter(guest, "alt-ф", guest.sleep, press)
    assert (seen, guest.codes) == ([RUSSIAN.code], [US.code])


# Value: protects=a boot menu or a Windows setup gets no Latin letters in place of Russian ones
# Value: fails_when=every text mode counts as DOS with its keyboard driver
# Value: why_new=a fake DOS always had the driver; seam=none; no_claim=other drivers
@pytest.mark.parametrize(
    "memory",
    [
        b"",
        KEYB.replace(b"KEYB\0", b"KEYBD"),
        KEYB.replace(b"\xa0\x0a", b"\xa1\x0a"),  # a copy, not where the program lies
        KEYB.replace(struct.pack("<H", 433), b"\xff\xff"),  # longer than the memory
    ],
)
def test_dos_without_its_driver_gets_latin_letters_only(memory: bytes) -> None:
    guest = in_dos()
    guest.memory = memory
    assert guest.type("dir") == "dir"
    with pytest.raises(NotTypedError, match="no keyboard driver KEYB"):
        guest.type("да")
    assert (guest.typed, guest.pressed) == ("dir", [])


def test_dos_gets_no_combination_for_latin_text() -> None:
    guest = Guest(US.code)
    guest.error = TextModeError("a text mode")
    guest.type("dir c:")
    assert guest.pressed == []


@pytest.mark.parametrize("why", ["unread", "code page", "no window"])
def test_a_guest_that_tells_no_layout_gets_latin_letters_only(why: str) -> None:
    guest = Guest(US.code, codepage="cp437" if why == "code page" else "cp866")
    if why == "unread":
        guest.error = WindowsUnreadError("Windows is unread")
    guest.unfocused = 10**6 if why == "no window" else 0
    assert not choose_layout(guest, "abc", (), guest.sleep)
    assert guest.type("abc") == "abc"
    with pytest.raises(
        NotTypedError, match=r"'ж': the Russian layout cannot be chosen: .*(is|not)"
    ):
        guest.type("xж")
    assert guest.typed == "abc"  # nothing of the text that cannot be typed whole
    assert guest.pressed == []


@pytest.mark.parametrize("code", [US.code, RUSSIAN.code])
def test_a_russian_letter_in_a_combination_brings_its_layout(code: int) -> None:
    guest = Guest(code, US.code + RUSSIAN.code - code)
    seen: list[int] = []

    def press() -> None:
        guest.front()
        seen.append(guest.codes[0])

    press_letter(guest, "alt-ф", guest.sleep, press)
    press_letter(guest, "н", guest.sleep, press)
    assert seen == [RUSSIAN.code, RUSSIAN.code]
    assert len(guest.pressed) == (code == US.code)


@pytest.mark.parametrize(
    ("text", "combos", "changed"),
    [
        ("5 да", (), True),
        ("dir да", ("alt-ф",), False),
        ("5\nда", (), False),  # after an Enter another window may listen
        ("", ("alt-ф", "ret"), True),
        ("", ("ret", "alt-ф"), False),
        ("", (), False),
    ],
)
def test_the_layout_of_the_first_letter_can_be_chosen_before(
    text: str, combos: tuple[str, ...], *, changed: bool
) -> None:
    guest = Guest(US.code, RUSSIAN.code)
    assert choose_layout(guest, text, combos, guest.sleep) is changed
    assert guest.pressed == ["alt-shift"] * changed
    assert not choose_layout(guest, text, combos, guest.sleep)


def test_a_latin_combination_is_pressed_as_it_is() -> None:
    guest = Guest(RUSSIAN.code, US.code)
    press_letter(guest, "alt-f4", guest.sleep, lambda: None)
    assert (guest.looks, guest.pressed) == (0, [])


def test_a_combination_that_cannot_be_pressed_is_not() -> None:
    guest = Guest(US.code)
    with pytest.raises(NotTypedError, match="'alt-ф': the English"):
        press_letter(guest, "alt-ф", guest.sleep, lambda: pytest.fail("pressed"))


def test_a_character_of_no_layout_is_refused() -> None:
    check_text("Ёж №1 & [Co]\n")
    with pytest.raises(ValueError, match="no key types 'é'"):
        check_text("café")


@pytest.mark.parametrize(
    ("code", "good"),
    [
        (US.code, True),
        (UKRAINIAN, True),
        (0xF0020409, True),
        (0x04090419, True),  # Russian on a US keyboard
        (0, False),
        (0x00000409, False),
        (0x51480904, False),
    ],
)
def test_what_can_be_a_layout(code: int, *, good: bool) -> None:
    assert is_code(code) is good
