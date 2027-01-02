# Which fonts a screen is read with

`text`, `find`, `wait`, `click` and the recipes compare a graphics screen with pictures of letters, dot by dot.
A letter is either exactly that of a font they know, or "�": nothing is guessed. So the fonts must be there first.

```sh
uv run wintage fonts win98se      # once for a machine, while it is off
```

copies them from the machine's own disk, which is only read:

- **bitmap fonts** into `var/win98se/fonts/`: menus, dialogs, buttons and titles of Windows and of most programs;
- **TrueType fonts** into `var/win98se/faces/`. They hold outlines; letters are drawn of them once for each size,
  as Windows 95 and 98 draw them, and kept beside them (`arialbd-13.letters`).

These are Microsoft's fonts, and the letters are drawn of them: neither folder ever goes into git. Without TrueType fonts on the
disk the command does the first half only. A font that is broken is told, and the others are still made.
One command at a time changes the fonts of a machine; another one waits for it.

Where our picture of a letter is not quite that of Windows, the letter is missing or "�". Its left part may be a letter
by itself then: "D" in Times New Roman Bold 9 comes as "I�". Signs of the same dots cannot be told from each other:
" in Arial Italic may come as two '.

## The faces that are looked for

Every face at every size takes time whenever a screen is read, up to 0.1 s on one full of text. So ten are looked for
without being asked for, those that were found most on screens of programs, games and sites:

| face | pixels | where |
|---|---|---|
| Lucida Console | 10 | a DOS window |
| Arial, Arial Bold | 13, 16 | web pages, games, setups |
| Times New Roman, its bold | 16 | web pages, WordPad |
| Courier New | 13 | web pages, WordPad |
| Tahoma | 11 | programs of 1999 and later |
| Verdana | 11 | web pages (Windows 98; our Windows 95 has the file and does not use it) |

## A text that is not read

You see it in a picture, and `text` does not tell it or tells pieces. Give a place on the screen with that text:

```sh
uv run wintage fonts win98se@try1 --look 40,90,300,20
```

It tries every font of the machine in all sizes that fit, 10 to 60 s, tells the face and the text that it reads,
and keeps the face. From then on all runs of this machine read with it, those that run already too, and so do
a wait, a test and an MCP server that are going on.
The place should hold one font, one size and one colour, a dozen letters or more, not underlined, and nothing over it. It may be as tight as the
letters are. What only reaches into it from outside is left out, and so are lines and frames over 96 pixels long.

A wrong face would read wrong letters from then on, so a face is kept only beyond doubt: it reads five letters or
more, they make up at least 95 of 100 pixels that the text has in its colour, and no other face comes near that.
Else nothing is kept, and the answer says what came nearest and how much of the text it explains. Give another place then.

Of a place with texts in several colours only one is judged: the one of which a face explains the most pixels. So look at
each text by itself. "No other face is needed" is said for five letters or more, and not where another colour has more
text that is not read.

**Two faces may read the same there** and still differ in letters that this text does not have: Arial and a game's own
version of it. Then both are named and neither is kept. Give a place with more letters, or say which one it is
with `--face` (below). That helps too where the letters touch each other, as in small bold slanted faces: there `--look`
often finds nothing.

These are never found:

- **letters with smoothed edges**. Windows 98 can do that, and it is off in our ready points. To switch it off in
  the guest: Display, the page "Effects" ("Эффекты"), the checkbox "Сглаживать неровности экранных шрифтов".
  With it on, thin letters of 13 to 16 pixels are drawn as before and are read; bold ones and large ones are not;
- letters that a program draws itself, from pictures of its own;
- bold or slanted letters that Windows makes up because the font has no file for them;
- signs (Wingdings, Marlett).

### If you know the face

```sh
uv run wintage fonts win98se --face "Arial Bold" --size 24    # --size may be given several times
```

The size is that of the font in pixels: points times 4/3 at the usual 96 dots per inch, so 12 points are 16.
A wrong name is answered with the names that there are. Two files may have one name in them, as a game's own "Arial"
beside that of Windows: then the files are listed, and `--face arial.ttf` means just that file.

### A font that a program brings

```sh
uv run wintage fonts win98se --add game.ttf       # then --look, or --size 20 at once
```

With `--host` the file goes along to the other computer. It must be a `.ttf` file of 32 MB at most, with a name of
printable characters. A newer version of a font takes the place of the old one, and the sizes that were kept are
drawn anew. If it cannot be drawn in one of them, the command says so and the old one stays as it was.

## To leave a face out again

Delete its letters, `var/win98se/faces/arialbd-24.letters`. The ten usual ones come back with the next
`wintage fonts win98se`, which draws the others that are kept anew too. Letters whose font is gone stay as they are;
if they are damaged or of another version of wintage, that command deletes them and says so.
