<p align="center"><img src="Images/icon.png" width="128" alt="FT-991A Companion icon"></p>

# FT-991A Companion

Tools for operating a Yaesu FT-991A from another computer over a network such as
[Tailscale](https://tailscale.com), or from the same computer:

- **`ft991a-companion.py`** is the control panel: the radio's controls, functions and menu, its sound, a CW window with
  logging, knobs, and a TCI server for other programs.
- **`audio-bridge.py`** is a UDP audio bridge that carries the radio's USB audio and your transmit audio.
- **`keying-daemon.py`** keys CW at the radio, with the timing of your key or paddles kept exactly.

| Radio tab | CW window |
| --- | --- |
| ![Radio tab](Images/companion-radio.png) | ![CW window](Images/companion-cw.png) |

| Function tab | Menu tab |
| --- | --- |
| ![Function tab](Images/companion-function.png) | ![Menu tab](Images/companion-menu.png) |

The screenshots were taken against the simulated radio in this repository.

**Version 2.0 is a new program, made with Qt 6 in the style of K3panel.** It replaces
`ft991a-panel.py` (1.0 to 1.9), which is in the repository's history and in the 1.9.0 release, and it takes over that
program's settings the first time. Not there yet, of what 1.9 has: the calibration of the power and SWR meters (one made in 1.9 is
kept), **Copy report**, and a radio whose sound card is on this computer.

## What it does

**Radio tab**

- VFO A and B. Click a digit and tune it with the wheel or the arrow keys, type a frequency, or pick a **Band**: it goes
  to the last frequency and mode that you used there. The VFO that transmits is light blue, and dark blue while it does.
  Copy, swap, split, RIT and XIT.
- Mode, bandwidth, AGC, preamp, attenuator, RF gain, the noise blanker, the auto notch and the radio's DNR.
- **Spot**: a tone at the radio's CW pitch, to tune a signal to.
- S meter, power, ALC and SWR, and the levels of the sound in both directions.
- **PTT** (the space bar does the same) with a time-out, the power, and the antenna tuner: green in line, yellow bypassed.
- **Mute**: the radio is not played here, while FreeDV and other TCI programs still get its sound.
- **SSNR**, a noise reduction on this computer, in what you hear. **Calibrate** tunes to a quiet frequency nearby, learns
  the noise, and comes back.
- The window is never higher than the screen: on a low one the tabs scroll.

**Function tab**: the radio's front-panel functions in five pages (Receive, Noise, Transmit, CW, FM etc). A change made
on the radio appears here, and what the radio does not answer in its present mode is greyed out. VOX asks first.

**Menu tab**: all 153 items of the radio's menu, in 18 sections. A change is read back, nothing is written while the radio
transmits, and the risky items (CAT RATE, REF FREQ ADJ ...) ask first.

**Audio tab**: the sound devices, the bridge, the codec (PCM or Opus), the jitter buffer, and a receive filter for each kind
of mode. The filter and SSNR are never used on what TCI programs get.

**Knobs tab**: a Contour ShuttleXpress and a Griffin PowerMate, for VFO A and B, RIT and XIT, CW speed, bandwidth and volume.

**Bridge tab**: a TCI server (port 40003). WSJT-Z, Subspace, FreeDV and other TCI programs control the radio and get and send
its sound through it, with no serial ports and no virtual audio cables.

**Server tab**: the connection to the radio, its power switch, and the log.

**CW window**: macros in named profiles, on a grid and on F1 to F12, serial numbers, a line to type in, a key or paddles, and
logging: an ADIF file, a logging program over UDP (as WSJT-X does) and N3FJP programs. The report follows the mode.

