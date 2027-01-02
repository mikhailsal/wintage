# wintage: notes for coding agents

A test bench for vintage software: old operating systems and browsers in emulators, driven
by scripts, tests and agents. Read README.md (what and why) and docs/architecture.md (how).
wintage serves many projects (starcraft7x is the first): keep project-specific logic out of
`src/wintage/`, and put it in the consumer project or in a plugin-like module with a generic
interface.

## Layout
- `src/wintage/`: the library and the `wintage` command (Python 3.11.4+, standard library only).
  `qmp.py` (QMP client), `qemu.py` (command line, start/stop), `vm.py` (screen, keys, states),
  `throwaway.py` (runs, ready points), `again.py` (a stopped run boots again), `pruning.py` (what killed programs left), `pytest_plugin.py`, `textscreen.py`,
  `reading.py` (text off a graphics screen), `colours.py` (in which colours), `glyphtree.py` (letters by their columns of
  pixels), `words.py` (letters side by side), `found.py` (which finds are text), `strokes.py` ("I" before a text, dotted frames), `screentext.py` (its lines, search), `matching.py`
  (regular expressions with a time limit), `fonts.py`, `faces.py` (letters of TrueType fonts kept for a machine), `facelook.py` (which one
  is a text written in?), `textplace.py` (what stands in one place of a screen), `truetype.py` (letters of a TrueType font as Windows 9x draws them),
  `sfnt.py` (its file), `ttoutline.py` (an outline fitted to a size), `ttmachine.py`, `ttstate.py` and `ttmoves.py` (the instructions
  that do it), `ttpoints.py` (their arithmetic), `ttfill.py` (pixels), `ttbudget.py` (how much work a font may make),
  `keys.py`, `png.py`,
  `layouts.py` (US and Russian), `typist.py` (the guest's layout: read, changed),
  `fontfiles.py` (fonts from the machine's disk), `machine.py` (definitions), `workspace.py`,
  `waiting.py` (waits on the screen and on the active window), `stillness.py` (changes, stillness, blinking cursors),
  `hover.py` (what lights up under the pointer before a click), `image.py` (picture templates),
  `health.py` (hang check),
  `pointer.py` (the mouse to a pixel), `following.py` (which places in the memory are the pointer's, which are copies), `cells.py` (to a cell of a text mode), `clicking.py` (what to click), `covering.py` (a text under the pointer),
  `labels.py` (a click on a mere label: where its button is),
  `win9x.py` (the active window and the focus, out of Windows' memory), `front.py` (what it
  tells), `uptake.py` (whether the guest has taken the keys), `holding.py` (keys and buttons kept down), `mouse.py` (drag, wheel, keys held meanwhile), `turns.py` (a machine that stands still between moves), `moves.py` (how a move is written), `leading.py` (the pointer in a turn: its way computed), `pagetables.py`,
  `dosmemory.py` (programs that DOS keeps in memory),
  `highlight.py` (the chosen line of a menu or a list),
  `targets.py` (`name@run`, start, stop), `acting.py` (click, type, press, wait, look), `answers.py` (is a picture after an input the answer yet?), `tables.py`
  (checked TOML tables), `recipe.py` (format), `playing.py`, `journal.py` (what was done with a
  run), `draft.py` (a recipe out of it), `cddrive.py` (files for the guest on a CD), `discmaking.py`
  (makes the CD), `shownwords.py` (what its screens said),
  `installing.py` (a guest from its CD, no human), `iso9660.py` (reads the CD), `fat.py` (mtools),
  `mcp_server.py` (protocol), `mcp_tools.py` (tools),
  `mcp_view.py` (screens as answers), `mcp_relay.py` (MCP of another computer with the files of this one), `mcp_carried.py` (its other end), `webproxy.py` (a proxy for the guest's browser),
  `remote.py` (`--host`: a command for another computer), `serving.py` (its other end), `carried.py` (files that go along),
  `hosts.py` (SSH, tunnels), `streams.py`, `farvm.py` (a `Vm` of another computer, for tests), `session.py` (its other end),
  `parcel.py` (calls and answers between them), `memoryfile.py` (the memory of a machine in a file),
  `pagefix.py` (what it changes in a page), `pagetext.py` (the text of the page and its places),
  `pagelink.py` (puts it among the text of the screen), `cli.py`, `cli_*.py`.
- `recipes/<machine>/*.toml`: steps any project may need; format in `docs/recipes.md`. Those of
  one site or program belong to the consumer. No pictures of Windows next to them.
- `installs/<machine>/`: `install.toml` and the answers to the guest's setup, for `build`; format in
  `docs/installs.md`. Our own texts, never copies of the CD's; they end in `.txt`.
- `machines/*.toml`: machine definitions, in git. Every field is validated; unknown ones fail.
  `[disk] file` must be a plain name ending in `.qcow2`; `[screen] codepage` a one-byte codec.
- `local.toml` (gitignored, from `local.example.toml`): paths to installation media, product keys.
- `.mcp.json` (gitignored, from `.mcp.example.json`): MCP servers with paths on this computer.
- `media/` (gitignored): the owner's installation media (ISO and the like) on this computer.
- `var/<machine>/` (gitignored): disk, `qmp.sock`, `qemu.pid`, `lpt1.txt`, `tmp/`, `runs/<run>/`,
  `ready/<tag>/`, `fonts/` and `faces/` (Microsoft's fonts and letters drawn of them: they never go into git either).
- `tests/unit/` (no emulator), `tests/integration/` (real QEMU, marker `integration`).

## Rules
- **Media never go into git**: no ISO, disk image, ROM, driver or installer, nor any part of
  one. They are the owner's licensed copies. The owner decides about every new piece of media.
  Downloading anything needs the owner's permission (say the file, its source and its size).
  The repository is public. `tools/quality/check_leaks.py` refuses media extensions, binary
  files and anything shaped like a product key, in files and in the whole history.
- **Never change a base machine from a test.** Tests run on throwaway runs (`name@run`,
  the `wintage_run` fixture). Starting a base machine (`up win98se`) writes to its disk and
  makes its ready points unusable: do it only when the owner asks.
- Never print secrets. A Windows product key lives in `local.toml` only, never in git or chat.
- QEMU runs daemonized. Stop machines you started (`wintage down <name>`) before you answer.
- Port 5900 (VNC display 0) belongs to `win98se`; the vnc-controller MCP looks there.
- Don't commit or push unless the owner asks. Never force-push.

## Quality gates
Limits (checker: `tools/quality/check_sizes.py`, folders in `CHECKED`):
- source files <= 500 lines, test files <= 1000 lines, functions <= 80 lines;
- exceptions go into `tools/quality/size_allowlist.txt` with their current size; they may
  shrink, never grow; adding one needs the owner's agreement. Split by responsibility first.
- ruff with every rule (`select = ["ALL"]`, ignores in `pyproject.toml`), mypy `--strict`,
  shellcheck for shell scripts and `hooks/`.
- leaks (`tools/quality/check_leaks.py`): no media extension, no binary file (anything but UTF-8
  text) and no file over 1 MB in git; no value from `[secrets]` in `local.toml` and nothing
  shaped like a product key in files, paths, ref names, commits or tags. It reads the index
  and every file version in the history, so `git add` a change before you check it. It also fails
  when it cannot look: a git error, a shallow clone, a value in `[secrets]` that is not a string
  with at least 8 letters and digits. A binary that belongs in git (never media) goes into
  `tools/quality/binary_allowlist.txt` with the owner's agreement. Test data that looks like a
  key is built at run time (see `tests/unit/test_check_leaks.py`).

Commands:
- `make sync`: the environment (uv, Python 3.12, pinned ruff/mypy/pytest from `uv.lock`).
- `make check`: format check, lint, types, shellcheck, sizes, leaks, unit tests
  (`tools/quality/check.sh`; the pre-push hook and CI run the same script).
- `make test-integration`: boots the `bios-only` machine in QEMU (needs `qemu-system-i386`).
- `make install-hooks`: sets `core.hooksPath` to `hooks/`: pre-commit runs the leak check on
  the staged files, pre-push runs it on what the push sends, then `make check`'s script.
- CI: `.github/workflows/quality.yml` runs the gates and the integration tests.

## Driving a machine
```sh
uv run wintage build win98se                # install it from its CD: up to 2 hours, no questions; only with no disk yet
uv run wintage build win95                  # the same for Windows 95: a quarter of an hour, no key needed
uv run wintage up win98se [--boot-once d]   # d = boot from the CD once
uv run wintage text win98se                 # any mode; a graphics one as x,y,w,h <tab> line
uv run wintage find win98se "OK|Отмена"     # x,y to click <tab> line; 1 = none
uv run wintage front win98se                # active window, focus, layout, highlighted line: what, x,y,w,h, kind, title
uv run wintage text win98se --active        # only the active window and its menus; `find` has it too
uv run wintage fonts win98se                # once, machine off: fonts to read graphics modes with
uv run wintage fonts win98se@try1 --look 40,90,300,20        # read the text there from now on, whatever its font (10-60 s)
uv run wintage shot win98se /tmp/s.png [--region x,y,w,h]    # any mode
uv run wintage key win98se alt-f4 ret
uv run wintage key win98se right-spc --hold 2          # both down for 2 s, as in a game
uv run wintage type win98se "dir c:"        # Latin and Russian text
uv run wintage click win98se "Пуск" --text "Программы"       # on a text; [--right] [--double]
uv run wintage click win98se --at 300,200   # or at a pixel
uv run wintage move win98se "Пуск"          # or --at: point there, press nothing (a tooltip, a menu, a game)
uv run wintage wait win98se "regex" --timeout 100            # any screen
uv run wintage wait win98se --window "Блокнот$" --stable 1    # title of the active window
uv run wintage key win98se down --highlighted "^Открыть"     # the chosen line of a menu or a list
uv run wintage wait win98se --image ok.png  # or --change, or --stable 2: any screen
uv run wintage key win98se ret --change --stable 1 --shot /tmp/s.png   # act, wait, look
uv run wintage turn win98se@try1 click@300,200 up:0.5 --shot /tmp/s.png   # a game, by mouse or keys, in turns: see below
uv run wintage health win98se               # running, hung or stopped?
uv run wintage monitor win98se "info registers"               # a command of QEMU's own monitor
uv run wintage boot win98se@prep d          # boot from the CD from the next reset on; c = the disk
uv run wintage put win98se@try1 game.exe data/   # files for the guest: on a CD in D:; --back: its own CD
uv run wintage save win98se tag; uv run wintage load win98se tag
uv run wintage down win98se
```
Machines on another computer (docs/other-computer.md): `uv run wintage --host NAME <any command>`, or `WINTAGE_HOST=NAME`. Files go
along and come back by themselves. For a site of this computer: `--host NAME tunnel 8000`, or `--host NAME proxy --host site.ru=127.0.0.1:8000`
(the proxy runs here). Tests too: `WINTAGE_HOST=NAME uv run pytest ...`; `wintage_site(port)` gives the address of a test's own site for
the guest, a whole step is `vm.perform(step)`, and `vm.paths` cannot be opened there. MCP too: `wintage --host NAME mcp`.
Both computers need the same version. Only `up --cdrom` takes a path of the other computer.

Throwaway runs: use these for tests and experiments. Every command above but `fonts` without `--look` takes `name@run`.
```sh
uv run wintage up win98se@try1 --ready desktop [--vnc 7]   # goes on from a ready point
uv run wintage up win98se@prep              # or boot on a throwaway layer
uv run wintage ready win98se@prep desktop [--replace]      # freeze it; the run ends
uv run wintage machines                     # also lists runs, ready points and recipes
uv run wintage play win98se@try1 ie-open url=http://10.0.2.2:8000/ title=Home   # or own.toml
uv run wintage draft win98se@try1 > my.toml # a recipe out of what was done with the run
uv run wintage up win98se@try1              # its guest was shut down: boots again from its own disk
uv run wintage down win98se@try1            # stop and delete
uv run wintage prune                        # delete runs whose test session was killed; never those of `up`
```
- `build` runs longer than a tool call may: start it in the background. It is the run `win98se@build`
  meanwhile (`shot`, `key`); it needs the disk moved away first, which only the owner decides.
- A run can be frozen only while its definition, its CD and the disks under it are as they were at
  its start: after an edit of `machines/<name>.toml`, or `ready --replace` of the point it came
  from, start a new run.
- A guest that was shut down ends its machine, not its run: all that is on its disk stays until `down`. `up name@run`
  with no `--ready` (that is refused, and deletes nothing) boots it again, with the same CD in the drive, that of `put` too;
  `--cdrom` puts in another one. `--vnc` and `--boot-once` hold for one start: give them again. It is refused
  once the base disk, the ready point under it or the definition has changed. After `ie-proxy` the browser still
  goes through the proxy: do not play it again, that switches it off.
- Before `ready`, wait until the desktop is idle: a picture of the Start button, then
  `--stable 5`. Stillness alone is not enough: the boot stands still for over 12 s.
- The guest's clock goes on from the moment the point was saved, not from the current time
  (matters for cookies, certificates and file dates).
- `--change` on a Windows desktop also sees the taskbar clock: add `--region`, or use `--image`.
- `win95` (Windows 95 OSR 2, docs/win95-install.md) is driven as `win98se` is, and has ready points of the same names.
  Internet Explorer 3 there has the recipes `ie-setup` and `ie-open` only: no proxy, so no text of web pages.
- `win98se` has two ready points: `desktop`, and `browser` (Internet Explorer set up and open at
  about:blank, for `ie-open`). `browser` was made from `desktop` with `ie-setup`.
  Both show 24 bits a pixel (recipe `true-color`); a base machine installed by hand itself starts in 16,
  one from `build` in 24, and there `true-color` fails.
- Never type a password or a key in a run you did not start for it: the run's journal keeps all
  that is typed until `down`. Read a draft before it goes into git.
- Windows draws a menu or a window from the top down: wait for the last thing drawn, or add
  `--stable 1`, before you look for something else on the same screen.
Mouse (`click`; in `act` and in recipes `click`, `click_at`, `drop`, `drop_at`, `button`, `double`, `hold`, `wheel`):
- The text must be in one place, or be a whole line in only one. Failing that, the same is asked of
  the places in the active window alone. Else nothing is clicked (exit 1; `act` says `NOT CLICKED`)
  and the message lists the places. It is matched line by line: the name of an icon may take two
  lines, and either will do.
- The first click takes 6 s more on Windows 95, 9-12 s on 98: it looks for the pointer in the guest's memory. A ready
  point keeps what was found: click once before `ready`, and its runs click at once.
- A busy guest is waited for: 10 s if it reads no mouse at all, 30 s for a whole way, the first search included
  (`has not read all of its mouse for 10 s`, `did not come to X,Y within 30 s`: look what it does, then click again). A drag has
  30 s too, once the pointer is at its start. `a program holds` it is no matter of time: a game that wants `turn` and `aim@`.
- `CLICK IN DOUBT: the button went down, but ...`: a program took the pointer away just then, or the guest stopped reading its
  mouse. Something may have been clicked, perhaps the right thing: look before you click again. `went down perhaps once only`: a
  double click may not have been finished.
- After a click the pointer stays there: a tooltip may come up, and a menu item under it lights up. A letter under it
  cannot be read (`Выпо�нить`). `click` moves it aside and looks again; `find` and `wait` do not, a timeout of `wait` tells of it.
  A tip that covers what is to be clicked is waited out: a text that is really gone is told some 7 s later for it.
- `'Install' is only a text, no part of a button; a button stands at 295,202 beside it` (at the end of the message of
  `act`, on stderr after `click`): the click came through, but nothing there takes it. Click the place it names, `--at 295,202`;
  do not try the same text again. It is told for small buttons with a picture only: no such message proves nothing.
- Drag: `click win98se@try1 "^drop.txt$" --drop "^Корзина$"`, or `--drop-at 400,300`, or so far from the start:
  `--drop-at=+100,-20` (with `=`). A window is dragged by its title: `--at` 10 pixels under its top (`front` tells
  where it is). What comes of a drop may come late: wait for it, not for `--change` alone.
- `--hold ctrl` (or `shift`, `ctrl-shift`) holds keys meanwhile: ctrl adds a file to the chosen ones, a drag with it copies.
- `wheel win98se@try1 3` turns the wheel down, `-3` up. It scrolls what has the focus; Internet Explorer only with the
  pointer over the page, and not within 0.5 s after a click (a step with both waits by itself).
- In `act` and in recipes `move` is `button = "none"`, and `key --hold` is `hold_seconds` beside `keys`: the last key
  comes again and again meanwhile, as from a keyboard. Several combinations are held one after another, 60 s each at
  most, and another command on that machine gives up after 30 s of waiting. After a `move` wait for a text:
  what lights up at once under the pointer is no `--change`.
- In a text mode (a DOS program on the full screen) `click`, `--at`, `--right`, `--double` and `find` work too: the pointer
  goes from the corner to the cell, 1-2 s each time. The program must show a mouse pointer of the usual kind (a cell with its colours
  exchanged), else `NOT CLICKED` after 5-8 s, as at the prompt of DOS. No drags there. With 50 lines under Windows
  (`mode con lines=50`) the number of lines is told wrongly: do not click there.
- Otherwise it needs a guest with a mouse driver that is up, as Windows has.
Files for the guest (`put`; `vm.put(path, ...)` in a test):
- They stand in the root of D: with their own names, Russian ones too; DOS without Windows sees short ones in Latin
  letters. An earlier `put` is gone then, and a window of D: closes or wants `f5`. Unpack an archive here, and put the folder.
  A program that runs from D: is close to a blue screen then ("Ошибка при чтении компакт-диска"): close it first, and give
  all files that you need together in one `put`.
- D: is read-only, and so are files that Explorer copies from it. `xcopy d:\ c:\work /e /i` in a DOS window copies
  them all without that. A CD with `autorun.inf` in its root may start by itself.
- `ready` refuses while such a CD is in the drive: first `put ... --back`. A recipe has no step for it.
Typing (`type`; `key` for combinations):
- The keyboard layout is changed where a letter needs it. In Windows programs it stays so, as a
  person would leave it. In DOS, in a DOS window too, it goes back to Latin before each Enter, at the
  end of a text and after `key alt-ф`. A text that cannot be typed is told (exit 1; `act` says
  `NOT TYPED`).
- `key alt-ф` opens a menu with a Russian hot key, in the Russian layout. With a menu open, the Start
  menu too, the layout is not changed: that would close it (`NOT TYPED`). A Latin letter in a
  combination is only a key of the keyboard.
- Text goes to the window that has the focus: after an Enter or a click that brings another one, wait
  for it before you type (in `act`: a step of its own). If another one comes up while the layout is
  being changed, or the guest reads no keys for 0.5 s and Windows tells of another window (or no
  longer tells which), the rest is `NOT TYPED`, and the message says how much was typed before it.
  Text for a DOS window is not watched so.
- Keys are not lost on a busy computer, but late: the Start menu may come up 7 s after `ctrl-esc`.
  Do not press again, wait longer: the second press closes the menu. A combination is held until the
  program in front has taken it (0.5 s, on a busy computer some seconds; 2-5 s more where the windows
  are not known: the first one on a new machine, each one in the setup and while Windows boots), and
  a letter goes out when the guest has read the last one. A guest that reads no keys for 10 s is told (`NOT TYPED`).
  In DOS, in a DOS window, in setup, while Windows boots and for `ctrl-alt-delete` it cannot be told
  that a key was taken: there the combination goes up 0.6 s after the guest has noted shift, ctrl or
  alt. The same happens, with no message, when a key is not taken within 10 s.
- `\n` in a shell's quotes is two characters, not Enter: write `$'dir\n'`, or `key ret` after it. In recipes and MCP it is Enter.
- `ctrl-a` selects nothing in many fields of Windows 98 (the address of Internet Explorer, a file's name when saving): the
  text is added to the old one. Press `home`, `shift-end` first.
- Not known: Caps Lock, and Russian left on in DOS by keys pressed by hand.
- In Windows setup and while Windows boots the layout cannot be read: Latin only, as on a US keyboard.
  So it is in a text mode without `keyb ru` in the memory (a boot menu, a DOS from another disk),
  and where EMM386 has loaded it high.
Games and anything else that does not wait for you (`turn`; `vm.turn("up:0.5")` in a test):
- **A program that goes on while you think is played by `turn`, by keys or mouse**, not by `click` and `key`: those let it run
  for a second or more each time, and on while you look at the picture.
- `turn M click@300,200 right-click@500,90 up:0.5 :0.2` lets the machine run only for these moves, one after another,
  then it stands still, its clock too, until the next turn. Look and think as long as you like: the program cannot
  tell. `turn M` alone stops it where it is, `turn M --go-on` lets it run on.
- Keys: `up:0.5`, `left-up:0.2` (both at once), `ctrl` (no time: 0.1 s), `:0.2` (nothing pressed).
- Mouse, at pixels of the picture: `click@300,200`, `right-click@`, `double-click@`, `shift-click@`, `ctrl-right-click@`;
  `click@300,200:0.5` holds the button so long. `move@799,300:1` only points (the edge of a map, to scroll it:
  that may work only at the very edge of the picture, `move@0,300`, where `move@2,300` does nothing).
  `drag@100,100..300,250:0.5` is a frame around units; `..+200,+150` is so far from the start, `9,9..90,9..90,90` has a stop.
  `click:0.5` with no place presses where the pointer is. Not texts: `find` gives their pixels while the machine stands still.
- A game that aims with the mouse: `aim@+40,0` moves the mouse itself by 40 of its units at once (each number with its sign; a
  game makes of them what it likes), `click-aim@+40,0:0.3` with the button down, `w-right-click-aim@+40,-5` with a key too.
- `left` and `right` are buttons only right before `click` and `drag`; else the arrow keys: `right-right-click@` is the right
  button with the right arrow held, `shift-right-left-click@` the left one with shift and that arrow. `right@300,200` and
  `right-shift-click@300,200` are refused: the button or the arrow?
- The pointer's way takes 0.02-0.1 s of the guest's time (to 0.3 on a busy computer), and the answer tells how much. Some 0.5 s
  more where a report of the mouse got lost (one in a hundred or fewer), 0.1 s for the first place after an `aim@`, once a turn where Windows has another speed of the
  pointer, and once a run. Single turns take more, once each: 1 s the first one of a run on Windows 98, 1.2-1.4 s one after a
  right click on 95, 1-5 s the first one after another window came up. Where the place that led has stopped with that window,
  this one may also be broken off after some 7 s, with nothing pressed: make it again. In a run where nobody has clicked yet the pointer is looked for first, through two corners of the
  screen, 4-7 s: `click` once before the game.
- A click that is told as done went down at its pixel, also in a guest that is late. That counts together: how late it moves the
  pointer after it has read the mouse (0.05 s was the most seen, with the computer as busy as could be), and how late the copy
  of the place is that may lead (0.08-0.4 s seen), up to 0.5 s in all. Right after an `aim@`, or a move that had to be sent
  again, the guest itself may be 0.1 s late. Later than that is not promised, nor what a program does to the pointer within the few milliseconds of the press, or while a copy of its place still says that pixel.
- The button goes down as soon as the pointer is there. If a program must see it there first: `move@300,200 click`. Two clicks
  at one place within 0.5 s are a double click: put `:0.5` between. No button stays down from one turn to the next, and there is no wheel.
- `TURN BROKEN OFF` (exit 1): the pointer could not be led, or was not at its place when the button was down; the message names
  the move and says if the button went down. The moves after it were not made, nothing is pressed any more, the machine stands
  still. So it ends 2 s after the last report too if a program moves the pointer all the time, and after 20 s for one place. Look before you repeat a click: it may have hit something else. A game that hides the pointer or puts it back wants `aim@`.
- `--frames 4` takes so many pictures (9 at most), evenly over the turn, to see how something moves: all in one PNG, in rows. In MCP each is a picture (`save_to`: all in one).
- `THE MACHINE DOES NOT STAND STILL`: QEMU refused to stop it after an input or a wait, and the game goes on. `turn M` stops it.
- `text`, `find`, `front`, `shot` and a mere look work while it stands still. `click`, `key`, `type`, `wait`, `put` and recipes let
  it run for as long as they take, and then it stands still again. In a test so do `vm.perform` and `vm.put`, but not
  `vm.press` or `vm.wait_for_text`: call `vm.turn(go_on=True)` before those.
- 60 s a turn at most, and as much for all ways of the pointer in it together; no Russian letters. Some games miss a key that goes down again at once: write `:0.05` between two of the same.
- What the last key or click did may show only in the next turn: end with `:0.2` to see it.
- A turn may end in the middle of a program's drawing: a picture of two halves, old and new, is not a bug of the game. Take
  another `:0.05`.
- A program of your own that must be quick: what goes from memory to the screen is dear here, by GDI and DirectDraw alike (480x300 points in
  24 bits: 38 ms), a copy from one place of the screen to another is not (0.3 ms). Numbers it measures (pictures a second) go best into
  its window's title once a second: `front` reads that, and the version there tells which build is in front.
- A slow game counts its own frames: at 10 a second the same turn moves it by a frame more or less. Look, do not reckon.
- `health` says `paused` (exit 4) meanwhile: that is no hang. In a recipe: `turn = ["up:0.5"]`, with `go_on = true` for the last one.
The web in the guest (docs/web-proxy.md):
- `uv run wintage proxy --host site.ru=127.0.0.1:8000` runs until it is stopped and prints each request and
  each script error; then `play win98se@try1 ie-proxy port=8118` once a run, and `ie-open` by the site's
  own name, always `http://`. In a test: the fixture `wintage_proxy`. A page with counters, videos and advertisements loads for a
  minute: `--only site.ru` leaves other sites out (`wintage_proxy.only = ("site.ru",)`).
- After `ie-proxy` the text of a web page is a part of the screen's, while the proxy runs: `click "Log in"`, `wait "Welcome"`,
  `text`, recipes and MCP take it like any other (`[____]` an empty field, `[x]`/`[ ]` a checkbox, `(*)`/`( )` a radio
  button). A page tells of a change 1-3 s late: after a click wait for a text that only the new page has.
- `uv run wintage page "Log in"` asks the proxy itself, whatever lies over the browser: it waits for a text on the web page and prints where to click it (`x,y`, for `click --at`);
  with no pattern it prints all that the page shows. In a test: `wintage_proxy.page.wait_for("Log in")[0].region.center`.
- `play win98se@try1 ie-loaded` after `ie-open` waits until all of the page is there, pictures too. `--stable` does not do:
  the browser's sign turns while it loads.
- After a script error Internet Explorer may show a window of its own over the page: `esc` closes it.
Waiting (`wait`, and `click`/`key`/`type` with the same options):
- Wait on the screen, not with `sleep`: `--change` (against a frame taken before the keys; for a click, with the pointer
  already there and what lights up under it drawn),
  `--stable S` (nothing moves for S seconds: a dialog has finished drawing), `--image PNG`
  (exact match; cut templates with `shot --region`, in the same video mode and colour depth),
  a text regex (any mode), `--window` and `--highlighted` (below), `--region` to look at one part
  of the picture (not text).
  `--shot` saves the screen at the end (after an input with no wait: once the screen has changed and stood still for
  a second, as in `act`, but at once if the machine stands still between turns: see below), also on a timeout or a hang; if the file cannot be written
  then, that is only a warning, and the exit code stays that of the failure. Blinking cursors are
  ignored.
- **A picture after an input with no wait may still be the old screen; that is no reason to click again.** `the click is done: do not
  repeat it. The machine stands still again`: between turns the picture is taken before the program has answered, and
  `turn M :0.3 --shot PNG` (or longer) shows what came of it. `it differs in X,Y,W,H, and only a little`: perhaps just a
  button drawn pressed, and the next screen takes some seconds more; for a checkbox it is all there is. `but that may not come
  from the click`: something moved by itself before it too, or the button went down so late that a tooltip may be the change
  (the brackets at the end say which). `NOTHING CHANGED` is no reason either: a slow program may still answer. Wait for what should come, or look again later. Without such a word nothing is
  promised either: a large change may be the first of two. After a key only the place of the change is told.
- `--change` after a click counts all that is drawn from the press on, a button that goes down too: that cannot be told from
  a checkbox. The message says where the change is: if it is only what you clicked, the new screen is yet to come. Better
  wait for a text, a window or a picture of the new screen.
- Where something moves by itself `--change` is done at once; the message says what still changed just before the click too. Give a
  `--region` without it. It also says when the button went down so late after the pointer had come (with `--hold`, on a web page,
  on a busy computer) that a tooltip may be the change. A change that is gone again at the end of `--stable` counts, and is told. So for `--stable`: its timeout says where the screen changed in the last 5 s.
- A text that is already on the screen ends the wait at once, also after a click or keys: wait for one that only the new
  screen has.
- `--window REGEX` is the title of the active window (Windows 95 and 98), `--highlighted REGEX` a
  highlighted line, each matched on its own. Both go with a text, and then all must hold at once.
  Like a text, they are done at once if they held before the keys. A window is active before it is
  drawn: add `--stable 1` before you look for what is in it. Titles have their real letters: Latin
  and Cyrillic ones differ. On a timeout the message tells the window and the line that are there.
- Join commands with `&&`, not `;`: after a `click` that was refused an Enter goes to whatever has the focus.
- Keep `--timeout` (default 60 s) under the tool's own limit (Bash: 120 s) and call `wait`
  again if needed. Exit codes: 0 done, 1 error, 2 bad or contradictory options, 3 timeout (the
  message says what the screen shows), 4 the machine stopped or hung, 5 `--fail-text` showed or a
  recipe failed. A hang here means the BIOS
  timer stood still in real mode for `--hang-after` seconds (10 by default; `health` checks the
  same), the processor tried one FPU instruction for as long (Windows 98 after a restart without the
  computer: answer "Нет" to that question, restart the computer), or QEMU did not answer QMP for 30 s.
- QMP serves one client at a time: while a `wait` runs, another `wintage` command on that
  machine waits for it (and gives up after 30 s).
Text in graphics modes (`text`, `find`, `wait`):
- Lines come top to bottom across all windows, the ones behind too. `--active` (`active` in the MCP
  tools) leaves those of the active window and its menus; `wait` still looks at the whole screen.
- One or two letters count as text only with nothing drawn next to them, unless their font also
  writes a longer word on the screen: icons are full of letter-like dots.
- Left out as no text (letters found by chance in a TrueType font): a line with several "�" and never 4 letters in a row,
  and one of two letters and a "�", unless it looks like a short label ("Н�т").
- Exact letters or "�": a mouse pointer over a word hides a letter, and a pattern with that letter
  does not match. Letters that look the same (Latin and Cyrillic "C", "I" and "l") match each other.
- `^` and `$` are the ends of a line in every pattern, for `wait` as for `click`: `^list$` is a whole line.
- Case matters: "Display", not "display" (or `(?i)`). Reading a changed screen takes 1-2 s,
  one full of a game's textures 2-3 s, the slowest seen 5.4 s.
- TrueType text (docs/fonts.md) is read in ten faces: Arial and Arial Bold 13 and 16 pixels, Times New Roman and its
  bold 16, Courier New 13, Tahoma 11, Verdana 11, Lucida Console 10 (a DOS window). Another text that you see in a picture
  and `text` does not tell: `fonts M --look x,y,w,h` with a place of one font and size, a dozen letters or more. It
  tells the face and the text, and all runs of the machine read with it from then on. If it refuses, nothing is kept (two faces may read the same
  there: it names both): take another place, or ask for a picture. `--face "Arial Bold" --size 24` if you know it; `--add game.ttf` for a font that a
  program brings, then `--look`. Each face costs up to 0.1 s at every reading: no more than are needed.
- Not read: letters with smoothed edges (off in the ready points; docs/fonts.md), web pages in other faces (through the proxy, above).
  A DOS window in another font: `alt-ret` makes it full screen, a text mode that is read.
  Do not go back to a window from there: in 24 bits the next scroll spoils the whole screen (TODOS.md).
- `fonts` refuses while the machine runs, with no disk, without `mcopy` (mtools), or when
  `var/<name>/fonts` holds anything but plain `.fon` files; the old fonts stay then. Broken TrueType fonts are told and
  left out. `--look` needs the machine running, `--face` and `--add` do not care.
- Left idle for a while, Windows 98 blanks the screen and `text` prints nothing: press `ctrl`.
What is in front (`front`, and the first lines of an MCP answer):
- Windows 95 and 98 themselves say which window is active and what has the focus, with the full
  titles. In a full-screen DOS program there are no windows, only the highlighted line is told.
- The highlighted line is found by its colours, in a graphics mode with the standard ones of Windows
  only, and only in the active window and its menus. It is not told in a DOS window or in what `text` cannot read.
- The first look at a machine takes 2-5 s more: it finds the lists in the memory and keeps the
  addresses in `var/<name>/windows.json` for all runs. While Windows is still booting each look costs
  that, and the answer is an error (`active window unknown` in MCP).
MCP: `.mcp.json` (gitignored, from `.mcp.example.json`) starts `wintage mcp`. If you have its tools,
prefer them to the commands above: `act` clicks, types, presses, waits and returns the screen in one call;
`play` and `draft` are the recipe commands.
- Give `act` an `until_text`, `until_window` or `until_highlighted` when you know what comes.
  Without a wait it returns once the screen has changed and stood still for a second: a slow
  machine may pause longer half-way. `The click is done, do not repeat it` in the message: that may be no answer yet (see `--shot`).
  So it does between turns too, and a game goes on for that second or more: play by `turn`.
- Results that begin with TIMEOUT, FAILURE SEEN, NOT CLICKED, CLICK IN DOUBT, NOT TYPED, TURN BROKEN OFF, RECIPE FAILED, NOTHING CHANGED, BAD PATTERN,
  SCREEN NOT READ (`fail_text` with no fonts to read the screen with) or MACHINE STOPPED OR HUNG
  are not marked as errors: read the first line.
- `save_to` (in `act`, which without input just looks, and in `turn`) wants a new file name each time. `save`
  and `load` on a base machine want `write_base`, as `up` does: only when the owner asks.
- With `stable` after input, `timeout` covers the reaction and the stillness together.
- A tool or parameter added to `mcp_tools.py` is seen by a client only after it restarts the server.
- The vnc-controller in the same file looks at 127.0.0.1:5900 with no password. It is for VMware
  machines; for `win98se` the wintage tools do all it does.

## Follow-ups (TODOS.md)
Anything noticed but not done goes into `TODOS.md` in gstack's format
(`~/.claude/skills/gstack/review/TODOS-format.md`): a component section, then
What / Why / Context / Effort / Priority (P0 blocks the next release ... P4 someday).
Done items move to `## Completed`.
