"""The web page in a guest's browser as a part of the text on its screen.

A page is drawn with fonts that nobody can read off the screen, but the proxy its browser goes
through knows its text and the places (see :mod:`wintage.pagetext`). So a machine remembers the
port of that proxy (the recipe ``ie-proxy`` tells it), and each time its screen is read, the lines
of the page are put among the others: a click, a wait or a search takes them like any text.

The proxy tells of a page a moment after it is drawn, and is not told that it is gone. So a line
counts only where the window on top is the one with the title of the page.
"""

from __future__ import annotations

import contextlib
import heapq
import http.client
import json
import re
from itertools import pairwise
from typing import TYPE_CHECKING

from wintage.image import Region
from wintage.pagetext import ANSWERS, WHOLE, Piece, read_pages
from wintage.screentext import ScreenText, TextLine
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from wintage.pagetext import Page
    from wintage.png import RgbImage
    from wintage.qemu import MachinePaths
    from wintage.vm import Vm

PROXY = "proxy.json"  # in the machine's folder: the port of the proxy its browser goes through
ANSWER_S = 5.0
HIGHEST_PORT = 65535
TITLE_CUT = 60  # Internet Explorer cuts a title of some 95 letters or more
EDGE = 2  # pixels: the frame of a button, the space under the letters of a link
MARKS = {
    ("checkbox", "on"): "[x]",
    ("checkbox", "off"): "[ ]",
    ("radio", "on"): "(*)",
    ("radio", "off"): "( )",
}
EMPTY = "[____]"  # a field with nothing in it
_SPACE = re.compile(r"\s+")
_NO_TWINS: Mapping[str, str] = {}  # a page tells its real letters; one object, as for one font


class NoProxyError(OSError):
    """Nobody answers at the port, or it is not a proxy of ours."""


def remember_proxy(paths: MachinePaths, port: int) -> None:
    """Write down which proxy the machine's browser goes through."""
    (paths.folder / PROXY).write_text(json.dumps(port), encoding="ascii")


def known_proxy(paths: MachinePaths) -> int | None:
    """Return the port of the machine's proxy, if one was told."""
    try:
        port = json.loads((paths.folder / PROXY).read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None
    return port if isinstance(port, int) and 0 < port <= HIGHEST_PORT else None


def ask_proxy(port: int, question: str, timeout: float = ANSWER_S) -> tuple[int, str]:
    """Ask the proxy about the page; return the status and the text of its answer."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", question)
        answer = connection.getresponse()
        text = answer.read().decode()
    except (OSError, http.client.HTTPException, UnicodeDecodeError) as error:
        raise NoProxyError(f"no `wintage proxy` answers at port {port}: {error}") from error
    finally:
        connection.close()
    if answer.getheader(ANSWERS) is None:
        raise NoProxyError(f"another program answers at port {port}")
    return answer.status, text


def with_page(vm: Vm, screen: ScreenText, frame: RgbImage) -> ScreenText:
    """Put the lines of the web page among those that were read off this frame."""
    port = known_proxy(vm.paths)
    if port is None:
        return screen
    pages: list[Page] = []
    with contextlib.suppress(NoProxyError, ValueError):  # it is not running; or an older one
        _status, told = ask_proxy(port, WHOLE)
        pages = read_pages(told)
    top = next((page for page in pages if page.is_top), None)
    if top is None:
        return screen
    try:
        front = vm.front(frame)
    except WindowsUnreadError:
        return screen
    codepage = vm.machine.windows_codepage

    def shows(x: int, y: int) -> bool:
        layer = front.layer_at(x, y)
        return (
            layer is not None
            and layer.inside is not None
            and layer.inside.contains(Region(x, y, 1, 1))
            and is_title_of(layer.title, top, codepage)
        )

    pieces = [piece for page in pages for piece in page.pieces]
    lines = [part for piece in pieces for part in _line(piece).pieces(shows)]
    return merged(screen, lines)


def is_title_of(title: str, page: Page, codepage: str) -> bool:
    """Tell whether a window with this title shows the page.

    The browser adds its own name, and cuts a long title. A letter that Windows does not have in
    its code page may be any other there. A page without a title is called by its address.
    """
    shown = _SPACE.sub(" ", title.rpartition(" - ")[0]).strip()
    name = _SPACE.sub(" ", page.title).strip() or page.url
    if len(shown) >= TITLE_CUT:
        name = name[: len(shown)]
    letters = (re.escape(char) if _has(codepage, char) else "." for char in name)
    return bool(shown) and re.fullmatch("".join(letters), shown) is not None


def _has(codepage: str, char: str) -> bool:
    try:
        char.encode(codepage)
    except UnicodeEncodeError:
        return False
    return True


def _line(piece: Piece) -> TextLine:
    """Write a piece of a page as a line of the screen."""
    text = MARKS.get((piece.kind, piece.text), piece.text) or EMPTY
    area = piece.region
    if min(area.width, area.height) > 4 * EDGE:
        side = 0 if piece.kind == "text" else EDGE  # its words have their own places
        area = Region(area.x + side, area.y + EDGE, area.width - 2 * side, area.height - 2 * EDGE)
    # Only where each word begins is known: its letters are taken to be equally wide.
    known = [
        (0, area.x),
        *(word for word in piece.words if 0 < word[0] < len(text)),
        (len(text), area.x + area.width),
    ]
    starts: list[int] = []
    for (at, x), (end, right) in pairwise(known):
        starts += [x + (right - x) * step // (end - at) for step in range(end - at)]
    return TextLine(text, area, tuple(starts[: len(text)]), _NO_TWINS, on_page=True)


def merged(screen: ScreenText, lines: Iterable[TextLine]) -> ScreenText:
    """Put lines of a page among the others, instead of what was read in the same places."""
    ours = sorted(lines, key=_place)
    areas = [line.region for line in ours]
    rest = [
        line
        for line in screen.lines
        if not any(area.contains(Region(*line.region.center, 1, 1)) for area in areas)
    ]
    return ScreenText(tuple(heapq.merge(rest, ours, key=lambda line: line.region.y)))


def _place(line: TextLine) -> tuple[int, int]:
    return line.region.y, line.region.x
