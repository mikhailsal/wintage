"""Waiting from the command line: options of ``wait``, ``click``, ``key``, ``type``; ``health``.

Exit codes: 0 done, 1 error, 2 bad or contradictory options, 3 the wait timed out (the screen
is described, and saved with --shot), 4 the machine stopped or hung (--shot saves the screen
while QEMU runs), 5 the screen shows the text of --fail-text, or a step of a recipe failed.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import come_to_rest
from wintage.answers import told_since
from wintage.carried import here
from wintage.health import ticks_between, verdict
from wintage.image import Region, diff_box
from wintage.labels import tell, tell_later, unless_came
from wintage.png import read_png, save_png
from wintage.qmp import QmpError
from wintage.screentext import ScreenText
from wintage.targets import UsageError
from wintage.turns import awake, runs_on, stands_still
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    UnwatchedError,
    WaitSpec,
    WaitTimeoutError,
    telling_loss,
)

if TYPE_CHECKING:
    from wintage.acting import Step
    from wintage.png import RgbImage
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen, WaitResult

EXIT_USAGE = 2
EXIT_TIMEOUT = 3
EXIT_MACHINE = 4
EXIT_FAILED = 5
SHORTEST_WATCH = 0.5  # seconds: some 9 ticks of the BIOS timer


def region(text: str) -> Region:
    """Parse ``x,y,width,height`` for argparse (its error names this function)."""
    return Region.parse(text)


def watch_time(text: str) -> float:
    """Parse the seconds `health` watches for; in a shorter time a sound timer may not tick."""
    seconds = float(text)
    if not math.isfinite(seconds) or seconds < SHORTEST_WATCH:
        raise argparse.ArgumentTypeError(f"at least {SHORTEST_WATCH} seconds, not {text}")
    return seconds


def add_wait_options(parser: argparse.ArgumentParser, *, after_action: bool) -> None:
    """Add the wait conditions; ``after_action`` for click, key and type, which wait afterwards."""
    if after_action:
        parser.add_argument(
            "--text", dest="pattern", metavar="REGEX", help="then wait for this text"
        )
    else:
        parser.add_argument(
            "pattern", nargs="?", help="regular expression to find in the text on the screen"
        )
    then = "then wait " if after_action else "wait "
    parser.add_argument(
        "--window", metavar="REGEX", help=then + "until the active window has such a title"
    )
    parser.add_argument(
        "--highlighted",
        metavar="REGEX",
        help=then + "until such a line of a menu or a list is the highlighted one",
    )
    parser.add_argument(
        "--change",
        action="store_true",
        help=then + "until the screen (or --region) is not as it was before the input; for a "
        "click: as it was with the pointer there, just before the button went down",
    )
    parser.add_argument(
        "--stable", type=float, default=0.0, metavar="S", help=then + "until it holds S seconds"
    )
    parser.add_argument(
        "--image", type=Path, metavar="PNG", help=then + "until this picture shows (exact)"
    )
    parser.add_argument(
        "--region",
        type=region,
        metavar="X,Y,W,H",
        help="look only here (pixels; for --image, --change and --stable only)",
    )
    parser.add_argument(
        "--fail-text", metavar="REGEX", help="fail at once when this text shows, as an error does"
    )
    parser.add_argument("--timeout", type=float, default=60.0, metavar="S")
    parser.add_argument(
        "--hang-after",
        type=float,
        default=10.0,
        metavar="S",
        help="fail when the BIOS timer stands still this long in real mode (0: never)",
    )
    parser.add_argument(
        "--shot",
        type=Path,
        metavar="PNG",
        help="save the screen at the end; with no wait, once the input has shown and all is still, "
        "or at once if the machine stands still between turns"
        if after_action
        else "save the screen at the end",
    )


def spec_from_args(args: argparse.Namespace) -> WaitSpec | None:
    """Build the wait the options ask for, or None when they ask for none."""
    said = (args.pattern, args.window, args.highlighted, args.image)
    if all(each is None for each in said) and not args.change and args.stable == 0:
        if args.fail_text is not None:
            raise UsageError(
                "--fail-text goes with a wait: a text, --window, --highlighted, --image, "
                "--change, --stable"
            )
        return None
    image = read_png(here(args.image)) if args.image else None
    try:
        return WaitSpec(
            text=args.pattern,
            window=args.window,
            highlighted=args.highlighted,
            image=image,
            change=args.change,
            stable=args.stable,
            region=args.region,
            timeout=args.timeout,
            hang_after=args.hang_after,
            fail_text=args.fail_text,
            image_file=args.image,
        )
    except ValueError as error:
        raise UsageError(str(error)) from error


def save_shot(vm: Vm, out: Path | None, frame: RgbImage | None) -> None:
    """Save the frame, or the screen as it is now, if a file is asked for."""
    if out is None:
        return
    width, height = save_png(frame or vm.frame(), here(out))
    print(f"{out}: {width}x{height}")


def save_failure(vm: Vm, out: Path | None, frame: RgbImage | None) -> None:
    """Save the screen after a failure; if that fails too, only warn: the first failure counts."""
    try:
        save_shot(vm, out, frame)
    except (QmpError, OSError, ValueError) as error:  # QEMU has exited, a dump is cut short
        print(f"wintage: no picture in {out}: {error}", file=sys.stderr)


def print_screen(screen: AnyScreen) -> None:
    """Print the text on the screen; in a graphics mode, each line after its x,y,w,h."""
    print(screen.listing() if isinstance(screen, ScreenText) else screen.text())


def _report(spec: WaitSpec, result: WaitResult) -> None:
    if spec.text is not None and result.screen is not None:
        print_screen(result.screen)
    elif result.found_at is not None:
        x, y = result.found_at
        print(f"found at {x},{y} after {result.elapsed:.1f} s")
    else:
        print(f"{spec.describe()}: after {result.elapsed:.1f} s{spec.how_sure(result)}")


def run_wait(
    vm: Vm, spec: WaitSpec, args: argparse.Namespace, reference: RgbImage | None = None
) -> int:
    """Wait, print the outcome, save --shot."""
    try:
        with telling_loss():
            still = stands_still(vm)
        with awake(vm, still=still):
            result = vm.wait(spec, reference)
    except (WaitTimeoutError, FailureSeenError, UnwatchedError) as error:
        save_failure(vm, args.shot, error.frame)
        raise
    except MachineStateError:
        save_failure(vm, args.shot, None)
        raise
    _report(spec, result)
    frame = vm.frame() if still and args.shot else result.frame  # the picture it stands at
    save_shot(vm, args.shot, frame)
    if still:
        if since := told_since(result.frame, frame):
            print(since)
        print(runs_on(vm) or "the machine stands still again")
    return 0


def before_input(vm: Vm, step: Step, shot: Path | None) -> RgbImage | None:
    """Take the screen that a change counts from, if anybody will look for one.

    Nobody does for a mere ``--shot`` of a machine that stands still between turns. With no screen
    to compare with a click does not wait for what lights up under the pointer: a game would go on.
    It comes before the journal's entry: an input that never began does not belong in a draft.
    """
    if not step.acts or (step.wait is None and (shot is None or stands_still(vm))):
        return None
    return vm.frame()


def rest_for_shot(
    vm: Vm, step: Step, shot: Path | None, before: RgbImage | None
) -> RgbImage | None:
    """After an input with no wait of its own: a picture taken at once shows nothing of it yet.

    Return the picture that what is printed is about. A machine that stands still between turns
    does not run on for it: a game would go on alone.
    """
    if step.wait is not None or shot is None or before is None:
        return None
    try:
        with telling_loss():
            if stands_still(vm):
                return None
            told, frame = come_to_rest(vm, step, before)
    except MachineStateError:
        save_failure(vm, shot, None)
        raise
    print(told)
    return frame


def after_input(vm: Vm, step: Step, args: argparse.Namespace, before: RgbImage | None) -> int:
    """Wait as asked after an input; say at the end if a click hit only the label of a button."""
    try:
        rested = rest_for_shot(vm, step, args.shot, before)
        if step.wait is not None:
            code = run_wait(vm, step.wait, args, before)
        else:
            save_shot(vm, args.shot, rested)
            code = 0
    except (WaitTimeoutError, FailureSeenError, UnwatchedError) as error:
        if told := tell(vm, unless_came(step.missed, step.wait if error.came else None)):
            error.add_note(told)
        raise
    missed = unless_came(step.missed, step.wait)
    waited = step.wait is not None or args.shot is not None
    if told := tell(vm, missed) if waited else tell_later(vm, missed, time.sleep):
        print(f"wintage: {told}", file=sys.stderr)
    return code


def say_failure(error: Exception, code: int, what: str = "") -> int:
    """Print why a command failed, then what else is to be said of it; return the exit code."""
    for line in (f"{what}{error}", *getattr(error, "__notes__", ())):
        print(f"wintage: {line}", file=sys.stderr)
    return code


def health(vm: Vm, seconds: float) -> int:
    """Watch the machine for a few seconds and say whether it lives."""
    first, before = vm.probe(), vm.frame()
    time.sleep(seconds)
    last, after = vm.probe(), vm.frame()
    elapsed = max(last.when - first.when, 1e-6)
    halted = ", halted" if last.registers.halted else ""
    box = diff_box(before, after)
    if box is None:
        changed = "did not change"
    else:
        changed = f"changed in {box}" + (" (cursor-sized: a blink?)" if box.cursor_sized else "")
    print(f"state: {last.status}")
    print(f"cpu: {last.registers.mode} at {last.registers.where}{halted}")
    print(f"bios timer: {ticks_between(first, last) / elapsed:.1f} ticks/s")
    print(f"screen: {after.width}x{after.height}; in {elapsed:.1f} s it {changed}")
    outcome = verdict(first, last)
    print(f"verdict: {outcome}")
    return 0 if outcome == "ok" else EXIT_MACHINE
