"""Control of a running machine: screen, keyboard, mouse and saved states, all over QMP."""

from __future__ import annotations

import contextlib
import re
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import Step, perform
from wintage.carried import here
from wintage.cddrive import Put, put, put_back
from wintage.clicking import Click, Drop, press, ready
from wintage.faces import load_faces
from wintage.fontfiles import FontsMissingError
from wintage.fonts import load_fonts
from wintage.health import BIOS_TICKS, Probe, fpu_loop, parse_registers
from wintage.holding import COMBO_HOLD_S, held_down, keep_down
from wintage.image import Region, crop
from wintage.keys import (
    key_events,
    move_events,
    parse_combo,
)
from wintage.labels import log, look
from wintage.layouts import check_text
from wintage.memoryfile import go_on, save_memory
from wintage.mouse import drag, holding, move_to, pointer_place, pointer_places, press_at, roll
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
from wintage.turns import Turn, awake, stands_still
from wintage.typist import HalfTypedError, NotTypedError, press_letter, strokes
from wintage.uptake import Uptake, wait_read, wait_seen
from wintage.waiting import WaitSpec, telling_loss, wait
from wintage.win9x import TextModeError, read_front
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from contextlib import AbstractContextManager

    from wintage.acting import Outcome
    from wintage.front import Front
    from wintage.machine import Machine
    from wintage.playing import Played
    from wintage.qemu import MachinePaths
    from wintage.recipe import Recipe
    from wintage.screentext import ScreenText
    from wintage.waiting import AnyScreen, WaitResult

    Sleep = Callable[[float], None]

PRESS_HOLD_S = 0.1
PRESS_PAUSE_S = 0.04
TYPE_HOLD_S = 0.04
MEMORY_PART = 16 << 20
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
        self._last_read: tuple[RgbImage, Reader, ScreenText] | None = None  # it takes about 1 s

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

        A graphics mode is read with the fonts of the machine's own Windows; without
        them this is a FontsMissingError. The text of a web page comes from the proxy, if the
        browser goes through one (see :mod:`wintage.pagelink`): what it says now, or what was
        seen of it before.
        """
        screen = self.text_screen()  # first: a frame taken here is not older than the text
        frame = frame or self.frame()
        if screen is not None and screen.state.draws(frame.width, frame.height):
            return screen
        reader = reader_of(self.machine, self.paths)  # `wintage fonts` may have added a face
        if self._last_read is None or self._last_read[:2] != (frame, reader):
            self._last_read = frame, reader, reader.read(frame)
        return (page or look_at_page(self, frame)).on(self._last_read[2])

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

    def move_to(self, place: tuple[int, int], sleep: Sleep | None = None) -> float:
        """Bring the mouse pointer to x,y in pixels; return how long ago its last move was."""
        return move_to(self, place, sleep or time.sleep)

    def pointer_place(self) -> tuple[int, int] | None:
        """Return where the mouse pointer is; None if that is not known, as in a text mode."""
        return pointer_place(self)

    def pointer_places(self) -> list[tuple[int, int]]:
        """Return all places where it may be, the likeliest first: what holds it may differ."""
        return pointer_places(self)

    def press_button(
        self,
        button: str = "left",
        *,
        double: bool = False,
        sleep: Sleep | None = None,
        at: tuple[int, int] | None = None,
    ) -> None:
        """Press a mouse button where the pointer is, once or twice, and release it.

        If that is not ``at``, a NotClickedError says so; a PressedError once the button went down.
        """
        press_at(self, button, sleep or time.sleep, double=double, at=at)

    def roll(self, notches: int, sleep: Sleep | None = None) -> None:
        """Turn the mouse wheel: down with a number above 0, up with one below."""
        roll(self, notches, sleep or time.sleep)

    def holding(self, keys: tuple[str, ...], sleep: Sleep) -> AbstractContextManager[None]:
        """Keep ctrl or shift down while the mouse does something."""
        return holding(self, keys, sleep)

    def drag_to(
        self,
        place: tuple[int, int],
        button: str = "left",
        sleep: Sleep | None = None,
        held: tuple[str, ...] = (),
        at: tuple[int, int] | None = None,
    ) -> None:
        """Press a mouse button where the pointer is, which must be ``at``; release it elsewhere."""
        drag(self, (at, place), button, sleep or time.sleep, held)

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
        start = self.frame()
        with ready(self, click, start, time.sleep) as aimed:
            press(self, click, aimed, time.sleep)
        log(self, look(self, click, aimed, start), time.sleep)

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
        played = self.go_through(loaded, values)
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

    def go_through(self, recipe: Recipe, values: Mapping[str, str]) -> Played:
        """Do the steps of a recipe; how it went is told, not raised."""
        return play(self, recipe, values)

    def perform(self, step: Step) -> Outcome:
        """Click, type, press, then wait, all in one step; how it ended is told, not raised."""
        return perform(self, step)

    def turn(self, *moves: str, frames: int = 1, go_on: bool = False) -> Outcome:
        """Make moves (``up:0.5``, ``click@3,2``: see wintage.moves); then it all stands still."""
        return self.perform(Step(turn=Turn(moves, frames, go_on)))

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
        with awake(self, still=stands_still(self)):
            return put(self, [here(file) for file in files])

    def put_back(self) -> str | None:
        """Take that CD out, put in the one from before; return its file."""
        with awake(self, still=stands_still(self)):
            return put_back(self)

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
        save_memory(self.qmp, out)

    def go_on(self) -> None:
        """Run on after a turn, or a memory save that is not wanted, if QEMU is still there."""
        go_on(self.qmp)


def reader_of(machine: Machine, paths: MachinePaths) -> Reader:
    """Return what reads this machine's graphics screens; it need not run."""
    folders = paths.fonts, paths.faces
    stamps = tuple(folder.stat().st_mtime_ns if folder.is_dir() else 0 for folder in folders)
    reader = _reader_for(folders, machine.codepage, stamps)
    if not reader.fonts:
        message = "a graphics mode, and no fonts to read it with: run `wintage fonts"
        raise FontsMissingError(f"{message} {machine.name}`")
    return reader


@lru_cache(maxsize=4)
def _reader_for(folders: tuple[Path, Path], codepage: str, _stamps: tuple[int, ...]) -> Reader:
    """Keep the readers: one takes a second to make. The stamps tell new fonts from old ones."""
    return Reader([*load_fonts(folders[0], codepage), *load_faces(folders[1])])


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
