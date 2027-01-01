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

"""The radio, without a user interface: raw Yaesu CAT (CatRadio) and Hamlib's rigctld (Radio), the bands, modes and
bandwidths, and the tables of the FT-991A's menu and functions."""
import queue
import re
import socket
import threading
import time

# (label shown, Hamlib mode name). DATA-USB is what FreeDV uses (Hamlib: PKTUSB).
MODES = [("DATA-USB", "PKTUSB"), ("USB", "USB"), ("LSB", "LSB"), ("DATA-LSB", "PKTLSB"),
         ("CW-U", "CW"), ("CW-L", "CWR"), ("AM", "AM"), ("AM-N", "AMN"), ("FM", "FM"),
         ("FM-N", "FMN"), ("DATA-FM", "FM-D"), ("RTTY-LSB", "RTTY"), ("RTTY-USB", "RTTYR"),
         ("C4FM", "C4FM")]
# The amateur bands for the Band pull-down on the Radio tab: name, lowest and highest frequency in Hz,
# and where to go (frequency, mode) the first time you pick the band. After that the panel remembers
# the last frequency and mode you used on each band, as the radio's own band keys do.
BANDS = [("160m", 1_800_000, 2_000_000, 1_900_000, "LSB"),
         ("80m", 3_500_000, 4_000_000, 3_800_000, "LSB"),
         ("60m", 5_250_000, 5_450_000, 5_330_500, "USB"),
         ("40m", 7_000_000, 7_300_000, 7_200_000, "LSB"),
         ("30m", 10_100_000, 10_150_000, 10_130_000, "USB"),
         ("20m", 14_000_000, 14_350_000, 14_200_000, "USB"),
         ("17m", 18_068_000, 18_168_000, 18_130_000, "USB"),
         ("15m", 21_000_000, 21_450_000, 21_300_000, "USB"),
         ("12m", 24_890_000, 24_990_000, 24_950_000, "USB"),
         ("10m", 28_000_000, 29_700_000, 28_400_000, "USB"),
         ("6m", 50_000_000, 54_000_000, 50_125_000, "USB"),
         ("2m", 144_000_000, 148_000_000, 146_520_000, "FM"),
         ("70cm", 420_000_000, 450_000_000, 446_000_000, "FM")]
BAND_BY_NAME = {b[0]: b for b in BANDS}
# the radio's own number for each band, for its BS (band select) command
CAT_BAND = {"160m": 0, "80m": 1, "60m": 2, "40m": 3, "30m": 4, "20m": 5, "17m": 6, "15m": 7,
            "12m": 8, "10m": 9, "6m": 10, "2m": 15, "70cm": 16}


def band_of(hz):
    """The name of the band that a frequency (Hz) is in, or None."""
    if hz:
        for name, lo, hi, _f, _m in BANDS:
            if lo <= hz <= hi:
                return name
    return None


LABEL_OF = {ham: label for label, ham in MODES}
HAM_OF = {label: ham for label, ham in MODES}

# Yaesu CAT mode codes (MD and IF commands) and the Hamlib names used throughout the panel
CAT_MODE = {"1": "LSB", "2": "USB", "3": "CW", "4": "FM", "5": "AM", "6": "RTTY",
            "7": "CWR", "8": "PKTLSB", "9": "RTTYR", "A": "FM-D", "B": "FMN",
            "C": "PKTUSB", "D": "AMN", "E": "C4FM"}
CAT_CODE_OF = {name: code for code, name in CAT_MODE.items()}
BACKENDS = {"Hamlib rigctld": "hamlib", "Raw CAT (ser2net)": "cat"}

POWERS_HF = [5, 25, 50, 75, 100]
POWERS_VHF = [5, 25, 50]          # 144 / 430 MHz: 50 W maximum
POWER_WAIT = 1.4                  # seconds between the dummy data and PS0;/PS1; (radio wants 1 to 2)
REPLY_TIMEOUT = 4.0               # seconds to wait for rigctld to answer a command


FREQ_MIN, FREQ_MAX = 30_000, 470_000_000     # FA / FB range in the CAT manual


def parse_frequency(text):
    """Turn what you typed into Hz. Accepts MHz (14.074), kHz (14074 or 7074k), Hz (14074000),
    grouped digits (14.074.000) and units (145.5 MHz, 7074 kHz, 14074000 Hz)."""
    t = text.strip().lower().replace(" ", "").replace("_", "").replace(",", ".")
    m = re.match(r"^([0-9.]+)([a-z]*)$", t)
    if not m or not m.group(1).strip("."):
        raise ValueError(f"Cannot read '{text.strip()}' as a frequency")
    num, unit = m.groups()
    try:
        if num.count(".") >= 2:                    # grouped digits: 14.074.000 Hz
            if unit not in ("", "hz", "h"):
                raise ValueError(f"Cannot read '{text.strip()}' as a frequency")
            hz = int(num.replace(".", ""))
        elif unit in ("hz", "h"):
            hz = round(float(num))
        elif unit in ("khz", "k"):
            hz = round(float(num) * 1_000)
        elif unit in ("mhz", "m"):
            hz = round(float(num) * 1_000_000)
        elif unit:
            raise ValueError(f"Unknown unit '{unit}'")
        elif "." in num:                           # 14.074 means MHz
            hz = round(float(num) * 1_000_000)
        else:
            n = int(num)
            hz = n * 1_000_000 if n < 1000 else n * 1_000 if n <= 470_000 else n
    except ValueError as exc:
        if "unit" in str(exc):
            raise
        raise ValueError(f"Cannot read '{text.strip()}' as a frequency") from exc
    if not FREQ_MIN <= hz <= FREQ_MAX:
        raise ValueError("The radio tunes from 30 kHz to 470 MHz")
    return hz


# Receive bandwidth, from the SH table in the CAT manual: SH0nn; where nn is an index whose
# meaning depends on the mode and on the radio's NARROW state (NA command). Index 00 is the
# default width. Narrow and wide sets overlap at one width, so one slider can cover both.
BW_NARROW = {
    "SSB": {1: 200, 2: 400, 3: 600, 4: 850, 5: 1100, 6: 1350, 7: 1500, 8: 1650, 9: 1800},
    "CW": {1: 50, 2: 100, 3: 150, 4: 200, 5: 250, 6: 300, 7: 350, 8: 400, 9: 450, 10: 500},
    "RTTY": {1: 50, 2: 100, 3: 150, 4: 200, 5: 250, 6: 300, 7: 350, 8: 400, 9: 450, 10: 500},
}
_WIDE_CW = {10: 500, 11: 800, 12: 1200, 13: 1400, 14: 1700, 15: 2000, 16: 2400, 17: 3000}
BW_WIDE = {
    "SSB": {9: 1800, 10: 1950, 11: 2100, 12: 2200, 13: 2300, 14: 2400, 15: 2500, 16: 2600,
            17: 2700, 18: 2800, 19: 2900, 20: 3000, 21: 3200},
    "CW": _WIDE_CW,
    "RTTY": _WIDE_CW,
}
BW_DEFAULT = {"SSB": (1500, 2400), "CW": (500, 2400), "RTTY": (300, 500)}  # (narrow, wide)


