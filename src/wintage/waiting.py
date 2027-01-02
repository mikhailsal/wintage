"""Waiting on what the screen does instead of sleeping a guessed time.

A wait has up to two phases:
1. a condition: what the screen says (a text on it, the title of the active window, the
   highlighted line; regular expressions, and several of them must hold at once), a template
   image somewhere on the screen, or any change against a reference frame (taken before an
   action);
2. then, if asked, stability: the screen (or a region of it) stays the same for N seconds,
   which is how a dialog that has finished drawing looks.

Cursors blink (the DOS cursor about three times a second, the Windows caret twice), so a
change no bigger than a cursor counts only once it has lasted a second, and stability
ignores a cursor-sized spot that keeps blinking in one place.

A text that means failure ends either phase at once, instead of the timeout.

While it waits it watches the machine: a machine that stopped running, or one whose BIOS
timer stands still in real mode (see :mod:`wintage.health`), fails the wait at once instead
of letting it sit out its whole timeout.
"""

from __future__ import annotations

import math
import re
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

from wintage.covering import told_cover
from wintage.fontfiles import FontsMissingError
from wintage.health import PASSING, Probe, hung, verdict
from wintage.highlight import highlighted, is_highlighted
from wintage.image import Region, find
from wintage.matching import spans
from wintage.pagelink import has_page
from wintage.qmp import QmpClosedError, QmpError
from wintage.screentext import ScreenText
from wintage.stillness import Change, Stillness
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from wintage.front import Front
    from wintage.png import RgbImage
    from wintage.textscreen import TextScreen

    AnyScreen = TextScreen | ScreenText

PROBE_EVERY_S = 2.0
LATELY_S = 5.0  # before the end of a wait for stillness: what moved then is told


class WaitTimeoutError(TimeoutError):
    """The screen did not do what we waited for in time."""

    def __init__(self, reason: str, seen: str, frame: RgbImage | None, moved: str = "") -> None:
        """Say what did not come, what kept moving and what the screen shows; keep that frame."""
        reason += moved
        super().__init__(f"{reason}; {seen}")
        self.reason = reason
        self.moved = moved
        self.frame = frame
        self.came = False  # all but the stillness after it


class FailureSeenError(RuntimeError):
    """The screen shows the text that means failure."""

    def __init__(
        self, reason: str, seen: str, frame: RgbImage | None, screen: AnyScreen | None = None
    ) -> None:
        """Say which text it was and what the screen shows; keep that screen: it may be gone."""
        super().__init__(f"{reason}; {seen}")
        self.reason = reason
        self.frame = frame
        self.screen = screen
        self.came = False  # all but the stillness after it


class UnwatchedError(FontsMissingError):
    """What was waited for has come, but nobody could read the screen for ``fail_text``."""

    def __init__(self, result: WaitResult, why: FontsMissingError | None) -> None:
        """Say why the screen cannot be read; keep how the wait ended."""
        super().__init__(f"the wait is over, but fail_text could not be looked for: {why}")
        self.reason = str(self)
        self.result = result
        self.frame = result.frame
        self.came = True


class MachineStateError(RuntimeError):
    """The machine stopped running or hung while we waited."""


@contextmanager
def telling_loss() -> Iterator[None]:
    """Turn a connection that broke or went silent into a MachineStateError."""
    try:
        yield
    except (QmpClosedError, ConnectionError) as error:
        message = f"the machine stopped: QEMU exited ({error})"
        raise MachineStateError(message) from error
    except WaitTimeoutError:
        raise  # the wait's own timeout: the screen never showed what it waited for
    except TimeoutError as error:  # a QMP read timed out
        message = f"the machine is hung: QEMU does not answer ({error})"
        raise MachineStateError(message) from error


class Screen(Protocol):
    """What a wait needs from a machine (:class:`wintage.vm.Vm` has it)."""

    def frame(self) -> RgbImage:
        """Return the screen's pixels."""
        ...

    def read_screen(self, frame: RgbImage | None = None) -> AnyScreen:
        """Return the text on the screen (this frame of it); FontsMissingError if unreadable."""
        ...

    def front(self, frame: RgbImage | None = None) -> Front:
        """Return the active window and the focus; WindowsUnreadError if there are none."""
        ...

    def pointer_places(self) -> list[tuple[int, int]]:
        """Return all places where the mouse pointer may be; none if nothing is known of it."""
        ...

    def probe(self) -> Probe:
        """Return the run state, BIOS ticks and registers."""
        ...


