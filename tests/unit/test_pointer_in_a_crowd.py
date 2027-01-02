"""No button goes down or up beside its place and is told as done, whatever the copies do."""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import dataclass, field
from functools import partial
from random import Random
from typing import TYPE_CHECKING, cast

import pytest
from crowd import COPIES, HEIGHT, OWN, WIDTH, Copy, Crowd

from wintage.acting import Outcome, Step, perform
from wintage.mcp_server import CancelledCallError
from wintage.mouse import BUTTON_HOLD_S, DOUBLE_PAUSE_S, DROP_S, drag, press_at
from wintage.pointer import (
    KNOWN,
    NOT_CLICKED,
    WAY_S,
    BusyGuestError,
    NotClickedError,
    Pointer,
    PressedError,
)
from wintage.qemu import machine_paths
from wintage.qmp import QmpError
from wintage.textscreen import TextScreen, VideoState
from wintage.turns import Turn

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from wintage.vm import Vm

    Place = tuple[int, int]

LOOK_S = 0.015  # to read all places one after another, and to send the button


def click(guest: Crowd, place: Place, presses: int = 1) -> bool:
    """Click as `Vm.click` does; tell whether that is told as done."""
    try:
        Pointer(guest, guest.sleep).move_to(place)
        guest.sleep(guest.rnd.choice((0.05, 0.3, 1.0)))  # the screen is read
        press_at(cast("Vm", guest), "left", guest.sleep, double=presses == 2, at=place)
    except NotClickedError:
        return False
    return True


def drag_it(guest: Crowd, start: Place, end: Place) -> bool:
    """Drag from one place to another; tell whether that is told as done."""
    try:
        Pointer(guest, guest.sleep).move_to(start)
        drag(cast("Vm", guest), (start, end), "left", guest.sleep, ())
    except NotClickedError:
        return False
    return True


def play(guest: Crowd, *moves: str) -> Outcome:
    """Play a turn; the machine stands still before and after it."""
    return perform(cast("Vm", guest), Step(turn=Turn(moves)), guest.sleep)


def finish(guest: Crowd) -> None:
    """Let it do what a turn has sent at its end."""
    guest.state = "running"
    guest.rest()


def stir(guest: Crowd) -> None:
    """Let the copies, the mouse and the programs behave in another way from now on."""
    rnd = guest.rnd
    for copy in guest.copies:
        copy.late = rnd.choice((0, 0, rnd.uniform(0.05, 2)))
        copy.deaf = rnd.random() < 0.4
        copy.scratch = rnd.random() < 0.3
        copy.wakes = guest.now + rnd.choice((0.1, 0.5, 2, 1e9)) * rnd.random()
    guest.loses = rnd.choice((0, 0.01, 0.05, 0.2))
    guest.read_s = rnd.choice((0.008, 0.008, 0.044, 0.2, 2))
    guest.does_s = rnd.choice((0.005, 0.05, 0.3))
    guest.home, guest.every_s = None, rnd.choice((0.05, rnd.uniform(0.02, 3)))
    guest.copies_hear_of_it = rnd.random() < 0.5
    guest.jumps = rnd.choice((0, 0, 0, 0.5))
    guest.jump_s = rnd.choice((0, 0.001, rnd.uniform(0, 0.2)))
    guest.jump_at = float("inf")
    if rnd.random() < 0.3:
        x, y = guest.pointer
        near = (max(0, min(WIDTH - 1, x + rnd.randrange(-3, 4))), y)
        guest.home = rnd.choice((near, (rnd.randrange(WIDTH), rnd.randrange(HEIGHT))))


def anywhere(rnd: Random, near: Place) -> Place:
    """Return a place: anywhere, at an edge, or a few pixels away."""
    at = rnd.randrange(WIDTH), rnd.randrange(HEIGHT)
    edge = rnd.choice((0, WIDTH - 1, at[0])), rnd.choice((0, HEIGHT - 1, at[1]))
    beside = near[0] + rnd.randrange(-3, 4), near[1] + rnd.randrange(-3, 4)
    inside = 0 <= beside[0] < WIDTH and 0 <= beside[1] < HEIGHT
    return rnd.choice((at, edge, beside if inside else at))


