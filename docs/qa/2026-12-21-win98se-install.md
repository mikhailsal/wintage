# QA: driving `win98se` through its first install (2026-12-21)

An AI agent (Claude Code) installed Windows 98 SE on the `win98se` machine by hand with the
`wintage` CLI, the vnc-controller MCP and throwaway Python snippets. This report lists every
place where driving the machine was hard, why, and what would fix it. The goal: agents drive
machines comfortably, and what they do turns into test algorithms with little effort.
The install steps themselves are in `docs/win98se-install.md`.

## Cost in numbers

From the session transcript (about 3 hours of agent work):

| What | Count |
|---|---|
| Shell commands | 414 |
| Screenshots looked at (PNG files read + `vnc_screenshot`) | 188 + 101 = 289 |
| `wintage key` / `wintage type` calls | 387 |
| QMP/HMP calls in throwaway Python snippets | about 70 |
| Time spent in blind `sleep` | 116 minutes |

A typical step took three or four tool calls: act (`key`), wait blindly (`sleep 40`), take a
screenshot (`shot`), look at it (`Read`). Two things drive most of the cost:
- **The agent is blind between actions.** It does not know which window and control have the
  focus, which keyboard layout is on, or whether the machine is busy, done or hung. So it
  looks at a full screenshot after almost every key.
- **Nothing is recorded in a form a test can replay.** Every key count and wait was found by
  trial, and it lives only in the transcript and in prose in the install doc.

## Cases

Each case: what happened, the cause, and a proposal. "TODO:" names the TODOS.md item that
already covers it, if any.

### A. Seeing the machine

**A1. A graphics screen can be read only as an image.**
- Seen: in Windows 98 every check meant a screenshot and an image read (289 in total).
  `wintage text` and `wintage wait` work only in text modes, so there was no way to wait
  for "Готово" or check a dialog's text in Windows.
- Cause: no text from graphics modes.
- Proposal, two layers:
  1. Text from the screen with no help from the guest. Windows 9x draws its UI in fixed
     bitmap fonts (MS Sans Serif 8, Fixedsys in DOS boxes), so exact template matching of
     glyphs gives text plus coordinates, with none of OCR's guesswork. It works in setup's
     GUI and on any machine. `wintage text` then works in every mode, and `wait` and
     `find "Далее"` (returns the coordinates) work everywhere.
  2. A guest agent after the install (see section G): window titles, control texts and the
     focus straight from Windows.
- TODO: "OCR for graphics screens" (P3 now: raise it).

**A2. The agent cannot see where the focus is.**
- Seen: many keys landed in the wrong place:
  - the Device Manager tree did not react, because it had no focus;
  - Alt+F4 meant for a window reached the desktop and opened "Завершение работы Windows";
  - Enter meant for "Закрыть" in the welcome window opened the registration wizard;
  - Tab then Space in `msconfig` pressed OK instead of ticking a box, and closed it;
  - Alt+Tab seemed to do nothing after mouse clicks had taken the focus away;
  - the "Обновить драйвер" button was reached on the second try only.
  Each case cost three to six extra calls.
- Cause: the focus shows only as a thin dotted frame, and the active window only as its
  title-bar colour.
- Proposal:
  - Short term, without the guest: `wintage windows` detects title bars in the screenshot
    (blue = active, grey = inactive) and reads their titles (A1). The focused control: a
    dotted rectangle, which is detectable.
  - Long term: the guest agent reports the foreground window and the focused control.

**A3. Text-mode menus hide the selected line.**
- Seen: on the "large disk support" screen `wintage text` did not show that "Нет" was
  selected. A screenshot did.
- TODO: "Highlighted line in `wintage text`".

**A4. Two screenshot paths disagree.**
- Seen:
  - right after a video mode switch, the VNC screenshot stayed black while video memory
    (`wintage text`) already had the text;
  - after the QMP mouse moves, the cursor did not show in `wintage shot`.
- Cause: VNC updates lag behind; the hardware cursor may not be in QEMU's screendump.
- Proposal: one screenshot path for agents (QMP `screendump`, in our MCP server), and the
  pointer position drawn onto it, or reported with it.

**A5. The keyboard layout is unknown and kept per window.**
- Seen:
  - the computer name typed as "ЦШТ98ЫУ";
  - the user name and the Run box typed Cyrillic;
  - in setup's GUI phase only the Russian layout existed at all.
- Cause: Windows 98 keeps a layout per window. The only sign is the "En"/"Ru" box in the
  tray.
