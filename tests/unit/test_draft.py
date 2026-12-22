"""The draft of a recipe: what is suggested, what is joined, and that it is a valid recipe."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from wintage.draft import Words, new_texts, write_draft
from wintage.fontfiles import FontsMissingError
from wintage.journal import Entry, Shown
from wintage.recipe import parse_recipe

NO_LETTER = "\N{REPLACEMENT CHARACTER}"


def words(shown: Shown | None) -> Words:
    text = (shown.text if shown else None) or ""
    return Words(tuple(text.splitlines()), lambda pattern: re.search(pattern, text) is not None)


def entry(did: dict[str, object], before: str = "", after: str = "", failed: str = "") -> Entry:
    return Entry(did, not failed, failed or "done", Shown(before), Shown(after))


def draft(*entries: Entry) -> tuple[str, list[dict[str, Any]]]:
    """Write the draft; return it and its steps, after a check that it is a recipe."""
    text = write_draft("m@r", entries, words)
    data = tomllib.loads(text)
    if "step" in data:
        parse_recipe("draft", data, Path())
    return text, data.get("step", [])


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


def test_the_last_look_shows_what_came() -> None:
    _, (step,) = draft(entry({"keys": ["ret"]}, "", ""), entry({}, "", "Slow window"))
    assert step["until_text"] == "Slow window"


def test_a_played_recipe_is_a_remark() -> None:
    played: dict[str, object] = {"play": "ie-open", "params": {"url": "a\nb"}}
    text, steps = draft(entry(played), entry({"until_text": "x"}))
    assert "# Here ie-open url=a b was played" in text
    assert steps == [{"until_text": "x"}]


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
