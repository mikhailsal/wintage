# Machines on another computer

The agent stays on your computer; `wintage`, QEMU and the disks are on another one, reached by SSH. An
MCP server speaks over its input and output, so SSH carries it as it is: no port is opened, and only
the answers cross the network. (To carry QEMU's own socket instead would be slow: every look at
the screen takes many commands and megabytes of pictures.)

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

On yours, one more server in `.mcp.json`, beside the local one:
```json
"wintage-remote": {
  "command": "ssh",
  "args": ["-T", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30", "<host>",
           "cd wintage && .venv/bin/wintage mcp"]
}
```
If QEMU 6.2 is only in `PATH`, set it here too: `cd wintage && PATH=$HOME/<folder>/bin:$PATH .venv/bin/wintage mcp`.

## What is different
- Paths (`save_to`, a picture to wait for, a recipe of your own) are those of the other computer.
- `10.0.2.2` in the guest is the other computer too, not yours. A site that runs on yours is reached
  through a tunnel, `ssh -R 8000:127.0.0.1:8000 <host>`; `wintage proxy` runs beside the machine.
- The other computer needs no `/dev/kvm`.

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
