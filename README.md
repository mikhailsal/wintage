# wintage

**Windows + vintage.** A test bench for vintage software: old operating systems and old
browsers run in emulators, and scripts, automated tests and AI agents drive them.

## Why

Some software has to keep working on computers from the 1990s and early 2000s:

- **Retro websites.** starcraft.7x.ru is a "living museum" and must open in Internet
  Explorer 5 and Netscape 4. To be sure, you look at the pages in those browsers, not at
  guesses about them.
- **Vintage development.** Programs for DOS and Windows 9x are written and tested today. They
  need a machine to run on, and that machine should be scriptable like a CI runner.
- **AI agents at old computers.** An agent sees the screen (as text where possible), types,
  clicks, and checks the result, with one tool call per step.

wintage is the shared base for all of them. It knows nothing about any one project.
Projects use it through its command line, its Python library or its MCP server, and keep
their own tests.

## Principles

1. **Machines are code.** A machine is a definition in git (`machines/*.toml`), plus media the
   owner supplies (`local.toml`, not in git), plus a disk built by a scripted installation
   (`installs/`, `wintage build`). Anyone with the media can rebuild it.
2. **Installation media never go into git.** Operating systems and programs are the owner's
   licensed copies. The repository holds definitions, scripts and notes only.
3. **Text first.** A text screen is read straight from video memory (no guest cooperation,
   exact characters, cursor and colours). Browsers report script errors as text through a
   proxy. In a graphics mode the letters are compared with the system's own fonts, dot by
   dot: no guessing. Pixels are for what has no text.
4. **Tests never change a base machine.** A test starts from a saved state on a throwaway
   layer and is gone afterwards. An installed system is built once and reused.
5. **One observation per call.** For an agent, a screenshot or a text screen is one tool call,
   and so is each key press or click.
6. **Precise input.** The keyboard comes first. The mouse goes to an exact pixel, or to a
   text on the screen, and nothing is clicked if it cannot get there.
7. **Several emulators, one interface.** QEMU first. VMware (through VNC and its parallel-port
   file) and others later, behind the same commands.

## What works now

- Machine definitions with strict validation (`machines/bios-only.toml`, `machines/win98se.toml`,
  `machines/win95.toml`).
- QEMU started daemonized per machine, with its state in `var/<machine>/`: disk, QMP socket,
  pid file, LPT1 file.
- The `wintage` command: `machines`, `up`, `down`, `status`, `text` (the text on the
  screen), `find` (where a text is, to click on it), `shot` (PNG, whole or a region), `key`, `type`,
  `click`, `wait`, `health`, `boot` (the drives to boot from after the next reset), `save`/`load`
  (the whole machine state).
- `wintage build win98se` installs Windows 98 from the owner's CD with nobody at the keyboard, and
  `wintage build win95` Windows 95. See [docs/installs.md](docs/installs.md).
- Text in every mode. A text screen comes from video memory. A Windows 9x desktop is read by the
  bitmap fonts that `wintage fonts win98se` copies once from the machine's own disk into `var/`
  (never into git): every line with its place, menus, bold titles and disabled buttons too, in
  1-2 s. Before the fonts are copied, `text` and `find` in a graphics mode end with an error that
  names that command. What cannot be read, such as a letter under the mouse pointer, shows as "�".
- Text in TrueType fonts (a DOS window, WordPad, a setup, a game) is read in ten usual faces and sizes, whose
  letters `wintage fonts` draws as Windows 95 and 98 do. `wintage fonts win98se --look x,y,w,h` finds the face
  and size of any other text on the screen and reads with it from then on. Not with smoothed edges.
  See [docs/fonts.md](docs/fonts.md); web pages tell their text through the proxy (below).
- What is in front: `wintage front` tells the active window and the control with the focus by their
  real titles, read from the memory of Windows 98, and the highlighted line of a menu or a list, in
  text modes too. `text --active` and `find --active` leave out the windows behind, and a click on a
  text that is in several places, not a whole line in just one of them, goes to the one in the active
  window.
- Waiting on the screen instead of sleeping: for text, the title of the active window, the
  highlighted line of a menu or a list, a picture, a change or stillness; `click`, `key` and `type` wait the same way after acting and can save a screenshot, so
  "act, wait, look" is one command. Blinking cursors are ignored. A wait fails fast when the
  machine stops or hangs (the BIOS timer stands still in real mode, or the processor is caught
  in one instruction); `health` reports the same.
- The mouse in Windows 98: `wintage click win98se@try1 "Пуск"` finds the text and clicks on it;
  `--at x,y`, `--right`, `--double`. It needs no driver in the guest. The first click takes
  6 to 12 s more, unless the run comes from a ready point that was clicked in before.
  `--drop "Корзина"` drags to a text, `--drop-at 400,300` to a place, `--drop-at=+100,-20` so far.
  `--hold ctrl` keeps a key down meanwhile, `wintage move` only points, `wintage wheel win98se@try1 3` turns the wheel.
