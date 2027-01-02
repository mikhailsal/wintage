# Architecture

## Layers

```
 consumers         starcraft7x tests | vintage software projects | AI agents
                          |                    |                       |
 interfaces        Python library      `wintage` command          MCP server
                          \____________________|______________________/
 control           Vm: screen (text, pixels), keyboard, mouse, saved states, files
                          |
 backends          QEMU over QMP (now)  |  VMware over VNC + LPT file (later)  |  ...
                          |
 machines          machines/*.toml (git) + local.toml media (local) + var/<name>/ state
```

- **Machines** (`src/wintage/machine.py`, `machines/`): definitions validated field by field.
  An unknown field is an error, so a typo never silently falls back to a default. `[disk] file`
  must be a plain name ending in `.qcow2` (the state folder holds other files too), and
  `[screen] codepage` a codec with one byte per character.
- **Backend: QEMU** (`src/wintage/qemu.py`): builds the command line, starts QEMU daemonized
  (`-daemonize`, `-pidfile`), stops it through QMP `quit` (then SIGTERM, then SIGKILL). State
  lives in `var/<name>/`. Daemonizing means QEMU is never a child of a long test process, so it
  can't linger there as a zombie.
- **Control** (`src/wintage/vm.py`, `qmp.py`, `textscreen.py`, `keys.py`, `png.py`):
  - text screen: QMP `pmemsave` of the BIOS data area (0x400) and of the text buffer (0xB8000
    or 0xB0000), decoded in the machine's DOS code page with the PC glyphs for control bytes;
  - pixels: QMP `screendump` (PPM) converted to PNG with zlib;
  - text in graphics modes (`reading.py`, `colours.py`, `glyphtree.py`, `words.py`, `found.py`,
    `screentext.py`): Windows 9x draws a letter as the same
    pixels every time, so the screen is compared with the glyphs of its bitmap fonts, exactly.
    Per colour, every pixel column becomes one integer, and the letters are looked up in a tree
    of columns. The bold face, a hot key's underline and the focus frame are drawn by Windows and
    imitated or erased here. Latin and Cyrillic "a" are one picture: the word around decides
    which is printed, and a search matches either. What fits no letter shows as U+FFFD.
    The 32 colours that begin most often are looked at. Where a screen has more (the ground of a
    game, a photo, shaded title bars), the 20 that Windows always has are looked at too, and 32 more
    with the most upright strokes: speckles begin more often than letters, but rarely with one. On
    such a ground a stroke begins at a hundred thousand places, so the few pixels around each are
    looked up once for all sizes of all fonts. A glyph may reach out of its cell, as in a slanted
    font: then the ink in a cell must be just that of the letters read there. Bitmap fonts have none.
    Where two fonts explain the same pixels, the first one found stays. Another takes its place only
    where that one is no text by the rules against bits of icons, or has a hole that the other has
    not. How much a font writes elsewhere does not decide between two that are both text;
  - fonts (`fonts.py`, `fontfiles.py`): `.fon` files (FNT 2.0 and 3.0) copied by
    `wintage fonts` from the machine's own disk to `var/<name>/fonts/`; runs use them too. The
    disk is only read: `qemu-img convert` to a temporary raw file, then mtools. It refuses while the
    machine runs, and when `var/<name>/fonts` holds anything but plain `.fon` files;
  - faces (`faces.py`, `cli_fonts.py`, `facelook.py`): the same copy gives the TrueType fonts, which go to
    `var/<name>/faces/` with a file of letters for each face and size that is looked for, in JSON. Reading needs
    only those. `--look` tries every font in the sizes that the height of the letters allows: first a few
    frequent letters, by the shapes of touching pixels that they are made of, then the whole text with the
    eight best. Only shapes that lie wholly in the place count (`textplace.py`). It keeps a face only if the
    letters that it reads explain 95 of 100 pixels of the text and no other face comes near. Of two that
    read the same neither is kept. A lock beside the folder lets one command at a time change it;
  - TrueType letters (`truetype.py`, `sfnt.py`, `ttoutline.py`, `ttmachine.py`, `ttstate.py`, `ttmoves.py`,
    `ttpoints.py`, `ttfill.py`, `ttbudget.py`): `draw(font, size, chars)` gives a face at a size as a `Font`, each letter pixel
    for pixel as Windows 95 and 98 draw it without smoothing. An outline is scaled, fitted to the pixels by the
    font's own instructions, and filled. What goes wrong with a
    font is a `FontError`; a damaged letter is left out. A font is data from a disk that we do not
    control: every offset is checked, a letter has limits, and all letters of a size share one budget
    of work (`ttbudget.py`): instructions, points, crossings, pixels. A font that spends it is refused
    as a whole: with the later letters missing it would look like a good one;
  - keyboard (`uptake.py`): QMP `input-send-event` with QEMU qcodes. QEMU keeps 16 bytes for the
    guest and drops what comes after them, so nothing is sent before the keyboard controller's status
    (port 0x64, bit 0) says that all was read. Windows 9x looks whether ctrl, alt or the Windows key is
    down when the program in front takes the other key out of its queue, not when that key came. So the
    keys of a combination go down one by one, each when the last was taken, and up 3 ticks of the
    guest's clock after the last. Whether one was taken stands in the data of the thread's queue: how
    many events wait (at 6) and the time of the last one taken (at 0x3C). A timer moves that time too,
    such as the one of a blinking cursor, and a key that is still on its way does not wait yet. So both
    count only once the guest has read the keyboard and 2 ticks of its clock have passed. They count
    for the program that is in front when the key goes down, and for one that comes up after that:
    a timer of another one tells nothing of the key. Where the
    queue cannot be read (DOS, setup, a DOS program in a window or on the full screen, and
    ctrl-alt-delete, which no program gets), and when a key is not taken within 10 s, the combination
    stays down until the BIOS shift flags at 0x417 show it, and 0.6 s more;
  - the active window and the focus (`win9x.py`, `pagetables.py`): Windows 95 and 98 keep the list
    of their windows in memory that every program shares, and so does the place of each window, its
    title, its class and which one is active. It is read from outside, with no program in the guest.
    Where the lists are is found once by a search through a copy of the whole memory (the desktop is
    a window without a parent, as large as the screen), kept in `var/<name>/windows.json` and checked
    at every use by the shell's window, "Program Manager". The lists may change while they are read:
    then they are read again. What lies over the active window counts as its menu or list if it is
    of the same program and has no title bar;
  - the keyboard layout (`layouts.py`, `typist.py`): text is typed in the US and the Russian one, on
    machines whose DOS code page is cp866. Windows keeps a layout for each thread, 0x58 bytes into the
    segment of its message queue; that of the window with the focus counts. It is changed with
    Alt+Shift (or Ctrl+Shift), and seen to have changed before the next letter. If it does not change
    they are pressed again, but only after 5 s: a late one pressed twice would change it back. When the
    guest has read no keys for 0.5 s, the window and its layout are looked at again, and the typing
    ends if another window is there, or if that cannot be told any more (not in a DOS window). Nothing
    is changed while a menu is open (class `#32768`, or `BaseBar` for the Start menu). DOS does not
    tell its layout, but `keyb ru` has a combination for each: right Ctrl+Shift for Russian, left for
    Latin; whether the driver is there is seen by its block in the memory (`dosmemory.py`). Where
    neither is known (setup, a boot menu, a booting Windows), Latin letters go out as on a US keyboard
    and Russian ones are refused;
  - the highlighted line (`highlight.py`): in a text mode a strip whose background differs from the
    cells above and below it; in a graphics mode a line on the selection colour inside the active
    window or a menu of it;
  - waiting (`waiting.py`): polls the text, the pixels (`screendump` read in memory) or the active
    window until text, a window's title, a highlighted line, a template picture (`image.py`, exact
    match), a change or stillness shows. Text, title and highlighted line may be asked for together:
    then one look must show them all, with the same windows before and after the
    picture. Windows that cannot be read (it is starting, or a text mode is
    on) count as "not yet", and the timeout tells why;
    a cursor-sized change counts only after it has lasted a second, so blinking cursors do not;
  - health (`health.py`): run state, CPU mode from `info registers`, the BIOS tick count at
    0x46C; a count standing still in real mode means interrupts no longer arrive (a hang);
  - turns (`turns.py`, the moves as they are written: `moves.py`): QEMU's `stop` and `cont` around the moves, so a game
    stands still while an agent looks at its picture. The guest's clock stands too: 40 turns of 0.1 s with pauses
    between them were 4.05 s here and 4.01 s there. A machine is between turns when QEMU says `paused`, nothing else
    is kept; what needs the guest to run (a click, a wait, another CD) lets it run meanwhile (`awake`). QEMU refuses
    keys while it is paused, so none is lost unseen;
  - the pointer in a turn (`leading.py`): its way is the guest's time too, so it is computed, where `pointer.py` feels
    its way. Windows 95 and 98 make one pixel of a unit in reports of 1 or 2 units, and two from 3 units on, for each
    axis alone, up to 127 units a report. Each report goes out when the keyboard controller says that the one before was
    read (sent at once, one in some was lost; so, one in a hundred or fewer). Then the place in the memory must be the
    pixel. If it is not, a report was lost, or the guest makes something else of a unit, or it is late. To tell the
    first two apart the first fast report of a turn goes out alone: of one report all comes or nothing. And nothing
    more is sent until the place has stood still for 0.5 s with all reports read: if a report that was only late
    came together with the one sent in its stead, the pointer would be at the pixel for a moment between the two,
    and the button would go down beside it. So late may a guest be, then, and no later. Measured on another
    computer, from when a report was read until the place changed, 120 reports each: 4 ms as a rule, 26 ms at most;
    with the guest on one processor together with six busy loops 46 ms at most in Windows 98, 52 ms in Windows 95.
    Each wait has an end by the clock (2 s to come to rest, 20 s for a place, 60 s for all ways of a turn): a
    program may move the pointer all the time, and the place may be that of an earlier start. The report of 86 units
    to the left and none up or down is never taken by Windows 98 (its bytes end in AA 00, as when a mouse was just
    plugged in), so it goes out in two halves. Of the places in the memory that follow the pointer, some are copies
    that are 0.2 s late or more: the first turn waits 0.5 s for them, goes two pixels aside and back, and is led by the
    one place that shows it first. That may be a quick copy, so the others stay noted, and before a button all of them must
    say the goal. They are read while the guest stands still, which costs it no time, and looked at again for 0.25 s if one is late. After an
    `aim@`, or a move that was sent again, they may agree on the place of an earlier move with the last one read and not
    done yet: the guest runs on for 0.1 s then, twice the most that was seen, and all must still say the goal. A
    place that has made none of the moves by which the quickest was chosen is dropped then. If the rest do not agree, the pointer is brought there as by a `click` (`pointer.py`), which forgets what is proven to be a
    copy: 0.5-2 s, once. A button comes to the guest after the moves before it, so the place is looked at
    once more while the button is down: if none of them says it any more, the turn is broken off, and a drag called off;
  - saved states: HMP `savevm`/`loadvm` inside the qcow2 disk.
