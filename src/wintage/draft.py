"""A recipe drafted from the journal of a run: the steps done by hand, ready to be edited.

A person or an agent often waits for stillness, or for nothing, and looks. A recipe needs to know
what it waits for, so the draft suggests a window that was not active before the step, a line that
an arrow key has highlighted, or a text that was not on the screen.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.carried import is_carrying
from wintage.clicking import FIELDS
from wintage.fontfiles import FontsMissingError
from wintage.journal import DEFAULT_TIMEOUT, read_journal
from wintage.keys import parse_combo
from wintage.matching import SlowPatternError, spans
from wintage.png import read_png
from wintage.pointer import NOT_CLICKED
from wintage.recipe import as_pattern, escape_places
from wintage.shownwords import UnreadScreenError, Words, reader
from wintage.turns import Turn
from wintage.typist import NOTHING_DONE, OLD_NOTHING_DONE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from wintage.journal import Entry, Shown
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths

INPUT = (*FIELDS, "double", "wheel", "type", "keys", "hold_seconds", "turn", "go_on")
SAID = ("until_text", "until_window", "until_highlighted")  # looked for on the whole screen
PATTERNS = ("click", "drop", *SAID, "fail_text")
WALKING = {"up", "down", "left", "right", "home", "end", "pgup", "pgdn"}  # through a menu
SURE = (*SAID, "until_image")  # these name what should come
MORE = 3  # other new texts to mention
LONGEST = 60  # characters of a suggested text
_BREAKS = re.compile(r"[\u2500-\u259f|]+|\s{3,}")  # frames and columns of text screens
_LETTERS = re.compile(r"[^\W\d_]")
_ENOUGH = 3  # letters: fewer may be a drive or a clock
_CLOCK = re.compile(r"\d\d?:\d\d")
TOLD = {"play", "put", "up"}  # no steps: the draft only remarks on them
NO_LETTER = "\N{REPLACEMENT CHARACTER}"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# In a pattern: a character by its name, another escaped one, half of a character.
_UNWRITABLE = re.compile(r"\\N\{[a-z][a-z0-9_]*\}|\\[\s\S]|[\ud800-\udfff]")


class NothingToDraftError(ValueError):
    """The journal has no step for a recipe."""


@dataclass
class _Drafted:
    """A step on its way into the recipe."""

    fields: dict[str, object]
    before: Shown | None
    after: Shown | None
    ok: bool
    then: Shown | None = None  # the screen when the next step began: a web page tells late
    notes: list[str] = field(default_factory=list)
    over: bool = False  # of a turn: the guest ran on its own after it

    @property
    def sure(self) -> bool:
        return self.ok and any(name in self.fields for name in SURE)

    def joined(self, look: Mapping[str, object]) -> dict[str, object] | None:
        """Return the fields with what was looked for afterwards; None if they do not go together.

        What the step itself watched for stays: its ``fail_text``, its stillness, its time.
        """
        typed = {name: value for name, value in self.fields.items() if name in INPUT}
        if not typed or "turn" in typed:  # a turn waits for nothing
            return None
        own = self.fields if self.ok else {}  # a wait that failed is not wanted again
        kept: dict[str, object] = {}
        if "fail_text" in own:
            if look.get("fail_text", own["fail_text"]) != own["fail_text"]:
                return None
            kept["fail_text"] = own["fail_text"]
        if "until_change" in own and "until_change" in look:
            return None  # two changes, one after the other
        if "stable" in own:
            said = any(name in look for name in SAID)
            free = said and "stable" not in look  # the region is for the stillness alone
            if not free and look.get("region") != own.get("region"):
                return None  # one region would have to do for both
            kept |= {name: own[name] for name in ("stable", "region") if name in own}
        joined = {**typed, **kept, **look}
        if "stable" in joined:
            joined["stable"] = max(_number(own, "stable", 0.0), _number(look, "stable", 0.0))
        longest = max(_number(each, "timeout", DEFAULT_TIMEOUT) for each in (own, look))
        joined.pop("timeout", None)
        return joined if longest == DEFAULT_TIMEOUT else {**joined, "timeout": longest}


def _number(fields: Mapping[str, object], name: str, default: float) -> float:
    value = fields.get(name)
    return float(value) if isinstance(value, (int, float)) else default


def draft(target: str, machine: Machine, paths: MachinePaths) -> str:
    """Return a recipe made of what was done with a run."""
    return write_draft(target, read_journal(paths), reader(machine, paths))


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
    if not any(isinstance(item, _Drafted) for item in items):
        raise NothingToDraftError(
            f"no step to write down in {target}: nothing was clicked, typed, pressed or "
            "waited for yet (a recipe that was played is not a step)"
        )
    texts = (item if isinstance(item, str) else _write_step(item, words) for item in items)
    return "\n".join([head, *texts])


def _refused(entry: Entry) -> bool:
    """Tell whether nothing of an input was done."""
    if "play" in entry.did:  # its earlier steps may have been done
        return False
    undone = NOTHING_DONE, OLD_NOTHING_DONE  # what became of the machine may stand after it
    said = any(each in entry.message for each in undone)
    return said or entry.message.startswith(NOT_CLICKED)


def _joined(entries: Sequence[Entry]) -> list[_Drafted | str]:
    """Put a look that followed an input into the input's step."""
    items: list[_Drafted | str] = []
    for entry in entries:
        last = items[-1] if items and isinstance(items[-1], _Drafted) else None
        if last is not None:
            last.then = entry.before or last.then
            last.over |= bool(entry.did) and "turn" not in entry.did
        if _refused(entry):
            continue
        if entry.did.keys() & TOLD:
            items.append(_told(entry))
            continue
        if any(name in entry.did for name in INPUT):
            if not _one_turn(last, entry):
                items.append(_drafted(entry))
            continue
        _add_look(items, last, entry)
    return items


