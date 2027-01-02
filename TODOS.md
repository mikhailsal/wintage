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

### A greeting of another computer is told now and then as no answer

**What:** In `farvm.Line.ask`, read what has come from there also when the pipe to it is broken already.

**Why:** A computer with no such wintage that prints something and ends at once is told in two ways, by chance: "no parcel of wintage, but b'Welcome...'" or "gave no answer". The first says what is wrong. And `test_a_computer_with_no_such_wintage_is_told` fails for it: 2 runs of 40 on a busy computer, and once in the hook before a push.

**Context:** Seen on 2027-01-01. The write raises `BrokenPipeError` if the other end is gone before it, and then `receive` is never called, though the greeting waits in the other pipe.

**Effort:** S
**Priority:** P3

### A test of a cut-off answer fails now and then

**What:** In `test_an_answer_that_was_cut_off_is_not_taken_for_an_empty_drive` make the first CD older (`os.utime`) before the second is made.

**Why:** It fails 6 runs of 40, and a push is refused for it.

**Context:** Seen on 2027-01-01 with `blockdev-change-medium`. `last_cd` takes the newest CD by its time; the test makes two within one tick of the clock of the files, so both have the same time and either may be taken. With the first one made older it passed 40 of 40. Only the test is at fault: two real `put` are never so close.

**Effort:** S
**Priority:** P3

### `ctrl-esc` takes 11 s on Windows 95

**What:** Find out why `Uptake` does not see that Windows 95 has taken Ctrl+Esc, and let it see that.

**Why:** The Start menu opens at once, but the keys are held for the full 10 s that a guest gets to take them, each time. To click "Пуск" is quicker meanwhile.

**Context:** Measured 2027-01-01 at an idle desktop, 11.4 s in each of 10 tries; `esc` takes 0.8 s. On Windows 98 the same key is seen taken. Most likely the window that the key goes to there is another one (`find_inbox` in `src/wintage/uptake.py`).

**Effort:** S
**Priority:** P3

## Machines

### More machines

**What:** MS-DOS 6.22, Windows 3.11, Windows 2000/XP with IE 6, an old Linux; each with an install doc.

**Why:** Retro sites and vintage software target more than Windows 98.

**Context:** Add a TOML each. Windows 2000/XP can use `pointer = "usb-tablet"` (absolute mouse with built-in drivers).

**Effort:** M per machine
**Priority:** P3
**Depends on:** the owner's media

## Control

### A DOS window that comes back from the full screen spoils the picture in True Color

**What:** Find a way for a DOS session on `win98se` to go to the full screen and back with 24 bits a pixel.

**Why:** After `alt-ret` twice the next scroll of that window covers the desktop with slanted stripes, and `text` reads nonsense. It stays so. The ready points are in 24 bits, and the advice for a DOS window in TrueType letters is `alt-ret`.

**Context:** Seen on 2026-12-25 each time, on the machine installed by hand and on the one from `wintage build`, with small and large letters. A window that was never on the full screen scrolls well. Stripes at this slope mean that the scroll copies lines of another length than the screen has: either the driver of Windows (Cirrus 5446) does not set the length again, or QEMU loses it. Compare the registers of the copy engine (GR24 to GR27) before and after, and try 16 bits. Until then: leave the session on the full screen, or close it there.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Drags and other pointers in a text mode

**What:** Drag with the mouse in DOS programs, and find the pointer of programs that draw their own.

**Why:** `click` works in a text mode, a drag is refused there. A program that draws an arrow out of changed letters, or shows the pointer in fixed colours, is told as one without a mouse.

**Context:** `CellPointer` in `src/wintage/cells.py` believes the two cells whose colours changed in the same bits. With a button down a program marks cells the same way (EDIT marks text), so another way is needed to tell the pointer from the marks: counting the units (exact in EDIT, 8 a column and 16 a row, no acceleration in moves of up to 8 units) with a look at the end only. The highlighted line in a text mode may also be split by the cell of the pointer.

**Effort:** M
**Priority:** P4
**Depends on:** None

### A double click in a DOS program is missed now and then

**What:** Find out why, and make it sure. `test_the_mouse_clicks_in_a_dos_program` fails of it and prints the screen.

**Why:** An agent sees only that nothing has opened, and a test fails for no reason of its own.

**Context:** 2026-12-26: the test failed 3 times of 34, each time beside the tests of recipes and never alone. EDIT takes the first click on ".." (the name becomes "..\*.*"), the second does not open the folder. In the one failure that was timed the four events went out evenly (0.29 s in all, QEMU answered each within 5 ms) and the computer was about 40-50% idle: no sign of a pause of the computer. Not seen again in 14 runs that also recorded the guest's screen and clock, in 48 runs of the same steps by a script, nor in 563 double clicks in a dialog that stayed open or was opened anew, with buttons held 0.03-0.1 s and 0.03-0.2 s between them. Next: record the guest without slowing it down, and look at what the mouse driver of the DOS window gives the program.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Rare cases of the pointer that are left

**What:** Close them if one is ever seen in a real guest: all were found by reading and by a simulation.

**Why:** Each is a click beside its place, or a message that is not quite right.

**Context:** In a turn the place that leads is proven by one move only, not by three as in a click: what the guest and the copy that leads are late counts together, and beyond 0.5 s in all (beyond 0.1 s of the guest alone right after an `aim@` or a move that was sent again) a click may go beside and be told as done: 2 of 9,600 simulated turns with copies up to 2 s late and a guest up to 0.3 s (0 of 19,200 with no more than was ever measured, 0.4 s and 0.05 s). A turn gives up, and presses nothing, if a dead copy stands in a corner of the screen and the guest takes 0.5 s for a move. If the copy that leads stops after another window came up, in the same turn or now and then in the one before, the turn is broken off and presses nothing, and the message blames a game. An unreadable letter elsewhere on the screen can make `uncover` move the pointer over the very text that is to be clicked, and another text with the same words is clicked then. Left as they are: a `pointer.json` that fits a loaded state by chance (`Vm.load` only), limits of time that are overrun by 0.3-4 s, and a turn whose last `stop` QEMU refuses.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A window dragged in a turn ends a pixel short now and then

