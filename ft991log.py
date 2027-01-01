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

"""Logging contacts: an ADIF file here, logging programs that listen for WSJT-X over UDP (QLog, CQRLOG, Log4OM, N1MM,
JTAlert ...), and the N3FJP programs over their TCP API. From K3panel's wsjtxlog.py. No Qt here.

The WSJT-X messages are big-endian QDataStreams: magic, schema, type and the program's id, then the fields. Text is its
length and UTF-8; a time is a Julian day, milliseconds since midnight and 1 for UTC."""
import datetime
import queue
import socket
import struct
import threading
from pathlib import Path

LOG_ID = "FT-991A"                            # what a logging program calls us
LOG_FILE = Path.home() / "ft991a_log.adi"
LOG_DEFAULTS = dict(udp=True, udp_host="127.0.0.1", udp_port=2237, udp_id=LOG_ID, sideband=True, lookup=True,
                    n3fjp=False,
                    n3fjp_host="127.0.0.1", n3fjp_port=1100, adif=True, adif_path=str(LOG_FILE), grid="")

LOG_BANDS = ((1.8, 2.0, "160m"), (3.5, 4.0, "80m"), (5.06, 5.45, "60m"), (7.0, 7.3, "40m"), (10.1, 10.15, "30m"),
             (14.0, 14.35, "20m"), (18.068, 18.168, "17m"), (21.0, 21.45, "15m"), (24.89, 24.99, "12m"),
             (28.0, 29.7, "10m"), (50.0, 54.0, "6m"), (144.0, 148.0, "2m"), (420.0, 450.0, "70cm"))
# the radio's mode -> ADIF mode and submode
LOG_MODES = {"CW": ("CW", ""), "CWR": ("CW", ""), "USB": ("SSB", "USB"), "LSB": ("SSB", "LSB"), "AM": ("AM", ""),
             "AMN": ("AM", ""), "FM": ("FM", ""), "FMN": ("FM", ""), "RTTY": ("RTTY", ""), "RTTYR": ("RTTY", ""),
             "C4FM": ("DIGITALVOICE", "C4FM"), "PKTUSB": ("DATA", ""), "PKTLSB": ("DATA", ""), "FM-D": ("DATA", "")}
PHONE_MODES = ("USB", "LSB", "AM", "AMN", "FM", "FMN", "C4FM")


def log_band(hz):
    return next((name for lo, hi, name in LOG_BANDS if lo <= hz / 1e6 <= hi), "")


def default_report(mode):
    """The usual signal report: 59 by voice, 599 in CW and data."""
    return "59" if mode in PHONE_MODES else "599"


def log_settings(cfg):
    saved = cfg.get("logging")
    return dict(LOG_DEFAULTS, **{k: v for k, v in (saved if isinstance(saved, dict) else {}).items()
                                 if type(v) is type(LOG_DEFAULTS.get(k))})


def log_ident(c):
    """The name that a logging program sees. QLog looks a call up (name, QTH, earlier contacts) when it gets a grid with
    it, as from WSJT-X, or when the program's name has WRITELOG in it: that one knows no grids either."""
    return c["udp_id"] + (" WRITELOG" if c["lookup"] and "WRITELOG" not in c["udp_id"] else "")


# ---- ADIF -------------------------------------------------------------------------------------------------------
def adif_record(fields):
    """One record from (name, value) pairs. Empty ones are left out."""
    out = []
    for name, value in fields:
        value = " ".join(str(value).split()) if value is not None else ""
        if value:
            out.append(f"<{name}:{len(value.encode('utf-8'))}>{value}")
    return " ".join(out) + " <eor>\n"


def adif_head():
    return f"<adif_ver:5>3.1.4 <programid:{len(LOG_ID)}>{LOG_ID} <eoh>\n"