def bw_family(mode, data_mode):
    """Which SH column applies. DATA modes follow menu 062: 0 = PSK (RTTY/PSK widths),
    1 = OTHER (assumed to use the SSB widths). AM, FM and C4FM have no adjustable width."""
    if mode in ("LSB", "USB"):
        return "SSB"
    if mode in ("CW", "CWR"):
        return "CW"
    if mode in ("RTTY", "RTTYR"):
        return "RTTY"
    if mode in ("PKTLSB", "PKTUSB"):
        return "RTTY" if data_mode == "0" else "SSB"
    return None


def bw_steps(family):
    return sorted(set(BW_NARROW[family].values()) | set(BW_WIDE[family].values()))


def bw_hz(family, narrow, idx):
    if idx == 0:
        return BW_DEFAULT[family][0 if narrow else 1]
    return (BW_NARROW if narrow else BW_WIDE)[family].get(idx)


def bw_plan(family, hz, cur_narrow):
    """(narrow flag, index) that gives this width, keeping the current NARROW state if it can."""
    options = [(True, i) for i, w in BW_NARROW[family].items() if w == hz]
    options += [(False, i) for i, w in BW_WIDE[family].items() if w == hz]
    for narrow, idx in options:
        if narrow == cur_narrow:
            return narrow, idx
    return options[0]


class Radio:
    """Talks to rigctld in a background thread: one command at a time, wait for its reply."""

    units = "hamlib"
    can_power = False
    can_vfo = False                 # Hamlib's plain protocol cannot read VFO B without switching to it
    can_split = True
    can_bw = False                  # bandwidth control needs the Raw CAT connection
    can_ptt = True
    # Hamlib's AGC levels: 0 off, 1 superfast, 2 fast, 3 slow, 4 user, 5 medium, 6 auto
    AGC_SET = {"Off": 0, "Fast": 2, "Mid": 5, "Slow": 3, "Auto": 6}
    AGC_NAME = {0: "Off", 1: "Fast", 2: "Fast", 3: "Slow", 4: "Mid", 5: "Mid", 6: "Auto"}
    RX_ONLY = ("l STRENGTH",)       # polled only while receiving

    PLAN = [  # (command, reply lines, poll interval seconds, only while transmitting)
        ("t", 1, 0.4, False), ("f", 1, 1.0, False), ("m", 2, 1.0, False),
        ("l RFPOWER", 1, 2.0, False), ("u TUNER", 1, 2.0, False),
        ("l RFPOWER_METER_WATTS", 1, 0.25, True), ("l SWR", 1, 0.25, True),
        ("l ALC", 1, 0.25, True), ("l STRENGTH", 1, 0.5, False),
        ("s", 2, 1.0, False),       # split state: "1" or "0", then the TX VFO
        ("l AGC", 1, 2.0, False),
    ]

    def __init__(self, log):
        self.log = log
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.userq = queue.SimpleQueue()
        self.thread = None
        self.connected = False
        self.due = {}
        self.buf = ""
        self.failed = set()
        self.state = self._blank()

    @staticmethod
    def _blank():
        return dict(freq=None, mode=None, ptt=None, power_w=None, tuner=None, tuning=False,
                    po_w=None, swr=None, alc=None, po_raw=None, swr_raw=None, alc_raw=None,
                    freq_b=None, vfo_sel=None, split=None, s_raw=None, s_db=None,
                    bw_idx=None, narrow=None, data_mode=None, agc=None, last_rx=0.0)

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def read_menus(self, numbers):             # Hamlib cannot reach the radio's menu
        pass

    def write_menu(self, number, payload):
        pass

    def menu_snapshot(self):
        return {}, {}

    def read_functions(self, commands):        # nor to the radio's functions (the Function tab)
        pass

    def write_function(self, set_cmd, read_cmd):
        pass

    def fn_snapshot(self):
        return {}, {}

    def zero_in(self):                          # nor to CW zero-in (the CW window)
        pass

    def expect_tx(self, seconds):               # nor to the faster meter polling while keying
        pass

    def send(self, cmd, lines=1, timeout=REPLY_TIMEOUT):
        """Queue a command typed by the user (set commands reply with one RPRT line)."""
        self.userq.put((cmd, lines, timeout))

    # actions used by the panel (CatRadio has the same ones)
    def set_mode(self, ham):
        self.send(f"M {ham} 0")                 # passband 0 = Hamlib's default
        self.send("m", 2)

    def set_power(self, watts):
        self.send(f"L RFPOWER {watts / 100:g}")
        self.send("l RFPOWER")

    def set_tuner(self, on):
        self.send("U TUNER 1" if on else "U TUNER 0")
        self.send("u TUNER")

    def tune_start(self):
        self.send("G TUNE", 1, 30.0)            # may take a while to return

    def tune_stop(self):
        self.send("T 0")                        # PTT off

    def set_split(self, on):
        self.send("S 1 VFOB" if on else "S 0 VFOA")   # split on = transmit on VFO B
        self.send("s", 2)

    def set_ptt(self, on):
        self.send("T 1" if on else "T 0")
        self.send("t")

    def set_agc(self, code):
        self.send(f"L AGC {code}")
        self.send("l AGC")

    def set_freq(self, which, hz):
        if which == "A":                        # rigctld's plain protocol only reaches the current VFO
            self.send(f"F {hz}")
            self.send("f")

    def connect(self, host, port):
        self.disconnect()
        self.stop_evt.clear()
        self.thread = threading.Thread(target=self._run, args=(host, port), daemon=True)
        self.thread.start()

    def disconnect(self):
        self.stop_evt.set()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self.thread = None
        self.connected = False

    # ---- worker thread ------------------------------------------------------------
    def _probe_raw(self, host, port):
        """After a timeout: does this port answer raw Yaesu CAT? (a ser2net-style port)"""
        try:
            with socket.create_connection((host, port), timeout=2) as s:
                s.settimeout(1.5)
                s.sendall(b"FA;")
                data = s.recv(100).decode("ascii", "ignore")
        except OSError:
            return
        if data.startswith("FA") and data.rstrip().endswith(";"):
            self.log("This port answers raw Yaesu CAT (it replied " + data.strip() + "), so it "
                     "is a ser2net-style port, not rigctld. Set Connection to Raw CAT (ser2net).")

    def _run(self, host, port):
        warned = False
        hinted = False
        while not self.stop_evt.is_set():
            try:
                sock = socket.create_connection((host, port), timeout=3)
            except OSError as exc:
                if not warned:
                    self.log(f"Cannot connect to {host}:{port}: {exc}. Retrying...")
                    warned = True
                self.stop_evt.wait(2.0)
                continue
            warned = False
            self.connected = True
            self.buf = ""
            self.due = {}
            self.log(f"Connected to {host}:{port}")
            try:
                while not self.stop_evt.is_set():
                    item = self._next_command()
                    if item is None:
                        self.stop_evt.wait(0.02)
                        continue
                    cmd, nlines, timeout = item
                    lines = self._transact(sock, cmd, nlines, timeout)
                    self._apply(cmd, lines)
            except (OSError, TimeoutError) as exc:
                self.log(f"Connection problem ({exc}); reconnecting")
                if isinstance(exc, TimeoutError) and not hinted:
                    hinted = True
                    self.log("No answer from this port. Either rigctld is waiting for a radio "
                             "that is switched off or not answering, or this is not a rigctld "
                             "port.")
                    self._probe_raw(host, port)
            finally:
                self.connected = False
                try:
                    sock.close()
                except OSError:
                    pass
            self.stop_evt.wait(1.0)

    def _transact(self, sock, cmd, nlines, timeout):
        sock.sendall((cmd + "\n").encode("ascii"))
        lines = []
        deadline = time.monotonic() + timeout
        while len(lines) < nlines:
            while "\n" not in self.buf:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"no reply to '{cmd}'")
                sock.settimeout(remaining)
                try:
                    data = sock.recv(4096)
                except socket.timeout:
                    raise TimeoutError(f"no reply to '{cmd}'")
                if not data:
                    raise ConnectionError("closed by the server")
                self.buf += data.decode("ascii", "replace")
            line, self.buf = self.buf.split("\n", 1)
            lines.append(line.strip())
            if lines[0].startswith("RPRT"):
                break
        return lines

    def _next_command(self):
        try:
            return self.userq.get_nowait()
        except queue.Empty:
            pass
        now = time.monotonic()
        with self.lock:
            tx_on = bool(self.state["ptt"])
        best = None
        for cmd, nlines, every, tx_only in self.PLAN:
            if tx_only and not tx_on:
                continue
            if cmd in self.RX_ONLY and tx_on:
                continue
            due = self.due.get(cmd, 0.0)
            if due <= now and (best is None or due < best[0]):
                best = (due, cmd, nlines, every)
        if best is None:
            return None
        self.due[best[1]] = now + best[3]
        return best[1], best[2], REPLY_TIMEOUT

    def _apply(self, cmd, lines):
        if not lines:
            return
        if lines[0].startswith("RPRT"):
            try:
                code = int(lines[0].split()[1])
            except (IndexError, ValueError):
                code = -1
            if code != 0 and cmd not in self.failed:
                self.failed.add(cmd)       # report each failing command once
                self.log(f"rigctld reported an error for '{cmd}': {lines[0]}")
            return
        try:
            with self.lock:
                st = self.state
                if cmd == "t":
                    st["ptt"] = lines[0] not in ("0", "")
                elif cmd == "f":
                    st["freq"] = int(float(lines[0]))
                elif cmd == "m":
                    st["mode"] = lines[0]
                elif cmd == "l RFPOWER":
                    st["power_w"] = round(float(lines[0]) * 100)
                elif cmd == "u TUNER":
                    st["tuner"] = lines[0] == "1"
                elif cmd == "l RFPOWER_METER_WATTS":
                    st["po_w"] = float(lines[0])
                elif cmd == "l SWR":
                    st["swr"] = float(lines[0])
                elif cmd == "l ALC":
                    st["alc"] = float(lines[0])
                elif cmd == "l STRENGTH":
                    st["s_db"] = float(lines[0])
                elif cmd == "s":
                    st["split"] = lines[0].strip() == "1"
                elif cmd == "l AGC":
                    st["agc"] = int(float(lines[0]))
                else:
                    return                  # a user command that returned data we don't track
                st["last_rx"] = time.time()
        except ValueError:
            if cmd not in self.failed:
                self.failed.add(cmd)
                self.log(f"Unexpected reply to '{cmd}': {lines}")


