"""Clicks: what is refused, where a text is clicked, and what a step makes of a click."""

from __future__ import annotations

import tomllib
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

from wintage import acting
from wintage.acting import CLICKED_S, Step, give_input, perform
from wintage.clicking import PAGE_LAG_S, TIP_S, Click, Drop, _after, aim
from wintage.draft import write_draft
from wintage.fontfiles import FontsMissingError
from wintage.front import Front, Layer
from wintage.image import Region
from wintage.journal import Entry, step_fields
from wintage.pagelink import PageView
from wintage.png import RgbImage
from wintage.pointer import NotClickedError, PressedError
from wintage.qemu import MachinePaths
from wintage.recipe import parse_recipe
from wintage.screentext import ScreenText, TextLine
from wintage.shownwords import Words
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import WaitResult, WaitSpec
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

pytestmark = pytest.mark.usefixtures("even_clock")  # clicks look at it before the button

BEFORE, POINTED, AFTER = (RgbImage(200, 60, bytes([shade] * 36_000)) for shade in (0, 1, 2))


def line(text: str, x: int, y: int) -> TextLine:
    return TextLine(
        text, Region(x, y, 6 * len(text), 13), tuple(x + 6 * i for i in range(len(text)))
    )


SCREEN = ScreenText(
    (line("Open", 10, 0), line("Open with", 10, 20), line("Copy", 10, 40), line("Copy", 90, 40))
)


# What a line reads after something changed so many pixels after "Bin", and whether it is clicked.
LATER = [("Binl", 1, False), ("Bin   OK", 12, False), ("Bin", 1, True), ("Bin", 12, True)]


class FakeVm:
    """A machine whose picture changes with the pointer, then with the button."""

    def __init__(self, screen: AnyScreen = SCREEN, windows: Front | None = None) -> None:
        self.screen = screen
        self.windows = windows
        self.paths = MachinePaths(Path("none"))  # so there is no proxy
        self.did: list[str] = []
        self.at = (-1, -1)
        self.reference: RgbImage | None = None

    def status(self) -> str:
        return "running"

    def frame(self) -> RgbImage:
        return (BEFORE, POINTED, AFTER)[min(len(self.did), 2)]

    def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
        return self.screen

    def text_screen(self) -> TextScreen | None:
        return self.screen if isinstance(self.screen, TextScreen) else None

    def front(self, _frame: RgbImage) -> Front:
        if self.windows is None:
            raise WindowsUnreadError("not Windows")
        return self.windows

    def move_to(self, place: tuple[int, int], _sleep: object) -> float:
        self.at = place
        self.did.append(f"to {place[0]},{place[1]}")
        return 0.1

    def pointer_place(self) -> tuple[int, int] | None:
        return self.at

    def pointer_places(self) -> list[tuple[int, int]]:
        return [self.at] if self.at else []

    def press_button(
        self, button: str, *, double: bool, sleep: Callable[[float], None], at: object
    ) -> None:
        sleep(0)
        assert at == self.at
        self.did.append(f"{button} {double}")

    def roll(self, notches: int, _sleep: object) -> None:
        self.did.append(f"wheel {notches}")

    @contextmanager
    def holding(self, keys: tuple[str, ...], _sleep: object) -> Iterator[None]:
        self.did += [f"+{key}" for key in keys]
        yield
        self.did += [f"-{key}" for key in keys]

    def drag_to(
        self, place: tuple[int, int], button: str, _sleep: object, _held: object, at: object
    ) -> None:
        assert at == self.at
        self.did.append(f"{button} down to {place[0]},{place[1]}")

    def type_text(self, text: str, _sleep: object) -> None:
        self.did.append(text)

    def press(self, combo: str, _sleep: object, _seconds: float = 0.0) -> None:
        self.did.append(combo)

    def wait(self, _spec: WaitSpec, reference: RgbImage | None, _sleep: object) -> WaitResult:
        self.reference = reference
        return WaitResult(AFTER, None, None, 1.0)


def place(
    pattern: str, screen: AnyScreen = SCREEN, windows: Front | None = None
) -> tuple[int, int]:
    vm = FakeVm(screen, windows)
    aim(cast("Vm", vm), Click(pattern), BEFORE, lambda _seconds: None)
    return vm.at


def test_a_text_is_clicked_in_its_lowest_row() -> None:
    assert place("with") == (10 + 6 * 5 + 12, 32)


def test_a_line_of_its_own_wins_over_a_part_of_another() -> None:
    assert place("Open") == (22, 12)


@pytest.mark.parametrize(
    ("pattern", "words"),
    [
        ("Paste", "'Paste' is not on the screen"),
        ("Copy", "2 times: 22,52 'Copy', 102,52 'Copy'"),
        ("Open\nOpen", "across lines"),
        ("^", "is not on the screen$"),
        ("e", "2 times"),
    ],
)
def test_no_place_or_several_are_refused(pattern: str, words: str) -> None:
    with pytest.raises(NotClickedError, match=words):
        place(pattern)


