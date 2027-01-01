"""A click on a text that is only the label of a button beside it is told, and nothing else is."""

from __future__ import annotations

import argparse
import logging
from contextlib import contextmanager, nullcontext
from typing import TYPE_CHECKING, cast

import pytest
from guest98 import CAPTION, DISABLED, VISIBLE, Guest98

from wintage import labels
from wintage.acting import Step, perform
from wintage.cli_wait import after_input
from wintage.clicking import NO_BUTTON, Aimed, Click, Drop, _Target
from wintage.fontfiles import FontsMissingError
from wintage.image import Region
from wintage.png import RgbImage
from wintage.qemu import machine_paths
from wintage.qmp import QmpError
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.vm import Vm
from wintage.waiting import WaitResult, WaitSpec, WaitTimeoutError
from wintage.win9x import read_front

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from guest98 import Corners

    from wintage.waiting import AnyScreen

WIDTH, HEIGHT = 800, 600
GREY = RgbImage(WIDTH, HEIGHT, bytes(WIDTH * HEIGHT * 3))
WINDOW: Corners = (80, 46, 720, 526)
ICON: Corners = (277, 184, 313, 220)  # a button of 36x36 points
LABEL = (321, 190, 142, 16)
NOTIFY, OWNER_DRAWN, GROUP_BOX, AS_ICON = 0x100, 0xB, 7, 0x40
TOLD = "'Install' is only a text, no part of a button; a button stands at 295,202 beside it"


def text(words: str, x: int, y: int, width: int, height: int) -> TextLine:
    return TextLine(words, Region(x, y, width, height), tuple(range(x, x + len(words))))


class Setup(Guest98):
    """The window of a setup program; its texts are drawn, or static controls too."""

    def __init__(self, paths: Path, kind: str = "SetupClass", **rest: int) -> None:
        super().__init__(machine_paths(paths, "m"))
        style = rest.get("style", VISIBLE | CAPTION)
        self.window = self.add(kind, "Setup", WINDOW, style=style)
        self.lines = [text("Install", *LABEL)]
        self.shown = GREY
        self.cells: TextScreen | None = None
        self.read = 0
        self.unread: RgbImage | None = None  # on this one the pointer hides the text
        self.did: list[str] = []
        self.end: WaitResult | Exception = WaitResult(GREY, None, None, 1.0)
        self.on_press: Callable[[], object] = lambda: None
        self.qmp = self

    def child(self, kind: str, title: str, corners: Corners, style: int = 0) -> int:
        return self.add(kind, title, corners, parent=self.window, style=VISIBLE | style)

    def known(self) -> Setup:
        """Let wintage know where the lists are, as after the first look at a machine."""
        self.paths.fonts.parent.mkdir(parents=True, exist_ok=True)
        read_front(self, (WIDTH, HEIGHT))
        return self

    def status(self) -> str:
        return "running"

    def frame(self) -> RgbImage:
        return self.shown

    def text_screen(self) -> TextScreen | None:
        return self.cells

    def read_screen(self, frame: RgbImage, _page: object = None) -> AnyScreen:
        self.read += 1
        if frame is self.unread:
            return ScreenText(())
        return ScreenText(tuple(self.lines))

    def front(self, _frame: RgbImage | None = None) -> object:
        return read_front(self, (WIDTH, HEIGHT))

    def press_button(self, button: str, **_rest: object) -> None:
        self.did.append(button)
        self.on_press()

    def wait(self, *_args: object) -> WaitResult:
        if isinstance(self.end, Exception):
            raise self.end
        return self.end


def as_vm(guest: Setup) -> Vm:
    return cast("Vm", guest)


def clicked(guest: Setup, place: tuple[int, int] = (392, 205), *, read: bool = True) -> str:
    """Return what is told of a click at a place, with the text of the screen read or not."""
    screen = ScreenText(tuple(guest.lines)) if read else None
    aimed = Aimed(GREY, targets=(_Target(place, screen=screen),))
    missed = labels.look(as_vm(guest), Click("x"), aimed, GREY)
    return labels.tell(as_vm(guest), missed)


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    guest = Setup(tmp_path)
    guest.child("Button", "", ICON, OWNER_DRAWN)
    return guest.known()


