"""The tools an AI agent gets from ``wintage mcp``.

The main one is ``act``: type, press, wait and see the result, in one call.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import Outcome, Step, perform
from wintage.fontfiles import FontsMissingError
from wintage.health import verdict
from wintage.image import Region, crop
from wintage.machine import DefinitionError
from wintage.mcp_server import Cancel, JsonObject, Server, Tool, text
from wintage.png import decode_png, encode_png
from wintage.qemu import LaunchError
from wintage.qmp import QmpError
from wintage.screentext import ScreenText
from wintage.targets import (
    StartOptions,
    UsageError,
    bring_up,
    freeze,
    overview,
    resolve,
    running,
    take_down,
)
from wintage.vm import telling_loss
from wintage.waiting import MachineStateError, WaitSpec

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.vm import Vm
    from wintage.workspace import Workspace

EXPECTED = (DefinitionError, LaunchError, QmpError, OSError, ValueError)

INSTRUCTIONS = """\
wintage drives old operating systems (Windows 98, DOS) in an emulator.
- Work on a throwaway run: `up` with machine "win98se@some-name" and a ready point from `machines` \
(such as "desktop"); `down` deletes it. Always `down` what you started. A plain name ("win98se") \
is the base machine: starting it changes its disk, so do that only when the user asks.
- `act` is the main tool: it types, presses keys, waits and returns the screen. Give it something \
to wait for (`until_text`) whenever you know what should come; no separate sleeping or looking.
- There is no mouse yet: use the keyboard (ctrl-esc opens Start, alt-f4 closes, tab, arrows, \
alt-letter for menus).
- Text of a graphics screen comes from all windows, top to bottom, each line after its x,y,w,h. \
A letter that cannot be read is \N{REPLACEMENT CHARACTER}; TrueType text (web pages) is not read: \
ask for an image.
"""

_MACHINE: JsonObject = {
    "type": "string",
    "description": 'A throwaway run, "win98se@some-name", or a base machine, "win98se"',
}
_WAIT: dict[str, JsonObject] = {
    "until_text": {
        "type": "string",
        "description": "Wait until this regular expression matches the text on the screen "
        "(case matters; use (?i) if it should not)",
    },
    "until_image": {
        "type": "string",
        "description": "Wait until this picture shows, pixel for pixel: absolute path of a PNG "
        "made by act with crop and save_to",
    },
    "until_change": {
        "type": "boolean",
        "description": "Wait until the screen (or region) differs from what it was before the "
        "input. The taskbar clock is a change too: give a region",
    },
    "stable": {
        "type": "number",
        "minimum": 0,
        "description": "Then wait until nothing has moved for this many seconds (after input "
        "the screen must react first)",
    },
    "region": {
        "type": "string",
        "description": "x,y,w,h: look only here (for until_image, until_change and stable)",
    },
    "timeout": {
        "type": "number",
        "minimum": 0,
        "description": "Give the wait up after so many seconds (60)",
    },
}
_SHOW: dict[str, JsonObject] = {
    "show": {
        "type": "array",
        "items": {"type": "string", "enum": ["text", "image", "changes"]},
        "description": "What to return: the text on the screen, a picture of it, a picture of "
        "only the part that changed; [] for none. By default the text, and the picture if no "
        "text can be read. Text is cheaper and exact",
    },
    "crop": {"type": "string", "description": "x,y,w,h: only this part of the picture"},
}
_SAVE_TO: JsonObject = {
    "type": "string",
    "description": "Also save the picture (or its crop): absolute path of a new .png file. "
    "Without type and keys, act only looks",
}


def _string(arguments: JsonObject, name: str) -> str | None:
    value = arguments.get(name)
    return None if value is None else str(value)


def _number(arguments: JsonObject, name: str, default: float) -> float:
    value = arguments.get(name, default)
    return float(value) if isinstance(value, (int, float)) else default


def _strings(arguments: JsonObject, name: str) -> tuple[str, ...]:
    value = arguments.get(name)
    return tuple(str(item) for item in value) if isinstance(value, list) else ()


def _region(arguments: JsonObject, name: str) -> Region | None:
    value = _string(arguments, name)
    return None if value is None else Region.parse(value)


def _png_path(arguments: JsonObject, name: str) -> Path | None:
    value = _string(arguments, name)
    if value is None:
        return None
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() != ".png" or "\0" in value:
        raise UsageError(f"{name} must be the absolute path of a .png file, not {value!r}")
    return path


def wait_spec(arguments: JsonObject) -> WaitSpec | None:
    """Build the wait the arguments ask for, or None when they ask for none."""
    template = _png_path(arguments, "until_image")
    spec_text = _string(arguments, "until_text")
    change = arguments.get("until_change") is True
    stable = _number(arguments, "stable", 0.0)
    region = _region(arguments, "region")
    if spec_text is None and template is None and not change and stable <= 0:
        if region is not None or "timeout" in arguments:
            raise UsageError(
                "region and timeout need until_text, until_image, until_change, stable"
            )
        return None
    return WaitSpec(
        text=spec_text,
        image=decode_png(template.read_bytes()) if template else None,
        change=change,
        stable=stable,
        region=region,
        timeout=_number(arguments, "timeout", 60.0),
    )


@dataclass(frozen=True)
class View:
    """What to return of the screen."""

    show: tuple[str, ...] | None  # None: the text, or the picture if there is none
    crop: Region | None
    save_to: Path | None

    @classmethod
    def of(cls, arguments: JsonObject) -> View:
        """Read the options of a call."""
        show = _strings(arguments, "show") if "show" in arguments else None
        save_to = _png_path(arguments, "save_to")
        if save_to is not None and os.path.lexists(save_to):
            raise UsageError(f"{save_to} exists already: give a new name")
        if save_to is not None and not save_to.parent.is_dir():
            raise UsageError(f"no folder {save_to.parent}")
        return cls(show, _region(arguments, "crop"), save_to)

    def render(self, vm: Vm, outcome: Outcome) -> list[JsonObject]:
        """Return the outcome of a step as the content of a tool's result."""
        frame = outcome.frame
        if frame is None:
            return [text(outcome.message)]
        head = [outcome.message, f"screen: {frame.width}x{frame.height}"]
        if outcome.changed is not None:
            head.append(f"changed since the call began: {outcome.changed}")
        words, pictures = "", []
        part = _part(frame, self.crop)
        if part is None:  # the input may have changed the video mode; what it did matters more
            head.append(f"NO PICTURE of crop {self.crop}: it is outside this screen")
        if self.show is None or "text" in self.show:
            words, note = _read(vm, frame)
            head.append(note)
        if part and ((self.show is None and not words) or "image" in (self.show or ())):
            pictures.append(part)
        if "changes" in (self.show or ()) and outcome.changed is not None:
            pictures.append(crop(frame, outcome.changed))
        if self.save_to is not None:
            head.append(_save(part, self.save_to) if part else "NOT saved: no picture")
        said = "\n".join(head) + (f"\n{words}" if words else "")
        return [text(said), *(_image(picture) for picture in pictures)]


