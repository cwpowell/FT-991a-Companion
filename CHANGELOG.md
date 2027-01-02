# Changelog

## Unreleased

- **Mute**, beside Vol on the Radio tab: the radio is not played on this computer, as when you listen to it in FreeDV. Programs
  on TCI still get its sound, and the meters, Spot and the CW sidetone go on. It is kept when you quit.

## 2.0.2

- **The CW button opened the CW window only if it was tapped very quickly.** It works with any click now, and also brings the
  window back when it is minimized.

## 2.0.0

The panel has moved to Qt 6, to look and work like K3panel: `ft991a-companion.py` replaces `ft991a-panel.py`.

- **`ft991a-panel.py` is gone**, with the old copy of it in `ft991a-remote/`, its tests and its screenshots. They are in
  the repository's history and in 1.9.0. Its settings are still taken over. Not in the new program yet: meter calibration
  (an old one is kept), Copy report, and a radio whose sound card is on this computer.
- **The Function and Menu tabs** (`ft991tabs.py`): the radio's functions in five pages, and all 153 items of its menu.
- **The window fits the screen.** The Radio tab is lower, on a low screen the tabs scroll, and the window stays above the Dock.
  It opens where and as large as you left it.
- Call signs are in capitals as you type them.
- **QLog looks a call up when you leave the Call box**: name, QTH and earlier contacts. Without a grid it does that only for
  a program with WRITELOG in its name, so that is added to ours (a switch in the logging setup).
- **SSNR works again at once after you transmit**, in less than 0.1 s. When it was not calibrated it took the silence for the
  noise, and let the noise through at full strength for a second and a half afterwards.
- **Spot and macros no longer make the radio's sound tick** on a Mac. Their tone had a stream of its own, and every stream there sets the
  buffer of the whole sound device, to 1.3 ms in this case, until the audio was restarted. It is now mixed into the radio's
  sound. The sidetone of a key or paddles, which needs its own, leaves the buffer at the device's usual 11 ms.
- **Spot is on the Radio tab too**, the RF gain reads 0 to 100%, and the antenna tuner's button is yellow when it is bypassed.
- **`release.sh`** makes a release, as in k3panel: GitHub builds and publishes what is pushed to `main` with a new version.
- **Installers** (`packaging/`): now of `ft991a-companion.py`, with Qt. The Windows one replaces FT-991A Panel. New: a program
  for Linux (`packaging/build-linux.sh`). On a Mac it needs macOS 13 or later. New test: `tests/test-qt-tabs.py`.

- **New: `ft991a-companion.py`, laid out as K3panel** (`ft991main.py`). The Radio tab has both VFOs, mode, bandwidth,
  band, AGC, split, the meters, PTT, the antenna tuner, power, and the radio's preamp, attenuator, noise blanker, DNR
  and notch. The Audio tab has the sound devices, the bridge and the receive filter. Connect starts the radio and its
  sound together. It needs PyQt6. New tests: `tests/test-qt-main.py`, `tests/test-qt-cw.py`.
- **K3panel's CW window** (`ft991cwwin.py`): a grid of macros in named profiles, F1 to F12, serial numbers with cut
  numbers, and CW, Edit and Settings tabs. The keying is the same as before, through cwdaemon or `keying-daemon.py`.
  There is no Arm: the key or paddles that you choose connect by themselves, also when they are plugged in later.
- **PTT that is switched off and at once on again stays on.** In 1.9 the second "off", sent for safety 0.15 s after the
  first, could still end the new transmission.
- **Contour ShuttleXpress and Griffin PowerMate**, on a Knobs tab, as in K3panel (`ft991knobs.py`). They tune VFO A and B,
  RIT and XIT, and set the CW speed, the bandwidth and the volume. They need hidapi (on Linux the PowerMate needs evdev).
- **RIT and XIT**, by the radio's clarifier. They need the Raw CAT connection.
- **SSNR**, the panel's noise reduction, with its level and Calibrate, on the Radio tab. What it learned is kept when the
  audio restarts, and it says when the mode has changed since.
- **Logging**, in the CW window, as in K3panel (`ft991log.py`): an ADIF file, a logging program over UDP (as WSJT-X does)
  and N3FJP programs, by the Log button or `<LOG>` in a macro. The report goes with the mode, 59 by voice and 599 in CW
  and data, and one that you type is kept. SSB is logged with its sideband, USB or LSB, as the submode. The frequency logged is the transmit one, in split and with XIT too. A macro
  profile can have a log file of its own. New test: `tests/test-qt-log.py`.
- **The VFO displays** show no zeros in front. The VFO that transmits is light blue, and dark blue while it does.
- **The TCI server**, on a Bridge tab, as in K3panel, for WSJT-Z, Subspace, FreeDV and other programs. It is the one of
  1.9, on the same port, 40003. New test: `tests/test-qt-tci.py`.
- **TCI:**
  - **A band change from a program keeps data and CW modes** (voice takes the band's own sideband, unless the program
    asks for one). The radio brings back the mode last used on that band, and a program
    that then asked for the data mode it had been in was not obeyed, which left the radio in plain USB or LSB.
  - A program can transmit when no microphone is chosen.
  - A program that connects before the radio has answered is told that it is not ready, and not that it is on 0 Hz.
  - A program that asks for CW leaves CW-L as it is, and likewise AM-N, FM-N and C4FM.
  - PTT, Tune or CW that starts right after a program stops transmitting is not cut off.
  - Turning the server off frees its port at once.
- **Fixed: cancelling a noise calibration right after it had retuned could leave the radio on the other
  frequency**, and a calibration started at once after another could return to the wrong one.
- **Fixed: with direct audio, turning the volume up spoiled the noise profile.** The noise reduction now
  comes before the volume.
- The radio, audio and CW code is in `ft991cat.py`, `ft991audio.py` and `ft991cw.py`, unchanged. Keep the `ft991*.py` files
  beside the program if you run it from source.

## 1.9.0

If you transmit with a TCI program (WSJT-X, WSJT-Z, JTDX, JS8), update: with 1.8.0 its signal could not be decoded.

- **Fixed: nobody could decode what a TCI program transmitted.** The panel sent the audio 11% too fast, so the bridge on
  the server threw a tenth of it away, in pieces, all through the transmission. Power, ALC and SWR looked normal. TCI
  keeps about a tenth of a second of audio waiting on purpose, and the panel took that for a backlog to hurry through.
  Speech and FreeDV through the microphone or a cable were not affected. Checked on the air: a JS8 CQ on 40 m, with no
  reports at all before, was heard by 31 stations across the United States. New test: `tests/test-tci-pace.py`.
