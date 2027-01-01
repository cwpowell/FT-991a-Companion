#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""Logging from the Qt CW window (ft991log.py): the ADIF file, the WSJT-X messages over UDP and the N3FJP API, with the
simulated radio; and the VFO displays.

    python3 tests/test-qt-log.py          ("WRONG" marks a failure)
"""
import json, os, re, socket, struct, sys, threading, time, types
from qt_standins import *
import ft991log as L

def parse(rec): return {k.lower(): v[:int(n)] for k, n, v in re.findall(r"<(\w+):(\d+)>([^<]*)", rec)}
class Stream:
    """Reads a QDataStream as a logging program does."""
    def __init__(self, b): self.b, self.i = b, 0
    def get(self, f): v = struct.unpack_from(">" + f, self.b, self.i); self.i += struct.calcsize(">" + f); return v[0]
    def text(self): n = self.get("I"); v = self.b[self.i:self.i + n].decode(); self.i += n; return v
    def when(self): d, ms, utc = self.get("q"), self.get("I"), self.get("B"); return d, ms, utc
udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); udp.bind(("127.0.0.1", 0)); udp.settimeout(0.01); got = []
def listen():
    while True:
        try: got.append(udp.recv(65536))
        except socket.timeout: pass
threading.Thread(target=listen, daemon=True).start()
def kind(n): return [g for g in got if struct.unpack(">III", g[:12])[2] == n]
tcp = socket.socket(); tcp.bind(("127.0.0.1", 0)); tcp.listen(2); n3 = []
def n3fjp():
    while True:
        c, _ = tcp.accept(); d = b""
        while (x := c.recv(4096)): d += x
        n3.append(d.decode()); c.close()
threading.Thread(target=n3fjp, daemon=True).start()
sim = fake.Sim(); srv = fake.serve(sim, 0); sim.mode = "3"; sim.freq = 14025300
file = os.path.join(HOME, "logs", "my.adi"); contest = os.path.join(HOME, "contest.adi")
open(os.path.join(HOME, ".ft991a-panel.json"), "w").write(json.dumps(dict(host="127.0.0.1", port_cat=str(srv.getsockname()[1]), backend="cat", cw_mycall="NK8O",
    audio_port="1", logging=dict(udp_port=udp.getsockname()[1], n3fjp=True, n3fjp_port=tcp.getsockname()[1], adif_path=file, grid="EN34"))))
w = M.MainWindow("test", types.SimpleNamespace(host=None, port=None, backend=None)); w.show(); cw = w.cw; cw.show()
until(lambda: w.state.text() == "Receiving" and w.vfo["A"].hz == 14025300); snap = lambda: w.radio.snapshot()
records = lambda p=file: [parse(r) for r in open(p).read().split("<eoh>")[1].split("<eor>") if r.strip()]

print("--- 1. a contact")
say("no call: refused, and no file", not cw.log_contact() and "Call" in cw.status.text() and not os.path.exists(file))
cw.call_entry.setText("w1aw/é"); cw.name_entry.setText("Zoë"); cw.qth_entry.setText("Newington"); cw.cmt_entry.setText("a <b> c"); cw.rst_entry.setText("579")
say("it is logged, and the fields are cleared", cw.log_contact() and cw.call_entry.text() == cw.name_entry.text() == "" and cw.rst_entry.text() == "599", cw.status.text())
raw = open(file, encoding="utf-8").read(); body = raw.split("<eoh>")[1]; r = {}; i = 0; b = body.encode()
while (m := re.compile(rb"<(\w+):(\d+)>").search(b, i)): n = int(m[2]); r[m[1].decode()] = b[m.end():m.end() + n].decode(); i = m.end() + n
say("the file: lengths in bytes, and every field", r["call"] == "W1AW/É" and r["name"] == "Zoë" and r["comment"] == "a <b> c" and r["freq"] == "14.025300" and (r["band"], r["mode"], r["rst_sent"], r["rst_rcvd"]) == ("20m", "CW", "579", "599") and r["station_callsign"] == "NK8O" and r["my_gridsquare"] == "EN34" and "stx" not in r and abs(int(r["time_on"][:2]) - time.gmtime().tm_hour) in (0, 23), str(r))
say("over UDP, types 5 and 12", until(lambda: kind(5) and kind(12)))
s = Stream(kind(5)[0]); s.i = 12; ident, off, call, grid, hz, mode, rs, rr, pwr, cmt, name, on, op, my, mygrid, xs, xr = s.text(), s.when(), s.text(), s.text(), s.get("Q"), *[s.text() for _ in range(6)], s.when(), *[s.text() for _ in range(5)]
say("type 5 reads back whole", (ident, call, hz, mode, rs, rr, name, my, mygrid) == ("FT-991A WRITELOG", "W1AW/É", 14025300, "CW", "579", "599", "Zoë", "NK8O", "EN34") and s.i == len(s.b) and off[2] == 1 and off[0] == int(time.time() // 86400) + 2440588)
s = Stream(kind(12)[0]); s.i = 12; s.text(); a = s.text(); say("type 12 is the same record", body.strip() in a and "<eoh>" in a and s.i == len(s.b))
say("N3FJP has it", until(lambda: n3) and n3[0].startswith("<CMD><ADDADIFRECORD><VALUE><call:") and n3[0].endswith("</VALUE></CMD>\r\n"))
cw.call_entry.setText("K1ABC"); cw.call_entry.editingFinished.emit(); say("a typed call is announced, for a look-up", until(lambda: any(b"K1ABC" in g for g in kind(1)))); s = Stream(kind(1)[-1]); s.i = 12; say("status: the frequency and mode", (s.text(), s.get("Q"), s.text()) == ("FT-991A WRITELOG", 14025300, "CW")); cw.call_entry.clear()

from PyQt6.QtTest import QTest
cw.call_entry.clear(); QTest.keyClicks(cw.call_entry, "nk8o/p"); cw.call_entry.setCursorPosition(1); QTest.keyClicks(cw.call_entry, "x"); say("a call is in capitals as it is typed", cw.call_entry.text() == "NXK8O/P" and cw.call_entry.cursorPosition() == 2, cw.call_entry.text()); cw.call_entry.clear()
say("the tag for QLog can be switched off, and is not doubled", L.log_ident(dict(udp_id="X", lookup=False)) == "X" and L.log_ident(dict(udp_id="X WRITELOG", lookup=True)) == "X WRITELOG")
print("--- 2. the report goes with the mode")
def five(snapshot, **k):
    s = Stream(L.wx_logged("x", L.make_contact(snapshot, "W1AW"), **k)[0]); s.i = 12; s.text(); s.when(); s.text(); s.text(); s.get("Q"); return s.text()
say("QSO Logged names the sideband", [five(dict(freq=7200000, mode=m)) for m in ("LSB", "USB", "CW")] == ["LSB", "USB", "CW"] and five(dict(freq=7200000, mode="LSB"), sideband=False) == "SSB")
sim.mode = "2"; say("SSB: 59", until(lambda: cw.rst_entry.text() == cw.rst_r_entry.text() == "59", 4))
cw.call_entry.setText("W2X"); cw.rst_r_entry.setText("56"); cw.log_contact(); r = records()[-1]; say("logged so, and 59 again afterwards", (r["rst_sent"], r["rst_rcvd"], r["mode"], r["submode"]) == ("59", "56", "SSB", "USB") and cw.rst_entry.text() == cw.rst_r_entry.text() == "59")
cw.rst_entry.setText("57"); sim.mode = "3"; until(lambda: cw.rst_r_entry.text() == "599", 4); say("a report that was typed is left alone", cw.rst_entry.text() == "57"); cw.rst_entry.setText("")
cw.call_entry.setText("W3X"); cw.log_contact(); say("a blank one is the mode's own", records()[-1]["rst_sent"] == "599")

print("--- 3. split, XIT, and macros")
sim.freq_b, sim.tx_vfo = 14030000, 1; until(lambda: snap()["split"] and snap()["freq_b"] == 14030000); cw.call_entry.setText("W4X"); cw.log_contact(); r = records()[-1]; say("split: the transmit frequency, and the receive one", (r["freq"], r["freq_rx"], r["band_rx"]) == ("14.030000", "14.025300", "20m"))
sim.tx_vfo, sim.clar, sim.xit = 0, 150, 1; until(lambda: not snap()["split"] and snap().get("xit") and snap()["clar"] == 150, 4); cw.call_entry.setText("W5X"); cw.log_contact(); r = records()[-1]; say("XIT counts", r["freq"] == "14.025450" and "freq_rx" not in r); sim.clar = sim.xit = 0
cw.op.send_text = lambda t: (sent.append(t), (True, t))[1]; sent = []; cw.set_serial(7); cw.call_entry.setText("W6X"); cw.nr_rcvd_entry.setText("42"); cw.send("TU <CNTR> <INCR><CLRLOG><LOG>"); r = records()[-1]
say("<LOG> logs the number that was sent, then it moves on", sent == ["TU TT7"] and (r["call"], r["stx"], r["srx"]) == ("W6X", "7", "42") and cw.serial == 8 and cw.call_entry.text() == "")
cw.op.send_text = lambda t: (False, "no"); n = len(records()); cw.call_entry.setText("W7X"); cw.send("TU <LOG><INCR>"); say("nothing was sent: nothing is logged", len(records()) == n and cw.serial == 8 and cw.call_entry.text() == "W7X")
cw.op.send_text = lambda t: (True, t); cw.call_entry.clear(); cw.send("TU <LOG><INCR>"); say("no call to log: the number stays", cw.serial == 8 and "Call" in cw.status.text())

print("--- 4. the settings, and trouble")
cw._on_log_setup(); d = cw.log_dialog; boxes = [x for x in d.findChildren(M.QCheckBox)]; edits = d.findChildren(M.QLineEdit); say("the settings show what is in use", any(e.text() == file for e in edits))
next(e for e in edits if e.text() == file).setText(contest); next(b for b in boxes if "macro profile" in b.text()).setChecked(True); d.accept(); pump(0.1)
cw.call_entry.setText("W8X"); cw.log_contact(); say("a file of the macro profile's own", records(contest)[-1]["call"] == "W8X" and len(records()) == n)
cw.profile_combo.setCurrentText("Two"); cw._save_profile(); cw.cur.pop("adif_path", None); cw.call_entry.setText("W9X"); cw.log_contact(); say("another profile uses the usual one", records()[-1]["call"] == "W9X"); cw.select_profile("Default"); say("and it is still there", cw.log_path() == contest)
cw.cur["adif_path"] = HOME; n = len(kind(5)); cw.call_entry.setText("N0X"); say("the file cannot be written: it says so, keeps the fields and sends nothing", not cw.log_contact() and cw.call_entry.text() == "N0X" and not pump(0.2) and len(kind(5)) == n, cw.status.text()); cw.cur["adif_path"] = contest
tcp.close(); w.cfg["logging"]["n3fjp_port"] = 1; t0 = time.time(); cw.log_contact(); say("N3FJP does not answer: it does not wait, and says so", time.time() - t0 < 0.5 and until(lambda: "N3FJP did not get" in cw.status.text()) and records(contest)[-1]["call"] == "N0X", cw.status.text())

print("--- 5. the VFO displays")
v = w.vfo["A"]; shown = lambda v: "".join(l.text() + ("." if i == 2 and v.dots[0].text() == "." else "." if i == 5 and v.dots[1].text() == "." else "") for i, l in enumerate(v.labels)).strip()
say("14 MHz has no zero in front", shown(v) == "14.025.300", shown(v)); v.set_hz(7074000); say("nor 7", shown(v) == "7.074.000"); v.set_hz(630000); say("nor 630 kHz, and no stray dot", shown(v) == "630.000"); v.set_hz(146520000); say("146 MHz is whole", shown(v) == "146.520.000")
pump(1.2); say("light blue on the VFO that transmits", v.role == "tx" and w.vfo["B"].role == "" and "#64b5f6" in v.styleSheet())
w.ptt.click(); say("dark blue while it does", until(lambda: v.role == "on") and "#0d47a1" in v.styleSheet()); say("the meters read properly", until(lambda: "%" in w.meters["alc"].text()) and "%%" not in "".join(m.text() for m in w.meters.values()), w.meters["alc"].text()); w.ptt.click(); say("and back", until(lambda: v.role == "tx"))
w.split.click(); say("split: it is VFO B", until(lambda: w.vfo["B"].role == "tx" and v.role == "")); w.toggle_connect(); pump(0.2); say("not connected: neither", v.role == w.vfo["B"].role == "")
w.close(); srv.close(); print("ALL OK" if not bad else f"{len(bad)} WRONG"); sys.stdout.flush(); os._exit(1 if bad else 0)