- Proposal: `wintage layout <machine> [us|ru]` reads the tray indicator (template match) and
  presses the switch combination until it matches. `type` gets `--layout us`, which checks
  the layout first. Then a guest-agent call (`ActivateKeyboardLayout`).
- TODO: "Typing Russian text" covers the Cyrillic half.

**A6. Busy, done or hung: no way to tell.**
- Seen:
  - setup's "minutes left" counter moved from 12 to 10 in five real minutes;
  - after reboots the splash screen hung for good.
  Telling these apart took `info registers`, `xp /4xb 0x46c` (BIOS ticks), `info lapic` and
  `info pic` in throwaway scripts.
- Proposal: `wintage health <machine>` reports:
  - whether the CPU is running or halted;
  - whether the BIOS tick count advances;
  - whether the screen changed, and how long ago;
  - the video mode.
  `wait` uses the same checks to fail fast with "machine hung: timer stopped" instead of
  sitting out its whole timeout.
- TODO: "Local APIC LINT0 after a Windows 98 reboot" mentions the watchdog idea.

### B. Waiting

**B1. Fixed sleeps.**
- Seen: 116 minutes of `sleep N` with guessed values.
  - Too short meant extra screenshots: the driver wizard, "Копирование файлов",
    "Обнаружено новое устройство".
  - Too long wasted minutes.
  - One `sleep 110` plus the screenshot went over the shell tool's 120-second limit and was
    moved into the background.
- Proposal: wait on what the screen does, not on time:
  - `wintage wait <machine> --change [--region x,y,w,h]`: the screen differs from now;
  - `--stable S`: no change for S seconds (a dialog has settled);
  - `--image template.png [--region ...]`;
  - `--text regex`, in any mode once A1 is done;
  - `--window "title regex"` (A2, or the guest agent).
  Exit codes: matched / timeout / hung (A6). The default timeout stays under the tool limit
  (about 100 s), and a timeout prints what the screen looks like now, so the agent can call
  `wait` again.

**B2. Keys lost right after a window opens.**
- Seen: `ping -n 3 10.0.2.2` arrived as `ng -n i3 ...` because typing began while the DOS
  window was switching modes. Alt+Enter itself had no effect.
- Proposal: `type` and `key` take `--settle S`, which waits for `--stable S` before sending.
  With text reading (A1 or the agent), `type --check` reads the field back afterwards.

**B3. Timed menus race the agent.**
- Seen:
  - the CD's boot menu picks "Boot from Hard Disk" after about 10 s; the machine then hung
    on an empty disk;
  - the boot floppy's menu waits 30 s;
  - the fix was `up --boot-once d && wait "Enter your choice" && key 2 ret`, in one command,
    started at once.
- Proposal: answers for expected prompts, armed before the machine starts, for example
  `wintage up win98se --boot-once d --expect "Enter your choice=2 ret"`. In recipes (E1)
  every step is "expect, then act" anyway.

### C. Acting

**C1. The mouse could not be used.**
- Seen:
  - `vnc_click` did not move the cursor;
  - QMP `input-send-event` relative moves plus a click took the focus away from the window
    but missed the targets (a click aimed at Start did nothing).
  Two controls could not be reached with the keyboard at all:
  - the "Переустановить" button in device properties (the "Драйвер" tab offered the same
    function);
  - the "Выводить это окно при каждом запуске" check box in the welcome window (`msconfig`
    did the same job).
- Cause: a relative PS/2 mouse plus Windows' acceleration. The agent also cannot see the
  cursor (A4).
- Proposal: an absolute pointer:
  - `usb-tablet`, if Windows 98 SE's HID driver accepts it;
  - `vmmouse` with a guest driver;
  - fallback: acceleration off in the guest (registry `MouseSpeed=0`), a move to a known
    corner first, then exact relative steps; plus the guest agent's "click this control"
    (G).
  Then `click "Далее"` = find the text (A1) and click its centre.
- Done 2026-12-22 without a driver: `wintage click` moves the PS/2 mouse, reads the pointer's
  place in the memory of Windows, and corrects (`pointer.py`). The pointer does show in
  screenshots, contrary to A4.

**C2. Navigation by counting keys.**
- Seen:
  - Down ×12 to "BIOS Plug and Play", ×8 to "Шина PCI", ×6 to "Advanced Micro Devices";
  - Tab ×8 to the daylight-saving box;
  - Shift-Tab ×4, then Tab ×4 and ×3 on the keyboard page.
  Each count was found by trial with a screenshot after every step. Counts break as soon as
  a list gains a line (the Device Manager tree changes with the hardware).
