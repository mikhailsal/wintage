"""Waiting on what the screen does instead of sleeping a guessed time.

A wait has up to two phases:
1. a condition: text on the screen (a regular expression), a template image somewhere
   on the screen, or any change against a reference frame (taken before an action);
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
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from wintage.fontfiles import FontsMissingError
from wintage.health import Probe, timer_stopped, verdict
from wintage.image import Region, crop, diff_box, find
from wintage.qmp import QmpClosedError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from wintage.png import RgbImage
    from wintage.screentext import ScreenText
    from wintage.textscreen import TextScreen

    AnyScreen = TextScreen | ScreenText

PROBE_EVERY_S = 2.0
BLINK_PERSIST_S = 1.0  # a cursor-sized change must last this long to count (a blink does not)


class WaitTimeoutError(TimeoutError):
    """The screen did not do what we waited for in time."""

    def __init__(self, reason: str, seen: str, frame: RgbImage | None) -> None:
        """Say what did not come and what the screen shows; keep the last frame."""
        super().__init__(f"{reason}; {seen}")
        self.reason = reason
        self.frame = frame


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


class UnwatchedError(FontsMissingError):
    """What was waited for has come, but nobody could read the screen for ``fail_text``."""

    def __init__(self, result: WaitResult, why: FontsMissingError | None) -> None:
        """Say why the screen cannot be read; keep how the wait ended."""
        super().__init__(f"the wait is over, but fail_text could not be looked for: {why}")
        self.reason = str(self)
        self.result = result
        self.frame = result.frame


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

    def probe(self) -> Probe:
        """Return the run state, BIOS ticks and registers."""
        ...


@dataclass(frozen=True)
class WaitSpec:
    """What to wait for. At most one of text, image and change; stable may follow any.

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

    def __post_init__(self) -> None:
        """Refuse a wait with no condition or with competing ones."""
        conditions = sum((self.text is not None, self.image is not None, self.change))
        if conditions > 1:
            raise ValueError("wait for one of text, image or change, not several")
        if conditions == 0 and self.stable <= 0:
            raise ValueError("nothing to wait for: give text, an image, change or stable")
        if self.text is not None and self.region is not None and self.stable <= 0:
            raise ValueError("a region looks at pictures; a text wait reads the whole screen")
        for name, seconds in (("stable", self.stable), ("timeout", self.timeout)):
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError(f"{name} must be 0 or more seconds, not {seconds}")
        for pattern in (self.text, self.fail_text):
            if pattern == "":
                raise ValueError("an empty text is on every screen")
            try:
                re.compile(pattern or "")
            except (re.error, OverflowError, RecursionError) as error:
                raise ValueError(f"bad regular expression {pattern!r}: {error}") from error

    def describe(self) -> str:
        """Return the wait in words, for messages."""
        parts = []
        if self.text is not None:
            parts.append(f"text {self.text!r}")
        if self.image is not None:
            parts.append(f"the {self.image.width}x{self.image.height} image")
        if self.change:
            parts.append("a change")
        if self.stable > 0:
            parts.append(f"{self.stable:g} s without a change")
        where = f" in {self.region}" if self.region else ""
        return " then ".join(parts) + where


