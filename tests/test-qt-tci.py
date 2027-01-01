#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt window's TCI server, from a program on one side to the radio's end of the audio bridge on the other, with the
simulated radio and stand-ins for the sound devices.

The program is a stand-in that says what Subspace says (JS8_Network/TciLink.cpp). If FREEDV_TCI_CLIENT is the
tci_link_test program of NK8O's FreeDV (src/rig_control/test/tci_link_test.cpp), FreeDV's own client is tried too.

    python3 tests/test-qt-tci.py          ("WRONG" marks a failure)
"""
import base64, json, os, socket, struct, subprocess, sys, tempfile, threading, time, types
from qt_standins import *

def free(kind=socket.SOCK_DGRAM):
    s = socket.socket(socket.AF_INET, kind); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
audio_port, tci_port = free(), free(socket.SOCK_STREAM)
bridge = A.Node(A.make_args(port=audio_port, bind="127.0.0.1", in_dev=5, out_dev=6, jitter_ms=60), True, log=lambda m: None); bridge.start()
sim = fake.Sim(); srv = fake.serve(sim, 0); sim.mode = "2"
# the microphone is "none": a program needs none
open(os.path.join(HOME, ".ft991a-panel.json"), "w").write(json.dumps(dict(
    host="127.0.0.1", port_cat=str(srv.getsockname()[1]), backend="cat", audio_port=str(audio_port), audio_jitter="60",
    audio_devices=dict(speakers=["Headphones", "Core Audio"], mic="none"), tci_on=True, tci_port=str(tci_port), tci_level=50)))
w = M.MainWindow("test", types.SimpleNamespace(host=None, port=None, backend=None)); w.show()
snap = lambda: w.radio.snapshot()

class Program:
    """Subspace's side of TCI: the same messages, in the same order; transmit audio is a 1500 Hz tone."""
    def __init__(self):
        self.s = socket.create_connection(("127.0.0.1", tci_port)); self.state, self.texts, self.rx, self.answers = {}, [], [], 0
        self.s.sendall(f"GET / HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n\r\n".encode())
        self.f = self.s.makefile("rb")
        while self.f.readline() != b"\r\n": pass
        self.n, self.lock = 0, threading.Lock(); threading.Thread(target=self.read, daemon=True).start()
    def frame(self, op, data):
        m, n = os.urandom(4), len(data)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n) if n < 65536 else bytes([0xFF]) + struct.pack(">Q", n))
        body = (np.frombuffer(data, np.uint8) ^ np.resize(np.frombuffer(m, np.uint8), n)).tobytes() if n else b""
        with self.lock: self.s.sendall(head + m + body)
    def say(self, text): self.frame(1, text.encode())
    def read(self):
        try:
            while True:
                a, b = self.f.read(2); n = b & 127
                n = struct.unpack(">H", self.f.read(2))[0] if n == 126 else struct.unpack(">Q", self.f.read(8))[0] if n == 127 else n
                d = self.f.read(n)
                if a & 15 == 1:
                    for c in d.decode().split(";"):
                        k, _, v = c.partition(":"); self.texts.append(c); v = v.split(",")
                        key = {"vfo": "vfo" + (v[1] if len(v) > 1 else "")}.get(k, k); self.state[key] = v[-1]
                        if k == "trx": self.answers += 1
                        if k == "ready": self.say("audio_samplerate:48000;"); self.say("audio_start:0;")
                elif a & 15 == 2:
                    h = struct.unpack("<16I", d[:64])
                    if h[6] == 1: self.rx.append(np.frombuffer(d[64:], "<f4")[::2])
                    elif h[6] == 3:
                        k = h[5] // 2; y = np.repeat(0.5 * np.sin(2 * np.pi * 1500 * (self.n + np.arange(k)) / 48000), 2).astype("<f4"); self.n += k
                        self.frame(2, struct.pack("<16I", 0, 48000, 3, 0, 0, 2 * k, 2, 2, *[0] * 8) + y.tobytes())
        except (OSError, ValueError, TypeError): pass
    def ptt(self, on):
        n = self.answers; self.say(f"trx:0,{'true' if on else 'false'};"); until(lambda: self.answers > n); return self.state.get("trx") == ("true" if on else "false")
    def close(self): self.s.shutdown(socket.SHUT_RDWR); self.s.close()
far = lambda n=10: np.frombuffer(b"".join(played.get(6, [])[-n:]), "<i2")[::2] / 32768
def breaks(x, hz):
    """Places where a steady tone is not its own continuation: a gap, a repeat or a splice."""
    c = 2 * np.cos(2 * np.pi * hz / 48000); r = np.abs(x[2:] - c * x[1:-1] + x[:-2]); return int((r > 0.02).sum())

