# Installing Windows 98 SE (Russian OEM) on the `win98se` machine

```sh
uv run wintage build win98se
```

installs it from the owner's CD with no questions ([installs.md](installs.md); the answers are in
`installs/win98se/`). It took 1 h 47 min on a computer busy with other work, most of it in the last
step, "Обновление параметров системы", whose bar may stand still for twenty minutes. What is needed first is under "Before you start". Then
make the ready points (below).

## How the build gets past setup
- **The disk is made on this computer.** Its files are copied in seconds; DOS reads the CD at about
  0.5 MB/s. `C:\WINDOWS\OPTIONS\CABS` stays there, so Windows never asks for the CD later.
- **The boot sector must name drive 0x80.** The boot code of Windows reads from the drive that this
  byte (0x40) names, setup leaves it as it is, and mformat writes 0. The first boot from the hard
  disk then read `IO.SYS` off the floppy and hung or said "Disk I/O error".
- **`msbatch.inf` is not named on the command line.** Setup looks for it in its own folder. With the
  path and all switches the command line of its second half gets too long, and it ends without a word.
- **An OEM Windows asks for the name, the licence and the key at its first start**, whatever
  `msbatch.inf` says. Microsoft calls that "by design" (KB 263281). It does not ask if the owner, the
  key and a product ID are in the registry already (found on MSFN); `[Wintage.Oem]` puts them there.
- **With a network card Windows asks for a network password at each start**, and the build would wait
  there for ever. The value `autologon` = 00 under `Network\Real Mode Net` in the registry (KB 164191)
  turns that window off; `[Wintage.Reg]` sets it.