def search_as_a_turn(guest: Crowd) -> None:
    """Note what a search finds just now, as a turn does in a run where nobody has clicked yet."""
    pointer = Pointer(guest, guest.sleep)
    with contextlib.suppress(NotClickedError):
        pointer.note(pointer.find((WIDTH, HEIGHT)))


@dataclass
class Told:
    """How often it was done, and what was told wrongly of it."""

    done: int = 0
    beside: list[str] = field(default_factory=list)  # told as done, which could be known
    too_late: int = 0  # told as done, and a program moved the pointer too late for us to know
    refused: list[str] = field(default_factory=list)  # all of it was right
    lost: list[str] = field(default_factory=list)  # the pointer's own place is not noted any more

    @property
    def wrong(self) -> list[str]:
        return self.beside + self.refused + self.lost


def could_be_known(guest: Crowd, place: Place, end: Place | None) -> bool:
    """Tell whether a button went beside its place, though the last look at it could show that.

    Just before a press and a drop everything must say the place. While the button of a click is
    down it is told if nothing says it any more. What a program does after the look nobody sees.
    """
    first = guest.events[0].sent
    for nth, event in enumerate(guest.events):
        proven = nth == 0 or end is not None
        if event.at == (end if end and event.what == "up" else place):
            continue
        since = (event.sent if proven else first) - LOOK_S
        if not any(since <= when <= event.done for when in guest.meddled):
            return True
        said = [event.said[address] for address in noted(guest)]
        if not proven and event.still > LOOK_S and place not in said:
            return True
    return False


def go_about(guest: Crowd, told: Told, name: str) -> None:
    """Click or drag once, and see whether what is told of it is true."""
    rnd = guest.rnd
    place = anywhere(rnd, guest.pointer)
    end = anywhere(rnd, place) if rnd.random() < 0.3 else None
    presses = rnd.choice((1, 1, 2)) if end is None else 1
    for each in (guest.buttons, guest.events, guest.meddled):
        each.clear()
    done = click(guest, place, presses) if end is None else drag_it(guest, place, end)
    guest.home = guest.home if done else None
    guest.rest()
    right = guest.buttons == [("down", place), ("up", end or place)] * presses
    what = f"{name}: {place} {end}: {guest.buttons}"
    told.done += done
    if done and not right:
        known = could_be_known(guest, place, end)
        told.beside += [what] * known
        told.too_late += not known
    if right and not done:
        told.refused.append(what)
    if OWN not in (noted(guest) or {OWN}):
        told.lost.append(what)


def live(folder: Path, seed: int, ways: int) -> Told:
    """Do several things in one guest."""
    folder.mkdir()
    paths = machine_paths(folder, "m")
    paths.folder.mkdir()
    guest = Crowd(paths, Random(seed))  # noqa: S311 - no secret
    told = Told()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("wintage.pointer.monotonic", guest.monotonic)
        if guest.rnd.random() < 0.8:  # else even the first search is made in the crowd
            told.done += click(guest, (400, 300))
            guest.rest()
        for way in range(ways):
            stir(guest)
            if guest.rnd.random() < 0.05:
                search_as_a_turn(guest)
            go_about(guest, told, f"seed {seed}, {way}")
    return told


@pytest.mark.parametrize("seed", range(20))
def test_what_is_told_of_a_click_is_true(tmp_path: Path, seed: int) -> None:
    told = live(tmp_path / "crowd", seed, 20)
    assert told.wrong == []
    assert told.done >= 4  # it does not just refuse everything


@pytest.fixture
def crowd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Crowd:
    """Return a guest whose places in the memory are known, and all quiet."""
    paths = machine_paths(tmp_path, "m")
    paths.folder.mkdir()
    guest = Crowd(paths, Random(0))  # noqa: S311 - no secret
    monkeypatch.setattr("wintage.pointer.monotonic", guest.monotonic)
    monkeypatch.setattr(time, "monotonic", guest.monotonic)
    assert click(guest, (400, 300))
    guest.rest()
    assert noted(guest) == {OWN, *COPIES}
    guest.buttons.clear()
    guest.searches = 0
    return guest


def noted(guest: Crowd) -> set[int]:
    file = guest.paths.folder / KNOWN
    known = json.loads(file.read_text("utf-8")) if file.exists() else {"spots": []}
    return {address for address, _ in known["spots"]}


