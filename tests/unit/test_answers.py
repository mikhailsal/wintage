"""What is said of a picture that may be too early for the answer of the program."""

from __future__ import annotations

import pytest
from test_hover import ALWAYS, ITEM, NEXT, Guest, act, drawn

from wintage.acting import Step
from wintage.answers import AGAIN, DONE, told_nothing, told_rest, told_still
from wintage.clicking import Click, Drop
from wintage.image import Region, diff_box
from wintage.png import RgbImage
from wintage.waiting import WaitSpec

BUTTON = (12, 12, 24, 7)  # drawn pressed, where the click goes; the screen is 60 pixels high
REST = "the screen changed and came to rest"


def pressed(walks: float = 0) -> Guest:
    return Guest(lag=99, does=BUTTON, late=0, walks=walks)


def test_a_button_drawn_pressed_is_not_told_as_the_answer() -> None:
    """The next screen comes more than a second later: the picture is still that of the old one."""
    outcome = act(pressed(), Step(click=ITEM))
    assert outcome.ok
    assert outcome.frame == drawn([BUTTON])
    assert outcome.message.startswith(f"{REST}; it differs in {Region(*BUTTON)}, and only a")
    assert outcome.message.endswith(DONE)


def test_nor_is_it_waited_for_any_longer() -> None:
    small, large = pressed(), Guest(lag=99, late=0)
    for guest in (small, large):
        act(guest, Step(click=ITEM))
    assert small.t == large.t


def test_a_new_screen_is_told_with_its_place_alone() -> None:
    outcome = act(Guest(lag=99, late=0), Step(click=ITEM))
    assert outcome.message == f"{REST}; it differs in {Region(*NEXT)}"


def test_where_something_moved_before_the_click_a_change_proves_nothing() -> None:
    outcome = act(Guest(lag=99, late=0, walks=2), Step(click=ITEM))
    assert outcome.message.startswith(f"{REST}; it differs in ")
    assert f", but that may not come from the click. {DONE} (" in outcome.message
    assert outcome.message.endswith("changed before the click too)")


def test_a_screen_that_never_rests_proves_nothing_either() -> None:
    outcome = act(pressed(walks=ALWAYS), Step(click=ITEM))
    assert "has not come to rest" in outcome.message
    assert DONE in outcome.message


def test_what_is_gone_again_is_no_answer() -> None:
    outcome = act(Guest(lag=99, late=0, lasts=0.5), Step(click=ITEM))
    assert outcome.message == f"{REST}; it is as it was before. {DONE}"


@pytest.mark.parametrize(
    "step",
    [
        Step(keys=("ret",)),
        Step(click=ITEM, keys=("ret",)),
        Step(click=Click(at=(20, 15), drop=Drop(at=(90, 50)))),
    ],
)
def test_only_a_click_that_ends_the_input_has_a_button_to_draw_pressed(step: Step) -> None:
    assert act(pressed(), step).message == f"{REST}; it differs in {Region(*BUTTON)}"


def test_what_a_mere_move_lights_up_is_its_result() -> None:
    move = Step(click=Click(at=(20, 15), button="none"))
    before, after = drawn([]), drawn([BUTTON])
    assert DONE in told_rest(Step(click=ITEM), before, after)
    assert told_rest(move, before, after) == f"; it differs in {Region(*BUTTON)}"


def test_a_wait_of_its_own_is_told_as_before() -> None:
    outcome = act(pressed(), Step(click=ITEM, wait=WaitSpec(change=True, timeout=5)))
    assert outcome.message.startswith("a change: seen after 0.0 s, in 12,12,24,7")
    assert DONE not in outcome.message


@pytest.mark.parametrize(
    ("boxes", "told"),
    [
        ([(12, 12, 24, 15)], True),  # 360 of 7200 pixels, a twentieth
        ([(12, 12, 24, 15), (0, 0, 1, 1)], False),  # a menu, a window
        ([(12, 2, 24, 7), (12, 50, 24, 7)], True),  # the icon chosen before is no longer so
        ([(40, 30, 60, 6)], True),  # a tooltip that went with the click
    ],
)
def test_a_change_of_a_few_pixels_may_be_no_answer(
    boxes: list[tuple[int, int, int, int]], *, told: bool
) -> None:
    assert (DONE in told_rest(Step(click=ITEM), drawn([]), drawn(boxes))) == told