- **Throwaway runs** (`throwaway.py`): `var/<name>/runs/<run>/` holds a machine whose disk is a
  qcow2 overlay, so the base disk is only read. A ready point, `var/<name>/ready/<tag>/`, is a
  frozen run: its disk layer, its memory (QMP `migrate` to a file, read back with `-incoming`)
  and `ready.json`: the hardware, the QEMU version, and size and time of the CD, of the layer and
  of every disk underneath. A run keeps the same record (`run.json`) from its start. If any of
  these has changed, both the start from a point and the freezing of a run are refused, because
  old memory over a changed disk would corrupt the guest's file system without a word. A lock
  (`var/<name>/throwaway.lock`) keeps starts, `ready` and `down` of one machine from getting into
  each other's way. If `ready` fails before the machine is switched off, the run goes on.
  A program that will delete its run itself, such as a test, holds a lock on `owner.lock` in the
  run's folder (`pruning.py`). It is free once the program is dead: then `wintage prune` deletes the run.
  A run whose QEMU has ended goes on with `up name@run` (`again.py`): a boot from its own disk layer, never
  the ready point's memory. The disks under the layer and the definition must be as `run.json` has them; the
  QEMU and the CD may be others, and the record is written anew. The CD is the one that was in the drive:
  `cddrive.py` writes each change down in `tmp/cd-now.json`, since QEMU cannot be asked any more. While a
  change is under way nothing is written there; if it was cut off, a CD of `put` that is still there is taken,
  and the answer calls it a guess. What was known of the memory (`pointer.json`) is deleted; the port of the
  proxy stays, as the browser has it on its disk. This start holds the lock alone, so of two at once the
  second finds the run running. If it fails or is interrupted, up to its last step, QEMU is stopped and the
  files are put back as they were; QEMU starts last, as a `put` may change the CD from then on. A run that a killed test left belongs to nobody after such a start, and
  `prune` leaves it alone.
