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
from wintage.typist import (
    STALL_S,
    HalfTypedError,
    NotTypedError,
    choose_layout,
    press_letter,
    strokes,
)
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
        self.handle = 1
        self.memory = KEYB
        self.looks = 0
        self.typed = ""
        self.pressed: list[str] = []
        self.deaf = False  # reads no keys any more
        self.slow = 0  # so many combinations are read only after the machine has given up
        self.stalls: list[tuple[float, Callable[[], None]]] = []  # before each letter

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
        return Front(
            active, None, layout=code, menu=self.menu, thread=self.thread, handle=self.handle
        )

    def read_memory(self, address: int, size: int) -> bytes:
        assert (address, size) == (0, 1 << 20)
        return self.memory.ljust(size, b"\0")

    def wait_read(self, _sleep: Sleep) -> float:
        if self.deaf:
            raise NotTypedError("busy or hung")
        seconds, happens = self.stalls.pop(0) if self.stalls else (0.0, lambda: None)
        happens()
        if self.deaf:
            raise NotTypedError("busy or hung")
        return seconds

    def press(self, combo: str, sleep: Sleep | None = None, _seconds: float = 0.0) -> None:
        assert sleep is not None
        if self.deaf:
            raise NotTypedError("busy or hung")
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
        if self.slow:
            self.slow -= 1
            raise HalfTypedError(f"busy or hung ({combo} went down)")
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


def test_digits_need_no_other_layout() -> None:
    guest = Guest(RUSSIAN.code, US.code)
    assert guest.type("10 20\n") == "10 20\n"
    assert guest.pressed == []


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


# Value: protects=typed text is never told as not typed, and an error keeps its own words
# Value: fails_when=the way back to Latin fails in DOS with the error of a text refused whole
# Value: why_new=no way back failed in the other tests; seam=none; no_claim=a real DOS
def test_dos_that_reads_no_keys_at_the_end_is_told_after_the_text() -> None:
    guest = in_dos()
    typed = strokes(guest, "д", guest.sleep)
    next(typed)
    guest.deaf = True
    with pytest.raises(HalfTypedError, match="the Russian layout may stay on: busy or hung"):
        next(typed)


# Value: protects=the user is told when Russian stays on in DOS, and only then
# Value: fails_when=a letter refused after the change of the layout counts as nothing done at all
# Value: why_new=in the other tests a letter went out first; seam=none; no_claim=a real DOS
@pytest.mark.parametrize("changed", [False, True])
def test_a_layout_that_stays_on_in_dos_is_told(*, changed: bool) -> None:
    guest = in_dos()
    guest.deaf = not changed

    def press() -> None:
        guest.deaf = True
        raise NotTypedError("busy or hung")

    with pytest.raises(NotTypedError, match="busy or hung") as told:
        press_letter(guest, "alt-ф", guest.sleep, press)
    assert guest.codes == [RUSSIAN.code if changed else US.code]
    assert isinstance(told.value, HalfTypedError) == changed
    assert ("the Russian layout may stay on" in str(told.value)) == changed


@pytest.mark.parametrize("typed", [0, 2])
def test_a_guest_that_reads_no_keys_is_told_with_what_was_typed(typed: int) -> None:
    guest = Guest(US.code, RUSSIAN.code)
    typing = strokes(guest, "abc", guest.sleep)
    for _ in range(typed):
        next(typing)
    guest.deaf = True
    with pytest.raises(NotTypedError, match="busy or hung") as told:
        next(typing)
    assert isinstance(told.value, HalfTypedError) == bool(typed)
    assert ("typed before it: 2 characters" in str(told.value)) == bool(typed)


# Value: protects=letters meant for one window do not go to another that came up meanwhile
# Value: fails_when=the window and its layout are looked at only before a long wait
# Value: why_new=no guest stood still between two letters; seam=none; no_claim=a real Windows
def test_the_window_is_looked_at_again_after_the_guest_has_stood_still() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.stalls = [(0.0, lambda: None), (STALL_S, lambda: setattr(guest, "thread", 2))]
    typing = strokes(guest, "abc", guest.sleep)
    next(typing)
    with pytest.raises(HalfTypedError, match=r"'b': 'a.txt' came to the front .*: 1 characters"):
        next(typing)
    assert guest.pressed == []


@pytest.mark.parametrize("unread", [0, 1, 10_000])
def test_a_layout_changed_while_the_guest_stood_still_is_changed_back(unread: int) -> None:
    guest = Guest(US.code, RUSSIAN.code)

    def happens() -> None:
        guest.unread = unread  # one look that fails is no reason to stop
        guest.codes.reverse()

    guest.stalls = [(0.0, lambda: None), (STALL_S, happens)]
    if unread > 1:
        with pytest.raises(HalfTypedError, match=r"no telling .*typed before it: 1 char"):
            guest.type("ab")
        assert guest.typed == "a"
    else:
        assert guest.type("ab") == "ab"
        assert guest.pressed == ["alt-shift"]


# Value: protects=digits, and text on a machine without Russian, stay in their window too
# Value: fails_when=only letters with a layout of their own are watched
# Value: why_new=the other stalls come between letters of a Russian machine; seam=none; no_claim=DOS
@pytest.mark.parametrize("codepage", ["cp866", "cp437"])
@pytest.mark.parametrize("comes", [None, "thread", "handle"])
def test_every_character_is_watched_while_the_guest_stands_still(
    codepage: str, comes: str | None
) -> None:
    guest = Guest(US.code, RUSSIAN.code, codepage=codepage)
    guest.stalls = [
        (0.0, lambda: None),
        (STALL_S, lambda: vars(guest).update({comes: 2} if comes else {})),
    ]
    if comes:
        with pytest.raises(HalfTypedError, match="came to the front meanwhile"):
            guest.type("123")
    else:
        assert guest.type("123") == "123"
    assert guest.pressed == []