class CatRadio:
    """Talks raw Yaesu CAT through a raw TCP serial server such as ser2net.

    With ser2net every connected client sees every reply, so replies are parsed by their
    content, not matched to requests: answers to OTHER clients' queries are used too, and
    anything unrecognised is ignored. Meters arrive as raw 0-255 values."""

    units = "raw"
    can_power = True
    can_vfo = True
    can_split = True
    can_bw = True
    can_ptt = True
    # GT set: 0 off, 1 fast, 2 mid, 3 slow, 4 auto. GT answer: 4, 5, 6 are auto fast, mid, slow.
    AGC_SET = {"Off": 0, "Fast": 1, "Mid": 2, "Slow": 3, "Auto": 4}
    AGC_NAME = {0: "Off", 1: "Fast", 2: "Mid", 3: "Slow", 4: "Auto", 5: "Auto", 6: "Auto"}
    RX_ONLY = ("SM0;",)             # polled only while receiving
    MIN_GAP = 0.03    # seconds between commands we send

    PLAN = [  # (command, poll interval seconds, only while transmitting)
        ("TX;", 0.5, False), ("IF;", 1.0, False), ("PC;", 2.0, False), ("AC;", 2.0, False),
        ("RM5;", 0.25, True), ("RM6;", 0.25, True), ("RM4;", 0.25, True),
        ("FB;", 1.0, False), ("FT;", 1.0, False), ("SM0;", 0.5, False),
        ("SH0;", 1.0, False), ("NA0;", 1.0, False), ("EX062;", 10.0, False),
        ("GT0;", 2.0, False),
    ]

    def __init__(self, log):
        self.log = log
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.userq = queue.SimpleQueue()
        self.thread = None
        self.connected = False
        self.due = {}
        self.power_job = None       # (when due, command): the PS command that follows dummy data
        self.quiet_until = 0.0      # nothing else is sent on the line until then
        self.tx_hint_until = 0.0    # the panel is keying until then: poll the transmit meters without waiting for TX;
        self.state = self._blank()
        self.menu_vals, self.menu_t = {}, {}    # menu number -> raw value, and when it arrived
        self.fn_vals, self.fn_t = {}, {}        # function (command + selector) -> value, and when

    @staticmethod
    def _blank():
        return dict(freq=None, mode=None, ptt=None, power_w=None, tuner=None, tuning=False,
                    po_w=None, swr=None, alc=None, po_raw=None, swr_raw=None, alc_raw=None,
                    freq_b=None, vfo_sel=None, split=None, s_raw=None, s_db=None,
                    bw_idx=None, narrow=None, data_mode=None, agc=None, last_rx=0.0,
                    rit=None, xit=None, clar=None)          # the clarifier: for receive, for transmit, and by how many Hz

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def send(self, cmd, lines=1, timeout=0):
        """Queue a raw CAT command typed by the user, for example 'PC050;'."""
        self.userq.put(cmd)

    # the radio's menu (the Menu tab)
    def read_menus(self, numbers):
        for n in numbers:
            self.send(f"EX{n};")

    def write_menu(self, number, payload):
        self.send(f"EX{number}{payload};")
        self.send(f"EX{number};")                 # read it back, to see what the radio kept

    def menu_snapshot(self):
        with self.lock:
            return dict(self.menu_vals), dict(self.menu_t)

    # the radio's functions (the Function tab)
    def read_functions(self, commands):
        for cmd in commands:
            self.send(cmd)

    def write_function(self, set_cmd, read_cmd):
        self.send(set_cmd)
        self.send(read_cmd)                       # read it back, to see what the radio kept

    def fn_snapshot(self):
        with self.lock:
            return dict(self.fn_vals), dict(self.fn_t)

    def zero_in(self):
        self.send("ZI;")                          # CW auto zero-in: the radio tunes itself to the signal it hears

    def expect_tx(self, seconds):
        """The panel is keying (a key, paddles, text): for the next few seconds poll the TX meters, and TX, much faster.
        Elements can be 50 ms long, and learning of them from a TX; poll every half second showed the meters only now and then."""
        self.tx_hint_until = max(self.tx_hint_until, time.monotonic() + seconds)

    # actions used by the panel (Radio has the same ones)
    def set_mode(self, ham):
        code = CAT_CODE_OF.get(ham)
        if code:
            self.send(f"MD0{code};")
            self.send("IF;")

    def set_power(self, watts):
        self.send(f"PC{watts:03d};")
        self.send("PC;")

    def set_tuner(self, on):
        self.send("AC001;" if on else "AC000;")
        self.send("AC;")

    def tune_start(self):
        self.send("AC002;")                     # Tuning Start / Stop (a toggle)
        self.send("AC;")

    def tune_stop(self):
        self.send("AC002;")

    def swap_vfo(self):
        """SV; swaps the contents of VFO A and VFO B (frequency and mode). The radio always
        operates on VFO A through CAT, so this is how B's frequency becomes the operating one."""
        self.send("SV;")
        self.send("FA;")
        self.send("FB;")
        self.send("IF;")

    def set_split(self, on):
        """On the FT-991A split is simply 'VFO B transmits' (FT3;); off is 'VFO A transmits'."""
        self.send("FT3;" if on else "FT2;")
        self.send("FT;")

    def set_freq(self, which, hz):
        self.send(f"{'FA' if which == 'A' else 'FB'}{hz:09d};")
        self.send("FA;" if which == "A" else "FB;")
        self.send("IF;")

    def set_clarifier(self, rit=None, xit=None):
        """Switch the clarifier on or off for receive (RIT) and for transmit (XIT)."""
        for cmd, on in (("RT", rit), ("XT", xit)):
            if on is not None:
                self.send(f"{cmd}{int(on)};")
        self.send("IF;")

    def set_offset(self, hz):
        """The clarifier's offset. RU and RD move it, so it is cleared first; the two go out as one."""
        hz = max(-9999, min(9999, int(hz)))
        self.send("RC;" + (f"R{'U' if hz > 0 else 'D'}{abs(hz):04d};" if hz else ""))

    def go_to(self, hz):
        """Tune VFO A for a program. A frequency by itself moves the VFO but leaves the radio on the
        old band's settings, so on another band press the radio's band key first (BS), as Hamlib
        does. It brings back what was last used there, and it doesn't work in split."""
        s = self.snapshot()
        band = band_of(hz)
        if band is None or band == band_of(s.get("freq")):
            self.set_freq("A", hz)
            return
        split = bool(s.get("split"))
        if split:
            self.send("FT2;")
        self.send(f"BS{CAT_BAND[band]:02d};")
        self.set_freq("A", hz)
        self.send(f"FA{hz:09d};")              # again, in case the radio was still changing band
        if split:
            self.send("FT3;")
        for cmd in ("FA;", "IF;", "FT;", "NA0;", "SH0;", "PC;"):
            self.send(cmd)

    def set_bandwidth(self, narrow, idx, change_narrow):
        """Set the NARROW state first (the index means different widths in each), then the width."""
        if change_narrow:
            self.send("NA01;" if narrow else "NA00;")
        self.send(f"SH0{idx:02d};")
        self.send("NA0;")
        self.send("SH0;")

    def set_ptt(self, on):
        """TX1; = CAT TX on, TX0; = off (the CAT manual's TX command)."""
        self.send("TX1;" if on else "TX0;")
        self.send("TX;")

    def set_agc(self, code):
        self.send(f"GT0{code};")
        self.send("GT0;")

    def power(self, on):
        """Switch the radio on or off. The radio needs dummy data first and then PS1;/PS0;
        between one and two seconds later, with nothing else on the line in between."""
        self.userq.put(("POWER", on))

    def connect(self, host, port):
        self.disconnect()
        self.stop_evt.clear()
        self.thread = threading.Thread(target=self._run, args=(host, port), daemon=True)
        self.thread.start()

    def disconnect(self):
        self.stop_evt.set()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self.thread = None
        self.connected = False

    def _run(self, host, port):
        warned = False
        while not self.stop_evt.is_set():
            try:
                sock = socket.create_connection((host, port), timeout=3)
            except OSError as exc:
                if not warned:
                    self.log(f"Cannot connect to {host}:{port}: {exc}. Retrying...")
                    warned = True
                self.stop_evt.wait(2.0)
                continue
            warned = False
            sock.settimeout(0.05)
            self.connected = True
            self.log(f"Connected to {host}:{port}")
            self.due = {}
            self.power_job, self.quiet_until = None, 0.0
            self.userq.put("ID;")
            buf, last_send = "", 0.0
            try:
                while not self.stop_evt.is_set():
                    try:
                        data = sock.recv(4096)
                        if not data:
                            raise ConnectionError("connection closed by the server")
                        buf += data.decode("ascii", "ignore")
                        while ";" in buf:
                            msg, buf = buf.split(";", 1)
                            msg = msg.strip()
                            if msg:
                                self._handle(msg)
                        if len(buf) > 300:
                            buf = ""
                    except socket.timeout:
                        pass
                    now = time.monotonic()
                    if now - last_send >= self.MIN_GAP:
                        cmd = self._next_command()
                        if cmd:
                            sock.sendall(cmd.encode("ascii"))
                            last_send = now
            except OSError as exc:
                self.log(f"Connection problem ({exc}); reconnecting")
            finally:
                self.connected = False
                try:
                    sock.close()
                except OSError:
                    pass
            self.stop_evt.wait(1.0)

    def _next_command(self):
        now = time.monotonic()
        if self.power_job and now >= self.power_job[0]:    # the command that follows the dummy
            cmd = self.power_job[1]
            self.power_job = None
            self.quiet_until = now + 0.3
            self.due = {}                                   # poll everything again afterwards
            return cmd
        if now < self.quiet_until:
            return None                     # keep the line silent between dummy data and command
        try:
            item = self.userq.get_nowait()
        except queue.Empty:
            item = None
        if isinstance(item, tuple) and item[0] == "POWER":
            due = now + POWER_WAIT
            self.power_job = (due, "PS1;" if item[1] else "PS0;")
            self.quiet_until = due
            return ";"                      # the dummy data
        if item is not None:
            return item
        with self.lock:
            tx_on = bool(self.state["ptt"])
        hinted = now < self.tx_hint_until                   # the panel itself is keying: do not wait for TX; to say so
        tx_on = tx_on or hinted
        best = None
        for cmd, every, tx_only in self.PLAN:
            if tx_only and not tx_on:
                continue
            if cmd in self.RX_ONLY and tx_on:
                continue
            if hinted and (tx_only or cmd == "TX;"):
                every = min(every, 0.3 if cmd == "TX;" else 0.2)    # about 15 commands a second at most
            due = self.due.get(cmd, 0.0)
            if due <= now and (best is None or due < best[0]):
                best = (due, cmd, every)
        if best is None:
            return None
        self.due[best[1]] = now + best[2]
        return best[1]

    def _handle(self, msg):
        c = msg[:2]
        with self.lock:
            st = self.state
            try:
                if msg == "?":
                    return
                if c == "IF" and len(msg) >= 27 and msg[5:14].isdigit():
                    st["freq"] = int(msg[5:14])
                    st["mode"] = CAT_MODE.get(msg[21], msg[21])
                    if msg[14] in "+-" and msg[15:19].isdigit():
                        st["clar"] = int(msg[14:19])
                        st["rit"], st["xit"] = msg[19] == "1", msg[20] == "1"
                elif c == "FA" and len(msg) == 11 and msg[2:].isdigit():
                    st["freq"] = int(msg[2:])
                elif c == "FB" and len(msg) == 11 and msg[2:].isdigit():
                    st["freq_b"] = int(msg[2:])
                elif c == "FT" and len(msg) == 3 and msg[2] in "01":
                    st["vfo_sel"] = "A" if msg[2] == "0" else "B"      # which VFO transmits
                    st["split"] = msg[2] == "1"                        # B transmits = split
                elif c == "SM" and len(msg) == 6 and msg[3:].isdigit():
                    st["s_raw"] = int(msg[3:])
                elif c == "SH" and len(msg) == 5 and msg[3:].isdigit():
                    st["bw_idx"] = int(msg[3:])
                elif c == "NA" and len(msg) == 4 and msg[3] in "01":
                    st["narrow"] = msg[3] == "1"
                elif c == "EX" and len(msg) >= 6 and msg[2:5].isdigit():
                    self.menu_vals[msg[2:5]] = msg[5:]          # any menu item (Menu tab)
                    self.menu_t[msg[2:5]] = time.monotonic()
                    if msg[2:5] == "062":
                        st["data_mode"] = msg[5]               # menu 062 DATA MODE: 0 PSK, 1 OTHER
                elif c == "GT" and len(msg) == 4 and msg[3].isdigit():
                    st["agc"] = int(msg[3])
                elif c == "AG" and len(msg) == 6 and msg[2] == "0" and msg[3:].isdigit():   # AF gain (Mute radio speaker)
                    self.fn_vals["AG0"] = msg[3:]
                    self.fn_t["AG0"] = time.monotonic()
                elif c in FN_CMDS:                                   # a function (Function tab)
                    key = next((p for p in FN_BY_CMD[c] if msg.startswith(p)), None)
                    if (key is None or len(msg) != len(key) + FN_WIDTH[key]
                            or not msg[len(key):].isdigit()):
                        return
                    self.fn_vals[key] = msg[len(key):]
                    self.fn_t[key] = time.monotonic()
                elif c == "MD" and len(msg) == 4:
                    st["mode"] = CAT_MODE.get(msg[3], msg[3])
                elif c == "TX" and len(msg) == 3:
                    st["ptt"] = msg[2] in ("1", "2")
                elif c == "PC" and len(msg) == 5 and msg[2:].isdigit():
                    st["power_w"] = int(msg[2:])
                elif c == "AC" and len(msg) == 5:
                    st["tuner"] = msg[4] in ("1", "2")
                    st["tuning"] = msg[4] == "2"
                elif c == "RM" and len(msg) == 6 and msg[3:].isdigit():
                    key = {"5": "po_raw", "6": "swr_raw", "4": "alc_raw"}.get(msg[2])
                    if key:
                        st[key] = int(msg[3:])
                elif c == "ID" and len(msg) == 6:
                    if msg[2:] != "0670":
                        self.log(f"Warning: radio ID is {msg[2:]}, not 0670 (FT-991A)")
                else:
                    return
                st["last_rx"] = time.time()
            except ValueError:
                pass