- **LPT1 cannot be opened in a DOS window whose folder has a Russian long name**, such as the
  desktop: "Ошибка при создании файла". From `C:\` it can.

## Before you start
Put the owner's CD image into `media/` (gitignored) and its path into `local.toml`:
```toml
[media]
win98se-ru = "/home/<you>/myprojects/wintage/media/win98se_2222.ru.iso"
```
The image used for the first install:
- `win98se_2222.ru.iso`, 586 952 704 bytes, volume `WINDOWS 98 SE RUS`, El Torito floppy
  emulation; Windows 98 SE 4.10.2222A, Russian, OEM.
- SHA-1 `34586abe99d5f5c7b2f6c06be23094b416f2d20b`, MD5 `d136254e45592c0d87c843cbe4af1e8b`:
  the widely circulated Russian image (the same hash is listed on archive.org and
  thecollectionbook.info).
- Not a raw dump of a Microsoft disc: the volume was created 2008-06-21 03:11 +04:00 and its
  application-use area says `ULTRAISO.9.2.0.2536` (re-saved in UltraISO; the `MICROSOFT
  CORPORATION` and `CDIMAGE 2.38` strings come from the original master). All 3208 files are
  dated 1999-05-05/06; whether any was changed is unknown without a known good dump.

Setup asks for the product key late, after the first reboot. Keep the key in `local.toml`:
```toml
[secrets]
win98se-ru-key = "XXXXX-XXXXX-XXXXX-XXXXX-XXXXX"
```

## By hand
The first install, 2026-12-21, about 3 hours with the detours. Each step below is what actually
happened. It tells what the pages of setup look like, and what to do where a build stops.

Its result: saved state `installed` in `var/win98se/disk.qcow2` (desktop at 800x600, 16-bit
colour, network up), a copy of that disk in `var/win98se/disk.installed-2026-12-21.qcow2`.
Start it with `uv run wintage up win98se && uv run wintage load win98se installed`.

Below, `hmp` means a command of QEMU's own monitor: `uv run wintage monitor win98se "..."`.

### Steps
1. `uv run wintage up win98se --boot-once d`, then at once
   `uv run wintage wait win98se "Enter your choice" --timeout 60 && uv run wintage key win98se 2 ret`.
   The CD's menu ("Microsoft Windows 98 CD-ROM Startup Menu") waits about 10 s and then
   chooses "1. Boot from Hard Disk"; on an empty disk the machine then hangs on a black screen.
2. The CD's boot floppy has its own menu ("Start Windows 98 Setup from CD-ROM" / "with CD-ROM
   support" / "without CD-ROM support"); setup is the default after 30 s. It loads the CD
   driver (`Drive D: = Driver OEMCD001`) and runs `OEMSETUP.EXE /K "/IE /NF"`: no startup disk,
   and the licence, user name and product key are asked after the first reboot (OEM behaviour).
3. Text-mode setup, in Russian (`wintage text` reads it, cp866):
   - "Добро пожаловать в программу установки!": Enter.
   - "Подготовить свободное пространство на дисках (рекомендуется)": Enter.
   - "Включить поддержку больших дисков?": the highlighted default is **"Нет"**. Press Down,
     then Enter, for "Да" (FAT32). `wintage text` does not show the highlight; use `wintage shot`.
   - "Сейчас компьютер будет перезагружен": first `wintage boot win98se d` (the boot-once is spent),
     then Enter. At the CD menu again choose 2 (same as step 1). If the CD's menu does not come,
     this was the first reset since `--boot-once`, and QEMU undid the order with it: give the same
     `boot` command again, then `wintage key win98se ctrl-alt-delete`.
   - Setup formats the disk, then "Сейчас программа установки проведет общую проверку
     системы": Enter. ScanDisk runs, setup copies its files and switches to graphics.
4. Graphical setup, 640x480. The vnc-controller (`vnc_screenshot`, `vnc_key_press`) works here;
   every page has the right default button, so Enter moves on:
   - "Вас приветствует программа установки Windows 98": Enter ("Продолжить").
   - "Выбор папки": `C:\WINDOWS`, Enter.
   - "Вид установки": "Обычная", Enter.
   - "Компоненты Windows": the recommended ones, Enter.
   - "Идентификация": computer name and workgroup. **Only the Russian layout works here** and
     there is no switch key: typing WIN98SE gives ЦШТ98ЫУ. Do not press a lone Alt (it moves
     the focus to the window menu). The first install used the name `1998`, to be renamed
     `WIN98SE` afterwards. Workgroup `WORKGROUP`.
   - "Ваше местоположение": "Россия" is preselected, Enter.
   - "Начало копирования файлов": first `wintage boot win98se c`, then Enter. Copying took about
     30 minutes on TCG.
5. Setup reboots from the hard disk by itself: DOS loads code page 866 and `keyb ru`, then
   "Программа установки обновляет файлы конфигурации", then a blue screen with an hourglass
   for about 5 minutes. (The VNC picture can stay black for a while after a mode switch;
   `wintage text` reads video memory and shows the real screen.)
6. Windows now runs setup's second part:
   - "Сведения о пользователе": the layout is Russian again, but here
     `uv run wintage key win98se alt-shift` switches it to Latin (both keys held together;
     the hint on screen about both Shift keys did not work, and the vnc-controller's
     Alt+Shift did not switch either). Name `wintage`, organisation empty, Enter.
   - "Лицензионное соглашение": Tab selects "Принимаю", Enter.
   - "Номер продукта": five boxes, no hyphens; focus moves to the next box by itself. The
     first install typed it with a short Python snippet that reads `local.toml` and calls
     `Vm.type_text`, printing nothing; the check was a screenshot with the boxes blacked out
     (ImageMagick) and the "Далее" button enabled. Never type the key into chat or git.
   - "Мастер запуска — Все сведения сохранены": Enter ("Готово").
7. Hardware setup ("Идет настройка оборудования и ... Plug and Play"): about 10 minutes with
   no input; the clock on the left runs slower than it says.
8. "Свойства: Дата и время": time zone "(GMT+03:00) Москва, Санкт-Петербург, Волгоград" is
   preselected. Untick "Автоматический переход на летнее время" (Russia has had no daylight
   saving since 2011): Tab eight times from the month box, then Space. Enter ("Закрыть").
9. "Производится настройка компонентов Windows": no input. Windows then asks for the password
   of `wintage`: leave it empty, Enter. Since then it logs in by itself.
10. Make English the default input language: Run `control keyboard` ("Свойства:
    Клавиатура"), tab "Язык": Shift-Tab four times to the list, Down to "Английский (США)",
    Tab four times, Space on "Назначить используемым по умолчанию", Tab three times to OK,
    Enter. Windows 98 keeps a layout per window; new windows now start in Latin, and
    `wintage key win98se alt-shift` switches.
11. **Windows sees no PCI bus.** Device Manager (`control sysdm.cpl`, Ctrl-Tab to
    "Устройства") shows "BIOS Plug and Play" under "Системные устройства" with a yellow "!"
    (Code 24), no "PCI bus", and no network card. A known QEMU + SeaBIOS problem: Windows 98
    misreads the PnP BIOS. "Установка оборудования" with automatic search finds nothing.
    The fix (from the QEMU guides) is to give that device the PCI bus driver:
    - select "BIOS Plug and Play", Tab and Space ("Свойства"), Ctrl-Tab twice to "Драйвер",
      "Обновить драйвер" -> "Отобразить список всех драйверов" -> "Отобразить полный список
      устройств" -> "(стандартные системные устройства)" -> "Шина PCI" (eight lines down) ->
      "Далее", confirm the warning with "Да", "Далее", "Готово", reboot "Да".
    - **The reboot needs `cpu = "pentium3,-apic"`** (now in `machines/win98se.toml`). With the
      local APIC, every reboot started from Windows 98 itself hung on the splash screen:
      LAPIC LINT0 came up masked (`info lapic`: LVT0 0x00010000), timer interrupts never
      reached the CPU, the BIOS tick count at 0x46C stood still, and IO.SYS looped at
      8505:9DFB waiting for it. Without the APIC the PIC is wired to the CPU directly.
      The cause (found 2026-12-24): while it starts, Windows 98 turns the APIC off (it writes
      0xFEE00100 to the register 0x1B). QEMU then takes the APIC out of what CPUID tells, and does
      not put it back at a reset. SeaBIOS asks CPUID, finds no APIC and leaves LINT0 as the reset
      made it: masked. A boot sector that does the same and resets hangs too, with no Windows. By
      its sources, QEMU's master of that day has the same gap, so `-apic` stays for any version.
    - After the reboot Windows finds the PCI devices one by one; each wizard is "Далее" four
      times and "Готово" (search on the CD only): Intel 82441FX host bridge, 82371SB PCI-ISA
      bridge, IRQ steering (installs by itself), 82371SB Bus Master IDE (twice, "Обновленный
      драйвер"), Cirrus Logic 5446 PCI, 82371EB power controller, AMD PCnet. It asks to reboot
      after several of them; the first install said "Нет" each time.
    - **The CD disappears** once the Bus Master IDE driver is in, until the next reboot. The
      PCnet wizard then cannot read `arp.exe` from `D:\WIN98` (no `E:` either, no
      `C:\WINDOWS\OPTIONS\CABS`). The first install cancelled the copy, rebooted twice
      (`vnetsup.vxd` / `vredir.vxd` / `msnp32.dll` missing at every boot: press a key, OK),
      then repaired: Device Manager -> "Плата AMD PCNET Family Ethernet (PCI-ISA)" under
      "Другие устройства" (Code 28) -> "Драйвер" -> "Обновить драйвер" (Shift-Tab once from
      OK reaches the button) -> CD -> `NETAMD.INF`; and in `control netcpl.cpl` removed
      "Клиент для сетей Microsoft" and added it again (Добавить -> Клиент -> Microsoft), which
      copied the missing files. Untested but likely simpler: answer "Да" to the reboot right
      after the Bus Master IDE controller, so the CD is back before the network card.
      A network card cannot be added by hand in "Сеть": Windows answers that a Plug and Play
      card must be detected.
    - Device Manager then lists two video adapters: the old "Cirrus Logic" from setup and
      "Cirrus Logic 5446 PCI" with "!". Remove the old one ("Удалить", OK) and reboot.
12. `control netcpl.cpl`, tab "Идентификация": computer name `WIN98SE` (the field is
    selected when the tab opens, just type), OK.
13. Quiet start-up:
    - the Windows start-up tune played at every boot: `control mmsys.cpl,@1`, Tab to
      "Схемы", Alt-Down, "Нет звуков", Enter; "Сохранить предыдущую схему?" -> "Нет"; OK.
    - the "Вас приветствует Windows 98" window: its check box takes no keyboard focus, and
      Enter there opens the registration wizard. Run `msconfig`, Ctrl-Tab five times to
      "Автозагрузка", Tab once into the list, Space on `Welcome` (the first line), Tab, Enter;
      reboot later.
14. Display: `control desk.cpl,,3`, Down in "Цветовая палитра" to "High Color (16 бит)", Tab,
    Right to "800 на 600 точек", Enter; keep "Перезагрузить компьютер с новыми параметрами
    цвета", OK, then "Да".
15. Check the network: `winipcfg`, Shift-Tab, Down to the PCnet card: IP 10.0.2.15, mask
    255.255.255.0, gateway 10.0.2.2 (QEMU's DHCP). In `command`, `ping -n 3 10.0.2.2`: 3 of 3.
16. `uv run wintage save win98se installed`. Check it: `load`, then restart from the Start menu
    in the same QEMU process; the desktop came back. Shut Windows down from the Start menu
    ("Выключить компьютер"): APM powers the machine off and QEMU exits by itself.

## Ready points

Both are made on throwaway runs; the base disk stays as the install left it: in 16 bits
a pixel after the one by hand.
Once, with the machine off: `uv run wintage fonts win98se`. Without the fonts no text of Windows can
be read, and neither the wait nor the recipes below find anything.

1. `desktop`, in True Color (24 bits), so that the colours of a page are those in its CSS. Made
   2026-12-24:
   ```sh
   uv run wintage up win98se@prep
   uv run wintage wait win98se@prep '^Пуск$' --stable 10 --timeout 110
   uv run wintage play win98se@prep true-color      # restarts Windows, about two minutes
   uv run wintage ready win98se@prep desktop        # --replace if there is one
   ```
   After `wintage build` the machine has 24 bits already and `true-color` fails: in its place
   `uv run wintage click win98se@prep --at 700,500`, for the pointer (a ready point keeps where it is).
2. `browser` (Internet Explorer set up, open at about:blank), made 2026-12-24 in the same way:
   ```sh
   uv run wintage up win98se@prep --ready desktop
   uv run wintage play win98se@prep ie-setup        # the connection wizard, about a minute
   uv run wintage wait win98se@prep --stable 5 --region 0,0,800,570   # without the clock
   uv run wintage ready win98se@prep browser        # --replace if there is one
   ```

A new `desktop` point needs a new `browser` point after it.
Pictures for `--image` that were cut in 16 bits do not match in 24: cut them again.

## Notes
- Software CPU (TCG): setup takes a while. Don't use KVM for Windows 9x.
- The install was done with the keyboard only. Since then the mouse works (`wintage click`, see
  docs/architecture.md); `vnc_click` did not move the pointer.
- Typing right after a window opens or changes mode loses keys (`ping` became `ng`): wait a
  few seconds first.
- Keep memory at 256 MB (`machines/win98se.toml`); Windows 98 fails above 512 MB without patches.