# Value: why_new=nothing else tells a click on a label; seen with a real setup program.
@pytest.mark.parametrize("read", [True, False])
def test_the_label_of_a_button_with_a_picture_is_told(setup: Setup, read: bool) -> None:  # noqa: FBT001
    assert clicked(setup, read=read) == TOLD
    assert setup.read == (not read)  # by a place the screen is read only now


def test_a_dialog_and_a_static_text_are_told_too(tmp_path: Path) -> None:
    guest = Setup(tmp_path, "#32770")
    guest.child("Button", "&Install...", ICON, OWNER_DRAWN)  # the title is for blind people
    guest.child("Button", "Choose", (200, 150, 600, 400), GROUP_BOX)
    guest.child("Static", "Install", (321, 188, 480, 208))
    assert clicked(guest.known()) == TOLD


def test_a_button_that_shows_a_picture_for_its_title_is_told_by_it(tmp_path: Path) -> None:
    guest = Setup(tmp_path)
    guest.child("Button", "Go", ICON, AS_ICON)
    assert "a button 'Go' stands at 295,202 beside it" in clicked(guest.known())


@pytest.mark.parametrize(
    ("label", "where"), [((270, 224, 50, 16), "above"), ((270, 164, 50, 16), "below")]
)
def test_a_label_may_stand_over_or_under_its_button(
    setup: Setup, label: tuple[int, int, int, int], where: str
) -> None:
    setup.lines = [text("Install", *label)]
    assert clicked(setup, (295, label[1] + 15)).endswith(f"stands at 295,202 {where} it")


@pytest.mark.parametrize(
    ("kind", "title", "corners", "style"),
    [
        ("Button", "Cancel", ICON, 0),  # a title of its own
        ("Button", "", ICON, DISABLED),
        ("Button", "", ICON, 3),  # a checkbox
        ("Button", "", ICON, 9),  # a radio button
        ("Button", "", ICON, GROUP_BOX),
        ("Button", "", (200, 184, 313, 220), 0),  # wide: its words are on it
        ("Button", "", (257, 184, 293, 220), 0),  # too far
        ("Button", "", (277, 130, 313, 166), 0),  # askew
        ("Edit", "", ICON, 0),
        ("ToolbarWindow32", "", ICON, 0),
    ],
)
def test_other_things_beside_a_text_are_not_told(
    tmp_path: Path, kind: str, title: str, corners: Corners, style: int
) -> None:
    guest = Setup(tmp_path)
    guest.child(kind, title, corners, style)
    assert not clicked(guest.known())


def test_a_hidden_button_is_not_told(tmp_path: Path) -> None:
    guest = Setup(tmp_path)
    guest.add("Button", "", ICON, parent=guest.window, style=OWNER_DRAWN)
    assert not clicked(guest.known())


@pytest.mark.parametrize(
    ("kind", "corners", "style"),
    [
        ("Button", (321, 184, 480, 220), 0),  # the text is the title of a button
        ("Static", (321, 184, 480, 220), NOTIFY),  # a static text that takes clicks
        ("SysListView32", (270, 180, 600, 400), 0),
        ("Edit", (466, 184, 600, 220), 0),  # the label of a field: nearer than the button
        ("Edit", (473, 184, 600, 220), 0),  # about as near
        ("Button", (473, 184, 509, 220), 0),  # between two buttons
    ],
)
def test_a_text_that_belongs_to_something_else_is_not_told(
    setup: Setup, kind: str, corners: Corners, style: int
) -> None:
    setup.child(kind, "", corners, style)
    assert not clicked(setup)


@pytest.mark.parametrize(
    "other",
    [
        (200, 190, 72, 16),  # nearer to the button, on its other side
        (200, 190, 67, 16),  # about as near there
        (285, 194, 20, 16),  # on the button
    ],
)
def test_a_button_with_a_nearer_text_is_not_told(
    setup: Setup, other: tuple[int, int, int, int]
) -> None:
    setup.lines.append(text("Other", *other))
    assert not clicked(setup)


