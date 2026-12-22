# mouseshare

**One mouse and keyboard for all your computers.** Move the mouse over the edge of
your screen and it continues on the next computer, keyboard included. Copy on one,
paste on the other. Mac, Windows and Linux; free and open source.

*Nederlands: zie [hieronder](#nederlands).*

## Features

- Up to **four computers** around one mouse and keyboard, each on its own side; drag
  them into place in the *Screen layout*
- Computers with **several monitors**, also when they don't line up
- **Copy and paste** between computers: text, images, files and folders (up to 500 MB)
- **Cmd ↔ Ctrl** swapped between Mac and Windows/Linux, so Cmd+C on the Mac is Ctrl+C on the PC
- Media keys, scrolling, dragging, all mouse buttons
- **Lock together**: lock one computer with a shortcut (Win+L, Ctrl+Cmd+Q) and the others lock too
- The computers **find each other** on the network; no IP addresses needed
- **Paired devices only**: TLS 1.3, a key per computer, pairing with a 6-digit code, permissions per device; nothing leaves your network
- Windows: optionally also controls **administrator windows** (Task Manager, installers)
- Menu bar / tray icon, notifications, start at login, **automatic updates**
- English and Dutch

## Install

Download the installer for each computer from the
[latest release](../../releases/latest).

| | |
|---|---|
| **Mac** | Apple Silicon: `-mac.dmg`, Intel: `-mac-intel.dmg`. Open the `.dmg` and drag mouseshare to Applications. If macOS says it *cannot be opened*: *System Settings → Privacy & Security → Open Anyway*. mouseshare tells you which permission it needs next. |
| **Windows** 10/11 | Run the `-windows-setup.exe`. If SmartScreen warns: *More info → Run anyway*. |
| **Linux** (X11) | `sudo apt install ./mouseshare-<version>-linux-amd64.deb`. On Ubuntu, choose *Ubuntu on Xorg* at the login screen. |

The warnings appear because the apps are not registered with Apple or Microsoft.

## Use

1. Start mouseshare on every computer. The first time, it asks whether the mouse
   and keyboard are connected to that computer.
2. The first time, each other computer shows a **6-digit code**: type it on the
   computer with the mouse and choose what that computer may do (clipboard, files,
   lock together). Mouse and keyboard only, unless you tick more.
3. On the computer with the mouse, check the *Screen layout* and drag each computer
   to the side where it really is.

**Ctrl+Alt+Shift+L** jumps through all screens and back. Closing the window keeps
mouseshare running in the menu bar (Mac) or the system tray (Windows).

## Limitations

- Use the same keyboard layout on all computers for predictable keys.
- macOS blocks typing into password fields from other programs ("Secure Input").
- Linux: X11 sessions only. Wayland does not allow controlling other programs' input.
- Trackpad gestures (swipe, pinch) are not passed on; scrolling is.
- The login screen, the lock screen and UAC prompts cannot be controlled remotely.

## Security

- Every connection uses **TLS 1.3** (Python's `ssl`, OpenSSL): encrypted, protected
  against tampering and replay, fresh keys per connection.
- Every computer has its own key (ECDSA P-256). Computers recognise each other by
  fingerprint, like SSH; an unknown computer never gets access.
- **Pairing**: the new computer shows a random 6-digit code that you type on the other
  one; both run SPAKE2 (`python-spake2`) bound to both fingerprints. Someone in the
  middle gets one guess in a million and nothing to crack offline. Three wrong codes
  block that address for 10 minutes.
- **Devices** tab: per computer what it may do, remove or block it (its connection
  drops at once), *Disconnect all*, and a list of security events.
- Received files stay in their own folder (no `..`, drive letters or overwriting),
  are never opened by themselves and are removed after a day.

The design is in [`net.py`](net.py) and tested in [`selftest.py`](selftest.py)
(pairing, wrong codes, man in the middle, replay, tampering, revocation). It has not
had an independent audit.

## Build

```sh
./build_mac.sh          # Mac:     dist/mouseshare-<version>-mac.dmg   (brew install python@3.13 python-tk@3.13)
build_windows.bat       # Windows: dist\mouseshare-<version>-windows-setup.exe
./build_linux.sh        # Linux:   dist/mouseshare-<version>-linux-amd64.deb
python selftest.py      # tests
```

GitHub Actions builds all three and publishes a release for every `v*` tag
([`.github/workflows/build.yml`](.github/workflows/build.yml)). Optional secrets:
`MAC_SIGN_P12` / `MAC_SIGN_PASSWORD` (a fixed signing certificate, so macOS keeps its
permissions across updates) and `UPDATE_TOKEN` (only needed while the repository is private).

| File | What it does |
|---|---|
| `app.py` | the app: window, tray, settings |
| `mouseshare.py` | the engine; also a command-line tool (`python mouseshare.py server` / `client`) |
| `geometry.py` | screen edges with several computers and monitors |
| `plat_mac.py`, `plat_win.py`, `plat_linux.py` | mouse, keyboard, clipboard per system |
| `net.py`, `link.py` | encrypted connection, priorities, clipboard and file transfer |
| `discovery.py` | finding each other on the network |
| `session.py` | locking and waking together |
| `elevate.py` | Windows: running with administrator rights without a prompt |
| `i18n.py` | translations (the Dutch text is the key) |
| `updater.py` | updates from GitHub Releases |

## License

[MIT](LICENSE)

---

## Nederlands

**Eén muis en toetsenbord voor al je computers.** Beweeg de muis over de rand van het
scherm en hij gaat verder op de volgende computer, met het toetsenbord erbij. Kopieer op
de ene, plak op de andere. Mac, Windows en Linux; gratis en open source.

**Installeren:** download per computer het installatiebestand uit de
[nieuwste release](../../releases/latest). Op de Mac: open de `.dmg` en sleep mouseshare
naar Programma's (zegt macOS *niet geopend*: *Systeeminstellingen → Privacy en
beveiliging → Toch openen*). Op Windows: start de setup (SmartScreen: *Meer informatie →
Toch uitvoeren*). Op Linux: `sudo apt install ./mouseshare-<versie>-linux-amd64.deb` en
kies *Ubuntu on Xorg* bij het inloggen.

**Gebruiken:** start mouseshare op elke computer. De eerste keer toont elke andere
computer een **code van 6 cijfers**: typ die in op de computer met de muis. Sleep op de computer met de muis elke computer bij *Schermindeling*
naar de kant waar hij echt staat. **Ctrl+Alt+Shift+L** springt langs alle schermen.