def test_of_several_places_the_one_in_the_active_window_is_meant() -> None:
    def in_front(*regions: Region) -> Front:
        return Front(None, None, tuple(Layer(region, None, active=True) for region in regions))

    right, both = Region(80, 0, 100, 100), Region(0, 0, 200, 100)
    assert place("Copy", windows=in_front(right)) == (102, 52)
    assert place("Open with", windows=in_front(right))[0] < 80  # the only one, wherever it is
    for windows in (in_front(both), in_front(), None):
        with pytest.raises(NotClickedError, match="2 times: 22,52 'Copy', 102,52 'Copy'"):
            place("Copy", windows=windows)


def test_a_refusal_lists_the_places_outside_the_active_window_too() -> None:
    three = ScreenText((*SCREEN.lines, line("Copy", 90, 60)))
    right = Region(80, 0, 100, 100)
    with pytest.raises(NotClickedError, match="3 times: 22,52 'Copy'"):
        place("Copy", three, Front(None, None, (Layer(right, None, active=True),)))


def test_the_window_that_counts_is_the_one_at_the_very_pixel_clicked() -> None:
    """Another window hides all but the lowest row of the right "Copy"."""
    over, active = Region(80, 0, 100, 52), Region(80, 0, 100, 100)
    layers = Layer(over, None, active=False), Layer(active, None, active=True)
    assert place("Copy", windows=Front(None, None, layers)) == (102, 52)


def test_another_window_that_comes_up_on_the_way_is_clicked_instead() -> None:
    """The two "Copy" look the same as before: only the active window is another one."""

    class Switching(FakeVm):
        def move_to(self, place: tuple[int, int], sleep: object) -> float:
            rested = super().move_to(place, sleep)
            self.windows = then
            return rested

    left, right = (
        Front(None, None, (Layer(Region(x, 0, 80, 100), None, active=True),)) for x in (0, 80)
    )
    then: Front | None = right
    vm = Switching(windows=left)
    aim(cast("Vm", vm), Click("Copy"), BEFORE, lambda _seconds: None)
    assert vm.did == ["to 22,52", "to 102,52"]
    then = None  # it cannot be told any more
    with pytest.raises(NotClickedError, match="2 times"):
        aim(cast("Vm", Switching(windows=left)), Click("Copy"), BEFORE, lambda _seconds: None)


def test_a_text_twice_in_a_line_is_in_two_places() -> None:
    with pytest.raises(NotClickedError, match="2 times: 16,12 'OK OK', 34,12 'OK OK'"):
        place("OK", ScreenText((line("OK OK", 10, 0),)))


def test_a_pattern_may_name_a_whole_line() -> None:
    assert place("^Open$") == (22, 12)


def test_a_slow_pattern_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its first match comes at once, and then it would search for years."""
    monkeypatch.setattr("wintage.matching.MATCH_LIMIT_S", 0.3)
    screen = ScreenText((line("OK", 10, 0), line("a" * 40 + "!", 10, 20)))
    with pytest.raises(NotClickedError, match="takes too long"):
        place("OK|(a+)+$", screen)


class ChangingVm(FakeVm):
    """Shows another screen each time the pointer has come somewhere."""

    def __init__(self, *screens: AnyScreen) -> None:
        super().__init__(screens[0])
        self.screens = screens

    def frame(self) -> RgbImage:
        shade = min(len(self.did), len(self.screens) - 1)
        return RgbImage(200, 60, bytes([shade] * 36_000))

    def read_screen(self, frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
        return self.screens[frame.pixels[0]]


HERE, THERE, GONE = (
    ScreenText((found,)) for found in (line("OK", 10, 0), line("OK", 50, 20), line("Delete", 10, 0))
)


@pytest.mark.parametrize(
    ("screens", "did", "message"),
    [
        ((HERE, GONE), ["to 16,12"], "'OK' is not on the screen"),
        ((HERE, THERE), ["to 16,12", "to 56,32", "left False", "x"], ""),
        ((HERE, THERE) * 5, ["to 16,12", "to 56,32"] * 4, "does not stay"),
    ],
)
def test_a_text_that_left_while_the_pointer_was_on_its_way_is_not_clicked(
    screens: tuple[AnyScreen, ...], did: list[str], message: str
) -> None:
    vm = ChangingVm(*screens)
    outcome = perform(cast("Vm", vm), Step("x", click=Click("OK")), lambda _seconds: None)
    assert vm.did == did
    assert message in outcome.message
    assert outcome.message.startswith("NOT CLICKED") == bool(message)


def test_a_click_that_went_down_is_not_told_as_if_nothing_was_clicked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One would click again, and a draft would leave it out."""
    vm = FakeVm()
    error = PressedError("the button went down, but the guest is busy")
    monkeypatch.setattr(vm, "press_button", Mock(side_effect=error))
    step = Step("x", click=Click(at=(5, 6)))
    outcome = perform(cast("Vm", vm), step, lambda _seconds: None)
    assert not outcome.ok
    assert outcome.message == f"CLICK IN DOUBT: {error}"


def painted(*places: tuple[int, int]) -> RgbImage:
    pixels = bytearray(36_000)
    for x, y in places:
        pixels[(y * 200 + x) * 3] = 255
    return RgbImage(200, 60, bytes(pixels))


