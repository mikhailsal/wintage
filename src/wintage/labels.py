"""A click on a text that is only the label of a button beside it.

Some programs, setups of games above all, have small buttons with a picture and write the name of
each beside it. That name belongs to the window or is a static text, and neither takes clicks. The
click hits the very pixel it was sent to and nothing happens, as if it had been lost. So it is told
where the button is. Nothing is clicked instead: what was asked for is done.

Windows knows what lies at a place (:mod:`wintage.win9x`), and the screen tells the texts. A false
alarm is worse than none, so all of this must hold:

- the place is bare: of a dialog or of a window of the program's own making, with nothing but static
  texts and group boxes there, and the window takes clicks at all;
- what stands clearly nearest to the text, of all that the window holds, is a push button that can
  be pressed, no farther than half its height, in the same row or right above or below. Something
  else that may have this label must be some pixels farther;
- the button is as small as a picture, and no text is on it: it has no title, or only dots, or does
  not show it;
- no other text is nearer to the button, or as near on another side of it;
- a click in the middle of the button would reach it: that is on the screen, with nothing over it.

Windows is asked right after the click, which takes 20-65 ms and delays no button. It is told at
the end of the step, unless what was waited for has come, and only if all is still as it was: a
window that took the click by itself has another page by then. So after a click with no wait it is
looked at once more, half a second later.

It is only a note: whatever goes wrong with it, there is none. Nor does it ask the proxy of a web
page or search the memory for the windows. A machine that stands still between turns runs for that
first look, before the page can change, and stands still again when the note is made.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING

from wintage.cells import text_mode
from wintage.covering import LEFT, RIGHT
from wintage.image import Region, crop, diff_box
from wintage.pagelink import PageView
from wintage.screentext import ScreenText
from wintage.turns import stands_still
from wintage.win9x import (
    MENU,
    SHELL_MENU,
    STYLE_DISABLED,
    STYLE_VISIBLE,
    WindowsUnreadError,
    read_known,
)

if TYPE_CHECKING:
    from wintage.clicking import Aimed, Click
    from wintage.png import RgbImage
    from wintage.pointer import Place, Sleep
    from wintage.screentext import TextLine
    from wintage.vm import Vm
    from wintage.waiting import WaitSpec
    from wintage.win9x import Corners, Lists, Record, Tops

DEPTH_MAX = 32  # windows in windows; more means that the lists are broken
WIDEST = 2  # times its height: an icon is about as wide as high, a button with words is wider
CLEARLY = 4  # pixels: what is less far apart than that stands as near as the other
REACH, LINE = 400, 24  # pixels: a label is not wider, a line of it not higher
LATER_S = 0.5  # a window that took the click has drawn something else by then
STATIC, BUTTON = "Static", "Button"
# Windows' own windows with texts that do take clicks: tabs, bars, lists, fields, the shell, pages.
BUSY = (
    *("Sys", "msctls", "Toolbar", "ReBar", "Edit", "Rich", "List", "Combo", "Shell", "SHELL"),
    *("Internet Explorer", "HTML"),
)
TAKES_CLICKS = 0x100  # SS_NOTIFY, of a static text
# The kinds of a Button, in the lowest bits of its style.
KIND_BITS = 0x0F
GROUP_BOX = 7
PUSH_KINDS = (0, 1, 8, 11)  # plain, default, and two that the program draws
PICTURE_ONLY = 0x40 | 0x80  # BS_ICON and BS_BITMAP: the title is not drawn
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Control:
    """What lies in a window and takes clicks."""

    handle: int
    kind: str
    title: str
    region: Region
    style: int

    @property
    def small_button(self) -> bool:
        """Tell whether it is a push button no wider than one with a picture, and not grey."""
        return (
            self.kind == BUTTON
            and self.style & KIND_BITS in PUSH_KINDS
            and not self.style & STYLE_DISABLED
            and self.region.width <= WIDEST * self.region.height
        )

    def silent(self, label: str) -> bool:
        """Tell whether it shows no title of its own. One like the label is for blind people."""
        return not _plain(self.title) or bool(self.style & PICTURE_ONLY) or self.named(label)

    def named(self, label: str) -> bool:
        """Tell whether its title is the label."""
        return _plain(self.title) == _plain(label)


@dataclass(frozen=True)
class Bare:
    """A place where a window has nothing that takes clicks, but has a small button near."""

    place: Place
    inside: Region
    controls: tuple[Control, ...]


@dataclass(frozen=True)
class Missed:
    """A click on a bare place: what may have to be told of it at the end."""

    bare: Bare
    frame: RgbImage  # the last look before the button went down
    start: RgbImage  # the screen before the pointer went there: now it hides a letter
    screen: ScreenText | None  # the texts, if they were read


def look(vm: Vm, click: Click, aimed: Aimed, start: RgbImage) -> Missed | None:
    """Ask Windows what was clicked; None if that is nothing to speak of, or not known.

    ``start`` is the screen from before the pointer set out. It never raises for what it cannot
    read: the click is done, and that is what counts.
    """
    if click.button != "left" or click.drop is not None or not aimed.targets:
        return None
    target = aimed.targets[0]
    if target.on_page or target.in_cells:
        return None
    try:
        bare = read_known(vm, partial(_bare, target.place))
        if bare is None or text_mode(vm, aimed.frame):  # its windows are still in the memory
            return None
    except Exception:  # noqa: BLE001 - a lost machine is told by what comes next
        return None
    return Missed(bare, aimed.frame, start, target.screen)


def tell(vm: Vm, missed: Missed | None, now: RgbImage | None = None) -> str:
    """Say that a label was clicked and where its button is; nothing if it is not so, or no more."""
    if missed is None:
        return ""
    try:
        return _tell(vm, missed, now)
    except Exception:  # noqa: BLE001 - how the step went counts, and is told
        return ""


def tell_later(vm: Vm, missed: Missed | None, sleep: Sleep) -> str:
    """Say it after a click with no wait: the window may still be busy with that click."""
    told = tell(vm, missed)
    if not told:
        return ""
    try:
        if stands_still(vm):  # nothing would change
            return told
    except Exception:  # noqa: BLE001 - as above
        return ""
    sleep(LATER_S)
    return tell(vm, missed)


def unless_came(missed: Missed | None, wait: WaitSpec | None) -> Missed | None:
    """Forget a click if what it was for has come; ``wait`` is what has come, None if nothing has.

    A change proves nothing: a clock or a figure that walks makes one too. A text or a window does.
    """
    return None if wait is not None and wait.has_condition and not wait.change else missed


def log(vm: Vm, missed: Missed | None, sleep: Sleep) -> None:
    """Tell it to the log: pytest shows that with a test that fails."""
    if told := tell_later(vm, missed, sleep):
        _LOG.warning("%s", told)


def _tell(vm: Vm, missed: Missed, now: RgbImage | None) -> str:
    bare = read_known(vm, partial(_bare, missed.bare.place))
    if bare is None:
        return ""
    screen = missed.screen or vm.read_screen(missed.start, PageView())  # with no word of the proxy
    if not isinstance(screen, ScreenText):
        return ""
    spot = Region(*bare.place, 1, 1)
    label = next((line for line in screen.lines if line.region.contains(spot)), None)
    if label is None or not (missed.screen or _stayed(label.region, missed)):
        return ""
    if not _still_there(label.region, missed.frame, now or vm.frame()):
        return ""
    others = [
        line.region
        for line in screen.lines
        if line is not label and bare.inside.contains(Region(*line.region.center, 1, 1))
    ]
    button = _button_of(label, others, bare.controls)
    stood = {(each.handle, each.region) for each in missed.bare.controls}
    if button is None or (button.handle, button.region) not in stood:
        return ""
    return _words(label, button) if _can_be_clicked(vm, button, missed.frame) else ""


def _can_be_clicked(vm: Vm, button: Control, frame: RgbImage) -> bool:
    """Tell whether a click at the place that is told would reach the button."""
    x, y = button.region.center
    if not (0 <= x < frame.width and 0 <= y < frame.height):
        return False
    reached = read_known(vm, partial(_reached, (x, y)))
    return reached is not None and reached[0] == button.handle


def _stayed(label: Region, missed: Missed) -> bool:
    """Tell whether a text stood there until the click: it was read before the pointer set out.

    What the pointer may cover is left out. If nothing of the text is beside that, nobody knows.
    """
    left, right = missed.bare.place[0] - LEFT, missed.bare.place[0] + RIGHT
    parts = [
        replace(label, width=left - label.x),
        replace(label, x=right, width=label.x + label.width - right),
    ]
    seen = [part for part in parts if part.width > 0]
    return any(_drawn(missed.start, part) for part in seen) and not any(
        diff_box(missed.start, missed.frame, part) for part in seen
    )


def _drawn(frame: RgbImage, part: Region) -> bool:
    """Tell whether there is anything but one colour: the margin of a letter says nothing."""
    pixels = crop(frame, part).pixels
    return pixels != pixels[:3] * (len(pixels) // 3)


def _still_there(label: Region, before: RgbImage, now: RgbImage) -> bool:
    """Tell whether a text looks as it did, but for its lowest row: the pointer hangs from there."""
    if (now.width, now.height) != (before.width, before.height):
        return False
    part = replace(label, height=max(1, label.height - 1))
    return crop(now, part) == crop(before, part)


def _words(label: TextLine, button: Control) -> str:
    x, y = button.region.center
    side = _side(label.region, button.region)
    where = {"above": "below", "below": "above"}.get(side, "beside")
    title = "" if button.named(label.text) or not button.title else f" {button.title!r}"
    return (
        f"{label.text!r} is only a text, no part of a button; "
        f"a button{title} stands at {x},{y} {where} it"
    )


def _plain(title: str) -> str:
    """Return a title as it is compared: with no mark of a hot key, no dots at the end."""
    return title.replace("&", "").strip(" .:\r\n").casefold()


def _bare(place: Place, lists: Lists, tops: Tops) -> Bare | None:
    """Return the window at a place if nothing there takes the click, but a button near may."""
    reached = _reached(place, lists, tops)
    if reached is None:
        return None
    _, record, taking = reached
    if lists.kind(record).startswith((*BUSY, MENU, SHELL_MENU)):
        return None
    controls = tuple(_control(lists, at, child) for at, child in taking)
    near = any(each.small_button and _near(place, each.region) for each in controls)
    return Bare(place, _region(record.client), controls) if near else None


def _reached(place: Place, lists: Lists, tops: Tops) -> tuple[int, Record, Tops] | None:
    """Return the window that a click at a place reaches, with what in it takes clicks.

    None if it reaches none, or only the frame of one, or one that takes no clicks now.
    """
    handle, record = next(
        ((at, top) for at, top in tops if _shown(top) and _holds(top.corners, place)), (0, None)
    )
    if record is None:
        return None
    for _ in range(DEPTH_MAX):
        if record.style & STYLE_DISABLED or not _holds(record.client, place):
            return None
        children = [(at, child) for at, child in lists.children(handle) if _shown(child)]
        taking = [(at, child) for at, child in children if not _passes(lists, child)]
        inner = next(((at, each) for at, each in taking if _holds(each.corners, place)), None)
        if inner is None:
            return handle, record, taking
        handle, record = inner
    raise WindowsUnreadError("windows without end in each other")


def _shown(record: Record) -> bool:
    return bool(record.style & STYLE_VISIBLE)


def _holds(corners: Corners, place: Place) -> bool:
    left, top, right, bottom = corners
    return left <= place[0] < right and top <= place[1] < bottom


def _region(corners: Corners) -> Region:
    left, top, right, bottom = corners
    return Region(left, top, right - left, bottom - top)


def _passes(lists: Lists, record: Record) -> bool:
    """Tell whether a click goes through it to the window it lies in."""
    kind = lists.kind(record)
    if kind == STATIC:
        return not record.style & TAKES_CLICKS
    return kind == BUTTON and record.style & KIND_BITS == GROUP_BOX


def _control(lists: Lists, handle: int, record: Record) -> Control:
    title, region = lists.title(record), _region(record.corners)
    return Control(handle, lists.kind(record), title, region, record.style)


def _near(place: Place, button: Region) -> bool:
    """Tell whether a text at a place may belong to a button: else nobody needs to read it."""
    across, down = _apart(Region(*place, 1, 1), button)
    return across <= REACH and down <= button.height // 2 + LINE


def _apart(one: Region, other: Region) -> tuple[int, int]:
    """Return how many pixels are between two regions, across and down."""
    across = max(one.x - other.x - other.width, other.x - one.x - one.width, 0)
    down = max(one.y - other.y - other.height, other.y - one.y - one.height, 0)
    return across, down


def _gap(one: Region, other: Region) -> int:
    return max(_apart(one, other))


def _side(text: Region, button: Region) -> str:
    """Return on which side of a button a text stands; nothing if it is askew, or on it."""
    across, down = _apart(text, button)
    (x, y), (middle, row) = text.center, button.center
    if across and not down and button.y <= y < button.y + button.height:
        return "left" if x < middle else "right"
    if (
        down
        and not across
        and button.x <= x < button.x + button.width
        and text.x <= middle < text.x + text.width
    ):
        return "above" if y < row else "below"
    return ""


def _rivals(label: TextLine, control: Control) -> bool:
    """Tell whether a text may just as well be the label of this: a button with a title needs none.

    Nor is it that of something askew to it.
    """
    titled = control.kind == BUTTON and not control.silent(label.text)
    return not titled and 0 in _apart(label.region, control.region)


def _button_of(
    label: TextLine, others: list[Region], controls: tuple[Control, ...]
) -> Control | None:
    """Return the button that a text is the label of."""
    text = label.region
    near = sorted(controls, key=lambda each: _gap(text, each.region))
    button, gap = near[0], _gap(text, near[0].region)
    side = _side(text, button.region)
    if not (button.small_button and button.silent(label.text) and side):
        return None
    if gap > button.region.height // 2:
        return None
    for control in near[1:]:
        if _gap(text, control.region) < gap + (CLEARLY if _rivals(label, control) else 1):
            return None
    for other in others:
        distance = _gap(other, button.region)
        # On the same side it is another line of the label, and askew the label of something else.
        farther = {side: 0, "": 1}.get(_side(other, button.region), CLEARLY)
        if distance < gap + farther:
            return None
    return button