@pytest.mark.parametrize("every", [0.05, 0.3, 1])
@pytest.mark.parametrize("known", [True, False])
def test_a_copy_of_where_a_program_took_the_pointer_from_is_not_believed(
    crowd: Crowd,
    every: float,
    known: bool,  # noqa: FBT001
) -> None:
    """The copies hear of our moves, and not of the program's: they say the place asked for."""
    before = noted(crowd)
    if not known:
        (crowd.paths.folder / KNOWN).unlink()
    crowd.home, crowd.every_s = (400, 300), every
    done = click(crowd, (402, 300))
    crowd.rest()
    # While the button is down the copies go on saying the place, and nobody can know better.
    assert [place for what, place in crowd.buttons if what == "down"] == [(402, 300)] * done
    assert not done or every > 0.1  # a shorter one leaves no time to prove the place
    if known:
        assert noted(crowd) == before
    crowd.home = None
    crowd.rest()
    crowd.buttons.clear()
    assert click(crowd, (402, 300))
    crowd.rest()
    assert crowd.buttons == [("down", (402, 300)), ("up", (402, 300))]
    assert OWN in noted(crowd)


@pytest.mark.parametrize("late", [0.05, 0.1, 0.2, 0.3, 0.5, 1, 2])
@pytest.mark.parametrize("lost", [1, 2])
def test_a_copy_that_catches_up_when_a_report_is_lost_is_not_believed(
    crowd: Crowd, late: float, lost: int
) -> None:
    for copy in crowd.copies[:3]:
        copy.late = late
    for copy in crowd.copies[3:]:
        copy.deaf = True
    for place in ((400, 300), (401, 300), (400, 300), (90, 60), (0, 599)):
        crowd.skips = lost
        click(crowd, place)
        crowd.rest()
        assert OWN in noted(crowd)
        assert crowd.buttons in ([], [("down", place), ("up", place)])
        crowd.buttons.clear()


def test_a_move_that_takes_effect_late_is_not_taken_for_that_of_a_copy(crowd: Crowd) -> None:
    """The pointer is there already, and the copy comes there while the first small move waits."""
    crowd.copies[0].at, crowd.copies[0].late = (399, 300), 0.1
    crowd.copies[0].coming = [(crowd.now + 0.1, (400, 300))]
    crowd.read_s, crowd.next_read = 0.3, crowd.now + 0.3
    click(crowd, (400, 300))
    crowd.rest()
    assert crowd.buttons in ([], [("down", (400, 300)), ("up", (400, 300))])
    assert OWN in noted(crowd)


def meddling(guest: Crowd, when: float, place: Place, times: int) -> Callable[[float], None]:
    """Return a sleep during which a program moves the pointer, and copies do not hear of it."""
    left = [times]

    def sleep(seconds: float) -> None:
        if seconds == when and left[0]:
            left[0] -= 1
            guest.meddle(place)
        guest.sleep(seconds)

    return sleep


@pytest.mark.parametrize("times", [1, 99])
def test_copies_do_not_outvote_the_pointer_before_a_drop(crowd: Crowd, times: int) -> None:
    """Two stand still at the start, and the others keep the goal, when a program takes it away."""
    assert click(crowd, (50, 50))
    crowd.rest()
    crowd.buttons.clear()
    for copy in crowd.copies[:2]:
        copy.deaf = True
    sleep = meddling(crowd, DROP_S, (19, 39), times)
    way = (50, 50), (90, 60)
    if times == 1:
        drag(cast("Vm", crowd), way, "left", sleep, ())
        crowd.rest()
        assert crowd.buttons == [("down", (50, 50)), ("up", (90, 60))]
        return
    with pytest.raises(NotClickedError, match="the drag was called off"):
        drag(cast("Vm", crowd), way, "left", sleep, ())
    crowd.rest()
    assert [what for what, _ in crowd.buttons] == [
        "down",
        "esc",
        "esc",
        "up",
    ]  # so nothing is dropped


def test_the_pointer_is_looked_at_just_before_the_button(crowd: Crowd) -> None:
    Pointer(crowd, crowd.sleep).move_to((90, 60))
    crowd.pointer = (19, 39)
    press_at(cast("Vm", crowd), "left", crowd.sleep, double=False, at=(90, 60))
    crowd.rest()
    assert crowd.buttons == [("down", (90, 60)), ("up", (90, 60))]
    crowd.pointer = (19, 39)  # with no place given, as in a text mode, nobody looks
    press_at(cast("Vm", crowd), "left", crowd.sleep, double=False, at=None)
    crowd.rest()
    assert crowd.buttons[2:] == [("down", (19, 39)), ("up", (19, 39))]