- **Installs** ([installs.md](installs.md)): `installing.py` reads `installs/<name>/`, makes the hard
  disk and the boot floppy on this computer (`iso9660.py` reads the CD, `fat.py` drives mtools) and
  runs the guest's setup as the run `<name>@build`. The guest says on LPT1 how far it is: that works
  in DOS, in setup and in Windows, before there are any fonts to read a screen with. The disk gets
  its name only after the guest has turned itself off, by a hard link, which replaces nothing.
- **Recipes** ([recipes.md](recipes.md)):
  - `recipe.py` reads the TOML into the same `Step` that `acting.py` performs, checks every field
    (`tables.py`, shared with the machine definitions) and fills in parameters: as they are in what
    is typed, escaped in patterns;
  - `playing.py` performs the steps in turn and stops at the first that fails. `Vm.play`,
    `wintage play` and the MCP tool `play` are thin layers over it;
  - `journal.py` keeps what was done with a throwaway run in its folder (`journal/steps.jsonl`,
    screens as PNG or text, the text of a web page, the title of the active window, the places of
    the windows and the highlighted lines of a text mode beside them), for the command line and the
    MCP server.
    A Python program leaves none: it is a script already. If it cannot be written, the step still
    counts and a warning is logged. A base machine has none: nobody would delete it;
  - `draft.py` turns a journal into a recipe. It joins a look into the input before it and
    suggests the window that came, the line an arrow key highlighted, or texts that were new.
    Screens are read only here, so the journal costs a run two pictures and two looks at the windows for each step (some
    0.1 s each; where the lists of windows are not known yet, none is made: that would take
    seconds); with a proxy also a question to it.
