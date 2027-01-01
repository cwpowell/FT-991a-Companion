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

"""CW keying, without a user interface: the link to cwdaemon, the key events for keying-daemon.py, the keyer, the
sidetone and the MIDI keys and paddles (which are read in a helper process: this file, run with --midi-helper)."""
import collections
import json
import math
import os
import queue
import socket
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

CWD_OK = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,?/=:;'\"@()*!&<>")
CWD_CHUNK = 120          # cwdaemon takes one network packet per request: keep each short
CWD_PORT = 6789
CWD_MACROS = ("CQ CQ CQ DE [MYCALL] [MYCALL] K", "[CALL] DE [MYCALL] K", "TU 73 DE [MYCALL] <",
              "QRZ? DE [MYCALL] K", "AGN PSE ?")


def cwd_clean(text):
    """What cwdaemon can send: capitals, digits, space and . , ? / = : ; ' " @ and its prosign
    characters (* AR, = BT, < SK, ( KN, ! SN, & AS, > BK). A + or - would change its speed in the
    middle of a message, and ~ adds a half space, so they are left out."""
    kept = "".join(c for c in text.upper() if c in CWD_OK)
    return " ".join(kept.split())


def cwd_chunks(text, size=CWD_CHUNK):
    out, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > size:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        out.append(line)
    return out


class CwDaemonLink:
    """The panel's link to cwdaemon, a small free program that runs on the radio's computer and keys
    the radio through the DTR line of its second USB serial port. The Morse timing is done there, in
    the radio's computer, so the network cannot spoil it. The link is UDP: a text message is sent as
    it is, and a few escape codes (ESC 2 <wpm> sets the speed, ESC 4 aborts) control it. To know when
    a message has finished, the panel puts "ESC h <token>" in front of the last part: cwdaemon then
    sends the token back when it has finished sending."""
    ESC = "\x1b"

    def __init__(self):
        self.sock = None
        self.counter = 0
        self.waiting = {}                 # token -> (time sent, seconds it should take)

    def _sock(self):
        if self.sock is None:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock.setblocking(False)
        return self.sock

    def send(self, target, text):
        self._sock().sendto(text.encode("ascii", "ignore"), target)

    @staticmethod
    def seconds_for(text, wpm):
        return len(text) * 9 * 1.2 / max(5, wpm)          # a generous 9 dots a character

    def message(self, target, text, wpm):
        """Send text at wpm words a minute. Returns the token that will come back when it ends."""
        self.counter += 1
        token = f"k{self.counter}"
        self.send(target, f"{self.ESC}2{int(wpm)}")
        parts = cwd_chunks(text)
        for part in parts[:-1]:
            self.send(target, part)
        self.send(target, f"{self.ESC}h{token}")
        self.send(target, parts[-1])
        self.waiting[token] = (time.monotonic(), self.seconds_for(text, wpm))
        return token

    def abort(self, target):
        self.send(target, f"{self.ESC}4")
        self.waiting.clear()

    def poll(self):
        """Tokens that have come back, with the seconds each took."""
        done = []
        while True:
            try:
                data, _addr = self._sock().recvfrom(200)
            except (BlockingIOError, OSError):
                break
            reply = data.decode("ascii", "ignore").strip()
            if reply.startswith("h") and reply[1:] in self.waiting:
                sent, _expected = self.waiting.pop(reply[1:])
                done.append((reply[1:], time.monotonic() - sent))
        return done

    def overdue(self, now, grace=4.0):
        late = [t for t, (sent, expected) in self.waiting.items() if now - sent > expected + grace]
        for t in late:
            del self.waiting[t]
        return late


KEYD_PORT = 6790

CW_MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
    "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
    "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-", "5": ".....",
    "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "/": "-..-.", ":": "---...", ";": "-.-.-.",
    "'": ".----.", '"': ".-..-.", "@": ".--.-.", ")": "-.--.-",
    "=": "-...-", "*": ".-.-.", "<": "...-.-", "(": "-.--.", "!": "...-.", "&": ".-...", ">": "-...-.-",
}


def cw_morse_events(text, wpm):
    """Text as (seconds from the start, key down?) events, and the total time: the Morse timing that the keying daemon
    and cwdaemon use (a dot is 1.2/wpm seconds, a dash three dots, a gap in a letter one, between letters three, between
    words seven). It lets the panel sound what the daemon is sending."""
    dot = 1.2 / max(4, wpm)
    t, events, first = 0.0, [], True
    for word in text.upper().split():
        if not first:
            t += 4 * dot
        first = False
        for ch in word:
            pattern = CW_MORSE.get(ch)
            if not pattern:
                continue
            for el in pattern:
                events.append((t, True))
                t += dot if el == "." else 3 * dot
                events.append((t, False))
                t += dot
            t += 2 * dot
    return events, t


