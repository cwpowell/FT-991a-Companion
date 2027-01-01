# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The CW window (Qt 6). It looks and works like K3panel's CW window; behind it is the FT-991A's own keying: text and
macros go to cwdaemon or keying-daemon.py on the radio's computer, and a key or paddles go to keying-daemon.py.

  CwOperator   sends the CW and runs the key. No Qt in it.
  CwWindow     the window: the CW, Edit and Settings tabs.

The program that opens the window is its "host", and gives it:
  host.radio            a ft991cat.CatRadio or Radio (looked up at each use: it may be replaced)
  host.cfg              a dict that is kept between runs, and host.save_cfg() to write it
  host.log(text)        add a line to the log; safe from any thread
  host.default_host()   the radio's computer, used when no keying address is typed
  host.busy_reason()    why nothing may be keyed now (tuning, a calibration ...), or None; safe from any thread
"""
import base64
import re
import threading
import time

from PyQt6.QtCore import QByteArray, Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout, QGroupBox, QHBoxLayout,
                             QLabel, QLineEdit, QPushButton, QScrollArea, QSlider, QSpinBox, QTabWidget, QVBoxLayout,
                             QWidget)

from ft991cat import FN
from ft991cw import (CWD_MACROS, CWD_PORT, HALIKEY_DAH, HALIKEY_DIT, KEYD_PORT, KEYER_DEVICE_OLD, KEYER_DEVICES,
                     KEYER_MODES, VAIL_MODES_OFFERED, VAIL_NOTES, CwDaemonLink, DeviceMonitor, Keyer, KeyEventSender,
                     MidiPaddles, MidiSupport, Sidetone, VailConfig, cw_morse_events, cwd_clean, sleep_until)
from ft991log import (LOG_DEFAULTS, LOG_MODES, LogSender, append_adif, default_report, log_ident, log_settings,
                      make_contact, wx_heartbeat, wx_logged, wx_status)
from ft991widgets import Capitals, RadioFunctions, WheelGuard

WPM_MIN, WPM_MAX = 5, 60                      # what the keyer and the keying daemon take

# A macro may contain <TAGS>. These prosigns are sent as one character each, the one that cwdaemon and keying-daemon.py
# use for it. (They are not the K3's: there AR is +, SK is * and AS is %.)
CW_PROSIGNS = {"KN": "(", "AR": "*", "BT": "=", "AS": "&", "SK": "<", "VE": "!", "BK": ">"}
CW_ACTIONS = ("LOG", "INCR", "DECR", "CLRLOG")     # they send nothing, and act after the text has gone
CW_TAGS = ("MYCALL", "CALL", "RST", "CNTR") + CW_ACTIONS
CW_CUT = str.maketrans({"9": "N", "0": "T"})                       # a report: 599 is sent as 5NN
CW_SERIAL_CUT = str.maketrans({"0": "T", "1": "A", "9": "N"})      # a serial number: 001 is sent as TTA
CW_DEFAULT_MACROS = [
    ("CQ", "CQ CQ CQ DE <MYCALL> <MYCALL> K"), ("QRZ", "QRZ DE <MYCALL>"), ("Call", "<CALL> DE <MYCALL>"),
    ("Rpt", "<CALL> UR <RST> <RST> BK"), ("Exch", "<CALL> <RST> <CNTR>"), ("TU", "TU <MYCALL> <INCR>"),
    ("73", "73 DE <MYCALL> <SK>"), ("AGN", "AGN?"), ("Name", "NAME HR IS "), ("QTH", "QTH IS "), ("", ""), ("", "")]
CW_FKEYS = tuple(f"F{n}" for n in range(1, 13))
CW_MACRO_MAX = 8                              # rows and columns


def cw_convert_old_macro(text):
    """A macro of the Tk panel in this window's style: [MYCALL] becomes <MYCALL>, and < and >, which were the prosigns
    SK and BK, become <SK> and <BK>."""
    text = text.replace("<", "\0SK\1").replace(">", "\0BK\1").replace("\0", "<").replace("\1", ">")
    return re.sub(r"\[(MYCALL|CALL)\]", lambda m: f"<{m.group(1).upper()}>", text, flags=re.I)


def cw_serial_text(n):
    """A contest serial number in cut numbers: 1 is TTA, 10 is AT, 100 is ATT."""
    return (f"{n:03d}" if n < 10 else str(n)).translate(CW_SERIAL_CUT)


def cw_expand(text, mycall, call, rst, serial):
    """(the text to send, None), or (None, why it cannot be sent). A tag that is not known is refused: left out, or
    sent as letters, it would put something on the air that was not meant."""
    problem = []

    def tag(m):
        name = m.group(1).upper()
        if name == "MYCALL":
            if not mycall:
                problem.append("type your call sign in My Call first")
            return mycall
        if name == "CALL":
            if not call:
                problem.append("type their call sign in Call first")
            return call
        if name == "RST":
            return (rst or "599").translate(CW_CUT)
        if name == "CNTR":
            return cw_serial_text(serial)
        if name in CW_PROSIGNS:
            return CW_PROSIGNS[name]
        if name not in CW_ACTIONS:
            problem.append(f"<{name}> is not a tag this window knows")
        return ""

    out = re.sub(r"<([A-Za-z]+)>", tag, text)
    if problem:
        return None, problem[0]
    return out.replace("+", CW_PROSIGNS["AR"]).replace("%", CW_PROSIGNS["AS"]).strip(), None    # as typed in K3panel


class CwOperator:
    """Sends text, and keys the radio from a MIDI key or paddles. Its settings are plain attributes, so the paddles'
    threads may read them. What a thread has to tell the operator is left in `pending` for refresh() to collect."""
    LOOK_CLOSED, LOOK_OPEN = 4.0, 15.0        # seconds between looks for the device: not there, there

    def __init__(self, host):
        self.host = host
        c = host.cfg
        self.wpm = max(WPM_MIN, min(WPM_MAX, int(c.get("cw_wpm", 20))))
        self.cwd_host, self.cwd_port = str(c.get("cwd_host", "")), str(c.get("cwd_port", CWD_PORT))
        self.keyd_port = str(c.get("keyd_port", KEYD_PORT))
        self.keyd_token = int(c.get("keyd_token", 0) or 0) & 0xFFFF
        dev = KEYER_DEVICE_OLD.get(c.get("kdev", "None"), c.get("kdev", "None"))
        self.device = dev if dev in KEYER_DEVICES else "None"
        self.midi_port = str(c.get("kport", ""))
        self.mode = c.get("kmode") if c.get("kmode") in KEYER_MODES else KEYER_MODES[0]
        self.vail_mode = c.get("vmode") if c.get("vmode") in VAIL_MODES_OFFERED else "Iambic B"
        self.swap = bool(c.get("kswap", False))
        self.memory = self._number(c.get("kmem", 33), 33, 0, 100)
        self.weight = max(0.7, min(1.3, float(c.get("kweight", 1.0))))
        self.pitch = self._number(c.get("pitch", 600), 600, 200, 2000)
        self.volume = self._number(c.get("tone_vol", 70), 70, 0, 100)
        self.vail_computer_tone = bool(c.get("vail_comp_tone", False))
        self.link = CwDaemonLink()
        self.sender = KeyEventSender()
        self.sidetone = Sidetone(self.pitch)
        self.sidetone.mixed = self._mixed
        self.sidetone.set_volume_percent(self.volume)
        self.keyer = Keyer(self.sender, self.sidetone, log=host.log)
        self.keyer.gate = self.why_not
        self.keyer.on_refused = lambda why: self._from_thread(f"Not keyed: {why}.")
        self.keyer.set_speed(self.wpm)
        self.source = None                    # the open MIDI device
        self.monitor = None                   # a DeviceMonitor, while one is running
        self.key_on = self.spot = False       # key_on: the key is connected, and the daemon hears from us
        self.key_state = ""                   # why it is not, for the operator
        self._try_at = 0.0                    # when to look for the device next
        self._ports = None                    # what a look at the system found, from its thread
        self._looking = False
        self.vail_audio = False               # the open device makes the sidetone itself
        self.pending = None
        self._opened_with = None
        self._pending_pitch = None
        self._tone_gen = 0                    # a new text sidetone, or Stop, ends the one playing
        self._monitor_hinted = False

    @staticmethod
    def _number(value, default, lo, hi):
        try:
            return max(lo, min(hi, int(value)))
        except (TypeError, ValueError):
            return default

    def settings(self):
        return dict(cw_wpm=self.wpm, cwd_host=self.cwd_host, cwd_port=self.cwd_port, keyd_port=self.keyd_port,
                    keyd_token=self.keyd_token, kdev=self.device, kport=self.midi_port, kmode=self.mode,
                    vmode=self.vail_mode, kswap=self.swap, kmem=self.memory, kweight=self.weight, pitch=self.pitch,
                    tone_vol=self.volume, vail_comp_tone=self.vail_computer_tone)

    def _from_thread(self, text):
        self.pending = text
        self.host.log("CW key: " + text)

    def _key_lost(self, message):
        self._from_thread(message)
        self._ports = (True, "", [])                          # refresh() closes it, and looks for it again

    # ---- where it goes, and whether it may ------------------------------------------------------------------
    def _address(self, port_text, default):
        host = self.cwd_host.strip() or self.host.default_host()
        try:
            port = int(str(port_text).strip() or default)
        except ValueError:
            return None
        return (host, port) if host and 1024 <= port <= 65535 else None

    def text_target(self):
        return self._address(self.cwd_port, CWD_PORT)

    def key_target(self):
        return self._address(self.keyd_port, KEYD_PORT)

    def why_not(self):
        """Why nothing may be keyed now, or None. Safe from any thread."""
        radio = self.host.radio
        s = radio.snapshot()
        if not radio.connected:
            return "not connected to the radio"
        busy = self.host.busy_reason()
        if busy:
            return busy
        if (s.get("ptt") or s.get("tuning")) and not self.link.waiting and not self.sender.active():
            return "the radio is transmitting or tuning"
        if s.get("mode") not in ("CW", "CWR"):
            return "the radio is not in a CW mode (CW-U or CW-L)"
        if self.text_target() is None:
            return "there is no usable keying address (a host, and a port from 1024 to 65535)"
        return None

    # ---- text -------------------------------------------------------------------------------------------------
    def send_text(self, text):
        """(True, what is being sent) or (False, why not). text is already expanded."""
        why = self.why_not()
        if why:
            return False, why
        clean = cwd_clean(text)
        if not clean:
            return False, "there is nothing in it that can be keyed"
        left_out = "".join(sorted({c for c in text.upper() if not c.isspace()} - set(clean)))
        target = self.text_target()
        try:
            self.link.message(target, clean, self.wpm)
        except OSError as exc:
            return False, f"the network refused it ({exc})"
        self._play_text(clean)
        self.host.log(f"CW: sending at {self.wpm} wpm via {target[0]}:{target[1]}: {clean}")
        return True, clean + (f"   (left out: {left_out})" if left_out else "")

    def _play_text(self, text):
        """The daemon far away sends it; sound it here too, with the same timing."""
        self._tone_gen += 1
        if self.vail_audio and self.key_on:
            return
        if self._mixed():
            return self.sidetone.play_text(cw_morse_events(text, self.wpm)[0])
        if not self._start_tone():
            return
        gen, events = self._tone_gen, cw_morse_events(text, self.wpm)[0]

        def run():
            t0 = time.perf_counter() + 0.02
            for dt, state in events:
                sleep_until(t0 + dt)
                if gen != self._tone_gen:
                    return
                self.sidetone.key(state)
            if gen == self._tone_gen:
                self.sidetone.key(False)
        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        """Stop everything, at once: text, the keyer, the key at the radio and the sidetone."""
        self._tone_gen += 1
        self.sidetone.play_text(None)
        self.keyer.abort()
        self.sender.abort()
        target = self.text_target()
        if target is not None:
            try:
                self.link.abort(target)
            except OSError as exc:
                self.link.waiting.clear()
                self.host.log(f"CW: the stop could not be sent ({exc})")
                return False
        self.link.waiting.clear()
        self.host.log("CW: stop sent")
        return True

    # ---- settings that act at once -------------------------------------------------------------------------
    def vail_open(self):
        return self.source is not None and self.source.out_name is not None and self.device.startswith("Vail")

    def _vail(self, messages):
        if self.vail_open() and not self.source.send(messages):
            self.host.log("CW key: a setting could not be sent to the Vail adapter")

    def _vail_level(self):
        level = 0 if self.vail_computer_tone else self.volume
        return VailConfig.sidetone_level(level, VailConfig.is_audio(self.source.out_name if self.vail_open() else ""))

    def set_wpm(self, wpm):
        self.wpm = max(WPM_MIN, min(WPM_MAX, int(wpm)))
        self.keyer.set_speed(self.wpm)
        self._vail(VailConfig.speed(self.wpm))

    def set_weight(self, weight):
        self.weight = max(0.7, min(1.3, float(weight)))
        self.keyer.weighting = self.weight
        self.keyer.set_speed(self.wpm)

    def set_volume(self, percent):
        self.volume = self._number(percent, 70, 0, 100)
        self.sidetone.set_volume_percent(self.volume)
        self._vail(self._vail_level())

    def set_pitch(self, hz):
        self.pitch = self._number(hz, 600, 200, 2000)
        self.sidetone.pitch = self.pitch
        if self.vail_open():
            self._vail(VailConfig.pitch(self.pitch, VailConfig.is_audio(self.source.out_name)))

    # ---- the key -------------------------------------------------------------------------------------------------
    def _start_tone(self, again=False):
        if again:
            self.sidetone.failed = False
        return self.sidetone.start()

    def _open_settings(self):
        """What an open device was opened with: a change of any of these opens it again."""
        base = (self.device, self.midi_port, self.swap)
        return base + ((self.vail_mode, self.vail_computer_tone) if self.device.startswith("Vail")
                       else (self.mode, self.memory))

    def connect_key(self):
        """Open the chosen key or paddles, and start talking to the keying daemon. It is called for the operator, by
        refresh(), whenever a device is chosen and the radio is connected."""
        self.disconnect_key()
        target = self.key_target()
        if target is None:
            self.key_state = "there is no usable address or port for the keying daemon"
            return False
        self.sender.set_target(target, self.keyd_token)
        self.sender.arm()                                  # its pings let the daemon measure the network
        ok, text = self._open_device()
        if not ok:
            self.sender.disarm()
            self.key_state = text
            return False
        self.key_on, self.key_state = True, text
        self._try_at = time.monotonic() + self.LOOK_OPEN
        self.host.log(f"CW key: {text}; keying daemon at {target[0]}:{target[1]}")
        return True

    def disconnect_key(self, why=""):
        self._close_device()
        self.sender.disarm()
        if self.key_on:
            self.host.log("CW key: disconnected" + (f" ({why})" if why else ""))
        self.key_on, self.key_state = False, why

    def key_changed(self):
        """The device or one of its settings was changed: use it now."""
        self._try_at = 0.0
        if self.key_on and (self._open_settings() != self._opened_with or
                            (self.sender.target, self.sender.token) != (self.key_target(), self.keyd_token)):
            self.disconnect_key("the settings were changed")

    def pick_port(self, ports, prefer=False):
        """Settle on the device's own port if the one that was kept is not there (prefer: or is of another kind)."""
        words = ("vail", "qt py") if self.device.startswith("Vail") else ("halikey",)

        def mine(name):
            return any(word in name.lower() for word in words)
        likely = [p for p in ports if mine(p)]
        if likely and (self.midi_port not in ports or prefer and not mine(self.midi_port)):
            self.midi_port = likely[0]
        elif ports and not self.midi_port:
            self.midi_port = ports[0]

    def _look(self):
        """Is the device there? A new process is asked each time, because one that is already running may not see
        what was plugged in later. This is on a thread of its own."""
        ok, message, ports, _out = MidiSupport.check(force=True)
        self._ports = (ok, message, ports)
        self._looking = False

    def _watch_key(self, now):
        """Keep the key connected while there is a radio to key: open it when it is there, notice when it is not."""
        if self.device == "None" or not self.host.radio.connected or self.monitor is not None:
            if self.key_on and self.monitor is None:
                self.disconnect_key("" if self.device == "None" else "the radio is not connected")
            elif not self.key_on and self.monitor is None:
                self.key_state = "" if self.device == "None" else "waiting for the radio"
            self._ports, self._try_at = None, 0.0
            return
        found, self._ports = self._ports, None
        if found is not None:
            ok, message, ports = found
            self.pick_port(ports)
            there = self.midi_port in ports
            self._try_at = now + (self.LOOK_OPEN if there else self.LOOK_CLOSED)
            if not ok:                                     # no MIDI at all: do not keep asking
                self.key_state, self._try_at = message.rstrip("."), float("inf")
            elif not there:
                gone = f"{self.midi_port or 'the device'} is not plugged in"
                if self.key_on:
                    self.disconnect_key(gone)
                self.key_state = gone
            elif not self.key_on:
                self.connect_key()
        elif now >= self._try_at and not self._looking and not (
                self.key_on and time.perf_counter() - self.sender.last_edge < 10.0):       # not in the middle of keying
            self._looking = True
            threading.Thread(target=self._look, daemon=True).start()

    def _open_device(self):
        self._close_device()
        k = self.keyer
        k.weighting = self.weight
        k.set_speed(self.wpm)
        self.vail_audio, k.local_tone = False, True
        if self.device == "None":
            self._opened_with = self._open_settings()
            return True, "no device chosen (the Test key only)"
        vail = self.device.startswith("Vail")
        straight = vail or "straight" in self.device           # a Vail adapter's own keyer has already keyed it
        k.straight, k.mode, k.memory_percent = straight, self.mode, self.memory
        dits, dahs = (VAIL_NOTES, []) if vail else ([HALIKEY_DIT], [] if straight else [HALIKEY_DAH])
        if self.swap and dahs:
            dits, dahs = dahs, dits
        port = self.midi_port.strip()
        try:
            self.source = MidiPaddles(k, dits, dahs, on_lost=self._key_lost, device_timing=not vail)
            self.source.open(port)
        except Exception as exc:
            self._close_device()
            return False, f"the device was not opened: {str(exc) or type(exc).__name__}"
        desc = f"{self.device} on {port}, {self.vail_mode if vail else 'straight key' if straight else self.mode}"
        if vail:
            try:
                out = self.source.open_output(port)
            except Exception as exc:
                out = None
                self.host.log(f"CW key: the Vail adapter could not be set up ({exc}); it keys as it was last set")
            audio = VailConfig.is_audio(out or port)
            self.vail_audio = audio and not (self.vail_computer_tone and out is not None)
            k.local_tone = not self.vail_audio
            if out is not None:
                self.source.send(VailConfig.everything(
                    self.vail_mode, self.wpm, self.pitch, self.swap,
                    0 if self.vail_computer_tone else self.volume, audio))
            desc += ", its own sidetone" if self.vail_audio else ", computer sidetone"
        if not self.vail_audio and not self._start_tone(again=True):
            self.host.log(f"CW key: {self.sidetone.error}")
            desc += f" ({self.sidetone.error})"
        self._opened_with = self._open_settings()
        return True, desc

    def _close_device(self):
        if self.source is not None:
            try:
                self.source.close()
            except Exception:
                pass
            self.source = None
        self.keyer.abort()
        self.vail_audio = False
        if not self.spot:
            self.sidetone.stop()

    def test_key(self, down):
        """The test key, held like a straight key. (True, None) or (False, why not)."""
        if not down:
            if self.sender.down:
                self.sender.edge(False)
            self.sidetone.key(False)
            return True, None
        why, target = self.why_not(), self.key_target()
        if why is None and target is None:
            why = "there is no usable address or port for the keying daemon"
        if why:
            return False, why
        if not self.key_on:                                    # no key chosen: the daemon has not heard from us yet
            self.sender.set_target(target, self.keyd_token)
            self.sender.arm()
        self.sender.edge(True)
        if self._start_tone():
            self.sidetone.key(True)
        return True, None

    # ---- the tuning tone, zero in, the monitor -------------------------------------------------------------
    def set_spot(self, on):
        """Hold the sidetone on, to tune a signal to it. It takes the radio's own CW pitch, if the radio can say it."""
        self.spot = False
        self.sidetone.set_spot(False)
        if not on:
            if not self.key_on:
                self.sidetone.stop()
            return True, "SPOT off."
        if not self._mixed() and not self._start_tone(again=True):
            return False, self.sidetone.error or "there is no sound output"
        self.spot = True
        self.sidetone.set_spot(True)
        radio = self.host.radio
        if radio.units == "raw" and radio.connected:
            threading.Thread(target=self._ask_pitch, args=(radio,), daemon=True).start()
        return True, f"SPOT: a {self.pitch} Hz tone. Tune until the signal you hear matches it."

    def _mixed(self):
        """True if SPOT and text are played in the radio's sound (Sidetone.mix): then they need no stream of their own, which on a
        Mac would change the sound device's buffer for the radio's sound too."""
        audio = getattr(self.host, "audio", None)
        return audio is not None and audio.mix is not None and audio.running

    def _ask_pitch(self, radio):
        t0 = time.monotonic()
        radio.read_functions([FN["ptc"]["read"]])
        while time.monotonic() < t0 + 1.5:
            vals, times = radio.fn_snapshot()
            if times.get("KP", 0) >= t0:
                self._pending_pitch = 300 + 10 * int(vals["KP"])
                return
            time.sleep(0.05)

    def zero_in(self):
        radio = self.host.radio
        s = radio.snapshot()
        why = None
        if radio.units != "raw" or not radio.connected:
            why = "it needs the Raw CAT connection to the radio"
        elif self.host.busy_reason():
            why = self.host.busy_reason()
        elif s.get("ptt") or s.get("tuning"):
            why = "the radio is transmitting or tuning"
        elif s.get("mode") not in ("CW", "CWR"):
            why = "the radio is not in a CW mode (CW-U or CW-L)"
        if why:
            return False, why
        radio.zero_in()
        self.host.log("CW: zero in (the radio tunes itself to the signal it hears)")
        return True, "Zero in: the radio is tuning itself to the signal it hears."

    def start_monitor(self):
        if self.device == "None":
            return False, "choose a device first"
        self.disconnect_key("the Monitor is reading it")          # they cannot both read it
        m = DeviceMonitor(self._from_thread)
        try:
            m.start_midi(self.midi_port.strip())
        except Exception as exc:
            m.stop()
            return False, str(exc) or type(exc).__name__
        self.monitor, self._monitor_hinted = m, False
        return True, "Monitoring: press the key. Nothing is transmitted."

    def stop_monitor(self):
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None
            self._try_at = 0.0                                    # the keyer has it back

    # ---- called often -------------------------------------------------------------------------------------------
    def refresh(self):
        """Watch the key and the daemon's replies. Returns what there is to tell the operator, or None."""
        radio, now = self.host.radio, time.monotonic()
        if self.sender.recently(1.0) or self.link.waiting:
            radio.expect_tx(1.0)                              # poll the transmit meters now
        if (self.sender.down or self.link.waiting) and not radio.connected:
            self.stop()                                       # never leave it sending unseen
            return "Stopped: the connection to the radio was lost."
        self._watch_key(now)
        if not self._mixed():                                 # the radio's sound has stopped
            self.sidetone.play_text(None)
            if self.spot and self.sidetone.stream is None:
                self._start_tone()                            # SPOT goes on alone
        text, self.pending = self.pending, None
        if self._pending_pitch:
            hz, self._pending_pitch = self._pending_pitch, None
            self.set_pitch(hz)
            if self.spot:
                text = f"SPOT: the tone is at the radio's CW pitch, {hz} Hz. Tune the signal to match it."
        m = self.monitor
        if m is not None and m.count == 0 and not self._monitor_hinted and time.perf_counter() - m.started > 6.0:
            self._monitor_hinted = True
            text = "Nothing received yet. Unplug the device, plug it in, press ↻ and start the Monitor again."
        for _token, took in self.link.poll():
            text = f"Sent, in {took:.1f} s."
        if self.link.overdue(now):
            text = "The keying daemon did not confirm. Is it running, and is its address right? (Settings tab)"
            self.host.log("CW: the keying daemon did not confirm that the message finished")
        return text

    def shutdown(self):
        if self.link.waiting or self.key_on or self.sender.down:
            self.stop()
        self.stop_monitor()
        self.spot = False
        self.disconnect_key()
        self.sidetone.stop()
        self.keyer.close()
        self.sender.close()