It talks to the radio through a raw CAT connection (for example [ser2net](https://github.com/cminyard/ser2net)) or through
Hamlib's `rigctld`. Some features, such as the bandwidth, RIT and XIT, the radio's power switch, and the Function and Menu
tabs, need the raw CAT connection.

## Quick start

On the radio's computer, make the radio's CAT port reachable (ser2net for raw CAT, or `rigctld`)
and start the audio bridge:

```
python3 audio-bridge.py list          # shows the audio devices
python3 audio-bridge.py server --bind YOUR-TAILSCALE-ADDRESS \
    --in-dev "<radio capture device>" --out-dev "<radio playback device>" --wait
```

`audio-bridge.service` runs the same thing in the background as a systemd user service. Add
`--pin-volumes 100` to keep the PulseAudio / PipeWire volumes of the radio's sound card, and of the
bridge's own streams, from being turned down (every correction is logged). The radio's playback volume
carries your transmit audio, so it sets the transmit drive and the ALC. If it should stand at a different
level from the rest, add `--pin-playback 45` (45 is only an example): it pins that one volume at its own
percentage, and `--pin-volumes 100` keeps everything else at 100. Do not use a lower `--pin-volumes` for
this, because it would also lower the bridge's own streams and the transmit audio would be attenuated twice.

On the operating computer:

```
pip install -r requirements.txt      # PyQt6, sounddevice, numpy and a few more
python3 ft991a-companion.py --host YOUR-RADIO-COMPUTER --port 9000 --backend cat
```

To try the panel without a radio:

```
python3 fake-ft991a.py --port 4533 --demo
python3 ft991a-companion.py --host 127.0.0.1 --port 4533 --backend cat
```

On Linux also `sudo apt install libportaudio2`. On Windows, put a 64-bit `opus.dll` next to `ft991a-companion.py` to use
Opus. The settings are in `~/.ft991a-companion.json`.

## Installers (no Python needed)

Ready-to-run versions are built by GitHub's own machines, because each can only be built on its own
system. They are on the **Releases** page of this repository, with the version in the file names:

- macOS 13 or later: `ft-991a-apple-silicon-<version>.dmg` and `ft-991a-intel-<version>.dmg`.
- Windows: `FT-991A-Companion-Setup-<version>.exe` (installer) and `FT-991A-Companion-<version>.exe`
  (program on its own).
- Linux (x86_64, Mint 21 or Ubuntu 22.04 and later): `ft-991a-linux-x86_64-<version>.tar.gz`. Unpack it and start
  `FT-991A-Companion`. It needs `libportaudio2`.

**To make a release** (the maintainer, as in k3panel): work on the branch `dev`, and then

```
sh release.sh 2.0.1
```

It sets the version, commits what is pending, and pushes `dev` and `main`. GitHub builds the installers and publishes them.
If a build fails, nothing is published. To only build, choose **Build installers** and **Run workflow** on the **Actions**
tab; the files are then on the page of that run.

The `MacOS/` and `Windows/` folders have a README each with the details, including how to get past
the first-start warnings from macOS and Windows (the apps are not signed). Every build checks itself
before it is published: the program starts and reports whether Qt, numpy, the sound library, Opus and the
rest are really inside it, and the build stops if the program is not the version in `ft991a-companion.py`.

You can also build on your own computer: `bash packaging/build-macos.sh`, `bash packaging/build-linux.sh` or
`packaging\build-windows.bat`.

## Files

| File | Runs on | What it is |
| --- | --- | --- |
| `ft991a-companion.py` | the operating computer | The control panel. It needs the `ft991*.py` files beside it. |
| `ft991main.py`, `ft991tabs.py`, `ft991cwwin.py`, `ft991widgets.py` | | Its windows: the main one, the Function and Menu tabs, the CW window, and what they share. |
| `ft991cat.py`, `ft991audio.py`, `ft991link.py`, `ft991cw.py`, `ft991tci.py`, `ft991knobs.py`, `ft991log.py`, `ft991about.py` | | The radio, the sound, CW keying, TCI, the knobs, logging, and the licence and self-test. |
| `audio-bridge.py` | the radio's computer | The UDP audio bridge: `server`, `client` and `list` modes, PCM or Opus. |
| `audio-bridge-gui.py` | either | A window for the bridge. It needs `audio-bridge.py` in the same folder. |
| `audio-bridge.service` | the radio's computer | systemd user service that runs the bridge server in the background. |
| `keying-daemon.py` | the radio's computer | Keys the radio through a serial port's DTR line from far away, with the timing of timestamped key events kept by a jitter buffer. It also understands cwdaemon's text commands. Needs `pyserial`. |
| `keying-daemon.service` | the radio's computer | systemd user service that runs the keying daemon. |
| `tests/` | any | Tests, with simulated radios. They touch no real one. |
| `radio-power.sh` | the radio's computer | Switches the radio on or off over its CAT port. |
| `freedv-guard.sh` | the radio's computer | Keeps FreeDV's audio device settings from being overwritten. |
| `rigtest.sh`, `nettest.sh` | the radio's computer | Diagnostics for `rigctld` and Hamlib's network client. They never key the transmitter. |
| `fake-ft991a.py` | any | A simulated FT-991A for the raw CAT connection. |
| `fake-rigctld.py` | any | A simulated `rigctld`. |
| `Contributions/` | | `opus.dll`, a 64-bit build of the Opus codec library (libopus 1.6.1) for Windows, with its readme. The Windows program and installer use it. |
| `packaging/` | | The recipe, build scripts and icons (`packaging/icons/`) for the macOS, Windows and Linux builds. The version number lives in `ft991a-companion.py`. |
| `.github/workflows/build.yml` | GitHub | Builds the installers. |
| `LICENSE`, `NOTICE.md`, `THIRD-PARTY-LICENSES.txt` | | The GNU General Public License, the credits, and the licences of the software that the installers include. |
| `MacOS/`, `Windows/` | | A README for each installer. The installers themselves are on the Releases page. |

The server and the panel speak the same audio protocol, so either can be updated on its own.

## Keying CW from the panel

The CW window can send text (through `cwdaemon`, or through `keying-daemon.py`, which understands the same
text commands) and can key the radio from a key or paddles, with the timing kept exactly. Both need a small
program on **the radio's computer** that owns the radio's **second USB serial port**.

**One program owns that port: `keying-daemon.py` replaces `cwdaemon`; do not run both.** They conflict over the
serial port and over UDP port 6789. `keying-daemon.py` answers cwdaemon's text commands on port 6789, so the CW
window's text box works unchanged, and it also takes timestamped key events on port 6790.

1. **Stop cwdaemon:** `sudo systemctl stop cwdaemon` or `sudo pkill cwdaemon`.
2. **Let your user open the serial port, so that nothing needs `sudo`:**
   `sudo usermod -aG dialout $USER`, then log out and in again. Check with `ls -l /dev/ttyUSB1` and `groups`.
   Use the stable name from `ls /dev/serial/by-id` for the port.
3. **On the radio:** menu **060 PC KEYING = DTR**, menu **012 KEYER TYPE = OFF** (the radio's own keyer would
   answer a held key line with a string of dits), menu 033 CAT RTS = DISABLE, and a CW mode (CW-U or CW-L).
4. **Install and start the daemon** on the radio's computer (`pip install pyserial`):
   `python3 keying-daemon.py --device /dev/serial/by-id/YOUR-PORT --bind YOUR-TAILSCALE-ADDRESS --verbose`
   (`--verbose` prints every key change and who asked for it; `keying-daemon.service` runs it in the
   background). It says what is wrong, and stops, if the serial port or a UDP port is already in use.
   Try it first without the radio: add `--null` instead of `--device`.
5. **In the CW window, on its Settings tab:** type the radio's computer in the address box if it is another one than the
   panel's (the text port stays 6789 and the daemon port 6790), and choose your key or paddles. It connects by itself, also
   when you plug it in later. Try the **Test key** on a dummy load.

**Keys and paddles.** A HaliKey MIDI works as paddles (iambic A or B, with a dit memory) or as a straight key. A **Vail
adapter** runs its own keyer, and is set up by the panel: mode, speed, pitch and swap. A **Vail Audio adapter** also makes
its own sidetone. **Monitor** shows what the device sends, and keys nothing.

**The radio's own sidetone** sounds at the radio. The Function tab has a **Monitor level (MONI)** slider on its CW page: 0
silences it; raise it again for SSB.

**CW-U or CW-L.** In CW-L (reverse) the pitch rises as you tune up, on every band; in CW-U it falls.

**python-rtmidi runs in a separate helper process**, because it is a native library that can crash the program it runs in (it
did, on a Mac with Python 3.14). If the helper dies, the key is let go and the panel carries on. If MIDI will not work on
your Python, use 3.12 or 3.13, or the installer.

**If the radio sends a string of dits**, run the daemon with `--verbose`. If it prints `key DOWN` and `key up`
again and again, the cause is on the panel's side: choose no key, and use Monitor to check the device. If it prints
nothing while the radio sends dits, the radio's own keyer is answering the line: set menu 012 KEYER TYPE to OFF.

## Safety

- The panel can transmit (PTT, and the tuner's tuning carrier) and it changes radio settings.
  Try everything on a dummy load first.
- Keep the radio's own transmit time-out enabled (menu 036 TX TOT).
- Neither the bridge nor a ser2net or `rigctld` port has a password. Bind them to a private
  network such as Tailscale, and never expose them to the internet.

## Status

Version 2.0.0 (see `CHANGELOG.md`). It is developed against the simulators in this
repository. The maintainer uses a real FT-991A over ser2net from macOS and Linux. Please open an issue with what the log on
the Server tab says if something misbehaves.

## Documentation

Each program describes its options in its header comments and with `--help`. A full user manual
(setting up each program, every control, troubleshooting and known issues) is in `Documentation/`; it
describes 1.9, and has not been brought up to 2.0 yet.

## License

FT-991A Companion is free software under the **GNU General Public License, version 3 or later**
(GPL-3.0-or-later). See `LICENSE` for the text and `NOTICE.md` for the credits. The installers
contain other software under its own licences, listed in `THIRD-PARTY-LICENSES.txt`. Every packaged
program has these three files inside it: run it with `--license` (or `--save-license FOLDER` to copy
them out).

Versions before 1.1.0 were released under the MIT License, and a copy of one of those that you already
have stays under it.

The source of every version is in this repository. Each release is tagged with its version number,
and the tag holds the source that was built into that release's installers.
