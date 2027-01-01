"""The moves of a turn as they are written: what they mean, and what is refused."""

from __future__ import annotations

import pytest

from wintage.moves import DOUBLE_S, DRAG_S, KEYS_AFTER_S, PRESS_S, Mouse, Move
from wintage.turns import Turn


@pytest.mark.parametrize(
    ("written", "move"),
    [
        ("click@300,200", Move((), PRESS_S, Mouse(((300, 200),), button="left"))),
        (" left-Click@300, 200:0.5 ", Move((), 0.5, Mouse(((300, 200),), button="left"))),
        ("right-click@0,0", Move((), PRESS_S, Mouse(((0, 0),), button="right"))),
        ("double-click@5,6", Move((), DOUBLE_S, Mouse(((5, 6),), button="left", double=True))),
        ("click:2", Move((), 2, Mouse(button="left"))),
        ("double-right-click", Move((), DOUBLE_S, Mouse(button="right", double=True))),
        ("move@799,300:1", Move((), 1, Mouse(((799, 300),)))),
        ("drag@1,2..3,4", Move((), DRAG_S, Mouse(((1, 2), (3, 4)), button="left"))),
        ("drag@100,90..+20,-30:1", Move((), 1, Mouse(((100, 90), (120, 60)), button="left"))),
        ("drag@100,90..0,-30", Move((), DRAG_S, Mouse(((100, 90), (100, 60)), button="left"))),
        (
            "right-drag@1,2..3,4..5,6",
            Move((), DRAG_S, Mouse(((1, 2), (3, 4), (5, 6)), None, "right")),
        ),
        ("aim@+40,0", Move((), PRESS_S, Mouse(way=(40, 0)))),
        ("click-aim@-40,+5:0.3", Move((), 0.3, Mouse(way=(-40, 5), button="left"))),
    ],
)
def test_the_mouse_has_its_own_words(written: str, move: Move) -> None:
    assert Move.parse(written) == move


@pytest.mark.parametrize(
    ("written", "keys", "button"),
    [
        ("shift-click@1,1", ("shift",), "left"),
        ("ctrl-shift-right-click@1,1", ("ctrl", "shift"), "right"),
        ("w-right-click-aim@+1,0", ("w",), "right"),
        ("right-aim@+1,0", ("right",), None),  # the arrow: a button is called a click
        ("right-right-click@1,1", ("right",), "right"),
        ("left-right-click@1,1", ("left",), "right"),
        ("up-move@1,1", ("up",), None),
        ("shift-right-left-click@1,1", ("shift", "right"), "left"),  # the arrow, and shift
        ("right-shift-left-click@1,1", ("right", "shift"), "left"),
        ("right-a-click@1,1", ("right", "a"), "left"),
        ("right-shift-aim@+1,0", ("right", "shift"), None),
    ],
)
def test_keys_are_down_with_the_mouse(
    written: str, keys: tuple[str, ...], button: str | None
) -> None:
    move = Move.parse(written)
    assert move.mouse is not None
    assert (move.keys, move.mouse.button) == (keys, button)
    # A program looks whether shift is down when it gets to the button, maybe after it went up.
    assert move.lasts == move.seconds + (KEYS_AFTER_S if button else 0)


@pytest.mark.parametrize(
    ("written", "words"),
    [
        ("@300,200", "what is the mouse to do"),
        ("300,200", "300,200"),
        ("right@300,200", r"is it right-click@300,200\?"),
        ("shift-double@3,2", r"is it shift-double-click@3,2\?"),
        ("clik@300,200", "what is the mouse to do"),
        ("click@OK", "click@300,200"),
        ("click@300", "click@300,200"),
        ("click@+40,0", r"aim@\+40,0"),  # pixels or units? from where?
        ("move@-1,5", r"aim@\+40,0"),
        ("click@1,2..3,4", "click@300,200"),
        ("click@1,2:0", "bad move"),
        ("click@1,2:61", "bad move"),
        ("click@1,2:", "bad move"),
        ("double-click@1,2:0.5", "its own time"),
        ("move", "move@"),
        ("drag", "drag@"),
        ("drag:1", "drag@"),
        ("drag@1,2", "drag@"),
        ("drag@1,2..", "drag@"),
        ("drag@+1,+2..3,4", "drag@"),
        ("drag@1,2..3,4..+5,+5", "drag@"),  # from the start, or from the last place?
        ("drag@100,100..+20,30", "drag@"),
        ("drag@10,10..-20,+5", "outside the screen"),
        ("double-drag@1,2..3,4", "drag@"),
        ("aim", "aim@"),
        ("aim@40,0", "with its sign"),
        ("aim@+40,5", "with its sign"),
        ("aim@0,0", "with its sign"),
        ("aim@+2001,0", "2000 units at most"),
        ("click-move@1,2", "move@"),
        ("nokey-click@1,2", "no key 'nokey'"),
        ("ф-click@1,2", "keyboard layout"),
        ("-click@3,3", "what is the - for"),
        ("--click@3,3", "what is the - for"),
        ("shift--click", "what is the - for"),
        ("-aim@+1,0", "what is the - for"),
        ("click@3,3:1_0", "bad move"),
        ("up:1_0", "bad move"),
        ("click@3,3:\uff11", "bad move"),  # a full-width 1
        ("up:\uff11", "bad move"),
        ("click@\uff13,3", "click@300,200"),
        ("aim@+\uff13,0", "with its sign"),
    ],
)
def test_what_is_unclear_is_refused(written: str, words: str) -> None:
    with pytest.raises(ValueError, match=words):
        Turn(("up", written))


@pytest.mark.parametrize(
    ("written", "button", "arrow"),
    [
        ("right-shift-click@3,4", "shift-right-click@3,4", "shift-right-left-click@3,4"),
        ("left-ctrl-click", "ctrl-left-click", "ctrl-left-left-click"),
        (
            "ctrl-Right-alt-drag@1,2..3,4:1",
            "ctrl-alt-right-drag@1,2..3,4",
            "ctrl-alt-right-left-drag@1,2..3,4",
        ),
        (
            "right-shift-double-click@3,4",
            "shift-right-double-click@3,4",
            "shift-right-left-double-click@3,4",
        ),
        (
            "right-shift-click-aim@+4,0",
            "shift-right-click-aim@+4,0",
            "shift-right-left-click-aim@+4,0",
        ),
    ],
)
def test_the_right_button_or_the_right_arrow_with_shift(
    written: str, button: str, arrow: str
) -> None:
    """It was a left click with the arrow held: the message names both, and both can be read."""
    with pytest.raises(ValueError, match="button meant") as refused:
        Turn((written,))
    assert f": {button}. With the " in str(refused.value)
    assert str(refused.value).endswith(f": {arrow}")
    side = "left" if "left" in button else "right"
    meant, other = Move.parse(button), Move.parse(arrow)
    assert meant.mouse
    assert other.mouse
    assert (meant.mouse.button, side in meant.keys) == (side, False)
    assert (other.mouse.button, side in other.keys) == ("left", True)


def test_seconds_are_written_as_before() -> None:
    written = {"up:.5": 0.5, "up:2.": 2, "up:5e-1": 0.5, "click: 0.5": 0.5}
    assert [Move.parse(each).seconds for each in written] == list(written.values())


def test_the_mouse_counts_for_the_longest_turn() -> None:
    with pytest.raises(ValueError, match="60 s at most"):
        Turn(("click@1,1:30", "up:30", "click"))
