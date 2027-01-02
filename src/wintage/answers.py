"""What a picture after an input shows: the program's answer, or not yet.

A program draws the button pressed, or Windows an hourglass for the pointer, and only then it does
what was asked. If that takes a while, the screen has changed and stands still, and is the old one
all the same. Who takes it for the answer clicks once more, and orders two for one.

Nobody can tell a button drawn pressed from a checkbox that was clicked: both change a little
of the screen. So nothing is waited for because of that. It is said what changed, that the
click is done, and how to see more.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from wintage.clicking import NO_BUTTON
from wintage.image import diff_box

if TYPE_CHECKING:
    from wintage.acting import Step
    from wintage.png import RgbImage

# A button, or an icon that is chosen and the one that was before it, or a tooltip that goes, change
# no more rows of the screen than such a part of them. A box around two icons may be far higher.
LITTLE = 8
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
    if not _ends_with_click(step):
        return where
    if box is None:
        return f"{where}. {DONE}"
    if step.doubt:
        return f"{where}, but that may not come from the click. {DONE}"
    if _rows(before, after) * LITTLE <= after.height:
        pressed = "perhaps just a button drawn pressed, with the answer still to come"
        return f"{where}, and only a little: {pressed}. {DONE}"
    return where


def _ends_with_click(step: Step) -> bool:
    """Tell whether a click is the last of the input: no drag, no mere move, nothing typed after."""
    if step.click is None or step.click.button == NO_BUTTON or step.click.drop:
        return False
    return not (step.wheel or step.text or step.keys)


def _rows(before: RgbImage, after: RgbImage) -> int:
    """Count the rows of pixels that differ: all of them in a new video mode."""
    if (before.width, before.height) != (after.width, after.height):
        return after.height
    row = after.width * 3
    return sum(
        before.pixels[at : at + row] != after.pixels[at : at + row]
        for at in range(0, len(after.pixels), row)
    )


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
