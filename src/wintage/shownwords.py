"""What the screens of a run's journal said: their lines, the highlighted ones, a search in them."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

from wintage.highlight import in_windows, is_highlighted
from wintage.image import Region
from wintage.journal import picture
from wintage.matching import spans, spans_in
from wintage.pagelink import NO_TWINS, merged
from wintage.screentext import ScreenText, TextLine
from wintage.vm import reader_of

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.journal import Shown
    from wintage.machine import Machine
    from wintage.png import RgbImage
    from wintage.qemu import MachinePaths


class UnreadScreenError(ValueError):
    """The picture of a screen cannot be read any more."""


@dataclass(frozen=True)
class Words:
    """The lines of a screen, and a search in it."""

    lines: tuple[str, ...] = ()
    contains: Callable[[str], bool] = lambda _pattern: False
    page: tuple[str, ...] = ()  # those of them that a web page told
    highlighted: tuple[str, ...] = ()  # the chosen lines of a menu or a list
    chosen: Callable[[str], bool] = lambda _pattern: False  # a search in these


def reader(machine: Machine, paths: MachinePaths) -> Callable[[Shown | None], Words]:
    """Return what reads the screens of this run's journal."""
    read: dict[bytes, ScreenText] = {}  # by a hash: the pictures would take a gigabyte

    def words(shown: Shown | None) -> Words:
        if shown is None:
            return Words()
        if shown.text is not None:
            return _of_text(shown.text, shown.highlighted)
        name = shown.picture or ""
        try:
            frame = picture(paths, name)  # one step often begins with the last screen of another
        except (OSError, ValueError) as error:
            raise UnreadScreenError(f"a picture of the journal cannot be read: {error}") from error
        key = sha256(f"{frame.width}x{frame.height} ".encode() + frame.pixels).digest()
        if key not in read:
            read[key] = reader_of(machine, paths).read(frame)
        return _of_screen(read[key], shown, frame)

    return words


def _of_text(text: str, highlighted: tuple[str, ...]) -> Words:
    return Words(
        tuple(text.splitlines()),
        lambda pattern: any(True for _ in spans(pattern, text)),
        highlighted=highlighted,
        chosen=lambda pattern: any(True for _ in spans_in(pattern, highlighted)),
    )


def _of_screen(screen: ScreenText, shown: Shown, frame: RgbImage) -> Words:
    lines = [
        TextLine(text, Region.parse(place), (), NO_TWINS, on_page=True)
        for place, text in shown.page
    ]
    whole = merged(screen, lines, lambda _x, _y: True)  # only what was to be seen was kept
    texts = tuple(text for _place, text in shown.page)
    front = shown.front()
    drawn = ScreenText(tuple(line for line in whole.lines if not line.on_page))
    return Words(
        tuple(whole.text().splitlines()),
        whole.contains,
        texts,
        tuple(line.text for line in in_windows(drawn, front, frame)) if front else (),
        lambda pattern: is_highlighted(pattern, drawn, front, frame),
    )
