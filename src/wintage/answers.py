"""What a picture after an input shows: the program's answer, or not yet.

A program draws the button pressed, or Windows an hourglass for the pointer, and only then it does
what was asked. If that takes a while, the screen has changed and stands still, and is the old one
all the same. Who takes it for the answer clicks once more, and orders two for one.

Nobody can tell a button drawn pressed from a checkbox that was clicked: both change a small place
where the click went. So nothing is waited for because of that. It is said what changed, that the
click is done, and how to see more.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from wintage.clicking import NO_BUTTON
from wintage.image import Region, diff_box

if TYPE_CHECKING:
    from wintage.acting import Step
    from wintage.png import RgbImage

LOW = 8  # a button, an icon or a line of a menu is no higher than such a part of the screen
DONE = (
    "The click is done, do not repeat it: wait for what should come, or let some time pass "
    "(with a `turn` if the machine stands still) and look again"
)


def told_rest(step: Step, before: RgbImage, after: RgbImage | None) -> str:
    """Say what differs once the screen has come to rest after an input with no wait.

    ``before`` is the last look before the button went down. Where the click was the last of the
    input, it is also said if that may not be its answer.
    """
    if after is None:
        return ""
    box = diff_box(before, after)
    where = f"; it differs in {box}" if box else "; it is as it was before"
    if step.place is None:
        return where
    if box is None:
        return f"{where}. {DONE}"
    if step.doubt:
        return f"{where}, but that may not come from the click. {DONE}"
    if box.contains(Region(*step.place, 1, 1)) and box.height * LOW <= after.height:
        pressed = "perhaps just the button drawn pressed, with the answer still to come"
        return f"{where}, only where the click went: {pressed}. {DONE}"
    return where


def told_still(step: Step, name: str) -> str:
    """Say that a machine between turns has stopped right after an input, before any answer."""
    clicked = "the pointer is there"
    if step.click and step.click.button != NO_BUTTON:
        clicked = "the click is done"
    parts = (
        (step.click, clicked),
        (step.wheel, "the wheel is turned"),
        (step.text, "the text is typed"),
        (step.keys, "the keys are pressed"),
    )
    done = ", ".join(words for given, words in parts if given)
    return (
        f"{done}: do not repeat it. The machine stands still again since then, so the program may "
        f"not have answered yet: `turn {name} :0.3` (or longer) lets it go on to its answer"
    )
