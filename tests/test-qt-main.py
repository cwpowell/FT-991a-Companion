#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt main window (ft991main.py, ft991link.py) against the simulated radio and the other end of the audio bridge, with
stand-ins for the sound devices. The audio really goes over UDP. No radio, sound card or screen is needed.

    python3 tests/test-qt-main.py          ("WRONG" marks a failure)
"""
import array, importlib.util, json, math, os, socket, sys, tempfile, threading, time, types
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = os.environ["USERPROFILE"] = HOME = tempfile.mkdtemp()
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import ft991audio as A
bad = 0
def say(what, good, extra=""):
    global bad
    bad += not good
    print(f"   {what}: {extra} {'OK' if good else 'WRONG'}")

# ---- sound devices: a stream calls its callback on time; what is played is kept, and what is recorded is a tone
played, opened, closed = {}, [], []
class Stream:
    latency = 0.01
    def __init__(self, device=None, samplerate=48000, channels=1, blocksize=480, callback=None, out=True, **_kw):
        if device == 9: raise RuntimeError("device 9 is broken")
        self.device, self.rate, self.ch, self.n, self.cb, self.out, self.go = device, samplerate, channels, blocksize or 480, callback, out, False
        opened.append((device, out))
    def start(self): self.go = True; threading.Thread(target=self.run, daemon=True).start()
    def run(self):
        t, k = time.perf_counter(), 0
        while self.go:
            if self.out:
                buf = bytearray(self.n * 2 * self.ch); self.cb(memoryview(buf), self.n, None, None); played.setdefault(self.device, []).append(bytes(buf))
            else:
                self.cb(array.array("h", [int(TONE[self.device] * math.sin(2 * math.pi * 600 * (k + i) / self.rate)) for i in range(self.n)]).tobytes(), self.n, None, None); k += self.n
            t += self.n / self.rate; time.sleep(max(0, t - time.perf_counter()))
    def stop(self): self.go = False
    def close(self): closed.append(self.device)
TONE = {1: 8000, 5: 12000, None: 8000}
DEVICES = [("Speakers", 0, 2), ("Microphone", 1, 0), ("Headphones", 0, 2)]
A.sd = types.SimpleNamespace(RawOutputStream=lambda **k: Stream(out=True, **k), RawInputStream=lambda **k: Stream(out=False, **k),
    query_hostapis=lambda: [{"name": "Core Audio"}], _terminate=lambda: None, _initialize=lambda: None,
    query_devices=lambda *a, **k: [dict(name=n, hostapi=0, max_input_channels=i, max_output_channels=o) for n, i, o in DEVICES])
A.AUDIO_OK = True
import ft991main as M
M.AUDIO_OK = True
from ft991cw import Sidetone
Sidetone.start = lambda self: True                             # (its own stream is not under test here)
spec = importlib.util.spec_from_file_location("fake", os.path.join(ROOT, "fake-ft991a.py"))
fake = importlib.util.module_from_spec(spec); spec.loader.exec_module(fake)
app = QApplication([])
def until(f, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if f(): return True
        time.sleep(0.005)
    return bool(f())
def pump(seconds): until(lambda: False, seconds)
def loud(data): return max((abs(x) for x in array.array("h", data)), default=0)

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); audio_port = s.getsockname()[1]; s.close()
bridge = A.Node(A.make_args(port=audio_port, bind="127.0.0.1", in_dev=5, out_dev=6, jitter_ms=40), True, log=lambda m: None); bridge.start()
sim = fake.Sim(); srv = fake.serve(sim, 0); sim.mode = "2"; radio_port = srv.getsockname()[1]
OLD = dict(host="127.0.0.1", port_cat=str(radio_port), backend="cat", audio_port=str(audio_port), audio_jitter="60", audio_mode="remote",
           audio_rx_pct=100, audio_devices=dict(speakers=["Headphones", "Core Audio"], mic=["Microphone", "Core Audio"], radio_in="direct"),
           cal_po_raw=[[125, 50], [250, 100]], band_memory={"40m": [7030000, "CW"]}, geometry2="1x1")
old_file = os.path.join(HOME, ".ft991a-panel.json"); open(old_file, "w").write(json.dumps(OLD)); before = open(old_file).read()

print("--- 1. it starts as ft991a-panel.py was left, and Connect brings the radio and its sound")
w = M.MainWindow("test", types.SimpleNamespace(host=None, port=None, backend=None)); w.show()
snap = lambda: w.radio.snapshot()
say("it connects by itself", until(lambda: "Receiving" == w.state.text()), w.state.text())
say("frequency and mode", until(lambda: w.vfo["A"].hz == 14074000 and w.mode.currentText() == "USB" and w.vfo["B"].hz == 7074000))
say("the output that was chosen is used", w.out_box.currentText() == "Headphones" and (2, True) in opened and w.cw.op.sidetone.device == 2)
say("the radio is heard, on both channels", until(lambda: loud(b"".join(played.get(2, [])[-20:])) > 6000) and played[2][-1][0:2] == played[2][-1][2:4], str(loud(b"".join(played[2][-20:]))))
say("the Audio tab says so, and the meter moves", until(lambda: "Receiving" in w.audio_note.text() and w.meters["rx"].value() > 100, 3), w.audio_note.text())
w.vol.setValue(0); pump(0.3); say("volume 0 is silence", loud(b"".join(played[2][-5:])) == 0); w.vol.setValue(100)

print("--- 2. tuning and the controls")
d = w.vfo["A"]; w.activateWindow(); d.select(6); n = sim.fa_sets
for _ in range(12): d.bump(1)
say("twelve quick steps of 100 Hz arrive as one or two commands", until(lambda: sim.freq == 14075200) and sim.fa_sets - n <= 2, str(sim.fa_sets - n))
w.entry["A"].setText("14.030"); QTest.keyClick(w.entry["A"], Qt.Key.Key_Return); say("a typed frequency", until(lambda: sim.freq == 14030000) and w.entry["A"].text() == "")
w.entry["B"].setText("7.1"); QTest.keyClick(w.entry["B"], Qt.Key.Key_Return); say("and on VFO B", until(lambda: sim.freq_b == 7100000))
w._vfo_command("AB;"); say("A to B", until(lambda: w.vfo["B"].hz == 14030000))
w.band.setCurrentText("40m"); w._on_band(); say("a band goes to where it was last used", until(lambda: sim.freq == 7030000 and sim.mode == "3" and sim.band == 3) and until(lambda: w.mode.currentText() == "CW-U"))
say("the CW widths are offered", until(lambda: w.bw.findData(250) >= 0)); w.bw.setCurrentIndex(w.bw.findData(250)); w._on_bw(); say("and set", until(lambda: sim.narrow == 1 and sim.bw_idx == 5))
pump(1.8); say("and shown", w.bw.currentText() == "250 Hz")
say("the receive filter follows the mode", w.filter_shown == "CW" and w.audio.rx_filter.band == (400, 800), w.filter_box.title())
w.f_low.setValue(700); say("and can be changed", w.audio.rx_filter.band == (700, 800)); pump(0.3)
say("a 600 Hz tone is now filtered out", until(lambda: loud(b"".join(played[2][-10:])) < 800, 3), str(loud(b"".join(played[2][-10:])))); w.f_on.click()
w.split.click(); say("split", until(lambda: sim.tx_vfo == 1)); w.split.click(); until(lambda: sim.tx_vfo == 0)
w._on_power(30); say("power", until(lambda: sim.power == 30) and until(lambda: w.power.value() == 30, 3))
say("the radio's functions are read", until(lambda: w.nb.isEnabled() and w.rf.value() == 255)); w.nb.click(); w.preamp.setCurrentIndex(1); w.preamp.activated.emit(1); say("and set", until(lambda: sim.fn["NB0"] == 1 and sim.fn["PA0"] == 1))

print("--- 3. transmitting")
far = lambda: loud(b"".join(played.get(6, [])[-10:]))
sim.mode = "2"; until(lambda: snap()["mode"] == "USB"); say("the microphone is silent before PTT", far() == 0)
QTest.keyClick(w, Qt.Key.Key_Space); say("the space bar: PTT on, and the microphone goes out", until(lambda: sim.tx == 1) and until(lambda: far() > 5000), str(far()))
say("the meters show it", until(lambda: "TRANSMITTING" == w.state.text() and "W" in w.meters["po"].format(), 3), w.meters["po"].format())
say("no tuning or CW meanwhile", not w.tune("A", 7040000) and "PTT" in (w.cw.op.why_not() or ""))
w.ptt.click(); say("PTT off, and silence", until(lambda: sim.tx == 0) and until(lambda: far() == 0))
w.cfg["ptt_timeout"] = 5; w.ptt.click(); until(lambda: sim.tx == 1); pump(0.3); say("on again at once: it stays on", sim.tx == 1); w.ptt_until = time.monotonic() + 0.3; say("PTT lets go by itself", until(lambda: sim.tx == 0, 3) and not w.ptt.isChecked())
until(lambda: not snap()["ptt"]); w.entry["A"].setFocus(); QTest.keyClick(w.entry["A"], Qt.Key.Key_Space); pump(0.3); say("a space typed in a field does not transmit", sim.tx == 0 and w.entry["A"].text() == " "); w.entry["A"].clear()
w.tune_btn.click(); say("the tuner tunes, and nothing can key meanwhile", until(lambda: snap()["tuning"]) and w.busy is not None); say("and it is seen to finish", until(lambda: not w.tune_until and not snap()["ptt"], 7) and w.busy is None)
until(lambda: w.atu.isEnabled()); w.atu.click(); say("ATU in line", until(lambda: sim.tuner == 1) and until(lambda: "in line" in w.atu.text(), 3))

print("--- 4. devices that are not there, and closing")
w.audio.choose("mic", ["Gone", "Core Audio"]); w._restart_audio(); say("no microphone: it listens only", w.audio.running and not w.audio.has_mic)
w.audio.choose("speakers", ["Gone", "Core Audio"]); w._restart_audio(); pump(0.2); say("no output: it says so", not w.audio.running and "Gone" in w.audio_note.text(), w.audio_note.text())
w._fill_devices(); say("and the list shows it", "not plugged in" in w.out_box.currentText())
w.out_box.setCurrentIndex(0); w._on_device(); w.start_audio(); w._on_rescan(); say("Rescan brings the sound back", w.audio.running)
w.toggle_connect(); pump(0.2); say("Disconnect ends both", not w.audio.running and w.radio.thread is None and w.connect_btn.text() == "Connect")
w.toggle_connect(); until(lambda: w.radio.connected); w.ptt.click(); until(lambda: sim.tx == 1); w.close()
say("closing while transmitting lets PTT go", until(lambda: sim.tx == 0, 2))
kept = json.load(open(os.path.join(HOME, ".ft991a-companion.json")))
say("the settings are kept, and the old panel's file is not touched", kept["rx_filters"]["CW"]["low"] == 700 and kept["band_memory"]["40m"] == [7030000, "USB"] and open(old_file).read() == before)
bridge.stop(); srv.close()
print("ALL OK" if not bad else f"{bad} WRONG"); sys.stdout.flush(); os._exit(1 if bad else 0)