- **Fixed: a band change from a TCI program moved VFO A but left the radio on the old band's settings.** The panel now
  selects the band on the radio (the BS command) before it sends the frequency, as Hamlib does for this radio. Needs
  the Raw CAT connection; with Hamlib's rigctld, Hamlib does it. Tuning from the panel itself is unchanged. New test:
  `tests/test-tci-band.py`.
- **The audio bridge on the server recovers by itself** (`audio-bridge.py`; copy it to the radio's computer). A burst of
  audio could leave its buffer full, and the transmit audio about a third of a second late, until the bridge was
  restarted. It now skips silence, never a signal, until the delay is normal. The status line also counts errors
  reported by the sound device (`device`) and captured audio at full scale (`clipped`), to show why received audio
  sounds bad. The panel works with the old bridge too.
- **`tcibridge.py` is now `ft991tci.py`.** k3panel had a file of the same name, and with both programs copied into one
  folder, one overwrote the other. If you run the panel from its source, keep `ft991tci.py` beside `ft991a-panel.py`,
  and delete the old `tcibridge.py`. The installers include it.

## 1.8.0

- **New: an optional TCI server, so WSJT-X (WSJT-Z), JTDX, loggers and other TCI programs can use the FT-991A through
  the panel.** Turn it on in the **TCI** box at the bottom of the Audio tab (default port 40003; k3panel uses 40002 and
  K4 Companion 40001). It listens on 127.0.0.1 only, so only programs on the same computer can connect, and it needs no
  virtual audio cables or serial ports: the program gets the received audio from the panel's audio link and sends its
  transmit audio back through it, and frequency, mode, split, power, PTT, S meter, power and SWR travel over the
  panel's existing CAT link. Nothing changes on the radio's computer: the server and keying daemon are as before.
  The code is in the new file `tcibridge.py`, which must sit next to `ft991a-panel.py` (the installers include it).
- Safety: the panel's own PTT button stops a TCI transmission; the panel never keys the radio for a program while you
  are keying (PTT, Tune, CW or calibration); a transmission ends if the program stops sending audio, if the program
  disconnects, if the radio link drops, or after 31 minutes. The program's drive setting sets the radio's power
  (5 to 100 W). The **TX level** slider scales the audio that the program sends.
- A program can also ask for the receive bandwidth and set it (`rx_filter_band`; the nearest width the radio has in
  that mode). FreeDV sets its own while its modem runs and then puts yours back. Needs the Raw CAT connection.
- Needs the panel's Remote (server) audio running; a local sound card is not supported for TCI yet.
- New tests: `tests/test-tcibridge.py` (the server) and `tests/test-tci-panel.py` (the panel's side).
  Used on the air with FreeDV. Test into a dummy load first.
- **The Mac build no longer uses Homebrew.** `packaging/build-macos.sh` builds the Opus library itself from Xiph's
  release (1.6.1, checked against its published SHA-256), for macOS 11 and later (`OPUS_MIN_MACOS` changes that), on
  Apple Silicon and Intel alike. Homebrew has dropped Intel Macs, and its Opus was built for the build machine's own
  macOS. A finished Opus build is reused. Building by hand needs Apple's command line tools (`xcode-select --install`).
- **A Filter tab: a band-pass filter on the receive audio, set for each mode.** A low cut and a high cut for SSB
  (default 100 Hz to 3 kHz), CW (400 to 800 Hz), AM (100 Hz to 5 kHz, up to 10 kHz), FM and Data (off by default);
  the settings for the radio's present mode are used and follow it when it changes. It works on the audio to your
  speakers only (never the cable that FreeDV or WSJT-X reads), after the noise reduction. It is a linear-phase FIR
  (2047 taps, Kaiser window, by FFT): edges about 100 Hz wide, about 70 dB of rejection, no colouring, and a fixed
  21 ms delay whether it is on or off, so switching or moving a cut never clicks (a change is cross-faded over one
  10 ms block). It costs well under 0.1 ms per block. Suggested after the hiss above the passband was found to be
  what sounded rough: a recording at the server showed the radio's audio itself was clean (peaks at -19 dBFS, no
  clipping, distortion products about 38 dB down). New test: `tests/test-rx-filter.py`.
- **The Vail adapter and the Vail Audio adapter can key the radio** (CW window, **MIDI key or paddles** box, device
  **Vail adapter**). The adapter runs its own keyer, in one of its own modes chosen in **Mode**, and sends its keyed
  output as notes 0, 1 and 2; each edge goes straight to the keying daemon, stamped when it arrived (the adapter puts
  no timing in its messages). When armed, the panel sets the adapter up over its MIDI output as K3panel and W7DA's
  K4-Companion do (MIDI mode, keyer mode, speed on CC1, paddle swap on CC3; pitch on CC8 in tens of Hz for a Vail
  Audio adapter, or as a MIDI note on CC2 for others; the Vail Audio's sidetone level on CC64), and Speed, Pitch,
  Volume and Swap paddles are sent again at once when changed. A Vail Audio adapter makes its own sidetone, so the
  panel's tone stays quiet while it keys. Passthrough is not offered.
- **Swap paddles** check box, for the HaliKey paddles too.
- The box is now called **MIDI key or paddles**; the port list prefers a port of the chosen kind (HaliKey, or Vail /
  `QT Py M0`) when the device type is changed.
- New checks in `tests/test-keyer.py` (section 12): the set-up messages, the output reaching the device through the
  helper process, edges passed straight through, and the panel's tone kept quiet for a Vail Audio adapter.

## 1.7.1

- **Noise reduction now recovers at once after CW (and PTT, Tune) transmitting.** After calibration the noise profile
  keeps following slow changes, but while the radio transmitted it was learning the transmit-time audio (silence or
  sidetone), so it decayed far below the real noise, and it could not climb back because it only learns from bins that
  are already close to it. Receive then sounded noisy until you calibrated again. The profile is now frozen while PTT,
  Tune, CW keying or CW text sending is active, and for 1.5 s afterwards. New test: `tests/test-nr-hold.py`.

## Bridge 2026-11-07a (`audio-bridge.py`; no new panel release)

- **`--pin-playback PERCENT` pins the radio's playback volume at its own level.** That volume carries the transmit
  audio, so it sets the transmit drive and the ALC, and it may need to be, say, 45% while everything else stays at
  100%. Before, `--pin-volumes` used one percentage for the radio's playback and capture volumes and the bridge's own
  streams, so pinning at 45% would also have attenuated the bridge's playback stream (it multiplies with the sink
  volume) and the received audio. Now `--pin-volumes 100 --pin-playback 45` keeps the radio's playback at 45% and the
  rest at 100%; `--pin-playback` alone manages only the radio's playback volume. A volume that is changed, turned up
  or muted is put back, and each correction is logged, as before.
- Both options now refuse a percentage outside 1 to 150 (`--pin-volumes 0` still means "leave the volumes alone").
- The bridge's small graphical window still pins at 100% only.

## 1.7.0

- **Adjustable audio delay, on the Radio tab.** An **Audio delay** button beside Calibration opens a Jitter slider
  and a Buffer choice, so that choppy audio or dropouts can be tuned without going to the Audio tab; the controls
  are hidden until wanted (the window grows about 100 px when they are open).
  - **Jitter** (20 to 1000 ms) is the receive buffer. It can now be changed **while the audio runs**, and it counts at
    once: a deeper buffer pauses until it has refilled to the new depth (one short gap), and a shallower one sheds
    the extra audio immediately (one small glitch). Before, it was fixed when the audio started, and a queue that
    stood at the old depth would have kept it until the next dropout. The Jitter box on the Audio tab works while
    audio runs too.
  - **Buffer** (Low, Medium, High) is the sound device's own buffer, which was never adjustable: the streams were
    opened with no latency setting, so PortAudio used its High default. High is still the default and is left
    alone. Low asks for the device's low latency, and Medium for half way between its low and high. It is chosen
    when the streams open, so a change waits for **Restart audio**, a new button beside it. It applies to the
    direct routes and to the sound-cable routes.
  - **A readout** under the controls: how much audio is queued, how many **dropouts in the last minute**, how much
    was dropped to catch up, and the device buffer PortAudio reports.
  - These affect only the audio you hear. The audio you send is buffered by the bridge on the server (its
    `--jitter` option).
  - The defaults are exactly the previous behaviour (110 ms, High).
- A saved jitter that is not a number, or out of range, is replaced by 110, or cut to 20 to 1000.

## 1.6.0

A simplification after testing: the HaliKey MIDI works well, and everything else for the paddles was removed.

- **Serial keying and the Vail adapter are gone.** Their code, the DTR and RTS boxes, the note and line boxes and
  "Use what was seen" are removed, and the panel is about 280 lines shorter. A device saved as `MIDI paddles` or
  `MIDI straight key` comes back as **HaliKey paddles** or **HaliKey straight key**; a serial or Vail device
  becomes None. The notes are fixed at the HaliKey's own 20 and 21. pyserial is no longer in the installers, the
  self-test or the third-party notices (the keying daemon on the radio's computer still uses it).
- **The device box reads HaliKey paddles, HaliKey straight key or None.** Refresh looks at the MIDI ports again, and the
  HaliKey is chosen for you if it is there (not "Midi Through", which sorts first).
- **The Sidetone check box and Mute radio speaker are gone.** Mute radio speaker set the radio's AF gain and did not
  silence its sidetone. The Volume slider (below) silences the local tone.
- **The local sidetone has a Volume slider of its own** (0 to 100, saved).
- **SPOT replaces Test tone.** It is a toggle that holds the tone on, so that a signal can be tuned to its pitch. When
  it comes on the panel asks the radio for its CW pitch (`KP`) and uses it; typing a pitch changes the held tone at once.
- **A More button above the Monitor hides everything below it** (the Monitor and the notes at the bottom). It is
  remembered and starts hidden, which makes the CW window about 115 px shorter.
- **A Monitor level (MONI) slider on the Function tab's CW page**, as well as on the Transmit page (the CAT command
  is `ML`). Confirmed on a real FT-991A: it silences the radio's own sidetone.
- **The radio and the audio connect by themselves at the last known server when the program opens.** The audio
  starts only if it was set up before. Neither shows a dialog when it cannot: the log says why. `"auto_connect":
  false` in `~/.ft991a-panel.json` turns it off.
- The keyer-to-daemon timing test retries a measurement that misses by a few milliseconds on a busy machine, and says so.

## 1.5.1

- **Mute radio tone is gone; Mute radio speaker replaces it.** Setting the radio's monitor level (`ML1`) to 0
  silenced the audio that reaches your computer, not the sidetone at the radio's own speaker: the wrong thing, as you
  found. The new box sets the radio's **AF gain** (`AG0`, the speaker volume) to 0 while armed, and puts it back when
  you disarm, untick the box, restart the device, or close the panel. The monitor level is no longer touched. **This
  is still an experiment**: nothing documents that the FT-991A's USB audio is independent of AF gain. If the audio you
  hear at the panel goes quiet when you arm, untick the box. (If the panel is killed while it is muted, the radio's
  speaker stays at 0 until you turn the AF knob.) The saved setting has a new name, so the old box is off.
- **Stopping the Monitor applies what you pressed**, if the boxes still hold the device's defaults. You had to click
  Use what was seen after pressing the paddles, and clicking it before pressing anything said "nothing has been seen":
  your serial paddles were then armed with the old defaults (dit DSR, dah DCD) and behaved as before. Now: press
  Monitor, press the dot paddle, then the dash paddle, press Stop monitor, and the boxes are set (dit CTS, dah DSR
  for your HaliKey serial). Values you typed are never overwritten, and changing the device while the Monitor runs
  applies nothing.
- **The MIDI port list follows what is plugged in.** It was built from one cached look at the system, so a device
  plugged in later never appeared, "no matter how many times" you replugged it. The **Refresh** button and opening
  the Port list now look again; if the chosen MIDI port is gone and exactly one is there, it is chosen.
- The Vail adapter set-up works (it answers the MIDI-mode message). No key press has yet been seen from it.
- Confirmed by testing: straight key mode with the HaliKey MIDI works.
- The daemon's timing tests retry (up to 3 times) a case that misses by 5 to 9 ms, because this suite saw such
  blips on a shared machine; a real fault fails every time. The attempt is printed.

## 1.5.0

From testing 1.4.4 with the HaliKey MIDI (iambic B works well at 20 and 32 wpm), a HaliKey serial key and a Vail adapter.

- **HaliKey serial: lines that move together are one paddle.** The Monitor log showed CTS moving alone for one paddle
  and **DSR and DCD moving together** for the other. The defaults (dit = DSR, dah = DCD) therefore closed both
  "paddles" whenever that paddle was pressed (a squeeze: alternating `.-.-`), and the other paddle's line, CTS, was
  not assigned (no dits at all). The Monitor now groups lines that change within 5 ms and says "DSR and DCD change
  together: they are one paddle", and **Use what was seen** uses one line per paddle (dit = CTS, dah = DSR here).
- **Changing the device or its settings while armed takes effect at once.** Before, the device, port, notes or lines,
  mode, memory, pitch, sidetone and DTR/RTS were read only when you armed. Choosing **MIDI straight key** while the
  paddles were still armed left the iambic keyer running, so the straight key seemed not to disengage it. Any
  change now re-opens the device (nothing happens if nothing really changed), and the status names what is armed,
  for example `Armed: MIDI straight key on HaliKey MIDI: STRAIGHT KEY, key 20`.
- **Changing the device type no longer swaps your port.** It used to replace it with the first port in the list (even
  while armed). Now an empty port is filled in, a port you chose is kept, and only switching between MIDI and serial
  clears it (the old name is meaningless there).
- **What you type, and the macros, are heard at the panel too.** The text is also sounded as a sidetone, with the same
  Morse timing as the keying daemon (tested to be identical), starting at once. Abort, or a newer message, stops it.
  It uses the Sidetone tick box and the pitch.
- **Mute radio tone** (optional, off by default). While armed it sets the radio's monitor level (`ML1`) to 0 to silence
  the radio's own CW sidetone at its location, and puts the level back when you disarm, untick it, or close the
  panel. **This is unverified on the FT-991A**: the Yaesu FT-891 manual says its sidetone level follows "MONITOR", and
  the FT-991A's CAT command for that is ML. If the radio still sounds, tell us. It changes the SSB transmit monitor
  too, which is why it is put back.
- **The meters while keying.** The power, SWR and ALC meters were polled only while the panel *believed* the radio was
  transmitting, and it learnt that from a `TX;` query every half second: with 50 ms elements the meters showed
  only now and then, and appeared half a second late. The panel knows when it is keying, so it now tells the poller:
  while a key, paddles or text are being sent it polls the meters about every 0.2 s (and `TX;` every 0.3 s), shows
  them as live, and holds the highest reading for 0.7 s. They still cannot track single elements (the radio is
  asked a few times a second), and the ALC bar is a sample, not the radio's own peak meter.
- The Monitor sets up a Vail adapter whose MIDI port is named after its board (**QT Py M0**) when listening to every
  input, and sends the set-up only to that port, never to other MIDI devices.
- The Vail adapter in your log answered the MIDI-mode message (it echoed control change 0 and released notes 0, 1
  and 2), so the set-up works. Press the paddles while the Monitor runs: in passthrough it sends notes 1 and 2.

## 1.4.4

- **python-rtmidi no longer runs inside the panel at all.** On a Mac with Python 3.14, 1.4.3 still aborted ("Abort
  trap: 6", `PyEval_RestoreThread ... the GIL is released`) when you armed a MIDI device, inside `rtmidi.MidiIn()`,
  with CoreAudio running. The 1.4.2 guard only covered one moment (start-up); python-rtmidi can die on any call, and a
  native crash cannot be caught. So every use of it now happens in a **separate helper process**:
  - The panel starts itself as a helper (a hidden `--midi-helper` option; the packaged app starts itself the same
    way). The helper connects back over a socket on this computer (not stdin/stdout, so it works from a Windows
    program with no console) and does the listing, the opening of inputs and outputs, and the sending. MIDI messages
    come back stamped with the moment the helper received them on `perf_counter`, which is one clock for every
    process on a computer, so the keying keeps its exact timing.
  - If the helper dies, whatever is keyed is let go, the window says why ("python-rtmidi crashed ... code -6"), the
    log has it, and the panel carries on; disarm and arm again to start a new helper. Serial paddles, the test key
    and the text are unaffected. If python-rtmidi simply cannot work on your Python, you get the same message.
  - The Monitor and the Vail adapter's set-up use helpers too. The panel itself never loads python-rtmidi (the
    self-test only checks that it is installed).
  - Tested with a real helper process whose MIDI backend is a stand-in that can be made to crash: at start-up of
    the helper, when a port is opened, and while a port is open with the key down (it is released); and with the
    packaged program acting as the helper.
- **Old events replayed when a device connects are ignored.** Your HaliKey MIDI sent a burst of old key events the
  moment its port opened; those could have keyed the radio. For the first half second after opening, everything
  from the device is ignored.
- **The keying daemon no longer drops a real event that shares a millisecond with another.** It dropped any event
  not strictly later than the last, so a paddle letting go as the other closed (the same millisecond) lost one of
  them, and a key-down could vanish. Different events in the same millisecond are now both kept, and only a true
  repeat or an older event is dropped. (Found by a test that reported a gap of 0 ms where there was almost a second.)
- **Your HaliKey MIDI's log was read.** It uses notes 20 and 21 (the defaults, so MIDI paddles with dit 20 and dah 21
  is right), puts its timing in the velocity, and uses a "polyphonic key pressure" message (A0) for gaps longer than
  127 ms, which the handler already treats like a control change.