- Proposal: select by text, not by count:
  - with text reading (A1): `wintage select <machine> "Шина PCI"` presses Down until the
    highlighted line reads that text, and fails after N tries;
  - with the guest agent: set the tree or list item, check box or button by its label.

**C3. Mnemonics and combinations depend on the layout.**
- Seen:
  - Russian mnemonics (the underlined letter in "Пер_е_установить") cannot be pressed while
    the English layout is on;
  - a lone Alt moves the focus to the window menu and swallows the next keys;
  - Ctrl+Shift did not switch the layout; Alt+Shift through the vnc-controller did not
    either, `wintage key alt-shift` did.
- Proposal:
  - `key` accepts a Cyrillic letter and maps it to the US key in the same position
    (`а` = `f`, `е` = `t`) when the layout is Russian;
  - the docs list which combinations work in which phase.
- TODO: "Typing Russian text".

**C4. Typing a secret.**
- Seen:
  - the product key needed a throwaway Python snippet that reads `local.toml` and calls
    `Vm.type_text` without printing;
  - checking the result needed a screenshot with the key boxes blacked out by ImageMagick,
    and the unmasked file deleted by hand.
- Proposal:
  - `wintage type <machine> --secret win98se-ru-key` reads `[secrets]` in `local.toml`,
    types the value and prints only its length;
  - `wintage shot --mask x,y,w,h` (repeatable) paints regions black before writing the file;
  - in recipes, a step that types a secret marks its screen region as secret for every later
    screenshot.

**C5. Changing the boot device of a running machine.**
- Seen: setup reboots after partitioning, when `--boot-once d` is spent. This needed HMP
  `boot_set d`, then `boot_set c` before the file copy.
- TODO: "Boot device of a running machine".

**C6. Throwaway QMP/HMP scripts.**
- Seen: about 70 calls in snippets:
  - `boot_set`, `info block` (is the CD in?), `info mice`, `info lapic`, `info registers`,
    `xp`;
  - `delvm`, `info snapshots`, `input-send-event`, `system_reset`.
  Each needed an import header and a heredoc.
- Proposal:
  - `wintage monitor <machine> "<hmp>"` for anything;
  - first-class commands for what recurs: `wintage media` (show, eject, insert), `wintage
    states` (list, delete), `wintage mem <machine> <addr> <len>`.
- TODO: "Monitor commands for debugging" (P3 now: raise it to P2).

**C7. Shutting down cleanly.**
- Seen: `wintage down` stops QEMU outright, which is a power cut for the guest. A clean
  shutdown meant pressing Win, Up, Enter, Up, Enter, and then noticing that APM had already
  ended QEMU.
- Proposal: `wintage down <machine> --graceful`:
  - runs the machine's shutdown recipe (in its TOML, or a guest-agent call);
  - waits for QEMU to exit;
  - falls back to `quit` after a timeout.

### D. State and reproducibility

**D1. A saved state can silently stop matching its machine.**
- Seen: `setup-key` was saved with the local APIC. After `cpu = "pentium3,-apic"` it no longer
  matched the machine, and loading a state into a different CPU model is not safe. Nothing
  but the agent's memory knew that. It was deleted by hand (`delvm`) before anyone tried it.
- Proposal:
  - `save` writes the machine's QEMU command line (or its hash) next to the state in
    `var/<machine>/states.json`;
  - `load` refuses a mismatch with a clear message;
  - `wintage states` lists the states with their date and match status.

**D2. Backups by hand.**
- Seen: the installed disk was copied with `cp` to protect three hours of work. Every state
  lives inside one qcow2 file.
- Proposal:
  - base images plus overlays and external memory states;
  - `wintage backup <machine>`.
- TODO: "Throwaway runs".

**D3. Machine quirks found by trial.**
- Seen:
  - no PCI bus (PnP BIOS, Code 24);
  - the reboot hang (APIC);
  - the CD disappearing while the IDE driver changed;
  - the duplicate Cirrus adapter;
  - network files never copied.
  Each one was found by looking around in Device Manager.
- Proposal: `wintage doctor <machine>`, checks per OS:
  - for Windows 98, the devices with a problem code, through the guest agent
    (`CM_Get_DevNode_Status`) or a registry export;
  - the known fixes linked from the machine's doc.
- TODO: "Unattended Windows 98 install" (try `setup /p j`).

### E. From sessions to tests

**E1. Nothing machine-readable is left behind.**
- Seen: every key, count and wait was improvised. The only record is prose in
  `docs/win98se-install.md`.
