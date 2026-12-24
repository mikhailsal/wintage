# TODOS

Follow-ups we noticed and have not done yet. Format: `~/.claude/skills/gstack/review/TODOS-format.md`.
Priorities: P0 blocks the next release, P1 this cycle, P2 when P0/P1 are clear, P3 nice to have,
P4 someday.

## Keyboard

### A new window that takes the key within half a second

**What:** Let `Uptake` see that a key was taken by a window that came to the front after the key went down and took it before the next look for windows (0.5 s).

**Why:** Its event is then older than the first look at that window and does not count. The combination is held for up to 10 s, until another event comes there, and the keys after it go down unwatched. Nothing is lost by that, it is only slow.

**Context:** Found by two reviewers with a mock, never seen on Windows 98: 0 of 32 Ctrl+Esc on machines with 5% of a processor took that long. `Uptake._look_again` takes the time of the last event there as the point to count from. To count from the first window's time instead is wrong: a timer of the new window would pass for the key (`test_keys_may_go_to_a_window_that_came_up_meanwhile`). One way: note the times of all queues before the key goes down, if that can be read quickly enough.

The other side of it, also found with a mock only: after `_look_again` has added the new window, a timer of the first one still counts, though the key waits in the new one. The combination may then be released too early. "No watched queue may have anything waiting" is not the way: with it 7 of 12 first Ctrl+Esc took the full 10 s, since the Start menu's queue was busy.

**Effort:** S
**Priority:** P4

### A line that begins while Windows names no window is typed unwatched

**What:** When Windows does not tell for 1 s which window listens, look again before the next letters, and watch the window once it is told.

**Why:** Such a line goes out to the end as on a US keyboard, with no message, also if another window comes to the front. The documentation names only DOS windows as not watched.

**Context:** `_board` in `src/wintage/typist.py` returns a plain `_Board` then, whose `look_again` does nothing. Found by the last review of PR #12 with a mock; it was so before that PR too. Wait for the window before typing, as `CLAUDE.md` says, and it does not come up.

**Effort:** S
**Priority:** P4

## Machines

### Unattended Windows 98 install

**What:** `wintage build win98se`: rebuild the installed disk from the CD with no human (msbatch.inf answers, the product key from `local.toml`, `wait`/`key` steps for what msbatch cannot answer).

**Why:** A base disk anyone can rebuild is the point of "machines are code"; a hand-made disk is a pet.