def _add_look(items: list[_Drafted | str], last: _Drafted | None, entry: Entry) -> None:
    waited = entry.ok and any(name in entry.did for name in (*SURE, "until_change", "stable"))
    joined = last.joined(entry.did) if last is not None and waited else None
    if last is not None and not last.sure and (joined or not waited):
        if entry.after:
            last.after, last.then = entry.after, None
        if joined:
            last.fields, last.ok = joined, True
    elif waited:
        items.append(_drafted(entry))


def _one_turn(last: _Drafted | None, entry: Entry) -> bool:
    """Add a turn to the one before it: the machine stood still between them."""
    if last is None or not (last.ok and entry.ok) or last.over or "go_on" in last.fields:
        return False
    before, moves = last.fields.get("turn"), entry.did.get("turn")
    if not isinstance(before, list) or not isinstance(moves, list):
        return False
    try:
        Turn((*before, *moves))
    except ValueError:  # too long for one
        return False
    last.fields = {**entry.did, "turn": [*before, *moves]}
    last.after, last.then = entry.after, None
    return True


def _drafted(entry: Entry) -> _Drafted:
    notes = [] if entry.ok else [f"This failed: {entry.message}"]
    return _Drafted(dict(entry.did), entry.before, entry.after, entry.ok, notes=notes)


def _told(entry: Entry) -> str:
    """Return a comment about what no step does."""
    if "up" in entry.did:
        return "# Here the machine had stopped, and `wintage up` booted it again from its disk.\n"
    return _played(entry) if "play" in entry.did else _put(entry)


def _played(entry: Entry) -> str:
    params = entry.did.get("params")
    values = [f"{name}={text}" for name, text in params.items()] if isinstance(params, dict) else []
    how = "was played" if entry.ok else "failed"
    said = " ".join([str(entry.did["play"]), *values])
    return f"# Here {_comment(said)} {how}. A recipe cannot play another: play them in turn.\n"


def _put(entry: Entry) -> str:
    files = entry.did["put"]
    names = " ".join(files) if isinstance(files, list) else ""
    what = f"`wintage put` gave the guest {names}" if names else "`wintage put --back` was called"
    return (
        f"# Here {_comment(what)}{'' if entry.ok else ' in vain'}. No step of a recipe does it.\n"
    )


def _write_step(step: _Drafted, words: Callable[[Shown | None], Words]) -> str:
    """Write a step, with a text to wait for if it has none."""
    notes = list(step.notes)
    _drop_lost_picture(step, notes)
    try:
        if "turn" in step.fields:
            pass  # it waits for nothing: the guest's own time is what counts
        elif step.sure:
            _doubt(step, words, notes)
        else:
            _suggest(step, words, notes)
    except (FontsMissingError, UnreadScreenError) as error:
        notes.append(f"Nothing to suggest: {error}")
        step.fields = _with_some_wait(step)
    lines = ["[[step]]", *(f"# {_comment(note)}" for note in notes)]
    for name, value in step.fields.items():
        lines.append(f"{name} = {_toml(name, value)}")
    return "\n".join(lines) + "\n"