@pytest.mark.parametrize(
    ("when", "double", "times"),
    [
        (BUTTON_HOLD_S, False, ""),
        (BUTTON_HOLD_S, True, " perhaps once only"),
        (DOUBLE_PAUSE_S, True, " perhaps once only"),
    ],
)
def test_a_pointer_that_is_taken_away_once_the_button_went_down_is_told(
    crowd: Crowd,
    when: float,
    double: bool,  # noqa: FBT001
    times: str,
) -> None:
    """Nothing is pressed any more, and the mouse is not moved: that could make a drag of it."""
    crowd.copies_hear_of_it = True
    Pointer(crowd, crowd.sleep).move_to((90, 60))
    before, reports = noted(crowd), crowd.reports
    sleep = meddling(crowd, when, (19, 39), 1)
    with pytest.raises(
        PressedError, match=f"^the button went down{times}, but a program has moved"
    ):
        press_at(cast("Vm", crowd), "left", sleep, double=double, at=(90, 60))
    crowd.rest()
    assert [what for what, _ in crowd.buttons] == ["down", "up"]
    assert crowd.reports == reports
    assert noted(crowd) == before


def test_copies_that_still_say_the_place_do_not_refuse_a_click_nor_change_the_note(
    crowd: Crowd,
) -> None:
    """Nobody can know which are right: it was proven before, and that has to do."""
    Pointer(crowd, crowd.sleep).move_to((90, 60))
    before = noted(crowd)
    sleep = meddling(crowd, BUTTON_HOLD_S, (19, 39), 1)
    press_at(cast("Vm", crowd), "left", sleep, double=False, at=(90, 60))
    crowd.rest()
    assert noted(crowd) == before


def test_a_late_copy_is_not_believed_after_the_button(crowd: Crowd) -> None:
    """It catches up with a pointer that was taken away; the real place stays noted."""
    for copy in crowd.copies:
        copy.late = 0.165
    Pointer(crowd, crowd.sleep).move_to((402, 300))
    crowd.copies_hear_of_it, crowd.jumps = True, 1
    click(crowd, (402, 300))
    crowd.jumps = 0
    crowd.sleep(1)
    assert OWN in noted(crowd)
    crowd.buttons.clear()
    assert click(crowd, (90, 60))
    crowd.rest()
    assert crowd.buttons == [("down", (90, 60)), ("up", (90, 60))]


def test_a_guest_that_stops_reading_after_the_press_is_not_told_as_not_clicked(
    crowd: Crowd,
) -> None:
    Pointer(crowd, crowd.sleep).move_to((90, 60))

    crowd.next_read = crowd.now + 99
    with pytest.raises(
        PressedError, match=r"^the button went down, but the guest has not read all"
    ):
        press_at(cast("Vm", crowd), "left", crowd.sleep, double=False, at=(90, 60))
    assert PressedError.begins != NOT_CLICKED


@pytest.mark.parametrize("error", [QmpError("no memory"), OSError("no memory")])
@pytest.mark.parametrize("dragged", [True, False])
def test_memory_that_cannot_be_read_after_the_press_does_not_hide_it(
    crowd: Crowd,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    dragged: bool,  # noqa: FBT001
) -> None:
    Pointer(crowd, crowd.sleep).move_to((90, 60))
    read = crowd.read_memory

    def fails(address: int, size: int) -> bytes:
        if crowd.events:
            raise error
        return read(address, size)

    crowd.events.clear()
    monkeypatch.setattr(crowd, "read_memory", fails)
    vm = cast("Vm", crowd)
    acts = (
        partial(press_at, vm, "left", crowd.sleep, double=False, at=(90, 60)),
        partial(drag, vm, ((90, 60), (400, 300)), "left", crowd.sleep, ()),
    )
    with pytest.raises(NotClickedError, match="the button went down, but no memory") as told:
        acts[dragged]()
    assert isinstance(told.value, PressedError) != dragged
    crowd.rest()
    assert [what for what, _ in crowd.buttons] == (
        ["down", "esc", "esc", "up"] if dragged else ["down", "up"]
    )