class KeyEventSender:
    """Sends key-down and key-up to keying-daemon.py, which runs on the radio's computer and keys the radio
    through a serial line, replaying the events after a fixed delay so that their spacing is exactly the
    spacing made here. The packet layout is described in keying-daemon.py.

    Every packet carries this program's clock (milliseconds since the sender was made) and repeats the last
    few events, so that a lost packet is repaired by the next one. While it is armed, a ping goes out every
    100 ms: the daemon learns how long packets take from them before the first element arrives, and notices
    a broken connection while the key is down. Each event packet is sent twice, a few milliseconds apart.
    An abort lets the key go at once."""
    MAGIC, VERSION = b"KL", 1
    T_EVENTS, T_PING, T_ABORT = 1, 2, 3
    HEAD = struct.Struct(">2sBBHIIB")
    EVENT = struct.Struct(">IB")
    REPEAT, PING_EVERY, DUPLICATE_AFTER, HANG = 6, 0.1, 0.008, 1.5

    def __init__(self):
        self.sock = None
        self.target, self.token = None, 0
        self.t0 = time.perf_counter()
        self.seq = 0
        self.recent = collections.deque(maxlen=self.REPEAT)
        self.lock = threading.Lock()
        self.armed, self.down, self.last_edge = False, False, 0.0
        self._stop = threading.Event()
        self._thread = None

    def now_ms(self, at=None):
        return int(((time.perf_counter() if at is None else at) - self.t0) * 1000) & 0xFFFFFFFF

    def set_target(self, host_port, token=0):
        self.target, self.token = host_port, int(token) & 0xFFFF

    def _packet(self, kind, events):
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        return self.HEAD.pack(self.MAGIC, self.VERSION, kind, self.token, self.seq, self.now_ms(), len(events)) + \
            b"".join(self.EVENT.pack(t, int(st)) for t, st in events)

    def _send(self, data):
        if self.target is None:
            return
        if self.sock is None:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.sendto(data, self.target)
        except OSError:
            pass                                         # no route yet: the next ping will try again

    def recently(self, seconds):
        """Is the key down, or was it moved within the last `seconds`?"""
        return self.down or time.perf_counter() - self.last_edge < seconds

    def active(self):
        """Is the key down, or was it moved lately (the radio may still be transmitting)?"""
        return self.down or time.perf_counter() - self.last_edge < self.HANG

    def edge(self, down, at=None):
        """The key went down or up (at: a perf_counter time, if the device knows it better than now)."""
        with self.lock:
            self.recent.append((self.now_ms(at), bool(down)))
            self.down, self.last_edge = bool(down), time.perf_counter()
            data = self._packet(self.T_EVENTS, list(self.recent))
        self._send(data)
        timer = threading.Timer(self.DUPLICATE_AFTER, self._send, (data,))
        timer.daemon = True
        timer.start()

    def ping(self):
        with self.lock:
            data = self._packet(self.T_PING, list(self.recent))
        self._send(data)

    def abort(self):
        """Let the key go now, and forget what was pending."""
        with self.lock:
            self.down, self.recent = False, collections.deque(maxlen=self.REPEAT)
            data = self._packet(self.T_ABORT, [])
        self._send(data)
        timer = threading.Timer(0.01, self._send, (data,))
        timer.daemon = True
        timer.start()

    def arm(self):
        if self.armed:
            return
        self.armed = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._heartbeat, daemon=True)
        self._thread.start()

    def _heartbeat(self):
        while not self._stop.wait(self.PING_EVERY):
            self.ping()

    def disarm(self):
        if self.down:
            self.abort()
        self.armed = False
        self._stop.set()

    def close(self):
        self.abort()
        self.disarm()


# ---- the keyer: paddles and keys become key-down and key-up edges -----------------------------------
# Parts of this section are derived from K4-Companion by Dale Farnsworth, W7DA (Copyright (C) 2025,
# GPL-3.0-or-later), used with his permission: the iambic decision logic (Keyer.choose_element and
# paddle_timestamps), the way a MIDI paddle's own timing and clock are used (MidiPaddles.handle and
# device_timestamp). They were rewritten for this
# program. K4-Companion sends its keying to a K4; here every element goes to a KeyEventSender instead, and the
# sidetone is simpler. Iambic A, iambic B and the straight key are offered; Ultimatic is not.

KEYER_MODES = ("Iambic B", "Iambic A")
KEYER_DEVICES = ("None", "HaliKey paddles", "HaliKey straight key", "Vail adapter")
KEYER_DEVICE_OLD = {"MIDI paddles": "HaliKey paddles", "MIDI straight key": "HaliKey straight key"}   # names saved before 1.6.0
HALIKEY_DIT, HALIKEY_DAH = 20, 21          # the notes a HaliKey MIDI sends (its Monitor log showed 20 and 21)
DIT_DOWN, DIT_UP, DAH_DOWN, DAH_UP = "dit_down", "dit_up", "dah_down", "dah_up"
LOOKAHEAD = 0.003             # the next element is chosen this long before it starts
# The Vail adapter (and the Vail Audio adapter) runs a keyer of its own and sends its keyed output as MIDI notes 0, 1
# and 2: a note on is the key down and a note off is the key up, so its edges go straight to the keying daemon. The
# Vail Audio adapter also makes its own sidetone, at once, so the panel's tone stays quiet while it keys. Its keyer
# modes, in the order its firmware numbers them (the program change). Passthrough (0) would hand the raw paddles to a
# software keyer and is not offered. The configuration it is sent follows W7DA's K4-Companion, as K3panel does.
VAIL_NOTES = (0, 1, 2)
VAIL_KEYER_MODES = ("Passthrough", "Straight Key (cootie)", "Bug (semi-automatic)", "Electric Bug", "Single Dot",
                    "Ultimatic", "Plain Iambic", "Iambic A", "Iambic B", "Keyahead")
VAIL_MODES_OFFERED = VAIL_KEYER_MODES[1:]
VAIL_AUDIO_MARKER = "vail audio"     # a port whose name has this (any case) is a Vail Audio adapter: CC8 pitch, CC64 level
VAIL_SIDETONE_SCALE = 0.7            # the adapter's sidetone against a full-scale tone, matched by ear (W7DA's value)
MAX_BURST = 30.0              # a paddle held this long without a break is taken to be stuck, and let go


def sleep_until(when):
    """Sleep until time.perf_counter() reaches `when`, accurately: sleep most of it, spin the last moments."""
    while True:
        left = when - time.perf_counter()
        if left <= 0:
            return
        time.sleep(left - 0.0015 if left > 0.003 else 0)


