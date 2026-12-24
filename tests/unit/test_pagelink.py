"""The lines of a web page among those of the screen: a real proxy, but no browser."""

from __future__ import annotations

import contextlib
import http.server
import json
import threading
from typing import TYPE_CHECKING, cast

import pytest

from wintage.front import Front, Layer
from wintage.image import Region
from wintage.machine import parse_machine
from wintage.pagelink import (
    PROXY,
    NoProxyError,
    ask_proxy,
    is_title_of,
    known_proxy,
    look_at_page,
    remember_proxy,
)
from wintage.pagetext import ANSWERS, WHOLE, Page, read_pages
from wintage.png import RgbImage
from wintage.qemu import MachinePaths
from wintage.screentext import ScreenText, TextLine
from wintage.webproxy import WebProxy
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from wintage.vm import Vm

FRAME = RgbImage(1, 1, b"\0\0\0")
WINDOW, INSIDE = Region(0, 0, 400, 400), Region(0, 50, 400, 350)
BROWSER = Layer(WINDOW, INSIDE, active=True, title="Home - Microsoft Internet Explorer")
TITLE = TextLine("Home", Region(5, 5, 24, 13), (5, 11, 17, 23))
ROWS = (
    "text\t10\t100\t90\t20\tLog in now\t0,10,4,46,7,64",
    "text\t10\t140\t80\t20\tHelp\t0,10",
    "checkbox\t10\t180\t16\t16\ton",
    "radio\t40\t180\t16\t16\toff",
    "text\t70\t180\t60\t20\ton\t0,70",
    "submit\t10\t220\t60\t24\tSend",
    "password\t10\t260\t60\t24\t",
)


class Guest:
    """What reading a page needs of a machine."""

    def __init__(self, folder: Path, *layers: Layer) -> None:
        self.paths = MachinePaths(folder)
        self.machine = parse_machine("m", {"qemu": {}, "screen": {"codepage": "cp866"}})
        self.layers = layers

    def front(self, _frame: RgbImage) -> Front:
        if not self.layers:
            raise WindowsUnreadError("not Windows")
        return Front(None, None, self.layers)

    def read(self, *others: TextLine) -> ScreenText:
        return look_at_page(cast("Vm", self), FRAME).on(ScreenText((TITLE, *others)))


@pytest.fixture
def proxy() -> Iterator[WebProxy]:
    with WebProxy() as running:
        head = "page\t1\t0\t50\tHome\thttp://a.test/"
        told = "%0A".join([head, *ROWS]).replace("\t", "%09").replace(" ", "%20")
        running.page.take(f"/page?s=1000.5&n=1&i=0&of=1&d={told}")
        yield running


@pytest.fixture
def guest(tmp_path: Path, proxy: WebProxy) -> Guest:
    remember_proxy(MachinePaths(tmp_path), proxy.port)
    return Guest(tmp_path, BROWSER)


def test_the_page_stands_among_the_lines_of_the_screen(guest: Guest) -> None:
    below = TextLine("Done", Region(5, 390, 24, 9), (5, 11, 17, 23))
    texts = guest.read(below).text().splitlines()
    assert texts == ["Home", "Log in now", "Help", "[x]", "( )", "on", "Send", "[____]", "Done"]


def test_a_match_has_the_place_of_its_words(guest: Guest) -> None:
    (found,) = guest.read().find("in")
    assert found.line.on_page
    assert found.region == Region(46, 102, 12, 16)
    (letters,) = guest.read().find("og")
    assert (letters.region.x, letters.region.width) == (19, 18)  # as if all were equally wide


def test_what_was_read_where_the_page_has_a_text_is_left_out(guest: Guest) -> None:
    read = TextLine("Lcg in ncw", Region(11, 103, 88, 13), tuple(range(11, 21)))
    assert "Lcg" not in guest.read(read).text()


def test_another_window_covers_the_page(guest: Guest) -> None:
    box = Layer(Region(40, 90, 200, 200), None, active=True, title="Microsoft Internet Explorer")
    guest.layers = (box, BROWSER)
    texts = guest.read().text().splitlines()
    assert texts == ["Home", "Log", "H", "[x]", "Se", "[__"]


def test_what_lies_over_the_edge_of_a_page_text_keeps_its_own(guest: Guest) -> None:
    """A click goes to the lowest row of a text: a button half covered there is not to be seen."""
    menu = Layer(Region(10, 60, 100, 44), None, active=True)
    low = Layer(Region(10, 236, 100, 20), None, active=True)
    guest.layers = (menu, low, BROWSER)
    entry = TextLine("Open", Region(20, 90, 24, 13), (20, 26, 32, 38))
    texts = guest.read(entry).text().splitlines()
    assert texts == ["Home", "Open", "Help", "[x]", "( )", "on", "[____]"]


def test_a_wide_button_with_its_middle_covered_is_not_whole(guest: Guest, proxy: WebProxy) -> None:
    page = "page%091%090%0950%09Home%09http://a.test/"
    button = "submit%0950%09100%09200%0924%09OK"
    proxy.page.take(f"/page?s=2000.5&n=1&i=0&of=1&d={page}%0A{button}")
    assert guest.read().text().splitlines() == ["Home", "OK"]
    guest.layers = (Layer(Region(115, 90, 60, 40), None, active=True), BROWSER)
    assert guest.read().text() == "Home"