# ---- the radio's menu, for the Menu tab ------------------------------------------------------
# Every item of the FT-991A menu (CAT command EX, items 001 to 153), from Yaesu's CAT manual. Each
# item has a kind: opt (a list of choices), num (a number), sgn (a signed number), tz (the time
# zone), hz (a frequency) or ro (read only). "digits" is the width of the value in the command.
# When the radio answers, its own reply decides the width, so a slip in this table cannot send a
# value of the wrong length.

def _N(lo, hi, step=1, digits=3, unit="", zero=None, scale=None):
    return dict(kind="num", lo=lo, hi=hi, step=step, digits=digits, unit=unit, zero=zero,
                scale=scale)


def _S(lo, hi, step, digits, unit=""):
    return dict(kind="sgn", lo=lo, hi=hi, step=step, digits=digits, unit=unit)


def _O(*labels, first=0):
    return dict(kind="opt", opts={str(first + i): lb for i, lb in enumerate(labels)}, digits=1)


def _M(opts, digits=1):
    return dict(kind="opt", opts=opts, digits=digits)


def _CUT(base, step, last):
    """OFF, then base Hz, base+step Hz ... for the filter cut-off items."""
    opts = {"00": "OFF"}
    for n in range(1, last + 1):
        opts[f"{n:02d}"] = f"{base + (n - 1) * step} Hz"
    return dict(kind="opt", opts=opts, digits=2)


