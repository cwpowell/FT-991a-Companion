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
import numpy as np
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
                if NOISE[0]: self.cb(np.clip(np.random.normal(0, NOISE[0], self.n), -32768, 32767).astype(np.int16).tobytes(), self.n, None, None)
                else: self.cb(array.array("h", [int(TONE[self.device] * math.sin(2 * math.pi * 600 * (k + i) / self.rate)) for i in range(self.n)]).tobytes(), self.n, None, None); k += self.n
            t += self.n / self.rate; time.sleep(max(0, t - time.perf_counter()))
    def stop(self): self.go = False
    def close(self): closed.append(self.device)
NOISE = [0]                                                    # not 0: what is recorded is noise, this strong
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

print("--- 4. RIT and XIT, and the knobs (with a stand-in for hidapi)")
import ft991knobs as K
class Hid:
    there, busy, queue, opened = set(), set(), {0x0B33: [], 0x077D: []}, []
    def enumerate(self, vendor, _p): return [dict(product_id={0x0B33: 0x20, 0x077D: 0x410}[vendor], path=vendor)] if vendor in self.there else []
    def device(self):
        hid = self
        class D:
            def open_path(self, path):
                if path in hid.busy: raise OSError("busy")
                self.v = path; hid.opened.append(path)
            def read(self, _n, timeout_ms=0):
                end = time.time() + timeout_ms / 1000
                while time.time() < end:
                    if self.v not in hid.there: raise OSError("gone")
                    if hid.queue[self.v]: return hid.queue[self.v].pop(0)
                    time.sleep(0.002)
                return []
            def close(self): pass
        return D()
hw = K.hid = Hid(); K.KnobReader.LOOK_EVERY = 0.1; K.sys = types.SimpleNamespace(platform="darwin"); SX, PM = 0x0B33, 0x077D
sx = lambda ring=0, jog=0, buttons=0: hw.queue[SX].append([ring & 255, jog & 255, 0, (buttons & 15) << 4, buttons >> 4])
sim.mode, sim.freq, sim.clar = "3", 14030000, 0; until(lambda: w.vfo["A"].hz == 14030000 and w.mode.currentText() == "CW-U", 4); pump(1.2)
w._shift(10); w._shift(10); say("RIT + twice: 20 Hz, and RIT comes on", until(lambda: sim.clar == 20 and sim.rit == 1) and w.clar.text() == "+20 Hz")
w._shift(-50); say("and back below 0", until(lambda: sim.clar == -30)); w._shift(None); say("Clr", until(lambda: sim.clar == 0) and w.clar.text() == "0 Hz")
sim.clar, sim.rit = 120, 0; say("a change at the radio is shown", until(lambda: w.clar.text() == "+120 Hz" and not w.rit.isChecked(), 4)); w._shift(None); pump(1.8)
w.sx_on.setChecked(True); say("the ShuttleXpress is not there yet", until(lambda: "not plugged in" in w.sx_note.text()))
hw.busy.add(SX); hw.there.add(SX); say("another program has it: it says so", until(lambda: "another program" in w.sx_note.text())); hw.busy.clear(); say("plugged in", until(lambda: "connected" in w.sx_note.text()))
n = sim.cmd_count; sx(jog=250); [sx(jog=250 + i) for i in range(1, 13)]
say("twelve clicks of 10 Hz, over the wheel's wrap", until(lambda: sim.freq == 14030120)); pump(0.3); say("and back", (sx(jog=6), sx(jog=250)) and until(lambda: sim.freq == 14030000))
w.knob_step.setCurrentIndex(w.knob_step.findData(100)); w._on_knob_settings(); f0 = sim.freq; n = sim.cmd_count; t0 = time.time(); sx(ring=5, jog=250); pump(1.5); line = w.radio.userq.qsize(); rate = (sim.cmd_count - n) / 1.5; sx(ring=0, jog=250); pump(0.15); f1 = sim.freq; pump(0.8)
say("the ring sweeps, 5 x 100 Hz ten times a second", 6000 <= f1 - f0 <= 9000, f"{f1 - f0} Hz in 1.5 s, {rate:.0f} commands a second"); say("it stops when it is let go, and nothing is left waiting", sim.freq - f1 <= 500 and line <= 6)
say("the display agrees with the radio", until(lambda: w.vfo["A"].hz == sim.freq, 4))
sx(buttons=0b00100, jog=250); sx(jog=250); sx(jog=253); wpm = w.cw.op.wpm; say("button 3: CW speed", until(lambda: w.cw.op.wpm == wpm + 3) and "▸" in w.sx_name[2].text() and w.cw.wpm.currentText() == str(wpm + 3))
sx(buttons=0b01000, jog=253); sx(jog=253); sx(jog=255); say("button 4: RIT", until(lambda: sim.clar == 200 and sim.rit == 1)); w._shift(None); pump(0.3)
sx(buttons=0b10000, jog=255); sx(jog=255); until(lambda: w.bw.isEnabled()); i = w.bw.currentIndex(); sx(jog=1); say("button 5: bandwidth", until(lambda: M.bw_hz("CW", bool(sim.narrow), sim.bw_idx) == w.bw.itemData(i + 2)), w.bw.currentText())
sx(buttons=1, jog=1); sx(jog=1); pump(0.3); f0 = sim.freq; sx(ring=3, jog=1); pump(0.4); hw.there.discard(SX); pump(0.5); f1 = sim.freq; pump(0.6); say("unplugged while the ring is held: tuning stops", f1 > f0 and sim.freq == f1 and "not plugged in" in w.sx_note.text())
w.sx_on.setChecked(False); hw.there.add(SX); n = len(hw.opened); w.sx_on.setChecked(True); w.sx_on.setChecked(False); w.sx_on.setChecked(True); until(lambda: "connected" in w.sx_note.text()); pump(0.5); f0 = sim.freq; sx(jog=1); sx(jog=2); pump(0.5); say("off and on quickly: one click is still one click", sim.freq == f0 + 100)
hw.there.add(PM); w.pm_on.setChecked(True); until(lambda: "connected" in w.pm_note.text()); f0 = sim.freq; hw.queue[PM] += [[0, 2], [0, 255]]; say("the PowerMate tunes", until(lambda: sim.freq == f0 + 100) and not pump(0.3) and sim.freq == f0 + 100)
hw.queue[PM] += [[1, 0], [1, 1], [1, 1], [0, 0]]; say("press and turn: 1 Hz steps, and the function stays", until(lambda: sim.freq == f0 + 102) and w.pm_func.currentData() == "vfoa")
hw.queue[PM] += [[1, 0], [0, 0]]; say("a tap: the next function", until(lambda: w.pm_func.currentData() == "rit")); w.pm_func.setCurrentIndex(0)
w.ptt.click(); until(lambda: sim.tx == 1); f0 = sim.freq; hw.queue[PM] += [[0, 5]]; pump(0.4); say("it does not tune while transmitting", sim.freq == f0 and w.vfo["A"].hz == f0); w.ptt.click(); until(lambda: not snap()["ptt"])