class VailConfig:
    """The MIDI messages that set up a Vail adapter (they go to its MIDI output). Each returns a list of messages."""

    @staticmethod
    def is_audio(port_name):
        return VAIL_AUDIO_MARKER in (port_name or "").lower()

    @staticmethod
    def midi_mode():
        return [[0xB0, 0, 0]]                              # CC0 = 0: MIDI mode

    @staticmethod
    def keyer_mode(mode):
        idx = VAIL_KEYER_MODES.index(mode) if mode in VAIL_KEYER_MODES else VAIL_KEYER_MODES.index("Iambic B")
        return [[0xC0, idx]]                               # program change: the keyer mode

    @staticmethod
    def speed(wpm):
        """CC1: half a dit, in milliseconds (round((1200 / wpm) / 2), as W7DA's K4-Companion sends it)."""
        wpm = max(5, min(99, int(wpm)))
        return [[0xB0, 1, max(1, min(127, round(600 / wpm)))]]

    @staticmethod
    def pitch(hz, audio):
        """A Vail Audio adapter takes its sidetone pitch on CC8 in tens of Hz (exact). Other Vail adapters take a MIDI
        note on CC2, which rounds to the nearest semitone (600 Hz becomes note 74, 587 Hz)."""
        hz = max(100, min(2000, int(hz)))
        if audio:
            return [[0xB0, 8, max(0, min(127, hz // 10))]]
        note = round(69 + 12 * math.log2(hz / 440.0))
        return [[0xB0, 2, max(0, min(127, note))]]

    @staticmethod
    def paddle_swap(reverse):
        return [[0xB0, 3, 0x40 if reverse else 0]]

    @staticmethod
    def sidetone_level(percent, audio):
        """CC64, Vail Audio only: half-dB steps below full scale, 127 full, 0 off. percent is the Volume slider."""
        if not audio:
            return []
        level = max(0.0, min(1.0, percent / 100))
        value = 0 if level <= 0 else max(1, min(127, round(127 + 40 * math.log10(level * VAIL_SIDETONE_SCALE))))
        return [[0xB0, 64, value]]

    @classmethod
    def everything(cls, mode, wpm, hz, reverse, percent, audio):
        return (cls.midi_mode() + cls.keyer_mode(mode) + cls.speed(wpm) + cls.pitch(hz, audio) +
                cls.paddle_swap(reverse) + cls.sidetone_level(percent, audio))


class Sidetone:
    """The tone the operator hears, made here and now, so it does not wait for the radio. It is a sine at the
    CW pitch with soft edges (the level ramps across each audio block), played by sounddevice on the default
    output. Without sounddevice or numpy there is no sidetone, and everything else works."""

    def __init__(self, pitch=600, volume=0.25):
        self.pitch, self.volume = int(pitch), volume
        self.on, self.stream, self.error = False, None, None
        self.failed = False                   # once it cannot start it is not tried again on every key press
        self.spot = False                     # SPOT: the tone is held on, to tune a signal to its pitch
        self._phase, self._level, self.rate = 0.0, 0.0, 48000
        self.device = None                    # the sound output; None is the system's default
        self.mixed = lambda: False            # True while SPOT and text go into the radio's sound (mix), not out by themselves
        self._mix_phase, self._mix_level, self._text = 0.0, 0.0, None

    def start(self):
        if self.stream is not None:
            return True
        if self.failed:
            return False
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as exc:
            self.error, self.failed = f"no sidetone: {type(exc).__name__}", True
            return False
        self._np = np

        def callback(outdata, frames, _time, _status):
            target = 1.0 if (self.on or self.spot and not self.mixed()) else 0.0
            ramp = np.linspace(self._level, target, frames, dtype=np.float32)
            phase = self._phase + (2 * np.pi * self.pitch / self.rate) * np.arange(frames)
            outdata[:, 0] = (np.sin(phase) * ramp * self.volume).astype(np.float32)
            self._phase = float((phase[-1] + 2 * np.pi * self.pitch / self.rate) % (2 * np.pi))
            self._level = target

        try:
            # On a Mac every stream sets the buffer of the whole sound device, for the radio's sound too, and it stays so.
            # "low" is 64 samples: 1.3 ms, in which Python cannot always be ready, and the radio's sound ticks. So did 256,
            # softly. 512 is what the device has by itself. Only a key or paddles need this stream while the radio's sound runs.
            latency = "low"
            if sys.platform == "darwin":
                info = sd.query_devices(self.device, "output") if self.device is not None else sd.query_devices(kind="output")
                latency = float(info["default_low_output_latency"]) + (512 - 64) / self.rate
            self.stream = sd.OutputStream(device=self.device, samplerate=self.rate, channels=1, dtype="float32", latency=latency,
                                          callback=callback)
            self.stream.start()
        except Exception as exc:
            self.stream, self.error, self.failed = None, f"no sidetone: {exc}", True
            return False
        return True

    def key(self, down):
        self.on = bool(down)

    def set_spot(self, on):
        self.spot = bool(on)

    def play_text(self, events):
        """Sound these (seconds, key down?) events, from cw_morse_events, in the radio's sound. None or [] stops it."""
        times, levels = [], []
        for t, down in events or ():
            times += [t, t + 0.005]                       # soft edges
            levels += [0.0, 1.0] if down else [1.0, 0.0]
        self._text = [times, levels, 0] if times else None

    def mix(self, frame, rate):
        """SPOT, and the text that is being sent, added to a frame (16-bit, mono) of the radio's sound. That needs no
        stream of its own (see start). Called by the sound's own thread."""
        text, level = self._text, self._mix_level
        if text is None and not self.spot and level == 0.0:
            return frame
        import numpy as np
        x = np.frombuffer(frame, dtype=np.int16)
        n = np.arange(len(x))
        envelope = np.zeros(len(x))
        if text is not None:
            envelope = np.interp((text[2] + n) / rate, text[0], text[1], left=0.0, right=0.0)
            text[2] += len(x)
            if text[2] / rate > text[0][-1] and self._text is text:
                self._text = None
        if self.spot:
            envelope = np.ones(len(x))
        if abs(envelope[0] - level) > 0.05:               # switched on or off: not with a click
            soft = np.minimum(n / (0.005 * rate), 1.0)
            envelope = level + (envelope - level) * soft
        step = 2 * np.pi * self.pitch / rate
        tone = np.sin(self._mix_phase + step * n) * envelope * self.volume * 32767
        self._mix_phase = float((self._mix_phase + step * len(x)) % (2 * np.pi))
        self._mix_level = float(envelope[-1]) if envelope[-1] > 0.001 else 0.0
        return np.clip(x + tone, -32768, 32767).astype(np.int16).tobytes()

    def set_volume_percent(self, percent):
        """0 to 100 on the volume slider: the square of it, so that the lower half is as useful as the upper."""
        self.volume = 0.5 * (max(0, min(100, int(percent))) / 100) ** 2

    def stop(self):
        self.on = False
        self.spot = False
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None


class Keyer:
    """Turns paddle or key events into elements and sends their edges to a KeyEventSender.

    A straight key's edges go straight through. For paddles (iambic A or B) a burst starts when a paddle
    closes: the first element is chosen at once, and after each element the next one is chosen just before it
    is due, from the history of the paddle events, by the rules in choose_element. Both edges of an element are
    sent when it is chosen, stamped with their true times, so the daemon replays them with exactly that spacing.
    The sidetone sounds for the same stretches, timed here."""
    STRAIGHT_DOWN, STRAIGHT_UP = DIT_DOWN, DIT_UP

    def __init__(self, sender, sidetone=None, log=None):
        self.sender, self.sidetone = sender, sidetone
        self.log = log or (lambda msg: None)
        self.mode = KEYER_MODES[0]
        self.memory_percent = 33              # the dit memory delay, as W7DA's keyer calls it
        self.weighting = 1.0
        self.straight = False
        self.local_tone = True                # False: the device makes its own sidetone (a Vail Audio adapter)
        self.set_speed(20)
        self.history = collections.deque(maxlen=128)
        self.stamps = {DIT_UP: 0.0, DAH_UP: 0.0, DIT_DOWN: 0.0, DAH_DOWN: 0.0}
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.key_down = False
        self.gate = None                      # called when a paddle closes: a reason not to key, or None
        self.on_refused = None                # told the reason, at most every 3 s
        self._refused_at = 0.0
        self._abort = False
        self._closed = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # ---- the element lengths ---------------------------------------------------------------------------
    def set_speed(self, wpm):
        dit = 1.2 / max(4, min(60, int(wpm)))
        delta = (1 - self.weighting) / (1 + self.weighting)
        self.dit_seconds = dit * (1 - delta)
        self.dah_seconds = 3 * dit * (1 - delta)
        self.gap_seconds = dit * (1 + delta)

    def tone_seconds(self, element):
        return self.dit_seconds if element == "." else self.dah_seconds

    # ---- paddle events: from a MIDI or serial source, or the test key -----------------------------------
    def paddle(self, event, timestamp=None):
        """event is DIT_DOWN, DIT_UP, DAH_DOWN or DAH_UP (a straight key uses the dit ones); timestamp is
        when it happened on the perf_counter clock, where the device knows that better than now."""
        ts = time.perf_counter() if timestamp is None else timestamp
        if self.gate is not None and event in (DIT_DOWN, DAH_DOWN):
            why = self.gate()
            if why:
                if self.on_refused and time.perf_counter() - self._refused_at > 3.0:
                    self._refused_at = time.perf_counter()
                    self.on_refused(why)
                return
        if self.straight:
            down = event == DIT_DOWN
            if event in (DIT_DOWN, DIT_UP):
                with self.lock:
                    if down == self.key_down:
                        return
                    self.key_down = down
                    self.sender.edge(down, at=ts)
                    if self.sidetone and self.local_tone:
                        self.sidetone.key(down)
            return
        with self.lock:
            self.stamps[event] = ts
            self.history.append((ts, event))
        self.queue.put(event)

    def release(self):
        """Every key and paddle is let go (a device was closed, or the panel is stopping)."""
        with self.lock:
            if self.key_down:
                self.sender.edge(False)
                self.key_down = False
            if self.sidetone:
                self.sidetone.key(False)
            now = time.perf_counter()
            for up, down in ((DIT_UP, DIT_DOWN), (DAH_UP, DAH_DOWN)):
                if self.stamps[down] > self.stamps[up]:
                    self.stamps[up] = now

    def abort(self):
        """Stop now: the burst, the sidetone, and the key at the radio."""
        self._abort = True
        self.release()
        self.sender.abort()

    # ---- the iambic logic (from W7DA's keyer) --------------------------------------------------------------
    def paddle_timestamps(self, as_of=None):
        """(dit up, dah up, dit down, dah down): when each last happened, as the paddles stood at as_of (a
        perf_counter time), or as they stand now. A reading is about the moment it was due, so an event that
        came after as_of has not happened yet."""
        names = (DIT_UP, DAH_UP, DIT_DOWN, DAH_DOWN)
        if as_of is None:
            return tuple(self.stamps[n] for n in names)
        found = {}
        for ts, ev in reversed(tuple(self.history)):
            if ts > as_of or ev in found:
                continue
            found[ev] = ts
            if len(found) == 4:
                break
        return tuple(found.get(n, self.stamps[n] if self.stamps[n] <= as_of else 0.0) for n in names)

    def choose_element(self, previous_elt, previous_look_ts, previous_heard_ts, as_of=None):
        """The element the paddles, and what is remembered of them, ask for next ('.' or '-'), or None.
        previous_heard_ts is when the previous element started; previous_look_ts is when the paddles were
        last looked at to choose it."""
        dit_up_ts, dah_up_ts, dit_down_ts, dah_down_ts = self.paddle_timestamps(as_of)
        dit_up_memory_delay = self.memory_percent / 100 * (self.dah_seconds + self.gap_seconds)
        heard, look = previous_heard_ts, previous_look_ts
        dit_held = dit_down_ts > dit_up_ts
        dah_held = dah_down_ts > dah_up_ts
        dit, dah = dit_held, dah_held
        if previous_elt is not None:
            # a dit closed during a dah is remembered (iambic A and B)
            dit = dit or (previous_elt == "-" and dit_down_ts > heard)
            if self.mode == "Iambic B":
                # a paddle released during the element just sent is remembered, and one more element goes out
                # for it: a tap made while the element was going out, or a squeeze that was let go of
                dit_tapped = dit_down_ts > look and dit_up_ts - look > dit_up_memory_delay
                dit_squeeze_released = not dah_held and dit_up_ts - heard > dit_up_memory_delay
                dit = dit or (previous_elt == "-" and (dit_tapped or dit_squeeze_released))
                dah_tapped = dah_down_ts > look and dah_up_ts > look
                dah_squeeze_released = not dit_held and dah_up_ts > heard
                dah = dah or (previous_elt == "." and (dah_tapped or dah_squeeze_released))
        if dit and dah:
            if previous_elt is None:
                return "-" if dah_down_ts < dit_down_ts else "."     # the one closed first; a dit if together
            return "-" if previous_elt == "." else "."               # a squeeze alternates
        if dit:
            return "."
        if dah:
            return "-"
        return None

    # ---- the thread that sends a burst ------------------------------------------------------------------------
    def _run(self):
        while not self._closed:
            try:
                self.queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if self._closed:
                return
            if not self.straight:
                self._burst()

    def _send_element(self, elt, start):
        tone = self.tone_seconds(elt)
        self.sender.edge(True, at=start)
        self.sender.edge(False, at=start + tone)
        return tone

    def _burst(self):
        self._abort = False
        elt = self.choose_element(None, None, None)
        if elt is None:
            return
        start = time.perf_counter()
        look = start
        elements = []
        try:
            burst_began = start
            while elt is not None and not self._abort:
                if time.perf_counter() - burst_began > MAX_BURST:
                    self.log(f"keyer: a paddle was held for {MAX_BURST:g} s without a break: taken to be stuck, "
                             f"released. Open the paddles and close them again to key.")
                    self.abort()
                    break
                tone = self._send_element(elt, start)
                elements.append(elt)
                sleep_until(start)
                if self.sidetone:
                    self.sidetone.key(True)
                sleep_until(start + tone)
                if self.sidetone:
                    self.sidetone.key(False)
                next_start = start + tone + self.gap_seconds
                due = next_start - LOOKAHEAD
                sleep_until(due)
                if self._abort:
                    break
                nxt = self.choose_element(elt, look, start, as_of=next_start)
                look = due
                elt, start = nxt, next_start
        finally:
            if self.sidetone:
                self.sidetone.key(False)
            self.log("keyer: " + "".join(elements)) if elements else None

    def close(self):
        self._closed = True
        self._abort = True
        self.queue.put(None)
        self.release()


def rtmidi_probe(path):
    """Run in a separate process (--rtmidi-probe FILE): ask python-rtmidi for the MIDI ports and write them to FILE.
    If the library crashes, only this process dies."""
    import rtmidi
    data = {"in": rtmidi.MidiIn().get_ports(), "out": rtmidi.MidiOut().get_ports()}
    Path(path).write_text(json.dumps(data), encoding="utf-8")
    return 0


class MidiSupport:
    """python-rtmidi is a native library. When it misbehaves it kills the whole program, and Python cannot catch
    that: on one Mac, with Python 3.14, it did so before the window had opened. So the first time MIDI is needed,
    a separate process asks it for the ports, and only if that works is it used in this process. If it does not,
    MIDI paddles are off, with the reason, and everything else (serial paddles, the test key, the text) works."""
    command = None            # a test can replace this: a list, in which "{path}" stands for the result file
    result = None             # (ok, message, input ports, output ports) once it is known
    timeout = 20              # seconds the probe may take
    STILL = "The HaliKey is off; the Test key and the text still work."

    @classmethod
    def advice(cls):
        if sys.version_info >= (3, 14):
            return (f"Python {sys.version_info.major}.{sys.version_info.minor} is very new and python-rtmidi may not "
                    f"support it yet: try Python 3.12 or 3.13, or pip install --upgrade python-rtmidi. {cls.STILL}")
        return f"Try pip install --upgrade --force-reinstall python-rtmidi. {cls.STILL}"

    @classmethod
    def explain(cls, returncode, stderr, doing="asked for the MIDI ports"):
        """What to tell the user when the process that runs python-rtmidi ended badly."""
        tail = (str(stderr or "").strip().splitlines() or ["no message"])[-1][:140]
        crashed = returncode is None or returncode < 0 or "Fatal Python error" in str(stderr) or returncode > 128
        if "No module named" in str(stderr) and "rtmidi" in str(stderr):
            return f"python-rtmidi is not installed (pip install python-rtmidi). {cls.STILL}"
        if crashed:                                    # the library killed its process
            return f"python-rtmidi crashed when {doing} (code {returncode}: {tail}). {cls.advice()}"
        return f"python-rtmidi could not start: {tail}. {cls.STILL}"

    @classmethod
    def check(cls, force=False):
        if cls.result is not None and not force:
            return cls.result
        import subprocess
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        if cls.command:
            cmd = [c.replace("{path}", path) for c in cls.command]
        elif getattr(sys, "frozen", False):
            cmd = [sys.executable, "--rtmidi-probe", path]
        else:
            cmd = [sys.executable, os.path.abspath(__file__), "--rtmidi-probe", path]
        advice = cls.advice()
        still = cls.STILL
        try:
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=cls.timeout)
            data = json.loads(Path(path).read_text(encoding="utf-8") or "null") if run.returncode == 0 else None
            if data is not None:
                cls.result = (True, "", list(data.get("in", [])), list(data.get("out", [])))
            else:
                cls.result = (False, cls.explain(run.returncode, run.stderr), [], [])
        except subprocess.TimeoutExpired:
            cls.result = (False, f"python-rtmidi did not answer within {cls.timeout} s. {advice}", [], [])
        except Exception as exc:
            cls.result = (False, f"python-rtmidi could not be checked: {exc}. {advice}", [], [])
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        return cls.result

    @classmethod
    def require(cls):
        ok, message, _in, _out = cls.check()
        if not ok:
            raise RuntimeError(message)


ALL_MIDI = "(all MIDI inputs)"      # for the Monitor: listen to every MIDI input at once


class _FakeRtmidi:
    """Stands in for python-rtmidi, ONLY when the environment variable FT991A_FAKE_RTMIDI is set. The tests use it to
    try the helper without a MIDI system, to read what it sends to an output, and to make it crash on purpose."""

    def __init__(self):
        self.mode = os.environ.get("FT991A_FAKE_RTMIDI", "")
        self.ports_in = json.loads(os.environ.get("FT991A_FAKE_PORTS_IN", '["Fake MIDI"]'))
        self.ports_out = json.loads(os.environ.get("FT991A_FAKE_PORTS_OUT", '["Fake MIDI"]'))
        self.log = os.environ.get("FT991A_FAKE_LOG")
        self.callbacks = {}
        outer = self

        class MidiIn:
            def __init__(self, *a, **k):
                if outer.mode == "abort_on_construct":
                    os.abort()

            def get_ports(self):
                return list(outer.ports_in)

            def open_port(self, index):
                if outer.mode == "abort_on_open":
                    os.abort()
                self.index = index

            def set_callback(self, callback):
                outer.callbacks[self.index] = callback

            def cancel_callback(self):
                outer.callbacks.pop(getattr(self, "index", None), None)

            def close_port(self):
                pass

        class MidiOut:
            def get_ports(self):
                return list(outer.ports_out)

            def open_port(self, index):
                self.index = index

            def send_message(self, message):
                if outer.log:
                    with open(outer.log, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"out": self.index, "m": list(message)}) + "\n")

            def close_port(self):
                pass

        self.MidiIn, self.MidiOut = MidiIn, MidiOut


def midi_helper_main(port):
    """The MIDI helper process (--midi-helper PORT). It is the ONLY place python-rtmidi is used. python-rtmidi is a native
    library that can kill the process it runs in (on a Mac with Python 3.14 it did, in the middle of keying a
    transmitter), so it runs here, and the panel talks to this process over a socket on this computer: commands
    in (ports, open an input or an output, send), MIDI messages out, each stamped with the time it arrived on
    perf_counter, which is the same clock in every process on a computer. If this process dies, the panel goes on."""
    import socket
    rtmidi = _FakeRtmidi() if os.environ.get("FT991A_FAKE_RTMIDI") else __import__("rtmidi")
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.settimeout(None)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    lock = threading.Lock()

    def emit(obj):
        data = (json.dumps(obj) + "\n").encode("utf-8")
        with lock:
            sock.sendall(data)

    def make_callback(label):
        def callback(event, data=None):
            message, delta = event
            emit({"ev": "midi", "t": time.perf_counter(), "m": list(message), "d": delta, "port": label})
        return callback

    ins, out = [], None
    for line in sock.makefile("r", encoding="utf-8", newline="\n"):
        try:
            cmd = json.loads(line)
        except ValueError:
            continue
        kind = cmd.get("cmd")
        try:
            if kind == "ports":
                emit({"ev": "ports", "in": rtmidi.MidiIn().get_ports(), "out": rtmidi.MidiOut().get_ports()})
            elif kind == "open_in":
                names, want = rtmidi.MidiIn().get_ports(), cmd.get("port", "")
                chosen = list(range(len(names))) if want == ALL_MIDI else \
                    [i for i, n in enumerate(names) if n == want or (want and want in n)][:1]
                if not chosen:
                    emit({"ev": "error", "cmd": kind, "msg": f"MIDI port '{want}' not found; there are {names or 'none'}"})
                    continue
                for i in chosen:
                    midiin = rtmidi.MidiIn()
                    midiin.open_port(i)
                    midiin.set_callback(make_callback(names[i] if len(chosen) > 1 else None))
                    ins.append(midiin)
                emit({"ev": "opened_in", "ports": [names[i] for i in chosen]})
            elif kind == "open_out":
                midiout = rtmidi.MidiOut()
                names, devname = midiout.get_ports(), cmd.get("port", "")
                best, best_len = None, 0
                for index, name in enumerate(names):          # the output whose name best matches the input's
                    for length in range(len(devname), 0, -1):
                        if name.startswith(devname[:length]):
                            if length > best_len:
                                best, best_len = index, length
                            break
                if best is None:
                    emit({"ev": "error", "cmd": kind, "msg": f"no MIDI output port matches '{devname}' (there are {names or 'none'})"})
                    continue
                midiout.open_port(best)
                out = midiout
                emit({"ev": "opened_out", "port": names[best]})
            elif kind == "send":
                if out is not None:
                    out.send_message(cmd["m"])
            elif kind == "fake_emit" and os.environ.get("FT991A_FAKE_RTMIDI"):
                for index, callback in list(rtmidi.callbacks.items()):
                    if cmd.get("input") in (None, index):
                        for ev in cmd["events"]:
                            callback((ev["m"], ev.get("d", 0.0)), None)
                emit({"ev": "emitted"})
            elif kind == "fake_abort" and os.environ.get("FT991A_FAKE_RTMIDI"):
                os.abort()                                    # tests: the helper dies while a port is open
            elif kind == "close":
                break
        except Exception as exc:
            emit({"ev": "error", "cmd": kind, "msg": f"{type(exc).__name__}: {exc}"})
    for midiin in ins:
        try:
            midiin.cancel_callback()
            midiin.close_port()
        except Exception:
            pass
    if out is not None:
        try:
            out.close_port()
        except Exception:
            pass
    return 0


class MidiHelper:
    """The panel's end of the MIDI helper process (see midi_helper_main). It starts the helper, which connects back over a
    socket on this computer, and gives requests with answers (ports, open an input or an output), fire-and-forget
    sends, and MIDI messages handed to on_midi(arrived, message, delta, port) on a reader thread. If the helper dies
    (python-rtmidi crashing), on_lost(code, message) is called, and the panel carries on without MIDI."""

    def __init__(self, on_midi=None, on_lost=None, env=None):
        import subprocess
        self.on_midi, self.on_lost = on_midi, on_lost
        self.replies = queue.Queue()
        self.closing = False
        self.lost = None
        self._errfile = tempfile.TemporaryFile()
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(0.2)
        port = server.getsockname()[1]
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--midi-helper", str(port)]
        else:
            cmd = [sys.executable, os.path.abspath(__file__), "--midi-helper", str(port)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self._errfile,
                                     env=env if env is not None else os.environ.copy())
        self.conn = None
        deadline = time.time() + 15
        while time.time() < deadline and self.conn is None:
            try:
                self.conn, _addr = server.accept()
            except socket.timeout:
                if self.proc.poll() is not None:
                    break
        server.close()
        if self.conn is None:
            rc = self.proc.poll()
            if rc is None:
                self.proc.kill()
            raise RuntimeError(MidiSupport.explain(rc, self._stderr(), "starting"))
        self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.conn.settimeout(None)
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _stderr(self):
        try:
            self._errfile.flush()
            self._errfile.seek(0)
            return self._errfile.read().decode("utf-8", "replace")
        except Exception:
            return ""

    def _read(self):
        try:
            for line in self.conn.makefile("r", encoding="utf-8", newline="\n"):
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("ev") == "midi":
                    if self.on_midi:
                        try:
                            self.on_midi(msg["t"], msg["m"], msg["d"], msg.get("port"))
                        except Exception:
                            pass                              # a handler must never be able to stop the reader
                else:
                    self.replies.put(msg)
        except (OSError, ValueError):
            pass
        try:
            rc = self.proc.wait(timeout=3)
        except Exception:
            rc = None
        self.lost = (rc, self._stderr())
        self.replies.put({"ev": "lost"})
        if not self.closing and self.on_lost:
            try:
                self.on_lost(rc, MidiSupport.explain(rc, self.lost[1], "running"))
            except Exception:
                pass

    def send(self, cmd):
        try:
            self.conn.sendall((json.dumps(cmd) + "\n").encode("utf-8"))
            return True
        except OSError:
            return False

    def request(self, cmd, expect, timeout=10.0):
        """Send a command and wait for its answer (the event named expect). An error from the helper, or its death,
        is a RuntimeError with the reason."""
        if not self.send(cmd):
            raise RuntimeError(MidiSupport.explain(self.proc.poll(), self._stderr(), "running"))
        end = time.time() + timeout
        while True:
            try:
                msg = self.replies.get(timeout=max(0.05, end - time.time()))
            except queue.Empty:
                raise RuntimeError(f"the MIDI helper did not answer within {timeout:g} s")
            if msg.get("ev") == expect:
                return msg
            if msg.get("ev") == "error":
                raise RuntimeError(msg.get("msg", "the MIDI helper reported an error"))
            if msg.get("ev") == "lost":
                raise RuntimeError(MidiSupport.explain(self.lost[0], self.lost[1], "running"))
            if time.time() >= end:
                raise RuntimeError(f"the MIDI helper did not answer within {timeout:g} s")

    def close(self):
        self.closing = True
        self.send({"cmd": "close"})
        try:
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()
        try:
            self.conn.close()
        except Exception:
            pass
        try:
            self._errfile.close()
        except Exception:
            pass


class DeviceMonitor:
    """Only looks. It reports what the HaliKey MIDI sends (the notes and their timing), so that it can be checked without
    keying anything. The MIDI work is done in a helper process of its own. Reports go to report(text), which must be safe
    to call from another thread."""

    @staticmethod
    def describe_midi(message):
        status, a, b = (list(message) + [0, 0, 0])[:3]
        kind = status & 0xF0
        if kind == 0x90:
            return f"note ON  note {a} velocity {b}"
        if kind == 0x80:
            return f"note OFF note {a} velocity {b}"
        if kind == 0xB0:
            return f"control change {a} value {b}"
        if kind == 0xA0:
            return f"key pressure {a} value {b} (a long gap)"
        if kind == 0xC0:
            return f"program change {a}"
        return "message " + " ".join(f"{x:02X}" for x in message)

    def __init__(self, report):
        self.report = report
        self.helper = None
        self.started = time.perf_counter()
        self.count = 0                         # messages seen
        self.notes_seen = []                   # MIDI notes, in the order they first came on

    def start_midi(self, port_name):
        self.helper = MidiHelper(self._from_helper, self._lost)
        ports = self.helper.request({"cmd": "ports"}, "ports")
        self.report(f"Monitor: MIDI input ports found: {ports['in'] or 'NONE'}")
        opened = self.helper.request({"cmd": "open_in", "port": port_name}, "opened_in")["ports"]
        self.report("Monitor: listening to " + ", ".join(f"'{n}'" for n in opened) + ". Press the key or paddles; nothing is keyed.")

    def _from_helper(self, arrived, message, delta, label):
        self._midi((message, delta), label)

    def _lost(self, code, message):
        self.report(f"Monitor: {message}")

    def _midi(self, event, label=None):
        message, delta = event
        self.count += 1
        if (message[0] & 0xF0) == 0x90 and len(message) > 1 and message[1] not in self.notes_seen:
            self.notes_seen.append(message[1])
        prefix = f"[{label}] " if label else ""
        self.report(f"MIDI in: {prefix}{self.describe_midi(message)}   (device timing {delta * 1000:.0f} ms)")

    def stop(self):
        if self.helper is not None:
            self.helper.close()
        self.helper = None


class MidiPaddles:
    """A MIDI key or paddle (a HaliKey MIDI, a Vail adapter, and the like) read with python-rtmidi. A note on
    is a paddle closing and a note off is it opening. The device can put its own timing in the message: a
    velocity from 1 to 126 is the milliseconds since its last message, and a control change adds longer gaps
    (value x 126 ms). The device's clock is rebuilt from those, and set on perf_counter by the least that any
    message has lately arrived behind it, so that a stalled computer does not distort the keying."""
    REANCHOR = 1.0
    SETTLE = 0.5      # seconds after opening in which everything is ignored: some devices replay old events when connected

    def __init__(self, keyer, dit_notes, dah_notes, helper=None, on_lost=None, device_timing=True):
        self.keyer, self.dit_notes, self.dah_notes = keyer, list(dit_notes), list(dah_notes)
        self.device_timing = device_timing    # False: the message carries no timing of its own (a Vail adapter)
        self.out_name = None                  # the MIDI output opened for configuration, if any
        self.helper, self._own_helper, self.on_lost = helper, helper is None, on_lost
        self.opened_at = 0.0
        self._hinted = 0.0
        self.delta = 0.0
        self.last_midi_delta = 0.0
        self.device_clock, self.clock_offset = 0.0, None
        self.dit_was_down = self.dah_was_down = False

    @staticmethod
    def ports(force=False):
        ok, _message, ports, _out = MidiSupport.check(force=force)       # force: look again (a device was plugged in or out)
        return ports if ok else []

    def open(self, port_name):
        """Open the MIDI input in a helper process (python-rtmidi never runs inside the panel)."""
        self.opened_at = time.perf_counter()
        if self.helper is None:
            self.helper = MidiHelper(self._from_helper, self._lost)
        else:
            self.helper.on_midi, self.helper.on_lost = self._from_helper, self._lost
        self.helper.request({"cmd": "open_in", "port": port_name}, "opened_in")

    def open_output(self, port_name):
        """Open the MIDI output that best matches the input's name (for configuring the device). Returns its name."""
        self.out_name = self.helper.request({"cmd": "open_out", "port": port_name}, "opened_out").get("port")
        return self.out_name

    def send(self, messages):
        """Send MIDI messages to the output (fire and forget). False if there is no output or the helper is gone."""
        if self.helper is None or self.out_name is None:
            return False
        return all(self.helper.send({"cmd": "send", "m": list(m)}) for m in messages)

    def _from_helper(self, arrived, message, delta, label=None):
        try:
            self.handle(message, delta, arrived)
        except Exception as exc:                             # never let the reader die
            say = getattr(self.keyer, "log", None)
            if say:
                say(f"keyer: a MIDI message failed: {type(exc).__name__}: {exc}")

    def _lost(self, code, message):
        """The helper died: let go of everything, and say so. (This runs on the helper's reader thread.)"""
        self.keyer.release()
        say = getattr(self.keyer, "log", None)
        if say:
            say(f"keyer: {message} Disarm and arm again to start it again.")
        if self.on_lost:
            self.on_lost(message)

    def device_timestamp(self, delta, arrived=None):
        """When a message happened, on perf_counter, by the device's own count rather than when it arrived."""
        arrived = time.perf_counter() if arrived is None else arrived
        self.device_clock += delta
        offset = arrived - self.device_clock
        if (self.clock_offset is None or delta >= self.REANCHOR or offset - self.clock_offset >= self.REANCHOR):
            self.clock_offset = offset
        else:
            self.clock_offset = min(self.clock_offset, offset)
        return self.device_clock + self.clock_offset

    def handle(self, message, midi_delta, arrived=None):
        """arrived: when the helper received it (perf_counter), if known."""
        if arrived is not None and arrived < self.opened_at + self.SETTLE:
            return                                           # an old event replayed when the port was opened
        status, note, velocity = (list(message) + [0, 0, 0])[:3]
        if midi_delta >= 0.001:
            self.last_midi_delta = midi_delta
        if status in (0xB0, 0xA0):                       # a control change: a longer gap, for the next message
            self.delta = (velocity * 126) / 1000
            return
        if velocity == 0 or velocity == 127:             # no time in the message: the MIDI delta
            self.delta = midi_delta
        else:
            self.delta += velocity / 1000
        if status not in (0x90, 0x80):
            timestamp = None
        elif self.device_timing:
            timestamp = self.device_timestamp(self.delta, arrived)
        else:                                            # its velocity is not a time: when it arrived is the best there is
            timestamp = time.perf_counter() if arrived is None else arrived
        keyer = self.keyer
        if status in (0x90, 0x80) and note not in self.dit_notes and note not in self.dah_notes:
            if time.perf_counter() - self._hinted > 3.0:       # say it, not too often: it is the commonest reason for no keying
                self._hinted = time.perf_counter()
                say = getattr(keyer, "log", None)               # a hint must never be able to break the reader
                if say:
                    say(f"keyer: MIDI note {note} is not one of the notes in the box (dit {self.dit_notes}, "
                        f"dah {self.dah_notes}), so it is ignored. Run Monitor, press the key, then 'Use what was seen'.")
        if status == 0x90:                               # a note on is a key down, whatever its velocity: the
            if note in self.dit_notes:                   # velocity is the device's timing, and 0 means none
                self.dit_was_down = True
                keyer.paddle(DIT_DOWN, timestamp)
            elif note in self.dah_notes:
                self.dah_was_down = True
                keyer.paddle(DAH_DOWN, timestamp)
        elif status == 0x80:
            if note in self.dit_notes and self.dit_was_down:
                self.dit_was_down = False
                keyer.paddle(DIT_UP, timestamp)
            elif note in self.dah_notes and self.dah_was_down:
                self.dah_was_down = False
                keyer.paddle(DAH_UP, timestamp)
        self.delta = 0.0

    def close(self):
        if self.helper is not None and self._own_helper:
            self.helper.close()
        self.helper = None
        self.keyer.release()


if __name__ == "__main__":                      # the MIDI helper processes, when run from source
    if len(sys.argv) == 3 and sys.argv[1] == "--midi-helper":
        sys.exit(midi_helper_main(int(sys.argv[2])))
    if len(sys.argv) == 3 and sys.argv[1] == "--rtmidi-probe":
        sys.exit(rtmidi_probe(sys.argv[2]))
    sys.exit("ft991cw.py is part of the FT-991A Companion: run the panel instead.")
