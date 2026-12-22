"""Searching a screen's text without letting a bad pattern stop the program.

``(a+)+$`` may take years on an unlucky line. Python cannot interrupt a match, and every other
thread stands still meanwhile, so a pattern that could do this is searched for in a process of
its own, which can be killed.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

MATCH_LIMIT_S = 5.0  # a sane pattern takes milliseconds; the rest is for a busy computer
_REPEAT = re.compile(r"[*+{]")
_REPEATED_GROUP = re.compile(r"\)[*+{]")
_HELPER = (
    "import json, re, sys; pattern, text = json.load(sys.stdin); "
    "json.dump([match.span() for match in re.finditer(pattern, text)], sys.stdout)"
)


class SlowPatternError(ValueError):
    """A regular expression took too long on this text."""


def spans(pattern: str, text: str) -> list[tuple[int, int]]:
    """Return where a regular expression matches: the start and the end of each match."""
    # One repeat of one character is quadratic at worst: nothing on a screenful of text.
    if len(_REPEAT.findall(pattern)) < 2 and not _REPEATED_GROUP.search(pattern):  # noqa: PLR2004
        return [match.span() for match in re.finditer(pattern, text)]
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-S", "-c", _HELPER],
            input=json.dumps([pattern, text]).encode("ascii"),
            stdout=subprocess.PIPE,
            timeout=MATCH_LIMIT_S,
            check=True,
        )
    except subprocess.TimeoutExpired as error:
        message = f"the regular expression {pattern!r} takes too long: repeat no repeated group"
        raise SlowPatternError(message) from error
    return [(start, end) for start, end in json.loads(done.stdout)]