- The Vail adapter's own documentation says it always boots in **keyboard mode** and needs the MIDI-mode message to
  send notes (what the panel sends when armed), and that in passthrough it sends notes 1 and 2 with velocity 127. Its
  MIDI port must be visible: if the Monitor's list of MIDI input ports does not show it, nothing can be sent to it.

## 1.4.3

Fixes from trying 1.4.2 under Linux with a HaliKey serial key, a HaliKey MIDI and a Vail adapter.

- **Opening a serial port to read a key no longer drives DTR or RTS.** Pressing Monitor (or Arm) on a serial
  device keyed the transmitter without anyone touching the key: opening a port raises DTR and RTS (Linux does it,
  and pyserial then leaves them asserted for as long as the port is open), and on an interface whose DTR or RTS
  reach the transmitter that keys it. Both are now set low before the port opens and stay low. **Drive DTR** and
  **Drive RTS** switches (off by default) are there for an interface that needs them as power for its key inputs.
  On Linux the first open of a port can still raise the lines for a moment before they are dropped, so keep the
  transmitter safe (a dummy load) while you set a device up.
- **The Monitor can listen to every MIDI input at once:** choose **(all MIDI inputs)** in the Port box. It labels
  each message with the port it came from, so you can see which port a device is really on (a Vail adapter that
  "shows no activity" may be talking on a port other than the one chosen). It also lists the MIDI output ports it
  found, and says exactly which port it sent a Vail adapter's set-up to.