@dataclass(frozen=True)
class WaitSpec:
    """What to wait for: what the screen says, or an image, or a change; stable may follow any.

    ``text``, ``window`` (the title of the active window) and ``highlighted`` (a line of a menu
    or a list) are regular expressions. If several are given, all must hold at the same time.

    ``fail_text`` is a regular expression too: when it shows, the wait fails at once. A text it
    matched before the input (``old_failures``) counts only after it has been away. A wait that
    ends on a screen nobody can read is an UnwatchedError then, not a success.
    """

    text: str | None = None
    image: RgbImage | None = None
    change: bool = False
    stable: float = 0.0
    region: Region | None = None
    timeout: float = 60.0
    interval: float = 0.25
    hang_after: float = 10.0  # seconds of a still BIOS timer in real mode; 0 turns it off
    fail_text: str | None = None
    old_failures: frozenset[str] = frozenset()
    image_file: Path | None = None  # where the image came from, for the journal
    window: str | None = None
    highlighted: str | None = None
    doubt: str = ""  # what else than the click before it may have made a change

    def __post_init__(self) -> None:
        """Refuse a wait with no condition or with competing ones."""
        if sum((self.reads, self.image is not None, self.change)) > 1:
            raise ValueError(
                "wait for an image, for a change or for what the screen says (text, window, "
                "highlighted), not several of these"
            )
        for name in ("stable", "timeout", "hang_after"):
            if not math.isfinite(seconds := getattr(self, name)) or seconds < 0:
                raise ValueError(f"{name} must be 0 or more seconds, not {seconds}")
        if not math.isfinite(self.interval) or self.interval <= 0:
            raise ValueError(f"interval must be more than 0 seconds, not {self.interval}")
        if not self.has_condition and self.stable <= 0:
            raise ValueError(
                "nothing to wait for: give text, window, highlighted, an image, change or stable"
            )
        if self.reads and self.region is not None and self.stable <= 0:
            raise ValueError(
                "a region looks at pictures; text, window and highlighted take the whole screen"
            )
        for pattern in self.patterns:
            if pattern == "":
                raise ValueError("an empty text is on every screen")
            try:
                re.compile(pattern or "")
            except (re.error, OverflowError, RecursionError) as error:
                raise ValueError(f"bad regular expression {pattern!r}: {error}") from error

    @property
    def reads(self) -> bool:
        """Tell whether it waits for what the screen says."""
        return not (self.text is None and self.window is None and self.highlighted is None)

    @property
    def has_condition(self) -> bool:
        """Tell whether it waits for more than stillness."""
        return self.reads or self.image is not None or self.change

    @property
    def patterns(self) -> list[str]:
        """The regular expressions that are given."""
        given = (self.text, self.window, self.highlighted, self.fail_text)
        return [pattern for pattern in given if pattern is not None]

    def with_patterns(self, change: Callable[[str], str]) -> WaitSpec:
        """Return the same wait with every regular expression changed."""

        def changed(pattern: str | None) -> str | None:
            return None if pattern is None else change(pattern)

        return replace(
            self,
            text=changed(self.text),
            window=changed(self.window),
            highlighted=changed(self.highlighted),
            fail_text=changed(self.fail_text),
        )

    def describe(self) -> str:
        """Return the wait in words, for messages."""
        said = (
            ("text", self.text),
            ("the active window", self.window),
            ("the highlighted line", self.highlighted),
        )
        together = [f"{what} {pattern!r}" for what, pattern in said if pattern is not None]
        parts = [" and ".join(together)] if together else []
        if self.image is not None:
            parts.append(f"the {self.image.width}x{self.image.height} image")
        if self.change:
            parts.append("a change")
        if self.stable > 0:
            parts.append(f"{self.stable:g} s without a change")
        where = f" in {self.region}" if self.region else ""
        return " then ".join(parts) + where

    def how_sure(self, result: WaitResult) -> str:
        """Tell where a change was, and what may speak against it: nobody knows what made it."""
        if not self.change:
            return ""
        where = f", in {result.changed}" if result.changed else ""
        where += ", and it is as before again" if result.back else ""
        return where + (f" ({self.doubt})" if self.doubt else "")


@dataclass(frozen=True)
class WaitResult:
    """What the screen showed when the wait ended."""

    frame: RgbImage | None  # None after a text-only wait: no picture was needed
    screen: AnyScreen | None
    found_at: tuple[int, int] | None  # where the image was found
    elapsed: float
    old_failures: frozenset[str] = frozenset()  # those of the spec that never went away
    changed: Region | None = None  # the change that was waited for
    back: bool = False  # at the end the screen is as it was before that change


