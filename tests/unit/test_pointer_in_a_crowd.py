"""No button goes down or up beside its place and is told as done, whatever the copies do."""

from __future__ import annotations

import contextlib
import json
from random import Random
from typing import TYPE_CHECKING, cast

import pytest
from crowd import COPIES, HEIGHT, OWN, WIDTH, Copy, Crowd

from wintage.mouse import DROP_S, drag, press_at
from wintage.pointer import KNOWN, WAY_S, BusyGuestError, NotClickedError, Pointer
from wintage.qemu import machine_paths

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from wintage.vm import Vm

    Place = tuple[int, int]


def click(guest: Crowd, place: Place) -> bool:
    """Click as `Vm.click` does; tell whether that is told as done."""
    try:
        Pointer(guest, guest.sleep).move_to(place)
        guest.sleep(guest.rnd.choice((0.05, 0.3, 1.0)))  # the screen is read
        press_at(cast("Vm", guest), "left", guest.sleep, double=False, at=place)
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


def go_about(guest: Crowd) -> tuple[int, list[str]]:
    """Click or drag once; return how often it was told as done, and what was wrong with that."""
    rnd = guest.rnd
    place = anywhere(rnd, guest.pointer)
    end = anywhere(rnd, place) if rnd.random() < 0.3 else None
    guest.buttons.clear()
    done = click(guest, place) if end is None else drag_it(guest, place, end)
    guest.home = guest.home if done else None
    guest.rest()
    right = [("down", place), ("up", end or place)]
    wrong = [f"{place} {end}: {guest.buttons}"] if done and guest.buttons != right else []
    return done, wrong


def live(folder: Path, seed: int, ways: int) -> tuple[int, list[str]]:
    """Do several things in one guest; return how many were told as done, and the wrong ones."""
    folder.mkdir()
    paths = machine_paths(folder, "m")
    paths.folder.mkdir()
    guest = Crowd(paths, Random(seed))  # noqa: S311 - no secret
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("wintage.pointer.monotonic", guest.monotonic)
        done = 0
        wrong: list[str] = []
        if guest.rnd.random() < 0.8:  # else even the first search is made in the crowd
            done += click(guest, (400, 300))
            guest.rest()
        for _ in range(ways):
            stir(guest)
            if guest.rnd.random() < 0.05:
                search_as_a_turn(guest)
            one, bad = go_about(guest)
            done, wrong = done + one, wrong + [f"seed {seed}: {each}" for each in bad]
    return done, wrong


@pytest.mark.parametrize("seed", range(12))
def test_nothing_is_told_as_done_that_went_beside_its_place(tmp_path: Path, seed: int) -> None:
    done, wrong = live(tmp_path / "crowd", seed, 20)
    assert wrong == []
    assert done >= 4  # it does not just refuse everything


@pytest.fixture
def crowd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Crowd:
    """Return a guest whose places in the memory are known, and all quiet."""
    paths = machine_paths(tmp_path, "m")
    paths.folder.mkdir()
    guest = Crowd(paths, Random(0))  # noqa: S311 - no secret
    monkeypatch.setattr("wintage.pointer.monotonic", guest.monotonic)
    assert click(guest, (400, 300))
    assert noted(guest) == {OWN, *COPIES}
    guest.buttons.clear()
    guest.searches = 0
    return guest


def noted(guest: Crowd) -> set[int]:
    known = json.loads((guest.paths.folder / KNOWN).read_text("utf-8"))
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
    assert not done or crowd.buttons == [("down", (402, 300)), ("up", (402, 300))]
    assert not done or every == 1  # a shorter one leaves no time for a click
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
            guest.pointer = place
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


@pytest.mark.parametrize("presses", [1, 2])
def test_a_pointer_that_is_taken_away_under_the_button_is_told(crowd: Crowd, presses: int) -> None:
    """A double click goes on: to see who is right takes moves, and they would make two of it."""
    Pointer(crowd, crowd.sleep).move_to((90, 60))
    sleep = meddling(crowd, 0.1, (19, 39), 1)
    with pytest.raises(NotClickedError, match="the button went down, but the pointer has not st"):
        press_at(cast("Vm", crowd), "left", sleep, double=presses == 2, at=(90, 60))
    crowd.rest()
    assert [what for what, _ in crowd.buttons] == ["down", "up"] * presses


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
def test_scratch_memory_that_a_button_overwrites_is_found_out(crowd: Crowd, presses: int) -> None:
    """Windows writes the place there at each move: half of what a search finds is of that kind."""
    for copy in crowd.copies[:3]:
        copy.scratch = True
    Pointer(crowd, crowd.sleep).move_to((402, 300))
    press_at(cast("Vm", crowd), "left", crowd.sleep, double=presses == 2, at=(402, 300))
    crowd.rest()
    assert crowd.buttons == [("down", (402, 300)), ("up", (402, 300))] * presses
    assert crowd.pointer == (402, 300)
    assert noted(crowd) == {OWN, *COPIES[3:]}
    assert crowd.searches == 0
    reports = crowd.reports  # now that they are known, no move is made for them
    press_at(cast("Vm", crowd), "left", crowd.sleep, double=presses == 2, at=(402, 300))
    assert crowd.reports == reports


def test_scratch_memory_does_not_call_off_a_drag(crowd: Crowd) -> None:
    for copy in crowd.copies[:3]:
        copy.scratch = True
    assert drag_it(crowd, (402, 300), (90, 60))
    crowd.rest()
    assert crowd.buttons == [("down", (402, 300)), ("up", (90, 60))]


def test_a_pointer_that_was_taken_away_is_not_taken_for_scratch_memory(crowd: Crowd) -> None:
    """All copies still say the place, and they hear of the moves that are to show who is right."""
    for copy in crowd.copies[:3]:
        copy.scratch = True
    Pointer(crowd, crowd.sleep).move_to((402, 300))
    sleep = crowd.sleep

    def away(seconds: float) -> None:
        sleep(seconds)
        if crowd.buttons == [("down", (402, 300))]:
            crowd.pointer = (405, 300)

    with pytest.raises(NotClickedError, match="has not stayed at 402,300"):
        press_at(cast("Vm", crowd), "left", away, double=False, at=(402, 300))
    assert noted(crowd) == {OWN, *COPIES}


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