- **Use what was seen:** the Monitor remembers the MIDI notes (or serial lines) in the order they first came on,
  and this button sets dit to the first and dah to the second (a straight key takes only the first). A HaliKey MIDI
  that "shows key up and key down events but gives no code" is almost certainly sending notes other than the ones in
  the box.
- **A note that is not in the box is now said so**, in the log, instead of being ignored in silence: "MIDI note 5 is
  not one of the notes in the box (dit [20], dah [21]) ...".
- **Arming logs what it is using** (device, port, dit and dah, speed, and for serial whether DTR and RTS are driven).
- **A Monitor that hears nothing for 6 s says what to try** (MIDI mode, unplug and replug, (all MIDI inputs)).
- **Test tone** sounds the sidetone for a moment, apart from the keying, and says why if it cannot (no sound library,
  no output). A sidetone that fails to start is now shown in the window as well as the log.
- The note at the bottom of the CW window described only cwdaemon; it now mentions keying-daemon.py. The window is
  652 px tall, and fits a 768-pixel screen.

## 1.4.2

- **The panel no longer dies at start-up when python-rtmidi misbehaves.** On a Mac with Python 3.14, 1.4.1
  crashed ("Abort trap: 6", `PyEval_RestoreThread ... the GIL is released`) before the window opened, inside
  python-rtmidi's native code, which the panel asked for the MIDI ports while building the CW window. A
  native crash cannot be caught by Python, so this could not be fixed by catching an error.
  - Nothing native is called at start-up now. A saved MIDI device is remembered, but the library is not asked for
    anything until you select a MIDI device, press **Refresh**, **Monitor** or **Arm**.
  - **The library is first asked, in a separate process, for the MIDI ports** (the panel runs itself with a hidden
    `--rtmidi-probe` option). Only if that works is python-rtmidi used inside the panel. If the probe crashes,
    hangs, or cannot start, MIDI paddles are off and the window says why, and serial paddles, the test key and
    the text carry on. The message depends on how it failed (not installed; crashed, with advice about Python
    3.14 only on 3.14 or later; or the error the library reported, such as no MIDI system).
  - Tested by simulating a library that aborts its process (exit code -6, as on the Mac), one that is missing,
    and one that hangs, and by starting the real panel with a saved MIDI device and such a library.