def append_adif(path, record):
    """Add a record to a file, which is begun if it is not there. Raises OSError."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        if f.tell() == 0:
            f.write("FT-991A Companion log\n" + adif_head())
        f.write(record)


# ---- the WSJT-X messages --------------------------------------------------------------------------------------------
def _wx_text(s):
    b = str(s).encode("utf-8")
    return struct.pack(">I", len(b)) + b


def _wx_time(t):
    ms = (t.hour * 3600 + t.minute * 60 + t.second) * 1000 + t.microsecond // 1000
    return struct.pack(">qIB", t.date().toordinal() + 1721425, ms, 1)


def _wx_head(kind, ident):
    return struct.pack(">III", 0xADBCCBDA, 3, kind) + _wx_text(ident)


def wx_heartbeat(ident):
    """Type 0. A logging program takes contacts only from a program that it has heard of."""
    return _wx_head(0, ident) + struct.pack(">I", 3) + _wx_text("2.7.0") + _wx_text(LOG_ID)


def wx_status(ident, hz, mode, mycall, grid, call="", report=""):
    """Type 1: where the radio is, and whom it is working (many logging programs look the call up)."""
    off = b"\0"
    return (_wx_head(1, ident) + struct.pack(">Q", hz) + _wx_text(mode) + _wx_text(call) + _wx_text(report)
            + _wx_text(mode) + off * 3 + struct.pack(">II", 0, 0) + _wx_text(mycall) + _wx_text(grid) + _wx_text("")
            + off + _wx_text("") + off + off + struct.pack(">II", 0, 0) + _wx_text("Default") + _wx_text(""))


def wx_logged(ident, q, sideband=True):
    """Types 5 and 12, the contact itself and as ADIF. q is a contact made by make_contact(). Type 5 has one field for
    the mode: with sideband it says USB or LSB there, which QLog takes apart into SSB and the submode."""
    f = dict(q["fields"])
    mode = f["submode"] if sideband and f["mode"] == "SSB" else f["mode"]
    five = (_wx_head(5, ident) + _wx_time(q["time"]) + _wx_text(f["call"]) + _wx_text("") + struct.pack(">Q", q["hz"])
            + _wx_text(mode) + _wx_text(f["rst_sent"]) + _wx_text(f["rst_rcvd"]) + _wx_text(f["tx_pwr"] or "")
            + _wx_text(f["comment"]) + _wx_text(f["name"]) + _wx_time(q["time"]) + _wx_text(f["operator"])
            + _wx_text(f["operator"]) + _wx_text(f["my_gridsquare"]) + _wx_text(f["stx"]) + _wx_text(f["srx"]))
    return five, _wx_head(12, ident) + _wx_text(adif_head() + q["record"])


# ---- a contact ------------------------------------------------------------------------------------------------------
def make_contact(snapshot, call, rst_sent="", rst_rcvd="", stx="", srx="", name="", qth="", comment="", mycall="",
                 grid="", when=None):
    """A contact, now, on the radio's frequency and mode. The frequency is the one it transmits on: VFO B in split, and
    with XIT. The sent serial number is kept only if one was received."""
    s = snapshot
    rx = s.get("freq") or 0
    tx = (s.get("freq_b") or rx) if s.get("split") else rx
    tx += (s.get("clar") or 0) if s.get("xit") and tx else 0
    mode, sub = LOG_MODES.get(s.get("mode"), ("", ""))
    t = when or datetime.datetime.now(datetime.timezone.utc)
    usual = default_report(s.get("mode"))
    split = bool(s.get("split")) and rx
    mhz = lambda hz: f"{hz / 1e6:.6f}" if hz else ""
    fields = [("call", call), ("qso_date", t.strftime("%Y%m%d")), ("time_on", t.strftime("%H%M%S")),
              ("time_off", t.strftime("%H%M%S")), ("band", log_band(tx)), ("freq", mhz(tx)),
              ("band_rx", log_band(rx) if split else ""), ("freq_rx", mhz(rx) if split else ""), ("mode", mode),
              ("submode", sub), ("rst_sent", rst_sent or usual), ("rst_rcvd", rst_rcvd or usual),
              ("stx", stx if srx else ""), ("srx", srx), ("name", name), ("qth", qth), ("comment", comment),
              ("tx_pwr", s.get("power_w")), ("station_callsign", mycall), ("operator", mycall), ("my_gridsquare", grid)]
    return dict(time=t, hz=tx, fields=fields, record=adif_record(fields))


class LogSender:
    """Sends to the logging programs on a thread of its own, so that one that does not answer holds nothing up. tell
    (from that thread) hears only of what went wrong."""

    def __init__(self, tell):
        self.tell, self.jobs = tell, queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def udp(self, host, port, *messages, quiet=False):
        self.jobs.put((self._udp, (host, port, messages), None if quiet else "The logging program (UDP)"))

    def n3fjp(self, host, port, record):
        text = f"<CMD><ADDADIFRECORD><VALUE>{record.strip()}</VALUE></CMD>\r\n"
        self.jobs.put((self._tcp, (host, port, text), "N3FJP"))

    @staticmethod
    def _udp(host, port, messages):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for m in messages:
                s.sendto(m, (host, port))

    @staticmethod
    def _tcp(host, port, text):
        with socket.create_connection((host, port), timeout=3) as s:
            s.sendall(text.encode("utf-8"))

    def _run(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            send, args, name = job
            try:
                send(*args)
            except (OSError, UnicodeError) as exc:
                if name:
                    self.tell(f"{name} did not get the contact: {exc}")

    def close(self):
        """Let what is waiting go out first, for a moment."""
        self.jobs.put(None)
        self.thread.join(3.5)