def test_a_label_of_two_lines_is_told(setup: Setup) -> None:
    setup.lines.append(text("the game", 321, 206, 80, 12))
    assert clicked(setup) == TOLD


def test_the_label_of_the_next_button_is_no_rival(tmp_path: Path) -> None:
    guest = Setup(tmp_path, "#32770")  # as in the properties of the display
    guest.child("Button", "", (440, 436, 481, 457), OWNER_DRAWN)
    guest.child("Button", "", (488, 436, 529, 457), OWNER_DRAWN | DISABLED)
    guest.child("msctls_updown32", "", (417, 436, 434, 457))
    guest.child("Button", "Save as...", (377, 389, 470, 412))
    guest.lines = [text("Install", 440, 419, 28, 13), text("Other", 488, 419, 37, 13)]
    assert "a button stands at 460,446 below it" in clicked(guest.known(), (454, 431))


@pytest.mark.parametrize("kind", ["Shell_TrayWnd", "#32768", "BaseBar", "SysTabControl32"])
def test_windows_with_texts_that_take_clicks_are_not_told(tmp_path: Path, kind: str) -> None:
    guest = Setup(tmp_path, kind)
    guest.child("Button", "", ICON)
    assert not clicked(guest.known())


def test_a_window_that_takes_no_clicks_is_not_told(tmp_path: Path) -> None:
    guest = Setup(tmp_path, style=VISIBLE | DISABLED)
    guest.child("Button", "", ICON)
    assert not clicked(guest.known())


def test_a_label_is_read_with_the_pointer_still_elsewhere(setup: Setup) -> None:
    under = RgbImage(WIDTH, HEIGHT, b"\x01" + GREY.pixels[1:])  # the pointer is over a letter
    setup.shown = under
    setup.unread = under
    missed = labels.look(
        as_vm(setup), Click(at=(392, 198)), Aimed(under, targets=(_Target((392, 198)),)), GREY
    )
    assert labels.tell(as_vm(setup), missed) == TOLD


def test_a_place_with_no_text_is_not_told(setup: Setup) -> None:
    assert not clicked(setup, (340, 212))


def test_what_the_click_changed_is_not_told(setup: Setup) -> None:
    aimed = Aimed(GREY, targets=(_Target((392, 205), screen=ScreenText(tuple(setup.lines))),))
    missed = labels.look(as_vm(setup), Click("x"), aimed, GREY)
    assert labels.tell(as_vm(setup), missed)
    setup.shown = RgbImage(WIDTH, HEIGHT, b"\xff" * (WIDTH * HEIGHT * 3))  # another page
    assert not labels.tell(as_vm(setup), missed)
    setup.shown = RgbImage(640, 480, bytes(640 * 480 * 3))
    assert not labels.tell(as_vm(setup), missed)
    setup.shown = GREY
    setup.add("#32770", "Question", (300, 150, 600, 400))  # a box over it
    assert not labels.tell(as_vm(setup), missed)


@pytest.mark.parametrize(
    "click",
    [
        Click("x", button="right"),
        Click("x", button=NO_BUTTON),
        Click("x", drop=Drop(at=(10, 10))),
    ],
)
def test_only_a_click_of_the_left_button_is_looked_at(setup: Setup, click: Click) -> None:
    aimed = Aimed(GREY, targets=(_Target((392, 205)),))
    setup.reads = 0
    assert labels.look(as_vm(setup), click, aimed, GREY) is None
    assert not setup.reads


def test_pages_and_text_modes_are_not_told(setup: Setup) -> None:
    for target in (_Target((392, 205), on_page=True), _Target((392, 205), in_cells=True)):
        assert labels.look(as_vm(setup), Click("x"), Aimed(GREY, targets=(target,)), GREY) is None
    setup.cells = TextScreen(VideoState(3, 100, 75, 0, 0, 0), ("",), ())
    assert setup.cells.state.draws(WIDTH, HEIGHT)  # Windows is still in the memory behind it
    assert not clicked(setup)


