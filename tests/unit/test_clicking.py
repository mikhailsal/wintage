"""Clicks: what is refused, where a text is clicked, and what a step makes of a click."""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from wintage import acting
from wintage.acting import Step, give_input, perform
from wintage.clicking import PAGE_LAG_S, Click, aim
from wintage.draft import Words, write_draft
from wintage.fontfiles import FontsMissingError
from wintage.front import Front, Layer
from wintage.image import Region
from wintage.journal import Entry, step_fields
from wintage.pagelink import PageView
from wintage.png import RgbImage
from wintage.pointer import NotClickedError
from wintage.qemu import MachinePaths
from wintage.recipe import parse_recipe
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import WaitResult, WaitSpec
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

BEFORE, POINTED, AFTER = (RgbImage(200, 60, bytes([shade] * 36_000)) for shade in (0, 1, 2))


def line(text: str, x: int, y: int) -> TextLine:
    return TextLine(
        text, Region(x, y, 6 * len(text), 13), tuple(x + 6 * i for i in range(len(text)))
    )


SCREEN = ScreenText(
    (line("Open", 10, 0), line("Open with", 10, 20), line("Copy", 10, 40), line("Copy", 90, 40))
)


class FakeVm:
    """A machine whose picture changes with the pointer, then with the button."""

    def __init__(self, screen: AnyScreen = SCREEN, windows: Front | None = None) -> None:
        self.screen = screen
        self.windows = windows
        self.paths = MachinePaths(Path("none"))  # so there is no proxy
        self.did: list[str] = []
        self.at = (-1, -1)
        self.reference: RgbImage | None = None

    def frame(self) -> RgbImage:
        return (BEFORE, POINTED, AFTER)[min(len(self.did), 2)]

    def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> AnyScreen:
        return self.screen

    def front(self, _frame: RgbImage) -> Front:
        if self.windows is None:
            raise WindowsUnreadError("not Windows")
        return self.windows

    def move_to(self, place: tuple[int, int], _sleep: object) -> None:
        self.at = place
        self.did.append(f"to {place[0]},{place[1]}")

    def press_button(self, button: str, *, double: bool, sleep: Callable[[float], None]) -> None:
        sleep(0)
        self.did.append(f"{button} {double}")

    def type_text(self, text: str, _sleep: object) -> None:
        self.did.append(text)

    def press(self, combo: str, _sleep: object) -> None:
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
        def move_to(self, place: tuple[int, int], sleep: object) -> None:
            super().move_to(place, sleep)
            self.windows = then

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


def on_page(text: str, y: int, *, moved: bool = False) -> ScreenText:
    return ScreenText((replace(line(text, 10, y), on_page=True, moved=moved),))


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


def test_a_text_mode_has_nothing_to_click_at() -> None:
    with pytest.raises(NotClickedError, match="text mode"):
        place("C:", TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("C:",), ()))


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
        Click.of(text, at, button, double=double)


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
    assert outcome.message == "the screen changed and came to rest"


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
