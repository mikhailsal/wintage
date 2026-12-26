"""Control of a running machine: screen, keyboard, mouse and saved states, all over QMP."""

from __future__ import annotations

import contextlib
import re
import shlex
import tempfile
import time
from functools import cached_property, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.cddrive import Put, put
from wintage.clicking import Click, Drop, press, ready
from wintage.fontfiles import FontsMissingError
from wintage.fonts import load_fonts
from wintage.health import BIOS_TICKS, Probe, fpu_loop, parse_registers
from wintage.holding import COMBO_HOLD_S, held_down, keep_down
from wintage.image import Region, crop
from wintage.keys import (
    button_events,
    key_events,
    move_events,
    parse_combo,
)
from wintage.layouts import check_text
from wintage.mouse import BUTTON_HOLD_S, drag, holding, move_to, pointer_place, roll
from wintage.pagelink import PageView, look_at_page
from wintage.playing import RecipeFailedError, play, words_on_screen
from wintage.png import RgbImage, parse_ppm, save_png
from wintage.qmp import QmpClient, QmpClosedError, QmpError
from wintage.reading import Reader
from wintage.recipe import find_recipe
from wintage.textscreen import (
    BIOS_DATA_AREA,
    BIOS_DATA_AREA_SIZE,
    TextScreen,
    decode_text_buffer,
    parse_bios_data_area,
)
from wintage.typist import HalfTypedError, NotTypedError, press_letter, strokes
from wintage.uptake import Uptake, wait_read, wait_seen
from wintage.waiting import WaitSpec, telling_loss, wait
from wintage.win9x import TextModeError, read_front
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager

    from wintage.acting import Outcome
    from wintage.front import Front
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.screentext import ScreenText
    from wintage.waiting import AnyScreen, WaitResult

    Sleep = Callable[[float], None]

PRESS_HOLD_S = 0.1
PRESS_PAUSE_S = 0.04
TYPE_HOLD_S = 0.04
MEMORY_PART = 16 << 20
DOUBLE_PAUSE_S = 0.08  # Windows takes two clicks within 0.5 s as a double one
SAVE_MEMORY_TIMEOUT = 120.0
WRITER_TIMEOUT = 10.0  # s for the last piece of the memory to reach the disk
_STATE_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")  # it goes into a command line
_BOOT_ORDER = re.compile(r"(?!.*(.).*\1)[acdn]{1,3}")
_HMP_ERROR = re.compile(r"^(Error|error):|Could not|does not", re.MULTILINE)