print("--- 1. it was on in ft991a-panel.py, so it is on here")
say("the server runs, on its port", w.tci is not None and w.tci_port.value() == tci_port and w.tci_on.isChecked())
until(lambda: w.state.text() == "Receiving")
p = Program(); until(lambda: "start" in p.texts); say("a program connects, and is told all it needs", until(lambda: p.state.get("ready") is not None and "start" in p.texts) and p.state["vfo0"] == "14074000" and p.state["modulation"] == "usb" and any(t.startswith("protocol:ft991a-panel,2.0") for t in p.texts))
say("the Bridge tab says so", until(lambda: "1 program connected" in w.tci_note.text() and "flowing" in w.tci_note.text(), 4), w.tci_note.text())

print("--- 2. what it hears")
w.vol.setValue(0); w.ssnr.isChecked() or w.ssnr.click(); w.mode.setCurrentText("CW-U"); w._on_mode(); until(lambda: w.filter_shown == "CW"); del p.rx[:]; pump(1.5); x = np.concatenate(p.rx)
say("the radio as it came: not Vol (0 here), SSNR or the CW filter", abs(np.abs(x[4800:]).max() - 12000 / 32768) < 0.02 and breaks(x[4800:], 600) == 0, f"{len(x) / 48000:.2f} s, {breaks(x[4800:], 600)} gaps"); w.ssnr.click()

print("--- 3. control")
sim.mode = "7"; until(lambda: snap()["mode"] == "CWR"); p.say("modulation:0,cw;"); pump(0.5); say("asked for CW, CW-L stays CW-L", sim.mode == "7")
p.say("vfo:0,0,7078000;"); p.say("modulation:0,digu;"); say("another band, and data mode", until(lambda: sim.freq == 7078000 and sim.mode == "C" and sim.band == 3) and until(lambda: w.vfo["A"].hz == 7078000 and w.mode.currentText() == "DATA-USB", 4))
p.say("vfo:0,0,14074000;"); pump(1.5); say("a program changes the band only: the mode stays", sim.freq == 14074000 and sim.band == 5 and sim.mode == "C"); p.say("vfo:0,0,7078000;"); p.say("modulation:0,digu;"); pump(1.5); say("or asks for the mode that it was in: it has it", sim.band == 3 and sim.mode == "C" and snap()["mode"] == "PKTUSB")
p.say("rx_filter_band:0,300,2700;"); say("the bandwidth, and its answer", until(lambda: p.state.get("rx_filter_band") == "2700") and until(lambda: M.bw_hz("SSB", bool(sim.narrow), sim.bw_idx) == 2400))
p.say("drive:40;"); say("the power", until(lambda: sim.power == 40)); w.power.setValue(25); w._on_power(25); say("and the panel's own change reaches the program", until(lambda: p.state.get("drive") == "25", 5))
w.tune("A", 7074500); say("so does its tuning", until(lambda: p.state.get("vfo0") == "7074500", 4))

print("--- 4. transmitting")
say("silence at the radio before", np.abs(far()).max() == 0); say("it keys, with no microphone chosen", p.ptt(True) and until(lambda: sim.tx == 1)); pump(3.0); y = far(200)
say("its tone reaches the radio's end whole, at the TX level", breaks(y, 1500) == 0 and abs(np.abs(y).max() - 0.25) < 0.02, f"{breaks(y, 1500)} gaps in {len(y) / 48000:.1f} s, peak {np.abs(y).max():.2f}")
say("the window shows it, and its meters reach the program", w.state.text() == "TRANSMITTING" and w.ptt.text() == "Stop TCI" and float(p.state["tx_power"]) >= 0 and "tx_swr" in p.state)
say("nothing here can tune or key meanwhile", not w.tune("A", 7040000) and "TCI" in (w.cw.op.why_not() or "")); f0 = sim.freq; w.knob("vfoa", 5); pump(0.3); say("nor can a knob", sim.freq == f0)
say("it unkeys", p.ptt(False) and until(lambda: sim.tx == 0)); until(lambda: not snap()["ptt"]); pump(0.5); say("and it is silent again", np.abs(far()).max() == 0)
p.ptt(True); until(lambda: sim.tx == 1); pump(0.5); QTest.keyClick(w, Qt.Key.Key_Space); say("the space bar stops it, and does not key the radio itself", until(lambda: sim.tx == 0) and not pump(0.5) and sim.tx == 0 and not w.ptt.isChecked() and until(lambda: p.state["trx"] == "false"))
until(lambda: not snap()["ptt"]); p.ptt(True); until(lambda: sim.tx == 1); p.say("trx:0,false;"); until(lambda: w.tci._tx is None); until(lambda: not snap()["ptt"], 2); w.ptt.click(); pump(0.6); say("the operator's PTT right after it is not cut off", sim.tx == 1); p.ptt(True); pump(0.3); say("and a program is refused while it is on", not w.tci_transmitting()); w.ptt.click(); until(lambda: not snap()["ptt"])
p.ptt(True); until(lambda: sim.tx == 1); w._restart_audio(); say("the audio is restarted while it transmits: it unkeys", until(lambda: sim.tx == 0)); pump(1.0)
say("and it hears the radio again afterwards", (p.rx.clear(), until(lambda: len(p.rx) > 20))[1]); until(lambda: not snap()["ptt"])