@pytest.mark.parametrize("presses", [0, 1])
def test_a_call_cancelled_at_the_last_look_presses_nothing(
    crowd: Crowd, monkeypatch: pytest.MonkeyPatch, presses: int
) -> None:
    """Nor does it press again if that look was the one before the second press."""
    Pointer(crowd, crowd.sleep).move_to((90, 60))
    crowd.events.clear()
    read, cancelled = crowd.read_memory, False

    def last_look(address: int, size: int) -> bytes:
        nonlocal cancelled
        cancelled = len(crowd.events) == 2 * presses
        return read(address, size)

    def sleep(seconds: float) -> None:
        if cancelled:
            raise CancelledCallError("cancelled")
        crowd.sleep(seconds)

    monkeypatch.setattr(crowd, "read_memory", last_look)
    with pytest.raises(CancelledCallError):
        press_at(cast("Vm", crowd), "left", sleep, double=True, at=(90, 60))
    crowd.rest()
    assert crowd.buttons == [("down", (90, 60)), ("up", (90, 60))] * presses


def test_no_button_goes_down_at_a_place_where_nothing_tells_of_the_pointer(crowd: Crowd) -> None:
    (crowd.paths.folder / KNOWN).unlink()
    press_at(cast("Vm", crowd), "left", crowd.sleep, double=False, at=(90, 60))  # it is looked for
    crowd.rest()
    assert crowd.buttons == [("down", (90, 60)), ("up", (90, 60))]
    (crowd.paths.folder / KNOWN).unlink()
    (crowd.paths.folder / KNOWN).mkdir()  # so nothing can be noted
    assert click(crowd, (40, 30))
    crowd.rest()
    assert crowd.buttons[2:] == [("down", (40, 30)), ("up", (40, 30))]
    crowd.home = (5, 5)
    with pytest.raises(NotClickedError):
        press_at(cast("Vm", crowd), "left", crowd.sleep, double=False, at=(90, 60))
    assert len(crowd.buttons) == 4


def test_in_a_text_mode_the_button_goes_down_wherever_the_pointer_is(crowd: Crowd) -> None:
    """What Windows has kept of its pointer tells nothing there."""
    crowd.dos = TextScreen(VideoState(3, 100, 30, 0, 0, 0), (), ())
    press_at(cast("Vm", crowd), "left", crowd.sleep, double=True, at=(90, 60))
    crowd.rest()
    assert crowd.buttons == [("down", (400, 300)), ("up", (400, 300))] * 2


def test_nothing_is_dragged_in_a_text_mode(crowd: Crowd) -> None:
    crowd.dos = TextScreen(VideoState(3, 100, 30, 0, 0, 0), (), ())
    reports = crowd.reports
    with pytest.raises(NotClickedError, match="in a text mode: nothing can be dragged"):
        drag(cast("Vm", crowd), ((400, 300), (500, 100)), "left", crowd.sleep, ())
    assert (crowd.buttons, crowd.reports) == ([], reports)


def test_all_places_that_are_named_are_told(crowd: Crowd) -> None:
    for copy in crowd.copies[:3]:
        copy.at = (2, 0)
    crowd.copies[3].at = (5, 5)
    places = Pointer(crowd, crowd.sleep).places()
    assert sorted(places) == [(2, 0), (5, 5), (400, 300)]
    assert places[-1] == (5, 5)


def test_one_limit_holds_for_a_whole_drag(crowd: Crowd) -> None:
    """Also if the pointer has to be brought back to the start of it."""
    Pointer(crowd, crowd.sleep).move_to((402, 300))
    crowd.pointer = (399, 300)
    crowd.read_s = 0.7
    began = crowd.now
    with pytest.raises(NotClickedError, match=r"called off.*within 30 s"):
        drag(cast("Vm", crowd), ((402, 300), (90, 60)), "left", crowd.sleep, ())
    assert WAY_S <= crowd.now - began < WAY_S + 1


def test_a_copy_that_never_moved_does_not_send_the_pointer_out_of_the_screen(crowd: Crowd) -> None:
    """One stands still at the other corner: a small move must be one that the pointer can go."""
    for corner, other in (((0, 0), (799, 599)), ((799, 599), (0, 0)), ((0, 599), (799, 0))):
        crowd.pointer = corner
        for copy in crowd.copies[1:]:
            copy.at = corner
        crowd.copies[0] = Copy(other, deaf=True)
        place = 400 + (10 if corner[0] else -10), 300
        reports = crowd.reports
        assert click(crowd, place)
        crowd.rest()
        assert crowd.buttons[-1] == ("up", place)
        assert crowd.searches == 0
        assert crowd.reports < reports + 250  # 200 of them go the last pixels of each axis


