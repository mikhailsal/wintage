"""Control of a running machine: screen, keyboard and saved states, all over QMP."""

from __future__ import annotations

import contextlib
import re
import shlex
import tempfile
import time
from functools import cached_property, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.fontfiles import FontsMissingError
from wintage.fonts import load_fonts
from wintage.health import BIOS_TICKS, Probe, parse_registers
from wintage.image import Region, crop
from wintage.keys import BIOS_SHIFT_FLAGS, key_events, keys_for_char, parse_combo, seen_down
from wintage.png import RgbImage, encode_png, parse_ppm
from wintage.qmp import QmpClient, QmpClosedError, QmpError
from wintage.reading import Reader
from wintage.textscreen import (
    BIOS_DATA_AREA,
    BIOS_DATA_AREA_SIZE,
    TextScreen,
    decode_text_buffer,
    parse_bios_data_area,
)
from wintage.waiting import MachineStateError, WaitSpec, WaitTimeoutError, wait

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.screentext import ScreenText
    from wintage.waiting import AnyScreen, WaitResult

    Sleep = Callable[[float], None]

PRESS_HOLD_S = 0.1
PRESS_PAUSE_S = 0.04
# Windows 98 looks whether ctrl is still down when it gets round to esc, and on a busy host that
# is late: right after a ready point, 7 of 8 ctrl-esc were lost when released as soon as the guest
# had seen ctrl, 1 of 8 when 0.25 s later, 0 of 17 when 0.5 s later. A single key is not lost.
COMBO_HOLD_S = 0.6
COMBO_SEEN_S = 2.0  # wait no longer than this for the guest to see the keys
TYPE_HOLD_S = 0.04
SAVE_MEMORY_TIMEOUT = 120.0
WRITER_TIMEOUT = 10.0  # s for the last piece of the memory to reach the disk
_STATE_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")  # it goes into a command line
_HMP_ERROR = re.compile(r"^(Error|error):|Could not|does not", re.MULTILINE)


@contextlib.contextmanager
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