- **If you run from source on Python 3.14**, python-rtmidi may not work yet: use Python 3.12 or 3.13, or the
  installer, which is built with Python 3.12.

## 1.4.1

Fixes from the first tries on real devices (HaliKey serial, HaliKey MIDI, a Vail adapter, and the daemon on a
radio's computer).

- **The Vail adapter is set up when you arm.** Left alone it sits in keyboard mode: it keys and sounds its own
  sidetone but sends the program no MIDI, which is what happened. As K4-Companion does, the panel now opens the
  adapter's MIDI output and sends MIDI mode, its sidetone pitch, its speed and its keyer mode (passthrough for
  **Vail adapter (paddles)**, or iambic A or B for **Vail adapter (its own keyer)**), and sends the new speed
  when the speed slider moves. A HaliKey MIDI is Vail-compatible and is probably set up the same way.
- **A Monitor button** shows which MIDI note or serial line moves when a key is pressed, and keys nothing, so that
  a device can be set up by looking at it instead of guessing. For a Vail adapter it also sends the set-up.
- **A serial key is closed when its line differs from how it stood when the port opened**, whichever way that is.
  The first version assumed a closed key raises a line, so a line that rests high gave no key-down on a press
  and a key-down (with no key-up) on the release: no sidetone on the press, then a string of dits. Arm with the
  key open.
- **A paddle held for 30 s without a break is let go** (it is taken to be stuck).
- **The keying daemon no longer shares a UDP port** with another program. It set `SO_REUSEADDR`, which on Linux lets
  two programs (a second keying daemon, or cwdaemon on 6789) bind the same port with no error and split the
  packets. A busy port is now an error with a plain message, and so is a serial port another program holds.
- **`--verbose` works on a real serial line**, saying every key change and who made it (`events` or `text`), and
  the daemon announces the first packet from each sender. This tells a daemon fault from the radio's own keyer.
- `keying-daemon.service` and the README now say how the daemon and cwdaemon fit together (it replaces cwdaemon),
  that no `sudo` is needed (the `dialout` group is enough), and that menu 012 KEYER TYPE must be OFF.
- Still unverified on the real devices: the notes a HaliKey MIDI sends, and which serial lines a HaliKey serial key
  uses (use Monitor to find out, then set them in the box).

## 1.4.0

- **A keyer, for paddles and keys.** The CW window has a new **Paddle or key** box. Choose a device:
  **MIDI straight key**, **MIDI paddles**, **Serial straight key**, **Serial paddles**, **Vail adapter
  (paddles)** (the adapter in its passthrough mode: notes 1 and 2 are the paddles) or **Vail adapter (its
  own keyer)** (the adapter keys by itself and any of its notes 0, 1 and 2 is the key). Then pick its port,
  the notes (MIDI, defaults 20 and 21) or lines (serial: CTS, DSR, DCD or RI, defaults DSR for dit and DCD
  for dah), the mode (**Iambic B** or **Iambic A**) and the dit memory (33%), and tick **Arm**. There is
  a sidetone with its own pitch. Ultimatic is not offered.
  - **Derived from W7DA's keyer.** The iambic decision logic, the use of a MIDI device's own timing and
    clock, and the reading of serial paddle lines come from K4-Companion by Dale Farnsworth, W7DA
    (GPL-3.0-or-later, used with his permission), rewritten for this program: the elements go to the keying
    daemon, where K4-Companion sends them to a K4. His notice is on that section and in `NOTICE.md`.
  - **How it works.** Each element is chosen just before it is due, and both its edges (down and up) are sent
    to the daemon at once, stamped with their true times, so the daemon replays them 150 ms later with
    exactly the spacing the keyer meant. A straight key's edges go straight through.
  - **MIDI** (python-rtmidi): a note on is a key down whatever its velocity (the device uses the velocity
    for its own timing), the device's clock is rebuilt from that timing so that a stalled computer does not
    distort the keying, and a gap of a second or more is taken afresh.
  - **Serial** (pyserial): the lines are read every millisecond; how they stand when the port opens is where
    they rest, so a paddle line must rest low, and a straight key is debounced for 20 ms.
  - **It refuses to key** unless the radio is connected and in CW-U or CW-L, is not calibrating the noise
    reduction, and is not transmitting for another reason. This is checked from the paddle's own thread
    without touching the window (a first version did, and crashed the paddle reader on its first press: the
    tests found it).
  - **The key is let go** on Abort, when the device is closed or disarmed (which also clears what the
    keyer had already scheduled in the daemon), when the connection to the radio is lost (watched even
    while the CW window is hidden), and when the panel closes.
  - Measured with simulated devices through the real sender, UDP and the daemon: the spacing at the line
    matched what the keyer meant to within 0.5 ms, every edge was played a fixed 149 ms after it was meant,
    and a MIDI straight key held 120 and 126 ms came out as 120 and 126 ms.
- The installers now contain pyserial and python-rtmidi; the self-test checks that they are inside, and
  their licences are in `THIRD-PARTY-LICENSES.txt`.
- A sidetone that cannot start (no sound library) is no longer retried on every key press, which had
  delayed the test key's timing by tens of milliseconds.