def test_lines_at_the_same_height_go_from_left_to_right(guest: Guest) -> None:
    right = TextLine("Done", Region(200, 142, 24, 13), (200, 206, 212, 218))
    assert "Help\nDone" in guest.read(right).text()


def test_a_page_that_has_moved_says_so(guest: Guest, proxy: WebProxy) -> None:
    assert not guest.read().find("Help")[0].line.moved
    proxy.page.take("/page?s=1000.5&n=2&moved=1")
    assert guest.read().find("Help")[0].line.moved


class Endless(http.server.BaseHTTPRequestHandler):
    over = threading.Event()

    def do_GET(self) -> None:
        self.send_response(200)
        if self.path == "/ours":
            self.send_header(ANSWERS, "1")
        self.end_headers()
        with contextlib.suppress(OSError):
            while not self.over.wait(0.01):
                self.wfile.write(b"x")

    def log_message(self, *args: object) -> None:
        """Say nothing."""


def test_a_program_that_never_ends_its_answer_is_left_alone(tmp_path: Path) -> None:
    guest = Guest(tmp_path, BROWSER)
    Endless.over.clear()
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Endless) as server:
        server.daemon_threads = False  # they end with the server: none is left to other tests
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            remember_proxy(guest.paths, server.server_address[1])
            assert guest.read().text() == "Home"
            with pytest.raises(NoProxyError, match="does not end"):
                ask_proxy(server.server_address[1], "/ours", 1)
        finally:
            Endless.over.set()
            server.shutdown()


@pytest.mark.parametrize(
    "layers",
    [
        (),
        (Layer(WINDOW, None, active=True, title=BROWSER.title),),
        (Layer(WINDOW, INSIDE, active=True, title="Homework - Microsoft Internet Explorer"),),
        (Layer(WINDOW, INSIDE, active=True, title="Home"),),
        (Layer(Region(0, 0, 400, 60), INSIDE, active=True, title=BROWSER.title),),
    ],
)
def test_a_page_that_is_not_seen_adds_nothing(guest: Guest, layers: tuple[Layer, ...]) -> None:
    guest.layers = layers
    assert guest.read().text() == "Home"


def test_without_its_proxy_a_screen_is_as_it_was(tmp_path: Path) -> None:
    guest = Guest(tmp_path, BROWSER)
    assert guest.read().text() == "Home"  # none was told
    with WebProxy() as proxy:
        remember_proxy(guest.paths, proxy.port)
        assert guest.read().text() == "Home"  # no page yet
    assert guest.read().text() == "Home"  # it runs no more
    with pytest.raises(NoProxyError, match=f"at port {proxy.port}"):
        ask_proxy(proxy.port, WHOLE)


@pytest.mark.parametrize("told", ["", "0", "70000", '"8118"', "[8118]", "é"])
def test_a_damaged_note_of_the_port_is_none(tmp_path: Path, told: str) -> None:
    (tmp_path / PROXY).write_text(told, encoding="utf-8")
    assert known_proxy(MachinePaths(tmp_path)) is None


PAGE = {"url": "u", "title": "t", "is_top": True, "mark": "1.1", "corner": [0, 0], "moved": False}
NO_TITLE = json.dumps([{**PAGE, "title": None, "pieces": []}])
NO_PLACE = json.dumps(
    [{**PAGE, "pieces": [{"kind": "text", "text": "a", "words": [], "region": 1}]}]
)


@pytest.mark.parametrize(
    "told", ["", "x", "[1]", NO_TITLE, NO_PLACE, '[{"url": "a"}]', "10,2,3,4\ttext\ta"]
)
def test_the_answer_of_something_else_is_refused(told: str) -> None:
    with pytest.raises(ValueError, match=r"not the pages of a proxy|Expecting value|Extra data"):
        read_pages(told)


LONG = "Очень длинный заголовок " * 8


@pytest.mark.parametrize(
    ("window", "title", "same"),
    [
        ("Home - Microsoft Internet Explorer", "Home", True),
        ("Home - Microsoft Internet Explorer", " Home ", True),
        ("Home - Microsoft Internet Explorer", "Home page", False),
        ("a - b - Microsoft Internet Explorer", "a  - b", True),
        ("Cafe O - Microsoft Internet Explorer", "Café ☺", True),
        ("Cafe O - Microsoft Internet Explorer", "Cafä ☺☺", False),
        ("Home - Notepad", "Home", False),
        ("Home - Microsoft Internet Explorer provided by A - B", "Home", True),
        (LONG[:61] + " - Microsoft Internet Explorer", LONG, False),
        (LONG[:95] + " - Microsoft Internet Explorer", LONG, True),
        (LONG[:50] + " - Microsoft Internet Explorer", LONG, False),
        ("http://a.test/x - Microsoft Internet Explorer", "", True),
        ("http://a.test/y - Microsoft Internet Explorer", "", False),
        ("Home", "Home", False),
        ("", "", False),
    ],
)
def test_a_window_is_known_by_the_title_of_its_page(window: str, title: str, *, same: bool) -> None:
    page = Page("http://a.test/x", title, is_top=True, mark="1.1", corner=(0, 0), pieces=())
    assert is_title_of(window, page, "cp1251") == same
