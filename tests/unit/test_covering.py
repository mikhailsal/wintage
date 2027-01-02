"""A text with the mouse pointer over it: it is found all the same, or the message says why not."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from wintage.acting import Step, perform
from wintage.clicking import Click, Drop
from wintage.covering import told_cover, uncover
from wintage.image import Region
from wintage.png import RgbImage
from wintage.pointer import BusyGuestError, NotClickedError
from wintage.qemu import MachinePaths
from wintage.qmp import QmpError
from wintage.screentext import ScreenText, TextLine

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.pagelink import PageView
    from wintage.vm import Vm
    from wintage.waiting import Screen

pytestmark = pytest.mark.usefixtures("even_clock")  # clicks look at it before the button

FRAME = RgbImage(300, 100, bytes(90_000))


def line(text: str, x: int, y: int) -> TextLine:
    starts = tuple(x + 6 * i for i in range(len(text)))
    return TextLine(text, Region(x, y, 6 * len(text), 13), starts)


class Menu:
    """A screen on which the pointer hides letters."""

    def __init__(self, at: tuple[int, int] | None, *lines: TextLine) -> None:
        self.at = at
        self.also: list[tuple[int, int]] = []  # places that are named before the right one
        self.lines = lines
        self.paths = MachinePaths(Path("none"))
        self.did: list[str] = []
        self.tried = 0
        self.stuck: NotClickedError | None = None

    def status(self) -> str:
        return "running"

    def frame(self) -> RgbImage:
        return FRAME

    def pointer_place(self) -> tuple[int, int] | None:
        return next(iter(self.pointer_places()), None)

    def pointer_places(self) -> list[tuple[int, int]]:
        return [*self.also, self.at] if self.at else []

    def move_to(self, place: tuple[int, int], _sleep: object) -> float:
        self.tried += 1
        if self.stuck:
            raise self.stuck
        self.at = place
        self.did.append(f"to {place[0]},{place[1]}")
        return 0.1

    def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> ScreenText:
        return ScreenText(tuple(self._seen()))

    def _seen(self) -> Iterator[TextLine]:
        for each in self.lines:
            area, text = each.region, each.text
            if self.at and area.y - 21 < self.at[1] < area.y + area.height:  # an arrow hangs down
                hidden = {i for i, x in enumerate(each.starts) if 0 <= x - self.at[0] + 5 < 12}
                text = "".join("�" if i in hidden else char for i, char in enumerate(text))
            if set(text) != {"�"}:
                yield TextLine(text, area, each.starts)

    def press_button(self, button: str, **_how: object) -> None:
        self.did.append(button)

    def drag_to(self, place: tuple[int, int], *_how: object) -> None:
        self.did.append(f"dropped at {place[0]},{place[1]}")

    def text_screen(self) -> None:
        return None

    @contextlib.contextmanager
    def holding(self, *_how: object) -> Iterator[None]:
        yield

    def wait(self, *_how: object) -> None:
        raise QmpError("not asked for here")


def click(menu: Menu, what: Click) -> str:
    try:
        return perform(cast("Vm", menu), Step(click=what), lambda _seconds: None).message
    except QmpError:  # clicked: the wait after it is no matter of these tests
        return "clicked"


RUN = line("Run...", 20, 40)


@pytest.mark.parametrize(
    ("at", "lines", "way"),
    [
        ((29, 52), (RUN,), 72),  # as a click on the same item has left it
        ((25, 45), (line("OK", 20, 40),), 65),  # nothing of it can be read
        ((280, 45), (line("Go on", 262, 40),), 230),  # no room on the right
    ],
)
def test_a_text_under_the_pointer_is_clicked(
    at: tuple[int, int], lines: tuple[TextLine, ...], way: int
) -> None:
    menu = Menu(at, *lines)
    wanted = lines[0].text.rstrip(".")
    assert click(menu, Click(wanted)) == "clicked"
    assert menu.did[0] == f"to {way},{at[1]}"  # beside it, in the same item of the menu
    assert menu.did[-1] == "left"
    assert len(menu.did) == 3


def test_two_lines_under_the_pointer_are_both_uncovered() -> None:
    menu = Menu((29, 52), RUN, line("Shut down the computer...", 20, 58))
    assert click(menu, Click("Shut down")) == "clicked"
    assert menu.did[0] == "to 186,52"


def test_a_covered_text_is_not_taken_for_another_one_that_can_be_read() -> None:
    menu = Menu((29, 52), line("Open", 20, 40), line("Open with", 120, 10))
    assert click(menu, Click("Open")) == "clicked"
    assert menu.did == ["to 69,52", "to 32,52", "left"]


def test_a_text_is_covered_if_one_of_several_places_says_so() -> None:
    """Scratch memory may name another place first, and just as many times."""
    menu = Menu((29, 52), line("Open", 20, 40), line("Open with", 120, 10))
    menu.also = [(2, 0), (5000, 9)]
    assert click(menu, Click("Open")) == "clicked"
    assert menu.did[0] == "to 69,52"
    assert menu.did[-2:] == ["to 32,52", "left"]


def test_the_pointer_is_not_put_on_the_very_text_that_is_to_be_clicked() -> None:
    """The next tab of a sheet, after a click on the one before."""
    menu = Menu((112, 52), line("Look", 100, 40), line("Sound", 140, 40))
    assert click(menu, Click("^Sound$")) == "clicked"
    assert menu.did == ["to 68,52", "to 155,52", "left"]


def test_a_text_that_was_found_is_clicked_though_the_pointer_has_nowhere_to_go() -> None:
    menu = Menu((29, 52), line("x" * 50, 0, 40), line("OK", 200, 80))
    assert click(menu, Click("OK")) == "clicked"
    assert menu.did == ["to 206,92", "left"]


def test_a_letter_unread_elsewhere_in_the_line_does_not_move_the_pointer() -> None:
    menu = Menu((29, 30), line("Run it now, not l�ter", 20, 40), line("OK", 200, 80))
    menu.at = (200, 52)
    assert click(menu, Click("OK")) == "clicked"
    assert menu.did == ["to 206,92", "left"]


def test_a_drag_finds_a_covered_place_to_drop_on() -> None:
    menu = Menu((29, 52), RUN, line("File", 20, 10))
    assert click(menu, Click("File", drop=Drop("Run"))) == "clicked"
    assert menu.did[-1] == "dropped at 29,52"


def test_a_text_that_is_not_there_is_refused_after_one_more_look() -> None:
    menu = Menu((29, 52), RUN)
    assert click(menu, Click("Help")).startswith("NOT CLICKED: 'Help' is not on the screen")
    assert menu.did == ["to 72,52"]


@pytest.mark.parametrize("at", [None, (-1, 5), (300, 5), (5, 100)])
def test_a_pointer_nobody_knows_is_left_alone(at: tuple[int, int] | None) -> None:
    menu = Menu(at, RUN)
    assert click(menu, Click("Help")).startswith("NOT CLICKED: 'Help'")
    assert menu.did == []


def test_a_pointer_that_cannot_be_moved_does_not_hide_the_reason() -> None:
    menu = Menu((29, 52), RUN)
    menu.stuck = NotClickedError("the pointer does not come there")
    assert click(menu, Click("Run")).startswith("NOT CLICKED: 'Run' is not on the screen")


def test_a_guest_too_busy_to_move_the_pointer_aside_is_told_at_once() -> None:
    """The text is there: "is not on the screen" would be wrong, and a second try 10 s more."""
    menu = Menu((29, 52), RUN)
    menu.stuck = BusyGuestError("the guest has not read all of its mouse")
    assert click(menu, Click("Run")).startswith("NOT CLICKED: the guest has not read all of its")
    assert menu.tried == 1


def test_on_a_tiny_screen_there_is_no_place_beside_a_text() -> None:
    menu = Menu((29, 52), line("x" * 60, 0, 40))
    frame, screen = menu.frame(), menu.read_screen(FRAME)
    assert uncover(cast("Vm", menu), frame, screen, lambda _seconds: None) is None


@pytest.mark.parametrize(
    ("at", "told"),
    [
        ((29, 52), "; the mouse pointer lies over 'R��...': move it away"),
        ((200, 10), ""),
        (None, ""),
    ],
)
def test_a_wait_tells_of_a_pointer_over_a_text(at: tuple[int, int] | None, told: str) -> None:
    menu = Menu((29, 52), RUN)
    screen = menu.read_screen(FRAME)
    menu.at = at
    assert told_cover(cast("Screen", menu), screen) == told


def test_a_machine_that_has_gone_does_not_hide_the_timeout() -> None:
    class Gone(Menu):
        def pointer_places(self) -> list[tuple[int, int]]:
            raise QmpError("gone")

    gone = Gone((29, 52), RUN)
    assert told_cover(cast("Screen", gone), gone.read_screen(FRAME)) == ""