@pytest.mark.parametrize(("rounds", "lost"), [(2, 0), (3, 1), (4, 2)])
def test_to_come_with_the_last_move_is_to_come(
    crowd: Crowd, monkeypatch: pytest.MonkeyPatch, rounds: int, lost: int
) -> None:
    """Two small moves prove it, and as many as get lost are made again."""
    monkeypatch.setattr("wintage.pointer.ROUNDS", rounds)
    crowd.skips = 2 * lost  # a small move is two reports
    Pointer(crowd, crowd.sleep).move_to((400, 300))
    assert crowd.pointer == (400, 300)
    assert crowd.searches == 0


@pytest.mark.parametrize("known", [True, False])
def test_one_limit_holds_for_a_whole_way_and_its_search(
    crowd: Crowd,
    known: bool,  # noqa: FBT001
) -> None:
    """A report read every 2 s is no silence of 10 s, and a way has dozens of them."""
    if not known:
        (crowd.paths.folder / KNOWN).unlink()
    crowd.read_s = 2
    began = crowd.now
    with pytest.raises(BusyGuestError, match="did not come to 90,60 within 30 s: the guest is too"):
        Pointer(crowd, crowd.sleep).hold_at((90, 60), 0.3)
    assert WAY_S <= crowd.now - began < WAY_S + 1


def test_a_turn_gives_the_search_what_it_has_left(crowd: Crowd) -> None:
    crowd.read_s = 2
    began = crowd.now
    with pytest.raises(BusyGuestError, match="was not found within 7 s"):
        Pointer(crowd, crowd.sleep, seconds=7).find((WIDTH, HEIGHT))
    assert 7 <= crowd.now - began < 8


@pytest.mark.parametrize("presses", [1, 2])
def test_scratch_memory_that_a_button_overwrites_costs_nothing(crowd: Crowd, presses: int) -> None:
    """Windows writes the place there at each move: half of what a search finds is of that kind."""
    assert click(crowd, (90, 60))
    usual = crowd.reports
    assert click(crowd, (402, 300))
    usual = crowd.reports - usual
    for copy in crowd.copies[:3]:
        copy.scratch = True
    for place in ((90, 60), (402, 300), (90, 60), (402, 300)):
        crowd.rest()
        crowd.buttons.clear()
        reports = crowd.reports
        assert click(crowd, place, presses)
        crowd.rest()
        assert crowd.buttons == [("down", place), ("up", place)] * presses
        assert crowd.reports < reports + usual + 10
        assert {OWN, *COPIES[3:]} <= noted(crowd)
    assert crowd.searches == 0


def test_scratch_memory_does_not_call_off_a_drag(crowd: Crowd) -> None:
    for copy in crowd.copies[:3]:
        copy.scratch = True
    assert drag_it(crowd, (402, 300), (90, 60))
    crowd.rest()
    assert crowd.buttons == [("down", (402, 300)), ("up", (90, 60))]


def test_a_search_that_has_missed_the_pointer_in_a_corner_finds_it_all_the_same(
    crowd: Crowd,
) -> None:
    """A program puts it back before the look, and the copies, which do not hear of it, say so."""
    (crowd.paths.folder / KNOWN).unlink()
    dumped = crowd.whole_memory

    def whole_memory() -> bytes:
        if crowd.searches == 0:
            crowd.pointer = (5, 5)
        return dumped()

    crowd.whole_memory = whole_memory  # type: ignore[method-assign]
    assert click(crowd, (402, 300))
    crowd.rest()
    assert crowd.buttons == [("down", (402, 300)), ("up", (402, 300))]
    assert noted(crowd) == {OWN, *COPIES}


def test_a_search_is_not_believed_if_the_pointer_was_taken_away_at_its_end(crowd: Crowd) -> None:
    """The second look through the memory is to find it, just where the copies say it is."""
    (crowd.paths.folder / KNOWN).unlink()
    dumped = crowd.whole_memory

    def whole_memory() -> bytes:
        crowd.pointer = (5, 5)
        return dumped()

    crowd.whole_memory = whole_memory  # type: ignore[method-assign]
    assert not click(crowd, (402, 300))
    assert not (crowd.paths.folder / KNOWN).exists()
    assert crowd.buttons == []


