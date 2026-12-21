"""Control of a running machine: screen, keyboard and saved states, all over QMP."""

from __future__ import annotations

import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.keys import keys_for_char, parse_combo, send_key_arguments
from wintage.png import encode_png, parse_ppm
from wintage.qmp import QmpClient, QmpError
from wintage.textscreen import (
    BIOS_DATA_AREA,
    BIOS_DATA_AREA_SIZE,
    TextScreen,
    decode_text_buffer,
    parse_bios_data_area,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths

KEY_HOLD_MS = 40
TYPE_PAUSE_S = 0.03
_HMP_ERROR = re.compile(r"^(Error|error):|Could not|does not", re.MULTILINE)


class WaitTimeoutError(TimeoutError):
    """The screen did not show what we waited for."""


class Vm:
    """A running machine, reached through its QMP socket."""

    def __init__(self, machine: Machine, paths: MachinePaths, qmp: QmpClient) -> None:
        """Wrap an open QMP connection; prefer :func:`connect`."""
        self.machine = machine
        self.paths = paths
        self.qmp = qmp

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

    def screenshot(self, out: Path) -> tuple[int, int]:
        """Save the screen as PNG; returns (width, height)."""
        path = self._scratch_file(".ppm")
        try:
            self.qmp.execute("screendump", {"filename": str(path)})
            image = parse_ppm(path.read_bytes())
        finally:
            path.unlink(missing_ok=True)
        out.write_bytes(encode_png(image))
        return image.width, image.height

    def press(self, combo: str) -> None:
        """Press a key combination such as ``ret`` or ``ctrl-alt-delete``."""
        self.qmp.execute("send-key", send_key_arguments(parse_combo(combo), KEY_HOLD_MS))

    def type_text(self, text: str) -> None:
        """Type text on the guest's US keyboard, one character at a time."""
        for char in text:
            self.qmp.execute("send-key", send_key_arguments(keys_for_char(char), KEY_HOLD_MS))
            time.sleep(TYPE_PAUSE_S)

    def wait_for_text(
        self, pattern: str, timeout: float = 60.0, interval: float = 0.5
    ) -> TextScreen:
        """Poll the text screen until a regular expression matches it."""
        regex = re.compile(pattern)
        deadline = time.monotonic() + timeout
        last: TextScreen | None = None
        while True:
            last = self.text_screen()
            if last is not None and regex.search(last.text()):
                return last
            if time.monotonic() >= deadline:
                seen = "a graphics mode" if last is None else last.text()
                raise WaitTimeoutError(f"no {pattern!r} after {timeout:.0f} s; screen:\n{seen}")
            time.sleep(interval)

    def _hmp_checked(self, command_line: str) -> None:
        answer = self.qmp.hmp(command_line).strip()
        if answer and _HMP_ERROR.search(answer):
            raise QmpError(f"{command_line}: {answer}")

    def save_state(self, tag: str) -> None:
        """Save the whole machine (memory and disk) inside its qcow2 disk under a name."""
        self._hmp_checked(f"savevm {tag}")

    def load_state(self, tag: str) -> None:
        """Return to a saved state."""
        self._hmp_checked(f"loadvm {tag}")


@contextmanager
def connect(machine: Machine, paths: MachinePaths, timeout: float = 30.0) -> Iterator[Vm]:
    """Open a QMP connection to a running machine."""
    with QmpClient(paths.qmp_socket, timeout=timeout) as qmp:
        yield Vm(machine, paths, qmp)