@dataclass(frozen=True)
class WaitResult:
    """What the screen showed when the wait ended."""

    frame: RgbImage | None  # None after a text-only wait: no picture was needed
    screen: AnyScreen | None
    found_at: tuple[int, int] | None  # where the image was found
    elapsed: float
    old_failures: frozenset[str] = frozenset()  # those of the spec that never went away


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
    old_failures: frozenset[str] = frozenset()
    small_since: float | None = None  # when a cursor-sized change against the reference began
    _first: Probe | None = None
    _last_probe: float = float("-inf")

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
        self._watch()
        if need_frame:
            self.frame, self.frame_at = self.source.frame(), self.now()
        if self.spec.text is not None or self.spec.fail_text is not None:
            try:
                self.screen, self.unread = (
                    self.source.read_screen(self.frame if need_frame else None),
                    None,
                )
            except FontsMissingError as error:  # may pass: a logo before a text screen
                self.screen, self.unread = None, error
            self._look_for_failure()

    def _look_for_failure(self) -> None:
        pattern = self.spec.fail_text
        if pattern is None or self.screen is None:
            return
        shown = set()
        for text in self.screen.matching(pattern):  # the first new one is enough
            if text not in self.old_failures:
                reason = f"the screen shows {pattern!r}"
                raise FailureSeenError(reason, self.seen(), self.frame, self.screen)
            shown.add(text)
        self.old_failures = frozenset(shown)

    def _watch(self) -> None:
        if self.now() - self._last_probe < PROBE_EVERY_S:
            return
        probe = self.source.probe()
        self._last_probe = self.now()
        if probe.status != "running":
            raise MachineStateError(f"the machine is {verdict(probe, probe)}")
        if self._first is None or not timer_stopped(self._first, probe):
            self._first = probe
            return
        hang_after = self.spec.hang_after
        if hang_after > 0 and probe.when - self._first.when >= hang_after:
            raise MachineStateError(f"the machine is {verdict(self._first, probe)}")

    def seen(self) -> str:
        """Describe the last screen: its text, or its size if nobody read it."""
        if self.screen is not None:
            return f"screen:\n{self.screen.text()}"
        if self.unread is not None or self.frame is None:
            return f"the screen is in {self.unread}"
        return f"the screen is {self.frame.width}x{self.frame.height} pixels"

    def pause_or_fail(self) -> None:
        """Sleep one interval, or raise the timeout if the time is up."""
        left = self.deadline - self.now()
        if left <= 0:
            reason = f"{self.spec.describe()}: not seen in {self.spec.timeout:g} s"
            raise WaitTimeoutError(reason, self.seen(), self.frame)
        self.sleep(min(self.spec.interval, left))


def _condition_met(run: _Run, reference: RgbImage | None) -> tuple[bool, tuple[int, int] | None]:
    spec = run.spec
    if spec.text is not None:
        return run.screen is not None and run.screen.contains(spec.text), None
    if run.frame is None:
        return False, None
    if spec.image is not None:
        found = find(run.frame, spec.image, spec.region)
        return found is not None, found
    if spec.change and reference is not None:
        return _changed(run, reference), None
    return True, None


def _changed(run: _Run, reference: RgbImage) -> bool:
    box = diff_box(reference, run.picture(), run.spec.region)
    if box is None:
        run.small_since = None
        return False
    if not box.cursor_sized:
        return True
    if run.small_since is None:
        run.small_since = run.now()
    return run.now() - run.small_since >= BLINK_PERSIST_S


def _until_stable(run: _Run) -> None:
    run.look(need_frame=True)
    held, since = run.picture(), run.frame_at
    blink: Region | None = None  # where a cursor may blink; its toggling is not a change
    looks: tuple[RgbImage, ...] = ()  # the blink box before and after: cursor on and off
    while True:
        run.pause_or_fail()
        before = held
        run.look(need_frame=True)
        held = run.picture()
        box = diff_box(before, held, run.spec.region)
        # A cursor only toggles between two looks; a digit or a spinner shows new ones.
        blinked = (
            box is not None
            and blink is not None
            and blink.contains(box)
            and crop(held, blink) in looks
        )
        if box is not None and not blinked:
            since = run.frame_at
            blink = box if box.cursor_sized else None
            looks = (crop(before, box), crop(held, box)) if blink else ()
        if run.frame_at - since >= run.spec.stable:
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
    need_frame = spec.text is None or spec.fail_text is not None  # a failure is shown as it was
    if spec.change and reference is None:
        reference = source.frame()
    found: tuple[int, int] | None = None
    if spec.text is not None or spec.image is not None or spec.change:
        while True:
            run.look(need_frame=need_frame)
            met, found = _condition_met(run, reference)
            if met:
                break
            run.pause_or_fail()
    if spec.stable > 0:
        _until_stable(run)
    result = WaitResult(run.frame, run.screen, found, now() - run.start, run.old_failures)
    if spec.fail_text is not None and run.screen is None:
        raise UnwatchedError(result, run.unread)
    return result
