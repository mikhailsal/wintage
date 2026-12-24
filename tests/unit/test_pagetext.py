"""What the script in a page tells, put together: no browser here."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import pytest

from wintage.pagetext import WHOLE, PageText, Piece, answer_question, read_pages, script, script_tag

PART = 50  # letters


def escape(text: str) -> str:
    """Do what JavaScript's function does."""
    return "".join(
        letter
        if letter.isascii() and letter.isalnum()
        else f"%{ord(letter):02X}"
        if ord(letter) < 0x100
        else f"%u{ord(letter):04X}"
        for letter in text
    )


@dataclass(frozen=True)
class Told:
    """A page with some lines, one under another."""

    lines: tuple[str, ...]
    mark: str = "1000.5"
    count: int = 1
    top: bool = True
    corner: int = 100

    def requests(self) -> list[str]:
        """Return what the browser asks for, in several parts."""
        rows = [f"page\t{self.top:d}\t0\t{self.corner}\tTitle\thttp://a.test/"]
        for at, line in enumerate(self.lines):
            rows.append(f"text\t10\t{self.corner + 20 * at}\t100\t20\t{line}")
        whole = escape("\n".join(rows))
        parts = [whole[at : at + PART] for at in range(0, len(whole), PART)]
        head = f"/page?s={self.mark}&n={self.count}&of={len(parts)}"
        return [f"{head}&i={at}&d={part}" for at, part in enumerate(parts)]


def show(page: PageText, *lines: str, mark: str = "1000.5", count: int = 1) -> None:
    for url in Told(lines, mark, count).requests():
        page.take(url)


def texts(page: PageText) -> list[str]:
    return [piece.text for piece in page.pieces()]


def test_a_page_is_there_once_all_its_parts_are_in_any_order() -> None:
    page = PageText()
    first, *others = Told(("Привет, «ёлка» 100%", "b")).requests()
    for url in reversed(others):
        page.take(url)
    assert texts(page) == []
    page.take(first)
    assert [str(piece) for piece in page.pieces()] == [
        "10,100,100,20\ttext\tПривет, «ёлка» 100%",
        "10,120,100,20\ttext\tb",
    ]


def test_a_newer_state_of_a_page_takes_the_place_of_the_one_before() -> None:
    page = PageText()
    late = Told(("half told",)).requests()
    page.take(late[0])
    show(page, "new", count=2)
    assert texts(page) == ["new"]


def test_an_older_state_that_comes_late_is_left_out() -> None:
    page = PageText()
    show(page, "new", count=2)
    show(page, "old", count=1)
    assert texts(page) == ["new"]


def test_a_page_that_moves_is_told_of_until_its_new_places_come() -> None:
    page = PageText()
    show(page, "a")
    page.take("/page?s=1000.5&n=2&moved=1")
    page.take("/page?s=1000.5&n=1&moved=1")  # of a move before
    assert [each.moved for each in read_pages(answer_question(page, WHOLE)[1])] == [True]
    show(page, "a", count=2)
    page.take("/page?s=1000.5&n=2&moved=1")  # late
    assert [each.moved for each in page.pages()] == [False]


def test_a_frame_that_moves_is_there_once() -> None:
    page = PageText()
    for corner in (100, 300):
        for url in Told(("a",), count=corner, top=False, corner=corner).requests():
            page.take(url)
    assert [piece.region.y for piece in page.pieces()] == [300]


def test_parts_that_do_not_belong_together_are_left_out() -> None:
    page = PageText()
    for number, total in ((1, 2), (2, 3), (1, 2)):
        page.take(f"/page?s=1.1&n=1&i={number}&of={total}&d=x")
    assert texts(page) == []


def test_news_without_end_do_not_put_off_the_end_of_a_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    page = PageText()
    looks: list[str] = []

    def find(pattern: str) -> list[Piece]:
        looks.append(pattern)
        show(page, "news", count=len(looks))
        return []

    monkeypatch.setattr(page, "find", find)
    with pytest.raises(TimeoutError):
        page.wait_for("x", 0.05)