def test_the_choice_of_a_turn_stays_noted_beside_all_places(crowd: Crowd) -> None:
    pointer = Pointer(crowd, crowd.sleep)
    spots = pointer.spots((WIDTH, HEIGHT)).spots
    own = next(spot for spot in spots if spot.address == OWN)
    pointer.note(spots, own)
    crowd.copies[0].deaf = True
    for place in ((90, 60), (700, 500), (20, 20)):
        assert click(crowd, place)
    known = pointer.spots((WIDTH, HEIGHT))
    assert known.quickest == own
    assert {spot.address for spot in known.spots} == {OWN, *COPIES[1:]}


def test_a_note_of_an_earlier_version_is_read_unless_it_may_be_a_copy(crowd: Crowd) -> None:
    file = crowd.paths.folder / KNOWN
    for addresses, known in (([OWN, COPIES[0]], [OWN, COPIES[0]]), ([COPIES[0]], [])):
        file.write_text(json.dumps([[address, 0] for address in addresses]), encoding="utf-8")
        spots = Pointer(crowd, crowd.sleep).spots((WIDTH, HEIGHT)).spots
        assert [spot.address for spot in spots] == known


@pytest.mark.parametrize("chosen", [0, 3])
def test_a_turn_is_not_misled_by_a_chosen_copy_that_gets_late(crowd: Crowd, chosen: int) -> None:
    """It shows a move of before just when the next one is made, which looks like the goal."""
    pointer = Pointer(crowd, crowd.sleep)
    spots = pointer.spots((WIDTH, HEIGHT)).spots
    pointer.note(spots, next(spot for spot in spots if spot.address == COPIES[chosen]))
    crowd.copies[chosen].late = 0.2
    outcome = play(crowd, "aim@+40,0:0.15", "click@480,300")
    assert outcome.ok, outcome.message
    finish(crowd)
    assert crowd.buttons == [("down", (480, 300)), ("up", (480, 300))]
    assert OWN in noted(crowd)


def test_a_turn_that_has_chosen_scratch_memory_goes_on(crowd: Crowd) -> None:
    """A button puts something else there, and that tells nothing of the pointer."""
    pointer = Pointer(crowd, crowd.sleep)
    spots = pointer.spots((WIDTH, HEIGHT)).spots
    pointer.note(spots, next(spot for spot in spots if spot.address == COPIES[0]))
    crowd.copies[0].scratch = crowd.copies[3].scratch = True
    places = [(100, 100), (101, 100), (101, 100), (700, 30)]
    for place in places:
        outcome = play(crowd, "click@{},{}".format(*place))
        assert outcome.ok, outcome.message
        assert "not stayed" not in outcome.message
        finish(crowd)
    assert crowd.buttons == [(what, place) for place in places for what in ("down", "up")]
    now = crowd.now  # and it does not cost anything any more
    assert play(crowd, *("click@{},{}".format(*place) for place in places)).ok
    assert crowd.now - now < 4 * 0.2


@pytest.mark.parametrize("copies", [0, 6])
def test_to_ask_all_places_costs_the_guest_no_time(crowd: Crowd, copies: int) -> None:
    pointer = Pointer(crowd, crowd.sleep)
    spots = pointer.spots((WIDTH, HEIGHT)).spots
    own = next(spot for spot in spots if spot.address == OWN)
    pointer.note([own, *(spot for spot in spots if spot != own)][: 1 + copies], own)
    now = crowd.now
    assert play(crowd, "click@90,60").ok
    assert crowd.now - now < 0.2


def test_a_dead_place_in_the_note_costs_the_first_turn_little(crowd: Crowd) -> None:
    """As in a ready point: nobody has noted the quickest place, and one does not move any more."""
    pointer = Pointer(crowd, crowd.sleep)
    pointer.note(pointer.spots((WIDTH, HEIGHT)).spots)
    crowd.copies[0].at, crowd.copies[0].deaf = (700, 89), True
    now = crowd.now
    outcome = play(crowd, "click@90,60")
    assert outcome.ok, outcome.message
    assert crowd.now - now < 1.1  # 0.5 s of it is the rest before one is chosen
    finish(crowd)
    assert crowd.buttons == [("down", (90, 60)), ("up", (90, 60))]
    assert noted(crowd) == {OWN, *COPIES[1:]}