- **Files for the guest** (`Vm.put`, `wintage put`): `discmaking.py` writes a CD image, ISO 9660 for
  DOS with Joliet for the real names, and `cddrive.py` changes the CD over QMP. The image lies in
  the run's `tmp/` and goes with it, so `ready` refuses while it is in the drive, and it is
  still there when a stopped run is started again. A CD needs no
  driver, network or program in the guest, and no change of its disk under a running Windows.
- **Machines on another computer** ([other-computer.md](other-computer.md)): `remote.py` sends the words of a
  command and the files it reads over SSH to `serving.py` (`wintage serve`), which runs it and sends back what it
  prints, the files it wrote and its exit code. There the command goes by the user's own names for
  their files; `carried.py` gives the copy where one is read or written, so messages, journal and drafts are
  right for the user. `hosts.py` has the command lines of SSH and the tunnel by which a guest
  there reaches a site or the proxy here. A test holds a living machine, so for it one connection stays open:
  `farvm.py` is a `Vm` that sends each call to `session.py` there (`wintage serve --session`), which holds
  the run and deletes it when the connection ends. `parcel.py` packs calls, answers and errors: only
  data and wintage's own classes, never code. For an AI agent `mcp_relay.py` passes the lines of MCP on, each with
  the files that its call names; `mcp_carried.py` is the server there.