def test_matches_in_the_same_place_are_told_once() -> None:
    page = PageText()
    show(page, "aaaa")
    assert len(page.find("a")) == 1


def test_the_last_words_of_a_page_that_is_gone_are_left_out() -> None:
    page = PageText()
    show(page, "old", mark="1000.5")
    show(page, "new", mark="2000.5")
    show(page, "old again", mark="1000.5", count=2)
    assert texts(page) == ["new"]


def test_another_guest_whose_clock_is_behind_is_heard() -> None:
    page = PageText()
    show(page, "first guest", mark="2000.5")
    show(page, "second guest", mark="1000.5")
    assert texts(page) == ["second guest"]


def test_frames_are_added_to_their_page_and_go_with_it() -> None:
    page = PageText()
    frames = [
        Told((name,), f"1001.{at}", top=False, corner=100 + 50 * at) for at, name in enumerate("ab")
    ]
    for told in (frames[0], Told((), "1000.1"), frames[1]):  # a page may be told after its frame
        for url in told.requests():
            page.take(url)
    assert texts(page) == ["a", "b"]
    for url in Told(("c",), "1002.1", top=False, corner=150).requests():
        page.take(url)
    assert texts(page) == ["a", "c"]
    show(page, "next", mark="1003.1")
    assert texts(page) == ["next"]


@pytest.mark.parametrize(
    "url",
    [
        "/page",
        "/page?s=1000.5&n=1&i=0&of=1",
        "/page?s=x&n=1&i=0&of=1&d=page%091%090%090%09%09",
        "/page?s=1.5&n=1&i=1&of=1&d=page%091%090%090%09%09",
        "/page?s=1.5&n=1&i=0&of=99999&d=page%091%090%090%09%09",
        "/page?s=1.5&n=1&i=0&of=1&d=page%091%090%090%09%09%0Atext%09x",
        "/page?s=1.5&n=1&i=0&of=1&d=page%091%090%090%09%09%0Atext%09x%091%091%091%09a",
        "/page?s=1.5&n=1&i=0&of=1&d=page%091%090%090%09%09%0Atext%091%091%091%091%09a%090%2C1%2C2",
    ],
)
def test_nonsense_from_a_page_changes_nothing(url: str) -> None:
    page = PageText()
    show(page, "as it was")
    page.take(url)
    assert texts(page) == ["as it was"]


def one_line(page: PageText) -> None:
    """Show "Go to the shop" at 10,100, with the places of its words, and a piece off the screen."""
    row = "text\t10\t100\t140\t20\tGo to the shop\t0,10,3,40,6,60,10,90"
    rows = f"page\t1\t0\t100\tT\thttp://a.test/\n{row}\ntext\t-50\t0\t40\t20\tGo away"
    page.take(f"/page?s=1.1&n=1&i=0&of=1&d={escape(rows)}")


@pytest.mark.parametrize(
    ("pattern", "x", "width"),
    [("Go", 10, 30), ("the", 60, 30), ("o the", 40, 50), ("shop", 90, 60), ("^", 10, 140)],
)
def test_a_match_has_the_place_of_its_words(pattern: str, x: int, width: int) -> None:
    page = PageText()
    one_line(page)
    found = page.find(pattern)
    assert [(piece.region.x, piece.region.width) for piece in found] == [(x, width)]


def test_waiting_ends_when_the_text_comes() -> None:
    page = PageText()
    later = threading.Timer(0.05, one_line, [page])
    later.start()
    assert page.wait_for("shop", 10)[0].text == "Go to the shop"
    later.join()


def test_waiting_in_vain_tells_what_the_page_shows() -> None:
    page = PageText()
    one_line(page)
    with pytest.raises(TimeoutError, match="Go to the shop"):
        page.wait_for("cinema", 0.01)


def test_a_question_without_its_words_is_refused() -> None:
    assert answer_question(PageText(), "/page?find=x")[0] == 400


def test_the_script_is_plain_ascii_and_knows_whom_to_tell() -> None:
    assert b"http://a.test/page?" in script("a.test")
    assert b"{host}" not in script("a.test")
    assert 'src="http://a.test/page.js"' in script_tag("a.test")