def _TZ():
    opts = {}
    for minutes in range(-12 * 60, 14 * 60 + 1, 30):
        h, m = divmod(abs(minutes), 60)
        opts[f"{'-' if minutes < 0 else '+'}{h:02d}{m:02d}"] = f"UTC{'-' if minutes < 0 else '+'}{h}:{m:02d}"
    return dict(kind="opt", opts=opts, digits=5)


_DELAY = _N(20, 4000, 20, 4, "msec")
_LEVEL = _N(0, 100, 1, 3)
_SLOPE = _O("6 dB/oct", "18 dB/oct")
_DISEN = _O("DISABLE", "ENABLE")
_PTT = _O("DAKY", "RTS", "DTR")
_MICSEL = _O("MIC", "REAR")
_COLORS = _O("BLUE", "GRAY", "GREEN", "ORANGE", "PURPLE", "RED", "SKY BLUE")
_LCUT = _CUT(100, 50, 19)
_HCUT = _CUT(700, 50, 67)
_BAUD = _O("4800 bps", "9600 bps", "19200 bps", "38400 bps")
_TOT = _O("10 msec", "100 msec", "1000 msec", "3000 msec")
_EQLEV = _S(-20, 10, 1, 3, "dB")
_EQBW = _N(1, 10, 1, 2)
_CW_MEM = _O("TEXT", "MESSAGE")

