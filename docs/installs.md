# Installing a machine with nobody at the keyboard

```sh
uv run wintage build win98se        # up to two hours; no questions
```

It makes the hard disk and a boot floppy out of the owner's CD (`[media]` in `local.toml`) and our
answers, starts the guest's own setup program and waits. The guest tells on its parallel port how far
it is, and turns itself off in the end. Then the disk becomes `var/<machine>/disk.qcow2`, and the
fonts are taken from it (as `wintage fonts` does).

- A disk that is there already is never replaced: move it away first. Its ready points stand on it,
  so they are of no use with the new one: move `ready/` away too, and make new ones.
- Meanwhile the machine is the run `<machine>@build`, and every command but `ready` works on it:
  `wintage shot win98se@build s.png` shows how far it is, `wintage key win98se@build ret` answers a
  question that should not have come, `wintage down win98se@build` ends it.
- If it fails, no disk is left. The last screen is in `var/<machine>/tmp/build-failed.png`, unless
  the machine had turned itself off by then.
- A build that was killed leaves its run; `wintage prune` deletes it.
- It needs mtools and `qemu-img`.

## The files

`installs/<machine>/install.toml` and, next to it, the texts it names. Unknown fields are refused.

```toml
done = "wintage: installed"
failed = "wintage: failed"
timeout = 14400
not_on_floppy = ["JO.SYS"]

[[copy]]
from = "WIN98"
to = "c:/WINDOWS/OPTIONS/CABS"

[[file]]
text = "msbatch.txt"
to = "c:/WINDOWS/OPTIONS/CABS/MSBATCH.INF"
encoding = "cp1251"
```

| Field | Meaning |
|---|---|
| `done` | a line the guest writes to LPT1 when all is ready; it must turn itself off within a minute |
| `failed` | a line that ends the build with an error. Every other line is printed as it comes |
| `timeout` | seconds for the guest, from its start (7200). At their end all is deleted: leave room for a busy computer |
| `not_on_floppy` | files to delete from the copy of the CD's boot floppy, patterns too: it has 1.44 MB |
| `[[copy]]` | the files of a folder of the CD (`/`: its root; not its subfolders) go to a folder of the hard disk |
| `[[file]]` | a text of ours, in UTF-8 here, goes to `c:/...` or `a:/...` in `encoding` (ASCII by default), with the line ends of DOS |

- The hard disk has one FAT32 partition of the size in the machine's definition (512 MB to 4 GB).
  It has no boot code yet: the floppy runs `fdisk /mbr`, and setup does the rest.
- `{secret:name}` in a text is the value of `name` in `[secrets]` of `local.toml`. So a product key
  is never in git. It is on the built disk, as after an install by hand.
- In git the texts end in `.txt`: `.inf` and `.sys` are endings of Windows' own files, which the leak
  check refuses. Write them yourself, do not copy those of the CD.
- The guest needs `parallel_file = true` and a CD that boots from a floppy in it, as those of
  Windows 95 and 98 do.