def test_a_screen_of_another_size_is_a_change() -> None:
    other = told_rest(Step(click=ITEM), drawn([]), RgbImage(4, 2, bytes(24)))
    assert other.startswith("; it differs in ")
    assert DONE not in other


@pytest.mark.parametrize(
    ("step", "done"),
    [
        (Step(click=ITEM), "the click is done"),
        (Step(click=Click(at=(1, 2), button="none")), "the pointer is there"),
        (Step(click=Click(at=(1, 2), drop=Drop(at=(90, 50)))), "the drag is done"),
        (Step(wheel=-2), "the wheel is turned"),
        (Step("x", ("ret",), click=ITEM), "the click is done, the text is typed, the keys are"),
    ],
)
def test_a_machine_between_turns_says_what_is_done_and_how_to_see_more(
    step: Step, done: str
) -> None:
    told = told_still(step, "win95@sc")
    assert told.startswith(done)
    assert ": do not repeat it." in told
    assert "`turn win95@sc :0.3` (or longer; with the same --host, if you gave one)" in told


@pytest.mark.parametrize(
    ("step", "done"),
    [
        (Step(click=ITEM), "The click is done"),
        (Step(click=ITEM, wait=WaitSpec(stable=1, timeout=5)), "The click is done"),
        (Step(click=Click(at=(20, 15), drop=Drop(at=(90, 50)))), "The drag is done"),
        (Step(keys=("ret",)), "The keys are pressed"),
    ],
)
def test_nothing_changed_is_no_reason_to_do_it_again(step: Step, done: str) -> None:
    """A program that takes six seconds to draw anything has not missed the click."""
    message = act(Guest(lag=99, late=6), step).message
    assert message == f"NOTHING CHANGED on the screen in 5 s after the input. {done}, {AGAIN}"


def test_to_point_at_a_thing_mostly_changes_nothing() -> None:
    assert told_nothing(Step(click=Click(at=(20, 15), button="none"))) == ""


def test_where_nothing_has_changed_the_picture_shows_that() -> None:
    told = 0
    for hundredths in range(450, 560, 5):
        guest = Guest(lag=99, late=hundredths / 100)
        guest.cost = 0.1
        outcome = act(guest, Step(click=ITEM))
        if outcome.message.startswith("NOTHING CHANGED"):
            told += 1
            assert outcome.changed is None, hundredths
    assert told


class Late(Guest):
    """Shows something else once it has been stopped."""

    then: RgbImage

    def _shown(self) -> RgbImage:
        return self.then if self.did and self.state == "paused" else super()._shown()


@pytest.mark.parametrize("wait", [None, WaitSpec(change=True, stable=1, timeout=9)])
@pytest.mark.parametrize("then", [RgbImage(80, 40, bytes(9600)), drawn([]), drawn([NEXT])])
def test_the_words_the_change_and_the_picture_belong_together(
    then: RgbImage, wait: WaitSpec | None
) -> None:
    """Some time goes by from the last look to the stop, and a new video mode may come in it."""
    guest = Late(lag=99, late=0)
    guest.then, guest.state = then, "paused"
    outcome = act(guest, Step(click=ITEM, wait=wait))
    assert outcome.frame == then
    assert outcome.changed == diff_box(drawn([]), then)
    since = diff_box(drawn([NEXT]), then)
    words = f"; since that look the screen has changed in {since}" if since else str(Region(*NEXT))
    assert outcome.message.endswith(f"{words}; the machine stands still again")


def test_a_change_of_one_colour_alone_counts() -> None:
    before = RgbImage(40, 1, bytes(120))
    green = RgbImage(40, 1, bytes((0, 255, 0)) * 3 + bytes(111))  # 3 of 40 pixels
    assert DONE not in told_rest(Step(click=ITEM), before, green)
    green = RgbImage(40, 1, bytes((0, 255, 0)) * 2 + bytes(114))
    assert DONE in told_rest(Step(click=ITEM), before, green)