_MENU_SPECS = [
    (1, "AGC FAST DELAY", _DELAY), (2, "AGC MID DELAY", _DELAY), (3, "AGC SLOW DELAY", _DELAY),
    (4, "HOME FUNCTION", _O("SCOPE", "FUNCTION")),
    (5, "MY CALL INDICATION", _N(0, 5, 1, 1, "sec")),
    (6, "DISPLAY COLOR", _COLORS),
    (7, "DIMMER LED", _O("1", "2")),
    (8, "DIMMER TFT", _N(0, 15, 1, 2)),
    (9, "BAR MTR PEAK HOLD", _O("OFF", "0.5 sec", "1.0 sec", "2.0 sec")),
    (10, "DVS RX OUT LEVEL", _LEVEL), (11, "DVS TX OUT LEVEL", _LEVEL),
    (12, "KEYER TYPE", _O("OFF", "BUG", "ELEKEY-A", "ELEKEY-B", "ELEKEY-Y", "ACS")),
    (13, "KEYER DOT/DASH", _O("NORMAL", "REVERSE")),
    (14, "CW WEIGHT", _N(25, 45, 1, 2, "", scale=0.1)),
    (15, "BEACON INTERVAL", _N(0, 690, 1, 3, "sec", zero="OFF")),
    (16, "NUMBER STYLE", _O("1290", "AUNO", "AUNT", "A2NO", "A2NT", "12NO", "12NT")),
    (17, "CONTEST NUMBER", _N(0, 9999, 1, 4)),
    (18, "CW MEMORY 1", _CW_MEM), (19, "CW MEMORY 2", _CW_MEM), (20, "CW MEMORY 3", _CW_MEM),
    (21, "CW MEMORY 4", _CW_MEM), (22, "CW MEMORY 5", _CW_MEM),
    (23, "NB WIDTH", _O("1 ms", "3 ms", "10 ms")),
    (24, "NB REJECTION", _O("10 dB", "30 dB", "50 dB")),
    (25, "NB LEVEL", _N(0, 10, 1, 2)),
    (26, "BEEP LEVEL", _LEVEL),
    (27, "TIME ZONE", _TZ()),
    (28, "GPS/232C SELECT", _M({"0": "GPS1", "1": "GPS2", "3": "RS232C"})),
    (29, "232C RATE", _BAUD), (30, "232C TOT", _TOT),
    (31, "CAT RATE", _BAUD), (32, "CAT TOT", _TOT), (33, "CAT RTS", _DISEN),
    (34, "MEM GROUP", _DISEN),
    (35, "QUICK SPLIT FREQ", _S(-20, 20, 1, 3, "kHz")),
    (36, "TX TOT", _N(0, 30, 1, 2, "min", zero="OFF")),
    (37, "MIC SCAN", _DISEN),
    (38, "MIC SCAN RESUME", _O("PAUSE", "TIME")),
    (39, "REF FREQ ADJ", _S(-25, 25, 1, 3)),
    (40, "CLAR MODE SELECT", _O("RX", "TX", "TRX")),
    (41, "AM LCUT FREQ", _LCUT), (42, "AM LCUT SLOPE", _SLOPE),
    (43, "AM HCUT FREQ", _HCUT), (44, "AM HCUT SLOPE", _SLOPE),
    (45, "AM MIC SELECT", _MICSEL), (46, "AM OUT LEVEL", _LEVEL), (47, "AM PTT SELECT", _PTT),
    (48, "AM PORT SELECT", _O("DATA", "USB")), (49, "AM DATA GAIN", _LEVEL),
    (50, "CW LCUT FREQ", _LCUT), (51, "CW LCUT SLOPE", _SLOPE),
    (52, "CW HCUT FREQ", _HCUT), (53, "CW HCUT SLOPE", _SLOPE),
    (54, "CW OUT LEVEL", _LEVEL),
    (55, "CW AUTO MODE", _O("OFF", "50 MHz", "ON")),
    (56, "CW BK-IN TYPE", _O("SEMI BREAK-IN", "FULL BREAK-IN")),
    (57, "CW BK-IN DELAY", _N(30, 3000, 10, 4, "msec")),
    (58, "CW WAVE SHAPE", _O("1 msec", "2 msec", "4 msec", "6 msec")),
    (59, "CW FREQ DISPLAY", _O("DIRECT FREQ", "PITCH OFFSET")),
    (60, "PC KEYING", _O("OFF", "DAKY", "RTS", "DTR")),
    (61, "QSK DELAY TIME", _O("15 msec", "20 msec", "25 msec", "30 msec")),
    (62, "DATA MODE", _O("PSK", "OTHER")),
    (63, "PSK TONE", _O("1000 Hz", "1500 Hz", "2000 Hz")),
    (64, "OTHER DISP (SSB)", _S(-3000, 3000, 10, 5, "Hz")),
    (65, "OTHER SHIFT (SSB)", _S(-3000, 3000, 10, 5, "Hz")),
    (66, "DATA LCUT FREQ", _LCUT), (67, "DATA LCUT SLOPE", _SLOPE),
    (68, "DATA HCUT FREQ", _HCUT), (69, "DATA HCUT SLOPE", _SLOPE),
    (70, "DATA IN SELECT", _MICSEL), (71, "DATA PTT SELECT", _PTT),
    (72, "DATA PORT SELECT", _O("DATA", "USB", first=1)),
    (73, "DATA OUT LEVEL", _LEVEL),
    (74, "FM MIC SELECT", _MICSEL), (75, "FM OUT LEVEL", _LEVEL),
    (76, "FM PKT PTT SELECT", _PTT),
    (77, "FM PKT PORT SELECT", _O("DATA", "USB", first=1)),
    (78, "FM PKT TX GAIN", _LEVEL),
    (79, "FM PKT MODE", _O("1200", "9600")),
    (80, "RPT SHIFT 28MHz", _N(0, 1000, 10, 4, "kHz")),
    (81, "RPT SHIFT 50MHz", _N(0, 4000, 10, 4, "kHz")),
    (82, "RPT SHIFT 144MHz", _N(0, 4000, 10, 4, "kHz")),
    (83, "RPT SHIFT 430MHz", _N(0, 10000, 10, 5, "kHz")),
    (84, "ARS 144MHz", _O("OFF", "ON")), (85, "ARS 430MHz", _O("OFF", "ON")),
    (86, "DCS POLARITY", _O("Tn-Rn", "Tn-Riv", "Tiv-Rn", "Tiv-Riv")),
    (87, "RADIO ID", dict(kind="ro")),
    (88, "GM DISPLAY", _O("DISTANCE", "STRENGTH")),
    (89, "DISTANCE", _O("km", "mile")),
    (90, "AMS TX MODE", _O("AUTO", "MANUAL", "DN", "VW", "ANALOG")),
    (91, "STANDBY BEEP", _O("OFF", "ON")),
    (92, "RTTY LCUT FREQ", _LCUT), (93, "RTTY LCUT SLOPE", _SLOPE),
    (94, "RTTY HCUT FREQ", _HCUT), (95, "RTTY HCUT SLOPE", _SLOPE),
    (96, "RTTY SHIFT PORT", _O("SHIFT", "DTR", "RTS")),
    (97, "RTTY POLARITY-RX", _O("NORMAL", "REVERSE")),
    (98, "RTTY POLARITY-TX", _O("NORMAL", "REVERSE")),
    (99, "RTTY OUT LEVEL", _LEVEL),
    (100, "RTTY SHIFT FREQ", _O("170 Hz", "200 Hz", "425 Hz", "850 Hz")),   # the manual lists 1,1,2,3: 170 Hz can only be 0
    (101, "RTTY MARK FREQ", _O("1275 Hz", "2125 Hz", first=1)),
    (102, "SSB LCUT FREQ", _LCUT), (103, "SSB LCUT SLOPE", _SLOPE),
    (104, "SSB HCUT FREQ", _HCUT), (105, "SSB HCUT SLOPE", _SLOPE),
    (106, "SSB MIC SELECT", _MICSEL), (107, "SSB OUT LEVEL", _LEVEL),
    (108, "SSB PTT SELECT", _PTT),
    (109, "SSB PORT SELECT", _O("DATA", "USB")),
    (110, "SSB TX BPF", _O("50-3000", "100-2900", "200-2800", "300-2700", "400-2600")),
    (111, "APF WIDTH", _O("NARROW", "MEDIUM", "WIDE")),
    (112, "CONTOUR LEVEL", _S(-40, 20, 1, 3, "dB")),
    (113, "CONTOUR WIDTH", _N(1, 11, 1, 2)),
    (114, "IF NOTCH WIDTH", _O("NARROW", "WIDE")),
    (115, "SCP DISPLAY MODE", _O("SPECTRUM", "WATER FALL")),
    (116, "SCP SPAN FREQ", _M({"03": "50 kHz", "04": "100 kHz", "05": "200 kHz",
                               "06": "500 kHz", "07": "1000 kHz"}, 2)),
    (117, "SPECTRUM COLOR", _COLORS),
    (118, "WATER FALL COLOR", _O("BLUE", "GRAY", "GREEN", "ORANGE", "PURPLE", "RED", "SKY BLUE",
                                 "MULTI")),
    (119, "PRMTRC EQ1 FREQ", _CUT(100, 100, 7)), (120, "PRMTRC EQ1 LEVEL", _EQLEV),
    (121, "PRMTRC EQ1 BWTH", _EQBW),
    (122, "PRMTRC EQ2 FREQ", _CUT(700, 100, 9)), (123, "PRMTRC EQ2 LEVEL", _EQLEV),
    (124, "PRMTRC EQ2 BWTH", _EQBW),
    (125, "PRMTRC EQ3 FREQ", _CUT(1500, 100, 18)), (126, "PRMTRC EQ3 LEVEL", _EQLEV),
    (127, "PRMTRC EQ3 BWTH", _EQBW),
    (128, "P-PRMTRC EQ1 FREQ", _CUT(100, 100, 7)), (129, "P-PRMTRC EQ1 LEVEL", _EQLEV),
    (130, "P-PRMTRC EQ1 BWTH", _EQBW),
    (131, "P-PRMTRC EQ2 FREQ", _CUT(700, 100, 9)), (132, "P-PRMTRC EQ2 LEVEL", _EQLEV),
    (133, "P-PRMTRC EQ2 BWTH", _EQBW),
    (134, "P-PRMTRC EQ3 FREQ", _CUT(1500, 100, 18)), (135, "P-PRMTRC EQ3 LEVEL", _EQLEV),
    (136, "P-PRMTRC EQ3 BWTH", _EQBW),
    (137, "HF TX MAX POWER", _N(5, 100, 1, 3, "W")),
    (138, "50M TX MAX POWER", _N(5, 100, 1, 3, "W")),
    (139, "144M TX MAX POWER", _N(5, 50, 1, 3, "W")),
    (140, "430M TX MAX POWER", _N(5, 50, 1, 3, "W")),
    (141, "TUNER SELECT", _O("OFF", "INTERNAL", "EXTERNAL", "ATAS", "LAMP")),
    (142, "VOX SELECT", _O("MIC", "DATA")),
    (143, "VOX GAIN", _LEVEL), (144, "VOX DELAY", _N(30, 3000, 10, 4, "msec")),
    (145, "ANTI VOX GAIN", _LEVEL),
    (146, "DATA VOX GAIN", _LEVEL), (147, "DATA VOX DELAY", _N(30, 3000, 10, 4, "msec")),
    (148, "ANTI DVOX GAIN", _LEVEL),
    (149, "EMERGENCY FREQ TX", _DISEN),
    (150, "PRT/WIRES FREQ", _O("MANUAL", "PRESET")),
    # the manual gives 00030000 to 47000000 with no unit (the radio reaches 470 MHz, so a step is
    # most likely 10 Hz); it is shown as the plain number the radio uses
    (151, "PRESET FREQUENCY", _N(30000, 47000000, 1, 8)),
    (152, "SEARCH SETUP", _O("HISTORY", "ACTIVITY")),
    (153, "WIRES DG-ID", _N(0, 99, 1, 2, "", zero="AUTO")),
]
MENU = {f"{n:03d}": dict(spec, num=f"{n:03d}", name=name) for n, name, spec in _MENU_SPECS}

