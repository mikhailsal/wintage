"""The draft of a recipe: what is suggested, what is joined, and that it is a valid recipe."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from wintage import matching
from wintage.acting import Step
from wintage.clicking import Click, Drop
from wintage.draft import draft as draft_of_run
from wintage.draft import new_texts, write_draft
from wintage.fontfiles import FontsMissingError
from wintage.image import Region
from wintage.journal import Entry, Shown, step_fields
from wintage.png import RgbImage, encode_png
from wintage.qemu import MachinePaths
from wintage.recipe import parse_recipe
from wintage.screentext import ScreenText, TextLine
from wintage.shownwords import UnreadScreenError, Words
from wintage.typist import NOTHING_DONE, OLD_NOTHING_DONE
from wintage.waiting import WaitSpec

if TYPE_CHECKING:
    from wintage.machine import Machine

NO_LETTER = "\N{REPLACEMENT CHARACTER}"


def words(shown: Shown | None) -> Words:
    text = (shown.text if shown else None) or ""
    lines = tuple(text.splitlines())
    page = tuple(line for _place, line in shown.page) if shown else ()
    chosen = shown.highlighted if shown else ()
    return Words(
        (*lines, *page),
        lambda pattern: re.search(pattern, text) is not None,
        page,
        chosen,
        lambda pattern: any(re.search(pattern, line) for line in chosen),
    )


def entry(did: dict[str, object], before: str = "", after: str = "", failed: str = "") -> Entry:
    return Entry(did, not failed, failed or "done", Shown(before), Shown(after))


def draft(*entries: Entry) -> tuple[str, list[dict[str, Any]]]:
    """Write the draft; return it and its steps, after a check that it is a recipe."""
    text = write_draft("m@r", entries, words)
    data = tomllib.loads(text)
    parse_recipe("draft", data, Path())
    return text, data["step"]


def test_a_step_that_knew_what_to_wait_for_stays_as_it_is() -> None:
    did: dict[str, object] = {
        "type": "dir\n",
        "keys": ["ret"],
        "until_text": r"C:\\>",
        "timeout": 9.0,
    }
    text, steps = draft(entry(did, "old", "C:\\>"))
    assert steps == [did]
    assert "[[step]]\ntype" in text  # nothing to say about it


@pytest.mark.parametrize("name", ["until_window", "until_highlighted"])
def test_a_window_or_a_highlighted_line_is_enough_to_wait_for(name: str) -> None:
    did: dict[str, object] = {"keys": ["ret"], name: r"^\{a} C:\\"}
    _, steps = draft(entry(did, "Old", "New text"))
    assert parse_recipe("r", {"about": "a", "step": steps}, Path()).steps[0].wait is not None
    assert steps == [{"keys": ["ret"], name: r"^\{{a}} C:\\"}]  # not a place for a parameter
    pressed: dict[str, object] = {"keys": ["ret"], "stable": 1.0, "region": "0,0,1,1"}
    _, steps = draft(entry(pressed), entry({name: "a"}))
    assert steps == [{**pressed, name: "a"}]


def test_a_text_that_was_there_before_the_input_is_doubted() -> None:
    did: dict[str, object] = {"keys": ["ret"], "until_text": "Ready"}
    assert "proves nothing" in draft(entry(did, "Ready", "Ready"))[0]
    look: dict[str, object] = {"until_text": "Ready"}
    assert "proves nothing" not in draft(entry(look, "Ready", "Ready"))[0]


@pytest.mark.parametrize("did", [{}, {"stable": 2.0}, {"until_change": True, "region": "0,0,1,1"}])
def test_a_step_without_a_text_gets_one_that_is_new(did: dict[str, object]) -> None:
    text, (step,) = draft(entry({"keys": ["ret"], **did}, "Old\nPage", "Old\nNew (1)\nMore\nPage"))
    assert step["until_text"] == r"New \(1\)"
    assert step.get("stable") == did.get("stable")
    assert "Others: | More" in text


def test_without_a_new_text_there_is_still_something_to_wait_for() -> None:
    text, steps = draft(
        entry({"type": " "}, "Same", "Same"), entry({"keys": ["a"], "until_change": True})
    )
    assert steps == [{"type": " ", "stable": 1}, {"keys": ["a"], "until_change": True}]
    assert "No new text came" in text


def test_a_wait_that_failed_is_not_kept() -> None:
    did: dict[str, object] = {"keys": ["ret"], "until_text": "never", "timeout": 1.0}
    text, (step,) = draft(entry(did, "", "Error 5", failed="TIMEOUT: never\nseen"))
    assert step == {"keys": ["ret"], "until_text": "Error 5"}
    assert "# This failed: TIMEOUT: never seen" in text


def test_a_look_after_an_input_becomes_its_wait() -> None:
    _, steps = draft(
        entry({"keys": ["ret"]}, "", "Loading"),
        entry({}, "Loading", "Loading more"),  # only looked
        entry({"until_text": "Done", "timeout": 90.0}, "Loading", "Done"),
        entry({"until_text": "Idle"}, "Done", "Idle"),  # a second one is a step of its own
        entry({"until_text": "never"}, "Idle", "Idle", failed="TIMEOUT"),
    )
    assert steps == [{"keys": ["ret"], "until_text": "Done", "timeout": 90}, {"until_text": "Idle"}]


@pytest.mark.parametrize(
    ("did", "look", "joined"),
    [
        (
            {"stable": 1.0, "fail_text": "denied", "timeout": 90.0},
            {"until_text": "Ready"},
            {"until_text": "Ready", "stable": 1, "fail_text": "denied", "timeout": 90},
        ),
        (
            {"stable": 5.0},
            {"until_text": "Ready", "stable": 1.0},
            {"until_text": "Ready", "stable": 5},
        ),
        (
            {"stable": 1.0, "region": "0,0,1,1"},
            {"until_text": "Ready", "timeout": 5.0},
            {"until_text": "Ready", "stable": 1, "region": "0,0,1,1"},
        ),
        (
            {"until_change": True, "region": "0,0,1,1", "fail_text": "a"},
            {"until_text": "Ready", "stable": 3.0, "fail_text": "a"},
            {"until_text": "Ready", "stable": 3, "fail_text": "a"},
        ),
    ],
)
def test_a_joined_step_keeps_what_it_watched_for(
    did: dict[str, object], look: dict[str, object], joined: dict[str, object]
) -> None:
    _, steps = draft(entry({"keys": ["ret"], **did}), entry(look))
    assert steps == [{"keys": ["ret"], **joined}]


def test_a_wait_that_failed_leaves_nothing_to_the_next_look() -> None:
    did: dict[str, object] = {"keys": ["ret"], "stable": 1.0, "fail_text": "denied"}
    _, steps = draft(entry(did, failed="FAILURE SEEN"), entry({"until_text": "Ready"}))
    assert steps == [{"keys": ["ret"], "until_text": "Ready"}]


@pytest.mark.parametrize(
    ("did", "look"),
    [
        ({"until_change": True, "fail_text": "Error"}, {"until_text": "Ready"}),  # no input
        (
            {"keys": ["ret"], "stable": 1.0, "fail_text": "denied"},
            {"until_text": "Ready", "fail_text": "lost"},
        ),
        (
            {"keys": ["ret"], "stable": 1.0, "region": "0,0,1,1"},
            {"until_change": True, "region": "2,2,1,1"},
        ),
        (
            {"keys": ["ret"], "stable": 5.0, "region": "0,0,1,1"},
            {"stable": 1.0, "region": "2,2,1,1"},
        ),
        ({"keys": ["ret"], "until_change": True}, {"until_change": True}),
    ],
)
def test_waits_that_do_not_fit_together_stay_two(
    did: dict[str, object], look: dict[str, object]
) -> None:
    _, steps = draft(entry(did), entry(look))
    assert steps == [did, look]


def test_a_picture_that_is_gone_is_not_waited_for(tmp_path: Path) -> None:
    kept, broken = tmp_path / "kept.png", tmp_path / "broken.png"
    kept.write_bytes(encode_png(RgbImage(1, 1, b"abc")))
    broken.write_text("not a picture")
    for file in (broken, tmp_path / "gone.png", tmp_path / "\udcff.png"):
        did: dict[str, object] = {"keys": ["a"], "until_image": str(file), "region": "0,0,9,9"}
        text, (step,) = draft(entry(did, "", "New text"))
        assert step == {"keys": ["a"], "until_text": "New text"}
        assert "The picture it waited for cannot be used" in text
        text.encode()
    look: dict[str, object] = {"until_image": str(kept), "region": "0,0,9,9"}
    assert draft(entry(look))[1] == [look]


@pytest.mark.parametrize(
    ("pattern", "found", "not_found"),
    [
        (r"^\N{space}$", " ", "x"),
        (r"^\\N{space}$", r"\N{space}", " "),
        ("^(\ud800|OK)$", "OK", "ud800"),
        ("^\\\ud800$", "\ud800", r"\ud800"),
    ],
)
def test_a_pattern_toml_cannot_hold_is_written_in_another_way(
    pattern: str, found: str, not_found: str
) -> None:
    text, (step, _) = draft(entry({"until_text": pattern}), entry({"keys": ["a"]}, failed=pattern))
    text.encode()
    (filled, _) = parse_recipe("r", {"about": "a", "step": [step, step]}, Path()).fill({})
    assert filled.wait is not None
    assert filled.wait.text is not None
    assert re.search(filled.wait.text, found)
    assert not re.search(filled.wait.text, not_found)


def test_the_last_look_shows_what_came() -> None:
    _, (step,) = draft(entry({"keys": ["ret"]}, "", ""), entry({}, "", "Slow window"))
    assert step["until_text"] == "Slow window"


def seen(window: str | None, *lines: str) -> Shown:
    """Show a graphics screen, whose words come from the fake reader below."""
    return Shown(picture="\n".join(lines), window=window)


def drafted(*entries: Entry) -> tuple[str, list[dict[str, Any]]]:
    """Write a draft of graphics screens."""

    def read(shown: Shown | None) -> Words:
        text = (shown.picture or shown.text if shown else None) or ""
        return Words(tuple(text.splitlines()), lambda pattern: re.search(pattern, text) is not None)

    text = write_draft("m@r", entries, read)
    data = tomllib.loads(text)
    parse_recipe("draft", data, Path())
    return text, data["step"]


def went(did: dict[str, object], before: Shown, after: Shown) -> Entry:
    return Entry(did, ok=True, message="", before=before, after=after)


def test_a_new_active_window_is_the_first_thing_to_wait_for() -> None:
    old, new = seen("Program Manager", "Start"), seen("Save (1)", "Start", "File name:")
    text, (step,) = drafted(went({"keys": ["ctrl-s"], "until_change": True}, old, new))
    assert step == {"keys": ["ctrl-s"], "until_window": r"^Save \(1\)$", "stable": 1}
    assert "the window that came. New texts: | File name:" in text
    region = {"stable": 3.0, "region": "0,0,1,1"}
    _, (step,) = drafted(went({"keys": ["a"], **region}, old, new))
    assert step == {"keys": ["a"], **region, "until_window": r"^Save \(1\)$"}
    _, (step, _) = drafted(went({"keys": ["a"]}, old, old), went({"keys": ["b"]}, new, new))
    assert step["until_window"] == r"^Save \(1\)$"  # it came late
    asked: dict[str, object] = {"keys": ["a"], "until_change": True, "timeout": 0.5}
    _, (step,) = drafted(went(asked, old, new))
    assert (step["stable"], step["timeout"]) == (1, 1.5)  # stillness takes its own time
    _, (step, _) = drafted(
        went({"keys": ["a"]}, old, seen("Loading")), went({"keys": []}, new, new)
    )
    assert step["until_window"] == r"^Save \(1\)$"  # after another one had gone by
    dos = Shown("Ready to play")
    _, (step, _) = drafted(
        went({"keys": ["a"]}, old, seen("Starting", "Please wait")), went({"keys": []}, dos, dos)
    )
    assert step == {"keys": ["a"], "until_text": "Ready to play"}  # before a full-screen program
    dos = Shown("C:\\>")  # nothing in it is worth a wait, but that window is gone all the same
    _, (step, _) = drafted(
        went({"keys": ["a"]}, old, seen("Starting", "Please wait")), went({"keys": []}, dos, dos)
    )
    assert step == {"keys": ["a"], "stable": 1}
    _, (step,) = drafted(went({"keys": ["ret"]}, Shown("C:\\>win"), new))
    assert "until_window" in step  # DOS has no windows


@pytest.mark.parametrize(
    ("before", "after", "failure"),
    [
        ("Editor", "Editor", "x"),  # a menu, perhaps
        (None, "Editor", "x"),  # it may have been there
        ("Editor", None, "x"),
        ("Editor", "", "x"),
        ("Editor", f"Sa{NO_LETTER}e", "x"),
        ("Editor", "Error 5", "^Error"),
        ("Clock 12:30", "Clock 12:31", "x"),
    ],
)
def test_a_window_that_is_not_known_to_be_new_is_not_waited_for(
    before: str | None, after: str | None, failure: str
) -> None:
    did: dict[str, object] = {"keys": ["f10"], "fail_text": failure}
    _, (step,) = drafted(went(did, seen(before, "Text"), seen(after, "Text", "Open file")))
    assert (step.get("until_window"), step["until_text"]) == (None, "Open file")


def menu(chosen: str, *lines: str, window: str | None = None) -> Shown:
    """Show a menu with one line or more chosen."""
    return Shown("\n".join(lines), window=window, highlighted=tuple(chosen.split("|")))


def walked(before: Shown, after: Shown, **did: object) -> dict[str, Any]:
    _, (step,) = draft(went({"keys": ["down"], **did}, before, after))
    return step


def test_an_arrow_key_is_followed_by_the_line_it_highlights() -> None:
    old, new = menu("Open", "Open", "Exit (1)"), menu("Exit (1)", "Open", "Exit (1)")
    assert walked(old, new) == {"keys": ["down"], "until_highlighted": r"^Exit \(1\)$"}
    assert walked(old, menu("Exit (1)", "New text"), until_change=True) == walked(old, new)
    _, (step, _) = draft(went({"keys": ["down"]}, old, old), went({"keys": ["ret"]}, new, new))
    assert step["until_highlighted"] == r"^Exit \(1\)$"  # it came late
    long = "word " * 20
    assert walked(old, menu(long)) == {"keys": ["down"], "until_highlighted": "^" + long[:59]}


@pytest.mark.parametrize(
    ("chosen", "did"),
    [
        ("Open", {}),  # it was the chosen one before
        ("Exit|Open", {}),  # which of them?
        (f"E{NO_LETTER}it", {}),
        ("12", {}),
        ("Exit", {"keys": ["down", "ret"]}),
        ("Exit", {"fail_text": "^Exit"}),
    ],
)
def test_a_line_that_proves_nothing_is_not_suggested(chosen: str, did: dict[str, object]) -> None:
    step = walked(menu("Open", "Open"), menu(chosen, "Open", "Some text"), **did)
    assert step["until_text"] == "Some text"


def test_the_key_that_walks_may_have_another_name() -> None:
    for key in ("Down", "pagedown"):
        step = walked(menu("Open", "Open"), menu("Exit", "Open"), keys=[key])
        assert step == {"keys": [key], "until_highlighted": "^Exit$"}


def test_a_change_elsewhere_is_still_waited_for_after_an_arrow_key() -> None:
    preview: dict[str, object] = {"until_change": True, "region": "9,9,5,5"}
    step = walked(menu("Open", "Open", "Exit"), menu("Exit", "Open", "Exit"), **preview)
    assert step == {"keys": ["down"], **preview}


def test_a_new_text_of_a_web_page_is_better_than_a_highlighted_line() -> None:
    new = Shown("Exit", highlighted=("Exit",), page=(("1,2,3,4", "Hello"),))
    text, (step,) = draft(went({"keys": ["down"]}, menu("Open", "Open"), new))
    assert step == {"keys": ["down"], "until_text": "Hello"}
    assert "Others: | Exit" in text


def test_other_new_texts_are_told_beside_a_highlighted_line() -> None:
    old, new = menu("Open", "Open"), menu("Exit", "Open", "Exit", "Leaves the program")
    text, _ = draft(went({"keys": ["down"]}, old, new))
    assert "highlighted. New texts: | Leaves the program\n" in text


def test_a_highlighted_line_is_doubted_if_it_was_there() -> None:
    old = menu("Open", "Open", "Exit")
    for line, text, doubts in (("Open", None, 1), ("Open", "Exit", 2), ("Exit", "Open", 0)):
        did: dict[str, object] = {
            "keys": ["f1"],
            "until_highlighted": line,
            **({"until_text": text} if text else {}),
        }
        assert draft(went(did, old, old))[0].count("proves nothing") == doubts


def test_a_new_text_of_a_web_page_is_better_than_its_window() -> None:
    old = Shown("Shop", page=(("1,2,3,4", "Log in"),), window="Shop")
    new = Shown("Welcome", page=(("1,2,3,4", "Hello, Bob"),), window="Welcome")
    _, (step,) = draft(went({"click": "Log in"}, old, new))
    assert step == {"click": "Log in", "until_text": "Hello, Bob"}


@pytest.mark.parametrize("error", [FontsMissingError("no fonts"), UnreadScreenError("cut off")])
@pytest.mark.parametrize("lost", ["before", "after"])
def test_a_screen_that_cannot_be_read_does_not_stop_the_draft(error: Exception, lost: str) -> None:
    shown = {"before": menu("Open", "Open"), "after": menu("Exit", "Exit")}

    def words(asked: Shown | None) -> Words:
        if asked is shown[lost]:
            raise error
        return Words(("Exit",), highlighted=("Exit",)) if asked else Words()

    text = write_draft("m@r", [went({"keys": ["down"]}, shown["before"], shown["after"])], words)
    assert tomllib.loads(text)["step"] == [{"keys": ["down"], "stable": 1}]


def test_a_window_is_suggested_though_the_screen_cannot_be_read() -> None:
    def unread(_shown: Shown | None) -> Words:
        raise FontsMissingError("no fonts")

    text = write_draft("m@r", [went({"keys": ["a"]}, seen("Old"), seen("New"))], unread)
    assert tomllib.loads(text)["step"] == [{"keys": ["a"], "until_window": "^New$", "stable": 1}]


@pytest.mark.parametrize(
    ("waits", "doubts"),
    [
        ({"until_window": "^Save"}, 1),
        ({"until_window": "^Save", "until_text": "File"}, 2),
        ({"until_window": "^Save", "until_text": "Folder"}, 0),  # one of them is new
        ({"until_window": "^Open", "until_text": "File"}, 0),
        ({"until_window": "^Save", "until_highlighted": "File"}, 0),  # the line is not known
    ],
)
def test_a_window_that_was_active_before_the_input_is_doubted(
    waits: dict[str, object], doubts: int
) -> None:
    before = seen("Save as", "File name:")
    text, _ = drafted(went({"keys": ["ret"], **waits}, before, before))
    assert text.count("proves nothing") == doubts
    for unknown in (None, ""):
        old = seen(unknown, "File name:")
        text, _ = drafted(went({"keys": ["ret"], **waits, "until_window": ".*"}, old, before))
        assert "This window" not in text


def page(title: str, *lines: str) -> Shown:
    return Shown(title, page=tuple(("1,2,3,4", line) for line in lines))


@pytest.mark.parametrize("late", [False, True])
def test_a_text_of_the_new_page_is_better_than_its_title(*, late: bool) -> None:
    """It comes after the title, and may come after the end of the step."""
    old, new = page("Shop", "Log in", "Help"), page("Welcome", "Help", "Hello, Bob")
    seen = page("Welcome") if late else new
    steps = [
        Entry({"click": "Log in"}, ok=True, message="", before=old, after=seen),
        Entry({"keys": ["f1"]}, ok=True, message="", before=new, after=new),
    ]
    text, (first, second) = draft(*steps)
    assert first["until_text"] == "Hello, Bob"
    assert "Others: | Welcome" in text
    assert "until_text" not in second


def test_a_page_seen_when_an_input_was_refused_or_a_look_failed_is_known() -> None:
    old, title, new = page("Shop"), page("Welcome"), page("Welcome", "Your orders")
    click: dict[str, object] = {"click": "Your orders"}
    went = Entry({"click": "Log in"}, ok=True, message="", before=old, after=title)
    refused = Entry(click, ok=False, message="NOT CLICKED: no", before=title, after=title)
    clicked = Entry(click, ok=True, message="", before=new, after=new)
    _, (first, _second) = draft(went, refused, clicked)
    assert first["until_text"] == "Your orders"
    doubt = Entry(click, ok=False, message="CLICK IN DOUBT: it went down", before=new, after=new)
    assert len(draft(went, doubt)[1]) == 2  # something may have come of it
    broken = Entry({"until_text": "x"}, ok=False, message="", before=new, after=None)
    _, (first,) = draft(went, broken)
    assert first["until_text"] == "Your orders"


def test_a_text_of_the_title_or_of_a_failure_is_not_the_first_choice() -> None:
    did: dict[str, object] = {"keys": ["ret"], "fail_text": "Error"}
    after = page("Welcome - Browser", "Error 5", "Welcome", "Your orders")
    text, (step,) = draft(Entry(did, ok=False, message="", before=page("Shop"), after=after))
    assert step["until_text"] == "Your orders"
    assert "Others: | Welcome | Welcome - Browser\n" in text


def test_a_text_that_only_looks_new_is_not_suggested() -> None:
    """A Cyrillic letter on the picture passes for the Latin one of the page."""
    twins = Words(("Сервис",), lambda pattern: pattern == "Cервис")
    new = page("", "Cервис", "Welcome")

    def read(shown: Shown | None) -> Words:
        return words(shown) if shown is new else twins

    done = Entry({"keys": ["ret"]}, ok=True, message="", before=Shown("old"), after=new)
    text = write_draft("m@r", [done], read)
    assert tomllib.loads(text)["step"][0]["until_text"] == "Welcome"


def test_an_unread_screen_after_the_step_does_not_take_its_text_away() -> None:
    def read(shown: Shown | None) -> Words:
        if shown is not None and shown.picture:
            raise FontsMissingError("run `wintage fonts m`")
        return words(shown)

    logo = Shown(picture="0.png")
    steps = [
        entry({"keys": ["ret"]}, "", "Starting Windows"),
        Entry({"stable": 1.0}, ok=False, message="", before=logo, after=None),
    ]
    text = write_draft("m@r", steps, read)
    assert tomllib.loads(text)["step"] == [{"keys": ["ret"], "until_text": "Starting Windows"}]


def test_what_came_after_a_later_look_is_not_mixed_in() -> None:
    _, steps = draft(
        entry({"keys": ["ret"]}, "", ""),
        entry({}, "Too early", "Slow window"),
        entry({"keys": ["f1"]}, "Slow window", "Help"),
    )
    assert [step["until_text"] for step in steps] == ["Slow window", "Help"]


def test_the_page_of_a_picture_is_read_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blot = TextLine("Blot", Region(12, 12, 20, 8), (12, 17, 22, 27))

    class Reader:
        def read(self, _frame: RgbImage) -> ScreenText:
            return ScreenText((blot,))

    monkeypatch.setattr("wintage.shownwords.reader_of", lambda *_given: Reader())
    (tmp_path / "journal").mkdir()
    (tmp_path / "journal" / "0.png").write_bytes(encode_png(RgbImage(1, 1, b"abc")))
    shown = {"text": None, "picture": "0.png"}
    told = {**shown, "page": [["10,10,80,20", "Welcome (1)"]]}
    line = {"did": {"keys": ["ret"]}, "ok": True, "message": "", "before": shown, "after": told}
    file = tmp_path / "journal" / "steps.jsonl"
    file.write_text(json.dumps(line) + "\n", encoding="utf-8")
    text = draft_of_run("m@r", cast("Machine", None), MachinePaths(tmp_path))
    assert tomllib.loads(text)["step"] == [{"keys": ["ret"], "until_text": r"Welcome \(1\)"}]


@pytest.mark.parametrize(
    ("known_before", "page", "suggested"),
    [
        (True, [], {"until_highlighted": "^Exit$"}),
        (False, [], {"stable": 1}),  # it may have been chosen before the key
        (True, [["0,2,4,2", "Open"]], {"stable": 1}),  # a page lies there: no choice of Windows
    ],
)
def test_the_highlighted_line_of_a_picture_is_found_where_the_windows_were(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    page: list[list[str]],
    suggested: dict[str, object],
    *,
    known_before: bool,
) -> None:
    lines = [
        TextLine(word, Region(0, y, 4, 2), (0, 1, 2, 3)) for word, y in (("Open", 0), ("Exit", 2))
    ]
    monkeypatch.setattr(
        "wintage.shownwords.reader_of",
        lambda *_given: type("Reader", (), {"read": lambda *_: ScreenText(tuple(lines))})(),
    )
    (tmp_path / "journal").mkdir()
    white, blue = b"\xff\xff\xff" * 8, b"\0\0\x80" * 8
    for name, pixels in (("0.png", blue + white), ("1.png", white + blue)):
        (tmp_path / "journal" / name).write_bytes(encode_png(RgbImage(4, 4, pixels)))
    known = {"text": None, "window": "", "layers": [["0,0,4,4", "0,0,4,4", True]]}
    before, after = ({**known, "picture": name, "page": page} for name in ("0.png", "1.png"))
    if not known_before:
        before = {**before, "layers": []}
    line = {"did": {"keys": ["down"]}, "ok": True, "message": "", "before": before, "after": after}
    file = tmp_path / "journal" / "steps.jsonl"
    file.write_text(json.dumps(line) + "\n", encoding="utf-8")
    text = draft_of_run("m@r", cast("Machine", None), MachinePaths(tmp_path))
    assert tomllib.loads(text)["step"] == [{"keys": ["down"], **suggested}]


def test_a_played_recipe_is_a_remark() -> None:
    played: dict[str, object] = {"play": "ie-open", "params": {"url": "a\nb"}}
    text, steps = draft(entry(played), entry({"until_text": "x"}))
    assert "# Here ie-open url=a b was played" in text
    assert steps == [{"until_text": "x"}]


def test_a_boot_in_between_parts_an_input_from_a_look() -> None:
    off = entry({"keys": ["ret"]}, "Shut down?")
    text, steps = draft(off, entry({"up": "again"}), entry({"until_text": "Start"}))
    assert "# Here the machine had stopped, and `wintage up` booted it again" in text
    assert steps[-1] == {"until_text": "Start"}


def test_files_that_were_put_are_a_remark() -> None:
    given, back = entry({"put": ["/a/x.exe", "/b"]}), entry({"put": []}, failed="no files")
    text, steps = draft(given, entry({"until_text": "x"}), back)
    assert "# Here `wintage put` gave the guest /a/x.exe /b. No step" in text
    assert "# Here `wintage put --back` was called in vain. No step" in text
    assert steps == [{"until_text": "x"}]


@pytest.mark.parametrize(
    "ending", ["", NOTHING_DONE, OLD_NOTHING_DONE, f"{NOTHING_DONE}, then MACHINE STOPPED"]
)
def test_input_that_was_refused_whole_is_no_step(ending: str) -> None:
    did: dict[str, object] = {"type": "dir", "keys": ["alt-ф"]}
    message = "NOT TYPED: 'alt-ф': no layout" + ending
    _text, steps = draft(entry(did, failed=message), entry({"until_text": "x"}))
    assert len(steps) == 1  # the look after an input becomes its wait
    assert ("type" in steps[0]) is not bool(ending)


def test_a_refused_step_of_a_recipe_does_not_take_the_recipe_away() -> None:
    played: dict[str, object] = {"play": "r", "params": {}}
    refused = entry(played, failed=f"step 2 failed: NOT TYPED: a menu is open{NOTHING_DONE}")
    text, steps = draft(entry({"keys": ["ret"]}), refused, entry({"until_text": "x"}))
    assert "# Here r failed" in text
    assert len(steps) == 2  # the wait belongs to the recipe, not to the keys before it


def test_keys_that_met_a_silent_machine_are_pressed_once() -> None:
    failed = "MACHINE STOPPED OR HUNG: QEMU does not answer" + NOTHING_DONE
    _text, steps = draft(entry({"keys": ["ret"]}, failed=failed), entry({"keys": ["ret"]}))
    assert [step["keys"] for step in steps] == [["ret"]]


@pytest.mark.parametrize("entries", [[], [entry({})], [entry({"play": "ie-open", "params": {}})]])
def test_without_a_step_there_is_no_draft(entries: list[Entry]) -> None:
    with pytest.raises(ValueError, match="no step to write down in m@r"):
        write_draft("m@r", entries, words)


def test_a_pattern_that_never_ends_does_not_stop_the_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.5)
    did = {"keys": ["ret"], "until_text": "OK|(a+)+$"}
    line = {"did": did, "ok": True, "message": "", "before": {"text": "a" * 40 + "!"}}
    (tmp_path / "journal").mkdir()
    file = tmp_path / "journal" / "steps.jsonl"
    file.write_text(json.dumps({**line, "after": {"text": "OK"}}) + "\n", encoding="utf-8")
    text = draft_of_run("m@r", cast("Machine", None), MachinePaths(tmp_path))
    assert tomllib.loads(text)["step"] == [did]


def test_what_was_typed_comes_back_exactly() -> None:
    typed = "{name} {{x}} 'a' \"b\" \\n \t\n"
    _, (step,) = draft(entry({"type": typed, "until_text": "a{2}'{x}"}))
    data = {"about": "a", "step": [step]}
    (filled,) = parse_recipe("r", data, Path()).fill({})
    assert filled.text == typed
    assert filled.wait is not None
    assert filled.wait.text == "a{2}'{x}"


def test_screens_that_cannot_be_read_still_make_a_recipe() -> None:
    def unread(_shown: Shown | None) -> Words:
        raise FontsMissingError("run `wintage fonts m`")

    text = write_draft("m@r", [entry({"keys": ["ret"]})], unread)
    assert "run `wintage fonts m`" in text
    parse_recipe("draft", tomllib.loads(text), Path())


def test_an_unread_screen_does_not_take_a_known_wait_away() -> None:
    def unread(_shown: Shown | None) -> Words:
        raise FontsMissingError("run `wintage fonts m`")

    did: dict[str, object] = {"keys": ["ret"], "until_text": "Ready"}
    text = write_draft("m@r", [entry(did)], unread)
    assert tomllib.loads(text)["step"] == [did]


def test_new_texts_are_worth_waiting_for() -> None:
    after = [
        "18:47",
        "En",
        "ШШШШШШ",
        f"Bro{NO_LETTER}en",
        "Known",
        "\u2551 Fixed disk \u2551   F1",
        "Twice",
        "Twice",
        "word " * 20,
    ]
    found = new_texts(["Known line"], after)
    assert found == ["Fixed disk", "Twice", ("word " * 12).strip()]


@pytest.mark.parametrize(
    "click",
    [
        Click("a", button="right", double=True, hold=("ctrl",)),
        Click(at=(1, 2), drop=Drop("b"), hold=("ctrl", "shift")),
        Click("{a}", drop=Drop(by=(-5, 0))),
    ],
)
def test_a_step_comes_back_from_a_draft_as_it_was(click: Click) -> None:
    """Through the journal and the recipe: no field of it may be lost on the way."""
    step = Step("x", ("ret",), WaitSpec(text="Done"), click, -3)
    text, _steps = draft(entry(step_fields(step), after="Done"))
    recipe = parse_recipe("draft", tomllib.loads(text), Path())
    assert recipe.fill({}) == [step]