@pytest.mark.parametrize("goes", [True, False])
def test_a_tip_over_the_text_is_waited_out(goes: bool) -> None:  # noqa: FBT001
    """As with the Start button: the tip lies over its name, and then the pointer over a letter."""
    row = HERE.lines[0].region.height - 1
    free, tip, pointer = painted(), painted((12, 2)), painted((16, row))
    waits: list[float] = []

    class Tip(FakeVm):
        def frame(self) -> RgbImage:
            if not self.did:
                return free
            return pointer if goes and waits.count(TIP_S) >= 3 else tip

        def read_screen(self, frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            return HERE if frame == free else GONE

    vm = Tip()
    outcome = perform(cast("Vm", vm), Step("x", click=Click("OK")), waits.append)
    assert vm.did == (["to 16,12", "left False", "x"] if goes else ["to 16,12"])
    assert outcome.message.startswith("NOT CLICKED") != goes


def on_page(text: str, y: int, *, moved: bool = False) -> ScreenText:
    return ScreenText((replace(line(text, 10, y), on_page=True, moved=moved),))


def test_a_text_that_a_page_no_longer_tells_is_not_clicked_for_its_picture() -> None:
    told = iter([on_page("OK", 0)])

    class Page(FakeVm):
        def frame(self) -> RgbImage:
            return BEFORE

        def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            return next(told, ScreenText(()))

    vm = Page()
    outcome = perform(cast("Vm", vm), Step(click=Click("OK")), lambda _seconds: None)
    assert outcome.message.startswith("NOT CLICKED: 'OK' is not on the screen")
    assert vm.did == ["to 16,12"]


def test_a_tip_over_the_text_does_not_send_the_click_to_another_place_of_it() -> None:
    other = line("Press OK now", 10, 40)
    vm = ChangingVm(ScreenText((line("OK", 10, 0), other)), ScreenText((other,)))
    outcome = perform(cast("Vm", vm), Step(click=Click("OK")), lambda _seconds: None)
    assert outcome.message.startswith("NOT CLICKED: 'OK' is no longer where it was")
    assert vm.did == ["to 16,12"]


def test_only_what_is_drawn_already_after_a_text_is_let_change() -> None:
    region = HERE.lines[0].region
    end = region.x + region.width
    assert _after(painted(), region) == replace(region, x=end, width=32)
    assert _after(painted((end + 21, 4)), region).width == 21
    assert _after(painted((end + 3, 4)), region).width == 16


def test_a_text_that_came_up_twice_is_told_at_once() -> None:
    twice = ScreenText((line("OK", 50, 20), line("OK", 50, 40)))
    vm = ChangingVm(HERE, twice)
    waits: list[float] = []
    outcome = perform(cast("Vm", vm), Step(click=Click("OK")), waits.append)
    assert "2 times" in outcome.message
    assert TIP_S not in waits


@pytest.mark.parametrize(
    ("screens", "did"),
    [
        ((on_page("OK", 0),) * 3, ["to 16,12", "left False"]),
        # scrolled before the first look, and told only after it
        ((on_page("OK", 0), *[on_page("OK", 20)] * 2), ["to 16,12", "to 16,32", "left False"]),
        (  # a long page: it has said that it moves, but not yet where to
            (*[on_page("OK", 0, moved=True)] * 3, *[on_page("OK", 20)] * 2),
            ["to 16,12", "to 16,32", "left False"],
        ),
        ((on_page("O.", 0), *[on_page("OK", 0)] * 2), ["to 16,12", "left False"]),
    ],
)
def test_a_text_of_a_page_is_clicked_once_it_was_told_twice(
    screens: tuple[AnyScreen, ...], did: list[str]
) -> None:
    """The picture of the place says nothing: the page tells later than it draws."""

    class Page(FakeVm):
        reads = -1

        def frame(self) -> RgbImage:
            return BEFORE

        def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            self.reads += 1
            return screens[self.reads]

    vm, slept = Page(), list[float]()
    step = Step(click=Click("O."), wait=WaitSpec(change=True))
    assert perform(cast("Vm", vm), step, slept.append).ok
    assert vm.did == did
    assert PAGE_LAG_S in slept


def test_a_page_drawn_anew_is_given_time_to_tell_its_places() -> None:
    """The third look comes at once after the second, and hears the same old place."""

    class Page(FakeVm):
        reads = -1

        def frame(self) -> RgbImage:
            return BEFORE if self.reads < 1 else POINTED

        def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            self.reads += 1
            return on_page("OK", 0 if self.reads < 3 else 20)

    vm, slept = Page(), list[float]()
    aim(cast("Vm", vm), Click("OK"), BEFORE, slept.append)
    assert vm.did == ["to 16,12", "to 16,32"]
    assert slept.count(PAGE_LAG_S) == 3


def test_a_failure_that_a_page_tells_after_the_click_is_a_new_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[int, PageView | None]] = []

    class Page(FakeVm):
        def read_screen(self, _frame: RgbImage, page: PageView | None = None) -> AnyScreen:
            asked.append((len(self.did), page))
            return self.screen

    vm, seen = Page(HERE), PageView(codepage="cp1251")
    told: list[int] = []

    def look(_vm: object, _frame: RgbImage) -> PageView:
        told.append(len(vm.did))
        return seen

    monkeypatch.setattr(acting, "look_at_page", look)
    perform(cast("Vm", vm), Step(click=Click("OK"), wait=WaitSpec(text="x", fail_text="Error")))
    assert told == [1]  # the pointer has moved, and nothing was clicked
    assert (2, seen) in asked