def _part(frame: RgbImage, region: Region | None) -> RgbImage | None:
    try:
        return crop(frame, region)
    except ValueError:
        return None


def _save(picture: RgbImage, path: Path) -> str:
    """Save to a new file. A failure is only told: the input is done, the screen matters more."""
    data = encode_png(picture)
    try:
        with path.open("xb") as file:  # never over another file, nor through a link
            try:
                file.write(data)
                file.flush()
            except OSError:  # a part of a picture would only be in the way
                if os.path.samestat(os.fstat(file.fileno()), path.lstat()):  # still this file
                    path.unlink()
                raise
    except OSError as error:
        return f"NOT saved: {error}"
    return f"saved: {path}"


def _read(vm: Vm, frame: RgbImage) -> tuple[str, str]:
    """Return the text of the screen and a line about it."""
    try:
        with telling_loss():
            screen = vm.read_screen(frame)
    except (FontsMissingError, MachineStateError) as error:  # what the step did is told anyway
        return "", f"no text: {error}"
    if isinstance(screen, ScreenText):
        words = screen.listing()
        return words, "text, each line after its x,y,w,h:" if words else "no text on the screen"
    words = screen.text()
    return words, "text mode:" if words.strip() else "text mode, the screen is empty"


def _image(picture: RgbImage) -> JsonObject:
    data = base64.b64encode(encode_png(picture)).decode("ascii")
    return {"type": "image", "data": data, "mimeType": "image/png"}


