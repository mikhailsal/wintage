"""A click on a text that is only the label of a button beside it is told, and nothing else is."""

from __future__ import annotations

import argparse
import logging
import struct
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, NoReturn, cast

import pytest
from guest98 import CAPTION, DESKTOP, DISABLED, HEAP, VISIBLE, Drawn, Guest98

from wintage import labels
from wintage.acting import Step, perform
from wintage.cli import _run
from wintage.cli_wait import after_input
from wintage.clicking import NO_BUTTON, Aimed, Click, Drop, _Target
from wintage.covering import RIGHT
from wintage.fontfiles import FontsMissingError
from wintage.image import Region
from wintage.pagelink import PageView
from wintage.png import RgbImage
from wintage.qemu import machine_paths
from wintage.qmp import QmpClosedError, QmpError
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.vm import Vm
from wintage.waiting import (
    FailureSeenError,
    UnwatchedError,
    WaitResult,
    WaitSpec,
    WaitTimeoutError,
)
from wintage.win9x import read_front
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from guest98 import Corners

    from wintage.waiting import AnyScreen

WIDTH, HEIGHT = 800, 600
GREY = RgbImage(
    WIDTH, HEIGHT, bytes([0, 0, 0, 9, 9, 9]) * (WIDTH * HEIGHT // 2)
)  # no part is blank
BLANK = RgbImage(WIDTH, HEIGHT, bytes(WIDTH * HEIGHT * 3))
WINDOW: Corners = (80, 46, 720, 526)
ICON: Corners = (277, 184, 313, 220)  # a button of 36x36 points
LABEL = (321, 190, 142, 16)
NOTIFY, OWNER_DRAWN, GROUP_BOX, AS_ICON = 0x100, 0xB, 7, 0x40
TOLD = "'Install' is only a text, no part of a button; a button stands at 295,202 beside it"


def text(words: str, x: int, y: int, width: int, height: int) -> TextLine:
    return TextLine(words, Region(x, y, width, height), tuple(range(x, x + len(words))))


class Setup(Guest98):
    """The window of a setup program; its texts are drawn, or static controls too."""

    def __init__(
        self,
        paths: Path,
        kind: str = "SetupClass",
        style: int = VISIBLE | CAPTION,
        corners: Corners = WINDOW,
        client: Corners | None = None,
    ) -> None:
        super().__init__(machine_paths(paths, "m"))
        self.window = self.add(kind, "Setup", corners, style=style, client=client or corners)
        self.lines = [text("Install", *LABEL)]
        self.shown = GREY
        self.cells: TextScreen | None = None
        self.read = 0
        self.unread: RgbImage | None = None  # on this one the pointer hides the text
        self.did: list[str] = []
        self.end: WaitResult | Exception = WaitResult(GREY, None, None, 1.0)
        self.on_press: Callable[[], object] = lambda: None
        self.state = "running"
        self.unanswered = False
        self.given: list[object] = []  # what was given to the reader as the word of the proxy
        self.qmp = self

    def child(self, kind: str, title: str, corners: Corners, style: int = 0) -> int:
        return self.add(kind, title, corners, parent=self.window, style=VISIBLE | style)

    def known(self) -> Setup:
        """Let wintage know where the lists are, as after the first look at a machine."""
        self.paths.fonts.parent.mkdir(parents=True, exist_ok=True)
        read_front(self, (WIDTH, HEIGHT))
        return self

    def status(self) -> str:
        return self.state

    def execute(self, command: str) -> None:
        self.did.append(command)

    def frame(self) -> RgbImage:
        return self.shown

    def text_screen(self) -> TextScreen | None:
        return self.cells

    def read_screen(self, frame: RgbImage, page: object = None) -> AnyScreen:
        self.read += 1
        self.given.append(page)
        self.did.append("read")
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


def test_a_button_with_dots_for_a_title_is_told(tmp_path: Path) -> None:
    guest = Setup(tmp_path)
    guest.child("Button", "...", ICON)
    assert "a button '...' stands at 295,202 beside it" in clicked(guest.known())


@pytest.mark.parametrize(
    "label",
    [
        (321, 222, 142, 16),  # askew, and near
        (321, 214, 142, 16),  # beside it, but most of it stands lower
        (290, 222, 142, 16),  # under it, but most of it stands farther right
        (279, 222, 10, 16),  # under it, but not under its middle
    ],
)
def test_a_text_askew_to_a_button_is_not_told(
    setup: Setup, label: tuple[int, int, int, int]
) -> None:
    setup.lines = [text("Install", *label)]
    assert not clicked(setup, (label[0] + 5, label[1] + 8))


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


def test_a_text_of_another_window_is_no_rival(tmp_path: Path) -> None:
    guest = Setup(tmp_path, corners=(272, 46, 720, 526))
    guest.child("Button", "", ICON)
    guest.lines.append(text("Other", 200, 190, 70, 16))  # nearer to the button, but outside
    assert clicked(guest.known()) == TOLD


@pytest.mark.parametrize(
    ("window", "client", "button", "label"),
    [
        ((-100, 46, 720, 526), None, (-27, 184, 9, 220), (17, 190, 142, 16)),  # off the screen
        ((80, 46, 720, 700), None, (277, 590, 313, 626), (270, 572, 50, 14)),
        ((80, 46, 720, 526), (300, 70, 717, 523), ICON, LABEL),  # its middle is cut off
    ],
)
def test_a_button_whose_middle_cannot_be_clicked_is_not_told(
    tmp_path: Path, window: Corners, client: Corners | None, button: Corners, label: Corners
) -> None:
    guest = Setup(tmp_path, corners=window, client=client)
    guest.child("Button", "", button)
    guest.lines = [text("Install", *label)]
    assert not clicked(guest.known(), (label[0] + 30, label[1] + 8))


@pytest.mark.parametrize("inside", [True, False])
def test_a_button_under_another_window_is_not_told(setup: Setup, inside: bool) -> None:  # noqa: FBT001
    setup.add("Pane", "", (270, 180, 300, 224), parent=setup.window if inside else DESKTOP)
    assert not clicked(setup)


def test_a_hidden_window_on_top_is_as_if_it_were_not_there(setup: Setup) -> None:
    setup.add("Pane", "", WINDOW, style=0)
    assert clicked(setup) == TOLD


def test_a_text_on_the_frame_of_a_window_is_not_told(tmp_path: Path) -> None:
    guest = Setup(tmp_path, client=(83, 200, 717, 523))
    guest.child("Button", "", ICON)
    assert clicked(guest.known()) == TOLD
    assert not clicked(guest, (392, 195))  # in its title, perhaps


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


@pytest.mark.parametrize(
    ("changed", "width", "told"),
    [
        ((325, 195), 142, False),  # the text went away before the button went down
        ((450, 195), 142, False),
        ((395, 200), 142, True),  # the pointer lies there
        ((325, 195), 20, False),  # it covers all of the text: nobody knows
    ],
)
def test_a_text_that_was_gone_before_the_click_is_not_told(
    setup: Setup,
    changed: tuple[int, int],
    width: int,
    told: bool,  # noqa: FBT001
) -> None:
    place = (392, 198) if width > RIGHT else (327, 198)
    setup.lines = [text("Install", 321, 190, width, 16)]
    at = (changed[1] * WIDTH + changed[0]) * 3
    setup.shown = RgbImage(WIDTH, HEIGHT, GREY.pixels[:at] + b"\xff" + GREY.pixels[at + 1 :])
    aimed = Aimed(setup.shown, targets=(_Target(place),))
    missed = labels.look(as_vm(setup), Click(at=place), aimed, GREY)
    assert bool(labels.tell(as_vm(setup), missed)) == told


def test_a_text_of_which_only_the_margin_is_seen_is_not_told(setup: Setup) -> None:
    setup.shown = BLANK
    aimed = Aimed(BLANK, targets=(_Target((392, 198)),))
    missed = labels.look(as_vm(setup), Click(at=(392, 198)), aimed, BLANK)
    assert missed
    assert not labels.tell(as_vm(setup), missed)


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


def test_another_button_in_the_place_of_the_old_one_is_not_told(setup: Setup) -> None:
    (old,) = struct.unpack("<I", setup.read_linear(HEAP + setup.window + 4, 4))
    aimed = Aimed(GREY, targets=(_Target((392, 205), screen=ScreenText(tuple(setup.lines))),))
    missed = labels.look(as_vm(setup), Click("x"), aimed, GREY)
    setup.child("Button", "", ICON, OWNER_DRAWN)
    setup.record(old, Drawn("Button", "", ICON, parent=setup.window, style=0))
    assert clicked(setup) == TOLD  # a new click would be
    assert not labels.tell(as_vm(setup), missed)


def test_buttons_that_changed_places_are_not_told(setup: Setup) -> None:
    (first,) = struct.unpack("<I", setup.read_linear(HEAP + setup.window + 4, 4))
    other: Corners = (277, 384, 313, 420)
    second = setup.child("Button", "", other, OWNER_DRAWN)
    missed = missed_by(setup)
    assert labels.tell(as_vm(setup), missed) == TOLD
    style = VISIBLE | OWNER_DRAWN
    setup.record(second, Drawn("Button", "", ICON, parent=setup.window, style=style), first)
    setup.record(first, Drawn("Button", "", other, parent=setup.window, style=style))
    assert clicked(setup) == TOLD  # a new click would be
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


ERRORS = [
    QmpError("no"),
    QmpClosedError("gone"),
    OSError("full"),
    ConnectionError("reset"),
    TimeoutError("no answer"),
    ValueError("not a PPM image"),
    FontsMissingError("none"),
    struct.error("a damaged font"),
]


def failing(error: Exception) -> Callable[..., NoReturn]:
    def fail(*_args: object) -> NoReturn:
        raise error

    return fail


@pytest.mark.parametrize("error", ERRORS, ids=lambda error: type(error).__name__)
def test_an_error_never_spoils_the_click(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    aimed = Aimed(GREY, targets=(_Target((392, 205)),))
    for part in ("read_linear", "text_screen"):
        with monkeypatch.context() as patch:
            patch.setattr(setup, part, failing(error))
            assert labels.look(as_vm(setup), Click("x"), aimed, GREY) is None
    missed = labels.look(as_vm(setup), Click("x"), aimed, GREY)
    assert labels.tell(as_vm(setup), missed) == TOLD
    for part in ("read_linear", "read_screen", "frame"):
        with monkeypatch.context() as patch:
            patch.setattr(setup, part, failing(error))
            assert not labels.tell(as_vm(setup), missed)
    monkeypatch.setattr(setup, "status", failing(error))
    assert not labels.tell_later(as_vm(setup), missed, lambda _seconds: None)


def test_windows_without_end_in_each_other_are_no_place(setup: Setup) -> None:
    def nest(depth: int) -> None:
        pane = setup.window
        for _ in range(depth):
            pane = setup.add("Pane", "", WINDOW, parent=pane)
        setup.add("Button", "", ICON, parent=pane)

    nest(labels.DEPTH_MAX - 2)  # the button itself is one more, and the window too
    assert clicked(setup) == TOLD
    nest(labels.DEPTH_MAX)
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


def missed_by(guest: Setup) -> labels.Missed | None:
    aimed = Aimed(GREY, targets=(_Target((392, 205), screen=ScreenText(tuple(guest.lines))),))
    return labels.look(as_vm(guest), Click("Install"), aimed, GREY)


def came() -> WaitResult:
    return WaitResult(GREY, None, None, 1.0)


def late(*, but_came: bool = False) -> WaitTimeoutError:
    """Return the error of a wait; with ``but_came`` nothing was missing but the stillness."""
    error = WaitTimeoutError("nothing changed", "", GREY)
    error.came = but_came
    return error


def broken(*, but_came: bool = False) -> FailureSeenError:
    error = FailureSeenError("the screen shows 'Error'", "", GREY)
    error.came = but_came
    return error


def unread() -> UnwatchedError:
    return UnwatchedError(came(), None)


@pytest.mark.parametrize(
    ("wait", "end", "told"),
    [
        (None, came(), True),
        (WaitSpec(change=True), came(), True),  # a clock may do that
        (WaitSpec(change=True), late(), True),
        (WaitSpec(change=True, stable=1), late(but_came=True), True),
        (WaitSpec(stable=1), late(but_came=True), True),
        (WaitSpec(text="Done"), late(), True),
        (WaitSpec(text="Done", fail_text="Error"), broken(), True),
        (WaitSpec(text="Done"), came(), False),
        (WaitSpec(window="Done"), came(), False),
        (WaitSpec(text="Done", stable=1), late(but_came=True), False),
        (WaitSpec(window="Done", stable=1), late(but_came=True), False),
        (WaitSpec(highlighted="Done", stable=1), late(but_came=True), False),
        (WaitSpec(image=GREY, stable=1), late(but_came=True), False),
        (WaitSpec(text="Done", stable=1, fail_text="Error"), broken(but_came=True), False),
        (WaitSpec(window="Done", fail_text="Error"), unread(), False),
    ],
)
def test_a_step_tells_it_unless_what_was_waited_for_came(
    pressed: Setup,
    capsys: pytest.CaptureFixture[str],
    wait: WaitSpec | None,
    end: WaitResult | Exception,
    told: bool,  # noqa: FBT001
) -> None:
    only_still = wait is not None and not wait.has_condition
    if not only_still:  # else the first change, which is waited for too, would fail already
        pressed.end = end
        step = Step(click=Click("Install"), wait=wait)
        outcome = perform(as_vm(pressed), step, lambda _seconds: None)
        assert pressed.did.count("left") == 1  # once, and where it was asked for
        assert outcome.message.endswith(f"; {TOLD}") == told
        assert outcome.ok == isinstance(end, WaitResult)

    pressed.end = end
    done = Step(click=Click("Install"), wait=wait, missed=missed_by(pressed))
    args = argparse.Namespace(shot=None)
    code = _run(
        lambda _workspace, args: after_input(as_vm(pressed), done, args, GREY),
        Workspace(pressed.paths.folder),
        args,
    )
    lines = capsys.readouterr().err.splitlines()
    codes = {WaitTimeoutError: 3, FailureSeenError: 5, UnwatchedError: 1}
    assert code == (codes[type(end)] if isinstance(end, Exception) and wait else 0)
    assert lines[code != 0 :] == ([f"wintage: {TOLD}"] if told else [])  # the failure comes first
    if code:
        assert str(end).splitlines()[0] in lines[0]


def test_a_failure_to_make_the_note_leaves_the_exit_code(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    done = Step(click=Click("Install"), wait=WaitSpec(change=True), missed=missed_by(setup))
    asked = []

    def frame() -> RgbImage:
        asked.append("frame")
        raise ValueError("not a PPM image")

    monkeypatch.setattr(setup, "frame", frame)
    for end, code in ((late(), 3), (came(), 0)):
        setup.end = end
        assert (
            _run(
                lambda _workspace, args: after_input(as_vm(setup), done, args, GREY),
                Workspace(setup.paths.folder),
                argparse.Namespace(shot=None),
            )
            == code
        )
    assert capsys.readouterr().err == "wintage: timeout: nothing changed; \n"
    assert len(asked) == 2  # each time the note was being made


@pytest.mark.parametrize("gone", [False, True])
def test_after_a_click_with_no_wait_it_is_looked_at_once_more(
    pressed: Setup,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    gone: bool,  # noqa: FBT001
) -> None:
    slept = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if gone:  # the window had taken the click by itself
            pressed.shown = RgbImage(WIDTH, HEIGHT, b"\xff" * (WIDTH * HEIGHT * 3))

    monkeypatch.setattr("time.sleep", sleep)
    with caplog.at_level(logging.WARNING):
        Vm.click(as_vm(pressed), "Install")
    assert pressed.did == ["left"]
    assert (TOLD in caplog.text) == (not gone)

    pressed.shown = GREY
    done = Step(click=Click("Install"), missed=missed_by(pressed))
    after_input(as_vm(pressed), done, argparse.Namespace(shot=None), None)
    assert capsys.readouterr().err == ("" if gone else f"wintage: {TOLD}\n")
    assert slept == [labels.LATER_S] * 2


def test_a_click_with_no_note_waits_for_nothing(
    pressed: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("time.sleep", failing(AssertionError("no time for that")))
    labels.log(as_vm(pressed), None, time.sleep)
    missed = missed_by(pressed)
    pressed.shown = RgbImage(WIDTH, HEIGHT, b"\xff" * (WIDTH * HEIGHT * 3))
    labels.log(as_vm(pressed), missed, time.sleep)
    pressed.shown, pressed.state = GREY, "paused"  # it stands still: nothing would change
    assert labels.tell_later(as_vm(pressed), missed, time.sleep) == TOLD


def test_a_machine_that_stands_still_does_not_run_for_the_note(
    pressed: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    @contextmanager
    def ready(*_args: object) -> Iterator[Aimed]:
        yield Aimed(GREY, targets=(_Target((392, 198)),))

    monkeypatch.setattr("wintage.acting.ready", ready)
    pressed.state, pressed.copies = "paused", 0
    step = Step(click=Click(at=(392, 198)))
    outcome = perform(as_vm(pressed), step, lambda _seconds: None)
    assert outcome.message.endswith(f"; the machine stands still again; {TOLD}")
    assert pressed.did == ["cont", "left", "stop", "read"]
    assert pressed.given == [PageView()]  # so the proxy is not asked
    assert not pressed.copies  # nor is the memory searched