def test_a_text_that_left_while_the_screen_was_read_is_not_clicked() -> None:
    """It lit up under the pointer, and was replaced before the eyes were off the first picture."""

    class SlowVm(ChangingVm):
        reads = 0

        def frame(self) -> RgbImage:
            shade = min(len(self.did) + max(0, self.reads - 1), 2)
            return RgbImage(200, 60, bytes([shade] * 36_000))

        def read_screen(self, frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            self.reads += 1
            return super().read_screen(frame)

    vm = SlowVm(HERE, HERE, GONE)
    outcome = perform(cast("Vm", vm), Step(click=Click("OK")), lambda _seconds: None)
    assert vm.did == ["to 16,12"]
    assert outcome.message == "NOT CLICKED: 'OK' is not on the screen"


def test_a_screen_that_got_smaller_on_the_way_is_read_again() -> None:
    class ShrinkingVm(ChangingVm):
        def frame(self) -> RgbImage:
            return RgbImage(20, 10, bytes([1] * 600)) if self.did else BEFORE

    vm = ShrinkingVm(THERE, GONE)
    outcome = perform(cast("Vm", vm), Step(click=Click("OK")), lambda _seconds: None)
    assert outcome.message == "NOT CLICKED: 'OK' is not on the screen"


def test_a_slow_pattern_for_failures_is_met_after_the_click(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """So a click that stays in the draft has been made."""
    monkeypatch.setattr("wintage.matching.MATCH_LIMIT_S", 0.3)
    vm = FakeVm(ScreenText((line("a" * 30 + "!", 10, 0),)))
    wait = WaitSpec(stable=1, fail_text="(a+)+$")
    step = Step("x", wait=wait, click=Click(at=(1, 1)))
    outcome = perform(cast("Vm", vm), step, lambda _seconds: None)
    assert outcome.message.startswith("BAD PATTERN")
    assert vm.did == ["to 1,1", "left False"]


def test_a_failure_that_went_away_before_the_click_is_a_new_one_after_it() -> None:
    error, ready = ScreenText((line("Error", 10, 0),)), ScreenText((line("Ready", 10, 0),))
    vm = ChangingVm(error, ready)
    step = Step(click=Click(at=(1, 1)), wait=WaitSpec(change=True, fail_text="Error"))
    given, _ = give_input(cast("Vm", vm), step, vm.frame(), lambda _seconds: None)
    assert given.wait is not None
    assert given.wait.old_failures == frozenset()


def test_a_screen_nobody_can_read_is_not_clicked() -> None:
    """So a draft leaves the step out: nothing after the click was typed either."""

    class Unread(FakeVm):
        def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            raise FontsMissingError("no fonts")

    vm = Unread()
    outcome = perform(cast("Vm", vm), Step("x", click=Click("OK")), lambda _seconds: None)
    assert (outcome.message, vm.did) == ("NOT CLICKED: no fonts", [])


def dos(*lines: str) -> TextScreen:
    """Return a text mode that fits the frames here, 25 cells of 8 pixels by 5 of 12."""
    return TextScreen(VideoState(3, 25, 5, 0, 0, 0), lines, ())


def test_a_text_of_a_text_mode_is_clicked() -> None:
    assert place("C:", dos("  File", "", "  C:")) == (3 * 8, 2 * 12 + 11)


def test_a_line_of_a_text_mode_that_goes_away_is_not_clicked() -> None:
    class Closing(FakeVm):
        def move_to(self, place: tuple[int, int], sleep: object) -> float:
            rested = super().move_to(place, sleep)
            self.screen = dos("C:")
            return rested

    vm = Closing(dos("Open"))
    with pytest.raises(NotClickedError, match="'Open' is not on the screen"):
        aim(cast("Vm", vm), Click("Open"), BEFORE, lambda _seconds: None)


def test_nothing_is_dragged_in_a_text_mode() -> None:
    vm = FakeVm(dos("Open", "Close"))
    with pytest.raises(NotClickedError, match="nothing can be dragged"):
        aim(cast("Vm", vm), Click("Open", drop=Drop("Close")), BEFORE, lambda _seconds: None)
    assert vm.did == []


@pytest.mark.parametrize(
    ("text", "at", "button", "double", "words"),
    [
        ("a", "1,2", None, False, "one of the two"),
        (None, None, "right", False, "needs a text or a place"),
        (None, None, None, True, "needs a text or a place"),
        (None, "1;2", None, False, "x,y in pixels"),
        (None, "-1,2", None, False, "x,y in pixels"),
        ("", None, None, False, "empty"),
        ("(", None, None, False, "bad regular expression"),
        ("x{999999999999}", None, None, False, "bad regular expression"),
        ("a", None, "", False, "no mouse button ''"),
        ("a", None, "middle", False, "no mouse button 'middle'"),
    ],
)
def test_a_click_that_makes_no_sense_is_refused(
    text: str | None, at: str | None, button: str | None, *, double: bool, words: str
) -> None:
    with pytest.raises(ValueError, match=words):
        Click.of({"click": text, "click_at": at, "button": button, "double": double})


def test_the_way_of_the_pointer_is_no_change_of_the_screen() -> None:
    """The pointer shows on the screen: a click that does nothing must not pass for one that did."""
    vm = FakeVm()
    step = Step("x", ("ret",), WaitSpec(change=True), Click(at=(5, 6), button="right", double=True))
    outcome = perform(cast("Vm", vm), step, lambda _seconds: None)
    assert vm.did == ["to 5,6", "right True", "x", "ret"]
    assert vm.reference == POINTED
    assert outcome.ok


def test_a_click_alone_is_an_input() -> None:
    vm = FakeVm()
    step = Step(click=Click("Open", button="right", double=True))
    assert step.describe() == "double right click 'Open'"
    outcome = perform(cast("Vm", vm), step, lambda _seconds: None)
    assert vm.did == ["to 22,12", "right True"]
    rest = "the screen changed and came to rest"
    assert outcome.message == f"{rest}; it differs in 0,0,200,60"


def test_no_more_than_eight_places_are_listed() -> None:
    with pytest.raises(NotClickedError, match=r"9 times: ([^,]+,[^,]+, ){7}[^,]+,[^,]+, …; "):
        place("a", ScreenText((line("a" * 9, 10, 0),)))


def test_what_cannot_be_clicked_stops_the_step() -> None:
    vm = FakeVm()
    outcome = perform(cast("Vm", vm), Step("x", click=Click("Paste")), lambda _seconds: None)
    assert (outcome.ok, vm.did) == (False, [])
    assert outcome.message == "NOT CLICKED: 'Paste' is not on the screen"
    assert outcome.frame == BEFORE  # to see what is there instead


def test_a_click_goes_through_the_journal_and_a_draft_into_a_recipe(tmp_path: Path) -> None:
    done = [
        Step(click=Click("Open{x}", button="right"), wait=WaitSpec(text="Copy")),
        Step(click=Click(at=(7, 8), double=True), wait=WaitSpec(stable=1.0)),
    ]
    entries = [
        Entry(step_fields(step), ok=True, message="done", before=None, after=None) for step in done
    ]
    message = "NOT CLICKED: 'Paste' is not on the screen"
    refused = Entry({"click": "Paste"}, ok=False, message=message, before=None, after=None)
    written = write_draft("m@r", [entries[0], refused, entries[1]], lambda _shown: Words())
    recipe = parse_recipe("r", tomllib.loads(written), tmp_path)
    assert recipe.fill({}) == done


def test_a_parameter_in_a_click_is_plain_text(tmp_path: Path) -> None:
    data = {"about": "a", "params": ["name"], "step": [{"click": "^{name}$", "stable": 1}]}
    recipe = parse_recipe("r", data, tmp_path)
    (step,) = recipe.fill({"name": "a.txt"})
    assert step.click == Click(r"^a\.txt$")
    with pytest.raises(ValueError, match="name is empty"):
        recipe.fill({"name": " "})


@pytest.mark.parametrize(
    ("drop", "end"),
    [
        (Drop("with"), "52,32"),
        (Drop(at=(150, 50)), "150,50"),
        (Drop(by=(30, -2)), "52,10"),
        (Drop(by=(0, 0)), "22,12"),
    ],
)
def test_a_drag_goes_from_one_place_to_another(drop: Drop, end: str) -> None:
    vm = FakeVm()
    outcome = perform(cast("Vm", vm), Step(click=Click("^Open$", drop=drop)), lambda _s: None)
    assert (vm.did[-2], vm.did[-1]) == ("to 22,12", f"left down to {end}")
    assert outcome.ok


@pytest.mark.parametrize(
    ("drop", "words"),
    [
        (Drop("Bin"), "'Bin' is not on the screen"),
        (Drop("Copy"), "'Copy' is on the screen 2 times"),
        (Drop(by=(-23, 0)), "-1,12 is outside the screen"),
        (Drop(at=(200, 1)), "200,1 is outside the screen"),
        (Drop(at=(1, 60)), "1,60 is outside the screen"),
    ],
)
def test_nothing_is_picked_up_that_cannot_be_put_down(drop: Drop, words: str) -> None:
    vm = FakeVm()
    outcome = perform(cast("Vm", vm), Step(click=Click("^Open$", drop=drop)), lambda _s: None)
    assert outcome.message.startswith(f"NOT CLICKED: {words}")
    assert not any("down" in each for each in vm.did)


def test_a_place_to_drop_on_that_moved_away_is_looked_for_again() -> None:
    """The pointer took a second to the start: the end may be somewhere else by then."""
    start = line("File", 10, 0)
    before = ScreenText((start, line("Bin", 10, 40)))
    after = ScreenText((start, line("Bin", 100, 40)))

    class MovingVm(FakeVm):
        def read_screen(self, frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            return before if frame == BEFORE else after

    vm = MovingVm()
    perform(cast("Vm", vm), Step(click=Click("File", drop=Drop("Bin"))), lambda _s: None)
    assert vm.did[-1] == "left down to 109,52"


@pytest.mark.parametrize(("then_reads", "far", "clicked"), LATER)
def test_a_label_that_grew_on_the_way_is_another_one(
    then_reads: str, far: int, *, clicked: bool
) -> None:
    """Only the pixels after the word change: a letter, a caret or a picture may have come."""
    word = line("Bin", 10, 40)
    grown = bytearray(BEFORE.pixels)
    for row in range(41, 50):
        first = (row * BEFORE.width + 10 + word.region.width + far) * 3
        grown[first : first + 3] = b"\xff" * 3
    then = RgbImage(BEFORE.width, BEFORE.height, bytes(grown))

    class GrowingVm(FakeVm):
        def frame(self) -> RgbImage:
            return then if self.did else BEFORE

        def read_screen(self, frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            return ScreenText((word if frame == BEFORE else line(then_reads, 10, 40),))

    vm = GrowingVm()
    if not clicked:
        with pytest.raises(NotClickedError, match="'\\^Bin\\$' is not on the screen"):
            aim(cast("Vm", vm), Click("^Bin$"), BEFORE, lambda _seconds: None)
    else:
        aim(cast("Vm", vm), Click("^Bin$"), BEFORE, lambda _seconds: None)
        assert vm.did == ["to 19,52"]


def test_a_place_to_drop_on_that_never_rests_is_said_so() -> None:
    class RestlessVm(FakeVm):
        looks = 0

        def frame(self) -> RgbImage:
            """Change under the lower line only."""
            self.looks += 1
            top, bottom = 200 * 20 * 3, 200 * 40 * 3
            return RgbImage(200, 60, bytes(top) + bytes([self.looks % 250]) * bottom)

    vm = RestlessVm()
    step = Step(click=Click("^Open$", drop=Drop("with")))
    outcome = perform(cast("Vm", vm), step, lambda _s: None)
    assert outcome.message == "NOT CLICKED: 'with' does not stay in one place"
    assert not any("down" in each for each in vm.did)


@pytest.mark.parametrize(
    ("text", "at", "drop"),
    [
        (None, None, None),
        ("Bin", None, Drop("Bin")),
        (None, "3, 4", Drop(at=(3, 4))),
        (None, "+30,-4", Drop(by=(30, -4))),
    ],
)
def test_where_to_drop_is_read_as_it_is_written(
    text: str | None, at: str | None, drop: Drop | None
) -> None:
    assert Drop.of(text, at) == drop


@pytest.mark.parametrize(
    ("text", "at", "words"),
    [
        ("Bin", "1,2", "one of the two"),
        ("", None, "drop on what"),
        ("(", None, "bad regular expression"),
        (None, "+3,4", "from the start"),
        (None, "there", "from the start"),
    ],
)
def test_a_drop_that_makes_no_sense_is_refused(
    text: str | None, at: str | None, words: str
) -> None:
    with pytest.raises(ValueError, match=words):
        Drop.of(text, at)


def test_a_drop_has_one_place() -> None:
    with pytest.raises(ValueError, match="one of them"):
        Drop("Bin", by=(5, 5))
    with pytest.raises(ValueError, match="one of them"):
        Drop()


def test_the_window_in_front_changes_and_so_does_the_place_to_drop_on() -> None:
    """The same words are in two windows, and look the same all the time."""
    left, right = (
        Front(None, None, (Layer(Region(x, 0, 80, 100), None, active=True),)) for x in (0, 80)
    )
    steady = ScreenText((line("File", 10, 0), line("Bin", 10, 40), line("Bin", 90, 40)))

    class Switching(FakeVm):
        def frame(self) -> RgbImage:
            return BEFORE

        def front(self, _frame: RgbImage) -> Front:
            return right if self.did else left

    vm = Switching(steady)
    step = Step(click=Click("File", drop=Drop("Bin")), wait=WaitSpec(stable=1))
    perform(cast("Vm", vm), step, lambda _s: None)
    assert vm.did[-1] == "left down to 99,52"


def test_a_place_to_drop_on_in_a_web_page_is_asked_for_twice() -> None:
    """The page was scrolled just before: the first answer is still the old one."""

    class Scrolled(FakeVm):
        asked = 0

        def frame(self) -> RgbImage:
            return BEFORE

        def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
            self.asked += 1
            y = 40 if self.asked == 1 else 20
            return ScreenText((replace(line("Bin", 10, y), on_page=True),))

    vm, slept = Scrolled(), list[float]()
    step = Step(click=Click(at=(1, 1), drop=Drop("Bin")), wait=WaitSpec(stable=1))
    perform(cast("Vm", vm), step, slept.append)
    assert vm.did[-1] == "left down to 19,32"
    assert PAGE_LAG_S in slept


def test_a_drag_wants_a_start_and_one_press() -> None:
    with pytest.raises(ValueError, match="needs a text or a place"):
        Click.of({"drop": "Bin"})
    with pytest.raises(ValueError, match="drags nothing"):
        Click("File", double=True, drop=Drop("Bin"))


@pytest.mark.parametrize(
    ("drop", "fields", "words"),
    [
        (Drop("Bin"), {"drop": "Bin"}, "right drag 'File' to 'Bin'"),
        (Drop(at=(3, 4)), {"drop_at": "3,4"}, "right drag 'File' to 3,4"),
        (Drop(by=(30, -4)), {"drop_at": "+30,-4"}, "right drag 'File' by +30,-4"),
    ],
)
def test_a_drag_is_written_down_so_that_a_recipe_repeats_it(
    drop: Drop, fields: dict[str, str], words: str
) -> None:
    step = Step(click=Click("File", button="right", drop=drop))
    assert step.describe() == words
    entry = Entry(step_fields(step), ok=True, message="", before=None, after=None)
    written = tomllib.loads(write_draft("m@r", [entry], lambda _shown: Words()))["step"][0]
    assert written == {**written, "click": "File", "button": "right", **fields}


def test_a_recipe_drags_with_its_parameters() -> None:
    step = {"click": "{name}", "drop": "^{name} here$", "stable": 1}
    recipe = parse_recipe("r", {"about": "a", "params": ["name"], "step": [step]}, Path())
    assert recipe.fill({"name": "a.b"})[0].click == Click(r"a\.b", drop=Drop(r"^a\.b here$"))


def test_keys_are_held_only_while_the_button_is_down() -> None:
    vm = FakeVm()
    click = Click.of({"click_at": "3,4", "hold": "ctrl-shift", "button": "right"})
    assert click is not None
    assert click.describe() == "ctrl shift right click 3,4"
    slept: list[float] = []
    perform(cast("Vm", vm), Step("x", click=click, wheel=-2), slept.append)
    assert CLICKED_S in slept  # else a browser does not notice the wheel
    pressed = ["+ctrl", "+shift", "right False", "-ctrl", "-shift"]
    assert [each for each in vm.did if each != "to 3,4"] == [*pressed, "wheel -2", "x"]


@pytest.mark.parametrize("changed", [None, 0, 40])
@pytest.mark.parametrize("drop", [None, Drop("Copy$")])
def test_what_changes_while_a_key_is_being_held_is_not_clicked(
    changed: int | None, drop: Drop | None
) -> None:
    """The guest takes its time to notice the key, and another button may have come there."""

    class HoldingVm(FakeVm):
        def frame(self) -> RgbImage:
            shades = bytearray(36_000)
            if changed is not None and "+ctrl" in self.did:
                shades[changed * 600 : (changed + 13) * 600] = b"\1" * 7_800
            return RgbImage(200, 60, bytes(shades))

    vm = HoldingVm(ScreenText((line("Open", 10, 0), line("Copy", 10, 40))))
    click = Click("Open", drop=drop, hold=("ctrl",))
    outcome = perform(cast("Vm", vm), Step(click=click), lambda _s: None)
    if changed is None or (changed == 40 and drop is None):  # another line does not matter
        assert outcome.ok, outcome.message
        assert vm.did[-2] == ("left False" if drop is None else "left down to 22,52")
        return
    name = "Copy" if changed else "Open"
    assert outcome.message == f"NOT CLICKED: {name!r} changed while ctrl was being pressed"
    assert not any("left" in each for each in vm.did)


class Meanwhile(FakeVm):
    """Something happens while ctrl is being pressed."""

    def __init__(self, screen: AnyScreen = SCREEN, *shades: int, width: int = 200) -> None:
        super().__init__(screen)
        self.shades = list(shades)
        self.width = width
        self.place: tuple[int, int] | None = (22, 12)
        self.start: RgbImage | None = None
        self.then: tuple[list[int], tuple[int, int]] = ([], (22, 12))  # after a page has told

    def frame(self) -> RgbImage:
        if "+ctrl" not in self.did or "left False" in self.did:
            return BEFORE
        shade = self.shades.pop(0) if self.shades else 0
        return RgbImage(self.width, 60, bytes([shade]) * (self.width * 180))

    def pointer_place(self) -> tuple[int, int] | None:
        return self.place


def with_ctrl(vm: FakeVm, click: Click) -> str:
    step = Step(click=replace(click, hold=("ctrl",)), wait=WaitSpec(change=True))
    outcome = perform(cast("Vm", vm), step, lambda _s: None)
    assert outcome.ok == ("left False" in vm.did)
    return outcome.message


def test_a_caret_that_blinks_on_a_text_does_not_stop_a_click() -> None:
    assert "seen" in with_ctrl(Meanwhile(SCREEN, 1, 1, 0), Click("^Open$"))
    assert "'Open' changed while" in with_ctrl(Meanwhile(SCREEN, *[1] * 99), Click("^Open$"))


def test_a_change_counts_from_the_last_look_before_the_button() -> None:
    vm = Meanwhile(SCREEN, 0, 1)
    with_ctrl(vm, Click(at=(22, 12)))
    assert vm.reference is not None
    assert vm.reference.pixels[0] == 1


def test_a_place_is_not_clicked_when_the_pointer_or_the_screen_is_another() -> None:
    vm = Meanwhile()
    vm.place = (23, 12)
    assert "the pointer was moved away while ctrl" in with_ctrl(vm, Click(at=(22, 12)))
    vm.place = None  # nothing tells: the memory has not been searched
    assert "seen" in with_ctrl(vm, Click(at=(22, 12)))
    assert "changed its size" in with_ctrl(Meanwhile(width=100), Click(at=(22, 12)))


@pytest.mark.parametrize(
    ("text", "y", "moved", "clicked"),
    [
        ("Open", 0, False, True),
        ("Delete", 0, False, False),  # the name of a picture, which looks the same
        ("Open", 20, False, False),
        ("Open", 0, True, False),
    ],
)
def test_a_web_page_is_asked_again_once_a_key_is_down(
    monkeypatch: pytest.MonkeyPatch, text: str, y: int, *, moved: bool, clicked: bool
) -> None:
    class Page:
        def on(self, _screen: ScreenText) -> ScreenText:
            return ScreenText((replace(line(text, 10, y), on_page=True, moved=moved),))

    monkeypatch.setattr("wintage.clicking.look_at_page", lambda _vm, _frame: Page())
    vm = Meanwhile(ScreenText((replace(line("Open", 10, 0), on_page=True),)))
    message = with_ctrl(vm, Click("Open"))
    assert ("on the web page changed" in message) is not clicked


def test_the_page_is_asked_once_and_before_the_last_look(monkeypatch: pytest.MonkeyPatch) -> None:
    """It takes a while: what changes meanwhile is seen, and the pointer comes last."""
    vm = Meanwhile()
    asked = []

    def look(_vm: Vm, _frame: RgbImage) -> PageView:
        asked.append(vm.place)
        vm.shades, vm.place = vm.then
        return PageView()

    monkeypatch.setattr("wintage.clicking.look_at_page", look)
    monkeypatch.setattr("wintage.acting.look_at_page", look)
    step = Step(
        click=Click("^Open$", hold=("ctrl",)), wait=WaitSpec(change=True, fail_text="Error")
    )
    messages, times = [], []
    for then in (([], (22, 12)), ([1] * 99, (22, 12)), ([], (23, 12))):
        vm.then, vm.place = then, (22, 12)
        vm.did.clear()
        messages.append(perform(cast("Vm", vm), step, lambda _s: None).message)
        times.append(len(asked))
    assert times == [1, 1 + 13, 1 + 13 + 1]  # again only when the picture is another
    assert "seen" in messages[0]
    assert "'Open' changed while" in messages[1]
    assert "the pointer was moved away" in messages[2]


def test_the_page_is_asked_again_when_the_picture_has_to_be(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While a caret was waited for, a picture may have got another meaning."""
    names = ["Open", "Delete"]

    class Page:
        def __init__(self) -> None:
            self.name = names.pop(0)

        def on(self, _screen: ScreenText) -> ScreenText:
            return ScreenText((replace(line(self.name, 10, 0), on_page=True),))

    monkeypatch.setattr("wintage.clicking.look_at_page", lambda _vm, _frame: Page())
    vm = Meanwhile(ScreenText((replace(line("Open", 10, 0), on_page=True),)), 0, 1, 0)
    assert "on the web page changed" in with_ctrl(vm, Click("Open"))


@pytest.mark.parametrize("hold", ["alt", "ctrl-ctrl", "a", ""])
def test_only_ctrl_and_shift_are_held(hold: str) -> None:
    with pytest.raises(ValueError, match=r"hold ctrl|key combination"):
        Click.of({"click": "OK", "hold": hold})


def test_the_pointer_goes_there_and_nothing_is_pressed() -> None:
    vm = FakeVm()
    click = Click.of({"click_at": "3,4", "button": "none"})
    assert click is not None
    assert click.describe() == "point at 3,4"
    perform(cast("Vm", vm), Step(click=click), lambda _: None)
    assert set(vm.did) == {"to 3,4"}
    assert step_fields(Step(click=click)) == {"click_at": "3,4", "button": "none"}


@pytest.mark.parametrize("more", [{"double": True}, {"drop": "x"}, {"hold": "ctrl"}])
def test_with_no_button_there_is_nothing_to_hold(more: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="with no button"):
        Click.of({"click": "a", "button": "none", **more})


@pytest.mark.parametrize("seconds", [-1, 61, float("nan")])
def test_a_key_is_held_so_long_and_no_longer(seconds: float) -> None:
    assert Step(keys=("right",), hold_seconds=2).describe() == "right for 2 s"
    with pytest.raises(ValueError, match="0 to 60 seconds"):
        Step(keys=("right",), hold_seconds=seconds)
    with pytest.raises(ValueError, match="which keys"):
        Step("text", hold_seconds=1)


def test_the_wheel_turns_so_far_and_no_more() -> None:
    assert Step(wheel=3).acts
    assert Step(wheel=-3).describe() == "wheel -3"
    with pytest.raises(ValueError, match="whole notches, 100 at most"):
        Step(wheel=101)
    with pytest.raises(ValueError, match="whole notches"):
        Step(wheel=cast("int", 1.5))
