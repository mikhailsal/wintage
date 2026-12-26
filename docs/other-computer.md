# Machines on another computer

Emulated machines keep a processor busy. They may run on another computer, reached by SSH, while you, the
agent, the tests' files and the sites under test stay on yours:

```sh
wintage --host server up win98se@try1 --ready desktop
wintage --host server click win98se@try1 "Пуск" --text "Программы" --shot menu.png
export WINTAGE_HOST=server      # from now on without --host; `--host ""` is this computer again
wintage put win98se@try1 game.exe data/
wintage play win98se@try1 my.toml --shot end.png
```

It is the same command with the same output and exit codes. SSH runs `wintage serve` there for each one,
opens no port, and carries the files both ways: those the command reads (a picture for `--image`,
a recipe of your own with its pictures, all of `put`) go along, those it writes (`shot`, `--shot`) come back
under the names you gave. Nothing else is left there. Only `up --cdrom` names a file of the other computer.
The connection stays open for 10 minutes, so that the next command need not log in again (a socket in `~/.ssh`).
Ctrl+C, or a closed connection, interrupts the command there too: a `build` of an hour is better started on
the other computer itself. If the network is gone without a word (a laptop falls asleep), the other computer may
notice only hours later, and the command goes on there until its own `--timeout`.
A folder that is not there, for `--shot`, is told before anything is done (exit 2).

## Setting it up
On the other computer (Linux, with a login by key):
1. Install what the README asks for. **For Windows 98 take QEMU 6.2, not 8.2** (below). Ubuntu 24.04
   has only 8.2. The program of Ubuntu 22.04 runs there too, from a folder of its own: beside it the
   libraries that `ldd` names (without those of libc), its modules and `/usr/share/qemu`, and
   first in `PATH` a script `qemu-system-i386` that sets `LD_LIBRARY_PATH` and `QEMU_MODULE_DIR` and
   starts it with `-L <folder>/share/qemu`.
2. Clone this repository there and run `uv sync`.
3. Copy the machine's disk to `var/<machine>/`, with `chmod 700 var`: the registry of a Windows
   disk holds its product key. The machine must be off meanwhile.
4. `up` wants the `[media]` of the definition in `local.toml`. With no CD at hand an empty file will
   do: `mkdir -p media && truncate -s 2M media/empty.iso`, and in `local.toml`
   ```toml
   [media]
   win98se-ru = "/home/<you>/wintage/media/empty.iso"
   ```
5. `uv run wintage fonts win98se`, then make the ready points there
   ([win98se-install.md](win98se-install.md)): they fit one version of QEMU and one set of files.
6. Make `~/.local/bin/wintage` there: `--host` starts that one. It is the place for the `PATH` with QEMU 6.2 too:
   ```sh
   #!/bin/sh
   PATH=$HOME/qemu-6.2/bin:$HOME/.local/bin:$PATH
   export PATH
   umask 077
   exec "$HOME/wintage/.venv/bin/wintage" --root "$HOME/wintage" "$@"
   ```
   Or say in `local.toml` on your computer how it is started there, in the words of its shell:
   ```toml
   [hosts]
   server = "cd wintage && .venv/bin/wintage"
   ```
The name is one that `ssh` knows. Keep both computers at the same version of wintage: `--host` needs it on both.

## Sites of your computer
In the guest `10.0.2.2` is the other computer. So a site on yours needs a tunnel:
```sh
wintage --host server tunnel 8000       # until Ctrl+C: http://10.0.2.2:8000/ is port 8000 of your computer
wintage --host server proxy --host site.ru=127.0.0.1:8000
```
`proxy` runs on your computer, with a tunnel of its own, so the addresses after its own `--host` are
those of your computer; `ie-proxy`, the text of the page and `page` work as ever ([web-proxy.md](web-proxy.md)).
The port must be free on the other computer: with two people there, take another (`--port`).

## Tests
With `WINTAGE_HOST` set, the fixture `wintage_run` starts its machine there, and the test stays here:

```sh
WINTAGE_HOST=server uv run pytest tests/test_site.py
```

`click`, `wait`, `play`, `put`, `frame` and the rest of `Vm` work as ever, with files of this computer; errors come
back as the same exceptions. One SSH connection holds the run, and when it ends, by Ctrl+C or `kill -9` too, the run is deleted.
If the network is gone without a word, the other computer may take hours to notice: `wintage --host server down` the run then.
- `wintage_proxy` is reached by the guest there with no more ado.
- A server of your own: `address = wintage_site(port)` gives the address for the guest, `http://10.0.2.2:<port>`, and
  makes the tunnel if one is needed.
- For a whole step (`acting.Step`) call `vm.perform(step)`, not `perform(vm, step)`: it is done there in one go.
- `vm.paths` names files of the other computer: a test cannot open them, and `vm.save_memory` is refused. `wintage_host` is None on this computer.
- Both computers need the same version of wintage.

## AI agents
`wintage --host server mcp` is the MCP server of the other computer for an agent on this one. In `.mcp.json`:
```json
"wintage-remote": {
  "command": "uv",
  "args": ["run", "--project", "/path/to/wintage", "wintage", "--host", "<host>", "mcp"]
}
```
The files are those of this computer: `until_image`, a recipe of your own with its pictures and the files of `put` go
along with the call, and the picture of `save_to` comes back with the answer.

The emulator's own socket is not carried: every look at the screen takes many commands and megabytes of
pictures. It is read there, and only the answers cross the network.

## Windows 98 does not start reliably on QEMU 8.2
Measured on 2026-12-25 on one server (Ubuntu 24.04, 3 cores): the same disk and definition, five
boots each, two machines at a time, at most 110 s for a boot. The cache is that of translated code
(`tb-size`; `wintage` sets 64 MB):

| QEMU | cache | desktop came up | after |
|---|---|---|---|
| 6.2.0 (that of Ubuntu 22.04, as in step 1) | 64 MB | 5 of 5 | 33-39 s |
| 8.2.2 (the server's own) | 64 MB | 1 of 5 | 54 s |
| 8.2.2 | 256 MB | 2 of 5 | 58-79 s |
| 8.2.2 | QEMU's own | 4 of 5 | 54-65 s |

The boots that failed ended in different ways: error 0E in a VxD, the processor halted with
interrupts off, safe mode, QEMU gone, or no desktop in time. A larger cache may make it rarer (five boots
are few), but does not cure it. The cause is not known; other versions were not tried.
`binary` in a machine definition, or `PATH`, chooses the emulator.
