r"""Searching a screen's text without letting a bad pattern stop the program.

``(a+)+$`` may take years on an unlucky line. Python cannot interrupt a match, and every other
thread stands still meanwhile, so only patterns that are quick for sure are searched for here;
the others go to a process of their own, which can be killed.

``^`` and ``$`` are the beginning and the end of a line everywhere, as they are for a click, which
looks at one line at a time; those of the whole text are ``\A`` and ``\Z``.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import sys
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

MATCH_LIMIT_S = 5.0  # a sane pattern takes milliseconds; the rest is for a busy computer
QUICK_LENGTH = 40  # characters of a pattern with a repeat: a second or so on a full screen
_FLAGS = re.compile(r"\(\?[a-zA-Z]+\)")  # such as (?i), at the start of a pattern
_HELPER = """
import json, re, sys
for number, (pattern, text) in enumerate(json.load(sys.stdin)):
    for match in re.finditer(pattern, text, re.MULTILINE):
        print(number, *match.span(), flush=True)
"""


class SlowPatternError(ValueError):
    """A regular expression took too long on this text."""


def spans(pattern: str, text: str) -> Iterator[tuple[int, int]]:
    """Find where a regular expression matches, one match after another: its start and end."""
    return ((start, end) for _, start, end in spans_in(pattern, [text]))


def spans_in(pattern: str, texts: Sequence[str]) -> Iterator[tuple[int, int, int]]:
    """Search several texts, each on its own: the number of the text, the start and the end."""
    re.compile(pattern)  # a malformed one is told even if there is nothing to search in
    return search([(pattern, text) for text in texts], pattern)


def search(jobs: Sequence[tuple[str, str]], asked: str) -> Iterator[tuple[int, int, int]]:
    """Search each text for its own pattern: the number of the job, the start and the end.

    All of them share one helper, if one is needed, and its time limit. ``asked`` is the pattern
    they were made of: an error names it.
    """
    patterns = {pattern: re.compile(pattern, re.MULTILINE) for pattern, _ in jobs}
    if all(map(_is_quick, patterns)):
        for number, (pattern, text) in enumerate(jobs):
            found = patterns[pattern].finditer(text)
            yield from ((number, *match.span()) for match in found)
        return
    command = [sys.executable, "-I", "-S", "-c", _HELPER]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as helper:
        limit = threading.Timer(MATCH_LIMIT_S, helper.kill)
        limit.start()
        try:
            if helper.stdin is None or helper.stdout is None:
                raise AssertionError("no pipes to the helper")
            # A helper killed before it has read everything: its exit code tells about it below.
            with contextlib.suppress(BrokenPipeError), helper.stdin:
                helper.stdin.write(json.dumps(jobs).encode("ascii"))
            for line in helper.stdout:
                number, start, end = map(int, line.split())
                yield number, start, end
            code = helper.wait()
        finally:  # also when the first matches were enough
            limit.cancel()
            helper.kill()
    if code != 0:
        raise SlowPatternError(f"the regular expression {asked!r} takes too long: simplify it")


def _is_quick(pattern: str) -> bool:
    """Tell whether a pattern has no groups and at most one repeat, or what looks like one.

    Such a pattern is quadratic at worst, times what follows the repeat: that has to be short.
    """
    flags = _FLAGS.match(pattern)
    body = pattern[flags.end() :] if flags else pattern
    repeats = sum(map(body.count, "*+?{"))
    return "(" not in body and (repeats == 0 or (repeats == 1 and len(body) <= QUICK_LENGTH))