**Context:** Windows 98 setup reads `msbatch.inf` (`setup msbatch.inf`). Deliver it on a second CD built with genisoimage, or on a FAT floppy image made with mtools. The steps by hand are in `docs/win98se-install.md`. The longest detour there was the missing PCI bus (Windows 98 misreads SeaBIOS's PnP BIOS; fixed by hand with the "PCI bus" driver and several reboots). For a script, try instead: `setup /p j` (Windows 98 SE enumerates through ACPI, per sporks.space 2025), or a SeaBIOS built without `CONFIG_PNPBIOS` (computernewb wiki, JHRobotics/softgpu); the second is a new piece of firmware, so the owner decides. Keep `-apic` either way (see "Local APIC LINT0 after a Windows 98 reboot").

**Effort:** L
**Priority:** P2
**Depends on:** None (the manual install is done)

### More machines

**What:** MS-DOS 6.22, Windows 3.11, Windows 2000/XP with IE 6, an old Linux; each with an install doc.

**Why:** Retro sites and vintage software target more than Windows 98.

**Context:** Add a TOML each. Windows 2000/XP can use `pointer = "usb-tablet"` (absolute mouse with built-in drivers).

**Effort:** M per machine
**Priority:** P3
**Depends on:** the owner's media

## Control

### Clean up runs left by a killed test session

**What:** `wintage prune`: stop and delete the runs whose owner is gone (a test session killed by SIGKILL, an out-of-memory kill or a CI timeout).

**Why:** QEMU is a daemon, so it outlives a killed pytest, and nothing deletes the `runs/t<hex>/` folder. Each one holds memory and disk space until someone runs `wintage down` on it.

**Context:** `wintage machines` lists such runs. `throwaway()` in `src/wintage/throwaway.py` could write its own pid and start time to `run.json`; `prune` would delete the runs of dead owners and leave the ones started by `wintage up`, which have none. Found by two reviewers of PR #3. The same command could delete `var/<machine>/tmp/fonts-*`: a `wintage fonts` killed by SIGKILL leaves a raw copy of the whole disk there (found in the review of PR #4).

**Effort:** S
**Priority:** P3
**Depends on:** None

### `ready` on a run that is still starting

**What:** Let `wintage ready name@run` wait until `up` of the same run has returned.

**Why:** `up` holds the shared lock and waits for QEMU's one monitor connection; `ready` in that moment holds the connection and waits for the lock. After a timeout `up` fails and the run is deleted, so nothing is lost but the start.

**Context:** `cmd_ready` in `src/wintage/cli.py` connects before `save_ready` takes the lock. The connection should be opened under the lock. It needs two commands on one run within the 1-3 s of its start. Found by the Codex review of PR #3.

**Effort:** S
**Priority:** P4
**Depends on:** None

### The mouse beyond a click

**What:** Drag, the wheel, and a mouse in DOS programs.

**Why:** `wintage click` covers left, right and double clicks in Windows 98. Moving a window, a slider or a file, and DOS programs with a mouse, are still out of reach.

**Context:** `press_button` in `src/wintage/vm.py` presses and releases; a drag needs the button down while `pointer.py` moves (its corrections must not leave the way too far). A DOS mouse driver counts in its own units (640x200 in text modes), so `Pointer` finds no pixel place in the memory and says so.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Put the pointer in its place by writing to memory

**What:** A second way to move the pointer, for special cases: write the place into the guest's memory instead of moving the mouse there. Moving stays the usual way.

**Why:** It takes up to 0.06 s instead of 0.5-2.2 s, and does not depend on how the guest speeds the mouse up.

**Context:** Tried by hand on 2026-12-23 in Windows 98 on throwaway runs. QMP cannot write memory, QEMU's gdbstub can: HMP `gdbserver unix:<path>,server=on,wait=off`, then `Qqemu.PhyMemMode:1`, `M<address>,4:<x and y, 16 bits each>`, `D`; skip the stop notices (`T..`) among the replies. One unit of a real move after it redraws the arrow; a click works without it too. 10 of 14 right clicks opened the menu exactly at the place; in the other 4 the memory held the right place, but the menu's corner could not be measured (probably desktop icons redrawn at the same time). Only one of the addresses `Pointer` finds steers the pointer (the first one in these runs). The others are copies or belong to something else after a while: after a write to all of them, clicks opened no menus. So write only to an address that was shown to steer, and move the mouse when in doubt. Programs that read the mouse's moves themselves will not see such a jump.

**Effort:** M
**Priority:** P4
**Depends on:** The first click of a run is slow

### Windows restarted without the computer may hang

**What:** Let `health` and the waits tell this hang, and see whether a newer QEMU or another CPU model is free of it.

**Why:** After "Да" to "Новые параметры вступят в силу только после перезагрузки системы" Windows 98 goes back to DOS and starts anew without a reset of the computer. One of three such restarts on 2026-12-24 stood at "Идет перезагрузка Windows..." for good. `health` said `ok`, and the recipe ended only by its timeout of 300 s.

**Context:** The cause, read from the hung guest: `CR0` was `0x1a`, so the TS flag was still set in real mode. The real-mode start of `vmm32` clears EM alone, then runs `fninit` (`3017:0033`); with TS set that is exception 7, whose vector leads to a bare `iret` in the BIOS (`f000:ff53`), and so round and round. The BIOS timer goes on, so the hang check, which looks at the timer, sees nothing. A real computer should do the same; that was not checked. A sign to look for: in real mode, one same EIP and that `iret` over many looks. Go round it with a full restart: "Нет", then Start, "Завершение работы", "перезагрузить компьютер", as the recipe `true-color` does. The Windows setup and driver wizards ask the same question.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Local APIC LINT0 after a Windows 98 reboot

**What:** Find out why a reboot started from Windows 98 leaves the local APIC's LINT0 masked, and whether `-apic` is the right permanent answer.

**Why:** With the default `pentium3` CPU every reboot from Windows 98 itself hung the machine on the splash screen; `cpu = "pentium3,-apic"` fixed it (checked 2026-12-21: several reboots, also right after `wintage load`). A guest without an APIC is fine for Windows 98, but the same trap may wait for other machines.

**Context:** In the hung state `info lapic` showed LVT0 = 0x00010000 (masked) and SPIV 0xff (APIC software-disabled), `info pic` had IRQ0 pending, the BIOS tick count at 0x46C stood still, and IO.SYS looped at 8505:9DFB (`mov dx,es:[46Ch]; cmp dx,ax; je`) waiting for a tick. A fresh QEMU process shows LVT0 = 0x00008700 (ExtINT, set by SeaBIOS) and keeps it after `system_reset` on `bios-only`; the reboots of setup's DOS phase worked too. So the Windows reboot path (probably a reset that SeaBIOS treats as a resume and skips its APIC setup) is the suspect. QEMU 6.2, its bundled SeaBIOS. `wintage health` and every wait now spot this class of hang: the tick count standing still in real mode (`--hang-after`, 10 s by default; tested by masking IRQ0 on `bios-only`).

**Effort:** S
**Priority:** P3
**Depends on:** None

### Caps Lock and the layout left on in DOS

**What:** Look at Caps Lock before typing; in DOS, find out which layout is on.

**Why:** With Caps Lock on, all letters come out in the wrong case. In DOS typing begins as if the Latin layout were on; when keys pressed by hand left the Russian one on, Latin text comes out in Russian letters.

**Context:** `src/wintage/typist.py`. The BIOS keeps Caps Lock in bit 6 of 0x417 (not checked in Windows 98). In DOS a Latin text could begin with the combination of the Latin layout, but then every text would have an extra one, and programs may see it. Not seen in practice.

**Effort:** S
**Priority:** P4
**Depends on:** None

### "Nothing was typed or pressed" after a try to change the layout

**What:** When the layout cannot be changed, say that its key combinations were pressed.

**Why:** `type "ж"` in a Windows with the English layout only ends with "nothing was typed or pressed", though Alt+Shift and Ctrl+Shift were pressed to find the Russian one. Nothing of the step reached the guest, so `draft` is right to leave it out; only the words are wrong.

**Context:** `NOTHING_DONE` in `src/wintage/typist.py`, added by `give_input` in `src/wintage/acting.py`; `draft.py` looks for the same words. "no text or key of the step reached the guest" would be true. Found by the last review of PR #11.

**Effort:** XS
**Priority:** P4
**Depends on:** None

### Boot device of a running machine

**What:** `wintage boot <machine> d|c`: the device for the next guest reboot.

**Why:** Windows 98 setup partitions the disk, then reboots and must boot from the CD again; `--boot-once d` is spent by then. During the first install this was done with the HMP command `boot_set d`, then `boot_set c` before the file copy.

**Context:** `Vm.qmp.hmp("boot_set d")` works on QEMU 6.2 (`pc` machine). The CD's own menu waits about 10 s and then boots from the hard disk.

**Effort:** S
**Priority:** P2
**Depends on:** None

### Monitor commands for debugging

**What:** `wintage monitor <machine> "info registers"`: run any HMP command and print its answer.

**Why:** A blank screen during the first install was explained by `info registers` (CPU at 0000:7E00 with DL=80h: booting an empty hard disk). It needed a throwaway script.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Text in TrueType fonts

**What:** Read text that Windows 9x draws with TrueType fonts: web pages in Internet Explorer, WordPad, Word.

**Why:** `text`, `find` and `wait` read bitmap fonts only (menus, dialogs, Notepad), so an agent still needs a screenshot to read a page.

**Context:** At a fixed size without smoothing the letters are fixed pictures too, but the rasterizer with its hinting makes them. Ways: draw each needed face and size once in the guest and cut the glyphs from the screen (kept in `var/`, like the fonts), or take the page's text from the planned retro proxy. `Reader` takes any `Font`, so only the glyphs are missing.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Rare misses when reading text off a graphics screen

**What:** Known gaps: a one-stroke word before a space ("I" in "I DO", a leading "- ") is left out of the line; stale text is read when Windows itself runs at 640x400; a scoped `(?i:...)` does not count lookalikes of the other case (`(?i)` at the start does); a pattern that spans lines of several fonts takes the lookalikes of every font on the screen, even of a line it does not touch, and a match over several fonts can hide a shorter one inside it (`EX[^l]T\nOK|OK`); two fonts that explain the same pixels are joined, so their lookalikes chain (one says A or C, the other A or B: B then matches C); a word whose last dot lines up with "..." can be taken for a dotted frame (seen with the tests' font, and with MS Serif 13 for a word that ends in "k"; MS Sans Serif and System are fine).

**Why:** Each can make `find` or `wait` miss a text, or a `wait` see one that is not there.

**Context:** Found by the reviews of PR #4; the owner decided on 2026-12-22 to ship with them. Lookalikes: `ScreenText.contains`, `Reader._twins_in` and `_without_shadows`; the real fix is to keep, for every letter read, what its own picture may be, and to match against that. The machine's real fonts have hardly any chains outside tiny sizes. The stroke: `_with_weak` in `reading.py` stops at a space, since a line of the picture beside a label would otherwise read as "I". 640x400 is also a true size of an 80x25 text mode with 8-dot letters (`VideoState.draws`), and QMP does not say which mode is on; comparing blank cells of the text buffer with the picture would. Also noted there: `_best` keeps a copy of the rest of the line at every letter (26 MB for 1200 letters in a row, more than fit on a screen), and `fonts.py` reads 16 of the 32 bits of the NE header's offset.

**Effort:** S
**Priority:** P3
**Depends on:** None

### The draft knows nothing of windows

**What:** `draft` could suggest `until_window` when an input brought another active window, and say so if the window or the highlighted line it waited for was there before the input, as it does for a text.

**Why:** A window's title is a surer sign than a text that was new on the screen, which is what is suggested now.

**Context:** The journal keeps the screen before and after a step as a picture or a text, not the active window (`Shown` in `journal.py`); reading it costs some 0.1 s a step, and 2-5 s while Windows is starting.

**Effort:** S
**Priority:** P4
**Depends on:** None

### The active window: known gaps

**What:** Other colour schemes of Windows (the highlighted line is looked for in navy only); the highlighted line in lists whose window is not active; looks at a Windows that is still booting in a graphics mode search the whole memory each time (2-5 s); blinking text of a DOS program counts as highlighted (bit 7 of the colours is blinking or a bright background, the BIOS says which at 0x465); a window of a program in the background that has the focus in its own thread, if it lies higher than the active one, may be taken for it.

**Why:** None of these is met with `win98se` as it is set up; another machine may have them.

**Context:** The scheme's colours are in the memory of USER too (`GetSysColor`), not located yet. For the boot: remember in the run that the search failed, and search again only after some seconds. Windows 95 should have the same structures, never tried. Found while writing `win9x.py` and in the review of PR #9, 2026-12-23.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Refuse nonsense durations in `wait` and `health`

**What:** Exit 2 for a `--hang-after` that is NaN, infinite or negative (and the same check for `WaitSpec.interval`), and for `health --seconds` below about half a second. `--timeout` and `--stable` are checked already, except that a negative `--stable` with no other wait counts as none (`spec_from_args`): `key m ret --stable -1` presses and does not wait.

**Why:** `--hang-after nan` turns the hang watch off without a word. `health --seconds 0` takes both probes inside one BIOS timer tick (about 55 ms), sees the timer standing still and says `hung` with exit 4 on a healthy machine.

**Context:** Found by the independent review of PR #2 (972e09d). Validate in `WaitSpec.__post_init__`, next to the check of `timeout`, and give `health` a minimum watch time or an argparse type that refuses short ones. `test_health_exit_code_follows_the_verdict` passes `seconds=0` with fake probes 2 s apart; make it honest. The MCP tools refuse such numbers already (`minimum` and `MAX_NUMBER` in `mcp_server.py`).

**Effort:** S
**Priority:** P3
**Depends on:** None

### `wintage find` with a pattern that never ends

**What:** Search the lines in `ScreenText.find` through `matching.py`, as `contains` does.

**Why:** `wintage find win98se "(a+)+$"` can hang on an unlucky line and hold the machine's QMP connection until it is killed.

**Context:** `matching.spans` starts a process for every text it searches, and `find` searches each line on its own (`^` and `$` mean the line): it needs a helper that takes many texts at once. Only the command line uses `find`, so Ctrl+C ends it. Reported by the outside review of PR #5.

**Effort:** S
**Priority:** P3
**Depends on:** None

### One helper process for all fonts of a screen

**What:** Search the text of every font in one helper process, and let a cancelled call end it.

**Why:** A pattern with a group or two repeats starts a Python process for each font on every look at a graphics screen, and a cancelled `act` waits for it, up to 5 s in the worst case.

**Context:** `ScreenText.contains` calls `matching.spans` once for each font's letters and once more for all of them. Plain patterns ("OK|Cancel", "Done.*") are searched for without a process. The same helper would serve `find` (above). Reported by the review of PR #5; the cost was not measured.

**Effort:** S
**Priority:** P3
**Depends on:** None

### A failed picture could take another program's file with it

**What:** Write the picture of `act`'s `save_to` under a temporary name and give it its own name only when it is whole.

**Why:** When the write fails (a full disk), the unfinished file is deleted after a check that it is still the same file. Another program that replaces it between the check and the deletion, within microseconds, loses its file.

**Context:** `_save` in `src/wintage/mcp_view.py`. Found by the last review of PR #5; the owner decided on 2026-12-22 to ship with it written down. A hard link (`os.link`) gives the name without overwriting, but FAT disks have none.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Letters that look the same but are not equally wide

**What:** Check whether a search takes "l" for "I" (and other twins) in the middle of a word when their widths differ in that font.

**Why:** `Reader._twins_in` compares the pictures without the empty columns on the right, which is right only for the last letter of a word; inside a word the next letter's place tells them apart, so `CIAO` may match a search for `ClAO`.

**Context:** Reported by the outside review of PR #5 about the code of PR #4, reproduced there with the synthetic test font; not checked with the fonts of Windows.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A failed `--shot` hides the exit code

**What:** When `--shot` cannot write its file after a timeout, a hang or a `--fail-text`, print a warning and keep exit 3, 4 or 5.

**Why:** Today the `OSError` from writing the picture replaces the wait's own error, so a timeout, a hang or a failure text exits 1, the message about the screen is lost, and the journal of a run gets the file error without the last screen. A failed recipe does the same: `play` exits 1, not 5, and `Vm.play` raises `OSError`, not `RecipeFailedError`.

**Context:** `run_wait` and `_save_last_screen` in `cli_wait.py`, `_save` in `cli_recipe.py`, `Vm.play` in `vm.py`. Noted in the pre-landing review of PR #2 and by the Codex review of the `recipes` branch.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Hang watch: deliberate pauses of the timer, other run states

**What:** Let `Vm.wait_for_text` take `hang_after` (0 turns the watch off), and decide which QEMU run states other than `running` a wait should sit through.

**Why:** A real-mode program that masks IRQ0 on purpose for longer than `--hang-after` (10 s by default) is reported hung (exit 4), and the Python API cannot raise the limit. Any state other than `running` (paused, suspended, prelaunch) fails a wait at once; that is right for `paused` but may be wrong for a machine that is just starting.

**Context:** `_watch` in `waiting.py`. Noted by the adversarial review of PR #2; no case seen yet on a real guest.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Patterns read as letters

**What:** Leave out lines such as "ШШШШШШ" and "юююююю" that `text` reads off dotted and striped patterns (seen in Internet Explorer's status bar and in its "Открыть" dialog).

**Why:** They are noise in every answer to an agent, and a search for one such letter could match them.

**Context:** Seen on 2026-12-22 at 800x600 with `win98se@…` from the ready point `browser`: `681,562,112,12` and `375,107,280,8`. A run of one letter with the same step and no other letter in the line is hardly ever a word. `draft.py` already leaves such lines out of its suggestions; the place for the rule is `reading.py`.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Keys sent after QEMU went silent

**What:** When the journal's look at the screen times out, end the step instead of going on over the same connection.

**Why:** `_look` in `src/wintage/journal.py` swallows the QMP timeout (30 s). The next command is still sent, but its answer cannot be read: the key reaches the guest and the command reports an error, so whoever repeats it presses the key twice.

**Context:** Reproduced with a QMP server that never answers `screendump`: it got the `input-send-event`, and `press` raised "cannot read from timed out object". `QmpClient.unanswered` already knows about it. Found by the Codex review of the `recipes` branch.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Parameters that change the pattern around them

**What:** Escape spaces and `#` in a parameter's value when the pattern has `(?x)`, and `-` inside `[...]`; keep a digit apart from a `\1` before it.

**Why:** With `until_text = "(?x)^{title}$"` and the title "Order #42", a screen with only "Order" passes. A value that begins with a digit also changes a group number before it: `\1{id}` with "23" becomes `\123`, the letter S.

**Context:** `as_pattern` in `src/wintage/recipe.py` leaves them alone to keep drafts readable; `re.escape` in `_filled` only would do. Found by the Codex review of the `recipes` branch. Another rare one: a lookbehind with a literal `{x}`, `(?<=abc|{x})`, is refused when a draft is read back, because `_read_step` compiles it with the braces doubled.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A log of the guest's network

**What:** Write down what the guest asked for over HTTP and what came back: address, status code, time. Let tests and `ie-open` look at it.

**Why:** A recipe sees only the screen. An empty 404 answer, or a site's own error page, looks like a page with another title: `ie-open` waits for a minute and says TIMEOUT. So does the second of two error pages with the same title. A test could also check which requests an old browser sends.

**Context:** All traffic of the guest goes through QEMU's user network; its `filter-dump` object writes that to a pcap file, which has to be parsed. A small HTTP proxy on this computer would be another way, with a setting in the browser. Not tried yet. A page from the browser's cache makes no request. HTTPS is encrypted: see the next item. Reading the code from the guest's memory was considered and dropped: old answers stay there, and nothing says which one belongs to the page on the screen.

**Effort:** M
**Priority:** P3
**Depends on:** None

### HTTPS sites in Windows 98

**What:** Open HTTPS sites in the old browser through a go-between on this computer, which speaks modern TLS to the site and something the browser knows to the guest.

**Why:** Hardly any HTTPS site of today should open in Internet Explorer 5: its root certificates have run out, and it knows only old versions of SSL/TLS and old ciphers, which servers refuse. A certificate of our own alone would not be enough.

**Context:** Two ways. The simple one: the guest asks for plain `http://`, and the go-between fetches `https://` and rewrites the links. The full one: it answers with a certificate signed by our own root, which is installed in the guest (a recipe); this computer's OpenSSL may refuse protocols and ciphers that old. Nothing has been tried yet: first look at what Internet Explorer 5 says to a real HTTPS site. The root's private key must never go into git. Only if a project needs it: a site under test can be served over plain HTTP.

**Effort:** L
**Priority:** P4
**Depends on:** None

### `Vm.play` and the journal

**What:** Decide whether steps done from Python go into the journal of a named run; then make the code or the docs say so.

**Why:** `docs/architecture.md` promises a journal "whichever interface did it", but only the command line and the MCP server write one, so a draft leaves out what a script did.

**Context:** `Vm.play` in `src/wintage/vm.py`; `recording` in `src/wintage/journal.py`, whose docstring says that the machines of tests have no journal. Found by the Codex review of the `recipes` branch.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Memory of a draft

**What:** Keep the words of a screen by a hash of its picture, not by the picture itself.

**Why:** `draft` holds every distinct screen until it is done: about 1.4 MB each at 800x600, so over 1 GB for a run of a thousand screens.

**Context:** `read` in `draft()`, `src/wintage/draft.py`. Calculated, not measured. Found by the Codex review of the `recipes` branch.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A text-mode failure may be missing from the picture

**What:** In a text mode, take the picture of a failure so that it shows the text that was read.

**Why:** The picture is taken a moment before the text. An error that appears in between is in the answer and in the journal, but the PNG shows the screen before it.

**Context:** `_Run.look` in `src/wintage/waiting.py`. In graphics modes the text is read off the picture itself, so they always agree. Found by the last Codex review of the `recipes` branch, which reproduced it with a stub.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Journals with pictures removed by hand

**What:** Let `draft` go on without a picture that is missing or damaged, and never use a number again.

**Why:** A removed `journal/00012.png` ends the whole draft with an error. If it had the highest number, the next picture takes its name, and the older entry points to a wrong screen.

**Context:** `words` in `draft()`, `src/wintage/draft.py`; `_write` in `src/wintage/journal.py`. Nothing in wintage removes single pictures. Found by the last Codex review of the `recipes` branch, by reading.

**Effort:** S
**Priority:** P4
**Depends on:** None

### `Vm.play` looks for recipes in the default workspace

**What:** Give the `Vm` of `targets.running` the recipes of its own workspace.

**Why:** With another workspace, `vm.play("name")` plays the recipe of the same name from the default one, or finds none.

**Context:** By reading: `Vm.__init__` in `src/wintage/vm.py` sets `recipes` from `default_root()`; only the pytest plugin sets it again. The command line and the MCP server do not go this way. Found by the second Codex review of the `recipes` branch.

**Effort:** S
**Priority:** P3
**Depends on:** None

## Web

### Retro web proxy

**What:** An HTTP proxy for old browsers: maps public host names to local test servers, injects a `window.onerror` reporter into pages (script errors come back as text), logs requests and cookies, and fetches HTTPS-only sites for browsers that speak only HTTP.

**Why:** In IE 5, starcraft.7x.ru showed "Error on page" with no way to read the error (seen through oldweb.today on 2026-12-21). Testing the dev stack needs its host names inside the guest.

**Context:** The guest reaches the host at 10.0.2.2 (QEMU user networking); set the proxy in IE's settings once in the base machine. The reporter must itself run in IE 4/5 and Netscape 4 (no `getElementById`, no `XMLHttpRequest`: report through an image request). starcraft7x is the first consumer: its home page and forum check page.

**Effort:** M
**Priority:** P2
**Depends on:** None (Windows 98 SE is installed)

## Backends

### VMware backend

**What:** The same commands for VMware machines: screen and keys through VNC, text through the LPT file.

**Why:** The owner's MS-DOS VM lives in VMware (outside this repository).

**Context:** The vnc-controller already speaks to VMware's VNC; port its client or call `vmrun`. Keep one `Vm` interface (`vm.py`) with a backend behind it.

**Effort:** L
**Priority:** P3
**Depends on:** None

## Quality gates

### Rare cases the leak check does not cover

**What:** Close three gaps in `tools/quality/check_leaks.py` and fix one weak test:
1. `commits_and_tags` checks the end of each object but not that the whole answer of `git cat-file --batch` was read, so an understated size of the last object leaves the rest of it unread. Require `start == len(answer)` after the loop.
2. `read_push` takes any line with an all-zero local object name for a deletion and skips its ref names. Accept it as one only when the first field is `(delete)`.
3. `key_shaped` drops the word `OEM` from both key shapes before it looks for a placeholder, so five groups made of one repeated letter and `OEM` do not count as a key. Drop it for the OEM shape only.
4. In `test_key_is_found_whatever_is_around_it` the row with a placeholder in front of the key also passes on the old code: pad it with the first letter of `FAKE_KEY`, not with `X`.

**Why:** The check guards a public repository, so it should fail closed in these cases too.

**Context:** Found by the last review round of PR #1; the owner decided on 2026-12-22 to ship with them written down. The first two need git itself to answer wrongly, the third needs a key of one letter plus `OEM`. A key in `[secrets]` of `local.toml` is searched for separately, so the third gap does not hide it.

**Effort:** S
**Priority:** P3
**Depends on:** None

## Completed

### The first click of a run is slow

**What:** Keep the address of the pointer's place (`pointer.json`) in a ready point and give it to the runs that start from it.

**Why:** Each run looked for it anew, about 5 s, and every test starts a run.

**Completed:** 2026-12-24 (`_hand_on` in `throwaway.py`). A point has it if the run was clicked in before `ready`; the recipe `true-color` ends with a click.

### True Color on `win98se`

**What:** Make the ready points of `win98se` anew in "True Color (24 бита)" at 800x600.

**Why:** In 16 bits each colour is rounded: white was `f8f8f8` in a screenshot, up to 15 off per channel. A test that compares the colours of a page with its CSS had to allow for that.

**Completed:** 2026-12-24 (recipe `true-color`). The mode works in QEMU: 12 of 12 colours of a page in Internet Explorer came out exact, in 16 bits none did. The base disk was not changed and still starts in 16 bits. Speed, on two runs in turns: a small block drawn 200 times took 14.4 to 15.4 s against 14.3 to 14.7 s; a block of nearly the whole window 9.3 and 12.1 s against 8.5 and 9.8 s, too few and too far apart for a number.

### Dark icons next to the Start button

**What:** Find out why the Quick Launch icons are too dark in the ready points, and make the points without it.

**Why:** It looked like a palette of 256 colours and made one doubt the colours of everything else.

**Completed:** 2026-12-24, by True Color: after a cold start the icons are dark in 16 bits and right in 24. Each pixel in 16 bits was the right colour AND the grey of the taskbar. Whether the driver, QEMU's Cirrus or Windows does it in 16 bits is not known.

### Keys that Windows loses

**What:** Find out why Windows 98 now and then does nothing on Ctrl+Esc or Alt+Shift, or drops typed letters, and send the keys so that it does not.

**Why:** A step or a recipe then waited in vain; the answer was only "nothing changed" or a timeout.

**Completed:** 2026-12-23 (`uptake.py`). Three things looked alike. (1) Most were late, not lost: the Start menu came up to 7 s after the press, and a second press closed it. (2) Windows looks whether ctrl is down when the program takes the other key, so a combination released before that did nothing. The keys now go down one by one and stay until each was taken. The time of the last event alone does not tell that: the timer of a blinking cursor moves it too, so it counts only once the guest has read the keyboard and had 2 ticks of its clock. On cold machines that got 5 ms of every 95, the old rule lost 6 Ctrl+Esc or Win+R of 32, the new one none of 40; Win+R right after a ready point on nine machines at once: none of 27 lost. (3) QEMU keeps 16 bytes of keys and drops the rest without a word, whole letters next to each other: with the guest's CPU starved a line in Notepad lost letters, and none once each letter waits for the last to be read.

### Typing Russian text

**What:** `type` for Cyrillic characters (the guest's Russian layout and its switch key), and `key alt-ф`.

**Why:** Russian software and sites need Russian input.

**Completed:** 2026-12-23 (`layouts.py`, `typist.py`). The layout is read from the memory of Windows and changed where a letter needs it, so Latin text comes out right in a window with the Russian layout too. Not in the graphical part of the Windows setup: it has only the Russian layout and nothing to read it from.

### Wait for a window or a highlighted line

**What:** `wait --window "regex"` (the title of the active window) and `wait --highlighted "regex"`, in `act` and in recipes too.

**Why:** A recipe that walks a menu with the arrow keys, or waits for a dialog, waited for a text anywhere on the screen; the same text may stand in a window behind.

**Completed:** 2026-12-23 (`waiting.py`). They go together with a text, and then all must hold at once; a timeout tells which window is active and what is highlighted instead.

### Which window is active, which control has the focus

**What:** Tell the active window, and read only its text (`text --active`, `find --active`).

**Why:** Text comes from all windows together, so "OK" of a window behind may be found first.

**Completed:** 2026-12-23 (`win9x.py`, `wintage front`), read from the memory of Windows instead of guessed by the colour of the title bar. A click takes the text in the active window when there are several.

### Highlighted line in `wintage text`

**What:** Tell the highlighted line of menus and lists.

**Why:** In the Windows 98 setup menus the text alone does not say which option is selected.

**Completed:** 2026-12-23 (`highlight.py`), in text and graphics modes, as a line of its own in `wintage front` and in the MCP answers, so that `text` stays as it is on the screen. Waiting for it is a task of its own.

### `ie-open` takes a longer old title for the new one

**What:** `ie-open` matches the title from its beginning.

**Why:** With "My Home - Microsoft Internet Explorer" on the screen, opening a page titled "Home" succeeded at once, before the page had come.

**Completed:** 2026-12-23 (`(?m)^` before the title). The title bar's line begins with the title on a real screen, full size and as a small window.

### Absolute mouse in Windows 98

**What:** Click at a pixel, or on a text of the screen, in Windows 98 (case C1 of the QA report).

**Why:** Relative PS/2 moves drift with mouse acceleration, so a click missed its target.

**Completed:** 2026-12-22 (`pointer.py`, `clicking.py`), with no driver in the guest: the pointer's place is read from the memory of Windows and corrected.

### Recipes and the journal

**What:** Steps with a machine written down once and played by the command line, tests and AI agents; a draft of them out of what was done by hand (cases E1, E2 of the QA report).

**Why:** Every key and wait of the first install lived only in a transcript and in prose.

**Completed:** 2026-12-22 (`recipe.py`, `playing.py`, `journal.py`, `draft.py`, `recipes/win98se/`), without conditions, loops and secrets.

### wintage MCP server

**What:** `wintage mcp` (stdio): tools for AI agents, each with a machine name; the main one, `act`, types, presses, waits and returns the screen.

**Why:** The vnc-controller sees only 127.0.0.1:5900 (one machine at a time), and a step took three or four calls.

**Completed:** 2026-12-22 (`mcp_server.py`, `mcp_tools.py`, `acting.py`), with the protocol written directly, no package. `click` came later, see above.

### OCR for graphics screens

**What:** Text out of the screen when the machine is in a graphics mode (Windows desktop).

**Why:** `wait` read words only in text modes: it could not wait for "Далее" or a window title.

**Completed:** 2026-12-22, by exact comparison with the bitmap fonts from the machine's own disk instead of OCR (`reading.py`, `wintage fonts`, `wintage find`, `text` and `wait` in any mode).

### Throwaway runs

**What:** Start a machine from its base on a temporary qcow2 overlay plus a saved memory state, and throw both away afterwards.

**Why:** Tests must never change a base machine, and booting Windows 98 for every test is slow.

**Context:** `qemu-img create -b base.qcow2 -F qcow2 overlay.qcow2`; memory state through QMP `migrate` to `exec:cat > state` and `-incoming`. `savevm` stores states inside the disk, which an overlay cannot share. Add a pytest fixture (`wintage.pytest_plugin`) so consumer projects get a ready machine in one line.

**Effort:** M
**Priority:** P1
**Depends on:** None (testable on `bios-only`)

**Completed:** 2026-12-22 (`throwaway.py`, `name@run`, `wintage ready`, the `wintage_run` fixture)

### First push to GitHub

**What:** Create the GitHub repository, push, and watch the first CI run.

**Why:** CI is configured (`.github/workflows/quality.yml`) but has never run.

**Context:** Needs the owner's go-ahead (name, private or public). The integration job installs `qemu-system-x86` on ubuntu-latest; check that SeaBIOS shows the same boot menu there.

**Effort:** S
**Priority:** P1
**Depends on:** the owner's decision

**Completed:** 2026-12-21. Public repository `mikhailsal/wintage`; the `quality` job ran green on PR #1 and PR #2, the integration tests included (SeaBIOS shows the same boot menu on ubuntu-latest).

### Install Windows 98 SE on the `win98se` machine

**What:** The first install from the owner's Russian OEM CD, by hand, then a saved state `installed`.

**Completed:** 2026-12-21. Steps, detours and fixes in `docs/win98se-install.md`: the PCI bus driver by hand, `-apic` against the reboot hang, network files repaired after the CD vanished mid-enumeration, English as the default input language, no start-up sounds, no welcome window, 800x600 at 16 bits, computer name `WIN98SE`, network checked (DHCP 10.0.2.15, ping 10.0.2.2). State `installed` lives in `var/win98se/disk.qcow2`; a copy of the disk is `var/win98se/disk.installed-2026-12-21.qcow2`.
