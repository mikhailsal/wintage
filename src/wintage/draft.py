"""A recipe drafted from the journal of a run: the steps done by hand, ready to be edited.

A person or an agent often waits for stillness, or for nothing, and looks. A recipe needs to know
what it waits for, so the draft suggests a text that was not on the screen before the step.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from wintage.fontfiles import FontsMissingError
from wintage.journal import picture, read_journal
from wintage.matching import SlowPatternError
from wintage.recipe import as_pattern, escape_places
from wintage.vm import reader_of

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from wintage.journal import Entry, Shown
    from wintage.machine import Machine
    from wintage.png import RgbImage
    from wintage.qemu import MachinePaths
    from wintage.waiting import AnyScreen

INPUT = ("type", "keys")
SURE = ("until_text", "until_image")  # these name what should come
MORE = 3  # other new texts to mention
LONGEST = 60  # characters of a suggested text
_BREAKS = re.compile(r"[\u2500-\u259f|]+|\s{3,}")  # frames and columns of text screens
_LETTERS = re.compile(r"[^\W\d_]")
_ENOUGH = 3  # letters: fewer may be a drive or a clock
_CLOCK = re.compile(r"\d\d?:\d\d")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Words:
    """The lines of a screen, and a search in it."""

    lines: tuple[str, ...] = ()
    contains: Callable[[str], bool] = lambda _pattern: False


@dataclass
class _Drafted:
    """A step on its way into the recipe."""

    fields: dict[str, object]
    before: Shown | None
    after: Shown | None
    ok: bool
    notes: list[str] = field(default_factory=list)

    @property
    def sure(self) -> bool:
        return self.ok and any(name in self.fields for name in SURE)

    def take_wait(self, entry: Entry) -> None:
        """Wait for what was looked for afterwards, instead of its own wait."""
        kept = {name: value for name, value in self.fields.items() if name in INPUT}
        self.fields = {**kept, **entry.did}
        self.ok = True


def draft(target: str, machine: Machine, paths: MachinePaths) -> str:
    """Return a recipe made of what was done with a run."""
    read: dict[RgbImage, Words] = {}

    def words(shown: Shown | None) -> Words:
        if shown is None:
            return Words()
        if shown.text is not None:
            return _of_text(shown.text)
        name = shown.picture or ""
        frame = picture(paths, name)  # one step often begins with the last screen of another
        if frame not in read:
            read[frame] = _of_screen(reader_of(machine, paths).read(frame))
        return read[frame]

    return write_draft(target, read_journal(paths), words)


def _of_text(text: str) -> Words:
    return Words(tuple(text.splitlines()), lambda pattern: re.search(pattern, text) is not None)


def _of_screen(screen: AnyScreen) -> Words:
    return Words(tuple(screen.text().splitlines()), screen.contains)


def write_draft(
    target: str, entries: Sequence[Entry], words: Callable[[Shown | None], Words]
) -> str:
    """Write the TOML; ``words`` reads a screen of the journal."""
    head = (
        f"# A draft made of what was done with {target}. Check what every step waits for, and put\n"
        "# {name} in place of what changes from time to time, with the name in params.\n"
        'about = "Draft: say here what it does"\nparams = []\n'
    )
    items = _joined(entries)
    texts = (item if isinstance(item, str) else _write_step(item, words) for item in items)
    return "\n".join([head, *texts])


def _joined(entries: Sequence[Entry]) -> list[_Drafted | str]:
    """Put a look that followed an input into the input's step."""
    items: list[_Drafted | str] = []
    for entry in entries:
        if "play" in entry.did:
            items.append(_played(entry))
            continue
        last = items[-1] if items and isinstance(items[-1], _Drafted) else None
        if any(name in entry.did for name in INPUT):
            notes = [] if entry.ok else [f"This failed: {entry.message}"]
            items.append(_drafted(entry, notes))
            continue
        waited = entry.ok and any(name in entry.did for name in (*SURE, "until_change", "stable"))
        if last is not None and not last.sure:
            last.after = entry.after or last.after
            if waited:
                last.take_wait(entry)
        elif waited:
            items.append(_drafted(entry, []))
    return items