class Toolbox:
    """The tools, over one wintage checkout."""

    def __init__(self, workspace: Workspace) -> None:
        """Take the checkout whose machines the tools drive."""
        self._workspace = workspace

    def machines(self, _arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """List machines, runs and ready points."""
        return [text(overview(self._workspace))]

    def up(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Start a machine; a base machine with a disk only on purpose."""
        target = str(arguments["machine"])
        self._guard_base(arguments)
        vnc = arguments.get("vnc")
        options = StartOptions(
            ready=_string(arguments, "ready"),
            vnc=vnc if isinstance(vnc, int) else None,
            boot_once=_string(arguments, "boot_once"),
        )
        return [text(bring_up(self._workspace, target, options))]

    def _guard_base(self, arguments: JsonObject) -> None:
        """Refuse to write to the disk of a base machine unless it is meant."""
        target = str(arguments["machine"])
        machine, _paths, run = resolve(self._workspace, target)
        if run is None and machine.disk is not None and arguments.get("write_base") is not True:
            raise UsageError(
                f"{target} is the base machine: this writes to its disk, and its ready points "
                f'become unusable. Use a throwaway run, machine "{target}@some-name", or pass '
                "write_base=true if the user asked for the base machine itself"
            )

    def down(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Stop a machine; delete a run."""
        return [text(take_down(self._workspace, str(arguments["machine"])))]

    def act(self, arguments: JsonObject, cancel: Cancel) -> list[JsonObject]:
        """Type, press, wait and look; ``look`` is the same without input."""
        view = View.of(arguments)
        typed = _string(arguments, "type") or ""
        step = Step(typed, _strings(arguments, "keys"), wait_spec(arguments))
        with running(self._workspace, str(arguments["machine"])) as vm:
            return view.render(vm, perform(vm, step, cancel.sleep))

    def health(self, arguments: JsonObject, cancel: Cancel) -> list[JsonObject]:
        """Tell whether the machine lives."""
        with running(self._workspace, str(arguments["machine"])) as vm:
            first = vm.probe()
            cancel.sleep(2.0)
            last = vm.probe()
        cpu = f"{last.registers.mode} at {last.registers.where}"
        return [text(f"{verdict(first, last)}\ncpu: {cpu}")]

    def ready(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Freeze a run into a ready point."""
        target, tag = str(arguments["machine"]), str(arguments["tag"])
        replace = arguments.get("replace") is True
        return [text(freeze(self._workspace, target, tag, replace=replace))]

    def save(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Save the machine's state in its disk."""
        self._guard_base(arguments)
        with running(self._workspace, str(arguments["machine"])) as vm:
            vm.save_state(str(arguments["tag"]))
        return [text(f"saved {arguments['tag']}")]

    def load(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Go back to a saved state."""
        self._guard_base(arguments)
        with running(self._workspace, str(arguments["machine"])) as vm:
            vm.load_state(str(arguments["tag"]))
        return [text(f"back at {arguments['tag']}")]

    def tools(self) -> list[Tool]:
        """Return the tools in the order they are listed."""
        return [*self._driving_tools(), *self._managing_tools()]

    def _driving_tools(self) -> list[Tool]:
        act: dict[str, JsonObject] = {
            "machine": _MACHINE,
            "type": {
                "type": "string",
                "description": "Text to type first, on a US keyboard; \\n is Enter",
            },
            "keys": {
                "type": "array",
                "items": {"type": "string"},
                "description": 'Then press these, one after another: "ret", "esc", "tab", "down", '
                '"ctrl-esc", "alt-f4", "ctrl-alt-delete"',
            },
        }
        look = "Look at the screen without touching the machine; can wait first."
        return [
            Tool(
                "act",
                "Type text and press keys, wait, and return what the screen shows then. Without a "
                "wait it waits until the screen reacts and comes to rest, and says so if nothing "
                "changed. On a timeout the result begins with TIMEOUT and shows the screen.",
                {**act, **_WAIT, **_SHOW, "save_to": _SAVE_TO},
                ("machine",),
                self.act,
                {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
            ),
            Tool(
                "look",
                look,
                {"machine": _MACHINE, **_WAIT, **_SHOW},
                ("machine",),
                self.act,
                {"readOnlyHint": True, "openWorldHint": False},
            ),
            Tool(
                "health",
                "Tell in 2 seconds whether the machine runs, stopped or hung.",
                {"machine": _MACHINE},
                ("machine",),
                self.health,
                {"readOnlyHint": True, "openWorldHint": False},
            ),
        ]

    def _managing_tools(self) -> list[Tool]:
        tag: JsonObject = {"type": "string", "description": "Name: lowercase letters, digits, -"}
        changes: JsonObject = {"readOnlyHint": False, "openWorldHint": False}
        adds = {**changes, "destructiveHint": False}
        base: JsonObject = {
            "type": "boolean",
            "description": "The base machine itself is meant, whose disk this changes: only if "
            "the user asked for that",
        }
        up: dict[str, JsonObject] = {
            "machine": _MACHINE,
            "ready": {
                "type": "string",
                "description": "Go on from this ready point (see machines) instead of booting",
            },
            "vnc": {"type": "integer", "description": "VNC display for a person to watch a run on"},
            "boot_once": {"type": "string", "description": 'Boot this drive once: "d" is the CD'},
            "write_base": base,
        }
        named = {"machine": _MACHINE, "tag": tag}
        state = {**named, "write_base": base}
        replace: JsonObject = {
            "type": "boolean",
            "description": "Replace the point of this name",
        }
        listing = "List the machines, their throwaway runs and ready points, and what runs now."
        ready = "Freeze a throwaway run into a ready point for other runs to start from. It ends."
        load = "Go back to a state saved with save. What happened since is lost."
        down = "Switch a machine off, like pulling the plug. A throwaway run is deleted."
        need = ("machine", "tag")
        look: JsonObject = {"readOnlyHint": True, "openWorldHint": False}
        return [
            Tool("machines", listing, {}, (), self.machines, look),
            Tool("up", "Start a throwaway run or a machine.", up, ("machine",), self.up, adds),
            Tool("down", down, {"machine": _MACHINE}, ("machine",), self.down, changes),
            Tool("ready", ready, {**named, "replace": replace}, need, self.ready, changes),
            Tool("save", "Save the whole state inside its disk.", state, need, self.save, adds),
            Tool("load", load, state, need, self.load, changes),
        ]


def serve_stdio(workspace: Workspace) -> int:
    """Serve one client on standard input and output until it closes them."""
    # The programs we start inherit the standard streams; the protocol's must stay ours alone.
    incoming, outgoing = os.dup(sys.stdin.fileno()), os.dup(sys.stdout.fileno())
    with Path(os.devnull).open("rb") as nothing:
        os.dup2(nothing.fileno(), sys.stdin.fileno())
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    with os.fdopen(incoming, "rb") as reader, os.fdopen(outgoing, "wb") as writer:

        def send(message: JsonObject) -> None:
            writer.write(json.dumps(message).encode("ascii") + b"\n")
            writer.flush()

        Server(Toolbox(workspace).tools(), INSTRUCTIONS, send, EXPECTED).serve(reader)
    return 0