- **Mouse** (`Vm.click`, `wintage click`, `click` of `act` and of a recipe):
  - `pointer.py` brings the pointer to a pixel. The guest has a plain PS/2 mouse, which can only
    be moved by so much, and Windows makes of that what it likes. So the pointer is moved, looked
    for and corrected until it is there. The guest itself tells where it is: Windows keeps the
    place in its memory. The address is found by going to two corners of the screen (6 s with Windows 95,
    9-12 s with 98, once for each start) and kept in `pointer.json` of the run; a ready point hands it on to its
    runs, whose memory is the same. No driver, no guest agent.
    Of the 4 to 9 addresses found so, one is the pointer's in Windows 95 and 98: it showed 175 of 176
    moves, about 10 ms after they were sent. The others are copies, which a program makes when it
    hears of a move. On a quiet desktop they are as quick, but with the sheet of a control panel in front
    most of them stood still for good. So they are not counted, and the pointer has arrived only when all
    addresses that are noted say so. Which ones are copies is proven (`following.py`), not guessed: a copy that catches up
    with an earlier move looks as if it had made the last one, and one may keep a place that a program has taken the
    pointer back from. So small moves are made, each another way, and none is the sum of some before it. What
    makes three of them in a row exactly was told of the pointer at each of these places, so the pointer was there; an
    address that has made none of the same three is forgotten. To arrive takes two such moves, the last one to the place itself.
    A search through the corners may have met a program that puts the pointer back, and found copies only. But what makes
    the moves exactly tells where the pointer is all the same: so it is brought to a place beside the last corner, the memory is
    searched for that place, and all that says it is taken, if the next move shows that the pointer was still there.
    Half of what is found so is scratch memory: Windows writes the place there at each move, and something else with the
    next button (`272,0`, `63644,89`);
  - nothing is noted before it is proven, and in doubt nothing is pressed. All proof by moves stands before the button: just
    before it goes down all addresses must still say the place. After that they are only read, for a click must not become a
    drag. If none of them says the place any more, a program has taken the pointer away: a double click is not finished, and the
    message begins with `CLICK IN DOUBT` and says that the button went down. If only some say another place, nobody can know
    which are right, for a button overwrites scratch memory: the click counts as done, and nothing is forgotten for it. What a
    program does to the pointer within the few milliseconds of a press, or while a copy still says the place, cannot be ruled
    out. Everything that fails once a button went down is told so (`PressedError`, made in `mouse.py` alone), and a draft keeps
    the click; only a drag is called off with `esc`, drops nothing, and is `NOT CLICKED`. `tests/unit/crowd.py` is a guest with
    copies of every kind, lost reports, a slow mouse and programs that move the pointer, also around a button;
  - a button goes down with no such proof in three cases, where there is none to be had or nobody has named a place: in a text
    mode, for `press_button` and `drag_to` of a test with no `at`, and for `click:0.5` with no place in a turn;
  - no more is sent than the guest has read: QEMU keeps four reports of the mouse and adds up the rest, and Windows goes
    twice as far for a large one. A guest that reads none for 10 s is told. A whole way has 30 s, with the search if there is
    one, however slowly the guest reads, and a drag has one such limit from the last proof of its start to the drop;
  - `cells.py` does the same in a text mode, for a DOS program on the full screen. There each driver
    keeps the place in its own way, but the screen shows it: the driver exchanges the colours of the
    pointer's cell and puts them back when it leaves. So the pointer is sent to the corner, where it
    is for sure, and from there to the cell, 8 units of the mouse a column and 16 a row. The two
    cells whose colours changed in the same bits tell where it came to; if that is another cell, it
    goes on from there. A program that draws its pointer otherwise, or has none, is told. Nothing is
    dragged there: while a button is down the colours tell of the program's own marks as well;
  - `clicking.py` finds the text to click on (of several places the only whole line; failing that,
    the only place, or the only whole line, in the active window),
    and clicks in its lowest row of pixels: the arrow
    hangs down from there and hides no letter from the next look. If the picture of the line has
    changed while the pointer was on its way, the text is looked for again before the button goes
    down: another one may have taken its place;
  - the pointer shows in the picture, and an item may light up under it, so for a click a change
    counts from the screen just before the button goes down: a button that does nothing is not taken
    for one that did. A program may light its item up only some time after the pointer has come. So
    `hover.py` looks on until two looks are the same but for a cursor or a digit of the clock. The
    last look, the one that counts, begins 0.36 s after the last move of the pointer or later, and is
    over after 0.48 s. It counts from the move, as Windows does: to see that the pointer has come
    takes another 0.1 s. What a look costs is reckoned with: if it takes more than 0.12 s, the last
    one begins earlier, for the end is what matters. Windows 98 showed its tooltip 0.6-0.9 s after
    the last move; a button that goes down before calls it off. If the button is late all the same (one look
    took very long, keys are held, a web page was asked), the message says that a tooltip may have
    come or gone. All this is time of the host: a guest that lags behind it shows its tooltip later
    as a rule, but it may also light up later than any look. Only a click that is followed by a
    wait for a change or for stillness alone pays for that;
  - what is drawn by the press itself (a button goes down, a frame shows the focus) counts as a
    change: a checkbox changes no more than that. Instead the message tells where the change is, and
    what still changed just before the button went down. With a wait for stillness after it, it is the
    place of the change that counted, and the message tells if that is gone again at the end;
  - after an input with no wait the screen may have changed and come to rest, and still be the old one: a
    game draws its button pressed and then loads for some seconds. To wait longer would slow down each
    click on a checkbox, and no time is long enough. So `answers.py` tells what differs from the last look before
    the button went down. It says that the click is done, need not be repeated, and may not be answered yet, if only
    a few pixels differ (up to a twentieth of the screen: a button, two icons of which the other is chosen now, a
    tooltip that went, the pointer as an hourglass), if something moved before the click too, or if all is as it was (so too after `NOTHING CHANGED`). Between turns the command takes its
    picture at once, for a game must not go on alone, and says so, with the turn that shows more;
  - some programs write the name of a small button with a picture beside it, and that text takes no
    clicks: the click hits it, nothing happens, and it looks as if it had been lost. `labels.py`
    asks Windows right after the click (20-65 ms, and no button waits for it) what lies there. If it
    is a bare place of a window, and the nearest thing to the text is such a button with no title of
    its own, the end of the step tells where the button is; nothing else is clicked and the exit code
    stays. It is told also if something has changed, for a clock or a figure that walks does that too,
    but not if a text, a window or a picture that was waited for has come, though the screen may not
    have come to rest after it, or if the label is gone. (A text of `fail_text` on the same screen
    counts first: then the wait has failed, and it is told.) After a click with no wait the label is looked
    at once more half a second later, only if there is something to tell. A false alarm is worse than a
    missed one: the whole rule stands at the top of the module. Where the windows are not known (DOS,
    setup) nothing is asked, and whatever goes wrong with the note leaves the step as it was: an error
    of the step itself comes first on stderr. A machine that stands still between turns runs for that
    first look, but stands still again before the note is made;
  - a text that is not found may have the pointer on it, left there by the last click: `covering.py`
    puts it beside the text, at the same height (in the same item of a menu), for one more look: to the left
    if it would lie on another text on the right only, such as the next tab of a sheet.
  - a drag (`Drop` in `clicking.py`) looks for its end before the button goes down, and once more if
    the end has changed while the pointer was on its way to the start. With the button down the
    pointer is only corrected, never sent to the corners, and it must have come to rest at the end.
    A drag given up on the way is called off: `esc` and the release of the button go to QEMU in one
    command, so nothing is dropped half-way, even if the connection was lost.
  - the wheel is two buttons of QMP, `wheel-down` and `wheel-up`, a press for each notch. Windows 98
    knows it with no driver, but takes notches that come together for one: each waits until the
    program in front has taken the last one (`uptake.py`), 0.1-0.2 s. If it takes none for 10 s, the rest goes out
    unwatched, as keys do. Keys held during a click go
    down before the button and up 0.6 s after it: a program looks at them when it gets to the button;
