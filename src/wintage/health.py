"""Is the machine alive? Facts from QEMU that need nothing from the guest.

A probe reads the run state, the BIOS timer tick count and the CPU registers. The tick count
(a dword at 0x46C) grows 18.2 times a second while the BIOS timer interrupt is delivered. In
real mode (DOS, IO.SYS, BIOS menus, setup's text part) every PC program relies on it, so a
count that stands still for seconds means interrupts no longer arrive and the guest waits
forever: the hang seen after Windows 98 rebooted with a local APIC (TODOS.md). In protected
mode (Windows itself) the count says nothing, and only the screen does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

BIOS_TICKS = 0x46C
TICKS_PER_SECOND = 18.2065
TICKS_PER_DAY = 0x1800B0  # the BIOS wraps the count at midnight

# States of QEMU that pass by themselves: it starts, or saves or loads the machine.
PASSING = frozenset({"prelaunch", "inmigrate", "restore-vm", "save-vm", "finish-migrate"})

_CR0 = re.compile(r"\bCR0=([0-9a-fA-F]+)")
_EFLAGS = re.compile(r"\bEFL=([0-9a-fA-F]+)")
_EIP = re.compile(r"\bEIP=([0-9a-fA-F]+)")
_CS = re.compile(r"^CS\s*=([0-9a-fA-F]+)", re.MULTILINE)
_HALTED = re.compile(r"\bHLT=([01])")
_CR0_PE = 0x1
_EFLAGS_VM = 0x20000


@dataclass(frozen=True)
class Registers:
    """The CPU state that tells what kind of code runs."""

    real_mode: bool  # CR0.PE clear: BIOS, DOS before a memory manager, IO.SYS
    v86: bool  # EFLAGS.VM: a DOS program under EMM386 or Windows
    halted: bool  # the CPU sleeps until an interrupt (HLT)
    cs: int
    eip: int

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
    )


@dataclass(frozen=True)
class Probe:
    """One look at the machine."""

    when: float  # time.monotonic() of the look
    status: str  # QEMU's run state: running, paused, shutdown, ...
    ticks: int  # the BIOS timer tick count
    registers: Registers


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


def verdict(first: Probe, last: Probe) -> str:
    """Return ``ok``, ``not running (<state>)`` or ``hung: <why>`` for two probes."""
    if last.status != "running":
        return f"not running ({last.status})"
    if timer_stopped(first, last):
        seconds = last.when - first.when
        return (
            f"hung: the BIOS timer stood still for {seconds:.1f} s in real mode at "
            f"{last.registers.where} (timer interrupts no longer arrive)"
        )
    return "ok"