# Value: protects=the letter after a change of the layout does not go to a guest that reads nothing
# Value: fails_when=the keyboard is looked at only before the change
# Value: why_new=the guest read all combinations before; seam=none; no_claim=a real guest
@pytest.mark.parametrize("dos", [False, True])
def test_a_guest_that_reads_no_keys_after_the_change_gets_no_letter(*, dos: bool) -> None:
    guest = in_dos() if dos else Guest(US.code, RUSSIAN.code)
    guest.stalls = [(0.0, lambda: None), (0.0, lambda: setattr(guest, "deaf", True))]
    left = "; the Russian layout may stay on" if dos else ""
    with pytest.raises(HalfTypedError, match=rf"^'д': busy or hung{left}$"):
        guest.type("да")
    assert guest.typed == ""


def test_dos_is_left_in_latin_when_the_way_back_is_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guest = in_dos()
    press = guest.press

    def interrupted(combo: str, sleep: Sleep | None = None) -> None:
        if combo == US.dos and US.dos not in guest.pressed:
            guest.pressed.append(combo)
            raise KeyboardInterrupt
        press(combo, sleep)

    monkeypatch.setattr(guest, "press", interrupted)
    with pytest.raises(KeyboardInterrupt):
        guest.type("да")
    assert guest.codes == [US.code]


def test_a_window_that_comes_with_the_next_line_is_watched_without_russian_too() -> None:
    guest = Guest(US.code, codepage="cp437")
    guest.error = TextModeError("a text mode")

    def comes() -> None:
        guest.error = None

    nothing = (0.0, lambda: None)
    guest.stalls = [nothing, nothing, (0.0, comes), (STALL_S, lambda: setattr(guest, "thread", 2))]
    with pytest.raises(HalfTypedError, match="came to the front meanwhile"):
        guest.type("a\n12")
    assert guest.typed == "a\n1"


# Value: protects=the first letter of a line, when Enter brought a window with another layout
# Value: fails_when=the window is looked at before the guest has read the Enter
# Value: why_new=the other stalls are 0.5 s or longer; seam=none; no_claim=a real guest
def test_a_line_begins_in_the_layout_of_the_window_that_came() -> None:
    guest = Guest(US.code, RUSSIAN.code)

    def comes() -> None:
        guest.thread = 2
        guest.codes.reverse()

    guest.stalls = [(0.0, lambda: None), (0.0, lambda: None), (0.1, comes)]
    assert guest.type("a\na") == "a\na"


@pytest.mark.parametrize("change", [{"thread": 2}, {"handle": 2}])
def test_a_window_that_comes_after_a_change_of_the_layout_gets_no_letter(
    change: dict[str, int],
) -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.stalls = [(0.0, lambda: None), (STALL_S, lambda: vars(guest).update(change))]
    with pytest.raises(HalfTypedError, match=r"^'д': .* came to the front meanwhile$"):
        guest.type("д")
    assert guest.typed == ""


def test_a_line_of_digits_does_not_ask_for_a_layout() -> None:
    guest = Guest(US.code, RUSSIAN.code)
    guest.stalls = [(0.0, lambda: None), (0.0, guest.codes.reverse)]
    assert guest.type("1\n") == "1\n"


def test_no_layout_is_chosen_before_on_a_machine_without_russian() -> None:
    guest = Guest(US.code, RUSSIAN.code, codepage="cp437")
    assert not choose_layout(guest, "д", (), guest.sleep)
    assert (guest.looks, guest.pressed) == (0, [])


def test_a_half_pressed_change_of_the_layout_is_no_untouched_guest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guest = Guest(US.code, RUSSIAN.code)

    def press(_combo: str, _sleep: Sleep | None = None) -> None:
        raise HalfTypedError("alt went down")

    monkeypatch.setattr(guest, "press", press)
    with pytest.raises(HalfTypedError, match="alt went down"):
        guest.type("д")


# Value: protects=DOS is not left in Russian without a word when it reads the change late
# Value: fails_when=a combination that went down counts as one that did not
# Value: why_new=a deaf guest refused the combination whole before; seam=none; no_claim=a real DOS
@pytest.mark.parametrize("slow", [1, 2])
@pytest.mark.parametrize("combo", [False, True])
def test_dos_that_reads_the_change_late_is_brought_back(slow: int, *, combo: bool) -> None:
    guest = in_dos()
    guest.slow = slow
    with pytest.raises(HalfTypedError, match="shift_r went down") as told:
        press_letter(guest, "alt-ф", guest.sleep, lambda: None) if combo else guest.type("да")
    assert (guest.pressed, guest.typed) == ([RUSSIAN.dos, US.dos], "")
    assert ("the Russian layout may stay on" in str(told.value)) == (slow > 1)


def test_a_second_change_that_is_refused_tells_of_the_first() -> None:
    guest = Guest(US.code, RUSSIAN.code)

    def happens() -> None:
        guest.codes.reverse()
        guest.menu = True

    guest.stalls = [(0.0, lambda: None), (STALL_S, happens)]
    with pytest.raises(HalfTypedError, match="would close the open menu"):
        guest.type("д")
    assert guest.pressed == ["alt-shift"]


def test_dos_that_reads_no_keys_does_not_hide_why_the_typing_ended() -> None:
    guest = in_dos()
    typed = strokes(guest, "да", guest.sleep)
    next(typed)
    guest.deaf = True
    with pytest.raises(InterruptedError):
        typed.throw(InterruptedError())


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