- **Interfaces**: the `wintage` command (`cli.py`, `cli_text.py`, `cli_wait.py`, `cli_recipe.py`), a pytest
  plugin (`pytest_plugin.py`: the `wintage_run` fixture) and an MCP server for AI agents. What
  `name@run` means, and how machines start, stop and freeze, is shared (`targets.py`).
- **MCP server** (`wintage mcp`):
  - `acting.py`: one step, "click, type, press, wait, look", for the tool `act` and for scripts. With
    input and no wait it waits until the screen reacts and comes to rest. Timeouts and dead
    machines are outcomes with the last screen, not errors: an agent needs the screen most then;
  - `mcp_tools.py`: the tools; `mcp_view.py`: how a screen is returned: text by default, a picture
    when asked for or when there is no text. `up`, `save` and `load` touch a base machine with a disk
    only with `write_base`. Only `act` writes files (`save_to`), and never over an existing one;
  - `mcp_server.py`: the protocol on stdio, for clients of 2026-07-28 (no session) and for older
    ones (`initialize`). The calls of one machine wait for each other in a line (`Lines`), which
    has a thread only while it has work. A cancelled call ends at its next pause, between two
    characters too, with the keys released; a start, a stop or a save, once begun, is done to its
    end. It connects to QMP for each call, so the `wintage` command can be
    used on the same machine between calls. Programs it starts never see the protocol's streams.

## Decisions