print("--- 5. two programs, and endings")
q = Program(); until(lambda: q.state.get("ready") is not None); pump(0.3); del q.rx[:], p.rx[:]; pump(1.0); say("both hear the radio", breaks(np.concatenate(p.rx), 600) == 0 and breaks(np.concatenate(q.rx), 600) == 0 and len(q.rx) > 80)
p.ptt(True); until(lambda: sim.tx == 1); first = w.tci._tx; q.ptt(True); pump(0.3); say("one at a time transmits", w.tci._tx is first and first is not None); p.close(); say("a program that vanishes while transmitting lets the radio go", until(lambda: sim.tx == 0))
until(lambda: not snap()["ptt"]); q.ptt(True); until(lambda: sim.tx == 1); w.toggle_connect(); say("Disconnect unkeys first", sim.tx == 0); say("and the program is told", until(lambda: "stop" in q.texts)); w.toggle_connect(); until(lambda: w.state.text() == "Receiving")
w.tci_on.click(); say("off: it is gone", w.tci is None and w.tci_note.text() == "Off." and json.load(open(M.SETTINGS_FILE))["tci_on"] is False)
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", tci_port)); s.listen(1); w.tci_on.click(); say("the port is taken: it says so, in the window", not w.tci_on.isChecked() and "Could not start" in w.tci_note.text(), w.tci_note.text()); s.close(); w.tci_on.click(); say("and then it starts", w.tci is not None)

prog = os.environ.get("FREEDV_TCI_CLIENT")
if prog:
    print("--- 6. FreeDV's own TCI client")
    raw, lines = tempfile.mktemp(), []
    f = subprocess.Popen([prog, str(tci_port), raw], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    threading.Thread(target=lambda: [lines.append(l.strip()) for l in f.stdout], daemon=True).start()
    def do(c): f.stdin.write(c + "\n"); f.stdin.flush()
    say("it connects, and reads the frequency", until(lambda: "connected" in lines and any(l.startswith(f"freq {sim.freq} ") for l in lines)))
    do("freq 14236000"); say("it sets the frequency, the band and data mode", until(lambda: sim.freq == 14236000 and sim.mode == "C" and sim.band == 5)); pump(2.0)
    for over in (1, 2):
        do("tx"); say(f"over {over}: it keys", until(lambda: sim.tx == 1)); pump(3.0); y = far(200); say(f"over {over}: whole", breaks(y, 1500) == 0 and np.abs(y).max() > 0.2, f"{breaks(y, 1500)} gaps in {len(y) / 48000:.1f} s")
        do("rx"); say(f"over {over}: it unkeys", until(lambda: sim.tx == 0)); until(lambda: not snap()["ptt"]); pump(1.0)
    say("it had nothing to complain of", not any(l.startswith("error") for l in lines), str([l for l in lines if l.startswith("error")]))
    do("tx"); until(lambda: sim.tx == 1); pump(0.5); w.ptt.click(); say("stopped here, it tells the operator", until(lambda: any("stopped transmitting" in l for l in lines)) and sim.tx == 0); do("rx"); pump(0.6)
    do("quit"); f.wait(10); x = np.fromfile(raw, "<i2") / 32768; on = np.flatnonzero(np.abs(x) > 0.1); head = x[on[0] + 4800:on[0] + 4800 + 72000]; say("and it received without gaps", breaks(head, 600) == 0, f"{breaks(head, 600)} gaps in 1.5 s")
until(lambda: not snap()["ptt"]); q = Program(); until(lambda: q.state.get("ready") is not None); pump(0.3); q.ptt(True); until(lambda: sim.tx == 1); w.close(); say("closing while a program transmits unkeys the radio", until(lambda: sim.tx == 0, 2))
bridge.stop(); srv.close()
print("ALL OK" if not bad else f"{len(bad)} WRONG"); sys.stdout.flush(); os._exit(1 if bad else 0)
