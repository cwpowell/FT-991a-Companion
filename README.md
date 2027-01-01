<p align="center"><img src="Images/icon.png" width="128" alt="FT-991A Companion icon"></p>

# FT-991A Companion

Tools for operating a Yaesu FT-991A from another computer over a network such as
[Tailscale](https://tailscale.com), or from the same computer:

- **`ft991a-panel.py`** is a compact control panel with a **Radio** tab, an **Audio** tab, a
  **Filter** tab, a **Function** tab and a **Menu** tab.
- **`audio-bridge.py`** is a UDP audio bridge that carries the radio's USB audio and your
  transmit audio, for voice and for [FreeDV](https://freedv.org).

| Radio tab | Audio tab |
| --- | --- |
| ![Radio tab](Images/panel-radio.png) | ![Audio tab](Images/panel-audio.png) |

| Function tab | Menu tab |
| --- | --- |
| ![Function tab](Images/panel-function.png) | ![Menu tab](Images/panel-menu.png) |

The screenshots were taken against the simulated radio in this repository.

## The Qt 6 version (being built)

`ft991a-companion.py` will replace `ft991a-panel.py`, in the style of K3panel. So far it has the Radio, Audio,
Knobs (ShuttleXpress, PowerMate), Bridge (TCI) and Server tabs and the CW window. Try it with `pip install PyQt6 hidapi` and `python3 ft991a-companion.py`. Its settings are copied from the panel's the
first time and then kept apart, in `~/.ft991a-companion.json`. Use one of the two programs at a time.

## What the panel does

**Radio tab**

- VFO A and VFO B side by side. Tune digit by digit with the mouse wheel, type a frequency, or pick
  a **Band**: it goes to the last frequency and mode you used on that band (the panel remembers
  them). Split on and off, and a VFO swap.
- Mode, an FM / C4FM toggle for VHF and UHF, a bandwidth slider, AGC (off, fast, mid, slow, auto),
  power, the internal antenna tuner (in line, and a tune button). A light beside the ATU button is
  green when the tuner is off, yellow when it is in line, and flashes while it tunes.
- Push-to-talk, just above the log so that it is on every tab: click once to transmit and click
  again to stop, or press the space bar. It has a time-out and lets go when the connection drops or
  the panel closes.
- Switch the radio on and off remotely.
- S meter, power, SWR and ALC meters, with calibration. The ALC meter is on the radio's own scale
  (green to 25%, orange to 50%, red above). Meters for the audio from the radio and for your
  microphone sit beside them.
- Mic level and Volume sliders. These are software levels on your computer, and the radio's own
  volume and menu settings are never changed.
- **Noise reduction**: a check box, a level from 1 to 20 and an **Auto-calibrate** button. It is
  spectral subtraction on the audio that goes to your speakers (the cable that FreeDV reads is never
  touched). Auto-calibrate retunes to a quiet frequency beside yours, learns the noise there, and
  retunes back; PTT and Tune are refused while it is away. Needs numpy.
- A **Hide log** button, for a shorter window.

**Filter tab**

- A band-pass filter on the receive audio you listen to, with a **low cut** and a **high cut** for each kind of
  mode: SSB (default 100 Hz to 3 kHz), CW (400 to 800 Hz), AM (100 Hz to 5 kHz, and it opens to 10 kHz for a
  strong broadcast), FM and Data (both off by default). The settings for the radio's present mode are used, and they
  change by themselves when the mode changes (the mode in use is marked with ▸). Each mode has an **On** box, and
  **Defaults** puts them all back. It cuts the hiss above the voice or the CW note without touching what you want
  to hear.
- It is never used on the cable that FreeDV or WSJT-X reads, only on what goes to your speakers or headphones.
- It is a sharp linear-phase filter (edges about 100 Hz wide, about 70 dB down outside them), so it does not colour
  the audio; moving a slider never clicks. It adds a fixed 21 ms of delay, on or off. Needs numpy, and works while
  the audio runs.

**Function tab**

- The radio's front-panel functions in five small pages: **Receive** (preamp, attenuator, RF gain,
  squelch, contour, audio peak filter), **Noise** (noise blanker, the radio's own DNR noise
  reduction, auto and manual notch), **Transmit** (speech processor, mic equalizer, mic gain,
  monitor, VOX), **CW** (keyer, break-in, speed, pitch, delay, CW spot, and the monitor level, MONI, which sets the radio's own sidetone) and **FM etc** (repeater
  shift, CTCSS tone, dial lock, fast step).
- It reads the page that is showing, so a change made on the radio appears here. Every change is
  read back, a function the radio does not answer in its present mode is greyed out, VOX asks
  before it is turned on, and the mouse wheel never changes a setting. It needs the raw CAT
  connection.

**CW window** (the **CW window** button beside the log, on every tab)

- A separate window, which remembers where it was, with a text box, a speed, your call and theirs, and
  five macros (`[MYCALL]` and `[CALL]` are filled in). [cwdaemon](https://github.com/acerion/cwdaemon),
  running on the radio's computer, sends the Morse, so the network cannot spoil the timing. The panel
  tells you when a message has finished, **Abort** stops it at once, and **Zero in** starts the radio's CW
  auto zero-in. It refuses unless the radio is in a CW mode and not transmitting. A **Key** row (**Arm**, and a
  **Test key** that you hold like a straight key) sends key-down and key-up to `keying-daemon.py` on the
  radio's computer, which keeps their timing exactly. A **MIDI key or paddles** box adds a keyer:
  a HaliKey MIDI straight key or paddles, with iambic A or B, a dit memory, a sidetone with a volume of its own (played on the computer's default sound output), or
  a **Vail adapter** (or **Vail Audio adapter**), which runs its own keyer and, on the Vail Audio, its own sidetone; and
  a **SPOT** button that holds the tone so that you can tune a signal to its pitch. Its iambic logic and its MIDI
  input handling come from W7DA's K4-Companion (see `NOTICE.md`).

**Menu tab**

- All 153 items of the radio's menu, in 18 sections, read from the radio and changeable: check
  boxes, pull-downs, sliders and entry fields as each item needs. Every change is read back, nothing
  is written while transmitting, and a few risky items (CAT RATE, REF FREQ ADJ ...) ask first.
  It needs the raw CAT connection.

**Audio tab**

- FreeDV-style routing: radio to computer, computer to speaker, mic to computer, computer to radio.
- **Local radio**: the radio's sound card is on this computer.
  **Remote radio**: the bridge on the server carries the audio over the network.
- Virtual cables (BlackHole on macOS, VB-Cable on Windows) let FreeDV share the audio, or choose
  "direct" to connect the network straight to your speakers and microphone.
- PCM or Opus, with the bridge's own options under Advanced, plus level meters and statistics
  that show where the audio stops if you hear nothing. The status line includes the radio's ALC, and
  says so when your audio is sent but is not reaching the radio.
- **Audio delay** (the button beside Calibration on the Radio tab, with the same Jitter box on the Audio tab):
  choppy or dropping out? Raise the **Jitter**, and the audio has more margin against a bumpy network, at the cost
  of delay; too much delay? Lower it. It changes what you hear at once, while the audio runs, and the line below
  says how much audio is queued and how many dropouts there were in the last minute. **Buffer** (Low, Medium or
  High) is the sound device's own buffer: Low is the least delay, High the safest and the default, and a change
  waits for **Restart audio**. Both settings affect only the audio you hear; the audio you send is buffered by the
  bridge on the server, which has its own `--jitter` option.
- A **Copy report** button puts the settings, status and log on the clipboard (IP addresses hidden)
  to paste into a bug report.

The panel talks to the radio through a raw CAT connection (for example
[ser2net](https://github.com/cminyard/ser2net)) or through Hamlib's `rigctld`. Some features, such
as the bandwidth slider, VFO B, remote power on and off, and the Function and Menu tabs, need the
raw CAT connection.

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
pip install sounddevice      # for the Audio tab
pip install numpy            # optional, for noise reduction
pip install opuslib          # optional, for Opus (also needs the Opus library)
python3 ft991a-panel.py --host YOUR-RADIO-COMPUTER --port 9000 --backend cat
```

To try the panel without a radio:

```
python3 fake-ft991a.py --port 4533 --demo
python3 ft991a-panel.py --host 127.0.0.1 --port 4533 --backend cat
```

The panel needs only Python 3 and tkinter. The Audio tab also needs `sounddevice`
and the noise reduction needs numpy (without it that one feature is greyed out). On Windows,
put a 64-bit `opus.dll` next to `ft991a-panel.py` to use Opus. The panel remembers its settings in
`~/.ft991a-panel.json`.

## Installers (no Python needed)

Ready-to-run versions are built by GitHub's own machines, because a Mac app can only be built on a
Mac and a Windows program only on Windows. They are on the **Releases** page of this repository,
with the version in the file names:

- macOS: `ft-991a-apple-silicon-<version>.dmg` and `ft-991a-intel-<version>.dmg`.
- Windows: `FT-991A-Panel-Setup-<version>.exe` (installer) and `FT-991A-Panel-<version>.exe`
  (program on its own).

To make a new build, open the **Actions** tab, choose **Build installers** and click **Run
workflow**, leaving the Version box empty (the version is the one in `ft991a-panel.py`). The
finished files are attached to a draft release; publish it to put them on the Releases page.

The `MacOS/` and `Windows/` folders have a README each with the details, including how to get past
the first-start warnings from macOS and Windows (the apps are not signed). Every build checks itself
before it is published: the program starts and reports whether Tk, numpy, the sound library and Opus
are really inside it, and the build stops if the program is not the version in `ft991a-panel.py`.

You can also build on your own computer: `bash packaging/build-macos.sh` or
`packaging\build-windows.bat`.

## Files

| File | Runs on | What it is |
| --- | --- | --- |
| `ft991a-panel.py` | the operating computer | The control panel. It is one self-contained file and includes the client side of the audio engine. |
| `audio-bridge.py` | the radio's computer | The UDP audio bridge: `server`, `client` and `list` modes, PCM or Opus. |
| `audio-bridge-gui.py` | either | A window for the bridge. It needs `audio-bridge.py` in the same folder. |
| `audio-bridge.service` | the radio's computer | systemd user service that runs the bridge server in the background. |
| `keying-daemon.py` | the radio's computer | Keys the radio through a serial port's DTR line from far away, with the timing of timestamped key events kept by a jitter buffer. It also understands cwdaemon's text commands. Needs `pyserial`. Not used by the panel yet. |
| `keying-daemon.service` | the radio's computer | systemd user service that runs the keying daemon. |
| `tests/test-keying-daemon.py` | any | Tests for the keying daemon. They touch no radio. |
| `tests/test-keyer.py`, `tests/test-keyer-chain.py` | any | Tests for the keyer, alone and through the real sender into the keying daemon. They touch no radio. |
| `radio-power.sh` | the radio's computer | Switches the radio on or off over its CAT port. |
| `freedv-guard.sh` | the radio's computer | Keeps FreeDV's audio device settings from being overwritten. |
| `rigtest.sh`, `nettest.sh` | the radio's computer | Diagnostics for `rigctld` and Hamlib's network client. They never key the transmitter. |
| `udpseq.py` | both ends | UDP packet-loss tester that sends packets the way the bridge does. |
| `wavstat.py` | any | Summarises a bridge debug WAV file: level, continuity and tone frequency. |
| `fake-ft991a.py` | any | A simulated FT-991A for the raw CAT connection. |
| `fake-rigctld.py` | any | A simulated `rigctld`. |
| `fake-cwdaemon.py` | any | A simulated `cwdaemon`, to try the Keyboard page without a radio. |
| `Contributions/` | | `opus.dll`, a 64-bit build of the Opus codec library (libopus 1.6.1) for Windows, with its readme. The Windows program and installer use it. |
| `packaging/` | | The recipe, build scripts and icons (`packaging/icons/`) for the macOS and Windows installers. The version number lives in `ft991a-panel.py`. |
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
5. **In the CW window:** type the radio's computer in the address box (the text port stays 6789 and the
   daemon port 6790), tick **Arm**, and try the **Test key** on a dummy load.

**The HaliKey MIDI.** In the **MIDI key or paddles** box choose **HaliKey paddles** (iambic A or B) or
**HaliKey straight key**, pick its port (**Refresh** looks again, and the HaliKey is chosen for you when it is
there), then tick **Arm**. A HaliKey sends notes 20 (dit) and 21 (dah) and puts its own timing in the messages,
which the panel uses. **Swap paddles** exchanges dit and dah. (Serial keys were tried and removed in 1.6.0.)

**The Vail adapter and the Vail Audio adapter.** Choose **Vail adapter**, pick its port (a Vail port is chosen for
you when it is there; a plain Vail adapter's port may be named after its board, `QT Py M0`), choose one of the
adapter's own keyer modes in **Mode** (straight key, bug, electric bug, single dot, Ultimatic, plain iambic, iambic A
or B, keyahead), then tick **Arm**. The adapter keys itself and sends its keyed output as MIDI notes 0, 1 and 2; the
panel passes each key-down and key-up straight to the keying daemon, as it does for a straight key. When armed, the
panel sets the adapter up over its MIDI output, the way W7DA's K4-Companion and K3panel do: MIDI mode, the keyer
mode, the **Speed**, the **Pitch Hz** and **Swap paddles**, and the speed, pitch, swap and **Volume** are sent again
the moment you change them. A **Vail Audio adapter** (its port name has "Vail Audio") takes the pitch exactly and
makes its own sidetone at once, so the panel's tone stays quiet while it keys and **Volume** sets the adapter's
sidetone level instead; other Vail adapters take the pitch to the nearest semitone and you hear the panel's tone.
The dit memory is not used (the adapter's keyer has its own). Passthrough mode is not offered. If the adapter's
MIDI output cannot be opened, it still keys, with the settings it already has, and the log says so.
- **Changing anything while armed** (the device, the port, the mode, the dit memory) re-opens the device at once;
  the status line names what is armed, for example `HaliKey paddles on HaliKey MIDI: Iambic B`.
- **Volume** is the sidetone's own volume (0 silences it), and **Pitch Hz** its pitch. **SPOT** holds the tone on,
  so that you can tune the radio until the signal you hear matches it; it also asks the radio for its CW pitch and
  uses that, so that matching the tone matches the radio's filter. Press SPOT again to stop it.
- **What you type and the macros are heard at the panel** as a sidetone, with the keying's timing, and Abort stops it.
- **More** shows or hides what is below it: the **Monitor** button (it shows the notes the HaliKey sends when you
  press it, and keys nothing) and the notes at the bottom. It is remembered, and starts hidden.
- **The radio's own sidetone** sounds at the radio, and the radio's **MONI** setting controls it there. The Function
  tab has a **Monitor level (MONI)** slider on its CW page (and on the Transmit page): set it to 0 to silence the
  radio's sidetone, and raise it again for SSB. (Tested on a real FT-991A.)
- **If a HaliKey shows events in the Monitor but nothing keys,** the radio must be in a CW mode, and the status
  line says "Not keyed: ..." and why. **If there is no tone,** it needs the `sounddevice` package (and, on Linux,
  `libportaudio2`).

**The HaliKey needs python-rtmidi, which runs in a separate helper process.** python-rtmidi is a native library
that can crash the program it runs in (it did, on a Mac with Python 3.14), so the panel never loads it: it starts
itself as a helper to do all the MIDI work and talks to it over a socket on the same computer. If the helper dies,
the key is let go, the window says why, and the panel carries on; disarm and arm again to start a new one. If
MIDI will not work on your Python, use Python 3.12 or 3.13, or the installer (built with 3.12): for example
`python3.12 -m venv ~/ft991a-venv`, then `~/ft991a-venv/bin/pip install numpy sounddevice opuslib python-rtmidi`,
then `~/ft991a-venv/bin/python ft991a-panel.py`. While you key, the meters are polled faster and hold their
peaks for a moment.

**Starting up.** When the program opens it connects to the radio at the last server you used, and then starts the
audio there too, if you have set the audio up before. Neither shows a dialog if it cannot: the log says why, and the
Connect and Start audio buttons work as always. If the radio is off, the connection still comes up, and the **Power
on** button can start it. To turn this off, set `"auto_connect": false` in `~/.ft991a-panel.json`.

**If the radio sends a string of dits**, run the daemon with `--verbose`. If it prints `key DOWN` and `key up`
again and again, the cause is on the panel's side: disarm, and use Monitor to check the device. If it prints
nothing while the radio sends dits, the radio's own keyer is answering the line: set menu 012 KEYER TYPE to OFF.

## Safety

- The panel can transmit (PTT, and the tuner's tuning carrier) and it changes radio settings.
  Try everything on a dummy load first.
- Keep the radio's own transmit time-out enabled (menu 036 TX TOT).
- Neither the bridge nor a ser2net or `rigctld` port has a password. Bind them to a private
  network such as Tailscale, and never expose them to the internet.

## Status

Version 1.9.0 (see `CHANGELOG.md`).

Developed against the simulators in this repository, and used by the maintainer with a real FT-991A over
ser2net from macOS and Linux: the control panel, remote power on and off, push-to-talk, audio in both
directions with PCM and Opus, and the local-radio audio mode. The Function tab, the Band pull-down and
the noise reduction have also been tested and seem to function within normal operating parameters. The
CW window has been used on a real radio with a HaliKey MIDI (iambic and straight key); the text path was
also tried against the real `cwdaemon`, and the rest against simulated devices.

**Windows** has been tested for basic operation: the network audio needs no extra software (choose
"(direct)" for the radio ends), and the radio and the audio reconnect by themselves when the program
starts. The CW sidetone has noticeably more delay there than on a Mac. It plays through Windows' older
MME audio interface, which adds delay, and it affects only the tone you hear while keying (the keying is
timed by the daemon on the radio's computer). Opus on Windows has not been tested. Please open an issue
with the log and the status text from the Audio tab if something misbehaves.

## Documentation

Each program describes its options in its header comments and with `--help`. A full user manual
(setting up each program, every control, troubleshooting and known issues) is in `Documentation/`.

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