- **QMP, not VNC, for QEMU.** QMP gives the screen, the keys, absolute pointer events, guest
  memory and saved states in one channel, with errors as data. VNC stays for watching, and for
  backends that offer nothing else (VMware).
- **Video memory, not Print Screen, for text.** Print Screen needs the guest's DOS to print it,
  goes through the guest's keyboard handler, and fails in programs that take that key. Memory
  needs nothing from the guest. The LPT1 file is still there (`parallel_file = true`) for the
  vnc-controller's `vnc_text_screenshot`, which works this way with VMware today.
- **The guest's own fonts, not OCR, for graphics modes.** General OCR guesses, and is weak at
  letters 7 pixels high. Exact comparison never takes one letter for another and needs no
  library. The price: each TrueType face and size must be known beforehand, so web pages need another way
  (the browser tells their text, see below). The fonts are Microsoft's: they stay in `var/`, and the tests
  draw letters of their own (`tests/unit/letters.py`).
- **TrueType letters are drawn here, in plain Python.** FreeType would be a dependency, and with it
  (2.11.1) 4 letters in 100 came out other than in the guests. The drawing is slow (0.3-1 s for a face at one size), but it is
  done once. It was written from the published TrueType specification, and from
  pictures of what both guests draw where the specification leaves a choice: how a half is rounded, which pixel
  stands for a thin part, how a line's height is found. Of 16 faces of Windows 98 at 18 sizes each 99.5% of the letters are the
  same pixel for pixel; none of the others is the picture of another letter.
- **Ten TrueType faces by default, others when asked for.** Each face takes time at every reading, and what
  fonts a program uses nobody knows beforehand. The ten are those found on some 130 screens of programs, games
  and sites; together they make a desktop 0.1 s slower to read and a screen full of text 0.5 s. All 27 fonts
  in all sizes would take minutes.
- **Standard library only in the core.** No Pillow, no VNC library, no MCP package: the core is small and runs
  wherever Python 3.11.4 runs. Dev tools are pinned in `pyproject.toml`, `uv.lock`.
- **Software CPU (TCG).** Windows 9x often breaks under KVM, and the host may have no KVM. TCG
  is slower but behaves the same everywhere, including CI.
- **64 MB of translated code** (`tb-size`). QEMU 6.2 keeps up to 1 GB by itself. A boot of Windows 98
  and the first start of Internet Explorer, two rounds, processor time and memory of QEMU at the end:

  | cache | boot | Internet Explorer | memory |
  |---|---|---|---|
  | 1 GB | 61-104 s | 32-53 s | 480 MB |
  | 128 MB | 53-62 s | 25-28 s | 263 MB |
  | 64 MB | 44-48 s | 25-28 s | 190 MB |
  | 32 MB | 45-47 s | 31-32 s | 155 MB |

- **Recipes without conditions or loops.** A recipe is data that three interfaces play and a
  draft can write. What needs a decision is Python that calls `vm.play`.
- **Memory in a file, not `savevm`, for ready points.** `savevm` keeps the state inside the
  qcow2 disk that made it, and an overlay cannot load it from the disk underneath.

- **A proxy, not a certificate of our own, for today's sites.** The old browser asks for plain
  `http://` and the proxy (`webproxy.py`) speaks HTTPS to the site. A certificate would have to be
  installed in each guest, and this computer's OpenSSL may refuse the protocols of 1999.
- **The browser tells the text of a page, nobody reads it off the screen.** Letters of TrueType fonts
  depend on the face, the size and the rasterizer. A script that the proxy adds (`pagetext.py`) asks the
  browser for its words and their places, in portions of 60 ms, and sends them as addresses of
  pictures, the one way out that every page has.
- **The page is a part of the screen's text, not a second kind of text.** `Vm.read_screen` puts its lines among those
  that were read (`pagelink.py`), so a click, a wait, a recipe and MCP need no word of their own for a page. The proxy
  is not told when a page is covered or gone; the list of windows says what is on top, and its title which page it is.

## Planned pieces (details in TODOS.md)

- **Files out of the guest**: from its FAT disk with mtools while the machine is off, or by LPT1.
- **More backends and machines**: VMware (the existing MS-DOS VM), MS-DOS 6.22, Windows 3.11,
  Windows 2000/XP with IE 6, old Linux.
