"""Clicks: what is refused, where a text is clicked, and what a step makes of a click."""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, cast

import pytest

from wintage.acting import Step, perform
from wintage.clicking import Click, place_of
from wintage.draft import Words, write_draft
from wintage.image import Region
from wintage.journal import Entry, step_fields
from wintage.png import RgbImage
from wintage.pointer import NotClickedError
from wintage.recipe import parse_recipe
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import WaitResult, WaitSpec

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

BEFORE, POINTED, AFTER = (RgbImage(1, 1, bytes([shade] * 3)) for shade in (0, 1, 2))


def line(text: str, x: int, y: int) -> TextLine:
    return TextLine(
        text, Region(x, y, 6 * len(text), 13), tuple(x + 6 * i for i in range(len(text)))
    )


SCREEN = ScreenText(
    (line("Open", 10, 0), line("Open with", 10, 20), line("Copy", 10, 40), line("Copy", 90, 40))
)


class FakeVm:
    """A machine whose picture changes with the pointer, then with the button."""

    def __init__(self, screen: AnyScreen = SCREEN) -> None:
        self.screen = screen
        self.did: list[str] = []
        self.reference: RgbImage | None = None

    def frame(self) -> RgbImage:
        return (BEFORE, POINTED, AFTER)[min(len(self.did), 2)]

    def read_screen(self, _frame: RgbImage) -> AnyScreen:
        return self.screen

    def move_to(self, place: tuple[int, int], _sleep: object) -> None:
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


def place(pattern: str, screen: AnyScreen = SCREEN) -> tuple[int, int]:
    return place_of(cast("Vm", FakeVm(screen)), Click(pattern), BEFORE)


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
    ],
)
def test_no_place_or_several_are_refused(pattern: str, words: str) -> None:
    with pytest.raises(NotClickedError, match=words):
        place(pattern)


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