class CwWindow(QWidget):
    """K3panel's CW window for the FT-991A. Closing it hides it: a key that is connected stays connected."""
    DEVICE_NOTES = {"None": "No key: macros and the keyboard only."}

    def __init__(self, host):
        super().__init__()
        self.host, self.cfg = host, host.cfg
        self.op = CwOperator(host)
        self.setWindowTitle("FT-991A Companion: CW")
        f = self.font()
        size = f.pointSize() if f.pointSize() > 0 else QApplication.instance().font().pointSize()
        if size > 0:
            f.setPointSize(max(7, size - 1))
            self.setFont(f)
        self.serial = max(1, min(9999, int(self.cfg.get("cw_serial", 1))))
        self._load_profiles()
        self.buttons, self.edit_fields, self.fkey_combos = [], [], []
        self._key_shown = None
        self._rst_mode = None
        self._presence_at = 0.0
        self._log_trouble = None                       # from the sender's thread, for _refresh()
        self.log_sender = LogSender(self._on_log_trouble)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(3)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._main_tab(), "CW")
        self.tabs.addTab(self._edit_tab(), "Edit")
        self.tabs.addTab(self._settings_tab(), "Settings")
        outer.addWidget(self.tabs)
        for name in CW_FKEYS:
            sc = QShortcut(QKeySequence(name), self)
            sc.setContext(Qt.ShortcutContext.ApplicationShortcut)      # from any window of the program
            sc.setAutoRepeat(False)                                    # a key held down must not send it again
            sc.activated.connect(lambda n=name: self._fire_fkey(n))
        self._show_device()
        self.radio_functions = RadioFunctions(
            host, dict(apf=self.apf_btn, bki=self.bk, bkd=self.bk_delay, moc=self.ml), self._say, dict(moc=self.ml_lbl))
        self.resize(self.sizeHint().width(), 640)
        geom = self.cfg.get("cw_geom")
        if geom:
            self.restoreGeometry(QByteArray(base64.b64decode(geom)))
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(100)

    # ---- profiles: each has its macros, function keys and grid ---------------------------------------------
    def _load_profiles(self):
        self.profiles = {}
        saved = self.cfg.get("cw_profiles")
        for name, p in (saved.items() if isinstance(saved, dict) else ()):
            try:
                self.profiles[str(name)] = self._clean_profile(p)
            except (TypeError, ValueError, KeyError, AttributeError):
                self.host.log(f"CW: the macro profile '{name}' could not be read")
        if not self.profiles:
            self.profiles["Default"] = self._clean_profile(dict(rows=3, cols=4, macros=CW_DEFAULT_MACROS, fkeys={}))
            old = self.cfg.get("cw_macros")                            # the five macros of the Tk panel, if changed
            if isinstance(old, (list, tuple)) and len(old) == 5 and tuple(old) != tuple(CWD_MACROS):
                macros = [(f"Macro {i + 1}", cw_convert_old_macro(str(m))) for i, m in enumerate(old)]
                self.profiles["Imported"] = self._clean_profile(
                    dict(rows=2, cols=4, macros=macros, fkeys={f"F{i + 1}": i for i in range(5)}))
                self.cfg["cw_profile"] = "Imported"
        name = self.cfg.get("cw_profile")
        self.profile = name if name in self.profiles else sorted(self.profiles, key=str.lower)[0]

    @staticmethod
    def _clean_profile(p):
        rows, cols = (max(1, min(CW_MACRO_MAX, int(p[k]))) for k in ("rows", "cols"))
        macros = [[str(label), str(text)] for label, text in p["macros"]][:rows * cols]
        macros += [["", ""] for _ in range(rows * cols - len(macros))]
        fkeys = {k: int(v) for k, v in dict(p.get("fkeys", {})).items() if k in CW_FKEYS and 0 <= int(v) < rows * cols}
        out = dict(rows=rows, cols=cols, macros=macros, fkeys=fkeys)
        if p.get("adif_path"):                                         # this profile has a log file of its own
            out["adif_path"] = str(p["adif_path"])
        return out

    @property
    def cur(self):
        return self.profiles[self.profile]

    def save(self):
        self.cfg.update(self.op.settings())
        self.cfg.update(cw_mycall=self.mycall(), cw_serial=self.serial, cw_profiles=self.profiles,
                        cw_profile=self.profile, cw_geom=base64.b64encode(bytes(self.saveGeometry())).decode("ascii"))
        self.host.save_cfg()

    # ---- the CW tab ---------------------------------------------------------------------------------------------
    @staticmethod
    def _button(text, slot, width=None, tip="", check=False):
        b = QPushButton(text)
        b.setCheckable(check)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)         # the space bar must never press a button that sends
        b.clicked.connect(slot)
        if width:
            b.setFixedWidth(width)
        b.setToolTip(tip)
        return b

    def _main_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.addWidget(QLabel("My Call"))
        self.mycall_edit = QLineEdit(str(self.cfg.get("cw_mycall", "")).upper())
        self.mycall_edit.setFixedWidth(76)
        self.mycall_edit.setValidator(Capitals(self))
        self.mycall_edit.editingFinished.connect(self.save)
        top.addWidget(self.mycall_edit)
        top.addWidget(QLabel("WPM"))
        self.wpm = QComboBox()
        self.wpm.setEditable(True)
        self.wpm.addItems([str(n) for n in range(10, 51)])
        self.wpm.setFixedWidth(64)
        self.wpm.setCurrentText(str(self.op.wpm))
        self.wpm.activated.connect(lambda _=0: self._set_wpm())
        self.wpm.lineEdit().editingFinished.connect(self._set_wpm)
        top.addWidget(self.wpm)
        self.apf_btn = self._button("APF", lambda _on: None, check=True, tip="The radio's audio peak filter (CW only)")
        top.addWidget(self.apf_btn)
        top.addStretch(1)
        self.key_lamp = QLabel()
        top.addWidget(self.key_lamp)
        stop = self._button("Stop", self._on_stop, tip="Stop sending, and let the key go, at once")
        stop.setStyleSheet("background-color: #e53935; color: white;")
        top.addWidget(stop)
        top.addWidget(self._button("Log…", self._on_log_setup, tip="Where contacts are logged"))
        lay.addLayout(top)

        prow = QHBoxLayout()
        prow.addWidget(QLabel("Profile"))
        self.profile_combo = QComboBox()
        self.profile_combo.setEditable(True)
        self.profile_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.profile_combo.setFixedWidth(130)
        self.profile_combo.setToolTip("A named set of macros, with its function keys and grid size.\n"
                                      "Pick one to use it. To make one, type a new name and press Save.")
        self.profile_combo.activated.connect(lambda _=0: self.select_profile(self.profile_combo.currentText()))
        prow.addWidget(self.profile_combo)
        prow.addWidget(self._button("Save", self._save_profile, 52, "Keep the macros under this profile name"))
        prow.addWidget(self._button("Del", self._delete_profile, 44, "Delete this profile"))
        prow.addStretch(1)
        self.utc = QLabel()
        self.utc.setStyleSheet('font-family: Menlo, Consolas, "DejaVu Sans Mono", "Courier New"; '
                               "font-weight: bold; color: #2e7d32;")
        prow.addWidget(self.utc)
        lay.addLayout(prow)

        grid_host = QWidget()
        self.grid = QGridLayout(grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(5)
        grow = QHBoxLayout()
        grow.addWidget(grid_host)
        grow.addStretch(1)
        side = QVBoxLayout()                                       # what K3panel does not have, beside the macros
        side.setSpacing(5)
        self.spot_btn = self._button("SPOT", self._on_spot, check=True,
                                     tip="Hold a tone at the radio's CW pitch, to tune a signal to match it")
        for b in (self._button("Zero in", lambda: self._say(*self.op.zero_in()),
                               tip="The radio tunes itself to the signal it hears"), self.spot_btn):
            b.setMinimumHeight(32)
            b.setFixedWidth(80)
            side.addWidget(b)
        side.addStretch(1)
        grow.addLayout(side)
        lay.addLayout(grow)

        qso = QHBoxLayout()

        def field(label, width, text="", tip="", most=0):
            qso.addWidget(QLabel(label))
            e = QLineEdit(text)
            e.setFixedWidth(width)
            e.setToolTip(tip)
            if most:
                e.setMaxLength(most)
            qso.addWidget(e)
            return e
        self.call_entry = field("Call", 88, tip="Their call sign: <CALL> in a macro")
        self.rst_entry = field("RST", 44, self.default_rst(), "The report you send: <RST> in a macro")
        self.rst_r_entry = field("R", 44, self.default_rst(), "The report you received")
        self.nr_entry = field("CNT", 50, str(self.serial), "The serial number you send: <CNTR> in a macro", 4)
        self.nr_entry.editingFinished.connect(self._read_serial)
        self.nr_rcvd_entry = field("NR", 50, tip="The serial number you received", most=4)
        self.call_entry.setValidator(Capitals(self))
        self.call_entry.editingFinished.connect(self._send_presence)
        qso.addWidget(self._button("Log", self.log_contact, 46, "Log this contact. The time, frequency, band, mode and "
                                                                "power are filled in."))
        qso.addStretch(1)
        lay.addLayout(qso)
        fr = QHBoxLayout()
        self.name_entry, self.qth_entry, self.cmt_entry = QLineEdit(), QLineEdit(), QLineEdit()
        self.name_entry.setFixedWidth(88)
        self.qth_entry.setFixedWidth(108)
        for label, e in (("Name", self.name_entry), ("QTH", self.qth_entry), ("Cmt", self.cmt_entry)):
            fr.addWidget(QLabel(label))
            fr.addWidget(e, 1 if e is self.cmt_entry else 0)
        lay.addLayout(fr)

        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Type CW → Enter")
        self.entry.returnPressed.connect(self._send_typed)
        lay.addWidget(self.entry)
        self.status = QLabel("Ready.")
        self.status.setStyleSheet("color: gray;")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(self.status.fontMetrics().lineSpacing() * 2)      # so that the window stays still
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.status)
        order = (self.call_entry, self.nr_rcvd_entry, self.name_entry, self.qth_entry, self.cmt_entry, self.entry,
                 self.rst_entry, self.rst_r_entry, self.nr_entry)      # Tab from Call goes to NR, as in K3panel
        for a, b in zip(order, order[1:]):
            self.setTabOrder(a, b)
        lay.addStretch(1)
        self._fill_profile_combo()
        self._build_grid()
        return w

    def _build_grid(self):
        for b in self.buttons:
            self.grid.removeWidget(b)
            b.hide()
            b.deleteLater()
        self.buttons = []
        for i in range(len(self.cur["macros"])):
            b = self._button("", lambda _=False, k=i: self.send(self.cur["macros"][k][1]))
            b.setMinimumHeight(32)
            b.setMinimumWidth(80)
            b.setMaximumWidth(96)
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _pos, k=i: self._edit_macro(k))
            self.buttons.append(b)
            self.grid.addWidget(b, i // self.cur["cols"], i % self.cur["cols"])
        self._name_buttons()

    def _name_buttons(self):
        keys = {v: k for k, v in self.cur["fkeys"].items()}
        for i, (b, (label, text)) in enumerate(zip(self.buttons, self.cur["macros"])):
            key = keys.get(i)
            shown = (label or f"({i + 1})").replace("&", "&&")
            b.setText(f"{key}·{shown}" if key else shown)
            b.setToolTip((f"[{key}]  " if key else "") + (text or "(empty: right-click to set it)"))

    def _say(self, ok, text):
        """Show what happened. It is never a dialog: one of those would take the keyboard in the middle of a contact."""
        self.status.setText(text if ok else f"Not done: {text}.")
        self.status.setStyleSheet("color: gray;" if ok else "color: #c62828;")
        return ok

    def mycall(self):
        return cwd_clean(self.mycall_edit.text())

    def _set_wpm(self):
        try:
            wpm = max(WPM_MIN, min(WPM_MAX, int(self.wpm.currentText())))
        except ValueError:
            wpm = self.op.wpm
        self.show_wpm(wpm)
        if wpm != self.op.wpm:
            self.op.set_wpm(wpm)
            self.save()

    def change_wpm(self, steps):
        """Faster or slower, from a knob. It is saved a moment after the last step."""
        self.op.set_wpm(self.op.wpm + steps)
        self.show_wpm(self.op.wpm)
        self.save_timer.start(1000)

    def show_wpm(self, wpm):
        self.wpm.blockSignals(True)
        self.wpm.setCurrentText(str(wpm))
        self.wpm.blockSignals(False)

    def set_serial(self, n):
        self.serial = max(1, min(9999, n))
        self.nr_entry.setText(str(self.serial))
        self.save()

    def _read_serial(self):
        try:
            n = int(self.nr_entry.text())
        except ValueError:
            n = self.serial
        if n != self.serial or self.nr_entry.text() != str(n):
            self.set_serial(n)

    def default_rst(self):
        return default_report(self.host.radio.snapshot().get("mode"))

    def _follow_mode(self):
        """The reports go with the mode: 59 by voice, 599 in CW and data. One that you typed is left alone."""
        mode = self.host.radio.snapshot().get("mode")
        if mode and mode != self._rst_mode:
            self._rst_mode = mode
            for e in (self.rst_entry, self.rst_r_entry):
                if e.text().strip() in ("59", "599", ""):
                    e.setText(default_report(mode))

    # ---- logging -----------------------------------------------------------------------------------------------------
    def log_path(self):
        """The ADIF file: the macro profile's own, or the usual one."""
        return self.cur.get("adif_path") or log_settings(self.cfg)["adif_path"]

    def log_contact(self, *_):
        """Log the contact in the fields, and clear them. If the file cannot be written they stay, to try again."""
        call = self.call_entry.text().strip().upper()
        if not call:
            return self._say(False, "type their call sign in Call before logging")
        snap, c = self.host.radio.snapshot(), log_settings(self.cfg)
        if not snap.get("freq") or not LOG_MODES.get(snap.get("mode")):
            return self._say(False, "the radio's frequency and mode are not known, so nothing was logged")
        if not (c["adif"] or c["udp"] or c["n3fjp"]):
            return self._say(False, "logging is switched off: press Log…")
        self._read_serial()
        q = make_contact(snap, call, self.rst_entry.text().strip(), self.rst_r_entry.text().strip(), str(self.serial),
                         self.nr_rcvd_entry.text().strip(), self.name_entry.text(), self.qth_entry.text(),
                         self.cmt_entry.text(), self.mycall(), c["grid"])
        self.host.log("Logged: " + q["record"].strip())                 # a last resort, if all else fails
        if c["adif"]:
            try:
                append_adif(self.log_path(), q["record"])
            except OSError as exc:
                return self._say(False, f"the log file could not be written ({exc}), so this contact was not logged")
        if c["udp"]:
            self.log_sender.udp(c["udp_host"], c["udp_port"], *wx_logged(log_ident(c), q, c["sideband"]))
        if c["n3fjp"]:
            self.log_sender.n3fjp(c["n3fjp_host"], c["n3fjp_port"], q["record"])
        f = dict(q["fields"])
        for e in (self.call_entry, self.nr_rcvd_entry, self.name_entry, self.qth_entry, self.cmt_entry):
            e.clear()
        for e in (self.rst_entry, self.rst_r_entry):
            e.setText(self.default_rst())
        self.call_entry.setFocus()
        return self._say(True, f"Logged {call}, {f['mode']} {f['band']}.")

    def _send_presence(self):
        """Every 15 seconds, as WSJT-X does, and when a call is typed."""
        self._presence_at = time.monotonic() + 15.0
        c, s = log_settings(self.cfg), self.host.radio.snapshot()
        if c["udp"]:
            self.log_sender.udp(c["udp_host"], c["udp_port"], wx_heartbeat(log_ident(c)),
                                wx_status(log_ident(c), s.get("freq") or 0, LOG_MODES.get(s.get("mode"), ("",))[0],
                                          self.mycall(), c["grid"], self.call_entry.text().strip().upper(),
                                          self.rst_entry.text().strip()), quiet=True)

    def _on_log_setup(self):
        c = log_settings(self.cfg)
        d = self.log_dialog = QDialog(self)
        d.setWindowTitle("Logging")
        g = QGridLayout(d)
        w = {}

        def line(r, label, key, number=False):
            if number:
                w[key] = QSpinBox()
                w[key].setRange(1, 65535)
                w[key].setValue(c[key])
            else:
                w[key] = QLineEdit(c[key])
                w[key].setMinimumWidth(240)
            g.addWidget(QLabel(label), r, 0)
            g.addWidget(w[key], r, 1)

        def check(r, label, key):
            w[key] = QCheckBox(label)
            w[key].setChecked(c[key])
            g.addWidget(w[key], r, 0, 1, 2)
        check(0, "Keep an ADIF file", "adif")
        line(1, "File", "adif_path")
        own = QCheckBox(f"Use this file only with the macro profile {self.profile}")
        own.setToolTip("For a contest log, for example. The other profiles keep the usual file.")
        own.setChecked("adif_path" in self.cur)
        w["adif_path"].setText(self.log_path())
        g.addWidget(own, 2, 0, 1, 2)
        check(3, "Send to a logging program over UDP (as WSJT-X does)", "udp")
        line(4, "Address", "udp_host")
        line(5, "Port", "udp_port", True)
        line(6, "Name for this station", "udp_id")
        check(7, "Say USB or LSB there, not SSB", "sideband")
        w["sideband"].setToolTip("For QLog and N1MM. Switch it off for CQRLOG, which would log the mode as USB, not SSB. "
                                 "The ADIF file always has both.")
        check(8, "Have QLog look up a call when you leave the Call box", "lookup")
        w["lookup"].setToolTip("It adds WRITELOG to the name above. QLog then shows the name, QTH and earlier contacts "
                               "without waiting for a grid.")
        check(9, "Send to an N3FJP program", "n3fjp")
        line(10, "Address", "n3fjp_host")
        line(11, "Port", "n3fjp_port", True)
        line(12, "My grid", "grid")
        g.addWidget(self._note("Port 2237 is the usual one for QLog, CQRLOG and N1MM. In N3FJP, switch on its TCP API in "
                               "Settings; the usual port is 1100."), 13, 0, 1, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        g.addWidget(buttons, 14, 0, 1, 2)

        def keep():
            new = {k: x.isChecked() if isinstance(x, QCheckBox) else x.value() if isinstance(x, QSpinBox) else
                   x.text().strip() or LOG_DEFAULTS[k] for k, x in w.items()}
            new["grid"] = new["grid"][:2].upper() + new["grid"][2:4] + new["grid"][4:].lower()
            path, usual = new.pop("adif_path"), c["adif_path"]
            self.cur.pop("adif_path", None)
            if own.isChecked():
                self.cur["adif_path"] = path
            else:
                usual = path
            self.cfg["logging"] = dict(new, adif_path=usual)
            self.save()
            self._presence_at = 0.0
        d.accepted.connect(keep)
        d.open()                                                        # the window goes on working meanwhile

    def send(self, value):
        """Send a macro or typed text. Returns True if it went. The action tags act only after it has: the serial
        number must not move on for an exchange that was never sent."""
        self._set_wpm()                                    # a speed or a number just typed counts, Enter or not
        self._read_serial()
        text, problem = cw_expand(value, self.mycall(), cwd_clean(self.call_entry.text()),
                                  self.rst_entry.text().strip(), self.serial)
        if problem:
            return self._say(False, problem)
        tags = [t.upper() for t in re.findall(r"<([A-Za-z]+)>", value)]
        if text:
            ok, info = self.op.send_text(text)
            if not self._say(ok, "TX: " + info if ok else info):
                return False
        elif not any(t in CW_ACTIONS for t in tags):
            return self._say(False, "this macro is empty (right-click it to set it)")
        if "LOG" in tags:                                  # before the number moves on: it logs the one that was sent
            if not self.log_contact():
                return True                                # it was sent. The number and the fields stay as they are.
        step = tags.count("INCR") - tags.count("DECR")
        if step:
            self.set_serial(self.serial + step)
        if "CLRLOG" in tags:
            self.call_entry.clear()
            for e in (self.rst_entry, self.rst_r_entry):
                e.setText(self.default_rst())
        return True

    def _send_typed(self):
        if self.entry.text().strip() and self.send(self.entry.text()):
            self.entry.clear()

    def _fire_fkey(self, name):
        i = self.cur["fkeys"].get(name)
        if i is not None:
            self.send(self.cur["macros"][i][1])

    def _on_stop(self):
        self._say(True, "Stopped.") if self.op.stop() else self._say(False, "the stop could not be sent")

    def _on_spot(self, on):
        if not self._say(*self.op.set_spot(on)):
            self.spot_btn.setChecked(False)

    # ---- the profile row ---------------------------------------------------------------------------------------
    def _fill_profile_combo(self):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(sorted(self.profiles, key=str.lower))
        self.profile_combo.setCurrentText(self.profile)
        self.profile_combo.blockSignals(False)

    def select_profile(self, name):
        if name not in self.profiles:
            return
        self.profile = name
        self._fill_profile_combo()
        for spin, key in ((self.rows_spin, "rows"), (self.cols_spin, "cols")):
            spin.blockSignals(True)
            spin.setValue(self.cur[key])
            spin.blockSignals(False)
        self._build_grid()
        self._build_edit()
        self.save()

    def _save_profile(self):
        name = self.profile_combo.currentText().strip()
        if not name:
            return self._say(False, "type a name for the profile first")
        if name != self.profile and name in self.profiles:
            self.profile_combo.setCurrentText(self.profile)
            return self._say(False, f"there is a profile named {name} already; pick it from the list to use it")
        if name != self.profile:
            self.profiles[name] = self._clean_profile(self.cur)
        self.select_profile(name)
        return self._say(True, f"Profile {name} saved.")

    def _delete_profile(self):
        if len(self.profiles) == 1:
            return self._say(False, "this is the only profile")
        gone = self.profile
        del self.profiles[gone]
        self.select_profile(sorted(self.profiles, key=str.lower)[0])
        return self._say(True, f"Profile {gone} deleted.")

    # ---- the Edit tab --------------------------------------------------------------------------------------------
    @staticmethod
    def _note(text):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)          # the <TAGS> are not HTML
        label.setStyleSheet("color: gray;")
        label.setWordWrap(True)
        return label

    def _edit_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(self._note("Label is what the button shows, CW text is what is sent, and Key is a function key "
                                 "that sends it. A change is kept when you leave the field."))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        lay.addWidget(self.scroll, 1)
        lay.addWidget(self._note("Tags: " + " ".join(f"<{t}>" for t in CW_TAGS) + "\nProsigns: " +
                                 " ".join(f"<{t}>" for t in CW_PROSIGNS)))
        self._build_edit()
        return w

    def _build_edit(self):
        host = QWidget()
        lay = QGridLayout(host)
        lay.setColumnStretch(2, 1)
        self.edit_fields, self.fkey_combos = [], []
        for col, text in enumerate(("#", "Label", "CW text", "Key")):
            lay.addWidget(QLabel(text), 0, col)
        for i, (label, text) in enumerate(self.cur["macros"]):
            a, b, key = QLineEdit(label), QLineEdit(text), QComboBox()
            a.setFixedWidth(110)
            key.addItems(("—",) + CW_FKEYS)
            key.setFixedWidth(64)
            for e in (a, b):
                e.editingFinished.connect(lambda k=i: self._on_edit(k))
            key.activated.connect(lambda _=0, k=i: self._on_fkey(k))
            for col, item in enumerate((QLabel(str(i + 1)), a, b, key)):
                lay.addWidget(item, i + 1, col)
            self.edit_fields.append((a, b))
            self.fkey_combos.append(key)
        lay.setRowStretch(len(self.edit_fields) + 1, 1)
        self.scroll.setWidget(host)                             # the old one is deleted by Qt
        self._show_fkeys()

    def _show_fkeys(self):
        keys = {v: k for k, v in self.cur["fkeys"].items()}
        for i, combo in enumerate(self.fkey_combos):
            combo.setCurrentText(keys.get(i, "—"))

    def _on_edit(self, i):
        if i < len(self.edit_fields) and i < len(self.cur["macros"]):
            new = [e.text() for e in self.edit_fields[i]]
            if new != self.cur["macros"][i]:
                self.cur["macros"][i] = new
                self._name_buttons()
                self.save()

    def _on_fkey(self, i):
        keys, key = self.cur["fkeys"], self.fkey_combos[i].currentText()
        for k in [k for k, v in keys.items() if v == i]:       # one key for a macro, and one macro for a key
            del keys[k]
        if key in CW_FKEYS:
            keys[key] = i
        self._show_fkeys()
        self._name_buttons()
        self.save()

    def _edit_macro(self, i):
        self.tabs.setCurrentIndex(1)
        self.edit_fields[i][1].setFocus()
        self.edit_fields[i][1].selectAll()
        self.scroll.ensureWidgetVisible(self.edit_fields[i][1])

    # ---- the Settings tab ----------------------------------------------------------------------------------------
    def _settings_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("Radio")
        g = QGridLayout(box)
        self.ml, self.ml_lbl = QSlider(Qt.Orientation.Horizontal), QLabel("—")
        self.ml.setToolTip("The level of the sidetone that the radio makes (MONI)")
        self.ml_lbl.setMinimumWidth(28)
        self.bk = QCheckBox("Break-in")
        self.bk.setToolTip("The radio transmits while it is keyed. Off: keying makes only a sidetone.")
        self.bk_delay = QSpinBox()
        self.bk_delay.setSuffix(" ms")
        self.bk_delay.setToolTip("How long the radio keeps transmitting after the last element")
        g.addWidget(QLabel("Radio sidetone"), 0, 0)
        g.addWidget(self.ml, 0, 1)
        g.addWidget(self.ml_lbl, 0, 2)
        row = QHBoxLayout()
        row.addWidget(self.bk)
        row.addSpacing(12)
        row.addWidget(QLabel("Delay"))
        row.addWidget(self.bk_delay)
        row.addStretch(1)
        g.addLayout(row, 1, 0, 1, 3)
        lay.addWidget(box)

        box = QGroupBox("Macro grid")
        row = QHBoxLayout(box)
        self.rows_spin, self.cols_spin = QSpinBox(), QSpinBox()
        for label, spin, key in (("Rows", self.rows_spin, "rows"), ("Columns", self.cols_spin, "cols")):
            spin.setRange(1, CW_MACRO_MAX)
            spin.setValue(self.cur[key])
            spin.valueChanged.connect(self._on_grid)
            row.addWidget(QLabel(label))
            row.addWidget(spin)
        row.addStretch(1)
        lay.addWidget(box)

        box = QGroupBox("Keying daemon (on the radio's computer)")
        g = QGridLayout(box)
        self.host_edit, self.text_port, self.key_port = (QLineEdit(t) for t in (
            self.op.cwd_host, self.op.cwd_port, self.op.keyd_port))
        self.host_edit.setToolTip("Leave it empty to use the address of the radio connection")
        self.text_port.setFixedWidth(60)
        self.key_port.setFixedWidth(60)
        g.addWidget(QLabel("Address"), 0, 0)
        g.addWidget(self.host_edit, 0, 1)
        row = QHBoxLayout()
        for item in (self.text_port, QLabel("Key port"), self.key_port):
            row.addWidget(item)
        row.addStretch(1)
        g.addWidget(QLabel("Text port"), 1, 0)
        g.addLayout(row, 1, 1)
        for e in (self.host_edit, self.text_port, self.key_port):
            e.editingFinished.connect(self._on_address)
        lay.addWidget(box)

        box = QGroupBox("Keying device")
        g = QGridLayout(box)
        g.setColumnStretch(1, 1)
        op = self.op

        def add(r, label, widget, extra=None):
            g.addWidget(QLabel(label), r, 0)
            g.addWidget(widget, r, 1)
            if extra is not None:
                g.addWidget(extra, r, 2)
        self.dev = QComboBox()
        self.dev.addItems(KEYER_DEVICES)
        self.dev.setCurrentText(op.device)
        self.dev.activated.connect(self._on_device)
        add(0, "Device", self.dev, self._button("↻", self._on_rescan, 34, "Look for the device now, and connect it"))
        self.port = QComboBox()
        self.port.activated.connect(self._on_keyer)
        add(1, "MIDI port", self.port)
        self.mode = QComboBox()
        self.mode.activated.connect(self._on_keyer)
        self.swap = QCheckBox("Swap paddles")
        self.swap.setChecked(op.swap)
        self.swap.clicked.connect(self._on_keyer)
        add(2, "Keyer mode", self.mode, self.swap)
        self.weight = QDoubleSpinBox()
        self.weight.setRange(0.70, 1.30)
        self.weight.setSingleStep(0.05)
        self.weight.setValue(op.weight)
        self.weight.setToolTip("1.00 is standard. Below it the marks are lighter, above it heavier; the speed stays the "
                               "same.\nIt is for the computer's keyer: a Vail adapter times its own elements.")
        self.weight.valueChanged.connect(lambda v: (self.op.set_weight(v), self.save()))
        add(3, "Weight", self.weight)
        self.memory = QSpinBox()
        self.memory.setRange(0, 100)
        self.memory.setSuffix(" %")
        self.memory.setValue(op.memory)
        self.memory.setKeyboardTracking(False)
        self.memory.setToolTip("How late in a dah a dit paddle must still be closed to be remembered (iambic B)")
        self.memory.valueChanged.connect(self._on_keyer)
        add(4, "Dit memory", self.memory)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(op.volume)
        self.vol.valueChanged.connect(self.op.set_volume)
        self.vol.sliderReleased.connect(self.save)
        self.pitch = QSpinBox()
        self.pitch.setRange(200, 2000)
        self.pitch.setSingleStep(10)
        self.pitch.setSuffix(" Hz")
        self.pitch.setValue(op.pitch)
        self.pitch.setKeyboardTracking(False)
        self.pitch.valueChanged.connect(lambda v: (self.op.set_pitch(v), self.save()))
        add(5, "Sidetone", self.vol, self.pitch)
        self.comp_tone = QCheckBox("Computer sidetone (Vail Audio)")
        self.comp_tone.setToolTip("A Vail Audio adapter makes its own sidetone. Tick this to silence it and hear the "
                                  "computer's instead.")
        self.comp_tone.setChecked(op.vail_computer_tone)
        self.comp_tone.clicked.connect(self._on_keyer)
        g.addWidget(self.comp_tone, 6, 0, 1, 3)
        row = QHBoxLayout()
        self.test_btn = QPushButton("Test key (hold)")
        self.test_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.test_btn.setToolTip("Keys the radio while you hold it.")
        self.test_btn.pressed.connect(self._on_test_down)
        self.test_btn.released.connect(lambda: self.op.test_key(False))
        self.mon_btn = self._button("Monitor", self._on_monitor,
                                    tip="Shows what the device sends when you press it. Nothing is transmitted.")
        row.addWidget(self.test_btn)
        row.addWidget(self.mon_btn)
        row.addStretch(1)
        g.addLayout(row, 7, 0, 1, 3)
        self.dev_note = self._note("")
        g.addWidget(self.dev_note, 8, 0, 1, 3)
        lay.addWidget(box)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(w)
        for x in (w, scroll.viewport()):
            x.setAutoFillBackground(False)                         # the tab's own background, as on the other tabs
        scroll.setMinimumWidth(w.minimumSizeHint().width() + 20)
        # The wheel scrolls this page. Over a control it would change a setting that keys the radio.
        self.guard = WheelGuard(w)
        return scroll

    def _on_grid(self):
        p = self.cur
        p["rows"], p["cols"] = self.rows_spin.value(), self.cols_spin.value()
        self.profiles[self.profile] = self._clean_profile(p)
        self._build_grid()
        self._build_edit()
        self.save()

    def _on_address(self):
        self.op.cwd_host = self.host_edit.text().strip()
        self.op.cwd_port, self.op.keyd_port = self.text_port.text().strip(), self.key_port.text().strip()
        self._reopened()

    def _on_device(self):
        """Another kind of device: its own list of modes, and a port of its own kind if there is one."""
        self.op.stop_monitor()
        self.op.device = self.dev.currentText()
        self._show_device()
        self.refresh_ports(prefer=True)
        self._on_keyer()

    def _on_rescan(self):
        self.op.disconnect_key("looking again")
        self.refresh_ports(force=True)
        self._on_keyer()

    def _show_key(self):
        """The lamp on the CW tab, and the line under the device: is the key there?"""
        op = self.op
        if op.device == "None":
            now = ("", "", self.DEVICE_NOTES["None"])
        elif op.monitor is not None:
            now = ("Key", "gray", None)
        elif op.key_on:
            now = ("● Key", "#2e7d32", f"Connected: {op.key_state}.")
        else:
            now = ("○ Key", "#c62828", f"Not connected: {op.key_state or 'looking for it'}.")
        if now != self._key_shown:
            self._key_shown = now
            self.key_lamp.setText(now[0])
            self.key_lamp.setStyleSheet(f"color: {now[1] or 'gray'}; font-weight: bold;")
            self.key_lamp.setToolTip(now[2] or "")
            if now[2]:
                self.dev_note.setText(now[2])
            if op.key_on and self.port.currentText() != op.midi_port:      # it was found under another name
                if self.port.findText(op.midi_port) < 0:
                    self.port.addItem(op.midi_port)
                self.port.setCurrentText(op.midi_port)

    def _show_device(self):
        op, vail = self.op, self.op.device.startswith("Vail")
        self.mode.clear()
        self.mode.addItems(VAIL_MODES_OFFERED if vail else KEYER_MODES)
        self.mode.setCurrentText(op.vail_mode if vail else op.mode)
        paddles = op.device == "HaliKey paddles"
        self.mode.setEnabled(vail or paddles)
        self.swap.setEnabled(vail or paddles)
        for x in (self.weight, self.memory):
            x.setEnabled(paddles)
        self.comp_tone.setEnabled(vail)
        if self.port.count() == 0:                                 # nothing asks the system about MIDI at start-up
            self.port.addItem(op.midi_port or "(press ↻ to look)")
        self._show_monitor()

    def _show_monitor(self):
        self.mon_btn.setText("Stop monitor" if self.op.monitor is not None else "Monitor")

    def refresh_ports(self, force=False, prefer=False):
        op = self.op
        ports = MidiPaddles.ports(force=force) if op.device != "None" else []
        op.pick_port(ports, prefer)
        self.port.clear()
        names = ports + ([op.midi_port] if op.midi_port and op.midi_port not in ports else [])
        self.port.addItems(names or ["(no MIDI ports)"])
        if op.midi_port:
            self.port.setCurrentText(op.midi_port)
        if op.device != "None" and MidiSupport.result is not None and not MidiSupport.result[0]:
            self.op.key_state = MidiSupport.result[1].rstrip(".")

    def _on_keyer(self, *_):
        op, port = self.op, self.port.currentText()
        if port and not port.startswith("("):
            op.midi_port = port
        if op.device.startswith("Vail"):
            op.vail_mode = self.mode.currentText()
        else:
            op.mode = self.mode.currentText()
        op.swap, op.memory = self.swap.isChecked(), self.memory.value()
        op.vail_computer_tone = self.comp_tone.isChecked()
        self._reopened()

    def _reopened(self):
        self.op.key_changed()
        self._show_monitor()
        self.save()

    def _on_test_down(self):
        ok, why = self.op.test_key(True)
        if not ok:
            self._say(False, why)
            self.dev_note.setText(f"Not keyed: {why}.")

    def _on_monitor(self):
        if self.op.monitor is not None:
            self.op.stop_monitor()
            self.dev_note.setText("Monitor stopped.")
        else:
            ok, text = self.op.start_monitor()
            self._say(ok, text)
            self.dev_note.setText(text if ok else f"Not started: {text}.")
        self._show_monitor()

    # ---- the clock of the window ----------------------------------------------------------------------------------
    def _on_log_trouble(self, text):
        self._log_trouble = text
        self.host.log(text)

    def _refresh(self):
        self._follow_mode()
        if time.monotonic() >= self._presence_at:
            self._send_presence()
        if self._log_trouble:
            text, self._log_trouble = self._log_trouble, None
            self.status.setText(text + ". (It is in the log file and in the log on the Server tab.)"
                                if log_settings(self.cfg)["adif"] else text + ". (It is in the log on the Server tab.)")
            self.status.setStyleSheet("color: #c62828;")
        text = self.op.refresh()
        if text:
            self._say(True, text)
            if self.op.monitor is not None:
                self.dev_note.setText(text)
        self._show_key()
        if self.pitch.value() != self.op.pitch and not self.pitch.hasFocus():
            self.pitch.blockSignals(True)
            self.pitch.setValue(self.op.pitch)
            self.pitch.blockSignals(False)
        if self.isVisible():
            self.utc.setText(time.strftime("%H:%M:%S UTC", time.gmtime()))
            self.radio_functions.refresh()

    def showEvent(self, ev):
        self.radio_functions.read_at = 0.0
        super().showEvent(ev)

    def closeEvent(self, ev):
        self.op.test_key(False)                                     # a window that is gone must not hold the key down
        self.save()
        super().closeEvent(ev)

    def shutdown(self):
        """The program is closing."""
        self.timer.stop()
        self.save()
        self.op.shutdown()
        self.log_sender.close()