@pytest.mark.parametrize("seed", range(40))
def test_an_aim_that_is_done_late_does_not_pass_for_the_way(crowd: Crowd, seed: int) -> None:
    """It brings the pointer just to the place, with the move of the way read and not done yet."""
    assert play(crowd, "move@400,300").ok
    crowd.rnd, crowd.does_s = Random(seed), 0.05  # noqa: S311 - no secret
    crowd.copies[5].late = 0.015
    assert play(crowd, "aim@+40,0:0.02", "right-click@480,300").ok
    finish(crowd)
    assert crowd.buttons == [("down", (480, 300)), ("up", (480, 300))]


def test_a_move_that_was_sent_again_for_it_came_late_does_not_go_on_under_the_button(
    crowd: Crowd,
) -> None:
    assert play(crowd, "move@400,300").ok
    takes = [0.6, 0.15]  # the first one shows after the second was sent, and is where it should be

    class Late(Random):
        def uniform(self, _a: float, _b: float) -> float:
            return takes.pop(0) if takes else 0.0

    crowd.rnd = Late(0)
    outcome = play(crowd, "click@440,300")
    assert (outcome.ok, takes) == (True, []), outcome.message
    finish(crowd)
    assert crowd.buttons == [("down", (440, 300)), ("up", (440, 300))]


@pytest.mark.parametrize("move", ["right-click@90,60", "double-click@90,60", "drag@90,60..200,60"])
def test_a_turn_cancelled_at_its_last_look_presses_nothing(
    crowd: Crowd, monkeypatch: pytest.MonkeyPatch, move: str
) -> None:
    assert play(crowd, "move@400,300").ok
    read, cancelled = crowd.read_memory, False

    def last_look(address: int, size: int) -> bytes:
        nonlocal cancelled
        cancelled = cancelled or (crowd.state == "paused" and crowd.pointer == (90, 60))
        return read(address, size)

    def sleep(seconds: float) -> None:
        if cancelled:
            raise CancelledCallError("cancelled")
        crowd.sleep(seconds)

    monkeypatch.setattr(crowd, "read_memory", last_look)
    with pytest.raises(CancelledCallError):
        perform(cast("Vm", crowd), Step(turn=Turn((move,))), sleep)
    assert crowd.state == "paused"
    finish(crowd)
    assert crowd.buttons == []


def test_a_turn_with_a_note_that_cannot_be_written_goes_on(crowd: Crowd) -> None:
    (crowd.paths.folder / KNOWN).unlink()
    (crowd.paths.folder / KNOWN).mkdir()
    sleep = crowd.sleep

    def stops(seconds: float) -> None:
        crowd.copies[0].deaf = ("up", (400, 300)) in crowd.buttons
        sleep(seconds)

    crowd.sleep = stops  # type: ignore[method-assign]
    outcome = play(crowd, "right-click@400,300:0.2", "click@90,60")
    assert outcome.ok, outcome.message
    finish(crowd)
    places = (400, 300), (90, 60)
    assert crowd.buttons == [(what, place) for place in places for what in ("down", "up")]


@pytest.mark.parametrize("seed", range(20))
def test_what_is_told_of_a_turn_is_true(crowd: Crowd, seed: int) -> None:
    """The copies are late or do not move, and no program moves the pointer."""
    crowd.rnd = rnd = Random(seed)  # noqa: S311 - no secret
    done = 0
    for _ in range(12):
        stir(crowd)
        crowd.home, crowd.jumps = None, 0
        place = anywhere(rnd, crowd.pointer)
        crowd.buttons.clear()
        aim = (
            f"aim@{rnd.randrange(-60, 60):+},{rnd.randrange(-60, 60):+}:{rnd.choice((0.02, 0.15))}"
        )
        outcome = play(crowd, *[aim] * rnd.randrange(2), "click@{},{}".format(*place))
        finish(crowd)
        right = crowd.buttons == [("down", place), ("up", place)]
        assert outcome.ok == right, (outcome.message, crowd.buttons, place)
        assert OWN in noted(crowd)
        done += right
    assert done >= 4