def test_where_the_windows_are_not_known_nothing_is_read(tmp_path: Path) -> None:
    guest = Setup(tmp_path)
    guest.child("Button", "", ICON)
    guest.reads = 0
    assert not clicked(guest)  # DOS, a setup, a machine never looked at
    assert not guest.reads


def test_an_ordinary_click_costs_a_few_looks_at_the_memory(setup: Setup) -> None:
    setup.child("Button", "OK", (600, 480, 700, 510))
    setup.reads = 0
    assert not clicked(setup, (650, 495))
    assert setup.reads <= 12
    assert not setup.read


@pytest.mark.parametrize("error", [QmpError("no"), OSError("full"), FontsMissingError("none")])
def test_an_error_never_spoils_the_click(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail(*_args: object) -> bytes:
        raise error

    monkeypatch.setattr(setup, "read_screen", fail)
    assert not clicked(setup, read=False)
    if not isinstance(error, FontsMissingError):
        monkeypatch.setattr(setup, "read_linear", fail)
        assert not clicked(setup)


def test_windows_in_a_circle_are_no_place(setup: Setup) -> None:
    first = setup.child("Pane", "", WINDOW)
    for _ in range(labels.DEPTH_MAX + 2):
        first = setup.add("Pane", "", WINDOW, parent=first)
    assert not clicked(setup)


@pytest.fixture
def pressed(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> Setup:
    """Let a click aim at the label at once: how it gets there is not the matter here."""
    aimed = Aimed(GREY, targets=(_Target((392, 205), screen=ScreenText(tuple(setup.lines))),))

    @contextmanager
    def ready(*_args: object) -> Iterator[Aimed]:
        yield aimed

    def press(vm: Setup, click: Click, *_args: object) -> None:
        vm.press_button(click.button)

    for module in ("acting", "vm"):
        monkeypatch.setattr(f"wintage.{module}.ready", ready)
        monkeypatch.setattr(f"wintage.{module}.press", press)
    return setup


LATE = WaitTimeoutError("nothing changed", "", GREY)


@pytest.mark.parametrize(
    ("wait", "end", "told"),
    [
        (None, WaitResult(GREY, None, None, 1.0), True),
        (WaitSpec(change=True), WaitResult(GREY, None, None, 1.0), True),  # a clock may do that
        (WaitSpec(change=True), LATE, True),
        (WaitSpec(text="Done"), LATE, True),
        (WaitSpec(text="Done"), WaitResult(GREY, None, None, 1.0), False),
        (WaitSpec(window="Done"), WaitResult(GREY, None, None, 1.0), False),
    ],
)
def test_a_step_tells_it_unless_what_was_waited_for_came(
    pressed: Setup,
    capsys: pytest.CaptureFixture[str],
    wait: WaitSpec | None,
    end: WaitResult | Exception,
    told: bool,  # noqa: FBT001
) -> None:
    pressed.end = end
    step = Step(click=Click("Install"), wait=wait)
    outcome = perform(as_vm(pressed), step, lambda _seconds: None)
    assert pressed.did == ["left"]  # once, and where it was asked for
    assert outcome.message.endswith(f"; {TOLD}") == told
    assert outcome.ok == (end is not LATE)

    missed = labels.look(
        as_vm(pressed),
        Click("Install"),
        Aimed(GREY, targets=(_Target((392, 205), screen=ScreenText(tuple(pressed.lines))),)),
        GREY,
    )
    args = argparse.Namespace(shot=None)
    done = Step(click=Click("Install"), wait=wait, missed=missed)
    with pytest.raises(WaitTimeoutError) if end is LATE and wait else nullcontext():
        assert after_input(as_vm(pressed), done, args, GREY) == 0  # the exit code stays
    assert capsys.readouterr().err == (f"wintage: {TOLD}\n" if told else "")


def test_a_test_finds_it_in_the_log(pressed: Setup, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        Vm.click(as_vm(pressed), "Install")
    assert pressed.did == ["left"]
    assert TOLD in caplog.text