def _drop_lost_picture(step: _Drafted, notes: list[str]) -> None:
    """Do not wait for a picture that a recipe could not read any more."""
    file = step.fields.get("until_image")
    if not isinstance(file, str):
        return
    try:
        file.encode()  # a name TOML can hold
        if is_carrying():
            return  # it is on the user's computer, and there the recipe will be read
        read_png(Path(file))
    except (OSError, ValueError) as error:
        notes.append(f"The picture it waited for cannot be used: {error}")
        lost = {"until_image"} if "stable" in step.fields else {"until_image", "region"}
        step.fields = {name: value for name, value in step.fields.items() if name not in lost}


def _doubt(step: _Drafted, words: Callable[[Shown | None], Words], notes: list[str]) -> None:
    """Say so if all that the step waited for was there before its input."""
    if not any(name in step.fields for name in INPUT):
        return
    text, window, line = (step.fields.get(name) for name in SAID)
    old = []
    if isinstance(window, str):
        title = step.before.window if step.before else None
        if not title or not _matches(window, title):  # none was active, or nobody knows
            return
        old.append("This window was active before the input too: it proves nothing.")
    try:
        if isinstance(line, str):
            if not words(step.before).chosen(line):
                return
            old.append("This line was highlighted before the input too: it proves nothing.")
        if isinstance(text, str):
            if not words(step.before).contains(text):
                return
            old.append("This text was on the screen before the input too: it proves nothing.")
    except (SlowPatternError, FontsMissingError, UnreadScreenError):
        return  # no doubt about it, then: the step keeps what it waited for
    notes += old


def _suggest(step: _Drafted, words: Callable[[Shown | None], Words], notes: list[str]) -> None:
    title = _new_window(step)
    try:
        page, texts = _came(step, words)
    except (FontsMissingError, UnreadScreenError):
        if title is None:
            raise
        page, texts = [], []
    new = list(dict.fromkeys([*page, *texts]))
    if page:  # it comes after the title of its window, and after a line chosen on the way to it
        title = None
    line = None if title or page else _new_highlight(step, words)
    if title is not None:
        notes.append(f"Suggested: the window that came.{_others(' New texts:', new)}")
        step.fields = _with_window(_without_wait(step), title)
    elif line is not None:
        others = [text for text in new if not _matches(line, text)]
        notes.append(
            f"Suggested: the line that became highlighted.{_others(' New texts:', others)}"
        )
        step.fields = {**_without_wait(step), "until_highlighted": line}
    elif new:
        notes.append(f"Suggested: a text that was new on the screen.{_others(' Others:', new[1:])}")
        step.fields = {**_without_wait(step), "until_text": as_pattern(new[0])}
    else:
        notes.append("No new text came. Is there something better to wait for?")
        step.fields = _with_some_wait(step)


def _others(what: str, texts: Sequence[str]) -> str:
    """Mention other texts that came, if there are any."""
    return what + "".join(f" | {text}" for text in texts[:MORE]) if texts else ""


def _with_window(kept: dict[str, object], title: str) -> dict[str, object]:
    """Wait for a window, and until it has been drawn: it is active before that."""
    if "stable" not in kept:
        kept["stable"] = 1.0
        if isinstance(limit := kept.get("timeout"), int | float):
            kept["timeout"] = limit + 1.0
    return {**kept, "until_window": f"^{as_pattern(title)}$"}


def _without_wait(step: _Drafted) -> dict[str, object]:
    """Return the fields that stay beside another wait."""
    out = {"until_change"} if step.ok else {"until_change", "timeout", *SURE}
    if "stable" not in step.fields:
        out.add("region")  # a text is looked for on the whole screen
    return {name: value for name, value in step.fields.items() if name not in out}


def _new_window(step: _Drafted) -> str | None:
    """Return the title of the window that the step has made active, if it is known to be new."""
    if step.before is None:
        return None
    old = _title(step.before)
    if old is None:
        return None
    # The later one, if it is known: another may have been active for a moment on the way to it.
    shown = [title for each in (step.then, step.after) if (title := _title(each)) is not None]
    if not shown or shown[0] in ("", old) or NO_LETTER in shown[0] or _CLOCK.search(shown[0]):
        return None
    failure = step.fields.get("fail_text")
    return None if isinstance(failure, str) and _matches(failure, shown[0]) else shown[0]