- Games in turns: `wintage turn win98se@try1 left-up:0.5 ctrl --shot s.png` lets the machine run only while these keys
  are down, and then it stands still, its clock too, until the next turn. So an AI agent that thinks for
  seconds over each picture can play and test a game of quick reactions. `--frames 4` shows how things move meanwhile.
  By mouse too: `click@300,200`, `right-click@500,90`, `drag@100,100..300,250`, `move@799,300:1`, and `aim@+40,0` for a
  game that aims with it. The pointer is where it should be in some hundredths of a second (`wintage turn -h`).
- Throwaway runs: `wintage up win98se@try1` runs the machine on a temporary layer over its disk,
  and `down` deletes it. `wintage ready` freezes a run (disk layer and memory) into a ready point,
  and `up name@run --ready TAG` goes on from there: a Windows 98 desktop in about 1-3 s instead
  of a boot of about a minute. A run whose guest was shut down keeps its disk, and `up name@run` boots it
  again. Several runs work side by side. For pytest there is a
  `wintage_run` fixture (`wintage.pytest_plugin`), whose machines may be on
  [another computer](docs/other-computer.md) too; `wintage prune` deletes what a killed test
  session left.
- Recipes: steps with a machine in a TOML file, each with what it waits for. `wintage play`, a
  test (`vm.play`) and an AI agent play the same file, and a failure tells the step, the text on
  the screen and leaves a picture. `wintage draft` makes a recipe out of what was done by hand
  with a throwaway run. Five for Windows 98 are here: the first start of Internet Explorer,
  its proxy, opening a page in it, waiting for all of the page, and 24 bits of colour a pixel. See [docs/recipes.md](docs/recipes.md).
- Files for the guest: `wintage put win98se@try1 game.exe data/` makes a CD image of files and
  folders and changes the CD in the drive. Nothing in the guest has to download or unpack them.
- A web proxy for old browsers, `wintage proxy`: a site under test keeps its own name, today's HTTPS
  sites open in a browser that cannot speak to them, script errors come back as text, all
  requests are written down, and the text of a page becomes a part of the text on the screen: links, buttons and fields can be clicked by it. See [docs/web-proxy.md](docs/web-proxy.md).
- A QMP client, a text-screen decoder, PPM-to-PNG and PNG reading, standard library only.
- An MCP server for AI agents, `wintage mcp`: copy `.mcp.example.json` to `.mcp.json`
  (gitignored) and set the paths. Its tool `act` clicks, types, presses keys, waits for a text, a
  window, a highlighted line, a picture, a change or stillness, and returns the screen as text or as an image, all in one call.
  `turn` plays a game in turns, by keys or mouse.
  `play` and `draft` are for recipes; `look`, `health`, `machines`, `up`, `down`, `put`, `ready`,
  `save` and `load` do the rest. It reaches
  every machine and run; the vnc-controller in the same file is for VMware machines.
- Quality gates: ruff (all rules), mypy --strict, shellcheck, size limits, a leak check
  (installation media, binaries and product keys never reach git), unit tests. The pre-push
  hook and CI run the same script; a pre-commit hook runs the leak check. Emulator tests on
  the `bios-only` machine run locally and in CI.

What comes next is in [TODOS.md](TODOS.md); the design is in
[docs/architecture.md](docs/architecture.md).

## Quick start

```sh
make sync                      # Python 3.12 environment with the dev tools (uv)
make install-hooks             # git hooks: leak check on commit, all gates on push
make check                     # all gates
make test-integration          # boots the bios-only machine in QEMU

uv run wintage machines
uv run wintage up bios-only
uv run wintage wait bios-only "Press ESC"
uv run wintage key bios-only esc --change --stable 1 --shot /tmp/menu.png
uv run wintage health bios-only
uv run wintage text bios-only
uv run wintage shot bios-only /tmp/menu.png
uv run wintage down bios-only

uv run wintage up bios-only@try1       # a throwaway run; `down bios-only@try1` deletes it
uv run wintage down bios-only@try1
```

With Windows 98 installed and its ready point `browser` made (see the install notes):

```sh
uv run wintage up win98se@try1 --ready browser
uv run wintage play win98se@try1 ie-open url=http://10.0.2.2:8000/ title="Your page's title"
uv run wintage down win98se@try1
```

Windows 98 SE: copy `local.example.toml` to `local.toml`, set the path to the CD image
and the product key, then `uv run wintage build win98se`
([docs/win98se-install.md](docs/win98se-install.md)). Windows 95 OSR 2 goes the same way, without a key
([docs/win95-install.md](docs/win95-install.md)).

Needs: Linux, `qemu-system-i386` and `qemu-img` (QEMU 6.2; on 8.2 Windows 98 mostly
[does not start](docs/other-computer.md)), uv, shellcheck; mtools for `wintage fonts` and `wintage build`.
The machines may be on [another computer](docs/other-computer.md), with `wintage --host NAME`. Without `/dev/kvm` QEMU emulates the CPU in software, and Windows 9x prefers that anyway.