def _drafted(entry: Entry, notes: list[str]) -> _Drafted:
    return _Drafted(dict(entry.did), entry.before, entry.after, entry.ok, notes)


def _played(entry: Entry) -> str:
    params = entry.did.get("params")
    values = [f"{name}={text}" for name, text in params.items()] if isinstance(params, dict) else []
    how = "was played" if entry.ok else "failed"
    said = " ".join([str(entry.did["play"]), *values])
    return f"# Here {_comment(said)} {how}. A recipe cannot play another: play them in turn.\n"


def _write_step(step: _Drafted, words: Callable[[Shown | None], Words]) -> str:
    """Write a step, with a text to wait for if it has none."""
    notes = list(step.notes)
    try:
        if step.sure:
            _doubt(step, words, notes)
        else:
            _suggest(step, words, notes)
    except FontsMissingError as error:
        notes.append(f"Nothing to suggest: {error}")
        step.fields = _with_some_wait(step)
    lines = ["[[step]]", *(f"# {_comment(note)}" for note in notes)]
    for name, value in step.fields.items():
        lines.append(f"{name} = {_toml(name, value)}")
    return "\n".join(lines) + "\n"


def _doubt(step: _Drafted, words: Callable[[Shown | None], Words], notes: list[str]) -> None:
    """Say so if what the step waited for was there before its input."""
    pattern = step.fields.get("until_text")
    if not isinstance(pattern, str) or not any(name in step.fields for name in INPUT):
        return
    try:
        old = words(step.before).contains(pattern)
    except (SlowPatternError, FontsMissingError):
        return  # no doubt about it, then: the step keeps what it waited for
    if old:
        notes.append("This text was on the screen before the input too: it proves nothing.")


def _suggest(step: _Drafted, words: Callable[[Shown | None], Words], notes: list[str]) -> None:
    new = new_texts(words(step.before).lines, words(step.after).lines)
    if not new:
        notes.append("No new text came. Is there something better to wait for?")
        step.fields = _with_some_wait(step)
        return
    others = "".join(f" | {text}" for text in new[1 : 1 + MORE])
    notes.append("Suggested: a text that was new on the screen." + (others and f" Others:{others}"))
    kept = {name: value for name, value in step.fields.items() if name != "until_change"}
    if "stable" not in kept:
        kept.pop("region", None)  # a text is looked for on the whole screen
    if not step.ok:
        kept.pop("timeout", None)
        for name in SURE:
            kept.pop(name, None)
    step.fields = {**kept, "until_text": as_pattern(new[0])}


def _with_some_wait(step: _Drafted) -> dict[str, object]:
    """Return the fields with a wait that a recipe takes."""
    if step.ok and any(name in step.fields for name in ("until_change", "stable")):
        return step.fields
    kept = {name: step.fields[name] for name in (*INPUT, "fail_text") if name in step.fields}
    return {**kept, "stable": 1.0}


def new_texts(before: Sequence[str], after: Sequence[str]) -> list[str]:
    """Return the texts that were not on the screen before, from the top down."""
    old = "\n".join(before)
    found: list[str] = []
    for line in after:
        pieces = [piece.strip() for piece in _BREAKS.split(line)]
        text = _short(max(pieces, key=len))
        letters = _LETTERS.findall(text)
        if len(letters) < _ENOUGH or len(set(letters)) == 1:  # the latter: a dotted pattern
            continue
        if "\N{REPLACEMENT CHARACTER}" in text or _CLOCK.search(text):
            continue
        if text not in old and text not in found:
            found.append(text)
    return found


def _short(text: str) -> str:
    """Cut a long text after a word."""
    if len(text) <= LONGEST:
        return text
    return text[: LONGEST + 1].rpartition(" ")[0] or text[:LONGEST]


def _comment(text: str) -> str:
    return _CONTROL.sub(" ", text)


def _toml(name: str, value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(int(value) if value.is_integer() else value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml("", item) for item in value) + "]"
    text = str(value)
    if name in ("type", "until_text", "fail_text"):
        text = escape_places(text)
    if "\\" in text and "'" not in text and not _CONTROL.search(text):
        return f"'{text}'"  # a literal string: a pattern without doubled backslashes
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")