@dataclass
class _Run:
    """One wait in progress: the spec, the clock and the hang watch."""

    source: Screen
    spec: WaitSpec
    now: Callable[[], float]
    sleep: Callable[[float], None]
    start: float = 0.0
    frame: RgbImage | None = None
    frame_at: float = 0.0  # when it was taken: reading its text may take seconds
    screen: AnyScreen | None = None
    unread: FontsMissingError | None = None  # why the last screen has no text
    front: Front | None = None
    no_front: str | None = None  # why it is not known
    old_failures: frozenset[str] = frozenset()
    still: Stillness | None = None  # once it waits for that
    change: Change | None = None  # against the reference
    changed: Region | None = None  # what it was when it counted: it may go back
    _first: Probe | None = None
    _last_probe: float = float("-inf")
    passing: str | None = None  # the state of QEMU that is sat through now
    resumed: float = float("-inf")  # when the last one had passed

    @property
    def deadline(self) -> float:
        """Return when the wait gives up (monotonic seconds)."""
        return self.start + self.spec.timeout

    def picture(self) -> RgbImage:
        """Return the last frame (the waits that compare pictures always take one)."""
        if self.frame is None:
            raise AssertionError("no frame taken")
        return self.frame

    def look(self, *, need_frame: bool) -> None:
        """Take the screen (text, and the picture if needed) and watch the machine."""
        self.watch()
        spec = self.spec
        windows = spec.window is not None or spec.highlighted is not None
        with_picture = windows and not (spec.text is None and spec.highlighted is None)
        before = self._windows(self.frame or self.source.frame()) if with_picture else None
        if need_frame:
            self.frame, self.frame_at = self.source.frame(), self.now()
        frame = self.frame if need_frame else None
        if windows:  # before the text: that is slow
            blind = with_picture and before is None  # once is enough: it may search all the memory
            self.front = None if blind else self._windows(frame)
        if with_picture and self.front is not None and before != self.front:
            self.front, self.no_front = None, "the windows were changing"  # an old picture
        if any(each is not None for each in (spec.text, spec.highlighted, spec.fail_text)):
            try:
                self.screen, self.unread = self.source.read_screen(frame), None
            except FontsMissingError as error:  # may pass: a logo before a text screen
                self.screen, self.unread = None, error
            paged = with_picture and self.front is not None and has_page(self.screen)
            if paged and self._windows(frame) != self.front:  # it may be the page of the new one
                self.front, self.no_front = None, "the windows were changing"
            self._look_for_failure()

    def _windows(self, frame: RgbImage | None) -> Front | None:
        """Return the active window, or None and keep why not: it may pass, Windows is starting."""
        try:
            front = self.source.front(frame)
        except WindowsUnreadError as error:
            self.no_front = str(error)  # the error itself would hold a copy of the guest's memory
            return None
        self.no_front = None
        return front

    def _look_for_failure(self) -> None:
        pattern = self.spec.fail_text
        if pattern is None or self.screen is None:
            return
        shown = set()
        for text in self.screen.matching(pattern):  # the first new one is enough
            if text not in self.old_failures:
                reason = f"the screen shows {pattern!r}"
                self._show_text_mode(text)
                raise FailureSeenError(reason, self.seen(), self.frame, self.screen)
            shown.add(text)
        self.old_failures = frozenset(shown)

    def _show_text_mode(self, text: str) -> None:
        """Take the picture again: the text of a text mode came a moment after it."""
        if self.frame is None or self.screen is None or isinstance(self.screen, ScreenText):
            return
        with suppress(QmpError, OSError, ValueError, FontsMissingError):
            later = self.source.frame()
            now = self.source.read_screen(later)  # the text may be gone again, or the mode another
            drawn = self.screen.state.draws(later.width, later.height)
            if drawn and isinstance(now, type(self.screen)) and text in now.text():
                self.frame = later

    def watch(self) -> None:
        """Fail if the machine has stopped or hangs; sit through a state of QEMU that passes.

        Meanwhile the screen is an old one, or none, so nobody looks at it.
        """
        if self.now() - self._last_probe < PROBE_EVERY_S:
            return
        while (probe := self.source.probe()).status in PASSING:
            self._first, self.passing = None, probe.status
            if self.change is not None:
                self.change.small_since = None
            self.pause_or_fail()
        if self.passing is not None:
            self.passing, self.resumed = None, self.now()
        self._last_probe = self.now()
        if probe.status != "running":
            raise MachineStateError(f"the machine is {verdict(probe, probe)}")
        if self._first is None or not hung(self._first, probe):
            self._first = probe
            return
        hang_after = self.spec.hang_after
        if hang_after > 0 and probe.when - self._first.when >= hang_after:
            raise MachineStateError(f"the machine is {verdict(self._first, probe)}")

    def seen(self) -> str:
        """Describe the last screen: its text, or its size if nobody read it."""
        if self.screen is not None:
            return f"screen:\n{self.screen.text()}"
        if self.unread is None and self.frame is None:
            return "nobody has looked at the screen yet"
        if self.unread is not None or self.frame is None:
            return f"the screen is in {self.unread}"
        return f"the screen is {self.frame.width}x{self.frame.height} pixels"

    def said(self) -> bool:
        """Tell whether the last look shows all that the screen should say."""
        spec, screen = self.spec, self.screen
        if spec.window is not None:  # the cheapest first
            active = self.front.active if self.front else None
            if active is None or not any(True for _ in spans(spec.window, active.caption)):
                return False
        if spec.text is not None and (screen is None or not screen.contains(spec.text)):
            return False
        return spec.highlighted is None or (
            screen is not None
            and is_highlighted(spec.highlighted, screen, self.front, self.picture())
        )

    def _instead(self) -> str:
        """Tell which window is active and what is highlighted, if that was asked for."""
        told = []
        asked = self.spec.highlighted is not None
        blind = asked and self.front is None and isinstance(self.screen, ScreenText)
        if self.spec.window is not None or blind:
            told += self.front.lines()[:1] if self.front else [f"no window: {self.no_front}"]
        if asked and self.screen is not None and not blind:
            lines = highlighted(self.screen, self.front, self.picture())
            told += [line.describe() for line in lines] or ["nothing is highlighted"]
        return "".join(f"; {each}" for each in told) + told_cover(self.source, self.screen)

    def _moved(self) -> str:
        """Tell where the screen kept moving, for who may leave that out with a region."""
        lately = min(LATELY_S, self.now() - self.start)
        box = self.still.moved(self.now() - lately) if self.still else None
        return f"; in the last {lately:.1f} s it changed in {box}" if box else ""

    def pause_or_fail(self) -> None:
        """Sleep one interval, or raise the timeout if the time is up."""
        left = self.deadline - self.now()
        if left <= 0:
            reason = f"{self.spec.describe()}: not seen in {self.spec.timeout:g} s"
            reason += f"; QEMU is in the state {self.passing}" if self.passing else self._instead()
            raise WaitTimeoutError(reason, self.seen(), self.frame, self._moved())
        self.sleep(min(self.spec.interval, left))