**What:** Find out why, and make it sure. `test_the_mouse_plays_its_part_of_a_turn` fails of it: the window's y is 206, not 205.

**Why:** The answer says the drag is done, and a program that counts pixels gets another place. And a test fails for no reason of its own.

**Context:** 2027-01-02: 2 times of 59 on a branch that changes only how text is read, never in 57 runs of main before it: too
few to tell the two apart. Nothing in `turns.py`, `leading.py` or `holding.py` differed. The window went 199 pixels up instead
of 200, with x right. The pointer itself was at its goal before the button went up (`check_there`). So look first at where
Windows took the start: a press whose place was noted one pixel off, just after the last slow move, would do it.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Turns that end between two pictures of a game

**What:** Let `turn` end when the program has finished drawing, or say that the picture may be half drawn.

**Why:** A game that draws right into its window at 10 pictures a second is often stopped half-way: the picture shows
the old view above and the new one below, and an agent takes it for a bug of the game.

**Context:** Seen on 2026-12-27 while an agent wrote and played a game like Wolfenstein 3D. The guest does not tell when it
has drawn. One way: after the turn let it run on by some 10 ms at a time until two looks are the same, for one frame at
most; with a game that draws all the time that never comes. The beam of the VGA (port 0x3DA) helps only games that wait for it.

**Effort:** M
**Priority:** P3
**Depends on:** None

### The wheel, and a button kept down, from turn to turn

**What:** A move for the wheel in `turn`, and a button that stays down when the machine stops, until a later turn.

**Why:** Some games choose a weapon or a distance with the wheel. And an agent that drags something may want to look at the
picture half-way before it says where to drop it.

**Context:** `moves.py`, `turns.py`. Between turns nothing is pressed, and that is what makes a failure harmless: a button that
stays down needs somebody who lets it go when the agent never comes back. The wheel is `wheel_events` in `keys.py`.

**Effort:** M
**Priority:** P4
**Depends on:** None

### Texts under the pointer in `find` and `wait`

**What:** Read a text though the pointer covers a letter of it.

**Why:** `click` moves the pointer aside (`covering.py`), but `find` and `wait` only look and must not move it. A text that is
there is then not found; a timeout of `wait` names the line.

**Context:** Windows 98 keeps the pixels under its pointer in the memory of the display driver to put them back. With them the
picture would be whole, for every reader. Their place is not known yet; the pointer's place is (`pointer.py`).

**Effort:** M
**Priority:** P3
**Depends on:** None

### The same turns give the same game

**What:** A mode in which the same moves from the same ready point end in the same picture, dot by dot.

**Why:** A test of a game could compare pictures, and a bug found by an agent could be played again exactly.

**Context:** The time of a turn is measured here, to some milliseconds, so two plays differ a little. QEMU's `-icount`
ties the guest's clock to the instructions it ran; it is slower, and it was never tried with Windows 98 here.

**Effort:** M
**Priority:** P4
**Depends on:** None

### The number of lines in a DOS window with 43 or 50 of them

**What:** Tell the right number of lines of a text mode under Windows 98.

**Why:** After `mode con lines=50` in a full-screen DOS window `text` shows the first 25 lines nearly always, and all 50 now and then. A click may land one line off or be refused, because the number changed between two looks.

**Context:** Measured on 2026-12-24: 286 reads of the BIOS data area at 0x400 said 25 lines and 14 said 50. Windows gives each virtual machine its own copy of that page and exchanges them as it switches, so the read sees the copy of whichever machine runs just then. The columns may be told wrongly the same way. Ways out: the character height in the CRT controller (register 9, needs a write to port 0x3D4 while the machine is stopped), or the copy of the DOS machine found in the memory of Windows. In plain DOS the number is right.

**Effort:** S
**Priority:** P4
**Depends on:** None

### `alt-ф` opens no menu in EDIT

**What:** Find out why `key alt-ф` does nothing in the Russian EDIT.COM in a full-screen DOS window.

**Why:** Found on 2026-12-24 while the mouse was tried there. `key alt`, then arrows and Enter work, and so does the mouse.

**Context:** Not looked into: the program may want the letter after `alt` has been released, or the layout may be back to Latin too early.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Click a text in a field

**What:** `click "a text"` where the pointer is no arrow: in a field of a dialog, in a box of Paint.

**Why:** It is refused ("is not on the screen") though the text is there and `find` has just told its place. `click --at` with that place works.

**Context:** `_spot` in `src/wintage/clicking.py` puts the pointer on the lowest row of the text, for an arrow hangs down from there. The pointer for text lies around its place and hides a letter of the line, so the line looks changed and is read again with a "�". Seen on 2027-01-01 in "Запуск программы" and in Paint of Windows 98.

**Effort:** S
**Priority:** P3
**Depends on:** None

### A click on "OK" that was refused once

**What:** Find out why a first `click "^OK$"` ended with "is not on the screen" though the button was there, and read before.

**Why:** A click that is refused now and then stops a recipe or a test, and nobody can tell it from a real fault.