- Proposal: a journal and recipes.
  - Every `key`, `type`, `wait`, `shot`, `load` and `save` appends a line to
    `var/<machine>/journal.jsonl`: time, command, screen hash, screen text if any.
  - `wintage recipe from-journal` turns a span of it into a draft recipe.
  - A recipe is a list of steps, each "expect, then act":
    - expect: a text regex, a window title, an image template or `--stable`;
    - act: keys, typing, a click on a text, a secret.
  - `wintage run <machine> recipe.toml` replays it. A failed expectation stops the run and
    saves a screenshot, the screen text and the last journal lines.
  - The same steps are a Python API (`with machine(...) as m: m.expect(...); m.key(...)`)
    for pytest. Tests and the unattended install use one format.
- TODO: "Unattended Windows 98 install", "Throwaway runs" (pytest fixture).

**E2. Stable expectations.**
- Proposal: pin the resolution and colour depth in the base state (now 800x600, 16 bits),
  so that image templates and glyph matching stay valid. Prefer text expectations to image
  ones.

### F. Agent ergonomics

**F1. Three or four tool calls per step.**
- Proposal: the MCP server's main tool is `act`, which takes:
  - optional keys or text;
  - an optional wait condition (B1);
  - what to return: the screen text, the window list, the focus, a cropped image of the
    changed region, or a full image.
  One call then replaces `key; sleep; shot; Read`. Images come back only on request or when
  no text is available.
- TODO: "wintage MCP server" (P1).

**F2. Lost input looks like slowness.**
- Proposal: `key` and `type` report whether the screen changed within a second, so "nothing
  happened" shows up at once.

### G. A guest agent for Windows 9x (new)

A small Win32 program that starts with Windows (the StartUp folder) and answers line commands
on COM1. QEMU connects the port to `var/<machine>/agent.sock` (`-serial
unix:...,server,nowait`). Commands:
- `windows`: the top-level windows: title, class, rectangle, visible, foreground;
- `controls <window>`: the child controls: class, text, id, rectangle, enabled, checked,
  focused (`AttachThreadInput` + `GetFocus`);
- `click <window> <control text|id>`: `BM_CLICK` or `WM_COMMAND`, with no mouse involved;
- `settext`, `gettext`, `select <list|tree> <item text>`, `check <box> on|off`;
- `layout [us|ru]`, `run <command line>`, `reg get|set`, `put|get <file>` (base64), `shutdown`
  (`ExitWindowsEx`);
- `devices`: the device tree with problem codes (`cfgmgr32`).

This removes A2, A5, C1 for standard controls, C2, C3, C7 and D3 after the install. Setup and
DOS still need the screen-level tools (A1, B, C1).

Points for the owner to decide:
- it changes the base machine: one program and one start-up entry;
- it is our own code, built with MinGW or Open Watcom for Win32 on Windows 95 and later, and
  delivered on a CD image made with genisoimage.

## Proposed tasks, in order

| # | Task | Cases | Effort | Priority |
|---|---|---|---|---|
| 1 | Waiting primitives: `wait --change/--stable/--image`, timeout under the tool limit, "hung" exit code; `health` | A6, B1, B2 | S-M | P1 |
| 2 | Text from graphics screens by bitmap-font matching; `text`, `wait`, `find` in every mode | A1, A2, C2 | M-L | P1 |
| 3 | MCP server with a combined `act` tool returning text, focus and cropped images | F1, F2, A4 | M | P1 (exists) |
| 4 | Journal and recipes (expect, then act); `run`; the Python API for pytest | E1, E2, B3 | M | P1 |
| 5 | Absolute pointer, `click "<text>"` | C1 | M | P1 (raise the existing one) |
| 6 | Secrets: `type --secret`, `shot --mask`, secret regions in recipes | C4 | S | P2 |
| 7 | `monitor`, `boot`, `media`, `states`, `mem` commands | C5, C6 | S | P2 (two exist) |
| 8 | State fingerprints: `load` refuses a state from another configuration | D1 | S | P2 |
| 9 | Layout control: `layout`, `type --layout`, Cyrillic mnemonics | A5, C3 | S | P2 |
| 10 | Guest agent for Windows 9x | A2, A5, C1, C2, C7, D3 | L | P2, owner's decision |
| 11 | `down --graceful` | C7 | S | P3 |
| 12 | `doctor`: device problem codes and known fixes | D3 | M | P3 |
| 13 | Highlighted line in `text` | A3 | S | P2 (exists) |

The first four give the most for agents: they cut a step from four calls to one, and the same
expectations become the test steps.
