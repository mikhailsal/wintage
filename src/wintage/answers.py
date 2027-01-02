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

# So small a part of all pixels may be no answer. Measured in Windows 98: 0.2 % for a button drawn
# pressed, 3.5 % for two icons (one chosen, one no longer) and a tooltip that went, 7.5 % for a
# small menu. In a game's menus a new screen was 35 % and more.
LITTLE = 20
AGAIN = (
    "do not repeat it: wait for what should come, or let some time pass "
    "(with a `turn` if the machine stands still) and look again"
)
DONE = f"The click is done, {AGAIN}"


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
    if _changed(before, after) * LITTLE <= after.width * after.height:
        pressed = "perhaps just a button drawn pressed, with the answer still to come"
        return f"{where}, and only a little: {pressed}. {DONE}"
    return where


def _ends_with_click(step: Step) -> bool:
    """Tell whether a click is the last of the input: no drag, no mere move, nothing typed after."""
    if step.click is None or step.click.button == NO_BUTTON or step.click.drop:
        return False
    return not _after_click(step)


def _changed(before: RgbImage, after: RgbImage) -> int:
    """Count the pixels that differ: all of them in a new video mode."""
    pixels = after.width * after.height
    if (before.width, before.height) != (after.width, after.height):
        return pixels
    differing = 0
    for colour in range(3):  # as one long number each: that takes some milliseconds
        old, new = before.pixels[colour::3], after.pixels[colour::3]
        differing |= int.from_bytes(old, "big") ^ int.from_bytes(new, "big")
    return pixels - differing.to_bytes(pixels, "big").count(0)


def told_nothing(step: Step) -> str:
    """Say that an input is done though nothing has changed: a slow program may still answer."""
    if step.click and step.click.button == NO_BUTTON and not _after_click(step):
        return ""  # to point at a thing mostly changes nothing
    done = _what_is_done(step)
    return f". {done[0].upper()}{done[1:]}, {AGAIN}"


def told_still(step: Step, name: str, loose: str = "") -> str:
    """Say that a machine between turns has stopped right after an input, before any answer.

    ``loose`` tells why it has not (``turns.runs_on``).
    """
    done = f"{_what_is_done(step)}: do not repeat it."
    if loose:
        return f"{done} {loose}"
    return (
        f"{done} The machine stands still again since then, so the program may not have answered "
        f"yet: `turn {name} :0.3` (or longer; with the same --host, if you gave one) lets it go on "
        "to its answer"
    )


def told_since(told: RgbImage | None, now: RgbImage | None) -> str:
    """Say where the screen has changed since the look that a message is about."""
    box = diff_box(told, now) if told and now else None
    return f"since that look the screen has changed in {box}" if box else ""


def _after_click(step: Step) -> bool:
    return bool(step.wheel or step.text or step.keys)


def _what_is_done(step: Step) -> str:
    clicked = "the click is done"
    if step.click and step.click.button == NO_BUTTON:
        clicked = "the pointer is there"
    elif step.click and step.click.drop:
        clicked = "the drag is done"
    parts = (
        (step.click, clicked),
        (step.wheel, "the wheel is turned"),
        (step.text, "the text is typed"),
        (step.keys, "the keys are pressed"),
    )
    return ", ".join(words for given, words in parts if given)