class Vm:
    """A running machine, reached through its QMP socket."""

    def __init__(self, machine: Machine, paths: MachinePaths, qmp: QmpClient) -> None:
        """Wrap an open QMP connection; prefer :func:`connect`."""
        self.machine = machine
        self.paths = paths
        self.qmp = qmp
        self.recipes = Workspace(default_root()).recipes_dir
        self.pictures: Path | None = None  # for pictures that should outlive a throwaway run
        self._last_read: tuple[RgbImage, ScreenText] | None = None  # reading takes about 1 s

    def status(self) -> str:
        """Return the run state: ``running``, ``paused``, ``shutdown`` and so on."""
        result = self.qmp.execute("query-status")
        status = result.get("status") if isinstance(result, dict) else None
        return str(status)

    def _dump(self, suffix: str, command: str, **arguments: object) -> bytes:
        """Return what a QMP command writes to a file."""
        path: Path | None = None
        scratch = self.paths.scratch
        try:
            scratch.mkdir(exist_ok=True)  # without parents: a deleted run must not come back
            with tempfile.NamedTemporaryFile(dir=scratch, suffix=suffix, delete=False) as file:
                path = Path(file.name)
            self.qmp.execute(command, {**arguments, "filename": str(path)})
            return path.read_bytes()
        except FileNotFoundError as error:
            raise QmpClosedError(f"its folder {self.paths.folder} is deleted") from error
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def read_memory(self, address: int, size: int) -> bytes:
        """Bytes of the guest's physical memory."""
        return self._memory("pmemsave", address, size)

    def read_linear(self, address: int, size: int) -> bytes:
        """Bytes of the guest's memory by the address its running program would use."""
        return self._memory("memsave", address, size)

    def _memory(self, command: str, address: int, size: int) -> bytes:
        memory = self._dump(".bin", command, val=address, size=size)
        if len(memory) != size:
            raise QmpError(f"{len(memory)} of {size} bytes of memory: is the disk full?")
        return memory

    def whole_memory(self) -> bytes:
        """Return all of the guest's physical memory, a part at a time while the guest runs.

        QEMU answers when a part is in its file. With a busy disk the whole could take longer than
        an answer is waited for, and the machine would pass for one that hangs.
        """
        size = self.machine.qemu.memory_mb << 20
        parts = range(0, size, MEMORY_PART)
        return b"".join(self.read_memory(at, min(MEMORY_PART, size - at)) for at in parts)

    def text_screen(self) -> TextScreen | None:
        """Return the text screen, or None when the BIOS says a graphics mode is on."""
        state = parse_bios_data_area(self.read_memory(BIOS_DATA_AREA, BIOS_DATA_AREA_SIZE))
        address = state.buffer_address
        if address is None:
            return None
        buffer = self.read_memory(address, state.buffer_size)
        return decode_text_buffer(buffer, state, self.machine.codepage)

    def read_screen(self, frame: RgbImage | None = None, page: PageView | None = None) -> AnyScreen:
        """Return the text on the screen in any mode; of this frame of it, if one is given.

        A graphics mode is read with the bitmap fonts of the machine's own Windows; without
        them this is a FontsMissingError. The text of a web page comes from the proxy, if the
        browser goes through one (see :mod:`wintage.pagelink`): what it says now, or what was
        seen of it before.
        """
        screen = self.text_screen()  # first: a frame taken here is not older than the text
        frame = frame or self.frame()
        if screen is not None and screen.state.draws(frame.width, frame.height):
            return screen
        if self._last_read is None or self._last_read[0] != frame:
            self._last_read = frame, self._reader.read(frame)
        return (page or look_at_page(self, frame)).on(self._last_read[1])

    def front(self, frame: RgbImage | None = None, *, search: bool = True) -> Front:
        """Return the active window and what has the focus, as Windows 95 or 98 itself says.

        A WindowsUnreadError tells why there is nothing to say. The places are cut to the screen
        (this frame of it, if one is given). A text mode shows no windows, though the memory may
        still have some. The first look takes seconds, unless told not to ``search``.
        """
        screen = self.text_screen()  # first, as in read_screen
        frame = frame or self.frame()
        if screen is not None and screen.state.draws(frame.width, frame.height):
            raise TextModeError("the screen is in a text mode")
        return read_front(self, (frame.width, frame.height), search=search)

    @cached_property
    def _reader(self) -> Reader:
        return reader_of(self.machine, self.paths)

    def frame(self) -> RgbImage:
        """Return the screen's pixels, as QEMU's display shows them."""
        return parse_ppm(self._dump(".ppm", "screendump"))

    def screenshot(self, out: Path, region: Region | None = None) -> tuple[int, int]:
        """Save the screen (or a region of it) as PNG; returns (width, height)."""
        return save_png(crop(self.frame(), region), out)

    def registers(self) -> str:
        """Return the CPU registers as QEMU prints them."""
        return self.qmp.hmp("info registers")

    def monitor(self, command: str) -> str:
        """Return the answer to a command of QEMU's monitor."""
        return self.qmp.hmp(command)

    def probe(self) -> Probe:
        """Look at the run state, the BIOS timer and the CPU registers."""
        status = self.status()
        ticks = int.from_bytes(self.read_memory(BIOS_TICKS, 4), "little")
        registers = parse_registers(self.registers())
        loop = fpu_loop(registers, lambda: parse_registers(self.registers()), self.read_memory)
        return Probe(time.monotonic(), status, ticks, registers, loop)

    def wait(
        self,
        spec: WaitSpec,
        reference: RgbImage | None = None,
        sleep: Sleep = time.sleep,
    ) -> WaitResult:
        """Wait as the spec says (see :mod:`wintage.waiting`); ``sleep`` may raise to end it."""
        with telling_loss():
            return wait(self, spec, reference, sleep=sleep)

    def press(self, combo: str, sleep: Sleep | None = None, seconds: float = 0.0) -> None:
        """Press a key combination such as ``ret``, and release it, if asked after some seconds.

        ``sleep`` may raise to end it, here and in :meth:`type_text`: the keys go up first. It is
        called before a key goes down too, with 0.

        A key named by a Russian letter, as in ``alt-ф``, is pressed in the Russian layout. In
        Windows it stays on: the letters of the menu that opens need it too.
        """
        rest = sleep or time.sleep
        keys = parse_combo(combo)
        press_letter(self, combo, rest, lambda: self._press(keys, rest, seconds))

    def _press(self, keys: tuple[str, ...], sleep: Sleep, seconds: float) -> None:
        sleep(0)
        self.wait_read(sleep)
        if seconds:
            keep_down(self, keys, seconds, sleep)
        elif len(keys) == 1:
            with self._held(keys):
                sleep(PRESS_HOLD_S)
        else:
            self._press_together(keys, sleep)
        sleep(PRESS_PAUSE_S)

    def _press_together(self, keys: tuple[str, ...], sleep: Sleep) -> None:
        uptake = Uptake(self, keys, sleep)  # may take seconds
        sleep(0)
        with contextlib.ExitStack() as down:
            parts = [keys[at : at + 1] for at in range(len(keys))] if uptake.tells else [keys]
            for at, part in enumerate(parts):
                if at:
                    self._see_read(keys[:at], sleep)
                    uptake.aim()
                down.enter_context(self._held(part))
                uptake.wait()
            self._see_read(keys, sleep)
            if uptake.tells:
                uptake.settle()
            else:
                wait_seen(self, keys, sleep)
                sleep(COMBO_HOLD_S)

    def _see_read(self, keys: tuple[str, ...], sleep: Sleep) -> None:
        try:
            self.wait_read(sleep)
        except NotTypedError as error:
            raise HalfTypedError(f"{error} ({'-'.join(keys)} went down)") from error

    def wait_read(self, sleep: Sleep) -> float:
        """Wait until the guest has read all keys; return the seconds, or raise NotTypedError."""
        return wait_read(self, sleep)

    def type_text(self, text: str, sleep: Sleep | None = None) -> None:
        """Type Latin and Russian text, one character at a time.

        The keyboard layout is changed where a letter needs it. In Windows it stays so; in DOS it
        goes back to Latin before each Enter and at the end. A NotTypedError tells that it cannot
        be changed (see :mod:`wintage.typist`).
        """
        sleep = sleep or time.sleep
        check_text(text)  # all of it, or nothing
        with contextlib.closing(strokes(self, text, sleep)) as all_keys:
            for keys in all_keys:
                sleep(0)
                with self._held(keys):
                    sleep(TYPE_HOLD_S)
                # Programs have a buffer too, DOS one of 16 keys: do not hurry.
                sleep(TYPE_HOLD_S * (2 * len(keys) - 1))

    def move_mouse(self, dx: int, dy: int) -> None:
        """Move the mouse by so many of its own units; Windows makes pixels of them its own way."""
        self.qmp.execute("input-send-event", move_events(dx, dy))

    def move_to(self, place: tuple[int, int], sleep: Sleep | None = None) -> None:
        """Bring the mouse pointer to a place of the screen, x and y in pixels."""
        move_to(self, place, sleep or time.sleep)

    def pointer_place(self) -> tuple[int, int] | None:
        """Return where the mouse pointer is; None if that is not known, as in a text mode."""
        return pointer_place(self)

    def press_button(
        self, button: str = "left", *, double: bool = False, sleep: Sleep | None = None
    ) -> None:
        """Press a mouse button where the pointer is, once or twice, and release it."""
        sleep = sleep or time.sleep
        for pause in (0, DOUBLE_PAUSE_S) if double else (0,):
            sleep(pause)
            with held_down(
                self.qmp, button_events(button, down=True), button_events(button, down=False)
            ):
                sleep(BUTTON_HOLD_S)

    def roll(self, notches: int, sleep: Sleep | None = None) -> None:
        """Turn the mouse wheel: down with a number above 0, up with one below."""
        roll(self, notches, sleep or time.sleep)

    def holding(self, keys: tuple[str, ...], sleep: Sleep) -> AbstractContextManager[None]:
        """Keep ctrl or shift down while the mouse does something."""
        return holding(self, keys, sleep)

    def drag_to(
        self, place: tuple[int, int], button: str, sleep: Sleep, held: tuple[str, ...] = ()
    ) -> None:
        """Press a mouse button where the pointer is, and release it at another place."""
        drag(self, place, button, sleep, held)

    def click(
        self,
        text: str | Click | None = None,
        *,
        at: tuple[int, int] | None = None,
        button: str = "left",
        double: bool = False,
        drop: Drop | None = None,
    ) -> None:
        """Click on a text (a regular expression) or at a place; NotClickedError if it cannot.

        With ``drop`` hold the button until there: ``Drop("Bin")``, ``Drop(by=(50, 0))``. Or give
        it whole, as with keys held meanwhile: ``Click("a.txt", hold=("ctrl",))``.
        """
        beside = (at, button, double, drop) != (None, "left", False, None)
        if isinstance(text, Click) and beside:
            raise ValueError("a whole Click says it all: nothing goes beside it")
        click = text if isinstance(text, Click) else Click(text, at, button, double, drop)
        with ready(self, click, self.frame(), time.sleep) as aimed:
            press(self, click, aimed, time.sleep)

    def _held(self, keys: tuple[str, ...]) -> AbstractContextManager[None]:
        """Keep keys down together.

        Not QMP's ``send-key``: it waits after every key of a combination, going down and up.
        """
        return held_down(self.qmp, key_events(keys, down=True), key_events(keys[::-1], down=False))

    def wait_for_text(
        self,
        pattern: str,
        timeout: float = 60.0,
        interval: float = 0.5,
        hang_after: float = WaitSpec.hang_after,
    ) -> AnyScreen:
        """Poll the screen's text until a regular expression matches it.

        ``hang_after=0`` is for a program that stops the BIOS timer on purpose.
        """
        spec = WaitSpec(text=pattern, timeout=timeout, interval=interval, hang_after=hang_after)
        result = self.wait(spec)
        if result.screen is None:  # the condition holds only on a screen that was read
            raise AssertionError("text wait ended without a screen")
        return result.screen

    def play(self, recipe: str | Path, /, **values: str) -> Outcome:
        """Play a recipe: a ``.toml`` file, or one of wintage's own by its name.

        Return the outcome of the last step. If a step fails, a RecipeFailedError tells which one,
        what it waited for and what the screen says, and names the file with its picture.
        """
        loaded = find_recipe(self.recipes / self.machine.name, recipe)
        played = play(self, loaded, values)
        if played.ok:
            return played.outcome
        frame, picture = played.outcome.frame, ""
        if frame is not None:
            try:
                file = self.failure_picture(loaded.name)
                save_png(frame, file)
                picture = f"\npicture: {file}"
            except OSError as error:  # the recipe's own failure counts, not this one
                picture = f"\nno picture: {error}"
        words = words_on_screen(self, played.outcome)
        raise RecipeFailedError(f"{played.end}{picture}\nscreen:\n{words}", played.outcome)

    def failure_picture(self, recipe: str) -> Path:
        """Return where to put the picture of a recipe that failed."""
        folder = self.pictures or self.paths.scratch
        folder.mkdir(parents=self.pictures is not None, exist_ok=True)  # see _dump
        return folder / f"{recipe}-failed.png"

    def _hmp_checked(self, command_line: str) -> None:
        answer = self.qmp.hmp(command_line).strip()
        if answer and _HMP_ERROR.search(answer):
            raise QmpError(f"{command_line}: {answer}")

    def put(self, *files: Path) -> Put:
        """Give the guest files and folders of this computer, on a CD (see wintage.cddrive)."""
        return put(self, files)

    def set_boot_order(self, drives: str) -> None:
        """Boot from these drives (``d``: the CD, ``c``: the disk) from the next reset on.

        It holds until it is set again or the machine is started anew. One case is lost: while
        the ``once`` drive of a start waits for its first reset, that reset brings the order of
        the machine's definition back, whatever is set before it.
        """
        answer = self.qmp.hmp(f"boot_set {boot_order(drives)}").strip()
        if "now set to" not in answer:
            raise QmpError(f"boot_set {drives}: {answer or 'no answer'}")

    def save_state(self, tag: str) -> None:
        """Save the whole machine (memory and disk) inside its qcow2 disk under a name."""
        self._hmp_checked(f"savevm {_checked_tag(tag)}")

    def load_state(self, tag: str) -> None:
        """Return to a saved state."""
        self._hmp_checked(f"loadvm {_checked_tag(tag)}")

    def save_memory(self, out: Path) -> None:
        """Pause the machine and write its memory and devices, without the disk, to a file.

        The machine stays paused, so its disk keeps matching the file; if saving fails, it
        runs on. ``throwaway.save_ready`` keeps the two together.
        """
        try:
            self.qmp.execute("stop")
            out.unlink(missing_ok=True)
            self._write_memory(out)
        except BaseException:  # also Ctrl+C: a machine left paused looks hung
            self.go_on()
            raise

    def go_on(self) -> None:
        """Run on after a memory save that failed or is not wanted, if QEMU is still there.

        The connection is a new one: an interrupted one may still get the answer to an old command.
        """
        self.qmp.close()
        with contextlib.suppress(OSError, QmpError):
            self.qmp.connect()
            with contextlib.suppress(QmpError):  # nothing to cancel is no reason to stay paused
                self.qmp.execute("migrate_cancel")
            self.qmp.execute("cont")

    def _write_memory(self, out: Path) -> None:
        # QEMU does not look at how `cat` ended, and a full disk can cut off the last piece.
        # So the file gets its name only when `cat` has written all of it.
        part, done = shlex.quote(f"{out}.part"), shlex.quote(str(out))
        self.qmp.execute("migrate", {"uri": f"exec:cat > {part} && mv {part} {done}"})
        deadline = time.monotonic() + SAVE_MEMORY_TIMEOUT
        while (status := self._migration_status()) != "completed":
            if status in ("failed", "cancelled") or time.monotonic() > deadline:
                raise QmpError(f"saving the memory to {out}: {status}")
            time.sleep(0.05)
        deadline = time.monotonic() + WRITER_TIMEOUT  # `cat` and `mv` may end after QEMU is done
        while not out.is_file():
            if time.monotonic() < deadline:
                time.sleep(0.01)
                continue
            Path(f"{out}.part").unlink(missing_ok=True)
            raise QmpError(f"saving the memory to {out}: not all of it was written (disk full?)")

    def _migration_status(self) -> str:
        result = self.qmp.execute("query-migrate")
        return str(result.get("status")) if isinstance(result, dict) else "unknown"