# The sections of the Menu tab: (title, first item, last item)
MENU_GROUPS = [
    ("AGC, display, general", 1, 9), ("Voice memory (DVS)", 10, 11),
    ("CW keyer, memories", 12, 22), ("Noise blanker", 23, 25),
    ("Beep, clock, CAT", 26, 33), ("Memory, split, timers", 34, 40),
    ("AM", 41, 49), ("CW", 50, 61), ("Data modes", 62, 73),
    ("FM, repeaters", 74, 86), ("Digital, ID", 87, 91),
    ("RTTY", 92, 101), ("SSB", 102, 110),
    ("Filters, contour", 111, 118), ("Parametric equalizer", 119, 136),
    ("TX power, tuner", 137, 141), ("VOX", 142, 148),
    ("Emergency, WIRES-X", 149, 153),
]


def menu_group_title(index):
    title, first, last = MENU_GROUPS[index]
    return f"{title}  {first:03d}-{last:03d}"

# Items that ask first, and why
MENU_WARN = {
    "031": "CAT RATE sets the speed of the radio's CAT port. The radio switches at once, and "
           "the panel (and ser2net) keep using the old speed, so the connection will stop working "
           "until they are set to match.",
    "032": "CAT TOT sets how long the radio waits for the end of a CAT command. A very short time "
           "can make it ignore commands from a remote connection.",
    "033": "With CAT RTS enabled the radio only listens to CAT while the RTS line is set. A "
           "connection through ser2net usually does not control that line, so the panel may "
           "lose control of the radio.",
    "039": "REF FREQ ADJ moves the radio's frequency reference, which shifts every frequency it "
           "transmits and receives. Change it only if you can measure the result.",
    "149": "EMERGENCY FREQ TX ENABLE lets the radio transmit on the emergency frequencies.",
}


def menu_decode(item, raw):
    """The value in a radio reply as a number (num, sgn, hz, time zone in minutes) or the text."""
    kind = item["kind"]
    try:
        if kind in ("num", "hz"):
            return int(raw)
        if kind == "sgn":
            return (-1 if raw[0] == "-" else 1) * int(raw[1:])
    except (ValueError, IndexError):
        return None
    return raw


def menu_encode(item, value, width=None):
    """The text to send for a value; width is the width of the radio's own last reply."""
    kind = item["kind"]
    if kind in ("num", "hz"):
        return f"{int(round(value)):0{width or item['digits']}d}"
    if kind == "sgn":
        return ("-" if value < 0 else "+") + f"{abs(int(round(value))):0{(width or item['digits']) - 1}d}"
    return str(value)


def menu_text(item, value):
    """A value as shown next to a slider."""
    if value is None:
        return "?"
    if item["kind"] == "num":
        if item.get("zero") is not None and value == 0:
            return item["zero"]
        shown = f"{value * item['scale']:.1f}" if item.get("scale") else str(int(value))
        return f"{shown} {item['unit']}".strip()
    if item["kind"] == "sgn":
        return f"{int(value):+d} {item['unit']}".strip()
    return str(value)


