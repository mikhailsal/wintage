"""Searching a screen's text without letting a bad pattern stop the program.

``(a+)+$`` may take years on an unlucky line. Python cannot interrupt a match, and every other
thread stands still meanwhile, so only patterns that are quick for sure are searched for here;
the others go to a process of their own, which can be killed.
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
    from collections.abc import Iterator

MATCH_LIMIT_S = 5.0  # a sane pattern takes milliseconds; the rest is for a busy computer
QUICK_LENGTH = 40  # characters of a pattern with a repeat: a second or so on a full screen
_FLAGS = re.compile(r"\(\?[a-zA-Z]+\)")  # such as (?i), at the start of a pattern
_HELPER = """
import json, re, sys
pattern, text = json.load(sys.stdin)
for match in re.finditer(pattern, text):
    print(*match.span(), flush=True)
"""


class SlowPatternError(ValueError):
    """A regular expression took too long on this text."""


def spans(pattern: str, text: str) -> Iterator[tuple[int, int]]:
    """Find where a regular expression matches, one match after another: its start and end."""
    compiled = re.compile(pattern)
    if _is_quick(pattern):
        yield from (match.span() for match in compiled.finditer(text))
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
                helper.stdin.write(json.dumps([pattern, text]).encode("ascii"))
            for line in helper.stdout:
                start, end = map(int, line.split())
                yield start, end
            code = helper.wait()
        finally:  # also when the first matches were enough
            limit.cancel()
            helper.kill()
    if code != 0:
        raise SlowPatternError(f"the regular expression {pattern!r} takes too long: simplify it")


def _is_quick(pattern: str) -> bool:
    """Tell whether a pattern has no groups and at most one repeat, or what looks like one.

    Such a pattern is quadratic at worst, times what follows the repeat: that has to be short.
    """
    flags = _FLAGS.match(pattern)
    body = pattern[flags.end() :] if flags else pattern
    repeats = sum(map(body.count, "*+?{"))
    return "(" not in body and (repeats == 0 or (repeats == 1 and len(body) <= QUICK_LENGTH))