def _new_highlight(step: _Drafted, words: Callable[[Shown | None], Words]) -> str | None:
    """Return a pattern for the line that arrow keys have highlighted, if there is just one."""
    if not _walks(step.fields) or not _tells_lines(step.before):
        return None
    if {"until_change", "region"} <= step.fields.keys():  # what is waited for is somewhere else
        return None
    # The later one first: a menu may have been drawn, or walked on, only after the step's end.
    lines: tuple[str, ...] = ()
    for shown in (step.then, step.after):
        with suppress(FontsMissingError):  # the other one may be a text mode
            lines = lines or words(shown).highlighted
    if len(lines) != 1 or NO_LETTER in lines[0] or not _LETTERS.search(lines[0]):
        return None
    text = _short(lines[0])
    pattern = f"^{as_pattern(text)}{'$' if text == lines[0] else ''}"
    failure = step.fields.get("fail_text")
    failed = isinstance(failure, str) and _matches(failure, lines[0])
    return None if failed or words(step.before).chosen(pattern) else pattern


def _walks(fields: Mapping[str, object]) -> bool:
    """Tell whether the last key of a step moves along a menu or a list."""
    keys = fields.get("keys")
    if not isinstance(keys, list) or not keys:
        return False
    with suppress(ValueError):  # no key of ours
        combo = parse_combo(str(keys[-1]))
        return len(combo) == 1 and combo[0] in WALKING
    return False


def _tells_lines(shown: Shown | None) -> bool:
    """Tell whether it is known which lines were highlighted, or that none was."""
    return shown is not None and (shown.text is not None or bool(shown.layers))


def _title(shown: Shown | None) -> str | None:
    """Return the title of the active window: "" if there was none, None if it is not known."""
    if shown is None:
        return None
    return "" if shown.text is not None else shown.window


def _came(step: _Drafted, words: Callable[[Shown | None], Words]) -> tuple[list[str], list[str]]:
    """Return the new texts of a web page, and the others.

    The page may have told them only after the step had ended, and a window that was active for
    a moment took its own away.
    """
    first, second = step.after, step.then
    if _title(first) and _title(second) not in (None, _title(first)):
        first, second = second, None  # that window has gone by, and its texts with it
    before, after = words(step.before), words(first)
    failure = step.fields.get("fail_text")

    def worth(text: str) -> bool:
        if before.contains(as_pattern(text)):  # letters that look the same: it would be old
            return False
        return not (isinstance(failure, str) and _matches(failure, text))

    def new(lines: Sequence[str]) -> list[str]:
        return [text for text in new_texts(before.lines, lines) if worth(text)]

    page, others = _page_first(new(after.page), after), new(after.lines)
    if not page or not others:
        try:
            then = words(second)
        except FontsMissingError:  # what is known already is enough
            then = Words()
        page = page or _page_first(new(then.page), then)
        others = others or new(then.lines)
    return page, others


def _page_first(texts: list[str], screen: Words) -> list[str]:
    """Put last what a title says too: a wait for it would be over before the page has come."""
    rest = [line for line in screen.lines if line not in screen.page]
    return sorted(texts, key=lambda text: any(text in line for line in rest))


def _matches(pattern: str, text: str) -> bool:
    try:
        return any(True for _ in spans(pattern, text))
    except SlowPatternError:
        return False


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
        if NO_LETTER in text or _CLOCK.search(text):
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
    return _CONTROL.sub(" ", text).encode("utf-8", "replace").decode()


def _writable(pattern: str) -> str:
    r"""Write a pattern without what a recipe cannot hold: ``\N{name}``, half of a character."""

    def other(match: re.Match[str]) -> str:
        found = match[0]
        if len(found) > len(r"\N"):
            return r"\N" + found[2:].upper()  # the same character, and no place for a parameter
        half = "\ud800" <= found[-1] <= "\udfff"
        return f"\\u{ord(found[-1]):04x}" if half else found

    return _UNWRITABLE.sub(other, pattern)


def _toml(name: str, value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(int(value) if value.is_integer() else value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml("", item) for item in value) + "]"
    text = str(value)
    if name in PATTERNS:
        text = _writable(text)
    if name == "type" or name in PATTERNS:
        text = escape_places(text)
    if "\\" in text and "'" not in text and not _CONTROL.search(text):
        return f"'{text}'"  # a literal string: a pattern without doubled backslashes
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")