def reader_of(machine: Machine, paths: MachinePaths) -> Reader:
    """Return what reads this machine's graphics screens; it need not run."""
    folder = paths.fonts
    stamp = folder.stat().st_mtime_ns if folder.is_dir() else 0
    reader = _reader_for(folder, machine.codepage, stamp)
    if not reader.fonts:
        message = "a graphics mode, and no fonts to read it with: run `wintage fonts"
        raise FontsMissingError(f"{message} {machine.name}`")
    return reader


@lru_cache(maxsize=4)
def _reader_for(folder: Path, codepage: str, _stamp: int) -> Reader:
    """Keep the readers: one takes a second to make. The stamp tells new fonts from old ones."""
    return Reader(load_fonts(folder, codepage))


def boot_order(drives: str) -> str:
    """Check an order of drives (argparse names this function in its error)."""
    if not _BOOT_ORDER.fullmatch(drives):
        raise ValueError(f"bad boot order {drives!r}: one to three of a, c, d, n, each once")
    return drives


def _checked_tag(tag: str) -> str:
    if not _STATE_TAG.match(tag):
        raise ValueError(f"bad name of a saved state {tag!r}: letters, digits, dashes, dots")
    return tag


@contextlib.contextmanager
def connect(machine: Machine, paths: MachinePaths, timeout: float = 30.0) -> Iterator[Vm]:
    """Open a QMP connection to a running machine."""
    with QmpClient(paths.qmp_socket, timeout=timeout) as qmp:
        yield Vm(machine, paths, qmp)