- `tests/test-keyer.py` and `tests/test-keyer-chain.py` test the keyer without a radio. They need pyserial.
- **Not yet tried on real devices:** a HaliKey MIDI, a Vail adapter or a HaliKey serial key. The MIDI note
  numbers and the serial lines are W7DA's defaults and can be changed in the box.

## 1.3.0

- **The CW window can key the radio through the keying daemon.** A new **Key** row has **Arm**, the
  daemon's port (6790) and a **Test key (hold)** button that works like a straight key: key down while you
  hold it, key up when you let go. The events go to `keying-daemon.py` on the radio's computer, which
  replays them with their spacing kept.
  - While armed, the panel sends a heartbeat every 100 ms carrying its clock, so that the daemon knows how
    long packets take before the first element arrives. Each key event is sent twice, a few milliseconds
    apart, and every packet repeats the last six events.
  - Tested from the panel's button through UDP to the daemon's line (a simulated line): a 250 ms hold
    came out as 251.0 ms, and a run of 12 elements of different lengths kept their spacing to within 2.0 ms,
    including the timing of the button itself.
  - It refuses as the text box does (not in a CW mode, not during a noise calibration, not while the radio
    transmits for another reason), but a second element is not refused while this panel is the one keying.
  - **The key is let go** when the connection to the radio is lost, when the CW window is hidden, when the
    panel closes, on Abort, and (by the daemon) when packets stop.
  - The daemon now counts the heartbeat pings in its statistics.
  - This is the straight-key path. The paddle (iambic) and the MIDI input come next.

## 1.2.1

- **A keying daemon, `keying-daemon.py`** (new; the panel does not use it yet). It runs on the radio's
  computer and keys the radio through the DTR line of its second USB serial port, the way RemoteRig keeps
  its timing: key events carry the sender's clock, and the daemon plays them back after a fixed delay (the
  jitter buffer, 150 ms by default), so the spacing a paddle made is the spacing the radio gets, whatever the
  network did. Run it by hand, or with `keying-daemon.service`. It also understands cwdaemon's text
  commands on UDP port 6789 (text, `ESC 0`, `ESC 2`, `ESC 4` and `ESC h`), so the CW window's text box works
  with it unchanged, and only one program has to own the serial port.
  - Measured over real UDP on one machine, with the sender's heartbeats: with up to 120 ms of random delay
    and reordered packets the worst error in the spacing of 49 elements was under 1 ms, and with 2% of
    the packets lost it was 0.0 ms. A very bad link (30% loss, or delays well above the buffer) degrades
    but keeps the elements in order.
  - The delay is learnt from the sender's clock in every packet and kept fixed while keying is going on,
    because changing it in the middle would move later elements against earlier ones. The tests found
    exactly that fault in a first version.
  - **The key is let go** when packets stop while it is down (0.8 s), when it has been down too long (3 s),
    on an abort packet, when key events arrive while text is being sent (the operator's hand wins), and
    when the daemon stops or receives SIGTERM. The serial line is opened low. Packets can be limited with
    `--token` and `--allow`. All of this is tested, including a real process receiving SIGTERM.
  - `tests/test-keying-daemon.py` is the test (it needs pyserial for one part, `pip install pyserial`).
  - Nothing here touches a radio yet. The panel side (the keyer and the sender) comes next.
- The program version is 1.2.1.

## 1.2.0

- **The CW text box and macros are in a separate window.** The **CW window** button beside the log (on
  every tab of the main window) shows and hides it; the button reads **Hide CW** while it is open. The
  window holds the text box with **Send** and **Abort**, the speed, your call and theirs, the five
  macros, the cwdaemon address, and a **Zero in** button (the radio's CW auto zero-in, which used to be
  on the Memory page). It remembers where it was and whether it was open, and a saved position that is
  off the screen is not trusted. Closing it with its own close button only hides it.
- Closing the panel while a message is being keyed now sends an **abort**, as PTT already lets go.
- A space typed into the CW window, or pressed on one of its buttons, never keys the transmitter
  (tested).
- **The Memory page is gone**, and with it the radio-memory code (`KM`, `KY` and the memory-type checks).
  It worked, but cwdaemon does the same job better, with no 50-character limit. The facts it
  established are kept in `SESSION-NOTES.md`, and the code is in the history (version 1.1.1).
- The Function tab has five pages again: Receive, Noise, Transmit, CW and FM etc.

## 1.1.2

- **The window title is now "FT-991a Companion 1.1.2"** (it was "FT-991A Remote Panel"). `--version`,
  `--license` and the Copy report use the same name.
- **The audio utility is now called `audio-bridge`.** It has grown beyond FreeDV, so the name no
  longer says FreeDV: `audio-bridge.py`, `audio-bridge-gui.py` (its window is titled "Audio Bridge")
  and `audio-bridge.service`.
- **One naming style: hyphens.** File names with more than one word used a mix of hyphens and
  underscores; they now all use hyphens:
  `freedv_audio_bridge.py` to `audio-bridge.py`, `freedv_audio_bridge_gui.py` to
  `audio-bridge-gui.py`, `freedv-audio-bridge.service` to `audio-bridge.service`,
  `ft991a_panel.py` to `ft991a-panel.py`, `fake_ft991a.py`, `fake_rigctld.py` and `fake_cwdaemon.py` to
  `fake-ft991a.py`, `fake-rigctld.py` and `fake-cwdaemon.py`, `radio_power.sh` to `radio-power.sh`,
  `freedv_guard.sh` to `freedv-guard.sh`, and in `packaging/`: `ft991a_panel.spec`, `build_macos.sh`,
  `build_windows.bat` and `icons/make_icon.py` to `ft991a-panel.spec`, `build-macos.sh`,
  `build-windows.bat` and `icons/make-icon.py`.
- The files the programs write follow the same rule: the panel's settings are now
  `~/.ft991a-panel.json`, the bridge window's are `~/.audio-bridge.json`, and the Copy report file is
  `~/ft991a-panel-report.txt`. **Your old settings are not lost:** when the new file does not exist
  yet, the old one (`~/.ft991a_panel.json`, `~/.freedv_audio_bridge.json`) is read, and it is left where
  it is.
- Python cannot import a file whose name has a hyphen, so the bridge window now loads `audio-bridge.py`
  by its path. Anything of your own that does `import ft991a_panel` or `import freedv_audio_bridge`
  must load the file by path (`importlib.util.spec_from_file_location`) or be changed.
- **If you run the bridge as a systemd service,** switch to the new unit:
  `systemctl --user disable --now freedv-audio-bridge`, copy the new `audio-bridge.service` to
  `~/.config/systemd/user/` (check its three CHANGE lines, which point at `audio-bridge.py`), then
  `systemctl --user daemon-reload` and `systemctl --user enable --now audio-bridge`.

## 1.1.1

- **Tune no longer asks for confirmation.** It starts at once, and pressing it again stops it. The
  setting that controlled this was saved as `confirm_tune: true` in every existing settings file, so it
  has a new name, `tune_confirm`, which is off unless you turn it on in `~/.ft991a_panel.json`. The
  old `confirm_tune` is ignored.
- Documentation: the CW Memory page has been confirmed on an FT-991A (Play keys the radio and works very
  well), so the README and the manual say so. The Keyboard page is still tested only against
  simulators and the real cwdaemon.

## 1.1.0

- **The program is now under the GNU General Public License, version 3 or later** (GPL-3.0-or-later).
  It was under the MIT License up to version 1.0.x, and a copy of one of those that you already have
  stays under the MIT License. The change makes it possible to include code from other GPL programs,
  with their authors' permission, such as K4-Companion by Dale Farnsworth, W7DA.
  - `LICENSE` is the GNU GPL, version 3. `NOTICE.md` holds the credits and says where the source is.
    `THIRD-PARTY-LICENSES.txt` holds the licences of the software that the installers include (Python,
    Tcl/Tk, numpy, sounddevice, PortAudio, opuslib, Opus and PyInstaller), taken from their own packages.
  - Every source file has a short GPL header with an SPDX identifier.
  - The three files travel inside every download. The packaged program has them inside it, and
    `--license` shows the notice (`--license full`, `credits` and `third-party` print the texts, and
    `--save-license FOLDER` copies them out). The Windows installer shows the GPL on its licence page and
    installs the files, the macOS disk image contains them, and the draft release says where the source
    is. The self-test checks that a packaged program really contains them, and a build fails if not.

## 1.0.9

- **A Keyboard page** on the Function tab: type text, or press one of five macros (F1 to F5, which you
  can edit, with [MYCALL] and [CALL] replaced by the two call signs you type), and **cwdaemon**
  sends it. cwdaemon is a small free program that runs on the radio's computer and keys the radio
  through the DTR line of its second USB serial port. The Morse timing is done there, so the network
  cannot spoil it.
  - Speed 5 to 60 wpm. **Abort** stops the message at once (the real cwdaemon drops the key the
    moment the abort arrives).
  - The panel tells you when a message has finished (cwdaemon sends a reply), and says so when it does
    not confirm, which usually means that cwdaemon is not running or the address is wrong.
  - Text that cwdaemon cannot key is removed. A + or - would change its speed in the middle of a
    message, so they are left out. A long message goes in pieces of up to 120 characters.
  - It refuses unless the panel is connected and the radio is in CW-U or CW-L, never during a noise
    calibration, and not while the radio is transmitting for another reason. Abort is always allowed.
  - The speed, your call, the macros and the address are remembered.
- The Function tab's pages are now Receive, Noise, Transmit, CW, **Memory** (the radio's own CW
  memories, which were called CW send), **Keyboard** and FM etc.