def _condition_met(run: _Run) -> tuple[bool, tuple[int, int] | None]:
    spec = run.spec
    if spec.reads:
        return run.said(), None
    if run.frame is None:
        return False, None
    if spec.image is not None:
        found = find(run.frame, spec.image, spec.region)
        return found is not None, found
    if run.change is not None:
        run.changed = run.change.where(run.frame)
        return run.change.counts(run.frame, run.now()), None
    return True, None


def _until_stable(run: _Run) -> None:
    run.look(need_frame=True)
    run.still = still = Stillness(run.picture(), run.frame_at, run.spec.region)
    while True:
        run.pause_or_fail()
        run.look(need_frame=True)
        still.look(run.picture(), run.frame_at)
        still.since = max(still.since, run.resumed)
        if run.frame_at - still.since >= run.spec.stable:
            return


def wait(
    source: Screen,
    spec: WaitSpec,
    reference: RgbImage | None = None,
    *,
    now: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> WaitResult:
    """Wait as the spec says; ``reference`` is the frame a change is measured against.

    Without a reference, a change wait takes one at the start.
    """
    run = _Run(source, spec, now, sleep, start=now(), old_failures=spec.old_failures)
    # Only a text can do without a picture; a failure is shown as it was.
    need_frame = spec.patterns != [spec.text]
    if spec.change:
        if reference is None:
            run.watch()
            reference = source.frame()
        run.change = Change(reference, spec.region)
    found: tuple[int, int] | None = None
    if spec.has_condition:
        while True:
            run.look(need_frame=need_frame)
            met, found = _condition_met(run)
            if met:
                break
            run.pause_or_fail()
    if spec.stable > 0:
        try:
            _until_stable(run)
        except (WaitTimeoutError, FailureSeenError) as error:
            error.came = True
            raise
    back = run.change is not None and run.change.where(run.picture()) is None
    elapsed = now() - run.start
    result = WaitResult(run.frame, run.screen, found, elapsed, run.old_failures, run.changed, back)
    if spec.fail_text is not None and run.screen is None:
        raise UnwatchedError(result, run.unread)
    return result
