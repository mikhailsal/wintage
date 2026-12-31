# Installing Windows 95 OSR 2 (Russian OEM) on the `win95` machine

```sh
uv run wintage build win95
```

installs it from the owner's CD with no questions ([installs.md](installs.md); the answers are in
`installs/win95/`). It took 13 minutes on QEMU 6.2 with TCG (2027-01-01). Then make the ready points (below).

## Before you start
Put the owner's CD image into `media/` (gitignored) and its path into `local.toml`:
```toml
[media]
win95-ru = "/home/<you>/myprojects/wintage/media/win95osr2.ru.iso"
```
No product key is needed (see below).

Microsoft no longer sells or supports Windows 95, but it never gave it away: a copy without a licence
is not a free one. So neither the image nor a key is in this repository.

The image used here:
- 47 972 352 bytes, volume `W95OSR2RU`; Windows 95 4.00.1111 B (OSR 2), Russian, OEM, Internet
  Explorer 3.
- SHA-1 `c12e91ac9a886c1645a5153f6a308c91319ca376`, MD5 `c1c1cb0d0885103016d9c1ce1a720b20`.
- Not a raw dump of a Microsoft disc: the volume was made on 2010-04-21, the files of setup lie in
  its root, and its boot floppy is one of Windows 98 with tools for repairs. With another image change
  `from` in `installs/win95/install.toml` (a Microsoft disc has them in `WIN95`), and `not_on_floppy`.

## How the build gets past setup
What `installs/win98se/` does and [win98se-install.md](win98se-install.md) explains holds here too. Different are:
- **`ProductType=1`, and no `ProductID`.** That is how the makers of computers install, and setup asks
  for no key. With a line `ProductID=` this OEM Windows takes no notice of all the answers and says
  nothing: setup begins with its first page. With neither line it asks for the number of the certificate.
- **The CD's files go to `C:\WIN95`.** If `C:\WINDOWS` is there, setup asks whether to write over it, and
  Windows 95 has no answer for that in `msbatch.inf`. The folder stays: Windows takes files from it later.
- **`setup /IW`, in capitals,** leaves out the page with the licence. `/iw` does not.
- **`/p i;c-`** (KB Q128400): `i` takes no notice of the PnP BIOS, which Windows misreads in QEMU; the PCI
  bus is then found, with the network card and the display. `c-` looks for a sound card though nothing in
  `CONFIG.SYS` tells of one, and for old CD-ROM drives and network cards too: some minutes more.
- **`[Принтеры]`:** the section that keeps the printer wizard away has a Russian name here.
- **The window "Добро пожаловать" comes at the first desktop, whatever the value `Show` under
  `Explorer\Tips` says:** Explorer opens it by the value `InitShell` in `RunOnce`. While it is open the
  programs of the `Run` key do not start, so a build that waits for them never ends. From the second
  start on `Show` = 0 counts.
- **So the first start never gets to a desktop.** Windows runs the lines in `RunOnce` one after another,
  each to its end, and all of them before the desktop. The last two write "installed" to LPT1
  (`done.bat`) and turn the computer off. Were it one line with a DOS window still open, Windows would
  ask whether to close that.
- **`rundll.exe user.exe,ExitWindows` is what turns it off:** `SHExitWindowsEx` is not in the
  `SHELL32.DLL` of Windows 95.

## Ready points
Both are made on throwaway runs; the base disk stays as the build left it, in 800x600 and True Color
(24 bits), so there is no recipe `true-color` here.
```sh
uv run wintage up win95@prep
uv run wintage wait win95@prep '^Пуск$' --stable 5 --timeout 110
uv run wintage click win95@prep --at 400,400     # a ready point keeps where the pointer is
uv run wintage wait win95@prep --stable 5
uv run wintage ready win95@prep desktop          # --replace if there is one

uv run wintage up win95@prep --ready desktop
uv run wintage play win95@prep ie-setup          # the connection wizard, half a minute
uv run wintage ready win95@prep browser
```
A new `desktop` point needs a new `browser` point after it.

## Notes
- **What was tried on it** (2027-01-01): text, active window, focus and highlighted line, clicks, drags,
  typing in both layouts, files by `put`, `turn`, `health`, the network, both recipes.
- **Internet Explorer 3** knows no `about:blank`; its empty page is `C:\WINDOWS\SYSTEM\BLANK.HTM`. What it
  cannot open it tells in a message box, and `ie-open` fails then. There are no `ie-proxy` and
  `ie-loaded` for it (TODOS.md), so the text of web pages is not read: look at a picture.
- **Device Manager shows one unknown device,** "PCI Bridge". Nothing is missing because of it.
- Run is `meta_l-r`, or "Выполнить..." in the Start menu.