- `fake_cwdaemon.py`: a simulated cwdaemon, to try the page without a radio.
- Tested against the simulated cwdaemon and against the real cwdaemon 0.10.2 on its dummy device (the
  text, the speed code, the abort and the end-of-message reply all behaved as documented). Not yet
  tried on a radio. The cwdaemon in Ubuntu 24.04 is 0.10.2 and has no -o option for choosing the
  keying lines; newer versions do.

## 1.0.8

- **Fix: Play on the CW send page did nothing on the radio.** Version 1.0.7 played the memories with
  the codes in Yaesu's CAT table (KY 1 to 5), which play the memories *recorded with the paddle*. A
  text memory 1 to 5 is played by **KY 6 to A**, as logging software that works with these radios
  uses them. The page now sends those, and uses KY 1 to 5 for its "Recorded with the paddle" buttons.
- Text written into a memory now ends with the **}** that the radio's contest memory keyer needs. A
  message holds 49 characters of text, and the } is hidden on screen.
- The page reads the radio's menu items 018 to 022 and says when a memory is set to MESSAGE (shown as
  "(recorded)"). Store and Play then refuse and explain, because that memory cannot hold text.
- The simulator now behaves this way (text played by KY6 to KYA, needs TEXT and the closing brace, and a
  paddle-recorded memory played by KY1 to KY5), and the test checks that the panel never sends anything
  that would play silently.
- These facts come from a logging program's documentation for Yaesu radios, and are not yet confirmed
  on an FT-991A.

## 1.0.7