# ---- the radio's functions, for the Function tab ---------------------------------------------------
# From Yaesu's CAT manual. A function has a command (two letters), a selector (the digits that come
# before the value) and the width of its value. To read one, send COMMAND+SELECTOR+";"; the answer is
# COMMAND+SELECTOR+VALUE+";" and is recognised by its content, as every other reply is. "kind" is:
#   toggle  two values, (off, on)         choice  a list of values and their names
#   slider  a number from lo to hi        step    the size of one step
# "rx" marks what changes the sound of the receiver (which matters to a noise calibration).
# Not here, on purpose: AGC, narrow, bandwidth, the tuner and the power (they are on the Radio tab),
# the meters (ALC, power, SWR), and the radio's own volume (the panel never changes it).

FN_PAGES = ("Receive", "Noise", "Transmit", "CW", "FM etc")

CTCSS_HZ = (67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5,
            107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7,
            159.8, 162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8,
            196.6, 199.5, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1)


def _fn(ident, page, label, cmd, sel, width, kind, rx=False, warn=None, **kw):
    item = dict(id=ident, page=page, label=label, cmd=cmd, sel=sel, width=width, kind=kind,
                rx=rx, warn=warn, prefix=cmd + sel, read=f"{cmd}{sel};")
    item.update(kw)
    return item


def _hz(v):
    return f"{v} Hz"


def _ms(v):
    return f"{v} ms"


FUNCTIONS = [
    # --- Receive
    _fn("ipo", 0, "Preamp", "PA", "0", 1, "choice", rx=True,
        opts={"0": "IPO (preamp off)", "1": "AMP 1", "2": "AMP 2"}),
    _fn("att", 0, "Attenuator", "RA", "0", 1, "toggle", rx=True, opts=("0", "1")),
    _fn("rfg", 0, "RF gain", "RG", "0", 3, "slider", rx=True, lo=0, hi=255, step=1,
        fmt=lambda v: f"{v / 2.55:.0f}%"),
    _fn("sql", 0, "Squelch", "SQ", "0", 3, "slider", rx=True, lo=0, hi=100, step=1, fmt=str),
    _fn("cnt", 0, "Contour", "CO", "00", 4, "toggle", rx=True, opts=("0000", "0001")),
    _fn("cnf", 0, "Contour frequency", "CO", "01", 4, "slider", rx=True, lo=10, hi=3200, step=10,
        fmt=_hz),
    _fn("apf", 0, "APF (CW)", "CO", "02", 4, "toggle", rx=True, opts=("0000", "0001")),
    # --- Noise
    _fn("nb", 1, "Noise blanker", "NB", "0", 1, "toggle", rx=True, opts=("0", "1")),
    _fn("nbl", 1, "Noise blanker level", "NL", "0", 3, "slider", rx=True, lo=0, hi=10, step=1,
        fmt=str),
    _fn("dnr", 1, "DNR noise reduction", "NR", "0", 1, "toggle", rx=True,
        opts=("0", "1")),
    _fn("dnl", 1, "DNR level", "RL", "0", 2, "slider", rx=True, lo=1, hi=15, step=1, fmt=str),
    _fn("anf", 1, "Auto notch", "BC", "0", 1, "toggle", rx=True, opts=("0", "1")),
    _fn("mnf", 1, "Manual notch", "BP", "00", 3, "toggle", rx=True, opts=("000", "001")),
    _fn("mnq", 1, "Notch frequency", "BP", "01", 3, "slider", rx=True, lo=1, hi=320, step=1,
        fmt=lambda v: f"{v * 10} Hz"),
    # --- Transmit
    _fn("prc", 2, "Speech processor", "PR", "0", 1, "toggle", opts=("1", "2")),
    _fn("prl", 2, "Processor level", "PL", "", 3, "slider", lo=0, hi=100, step=1, fmt=str),
    _fn("meq", 2, "Mic equalizer", "PR", "1", 1, "toggle", opts=("1", "2")),
    _fn("mic", 2, "Mic gain", "MG", "", 3, "slider", lo=0, hi=100, step=1, fmt=str),
    _fn("mon", 2, "Monitor", "ML", "0", 3, "toggle", opts=("000", "001")),
    _fn("mol", 2, "Monitor level", "ML", "1", 3, "slider", lo=0, hi=100, step=1, fmt=str),
    _fn("vox", 2, "VOX", "VX", "", 1, "toggle", opts=("0", "1"),
        warn="VOX makes the radio transmit whenever sound reaches its microphone or data input. "
             "That includes sound the panel sends from this computer's microphone, and FreeDV's "
             "audio. Turn it on only if you want that."),
    _fn("vxg", 2, "VOX gain", "VG", "", 3, "slider", lo=0, hi=100, step=1, fmt=str),
    _fn("vxd", 2, "VOX delay", "VD", "", 4, "slider", lo=30, hi=3000, step=10, fmt=_ms),
    # --- CW
    _fn("kyr", 3, "Keyer", "KR", "", 1, "toggle", opts=("0", "1")),
    _fn("bki", 3, "Break-in", "BI", "", 1, "toggle", opts=("0", "1")),
    _fn("wpm", 3, "Keyer speed", "KS", "", 3, "slider", lo=4, hi=60, step=1,
        fmt=lambda v: f"{v} WPM"),
    _fn("ptc", 3, "Sidetone pitch", "KP", "", 2, "slider", lo=0, hi=75, step=1,
        fmt=lambda v: f"{300 + 10 * v} Hz"),
    _fn("bkd", 3, "Break-in delay", "SD", "", 4, "slider", lo=30, hi=3000, step=10, fmt=_ms),
    _fn("csp", 3, "CW spot (tuning tone)", "CS", "", 1, "toggle", opts=("0", "1")),
    _fn("moc", 3, "Monitor level (MONI)", "ML", "1", 3, "slider", lo=0, hi=100, step=1, fmt=str),
    # --- FM and more
    _fn("shf", 4, "Repeater shift", "OS", "0", 1, "choice",
        opts={"0": "Simplex", "1": "Plus (+)", "2": "Minus (-)"}),
    _fn("ctm", 4, "Tone mode", "CT", "0", 1, "choice",
        opts={"0": "Off", "1": "Tone enc/dec", "2": "Tone encode",
              "3": "DCS enc/dec", "4": "DCS encode"}),
    _fn("ctn", 4, "CTCSS tone", "CN", "00", 3, "choice",
        opts={f"{i:03d}": f"{hz:.1f} Hz" for i, hz in enumerate(CTCSS_HZ)}),
    _fn("lck", 4, "Dial lock (VFO A)", "LK", "", 1, "toggle", opts=("0", "1")),
    _fn("fst", 4, "Fast step (VFO A)", "FS", "", 1, "toggle", opts=("0", "1")),
]
FN = {f["id"]: f for f in FUNCTIONS}
FN_WIDTH = {f["prefix"]: f["width"] for f in FUNCTIONS}
FN_CMDS = {f["cmd"] for f in FUNCTIONS}
FN_BY_CMD = {c: [f["prefix"] for f in FUNCTIONS if f["cmd"] == c] for c in FN_CMDS}


def fn_text(item, raw):
    """What a value from the radio is called on screen."""
    if item["kind"] == "toggle":
        off, on = item["opts"]
        return "ON" if raw == on else "OFF" if raw == off else f"({raw})"
    if item["kind"] == "choice":
        return item["opts"].get(raw, f"({raw})")
    try:
        return item["fmt"](int(raw))
    except ValueError:
        return raw