print("--- 5. SSNR")
NOISE[0] = 1500; pump(1.0); f0 = sim.freq; w.f_on.isChecked() and w.f_on.click()
rms = lambda: float(np.sqrt(np.mean(np.frombuffer(b"".join(played[2][-60:]), dtype=np.int16).astype(float) ** 2)))
w.nr_cal_btn.click(); say("Calibrate goes to another frequency, and the speakers are silent", until(lambda: abs(sim.freq - f0) > 3000) and not pump(0.9) and rms() < 1, w.nr_note.text())
say("meanwhile nothing can transmit or tune", w.cw.op.why_not() is not None and not w.tune("A", 7030000) and (w.ptt.click(), pump(0.2), sim.tx == 0)[2] and not w.ptt.isChecked())
say("it comes back, and SSNR is on", until(lambda: not w.nr_cal.active, 15) and sim.freq == f0 and w.ssnr.isChecked() and w.audio.ssnr.calibrated, w.nr_note.text())
pump(1.5); on = rms(); w.ssnr.click(); pump(1.2); off = rms(); say("it takes the noise down", on < off / 2.5, f"{20 * math.log10(off / on):.0f} dB"); w.ssnr.click()
w.vol.setValue(200); pump(1.5); loud_on = rms(); w.vol.setValue(100); say("and still does when the volume is turned up afterwards", loud_on < off, f"{loud_on:.0f} against {off:.0f}")
w._restart_audio(); pump(0.5); say("what it learned is kept when the audio restarts", w.audio.nr.calibrated and w.audio.nr.enabled)
w.nr_cal_btn.click(); until(lambda: abs(sim.freq - f0) > 3000); w.nr_cal_btn.click(); say("Cancel puts the radio back", until(lambda: not w.nr_cal.active and sim.freq == f0))
w.nr_cal_btn.click(); until(lambda: abs(sim.freq - f0) > 3000); w._on_audio_button(); say("so does stopping the audio", until(lambda: not w.nr_cal.active and sim.freq == f0)); w._on_audio_button()
NOISE[0] = 0

print("--- 6. devices that are not there, and closing")
w.audio.choose("mic", ["Gone", "Core Audio"]); w._restart_audio(); say("no microphone: it listens only", w.audio.running and not w.audio.has_mic)
w.audio.choose("speakers", ["Gone", "Core Audio"]); w._restart_audio(); pump(0.2); say("no output: it says so", not w.audio.running and "Gone" in w.audio_note.text(), w.audio_note.text())
w._fill_devices(); say("and the list shows it", "not plugged in" in w.out_box.currentText())
w.out_box.setCurrentIndex(0); w._on_device(); w.start_audio(); w._on_rescan(); say("Rescan brings the sound back", w.audio.running)
w.toggle_connect(); pump(0.2); say("Disconnect ends both", not w.audio.running and w.radio.thread is None and w.connect_btn.text() == "Connect")
w.toggle_connect(); until(lambda: w.radio.connected and w.nr_cal_btn.isEnabled() and w.state.text() == "Receiving"); f0 = sim.freq; w.nr_cal_btn.click(); until(lambda: abs(sim.freq - f0) > 3000); w.toggle_connect(); pump(0.3); say("disconnecting during a calibration puts the radio back", sim.freq == f0, str(sim.freq - f0))
w.toggle_connect(); until(lambda: w.radio.connected); w.ptt.click(); until(lambda: sim.tx == 1); w.close()
say("closing while transmitting lets PTT go", until(lambda: sim.tx == 0, 2))
kept = json.load(open(os.path.join(HOME, ".ft991a-companion.json")))
say("the settings are kept, and the old panel's file is not touched", kept["rx_filters"]["CW"]["low"] == 700 and kept["band_memory"]["40m"] == [7030000, "USB"] and kept["sx_enable"] is True and kept["nr_on"] is True and open(old_file).read() == before)
bridge.stop(); srv.close()
print("ALL OK" if not bad else f"{bad} WRONG"); sys.stdout.flush(); os._exit(1 if bad else 0)