- **CW send**, a new page on the Function tab (after CW), for the radio's CW memories. The FT-991A
  cannot be told to send arbitrary text: over CAT it plays back what is stored in its five keyer
  memories (KY 1 to 5) or its recorded message keys (KY 6 to A), and text goes into a memory with KM,
  up to 50 characters. The page edits and plays them:
  - five memory rows, each with the text the radio holds, **Store** and **Play**. Store cleans the
    text (capitals; only letters, digits, space and . , ? / = - ; at most 50 characters), writes it,
    reads it back, and the log says whether the radio kept it. A * marks text that is not stored yet,
    and a change made on the radio itself appears here.
  - Play only plays what is stored. It never stores and plays in one go, so nothing can be sent later
    by surprise.
  - buttons for the five recorded messages, **Stop (TX off)** (the same TX0 command as the PTT
    button; the manual does not say whether it ends a message that is already playing) and **Zero
    in** (the radio's CW auto zero-in).
  - Play, the recorded messages and Zero in are refused, with a message, unless the radio is connected
    over raw CAT, is in CW-U or CW-L and is not transmitting, and they are always refused during a
    noise calibration. While the page shows, the status line reminds you to try it on a dummy load.
- A **CW spot** toggle (a tone for tuning to a signal) on the CW page. The Function tab now has six
  pages, with FM and more as the sixth.
- Written from Yaesu's CAT manual and tested against the simulator, which now understands KM, KY, ZI
  and CS. Not yet tried on a real radio.

## 1.0.6

- **Auto-calibrate now finds a clear frequency where it used to fail.** A real log showed it rejecting
  all six frequencies, five of them empty (S-meter 0), each for the same steady line of about 27 dB.
  A line that stays at the **same pitch on three or more different frequencies** cannot be a signal,
  because a signal changes pitch when the radio is retuned: it comes from the receiver or the audio path
  (a spur, a tone, hum). The calibration now ignores such a line when it judges the frequencies, picks
  the nearest one that is otherwise clear, says so in the log, and leaves the line in the profile so
  that it is reduced like the rest. Genuinely busy frequencies (a different carrier on each) are still
  rejected, and the "NO CLEAR FREQUENCY" warning is kept for them.
- **Better candidate frequencies in SSB-type modes:** 3.75, 6.25 and 8.75 kHz either side, which are
  1.25 kHz away from the busy whole and half kilohertz. They are counted on the absolute frequency grid
  (they end in .25 or .75 kHz wherever you are tuned) and none is nearer than 3.5 kHz, because closer
  in, the signal you are listening to would still be inside the audio passband and would be learned as
  noise. AM and FM are unchanged.
- The log now gives the pitch of each frequency's strongest line, and offsets such as +3.75 kHz.
- **A fix in the noise reduction itself:** the calibrated noise profile followed the raw power while the
  gain was judged against smoothed power, so over a few seconds the profile became spiky and let a
  steady tone through: a pure tone was cut by only 5 to 8 dB while the hiss was cut by up to 28 dB. A
  tone is now cut as much as the hiss. As a side effect "musical noise" fell by 60 to 70%; the
  reduction of steady noise changed by 0.1 to 1.6 dB (a little deeper), and speech quality at the
  recommended levels is the same within 0.2 dB.

## 1.0.5

- **A Function tab**, between Audio and Menu, with the radio's front-panel functions in five small
  pages: **Receive** (preamp IPO/AMP 1/AMP 2, attenuator, RF gain, squelch, contour and its
  frequency, the audio peak filter), **Noise** (noise blanker and its level, the radio's own DNR noise
  reduction and its level, auto notch, manual notch and its frequency), **Transmit** (speech
  processor and its level, mic equalizer, mic gain, monitor and its level, VOX with its gain and
  delay), **CW** (keyer, break-in, speed, sidetone pitch, break-in delay) and **FM and more**
  (repeater shift, tone mode, CTCSS tone, dial lock, fast step). Things the Radio tab or the meters
  already show are not repeated (AGC, ATU, bandwidth, power, ALC, SWR), and the radio's own volume is
  never touched.
- It reads the page that is showing every couple of seconds, so a change made on the radio's own
  controls appears here. A change you make is written at once and read back, and the control then
  shows what the radio kept; if the radio refuses it, the control goes back and the log says so. A
  function that the radio does not answer in its present mode (the manual notch in FM, say) is greyed
  out and says so. The mouse wheel never changes a setting.
- Turning **VOX** on asks first, because it makes the radio transmit whenever sound reaches its
  microphone or data input, including the panel's own audio. Receiver functions are refused while a
  noise calibration is running, and a note in the log says when a receiver change may have made the
  calibration out of date.
- It needs the raw CAT connection, like the Menu tab. All the command formats come from Yaesu's CAT
  manual, and the simulator checks them strictly: a command with the wrong number of digits is refused,
  as the real radio would.
- The periodic update (`tick`) no longer stops the whole panel if something in it fails. It reports the
  error once in the log and carries on, because the PTT time-out, the meters and the frequency all
  depend on it.

## 1.0.4

- **Band pull-down** to the left of the frequency entry. It shows the band the radio is on, and picking
  a band goes to the last frequency and mode you used on it (the first time, a usual starting point,
  for example 14.200 USB on 20 m and 146.520 FM on 2 m). The panel remembers this between runs. The
  mode is sent after the frequency, not before it, and nothing is remembered while the radio is
  catching up. Picking a band is refused, with a message, while the radio is transmitting.
- **PTT is now just above the log**, which puts it on every tab, not only on the Radio tab.
- **Hide log** button (it becomes **Show log**). The log keeps collecting while it is hidden, the
  window shrinks to fit, and the choice is remembered.
- **Noise reduction moved to the Radio tab**, below the ATU row and the level sliders and above the
  meters. It works as before. Without the sound library it is greyed out with a reason, and the
  panel no longer depends on the Audio tab having been built.
- The **Settings tab is now called Menu**, which is what it is: the radio's own 153 menu items.

## 1.0.3

- **Noise reduction** on the Audio tab: a check box, a level from 1 to 20, and an **Auto-calibrate**
  button. It is spectral subtraction (Boll, with Berouti's over-subtraction and spectral floor and
  smoothing against "musical noise") applied to the audio that goes to your speakers. The cable that
  FreeDV reads is never touched. It takes about 1% of one processor core.
- Auto-calibrate retunes VFO A to a quiet frequency beside the one you are on (a carrier, a whistle,
  speech, static and fading are all recognised and skipped), measures the noise there for four
  seconds, tunes the subtraction to the level and to how steady the noise is, and retunes to your
  frequency. The speakers are silent while it runs, PTT and Tune are refused, and anything unexpected
  puts the radio back first.
- It needs numpy (`pip install numpy`). Without numpy the rest of the panel works and the noise
  reduction controls are greyed out. The Mac and Windows installers include it, which makes them
  larger.
- The self-test (`--selftest`) now also runs the noise reduction.
- The installers carry the version in their file names. A build now fails if the program it made is
  not the version in `ft991a_panel.py`, and a version typed into the workflow must match it.

## 1.0.2

**Repository**

- The user manual is a PDF in `Documentation/`, and the screenshots are in `Images/` (both at the top
  level, replacing `docs/` and `docs/img/`).

**Panel**

- The version number is shown in the title bar, and `--version` prints it. It is defined once, in
  `ft991a_panel.py`, and the Mac app, the Windows installer and the report all use it.
- New **Settings** tab: all 153 items of the radio's menu, in 18 sections, read from the radio and
  changeable (check boxes, pull-downs, sliders, entry fields). Each change is read back, nothing is
  written while transmitting, and risky items ask first. Raw CAT connection only.
- The ALC meter is on the radio's own scale: mid-scale on the radio reads 50%. Green to 25%, orange to
  50%, red above 50%.
- A light beside the ATU button: green when the tuner is off, yellow when it is in line, flashing while
  it tunes. The buttons in that row are only as wide as their labels.
- Meters for the audio from the radio and for the microphone on the Radio tab, as on the Audio tab.
  All meters are about half their earlier height.
- The window is as tall as the tab that is showing, so a short tab has no empty space under it.
- The Audio tab's status text was cut off at the bottom of the window, hiding the lines that say where
  audio stops. The window now grows to fit, the key lines come first and the packet counters show
  under Advanced.
- The Audio tab says when audio is leaving the panel but the radio's ALC is not moving.
- A **Copy report** button for bug reports (IP addresses hidden).
- A Test button for the speakers; Mac and Windows icons.

**Bridge** (`freedv_audio_bridge.py` 2026-10-26a)

- `--pin-volumes PERCENT` (and `--pin-interval`) keeps the PulseAudio / PipeWire volumes of the radio's
  sound card and of the bridge's own streams from being turned down, and logs each correction. The
  bridge window has a checkbox for it.
- With `--wait` the bridge also recovers when the radio is switched off and on again.

**Installers**

- The Mac and Windows builds use the new icon and carry the version number.
