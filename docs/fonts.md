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
and keeps the face. From then on all runs of this machine read with it, those that run already too.
The place should hold one font and one size, a dozen letters or more, and nothing over it.

If two faces read it about as well, or none reads five letters, nothing is kept and the answer says what came nearest.
Give another place then. These are never found:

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
A wrong name is answered with the names that there are.

### A font that a program brings

```sh
uv run wintage fonts win98se --add game.ttf       # then --look, or --size 20 at once
```

With `--host` the file goes along to the other computer.

## To leave a face out again

Delete its letters, `var/win98se/faces/arialbd-24.letters`. The ten usual ones come back with the next
`wintage fonts win98se`, which draws the others that are kept anew too.
