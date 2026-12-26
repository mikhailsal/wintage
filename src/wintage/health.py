"""Is the machine alive? Facts from QEMU that need nothing from the guest.

A probe reads the run state, the BIOS timer tick count and the CPU registers. The tick count
(a dword at 0x46C) grows 18.2 times a second while the BIOS timer interrupt is delivered. In
real mode (DOS, IO.SYS, BIOS menus, setup's text part) every PC program relies on it, so a
count that stands still for seconds means interrupts no longer arrive and the guest waits
forever: the hang of Windows 98 after a reboot with a local APIC (docs/win98se-install.md). In
protected mode (Windows itself) the count says nothing, and only the screen does.

A processor can also go round for ever while the timer runs: when Windows 98 restarts itself
without the computer, it may leave CR0.TS set on its way back to real mode. The first instruction
of the numeric processor (FPU) then raises exception 7, whose handler in the BIOS only returns,
to the same instruction. Read together, the registers and a few bytes of memory prove it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

BIOS_TICKS = 0x46C
TICKS_PER_SECOND = 18.2065
TICKS_PER_DAY = 0x1800B0  # the BIOS wraps the count at midnight

# States of QEMU that pass by themselves: it starts, or saves or loads the machine.
PASSING = frozenset({"prelaunch", "inmigrate", "restore-vm", "save-vm", "finish-migrate"})

_CR0 = re.compile(r"\bCR0=([0-9a-fA-F]+)")
_EFLAGS = re.compile(r"\bEFL=([0-9a-fA-F]+)")
_EIP = re.compile(r"\bEIP=([0-9a-fA-F]+)")
_CS = re.compile(r"^CS\s*=([0-9a-fA-F]+)", re.MULTILINE)
_SS = re.compile(r"^SS\s*=([0-9a-fA-F]+)", re.MULTILINE)
_ESP = re.compile(r"\bESP=([0-9a-fA-F]+)")
_HALTED = re.compile(r"\bHLT=([01])")
_IDT = re.compile(r"^IDT\s*=\s*([0-9a-fA-F]+)", re.MULTILINE)
_A20_OFF = re.compile(r"\bA20=0")
_CR0_PE = 0x1
_CR0_MP = 0x2
_CR0_TS = 0x8
_EFLAGS_VM = 0x20000
_VECTOR_7 = 7 * 4  # where the table has the address of the handler of "no FPU available"
_IRET = b"\xcf"
_FPU = range(0xD8, 0xE0)  # the first byte of an instruction of the FPU
_FWAIT = 0x9B
_A20 = 1 << 20
_LOOKS = 4  # one may find the processor at the timer's interrupt
_SEGMENTS = b"\x26\x2e\x36\x3e\x64\x65\x66\x67"  # what may stand before it


@dataclass(frozen=True)
class Registers:
    """The CPU state that tells what kind of code runs."""

    real_mode: bool  # CR0.PE clear: BIOS, DOS before a memory manager, IO.SYS
    v86: bool  # EFLAGS.VM: a DOS program under EMM386 or Windows
    halted: bool  # the CPU sleeps until an interrupt (HLT)
    cs: int
    eip: int
    ss: int = 0
    esp: int = 0
    cr0: int = 0
    idt: int = 0  # where the table of interrupts begins
    a20: bool = True  # without it address bit 20 is always 0

    @property
    def where(self) -> str:
        """Return the address as CS:EIP."""
        return f"{self.cs:04x}:{self.eip:08x}"

    @property
    def mode(self) -> str:
        """Return the CPU mode in words."""
        if self.real_mode:
            return "real mode"
        return "virtual 8086 mode" if self.v86 else "protected mode"


def _hex(regex: re.Pattern[str], text: str) -> int:
    match = regex.search(text)
    if match is None:
        raise ValueError(f"no {regex.pattern} in the register dump")
    return int(match.group(1), 16)


def parse_registers(dump: str) -> Registers:
    """Read the HMP ``info registers`` dump of an x86 CPU."""
    halted = _HALTED.search(dump)
    return Registers(
        real_mode=not _hex(_CR0, dump) & _CR0_PE,
        v86=bool(_hex(_EFLAGS, dump) & _EFLAGS_VM),
        halted=halted is not None and halted.group(1) == "1",
        cs=_hex(_CS, dump),
        eip=_hex(_EIP, dump),
        ss=_hex(_SS, dump),
        esp=_hex(_ESP, dump),
        cr0=_hex(_CR0, dump),
        idt=int(table[1], 16) if (table := _IDT.search(dump)) else 0,
        a20=_A20_OFF.search(dump) is None,
    )


def fpu_loop(
    registers: Registers, again: Callable[[], Registers], read: Callable[[int, int], bytes]
) -> str | None:
    """Return the address of an FPU instruction that is tried for ever; None if there is none.

    ``again`` reads the registers once more, ``read`` gives bytes of the physical memory.
    """
    for look in range(_LOOKS):
        now = registers if look == 0 else again()
        if now.halted or not (now.real_mode and now.cr0 & _CR0_TS):
            return None  # with TS set the FPU raises exception 7
        memory = _Memory(now.a20, read)
        offset, segment = _pair(memory.at(now.idt + _VECTOR_7, 4))
        if memory.of(segment, offset, 1) != _IRET:
            return None
        if found := _caught(now, segment * 16 + offset, memory):
            return found
    return None


@dataclass(frozen=True)
class _Memory:
    """The memory as real mode sees it."""

    a20: bool
    read: Callable[[int, int], bytes]

    def at(self, address: int, size: int) -> bytes:
        return self.read(address if self.a20 else address & ~_A20, size)

    def of(self, segment: int, offset: int, size: int) -> bytes:
        return self.at(segment * 16 + (offset & 0xFFFF), size)


def _caught(now: Registers, handler: int, memory: _Memory) -> str | None:
    """Look for the processor at the instruction, or at the handler that sends it back there."""
    here = now.eip & 0xFFFF, now.cs
    if here[1] * 16 + here[0] == handler:
        frame = memory.of(now.ss, now.esp, 2) + memory.of(now.ss, now.esp + 2, 2)
        here = _pair(frame)
    code = memory.of(here[1], here[0], 4).lstrip(_SEGMENTS)
    raises = code and (code[0] in _FPU or (code[0] == _FWAIT and now.cr0 & _CR0_MP))
    return f"{here[1]:04x}:{here[0]:04x}" if raises else None


def _pair(data: bytes) -> tuple[int, int]:
    """Read an address of real mode: the offset, then the segment."""
    return int.from_bytes(data[:2], "little"), int.from_bytes(data[2:4], "little")


@dataclass(frozen=True)
class Probe:
    """One look at the machine."""

    when: float  # time.monotonic() of the look
    status: str  # QEMU's run state: running, paused, shutdown, ...
    ticks: int  # the BIOS timer tick count
    registers: Registers
    loop: str | None = None  # where the FPU keeps it for ever (:func:`fpu_loop`)


def ticks_between(first: Probe, last: Probe) -> int:
    """Return how many timer ticks passed from one probe to the other (across midnight too)."""
    return (last.ticks - first.ticks) % TICKS_PER_DAY


def timer_stopped(first: Probe, last: Probe) -> bool:
    """Tell whether the BIOS timer stood still between two probes that both found real mode.

    Only real mode counts: there the timer must run; in protected mode it need not.
    """
    running = first.status == last.status == "running"
    real = first.registers.real_mode and last.registers.real_mode
    return running and real and ticks_between(first, last) == 0


def hung(first: Probe, last: Probe) -> bool:
    """Tell whether nothing can come of the machine any more, as far as two probes show it."""
    return _looping(first, last) or timer_stopped(first, last)


def _looping(first: Probe, last: Probe) -> bool:
    return last.loop is not None and first.loop == last.loop


def verdict(first: Probe, last: Probe) -> str:
    """Return ``ok``, ``not running (<state>)`` or ``hung: <why>`` for two probes."""
    if last.status == "paused":
        return "paused: it stands still between turns (`wintage turn NAME --go-on` lets it run)"
    if last.status != "running":
        return f"not running ({last.status})"
    if _looping(first, last):
        return (
            f"hung: the instruction of the numeric processor at {last.loop} is tried for ever "
            "(CR0.TS is set in real mode, and the handler of exception 7 only returns)"
        )
    if timer_stopped(first, last):
        seconds = last.when - first.when
        return (
            f"hung: the BIOS timer stood still for {seconds:.1f} s in real mode at "
            f"{last.registers.where} (timer interrupts no longer arrive)"
        )
    return "ok"
