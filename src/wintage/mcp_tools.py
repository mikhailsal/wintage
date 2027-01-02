"""The tools an AI agent gets from ``wintage mcp``.

The main one is ``act``: click, type, press, wait and see the result, in one call.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import LONGEST_HOLD_S, Step, perform
from wintage.clicking import BUTTONS
from wintage.health import verdict
from wintage.journal import recording, step_fields
from wintage.mcp_server import Cancel, JsonObject, Server, Tool, text
from wintage.mcp_turn import ABOUT, TURN, turn_step
from wintage.mcp_view import View, click_of, number, string, strings, wait_spec
from wintage.playing import play
from wintage.qemu import LaunchError
from wintage.qmp import QmpError
from wintage.recipe import find_recipe
from wintage.streams import own_streams
from wintage.tables import DefinitionError
from wintage.targets import (
    StartOptions,
    UsageError,
    bring_up,
    draft_of,
    freeze,
    overview,
    put_files,
    resolve,
    running,
    take_down,
)

if TYPE_CHECKING:
    from wintage.workspace import Workspace

EXPECTED = (DefinitionError, LaunchError, QmpError, OSError, ValueError)

INSTRUCTIONS = """\
wintage drives old operating systems (Windows 98, DOS) in an emulator.
- Work on a throwaway run: `up` with machine "win98se@some-name" and a ready point from `machines` \
(such as "desktop"); `down` deletes it. Always `down` what you started. A plain name ("win98se") \
is the base machine: starting it changes its disk, so do that only when the user asks. A run \
whose machine has stopped (the guest was shut down) keeps its disk: `up` without `ready` boots it \
again.
- `act` is the main tool: it clicks, types, presses keys, waits and returns the screen. Give \
it something to wait for (`until_text`, `until_window`, `until_highlighted`) whenever you know \
what should come; no separate sleeping or looking. Without that the picture may be too early: if \
the message says that the click is done, look again and do not repeat it.
- `play` does a whole known sequence in one call (`machines` lists the recipes). Did you find a \
new one by hand? `draft` writes it down as a recipe.
- `click` takes a text on the screen (a regular expression), `click_at` a place; "Пуск" is the \
Start button of a Russian Windows. The keyboard is quicker where it does the same (ctrl-esc opens \
Start, alt-f4 closes, tab, arrows, alt-letter for menus). With `drop` or `drop_at` it drags.
- A game does not wait for you, but `turn` makes it: the machine runs only for your moves, by keys \
or mouse, and stands still while you think.
- `put` gives the guest files of the computer that QEMU runs on: they stand on a CD in D:.
- Text of a graphics screen comes from all windows, top to bottom, each line after its x,y,w,h; \
with `active`, only from the active one. Above it stand the active window and the control with the \
focus, by their real titles, as Windows 95 and 98 keep them, and the highlighted line of a menu or \
a list. \
A letter that cannot be read is \N{REPLACEMENT CHARACTER}; text in TrueType fonts is read in \
some faces only (`wintage fonts NAME --look X,Y,W,H` adds the one there): else ask for an image.
- So it is with web pages, unless Internet Explorer goes through `wintage proxy` (a program on \
the host, docs/web-proxy.md) and the recipe `ie-proxy` was played in this run: then the page's \
text, links, fields and buttons are among the lines like any other. "[____]" is an empty field, \
"[x]" and "[ ]" a checkbox, "(*)" and "( )" a radio button. A page tells of a change 1-3 s late: \
after a click wait for a text that only the new page has.
"""

_MACHINE: JsonObject = {
    "type": "string",
    "description": 'A throwaway run, "win98se@some-name", or a base machine, "win98se"',
}
_ACT: dict[str, JsonObject] = {
    "machine": _MACHINE,
    "click": {
        "type": "string",
        "description": "Click first on the text this regular expression matches (one line "
        "of the screen, case matters). Of several places the only whole line is taken, "
        "else the same is asked of the active window alone. NOT CLICKED if that leaves "
        "no single place, or the text is not there; CLICK IN DOUBT if the button went down, but "
        "perhaps elsewhere: look first. If the message says that the text is no part "
        "of a button, nothing there takes clicks: use click_at with the place it names",
    },
    "click_at": {"type": "string", "description": "Or click at this place: x,y"},
    "button": {
        "type": "string",
        "enum": list(BUTTONS),
        "description": "left if not given; with none the pointer only goes there: for a tooltip, "
        "a menu that opens under it, a game",
    },
    "double": {"type": "boolean", "description": "A double click: opens an icon"},
    "drop": {
        "type": "string",
        "description": "Drag: hold the button from the place of the click to this text "
        "(a regular expression), and let go there",
    },
    "drop_at": {
        "type": "string",
        "description": "Or let go at x,y, or so far from the start: +100,-20",
    },
    "hold": {
        "type": "string",
        "enum": ["ctrl", "shift", "ctrl-shift"],
        "description": "Keys held during the click or the drag: ctrl adds to what is "
        "chosen in a list, shift goes up to there; a drag with ctrl copies",
    },
    "wheel": {
        "type": "integer",
        "description": "Then turn the mouse wheel by so many notches: 3 down, -3 up. "
        "Windows 98 scrolls what has the focus; Internet Explorer only with the pointer "
        "over the page, so click there first",
    },
    "type": {
        "type": "string",
        "description": "Then type this text, Latin or Russian; \\n is Enter. The keyboard "
        "layout is changed as the letters need it. NOT TYPED if it cannot be",
    },
    "keys": {
        "type": "array",
        "items": {"type": "string"},
        "description": 'Then press these, one after another: "ret", "esc", "tab", "down", '
        '"ctrl-esc", "alt-f4", "ctrl-alt-delete"; "alt-ф" for a menu with that hot key',
    },
    "hold_seconds": {
        "type": "number",
        "minimum": 0,
        "maximum": LONGEST_HOLD_S,
        "description": 'Keep each of the keys down for so long, as a game wants it: "right", or '
        '"right-spc" for two at once. Without it a key is only pressed',
    },
}
_WAIT: dict[str, JsonObject] = {
    "until_text": {
        "type": "string",
        "description": "Wait until this regular expression matches the text on the screen "
        "(case matters; use (?i) if it should not). ^ and $ are the ends of a line",
    },
    "until_window": {
        "type": "string",
        "description": "Wait until this regular expression matches the title of the active window "
        "(Windows 95 and 98; the full title, its real letters). Windows makes a window active "
        "before it has drawn it: add stable if you need what is in it. Goes with until_text and "
        "until_highlighted: all must hold at once",
    },
    "until_highlighted": {
        "type": "string",
        "description": "Wait until this regular expression matches a highlighted line of a menu "
        "or a list, in the active window or in a text mode",
    },
    "until_image": {
        "type": "string",
        "description": "Wait until this picture shows, pixel for pixel: absolute path of a PNG "
        "made by act with crop and save_to",
    },
    "until_change": {
        "type": "boolean",
        "description": "Wait until the screen (or region) differs from what it was before the "
        "input; for a click, from what it was with the pointer there, just before the button went "
        "down. A button drawn pressed is a change too, and so is the taskbar clock: the message "
        "says where it changed. Give a region, or better wait for what the new screen has",
    },
    "fail_text": {
        "type": "string",
        "description": "Give up at once when this regular expression matches: the text of an "
        "error window, for example. Goes with any of the waits",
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
    "active": {
        "type": "boolean",
        "description": "Return only the text of the active window, with the menus it has open "
        "(Windows 95 and 98); all the text if that window is unknown",
    },
    "crop": {"type": "string", "description": "x,y,w,h: only this part of the picture"},
}
_SAVE_TO: JsonObject = {
    "type": "string",
    "description": "Also save the picture (or its crop): absolute path of a new .png file. "
    "Without input, act only looks",
}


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
            ready=string(arguments, "ready"),
            vnc=vnc if isinstance(vnc, int) else None,
            boot_once=string(arguments, "boot_once"),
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
        """Click, type, press, wait and look; ``look`` is the same without input."""
        view = View.of(arguments)
        typed = string(arguments, "type") or ""
        keys, click = strings(arguments, "keys"), click_of(arguments)
        wheel = arguments.get("wheel")
        turned = wheel if isinstance(wheel, int) else 0
        held = number(arguments, "hold_seconds", 0.0)
        step = Step(typed, keys, wait_spec(arguments), click, turned, held)
        with running(self._workspace, str(arguments["machine"])) as vm:
            with recording(vm, step_fields(step)) as result:
                outcome = perform(vm, step, cancel.sleep)
                result.take(outcome)
            return view.render(vm, outcome)

    def turn(self, arguments: JsonObject, cancel: Cancel) -> list[JsonObject]:
        """Make some moves in a game; the machine stands still before and after them."""
        step, view = turn_step(arguments), View.of({"show": ["image"], **arguments})
        with running(self._workspace, str(arguments["machine"])) as vm:
            with recording(vm, step_fields(step)) as result:
                outcome = perform(vm, step, cancel.sleep)
                result.take(outcome)
            return view.render(vm, outcome)

    def play(self, arguments: JsonObject, cancel: Cancel) -> list[JsonObject]:
        """Play a recipe; of a failed step return the text and the picture."""
        target, name = str(arguments["machine"]), str(arguments["recipe"])
        if name.endswith(".toml") and not Path(name).is_absolute():
            raise UsageError(f"give the absolute path of a recipe file, not {name!r}")
        given = arguments.get("params")
        values = (
            {key: str(value) for key, value in given.items()} if isinstance(given, dict) else {}
        )
        machine, _paths, _run = resolve(self._workspace, target)
        recipe = find_recipe(self._workspace.recipes_dir / machine.name, name)
        recipe.fill(values)  # refuse wrong parameters before looking for the machine
        view = View.of(arguments)
        with running(self._workspace, target) as vm:
            with recording(vm, {"play": name, "params": values}) as result:
                played = play(vm, recipe, values, cancel.sleep)
                result.take(played.outcome, played.end)
            if not played.ok and view.show is None:
                view = replace(view, show=("text", "image"))
            said = "\n".join([played.end, *played.lines[:-1]])
            return view.render(vm, replace(played.outcome, message=said))

    def put(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Give the guest files on a CD, or its own CD back."""
        files = [Path(name) for name in strings(arguments, "files")]
        if (arguments.get("back") is True) == bool(files):
            raise UsageError("give files, or back=true")
        if near := [str(file) for file in files if not file.is_absolute()]:
            raise UsageError(f"give absolute paths, not {', '.join(near)}")
        return [text(put_files(self._workspace, str(arguments["machine"]), files))]

    def draft(self, arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        """Make a recipe of what was done with a run."""
        return [text(draft_of(self._workspace, str(arguments["machine"])))]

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
        return [*self._driving_tools(), *self._recipe_tools(), *self._managing_tools()]

    def _driving_tools(self) -> list[Tool]:
        look = "Look at the screen without touching the machine; can wait first."
        return [
            Tool(
                "act",
                "Click, turn the wheel, type text and press keys (in this order), wait, and return "
                "what the screen shows then. Without a wait it waits until the screen reacts "
                "and comes to rest, and says so if nothing changed. On a timeout the "
                "result begins with TIMEOUT and shows the screen.",
                {**_ACT, **_WAIT, **_SHOW, "save_to": _SAVE_TO},
                ("machine",),
                self.act,
                {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
            ),
            Tool(
                "turn",
                ABOUT,
                {"machine": _MACHINE, **TURN, **_SHOW, "save_to": _SAVE_TO},
                ("machine",),
                self.turn,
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

    def _recipe_tools(self) -> list[Tool]:
        play: dict[str, JsonObject] = {
            "machine": _MACHINE,
            "recipe": {
                "type": "string",
                "description": "Name of a recipe from `machines`, or the absolute path of a .toml "
                "file",
            },
            "params": {
                "type": "object",
                "additionalProperties": {"type": "string"},
                "description": 'Its parameters, all of them: {"url": "http://10.0.2.2:8000/"}',
            },
            **_SHOW,
        }
        playing = (
            "Play a recipe: steps written down once, each with what it waits for. The result "
            "begins with RECIPE FAILED if a step did not go as written; the machine then stands "
            "where that step left it."
        )
        drafting = (
            "Write a recipe (TOML) out of everything done with a throwaway run so far, with texts "
            "to wait for. Edit it, save it as a file, play it. What was typed is all in there."
        )
        writes: JsonObject = {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": False,
        }
        reads: JsonObject = {"readOnlyHint": True, "openWorldHint": False}
        return [
            Tool("play", playing, play, ("machine", "recipe"), self.play, writes),
            Tool("draft", drafting, {"machine": _MACHINE}, ("machine",), self.draft, reads),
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
        starting = "Start a throwaway run or a machine; a stopped run boots again from its disk."
        need = ("machine", "tag")
        put: dict[str, JsonObject] = {
            "machine": _MACHINE,
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Absolute paths of files and folders; "
                "they stand in the root of the CD, those of an earlier put are gone",
            },
            "back": {"type": "boolean", "description": "Put the CD in that was there before"},
        }
        putting = (
            "Give the guest files: they are put on a CD in its drive (D: with one hard disk). "
            "Read-only there: a program that writes beside itself is to be copied to C: first. "
            "Close a program that runs from D: before the next put, or it stops with a read error."
        )
        look: JsonObject = {"readOnlyHint": True, "openWorldHint": False}
        return [
            Tool("machines", listing, {}, (), self.machines, look),
            Tool("up", starting, up, ("machine",), self.up, adds),
            Tool("down", down, {"machine": _MACHINE}, ("machine",), self.down, changes),
            Tool("put", putting, put, ("machine",), self.put, adds),
            Tool("ready", ready, {**named, "replace": replace}, need, self.ready, changes),
            Tool("save", "Save the whole state inside its disk.", state, need, self.save, adds),
            Tool("load", load, state, need, self.load, changes),
        ]


def serve_stdio(workspace: Workspace) -> int:
    """Serve one client on standard input and output until it closes them."""
    with own_streams() as (reader, writer):

        def send(message: JsonObject) -> None:
            writer.write(json.dumps(message).encode("ascii") + b"\n")
            writer.flush()

        Server(Toolbox(workspace).tools(), INSTRUCTIONS, send, EXPECTED).serve(reader)
    return 0