class Vm:
    """A running machine, reached through its QMP socket."""

    def __init__(self, machine: Machine, paths: MachinePaths, qmp: QmpClient) -> None:
        """Wrap an open QMP connection; prefer :func:`connect`."""
        self.machine = machine
        self.paths = paths
        self.qmp = qmp
        self._last_read: tuple[RgbImage, ScreenText] | None = None  # reading takes about 1 s

    def status(self) -> str:
        """Return the run state: ``running``, ``paused``, ``shutdown`` and so on."""
        result = self.qmp.execute("query-status")
        status = result.get("status") if isinstance(result, dict) else None
        return str(status)

    def _scratch_file(self, suffix: str) -> Path:
        self.paths.scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.paths.scratch, suffix=suffix, delete=False) as f:
            return Path(f.name)

    def read_memory(self, address: int, size: int) -> bytes:
        """Bytes of the guest's physical memory."""
        path = self._scratch_file(".bin")
        try:
            self.qmp.execute("pmemsave", {"val": address, "size": size, "filename": str(path)})
            return path.read_bytes()
        finally:
            path.unlink(missing_ok=True)

    def text_screen(self) -> TextScreen | None:
        """Return the text screen, or None when the BIOS says a graphics mode is on."""
        state = parse_bios_data_area(self.read_memory(BIOS_DATA_AREA, BIOS_DATA_AREA_SIZE))
        address = state.buffer_address
        if address is None:
            return None
        buffer = self.read_memory(address, state.buffer_size)
        return decode_text_buffer(buffer, state, self.machine.codepage)

    def read_screen(self, frame: RgbImage | None = None) -> AnyScreen:
        """Return the text on the screen in any mode; of this frame of it, if one is given.

        A graphics mode is read with the bitmap fonts of the machine's own Windows; without
        them this is a FontsMissingError.
        """
        screen = self.text_screen()
        frame = frame or self.frame()
        if screen is not None and screen.state.draws(frame.width, frame.height):
            return screen
        if self._last_read is None or self._last_read[0] != frame:
            self._last_read = frame, self._reader.read(frame)
        return self._last_read[1]

    @cached_property
    def _reader(self) -> Reader:
        folder = self.paths.fonts
        stamp = folder.stat().st_mtime_ns if folder.is_dir() else 0
        reader = _reader_for(folder, self.machine.codepage, stamp)
        if not reader.fonts:
            name = self.machine.name
            message = f"a graphics mode, and no fonts to read it with: run `wintage fonts {name}`"
            raise FontsMissingError(message)
        return reader

    def frame(self) -> RgbImage:
        """Return the screen's pixels, as QEMU's display shows them."""
        path = self._scratch_file(".ppm")
        try:
            self.qmp.execute("screendump", {"filename": str(path)})
            return parse_ppm(path.read_bytes())
        finally:
            path.unlink(missing_ok=True)

    def screenshot(self, out: Path, region: Region | None = None) -> tuple[int, int]:
        """Save the screen (or a region of it) as PNG; returns (width, height)."""
        return save_png(crop(self.frame(), region), out)

    def probe(self) -> Probe:
        """Look at the run state, the BIOS timer and the CPU registers."""
        status = self.status()
        ticks = int.from_bytes(self.read_memory(BIOS_TICKS, 4), "little")
        registers = parse_registers(self.qmp.hmp("info registers"))
        return Probe(time.monotonic(), status, ticks, registers)

    def wait(
        self,
        spec: WaitSpec,
        reference: RgbImage | None = None,
        sleep: Sleep = time.sleep,
    ) -> WaitResult:
        """Wait as the spec says (see :mod:`wintage.waiting`); ``sleep`` may raise to end it."""
        with telling_loss():
            return wait(self, spec, reference, sleep=sleep)

    def press(self, combo: str, sleep: Sleep | None = None) -> None:
        """Press a key combination such as ``ret`` or ``ctrl-alt-delete`` and release it.

        ``sleep`` may raise to end it, here and in :meth:`type_text`: the keys go up first. It is
        called before a key goes down too, with 0.
        """
        sleep = sleep or time.sleep
        keys = parse_combo(combo)
        sleep(0)
        with self._held(keys):
            if len(keys) > 1:
                self._wait_seen(keys, sleep)
            sleep(PRESS_HOLD_S if len(keys) == 1 else COMBO_HOLD_S)
        sleep(PRESS_PAUSE_S)

    def type_text(self, text: str, sleep: Sleep | None = None) -> None:
        """Type text on the guest's US keyboard, one character at a time."""
        sleep = sleep or time.sleep
        strokes = [keys_for_char(char) for char in text]  # all of it, or nothing
        for keys in strokes:
            sleep(0)
            with self._held(keys):
                sleep(TYPE_HOLD_S)
            # The keyboard's buffer holds 16 bytes: a shifted character gets twice the time.
            sleep(TYPE_HOLD_S * (2 * len(keys) - 1))

    @contextlib.contextmanager
    def _held(self, keys: tuple[str, ...]) -> Iterator[None]:
        """Keep keys down together.

        Not QMP's ``send-key``: it waits after every key of a combination, going down and up.
        """
        up = key_events(keys[::-1], down=False)
        try:
            self.qmp.execute("input-send-event", key_events(keys, down=True))
            yield
            self.qmp.execute("input-send-event", up)
        except BaseException:  # a key left down would spoil everything typed later
            self._release(up)
            raise

    def _release(self, up: dict[str, object]) -> None:
        """Let keys go after a failure, as well as it can be done."""
        if not self.qmp.unanswered:
            with contextlib.suppress(OSError, QmpError):
                self.qmp.execute("input-send-event", up)
                return
        # The connection is lost, or an answer may still be on its way: begin anew.
        with contextlib.suppress(OSError, QmpError):
            self.qmp.close()
            self.qmp.connect()
            self.qmp.execute("input-send-event", up)

    def _wait_seen(self, keys: tuple[str, ...], sleep: Sleep) -> None:
        """Wait until the guest knows that shift, ctrl and alt are down, if it ever tells."""
        deadline = time.monotonic() + COMBO_SEEN_S
        while time.monotonic() < deadline:
            if seen_down(keys, self.read_memory(BIOS_SHIFT_FLAGS, 1)[0]):
                return
            sleep(0.02)

    def wait_for_text(
        self, pattern: str, timeout: float = 60.0, interval: float = 0.5
    ) -> AnyScreen:
        """Poll the screen's text until a regular expression matches it."""
        result = self.wait(WaitSpec(text=pattern, timeout=timeout, interval=interval))
        if result.screen is None:  # the condition holds only on a screen that was read
            raise AssertionError("text wait ended without a screen")
        return result.screen

    def _hmp_checked(self, command_line: str) -> None:
        answer = self.qmp.hmp(command_line).strip()
        if answer and _HMP_ERROR.search(answer):
            raise QmpError(f"{command_line}: {answer}")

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


@lru_cache(maxsize=4)
def _reader_for(folder: Path, codepage: str, _stamp: int) -> Reader:
    """Keep the readers: one takes a second to make. The stamp tells new fonts from old ones."""
    return Reader(load_fonts(folder, codepage))


def _checked_tag(tag: str) -> str:
    if not _STATE_TAG.match(tag):
        raise ValueError(f"bad name of a saved state {tag!r}: letters, digits, dashes, dots")
    return tag


def save_png(image: RgbImage, out: Path) -> tuple[int, int]:
    """Write the image as PNG; returns (width, height)."""
    out.write_bytes(encode_png(image))
    return image.width, image.height


@contextlib.contextmanager
def connect(machine: Machine, paths: MachinePaths, timeout: float = 30.0) -> Iterator[Vm]:
    """Open a QMP connection to a running machine."""
    with QmpClient(paths.qmp_socket, timeout=timeout) as qmp:
        yield Vm(machine, paths, qmp)
