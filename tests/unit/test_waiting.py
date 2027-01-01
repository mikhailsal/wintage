"""The wait loop against a scripted machine and a fake clock: no emulator, no real sleeping."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import pytest

from wintage import matching
from wintage.fontfiles import FontsMissingError
from wintage.front import Front, Layer, Window
from wintage.health import PASSING, Probe, parse_registers
from wintage.image import Region
from wintage.png import RgbImage
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    UnwatchedError,
    WaitSpec,
    WaitTimeoutError,
    wait,
)
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.waiting import AnyScreen

REAL_MODE = (
    "SS =0000 0\nCS =f000 000f0000\nESP=00001000 EIP=0000b5a8 EFL=00000246 HLT=1 CR0=00000010\n"
)
PROTECTED = (
    "SS =0000 0\nCS =0028 00000000\nESP=00001000 EIP=c0001234 EFL=00000202 HLT=0 CR0=80000011\n"
)
WIDTH, HEIGHT = 40, 30


def frame(*spots: tuple[int, int, int, int]) -> RgbImage:
    """A black frame with white rectangles (x, y, width, height)."""
    pixels = bytearray(WIDTH * HEIGHT * 3)
    for x0, y0, w, h in spots:
        for y in range(y0, y0 + h):
            pixels[(y * WIDTH + x0) * 3 : (y * WIDTH + x0 + w) * 3] = b"\xff" * (w * 3)
    return RgbImage(WIDTH, HEIGHT, bytes(pixels))


def blinking(t: float) -> tuple[tuple[int, int, int, int], ...]:
    """A 9x2 cursor at (2, 20), on for 0.27 s, off for 0.27 s, as QEMU draws it."""
    return ((2, 20, 9, 2),) if int(t / 0.27) % 2 else ()


@dataclass
class Machine:
    """A scripted machine: every reading is a function of the fake time."""

    screen: Callable[[float], RgbImage] = lambda _t: frame()
    text: Callable[[float], str | None] = lambda _t: None
    title: Callable[[float], str | None] = lambda _t: None
    chosen: Callable[[float], int] = lambda _t: -1  # the row of the highlighted line
    status: str = "running"
    ticks: Callable[[float], int] = lambda t: int(t * 18.2)
    dump: str = REAL_MODE
    t: float = 0.0
    frames_taken: list[float] = field(default_factory=list)
    read_frames: list[RgbImage | None] = field(default_factory=list)
    reading_s: float = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds

    def frame(self) -> RgbImage:
        self.frames_taken.append(self.t)
        return self.screen(self.t)

    def read_screen(self, frame: RgbImage | None = None) -> AnyScreen:
        self.read_frames.append(frame)
        self.t += self.reading_s
        text = self.text(self.t)
        if text is None:
            raise FontsMissingError("a graphics mode without fonts")
        state = VideoState(3, 80, 25, 0, 0, 0)
        lines = tuple(line.ljust(80) for line in text.splitlines())
        chosen = self.chosen(self.t)
        colours = tuple(
            (b"\x70" * 40 if row == chosen else b"\x07" * 40) + b"\x07" * 40
            for row in range(len(lines))
        )
        return TextScreen(state, lines, colours)

    def front(self, frame: RgbImage | None = None) -> Front:
        assert frame is not None
        title = self.title(self.t)
        if title is None:
            raise WindowsUnreadError("this is not Windows 95 or 98")
        return Front(Window("dialog", title, None) if title else None, None)

    def pointer_place(self) -> tuple[int, int] | None:
        return None

    def probe(self) -> Probe:
        return Probe(self.t, self.status, self.ticks(self.t), parse_registers(self.dump))


def run(machine: Machine, spec: WaitSpec, reference: RgbImage | None = None) -> float:
    """Wait and return the fake time it ended at."""
    wait(machine, spec, reference, now=machine.now, sleep=machine.sleep)
    return machine.t


@pytest.mark.parametrize(
    ("spec", "text", "came"),
    [
        (WaitSpec(text="Done", stable=1, timeout=3), "Done", True),  # the picture keeps moving
        (WaitSpec(text="Done", stable=1, timeout=3), "Wait", False),
        (WaitSpec(text="Done", stable=1, timeout=9, fail_text="Error"), "Done", True),
        (WaitSpec(text="Done", stable=1, timeout=9, fail_text="Error"), "Wait", False),
    ],
)
def test_an_error_tells_whether_only_the_stillness_was_missing(
    spec: WaitSpec,
    text: str,
    came: bool,  # noqa: FBT001
) -> None:
    machine = Machine(
        screen=lambda t: frame((int(t * 4) % 4 * 10, 0, 10, 10)),
        text=lambda t: f"{text} Error" if t > 5 else text,
    )
    with pytest.raises((WaitTimeoutError, FailureSeenError)) as told:
        run(machine, spec)
    assert isinstance(told.value, WaitTimeoutError | FailureSeenError)
    assert told.value.came == came
    assert isinstance(told.value, FailureSeenError) == (spec.fail_text is not None)


def test_text_wait_reads_no_pictures() -> None:
    machine = Machine(text=lambda t: "Setup is ready" if t >= 1.5 else "Loading...")
    assert 1.5 <= run(machine, WaitSpec(text="ready")) < 1.8
    assert machine.frames_taken == []


def test_a_window_is_waited_for_by_its_title_and_reads_no_text() -> None:
    titles = {0: None, 1: "", 2: "Other\nRun", 3: "Run"}  # Windows starts, then nothing is active
    machine = Machine(title=lambda t: titles[min(int(t), 3)])
    assert 3 <= run(machine, WaitSpec(window="^Run$")) < 3.3
    assert machine.read_frames == []


def test_a_highlighted_line_is_waited_for() -> None:
    machine = Machine(text=lambda _t: "New\nOpen\nSave", chosen=lambda t: min(int(t), 2))
    assert 1 <= run(machine, WaitSpec(highlighted="Open")) < 1.3


def test_all_that_the_screen_should_say_must_hold_at_once() -> None:
    machine = Machine(
        title=lambda t: "Files" if t < 2 or t >= 5 else "Other",
        text=lambda t: "New\nOpen" if t >= 1 else "New\nWait",
        chosen=lambda t: 1 if t >= 4 else 0,
    )
    spec = WaitSpec(text="Open", window="Files", highlighted="Open")
    assert 5 <= run(machine, spec) < 5.3


@pytest.mark.parametrize(
    ("spec", "title", "text"),
    [
        (WaitSpec(window="Run", text="Open:"), "Run", ("Wait", "Open:")),
        (WaitSpec(highlighted="New", text="Ready"), None, ("New\nWait", "New\nReady")),
        (WaitSpec(highlighted="Open"), None, (None, "Open")),  # a logo first
    ],
)
def test_a_text_that_comes_last_is_waited_for(
    spec: WaitSpec, title: str | None, text: tuple[str | None, str]
) -> None:
    machine = Machine(title=lambda _t: title, text=lambda t: text[t >= 2], chosen=lambda _t: 0)
    assert 2 <= run(machine, spec) < 2.3


def test_a_window_that_can_no_longer_be_read_does_not_count() -> None:
    machine = Machine(
        title=lambda t: "Run" if t < 1 else None, text=lambda t: "OK" if t >= 2 else "x"
    )
    with pytest.raises(WaitTimeoutError, match="no window: this is not Windows"):
        run(machine, WaitSpec(window="Run", text="OK", timeout=3))


class Drawn(Machine):
    """A machine in a graphics mode: "Open" is written while the top left corner is lit."""

    def frame(self) -> RgbImage:
        taken = super().frame()
        self.t += 0.1  # the machine goes on meanwhile
        return taken

    def read_screen(self, frame: RgbImage | None = None) -> AnyScreen:
        assert frame is not None
        line = TextLine("Open", Region(0, 0, 8, 8), (0, 2, 4, 6))
        return ScreenText((line,) if any(frame.pixels[:3]) else ())

    def front(self, frame: RgbImage | None = None) -> Front:
        whole = Region(0, 0, WIDTH, HEIGHT)
        return replace(super().front(frame), layers=(Layer(whole, whole, active=True),))


@pytest.mark.parametrize("late", range(20))
def test_the_text_of_the_old_window_does_not_count_for_the_new_one(late: int) -> None:
    turn = 1 + late / 20  # at any moment of a look
    machine = Drawn(
        title=lambda t: "Files" if t < turn else "Run",
        screen=lambda t: frame((0, 0, 8, 8)) if t < turn else frame(),
    )
    with pytest.raises(WaitTimeoutError, match="active window: 'Run'"):
        run(machine, WaitSpec(window="Run", text="Open", timeout=4))


@pytest.mark.parametrize("late", range(20))
def test_a_window_that_becomes_readable_does_not_take_the_text_of_before(late: int) -> None:
    turn = 1 + late / 20
    machine = Drawn(
        title=lambda t: None if t < turn else "Run",
        screen=lambda t: frame((0, 0, 8, 8)) if t < turn else frame(),
    )
    with pytest.raises(WaitTimeoutError, match="active window: 'Run'"):
        run(machine, WaitSpec(window="Run", text="Open", timeout=4))


@pytest.mark.parametrize("late", range(20))
def test_a_line_highlighted_before_its_window_was_active_does_not_count(late: int) -> None:
    turn = 1 + late / 20

    class Raised(Drawn):
        def front(self, frame: RgbImage | None = None) -> Front:
            front = super().front(frame)
            return replace(front, layers=(replace(front.layers[0], active=self.t >= turn),))

    navy, white = (
        RgbImage(WIDTH, HEIGHT, bytes(colour) * (WIDTH * HEIGHT))
        for colour in ((0, 0, 128), (255, 255, 255))
    )
    machine = Raised(title=lambda _t: "Files", screen=lambda t: navy if t < turn else white)
    with pytest.raises(WaitTimeoutError, match="nothing is highlighted"):
        run(machine, WaitSpec(highlighted="Open", timeout=4))


@pytest.mark.parametrize("late", range(20))
def test_the_text_of_the_next_page_does_not_count_for_the_window_before(late: int) -> None:
    turn = 1 + late / 20

    class Browser(Drawn):
        def read_screen(self, frame: RgbImage | None = None) -> AnyScreen:
            self.t += 0.1  # the page is asked after the picture was taken
            screen = super().read_screen(frame)
            assert isinstance(screen, ScreenText)
            told = tuple(replace(line, on_page=True) for line in screen.lines)
            return ScreenText(told if self.t >= turn else ())

    machine = Browser(
        title=lambda t: "Old" if t < turn else "New", screen=lambda _t: frame((0, 0, 8, 8))
    )
    with pytest.raises(WaitTimeoutError, match="active window: 'New'"):
        run(machine, WaitSpec(window="Old", text="Open", timeout=4))


def test_unread_windows_are_looked_for_once_in_a_look() -> None:
    looks = []

    class Booting(Drawn):
        def front(self, frame: RgbImage | None = None) -> Front:
            looks.append(self.t)
            return super().front(frame)

    with pytest.raises(WaitTimeoutError):
        run(Booting(), WaitSpec(window="Run", text="Open", timeout=2))
    assert len(set(looks)) == len(looks) > 2


def test_a_highlighted_line_of_a_window_is_waited_for() -> None:
    def screen(t: float) -> RgbImage:
        lit = (0, 0, 128) if t >= 1 else (255, 255, 255)
        return RgbImage(WIDTH, HEIGHT, bytes(lit) * (WIDTH * HEIGHT))

    machine = Drawn(title=lambda _t: "Files", screen=screen)
    assert 1 <= run(machine, WaitSpec(highlighted="^Open$")) < 1.6


def test_a_highlighted_line_nobody_could_look_for_is_told() -> None:
    machine = Drawn(screen=lambda _t: frame((0, 0, 8, 8)))
    with pytest.raises(WaitTimeoutError, match="no window: this is not Windows") as told:
        run(machine, WaitSpec(highlighted="Open", timeout=1))
    assert "nothing is highlighted" not in told.value.reason


def test_the_older_fields_keep_their_places() -> None:
    assert WaitSpec(None, frame()) == WaitSpec(image=frame())
    assert WaitSpec(*(None, None, True)) == WaitSpec(change=True)


def test_a_window_then_stillness_and_failures() -> None:
    def machine() -> Machine:
        return Machine(
            title=lambda t: "Run" if t >= 1 else "Old",
            text=lambda t: "Error 5" if t >= 4 else "x",
            screen=lambda t: frame((0, 0, 30, min(int(t * 4), 8))),  # drawn until t = 2
        )

    assert 3 <= run(machine(), WaitSpec(window="Run", stable=1)) < 3.6
    with pytest.raises(FailureSeenError):
        run(machine(), WaitSpec(window="Never", fail_text="Error"))


@pytest.mark.parametrize(
    ("machine", "spec", "words"),
    [
        (
            Machine(title=lambda _t: "Old"),
            WaitSpec(window="Run", timeout=1),
            "the active window 'Run': not seen in 1 s; active window: 'Old' not on the screen",
        ),
        (Machine(title=lambda _t: ""), WaitSpec(window="Run", timeout=1), "active window: none"),
        (Machine(), WaitSpec(window="Run", timeout=1), "no window: this is not Windows"),
        (
            Machine(text=lambda _t: "New\nOpen", chosen=lambda _t: 0),
            WaitSpec(highlighted="Open", timeout=1),
            "the highlighted line 'Open': not seen in 1 s; highlighted: 'New'",
        ),
        (
            Machine(text=lambda _t: "New"),
            WaitSpec(highlighted="Open", timeout=1),
            "nothing is highlighted",
        ),
    ],
)
def test_a_timeout_tells_what_is_there_instead(
    machine: Machine, spec: WaitSpec, words: str
) -> None:
    with pytest.raises(WaitTimeoutError) as told:
        run(machine, spec)
    assert words in told.value.reason


def test_a_text_wait_outlasts_a_picture_without_fonts() -> None:
    machine = Machine(text=lambda t: "Setup is ready" if t >= 1.5 else None)  # a logo first
    assert 1.5 <= run(machine, WaitSpec(text="ready")) < 1.8
    logo = Machine()
    with pytest.raises(WaitTimeoutError, match="the screen is in a graphics mode without fonts"):
        run(logo, WaitSpec(text="ready", timeout=2))


def test_stillness_is_counted_by_frames_and_the_text_is_of_the_last_one() -> None:
    machine = Machine(  # the picture changes while its text is being read
        text=lambda _t: "ready", screen=lambda t: frame((5, 5, 20, 20)) if t >= 2 else frame()
    )
    machine.reading_s = 1.0
    spec = WaitSpec(text="ready", stable=1.2)
    result = wait(machine, spec, now=machine.now, sleep=machine.sleep)
    assert result.frame == frame((5, 5, 20, 20))
    assert result.frame is machine.read_frames[-1]
    assert machine.frames_taken[-1] - 2 >= 1.2


def test_image_wait_reports_where() -> None:
    template = frame((0, 0, 3, 2))
    template = RgbImage(5, 4, b"".join(template.pixels[y * WIDTH * 3 :][:15] for y in range(4)))
    machine = Machine(screen=lambda t: frame((10, 10, 3, 2)) if t >= 2 else frame())
    result = wait(machine, WaitSpec(image=template), now=machine.now, sleep=machine.sleep)
    assert result.found_at == (10, 10)
    # gstack-timing-ok: machine.now is a fake clock, so elapsed is deterministic
    assert 2 <= result.elapsed < 2.3


def test_change_ignores_a_blinking_cursor() -> None:
    machine = Machine(screen=lambda t: frame(*blinking(t), *([(0, 0, 30, 5)] if t >= 3 else [])))
    assert 3 <= run(machine, WaitSpec(change=True), frame()) < 3.3


def test_change_counts_a_small_change_once_it_lasts() -> None:
    machine = Machine(screen=lambda t: frame((5, 5, 2, 13)) if t >= 1 else frame())
    assert 2 <= run(machine, WaitSpec(change=True), frame()) < 2.3


def test_change_measured_from_the_reference_taken_before_the_action() -> None:
    # The screen changed before the wait began: a reference from before still sees it.
    machine = Machine(screen=lambda _t: frame((0, 0, 30, 5)))
    assert run(machine, WaitSpec(change=True), reference=frame()) == 0


def test_stable_ignores_a_cursor_blinking_in_one_place() -> None:
    def screen(t: float) -> RgbImage:
        drawing = [(0, int(t * 10) % HEIGHT, 30, 1)] if t < 2 else []
        return frame(*blinking(t), *drawing)

    machine = Machine(screen=screen)
    assert 3 <= run(machine, WaitSpec(stable=1)) < 3.6


def shaded(shade: int) -> RgbImage:
    """A black frame with an 8x16 cell (a digit) at (4, 4) in one shade of grey."""
    pixels = bytearray(frame().pixels)
    for y in range(4, 20):
        pixels[(y * WIDTH + 4) * 3 : (y * WIDTH + 12) * 3] = bytes([shade]) * 24
    return RgbImage(WIDTH, HEIGHT, bytes(pixels))


def test_stable_waits_while_a_small_area_keeps_redrawing() -> None:
    # A progress digit redrawn with a new value every 0.25 s until t = 3 is no blinking cursor.
    machine = Machine(screen=lambda t: shaded(10 + 20 * min(int(t / 0.25), 12)))
    assert run(machine, WaitSpec(stable=1)) >= 4


def test_a_region_off_the_screen_waits_for_the_mode_that_shows_it() -> None:
    # Text mode first, then a bigger graphics mode in which the region holds the picture.
    big = bytearray(80 * 60 * 3)
    for y in (40, 41):
        big[(y * 80 + 50) * 3 : (y * 80 + 53) * 3] = b"\xff" * 9
    machine = Machine(screen=lambda t: RgbImage(80, 60, bytes(big)) if t >= 2 else frame())
    spec = WaitSpec(image=RgbImage(3, 2, b"\xff" * 18), region=Region(48, 38, 10, 10))
    result = wait(machine, spec, now=machine.now, sleep=machine.sleep)
    assert result.found_at == (50, 40)


def test_stable_restarts_when_a_small_spot_moves() -> None:
    # A caret moving one cell every 0.5 s (typing) is not stable; it stops at t = 3.
    machine = Machine(screen=lambda t: frame((min(int(t / 0.5), 6) * 3, 5, 2, 13)))
    assert run(machine, WaitSpec(stable=1)) >= 4


def test_change_then_stable() -> None:
    machine = Machine(screen=lambda t: frame((0, 0, 30, min(int(t), 4))) if t >= 1 else frame())
    assert 5 <= run(machine, WaitSpec(change=True, stable=1), frame()) < 5.6


def test_stillness_after_the_deadline_is_too_late() -> None:
    # The pause between two looks is longer than the timeout: it is cut short.
    with pytest.raises(WaitTimeoutError, match=r"not seen in 0\.1 s"):
        run(Machine(screen=lambda _t: frame()), WaitSpec(stable=0.2, timeout=0.1))


@pytest.mark.parametrize("timeout", [20.5, 21.5, 22.5, 23.5, 24.5])  # one after every look
def test_a_deadline_that_passes_between_two_looks_at_the_clock_is_a_timeout(
    timeout: float,
) -> None:
    ticks = itertools.count()

    def sleep(seconds: float) -> None:
        assert seconds > 0

    with pytest.raises(WaitTimeoutError):
        wait(
            Machine(screen=lambda _t: frame()),
            WaitSpec(change=True, timeout=timeout, hang_after=0),
            frame(),
            now=lambda: float(next(ticks)),
            sleep=sleep,
        )


def test_timeout_keeps_the_last_screen() -> None:
    machine = Machine(screen=lambda t: frame(*blinking(t)))
    with pytest.raises(WaitTimeoutError, match=r"a change: not seen in 2 s; .* 40x30") as caught:
        run(machine, WaitSpec(change=True, timeout=2), frame())
    assert caught.value.frame is not None
    assert caught.value.frame.width == WIDTH


def test_text_timeout_shows_the_text() -> None:
    machine = Machine(text=lambda _t: "C:\\>")
    with pytest.raises(WaitTimeoutError, match=r"(?s)text 'Setup': not seen in 1 s; screen:\nC:"):
        run(machine, WaitSpec(text="Setup", timeout=1))


@pytest.mark.parametrize(
    "spec", [WaitSpec(text="ready", fail_text="Err.r"), WaitSpec(stable=9, fail_text="Err.r")]
)
def test_a_text_that_means_failure_ends_the_wait_at_once(spec: WaitSpec) -> None:
    machine = Machine(text=lambda t: "Error 5" if t >= 2 else "Loading")
    with pytest.raises(FailureSeenError) as told:
        run(machine, spec)
    assert "Error 5" in str(told.value)
    assert told.value.reason == "the screen shows 'Err.r'"
    assert 2 <= machine.t < 2.5


def test_an_old_failure_counts_only_after_it_has_been_away() -> None:
    old = WaitSpec(text="ready", fail_text="Error", old_failures=frozenset({"Error"}))
    assert run(Machine(text=lambda t: "Error" if t < 2 else "ready"), old) < 2.5
    again = Machine(text=lambda t: "Loading" if 1 <= t < 2 else "Error")
    with pytest.raises(FailureSeenError):
        run(again, old)
    assert 2 <= again.t < 2.5


def test_a_wait_tells_which_old_failures_never_went_away() -> None:
    old = frozenset({"Error 1", "Error 2"})
    spec = WaitSpec(text="ready", fail_text=r"Error \d", old_failures=old)
    result = wait(Machine(text=lambda _t: "Error 2 ready"), spec)
    assert result.old_failures == {"Error 2"}


def test_a_failure_is_told_before_the_rest_of_the_screen_is_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.5)
    machine = Machine(text=lambda _t: "Error\n" + "a" * 40 + "!")
    with pytest.raises(FailureSeenError):
        run(machine, WaitSpec(text="ready", fail_text="Error|(a+)+$"))


@pytest.mark.parametrize("asked", [WaitSpec(change=True), WaitSpec(stable=1)])
def test_a_failure_nobody_could_look_for_is_not_a_success(asked: WaitSpec) -> None:
    machine = Machine(screen=lambda _t: frame((5, 5, 20, 20)))  # a graphics mode without fonts
    with pytest.raises(UnwatchedError, match=r"fail_text.*without fonts") as told:
        run(machine, replace(asked, fail_text="Error"), frame())
    assert told.value.frame == told.value.result.frame == frame((5, 5, 20, 20))


def test_a_logo_on_the_way_may_stay_unread() -> None:
    machine = Machine(text=lambda t: "C:" if t >= 1 else None)
    assert run(machine, WaitSpec(stable=2, fail_text="Error")) >= 2


def test_a_failure_is_told_with_the_screen_it_was_seen_on() -> None:
    machine = Machine(
        text=lambda t: "Error" if 1 <= t < 1.2 else "Loading",
        screen=lambda t: frame((5, 5, 20, 20)) if 1 <= t < 1.2 else frame(),
    )
    with pytest.raises(FailureSeenError) as told:
        run(machine, WaitSpec(text="ready", fail_text="Error"))
    assert told.value.frame == frame((5, 5, 20, 20))
    assert told.value.screen is not None
    assert told.value.screen.text() == "Error"


@pytest.mark.parametrize(
    ("width", "later", "shown"),
    [(640, "Error", 4), (800, "Error", 3), (640, "C:\\>", 3), (800, None, 3)],
)
def test_the_picture_of_a_failure_in_a_text_mode_shows_it(
    width: int, later: str | None, shown: int
) -> None:
    """The text is read from the memory, a moment after the picture was taken."""

    def screen(_t: float) -> RgbImage:
        number = len(machine.frames_taken)
        size = (width, 600 if width == 800 else 400) if number > 3 else (640, 400)
        return RgbImage(*size, bytes([number]) * (size[0] * size[1] * 3))

    texts = ["", "Loading", "Loading", "Error", later]
    machine = Machine(text=lambda _t: texts[len(machine.frames_taken)], screen=screen)
    with pytest.raises(FailureSeenError) as told:
        run(machine, WaitSpec(stable=5, fail_text="Error"))
    assert told.value.frame is not None
    assert told.value.frame.pixels[0] == shown  # not one without it


def test_another_failure_in_place_of_the_old_one_is_new() -> None:
    old = frozenset({"Access denied"})
    spec = WaitSpec(text="ready", fail_text="Access denied|Disk full", old_failures=old)
    machine = Machine(text=lambda t: "Access denied" if t < 2 else "Disk full\nready")
    with pytest.raises(FailureSeenError):
        run(machine, spec)
    assert 2 <= machine.t < 2.5


def test_a_still_timer_in_real_mode_is_a_hang() -> None:
    machine = Machine(ticks=lambda _t: 1234)
    with pytest.raises(MachineStateError, match="hung: the BIOS timer stood still for 4"):
        run(machine, WaitSpec(change=True, timeout=60, hang_after=4))
    assert machine.t < 7


def test_a_still_timer_in_protected_mode_is_not_a_hang() -> None:
    machine = Machine(ticks=lambda _t: 1234, dump=PROTECTED)
    with pytest.raises(WaitTimeoutError):
        run(machine, WaitSpec(change=True, timeout=20, hang_after=4))


def test_hang_watch_can_be_turned_off() -> None:
    machine = Machine(ticks=lambda _t: 1234)
    with pytest.raises(WaitTimeoutError):
        run(machine, WaitSpec(change=True, timeout=20, hang_after=0))


def test_a_paused_machine_fails_at_once() -> None:
    machine = Machine(status="paused")
    with pytest.raises(MachineStateError, match="paused: it stands still"):
        run(machine, WaitSpec(stable=1))
    assert machine.t == 0


@pytest.mark.parametrize("state", sorted(PASSING))
def test_the_screen_is_not_looked_at_until_a_state_has_passed(state: str) -> None:
    """It is still the old one, and stands still."""

    class Loading(Machine):
        def probe(self) -> Probe:
            self.status = state if self.t < 20 else "running"
            return super().probe()

    def loading() -> Machine:
        return Loading(
            text=lambda _t: text,
            screen=lambda t: frame((5, 5, 20, 20)) if t < 20 else frame(),
        )

    text = "ready"
    for spec in (WaitSpec(text=text), WaitSpec(text=text, fail_text="Error"), WaitSpec(stable=1)):
        machine = loading()
        assert 20 <= run(machine, spec) < 20.5 + spec.stable
        assert min(machine.frames_taken, default=20) >= 20
    machine = loading()
    with pytest.raises(WaitTimeoutError):
        run(machine, WaitSpec(change=True, timeout=25))  # the old screen is no reference
    machine = loading()
    with pytest.raises(WaitTimeoutError, match=f"the state {state}; nobody has looked"):
        run(machine, WaitSpec(window="Run", timeout=5))


@pytest.mark.parametrize("state", sorted(PASSING))
def test_a_state_that_passes_by_itself_is_sat_through(state: str) -> None:
    class Loading(Machine):
        def probe(self) -> Probe:
            self.status = state if self.t < 20 else "running"
            return super().probe()

    text = "ready"
    machine = Loading(text=lambda t: text if t >= 26 else "", ticks=lambda _t: 1234)
    assert 26 <= run(machine, WaitSpec(text=text)) < 27  # a still timer counts from 20 s on
    machine = Loading(text=lambda _t: "", ticks=lambda _t: 1234)
    with pytest.raises(MachineStateError, match="hung"):
        run(machine, WaitSpec(text=text))
    assert 30 <= machine.t < 34


@pytest.mark.parametrize(
    ("spec", "words"),
    [
        (WaitSpec(text="Setup"), "text 'Setup'"),
        (
            WaitSpec(text="a", window="b", highlighted="c", stable=1),
            "text 'a' and the active window 'b' and the highlighted line 'c' "
            "then 1 s without a change",
        ),
        (WaitSpec(change=True, stable=2), "a change then 2 s without a change"),
        (WaitSpec(image=frame(), stable=0.5), "the 40x30 image then 0.5 s without a change"),
        (WaitSpec(stable=3, region=None), "3 s without a change"),
    ],
)
def test_describe(spec: WaitSpec, words: str) -> None:
    assert spec.describe() == words


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "nothing to wait for"),
        ({"text": "a", "change": True}, "not several"),
        ({"image": frame(), "text": "a"}, "not several"),
        ({"window": "a", "image": frame()}, "not several"),
        ({"highlighted": "a", "change": True}, "not several"),
        ({"window": "("}, "bad regular expression"),
        ({"highlighted": ""}, "an empty text is on every screen"),
        ({"window": "a", "region": Region(0, 0, 5, 5)}, "region looks at pictures"),
        ({"text": "Setup ("}, "bad regular expression 'Setup \\(': missing \\)"),
        ({"text": "a", "region": Region(0, 0, 5, 5)}, "region looks at pictures"),
        ({"text": ""}, "an empty text is on every screen"),
        ({"text": "a", "fail_text": ""}, "an empty text is on every screen"),
        ({"text": "a", "timeout": -1.0}, "timeout must be 0 or more seconds"),
        ({"text": "a", "stable": float("nan")}, "stable must be 0 or more seconds"),
    ],
)
def test_spec_refuses(arguments: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        WaitSpec(**arguments)


def test_a_timeout_says_why_the_screen_was_not_read() -> None:
    with pytest.raises(WaitTimeoutError, match="without fonts"):
        run(Machine(), WaitSpec(text="ready", fail_text="Error", timeout=1))