**Context:** Seen once, on 2027-01-01 in Windows 98 in 24 bits with Notepad, Calculator and the properties of the screen open. It was the first click of that run after a refused one on a text that was there twice; the pointer, not used before in the run, stood over the button (its tip at 256,460, the lowest row of the text's cell 249,448,15,13). Not seen again in 5 tries with that reader and 4 with the one before it, also after a minute with no input. On a picture of that screen with the pointer painted at 1520 places around the button both readers read the same, and "OK" cannot be read at 684 of them. Not known: whether the click looked before the pointer was moved aside, or the button was being drawn. Next time keep the picture that the click was refused on.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Labels that are not told of

**What:** Tell of a click on a mere label in more cases: a checkbox or a radio button with no title of its own and its words beside it, the second line of a label under a button, a button that is no window of the class `Button` (Visual Basic, Delphi, a picture that a program draws itself), a label in a font that is not read.

**Why:** Such a click does nothing and says nothing, and one looks for the fault in the click. `labels.py` tells only of small push buttons with a picture, where it is sure.

**Context:** `_button_of` in `src/wintage/labels.py` holds the rule. Each new case needs a look at many real dialogs: a false alarm sends an agent to a button it did not mean. Delphi's button is `TBitBtn`, Visual Basic's `ThunderCommandButton`; a `TSpeedButton` is no window at all. None of them was tried.

**Effort:** S
**Priority:** P4

### Click on a picture

**What:** `click --image button.png` (also in recipes, `act` and tests): the place where a template is on the screen.

**Why:** Buttons without text (toolbars, games) can only be clicked by their pixel, which moves with the window.

**Context:** `wait --image` finds templates already (`image.py`); `Click` in `src/wintage/clicking.py` needs a third way to say what is meant, and the journal and the draft must keep the file. Until then: look at the screen, `click --at`.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Letters that a program draws itself

**What:** Teach wintage a program's own font from a place on the screen and the text that stands there, as `wintage fonts NAME --learn X,Y,W,H "Play Custom"` could do, and read with it from then on.

**Why:** The menus of games are written in letters of their own. They can be neither clicked nor waited for by text, so an agent clicks by pixels and has no wait that tells it when the next screen is there.

**Context:** `--look` tries the TrueType fonts of the machine and rightly finds nothing (tried on the briefing of a game: "none of 92 faces reads anything there"). What is there already: `place_of` in `src/wintage/textplace.py` cuts the shapes out of a place, and `Font` and `Glyph` in `src/wintage/fonts.py` hold letters from anywhere, as columns of pixels. The reader takes them like any others. What would be needed:
- to cut the place into letters and give each its character. The shapes of one line from left to right do that where no two letters touch; "i", "j", ":", "%" and "Й" are of several shapes. If the count does not match the text, refuse, as `--look` does when in doubt. The same letter in two places must give the same picture: that is a check of the text and of the cut;
- letters of several colours. In the briefing and the menu looked at, each letter has five shades of green on black, the lightest in the middle of a stroke and a dark shadow; the reader looks for letters of one colour (`src/wintage/colours.py`). Small texts in the same game, such as the lines of its panel, have mostly one light colour and a shadow. Either one shade is taken as the letter (the lightest holds only a part of it, and may fall into pieces), or the reader learns to compare several colours at once;
- the cell: its width with the gap to the next letter, the width of a space, the height and the baseline. The widths come from neighbours in the text, the space from a text of two words;
- letters that were never shown stay "�", so a font must grow: a second place adds to it and must not contradict it;
- files of their own beside `faces/` in `var/<name>/`, never in git: they are drawn by the game. A consumer would have to teach them anew on each computer, or keep them itself.

Not known: whether a button that lights up or is pressed changes only the colours or the pictures too; whether the same letters stand on a ground with a pattern or are blended into it; whether the shades are the same on each screen and in each video mode; whether a letter is drawn the same at each place; how much time one more font in several colours takes at every reading. The smoothed letters of Windows 98 need a reader of several colours too. Look at pictures of several games before the form is chosen. "Click on a picture" above is the cheaper way for a few buttons, and `wait --image` waits for one today.

**Effort:** L
**Priority:** P3
**Depends on:** None

### Put the pointer in its place by writing to memory

**What:** A second way to move the pointer, for special cases: write the place into the guest's memory instead of moving the mouse there. Moving stays the usual way.

**Why:** It takes up to 0.06 s instead of 0.5-2.2 s, and does not depend on how the guest speeds the mouse up.

**Context:** Tried by hand on 2026-12-23 in Windows 98 on throwaway runs. QMP cannot write memory, QEMU's gdbstub can: HMP `gdbserver unix:<path>,server=on,wait=off`, then `Qqemu.PhyMemMode:1`, `M<address>,4:<x and y, 16 bits each>`, `D`; skip the stop notices (`T..`) among the replies. One unit of a real move after it redraws the arrow; a click works without it too. 10 of 14 right clicks opened the menu exactly at the place; in the other 4 the memory held the right place, but the menu's corner could not be measured (probably desktop icons redrawn at the same time). Only one of the addresses `Pointer` finds steers the pointer (the first one in these runs). The others are copies or belong to something else after a while: after a write to all of them, clicks opened no menus. So write only to an address that was shown to steer, and move the mouse when in doubt. Programs that read the mouse's moves themselves will not see such a jump.

**Effort:** M
**Priority:** P4
**Depends on:** None

### Caps Lock and the layout left on in DOS

**What:** Look at Caps Lock before typing; in DOS, find out which layout is on.

**Why:** With Caps Lock on, all letters come out in the wrong case. In DOS typing begins as if the Latin layout were on; when keys pressed by hand left the Russian one on, Latin text comes out in Russian letters.

**Context:** `src/wintage/typist.py`. The BIOS keeps Caps Lock in bit 6 of 0x417. Tried in Windows 98 on 2026-12-24: on the desktop the bit is always right. With a DOS window in front, each virtual machine has its own copy, and what is read is that of the one running just then: with Caps Lock on, 9 reads of 150 told so in the window and all 150 on the full screen, where 138 still told so after it was off. So a false "on" is possible while a DOS window is open, and pressing the key then would turn it on. Windows' own state of the keys, in the memory of the thread that has the focus, would be better; its place is not known. In DOS a Latin text could begin with the combination of the Latin layout, but then every text would have an extra one, and programs may see it. Not seen in practice.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Fonts that a program has installed in a run

**What:** Take the TrueType fonts from the disk of a stopped run, as `wintage fonts NAME` does from the machine's own.

**Why:** A program or game may install its font into `C:\WINDOWS\FONTS` of the run; for `--add` somebody must find the file first.

**Context:** `fetch_fonts` in `src/wintage/fontfiles.py` reads a disk with `qemu-img convert` and mtools; a run's disk is a layer over others, which `qemu-img` follows by itself. Only the fonts that the machine has not yet would be copied, into the same `var/<name>/faces/`. A file of a game's CD can be added with `--add` today.

**Effort:** S
**Priority:** P3
**Depends on:** None

### `--look` at underlined text and at letters that touch

**What:** Let `wintage fonts NAME --look` find the face of a text whose letters touch each other (small bold slanted faces) or are underlined (links).

**Why:** It refuses such a place, and somebody must know the face for `--face`. Of 1,000 made-up texts of one to four words in all fonts of Windows 98 it found nothing for 16 that have five letters or more, and kept no wrong face.

**Context:** The first round in `src/wintage/facelook.py` compares whole shapes of touching pixels with single letters, so letters that touch match none. Capitals of Comic Sans and Impact are higher than `CAPITAL` allows, so their size is not tried. The line under a text counts as its ink, of which the face must explain 95 of 100 pixels (`SURE`); `place_of` in `src/wintage/textplace.py` could take it off.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Bold and slanted letters that Windows makes itself

**What:** Draw the bold or slanted letters of a TrueType font that has no file for them, as Windows does (Tahoma slanted, a game's only font in bold, perhaps the heading of Windows 95's welcome window).

**Why:** Such text is not read, and `--look` refuses it.

**Context:** For bitmap fonts the bold face is imitated already (`Font.emboldened`). How Windows 95 and 98 do it for outlines must be measured on pictures of the guests, as the rest of `src/wintage/truetype.py` was.

**Effort:** M
**Priority:** P4
**Depends on:** None

### A letter and a dot of the next one read as another letter

**What:** In tiny TrueType sizes two letters that touch may be read with one dot counted for both: "лЩ" in Courier New Italic 9 comes as "љЩ", "сФ" in Arial 9 as "єФ".

**Why:** It is a wrong letter, not a "�". Seen twice in 220,000 letters that the guests drew, in no face that is looked for by default.

**Context:** `words.py` lets a letter reach into the cell of its neighbour, and does not ask whether both claim the same dot. Where they do, a pair that shares none should win. Mind the time: the question must be asked only where two letters overlap.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Text of the CRT terminal window is not read

**What:** Find out with which font the terminal program CRT draws its window, and read it.

**Why:** An agent that worked in it had to look at pictures only.

**Context:** Seen when programs from an old collection were tried on Windows 98. Its menus and dialogs are read. The font was not found out: it may be a bitmap font of its own that the setup puts into `C:\WINDOWS\FONTS`, where a base machine's `wintage fonts` does not see it, for the program is installed only in a run. If it is a TrueType one, `wintage fonts NAME@run --look` finds it, or `--add` and then `--look`.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Letters found in TrueType text

**What:** Leave out the last lines that are no text on a page drawn with TrueType fonts.

**Why:** They stand among the real lines and cost an agent time.

**Context:** `without_scraps` in `src/wintage/found.py` drops lines with few letters in a row between the holes. On a screenshot of one home page 59 lines are left of 159, 8 of them with holes; a stricter rule began to drop real lines with a letter under the mouse pointer. To drop a piece of four letters with ink beside it was tried on 2027-01-01 and taken back: a label partly under the pointer looks the same, and without it the click goes to the same label in another window.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Rare misses when reading text off a graphics screen

**What:** Known gaps: stale text is read when Windows itself runs at 640x400; a scoped `(?i:...)` does not count lookalikes of the other case (`(?i)` at the start does); a pattern that spans lines of several fonts takes the lookalikes of every font on the screen, even of a line it does not touch, and a match over several fonts can hide a shorter one inside it (`EX[^l]T\nOK|OK`); two fonts that explain the same pixels are joined, so their lookalikes chain (one says A or C, the other A or B: B then matches C); a word whose last dot lines up with "..." can be taken for a dotted frame (seen with the tests' font, and with MS Serif 13 for a word that ends in "k"; MS Sans Serif and System are fine); in the largest MS Sans Serif (37 pixels) an "l" that begins a text after "I " is taken for the wider "I", and the "I " before it is not found ("I like").

**Why:** Each can make `find` or `wait` miss a text, or a `wait` see one that is not there.

**Context:** Found by the reviews of PR #4; the owner decided on 2026-12-22 to ship with them. Lookalikes: `ScreenText.contains`, `Reader._twins_in` and `_without_shadows`; the real fix is to keep, for every letter read, what its own picture may be, and to match against that. The machine's real fonts have hardly any chains outside tiny sizes. 640x400 is also a true size of an 80x25 text mode with 8-dot letters (`VideoState.draws`), and QMP does not say which mode is on; comparing blank cells of the text buffer with the picture would. Also noted there: `_best` keeps a copy of the rest of the line at every letter (26 MB for 1200 letters in a row, more than fit on a screen), and `fonts.py` reads 16 of the 32 bits of the NE header's offset.

**Effort:** S
**Priority:** P3
**Depends on:** None

### What follows a covered letter in a slanted font

**What:** Go on reading a word of a slanted font after a letter that the mouse pointer covers.

**Why:** The rest of that word is lost up to the next space; in an upright font only the covered letter is.

**Context:** A word is begun where a stroke has nothing to its left (`Starts.on` in `src/wintage/glyphtree.py`), and its first column must be the letter's alone. In a slanted font the neighbour draws into that column. It matters only where a slanted face was added with `--look` or `--face`: none is read by default.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A first word "I" in a slanted font

**What:** Read the "I" before a text in a slanted font ("I agree").

**Why:** `strokes.py` finds it by the pixels of its cell alone, and a slanted one has some outside, so such a font is left out there: the text comes without its "I".

**Context:** `_is_stroke` and `_is_drawn` would have to look at `Glyph.before` and `after` too, and the space after it holds ink of the "I" and of the next letter. It matters only where a slanted face was added with `--look` or `--face`: none is read by default.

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

### Patterns read as letters

**What:** Leave out lines such as "ШШШШШШ" and "юююююю" that `text` reads off dotted and striped patterns (seen in Internet Explorer's status bar and in its "Открыть" dialog).

**Why:** They are noise in every answer to an agent, and a search for one such letter could match them.

**Context:** Seen on 2026-12-22 at 800x600 with `win98se@…` from the ready point `browser`: `681,562,112,12` and `375,107,280,8`. Not there on 2026-12-24 in the same two places, with the ready points at 24 bits a pixel: probably the dots by which Windows mixes colours it does not have. So first see it again, in 16 bits or 256 colours. "aaaaaaaa", "www" and "шшшшшш" typed by a person are read rightly and must stay. `draft.py` already leaves such lines out of its suggestions; the place for the rule is `reading.py`.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A place inside a lookbehind

**What:** Take a literal `{x}` in a lookbehind when a draft is read back.

**Why:** `(?<=abc|{x})` is refused as a pattern of changing width, because the check of a recipe compiles it with the braces doubled.

**Context:** `_read_step` in `src/wintage/recipe.py`. Found by the Codex review of the `recipes` branch; nobody has written such a pattern yet.

**Effort:** S
**Priority:** P4
**Depends on:** None

### `ie-open` knows a failure by its title only

**What:** Let `ie-open` fail at once when the page came with an error status, whatever its title is.

**Why:** A recipe sees only the screen. An empty 404 answer, or a site's own error page, looks like a page with another title: `ie-open` waits for a minute and says TIMEOUT. So does the second of two error pages with the same title.

**Context:** `WebProxy` knows the status of each request, and a test can look it up (`requests`). A recipe has no way to it: either the proxy puts the status into the title of the page (an option, since that changes the page under test), or a helper in Python plays `ie-open` and watches the log.

**Effort:** S
**Priority:** P4
**Depends on:** None

### The proxy with Internet Explorer 3

**What:** Recipes `ie-proxy` and `ie-loaded` for the `win95` machine, and the text of web pages from Internet Explorer 3.

**Why:** Without them an agent sees a page of Windows 95 only as a picture: `click "Log in"` and `wait "Welcome"` do not work there.

**Context:** Not tried yet. The settings of the proxy are in "Вид", "Параметры", or in the registry under `Internet Settings`. The script that `pagefix.py` puts into a page reads it through the DOM of Internet Explorer 4 and later (`document.all`), which version 3 does not have. The proxy could tell the text out of the HTML instead, but not where it stands on the screen. First see which requests, headers and script errors come from version 3 at all.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Addresses with `https://` in Windows 98

**What:** Let the old browser open an address that begins with `https://`.

**Why:** Through `wintage proxy` HTTPS sites open as `http://`, with the links in their pages changed. An address that a script puts together, or one typed as `https://`, is still refused. Hardly any HTTPS site of today should open in Internet Explorer 5 by itself: its root certificates have run out, and it knows only old versions of SSL/TLS and old ciphers.

**Context:** The proxy would answer `CONNECT` with a certificate signed by our own root, which is installed in the guest (a recipe); this computer's OpenSSL may refuse protocols and ciphers that old. Not tried. The root's private key must never go into git. Only if a project needs it.

**Effort:** L
**Priority:** P4
**Depends on:** None

### A button drawn pressed passes for what the click did

**What:** Tell a program's drawing of the press itself (a button goes down, a frame shows the focus) from what the click brings.

**Why:** `click ... --change` in a menu of a game was done at once, with the old menu on the picture: the button stayed down for the 3 s that the new one took to load.

**Context:** What lights up under the pointer is waited for before the press (`hover.py`). Nothing tells a pressed button from a checkbox that was clicked, though, so it counts, and the message says where the change is. With no wait at all the message says, for such a small change, that it may be only that and that the click need not be repeated (`answers.py`); `--change` and `until_change` only name the place. A wait for a text, a window or a picture of the new screen has no such doubt. Perhaps a wait for a change outside a region (`--not-region`) would do, or one for a change of a given size; neither should become the default.

**Effort:** S
**Priority:** P4

## Files

### Files out of the guest

**What:** `wintage take win98se@try1 'C:\work\a.txt'`: a file from the disk of a run.

**Why:** What a program in the guest has made (a build, a log, a saved picture) can only be looked at on the screen.

**Context:** `put` goes the other way. The disk of a stopped run can be read with mtools through `fat.py`, as `fonts` does; a running guest keeps written data in memory for some seconds. Another way: a small server on the host that the guest's browser or `ftp` sends to.

**Effort:** M
**Priority:** P3
**Depends on:** None

### Gaps of `put`

**What:** Refuse names with `;` and folders deeper than a CD allows; delete the CD images of a base machine at `down`.

**Why:** Windows may show such a name cut off, and the images of a base machine stay in `var/` until somebody deletes them.

**Context:** Left out of PR #39 on purpose: nobody has met it, and runs delete their images themselves.

**Effort:** S
**Priority:** P4
**Depends on:** None

### A unit test of the CD drive that failed once

**What:** Find out why `test_an_answer_that_was_cut_off_is_not_taken_for_an_empty_drive[blockdev-change-medium]` in `tests/unit/test_cddrive.py` can fail.

**Why:** It stopped a push that had nothing to do with it. If the test is right, `put` may forget a CD after Ctrl-C.

**Context:** Seen once, on 2027-01-02, in a full run on a busy computer; which line failed was not kept. The next full runs passed, and so did 120 runs of that file, 12 at a time. The test has a thread that answers as QEMU over a real socket. Keep the whole output when it comes again.

**Effort:** S
**Priority:** P3
**Depends on:** None

## Web

### Rare moments in which the text of a page is wrong

**What:** Close the moments that the reviews of the text of web pages found and that were left.

**Why:** Each needs events within a fraction of a second. (1) The first report of a frame that is already gone, late after a new page, clears the text of that page until it tells it again. (2) What the page says in the last look before a click is used for `fail_text` only: a move told just then does not stop the click. (3) A wait for a window and a text may take the text of a page that a dialog left open for less than one look.

**Context:** (1) `PageText._show` in `src/wintage/pagetext.py`: a guest whose clock is behind looks the same. (2) `_give` in `src/wintage/acting.py`. (3) `_check_page` in `src/wintage/waiting.py`: compare with the `PageView.front` that let the text in.

**Effort:** M
**Priority:** P4
**Depends on:** None

## Backends

### Windows 98 hangs at its start on QEMU 8.2

**What:** Find what makes Windows 98 hang on QEMU 8.2.2, and a way around it.

**Why:** Ubuntu 24.04 brings 8.2.2, and nobody can use `wintage` there as it is.

**Context:** One boot of five came up, against five of five on 6.2.0 with the same disk; four of five with QEMU's own cache size in place of our `tb-size=64` (docs/other-computer.md). Seen: error 0E in a VxD, the processor halted with interrupts off (`EIP=0000320c`, `EIP=c00532f5`), safe mode, QEMU gone. `pc-i440fx-6.2` and `pentium2` did not come up in 86-101 s either (one or two tries each). The integration tests without Windows pass on 8.2.2. Next: newer versions, then a bisection; both need QEMU built from source, a download that needs the owner's permission.

**Effort:** M
**Priority:** P2
**Depends on:** None

### A connection that dies without a word leaves the command running there

**What:** A sign of life from the client every 20 s, and `serve` interrupts its command when none comes for 90 s.

**Why:** The end of the input is noticed at once, but with no FIN (a laptop falls asleep) sshd of the other computer finds out only by the keepalive of TCP, some two hours later. Till then a long `wait` holds the machine's QMP, and the machine of a test (`serve --session`) goes on running.

**Context:** `serving._interrupt_at_end` reads the input to its end; the client (`remote.run_there`) sends nothing after the files. In a session `_Calls._listen` reads the calls, and `farvm.Line` sends them.

**Effort:** S
**Priority:** P3
**Depends on:** None

### A test of `--host` fails now and then on a busy computer

**What:** Look for the files that a command takes along before `ssh` is started, not after.

**Why:** `test_what_cannot_go_is_told_before_anything_is_done` (`tests/unit/test_remote.py`) fails on a busy computer: 1 of 9 runs, 7 of 23 with all processors busy, and once in `make check`. With a picture that is not there, `ssh` is started for nothing.

**Context:** `remote.run_there` starts `ssh`, and only `Cargo.pack` finds that the picture of `wait --image` is missing; then `ssh` is ended. The test wants to see that it has done nothing, but on a busy computer the stand-in for `ssh` has written its file by then. `Cargo.read` could refuse a missing file, as `Cargo.write` refuses a missing folder.

**Effort:** S
**Priority:** P3

### A base machine that runs for a moment while a run starts

**What:** Let `up` and `down` of a base machine take the lock that the starts of its runs share.

**Why:** A start looks whether the base machine is off and its disk unchanged, and then starts QEMU. If the base machine is started, writes and is stopped between the two, the run stands on a disk that has changed under its layer. QEMU's own locks see only two machines at once.

**Context:** `throwaway.start_run` and `again.start_again` check under `throwaway.lock`; `targets.bring_up` and `take_down` do not take it for a base machine. It takes a whole start and stop within a part of a second, and nobody has seen it.

**Effort:** S
**Priority:** P4
**Depends on:** None

### Try LEMU in place of QEMU

**What:** Run the integration tests and a copy of Windows 98 on LEMU (https://github.com/tenox7/lemu), a fork of QEMU for old machines.

**Why:** It takes fixes written with AI, and has code for the APIC hang. QEMU takes them only within limits.

**Context:** The repository dates from October 2026, has no releases (build it from source), and its list of guests on 2026-12-24 had Windows NT but no Windows 95 or 98. It is based on QEMU 11.2, so QMP should fit. `binary` of a machine definition chooses the emulator. Ready points of another version must be made anew, and it needs a machine definition of its own beside `win98se`. Its MCP server reads text modes only and does not replace ours. The download needs the owner's permission.

**Effort:** M
**Priority:** P4 (there is `-apic` for the only bug of QEMU that got in our way; come back when there is one with no way around it, or a system that QEMU cannot run)

### VMware backend

**What:** The same commands for VMware machines: screen and keys through VNC, text through the LPT file.

**Why:** The owner's MS-DOS VM lives in VMware (outside this repository).

**Context:** The vnc-controller already speaks to VMware's VNC; port its client or call `vmrun`. Keep one `Vm` interface (`vm.py`) with a backend behind it.

**Effort:** L
**Priority:** P3
**Depends on:** None

### A unit test of the MCP relay that fails now and then

**What:** Make `test_calls_at_once_keep_their_files_apart` in `tests/unit/test_mcp_relay.py` independent of time.

**Why:** It fails in about one run of six on a busy computer, and with it `make check` and a push.

**Context:** Seen on 2027-01-01 on main, 3 times in 18 runs. It cancels the call 100 that works and then the call 101 that waits behind it: 101 may have begun, or ended, before its cancelling comes. To cancel 101 first should do.

**Effort:** S
**Priority:** P2
**Depends on:** None

## Completed

### The pointer that did not come to its place on Windows 95
**Completed:** 2027-01-02. The guest was not busy: programs keep copies of the pointer's place, and with another window in front they stood still and outvoted the right one. Now a place is forgotten only when three moves in a row have proven it a copy, and the pointer has come only when all others agree (`following.py`). Of 120 moves over control panel sheets in Windows 95, 9 were refused and 43 took more than 5 s; now none, 1.8 s at most. A guest that does not read its mouse is waited for, 10 s, a whole way has 30 s, and the message tells that from a pointer that is held. The place is proven before a button goes down, and only read after that: if nothing says it any more, the message says that the button went down all the same (`CLICK IN DOUBT`). A pointer put aside to read what it covers no longer comes to lie on the next text (`covering.py`). A turn is led by one place as before, but all must agree before its button goes down.

### A picture too early for the answer of the program
**Completed:** 2027-01-02. After a click with `--shot` and no wait, or `act` with none, the picture often showed the old screen, and an agent clicked everything twice. Now the message says what differs, that the click is done, and how to see more (`answers.py`), if only a little of the screen has changed, if something moved by itself or if all is as it was. Between turns `click`, `key`, `type`, `move` and `wheel` say that the program may not have answered yet and which `turn` shows it; the game does not go on for that.

### Text in TrueType fonts outside web pages
**Completed:** 2027-01-02. `text`, `find`, `wait` and `click` read ten usual TrueType faces, a DOS window among them, and any other one after `wintage fonts NAME --look x,y,w,h`, which finds the face and size of a text on the screen (`faces.py`, `facelook.py`). The letters are drawn by our own code as the guests draw them (`truetype.py`), not cut from the screen. Smoothed edges are not read.

### Text on the ground of a game
**Completed:** 2027-01-01. On a screen with more than 32 colours `text`, `find`, `wait` and `click` also look at the 20 that Windows always has and at 32 more that have the most upright strokes, so most texts of two letters and more over grass, stone and photos are no longer passed by, and most such screens are read in about half the time (`colours.py`, `glyphtree.py`, `words.py`). On any screen a letter whose left edge looks like another one is read at the beginning of a word ("Цена" in MS Serif was `l�ена`). A single letter that stands alone there is mostly still not read: it has ink of its colour next to it. A few such screens with up to 64 colours take longer than before (the slowest one seen: 5.4 s instead of 3.7 for the whole command).

### The mouse in a turn
**Completed:** 2027-01-01. `turn` takes moves of the mouse, in the command, MCP, tests and recipes: `click@300,200`, `right-click@`, `double-click@`, `shift-click@`, `move@799,300:1`, `drag@100,100..300,250`, and `aim@+40,0` for a game that aims with it (`moves.py`). The pointer's way is computed, not felt out (`leading.py`), and the answer tells how much of the guest's time it took.

### A click on the label of a button
**Completed:** 2027-01-01. A click on a text that only names a small button with a picture beside it did nothing and said nothing; an agent lost many minutes with that in the setup of a game. Now the message tells where the button is (`labels.py`), from the command, MCP, recipes and tests alike; nothing else is clicked.

### What lights up under the pointer is no change
**Completed:** 2027-01-01. After a click `--change`, `until_change` and the wait for the reaction count from the screen with the pointer there and the item under it lit up, also if the program draws that up to 0.36 s after the pointer's last move (`hover.py`; less, if a picture of the screen takes more than 0.12 s). The button goes down within some 0.48 s, before a tooltip comes; if it is late, the message says so. It also says where the change is, whether it is gone again, and what still changed just before the click; a timeout of `--stable` says where the screen moved in the last 5 s.

### Start a stopped run again
**Completed:** 2027-01-01. `up name@run` of a run whose guest was shut down boots it from its own disk, with the same CD in the drive (`again.py`). Before, 10 minutes of an install were lost with such a run: all that was left was `down`.

### Windows 95
**Completed:** 2027-01-01. `wintage build win95` makes the machine `win95` (OSR 2, Russian) from the owner's CD in 13 minutes with no key pressed and no product key. The ready points `desktop` and `browser` and the recipes `ie-setup` and `ie-open` work on it (`docs/win95-install.md`).

### Games in turns
**Completed:** 2026-12-27. `wintage turn`, the MCP tool `turn`, `vm.turn` and `turn` in recipes let a machine run only while the keys of a move are down; between turns it stands still, its clock too (`turns.py`).

### MCP of another computer with the files of this one
**Completed:** 2026-12-26. With `wintage --host NAME mcp` the paths of `save_to`, `until_image`, `put` and of a recipe of one's own are those of the agent's computer (`mcp_relay.py`, `mcp_carried.py`).

### Tests with machines on another computer
**Completed:** 2026-12-26. With `WINTAGE_HOST` the fixture `wintage_run` starts its machine there and the test stays here (`farvm.py`, `session.py`); `wintage_site` and `wintage_proxy` make their own tunnels.

### Commands for machines on another computer
**Completed:** 2026-12-26. `wintage --host NAME ...` runs any command there over SSH, with its files, output and exit code; `tunnel` and `proxy` let the guests there reach the sites of this computer. Tried with Windows 98 on a server: `front` 4 s, a picture 1 s, a page of this computer opened in Internet Explorer both ways.

### Less memory for QEMU's translated code
**Completed:** 2026-12-25. `-accel tcg,tb-size=64`: 190 MB for a machine with Internet Explorer open in place of 480, and no slower (the table is in `docs/architecture.md`).

### Unattended Windows 98 install
**Completed:** 2026-12-25. `wintage build win98se` makes the disk from the owner's CD with `installs/win98se/`. Built twice; the second time, 1 h 47 min, no key was pressed. The machine starts at the desktop with no password window, in 24 bits a pixel; `ready`, `ie-setup` and `ie-open` work on it.

### Notches of the wheel were lost on a busy computer
**Completed:** 2026-12-25. Seen as a rare failure of the integration test: Notepad stayed three lines down after 3 notches down and 3 up. Windows 98 makes one notch of those that come before the program in front has taken the first; with no pause, 8 notches scrolled Notepad by 12-21 lines instead of 24. `roll` waits for each now, as a combination of keys does: 24 lines each time, 65 pixels a notch in Internet Explorer.

### The draft knows nothing of highlighted lines
**Completed:** 2026-12-25. The journal keeps the places of the windows beside a picture and the highlighted lines beside a text. After an arrow key `draft` suggests the line that became highlighted, and says so if the one it waited for was highlighted before the input.

### A first word of one stroke
**Completed:** 2026-12-24. "I" in "I accept", or a leading "- ", was left out of the line. It is read now if it stands exactly a space before the text, in its colour, with nothing right before it but the background or a frame (`strokes.py`). 62 screens of Windows 98 kept from earlier work read as before.

### Local APIC LINT0 after a Windows 98 reboot
**Completed:** 2026-12-24. Windows 98 turns the APIC off while it starts, and QEMU does not put it back into CPUID at a reset, so SeaBIOS leaves the line of the timer masked. Seen in a trace of a scratch copy with an APIC, which then hung at 8505:9DFB as before, and with a boot sector of our own. `-apic` stays; `docs/win98se-install.md` tells why. QEMU was not told: by its rules (`docs/devel/llm-usage.rst`) a person writes and files the report, says that AI helped, and reproduces it on the latest release. LEMU, a fork for old machines, has code for it in `apic_reset_common`.

### A label that grows while the pointer is on its way
**Completed:** 2026-12-24. Before the button goes down, the pixels right after the text are compared too, and if they have changed, the line is read again: it must still say the same. Left as it is: when QEMU answers on neither connection, a button may stay down, and the message says only that the drag was called off (`_release` in `holding.py`); the next command then tells that the machine is hung.

### The mouse in DOS

**Completed:** 2026-12-24. `click` and `find` work in a text mode (`src/wintage/cells.py`): from the corner of the screen to the cell, with a look at the colours of the cells after each leg. Tried in EDIT.COM on the full screen of Windows 98: 39 menus opened of 39.

### One helper process for all fonts of a screen

**Completed:** 2026-12-24. `matching.search` takes many pairs of a pattern and a text and searches them all in one helper; `matching`, `find` and `wait` on a graphics screen start one process for each look, whatever the number of fonts (it was one for each font, some 60 ms each on a busy computer). The time limit of 5 s is for all of them together, so a cancelled `act` waits for a bad pattern no longer than that.

### Windows restarted without the computer may hang

**Completed:** 2026-12-24. `health` and the waits tell it: CR0.TS is set in real mode, the processor is at an instruction of the FPU or at the handler of exception 7, and that handler only returns (`fpu_loop` in `health.py`; checked with a boot sector that does the same). Windows itself still hangs so now and then, one of three such restarts did: answer "Нет" to its question and restart the computer, as the recipe `true-color` does. Not tried: a newer QEMU, another CPU model; both should do the same, for the processor is right.

### Rare cases the leak check does not cover

**What:** `check_leaks.py` refuses an answer of git that is longer than it says, and a push line with an all-zero object that is not a deletion; `OEM` inside a group of five no longer hides a key; the weak test now fails on code that jumps over a placeholder.

**Completed:** 2026-12-24

### Hang watch: deliberate pauses of the timer, other run states

**Completed:** 2026-12-24. `Vm.wait_for_text` takes `hang_after` (0 turns the watch off). A wait sits through the states of QEMU that pass by themselves: it starts, or saves or loads the machine. In any other but `running` it fails at once, as before: nothing comes from a paused, stopped or sleeping machine.

### `ready` on a run that is still starting

**Completed:** 2026-12-24. `ready` waits until the starts of the machine's runs are over before it connects.

### "Nothing was typed or pressed" after a try to change the layout

**Completed:** 2026-12-24. The message says now that no text or key of the step reached the guest.

### Memory of a draft

**Completed:** 2026-12-24. The draft keeps the words of a screen by a hash of its picture.

### A text-mode failure may be missing from the picture

**Completed:** 2026-12-24. The picture of a failure in a text mode is taken again after its text was read.

### Journals with pictures removed by hand

**Completed:** 2026-12-24. The draft goes on without a picture that is missing or damaged, and says so at the step. A number is never used again, unless the steps are removed too.

### Parameters that change the pattern around them

**Completed:** 2026-12-24. A space, `#` or `-` in a parameter is only a character, also in a pattern with `(?x)` or `[...]`, and a digit does not join the `\1` before it.

### The draft knows nothing of windows

**What:** `draft` suggests `until_window` when an input brought another active window, and says so if the window it waited for was active before the input.

**Completed:** 2026-12-24. The journal keeps the title of the active window beside each picture.

### Keys sent after QEMU went silent

**Completed:** 2026-12-24. After a command that QEMU did not answer in time the connection (`qmp.py`) refuses each other one, so no key is pressed by a command that reports an error. All of the guest's memory is read in parts of 16 MB: a busy disk no longer passes for a machine that hangs.

### The text of a page in a draft

**Completed:** 2026-12-24. The journal keeps the lines of the page beside each picture, and the draft suggests a new one of them first, also one that was told only after the step had ended.

### `Vm.play` and the journal

**Completed:** 2026-12-24. Decided: what a Python program does is not written down, for it is a script already. The docs say so.

### The text of a page in MCP and in recipes

**Completed:** 2026-12-24. The lines of the page stand among those of the screen (`pagelink.py`), so `act`, `look`, `click`, `wait` and recipes take them with no new option. The recipe `ie-proxy` tells the run its proxy (`page_port`); a window over the browser hides what is under it.

### Text of web pages

**Completed:** 2026-12-24. `wintage page` and `WebProxy.page`: a script that the proxy puts into each page tells its words and their places on the screen (Internet Explorer 5 and later).

### `wintage find` with a pattern that never ends

**Completed:** 2026-12-23, with the mouse (PR #7): `ScreenText.find` searches through `matching.py`.

### Clean up runs left by a killed test session

**Completed:** 2026-12-24. `wintage prune`: a test, or a `with throwaway(...)`, holds a lock on `owner.lock` in the folder of its run; the kernel frees it when the process dies, and `prune` deletes the runs with a free one. Runs of `wintage up` have no such file and stay. The same goes for the disk copies of `wintage fonts`.

### Monitor commands for debugging

**Completed:** 2026-12-24. `wintage monitor <machine> "info registers"`.

### `Vm.play` looks for recipes in the default workspace

**Completed:** 2026-12-24. `targets.running` gives the `Vm` the recipes of its own workspace.

### Retro web proxy

**Completed:** 2026-12-24. `wintage proxy`, the fixture `wintage_proxy` and the recipe `ie-proxy` (docs/web-proxy.md): names of sites under test, HTTPS sites over plain HTTP, script errors as text with the right line, a log of requests with status, time and cookies. Tried in Internet Explorer 5; the script for errors is written for Netscape 4 too, but not tried there. This is also the log of the guest's network that was asked for, for what goes through the browser's proxy.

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

### Boot device of a running machine

**Completed:** 2026-12-24. `wintage boot <machine> d|c` and `Vm.set_boot_order`: the drives from the next reset on, checked in the CMOS of a real QEMU. Found on the way: the first reset after `up --boot-once` brings the definition's order back, even when another was set in between. The command says so, and the install notes tell what to do.

### Refuse nonsense durations in `wait` and `health`

**Completed:** 2026-12-24. `WaitSpec` checks `hang_after` and `interval` as well, a negative or NaN `--stable` with no other wait is refused, and `health --seconds` takes 0.5 s or more. All exit 2.

### A failed `--shot` hides the exit code

**Completed:** 2026-12-24. After a failure, a picture that cannot be written is a warning on stderr; the exit code and the message stay those of the failure. The same for `play`; `Vm.play` says it in the message of its `RecipeFailedError`.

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
