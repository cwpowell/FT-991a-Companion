#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The window's size, Spot, the RF gain and the tuner on the Radio tab, and the Function and Menu tabs, with a simulated radio.

    python3 tests/test-qt-tabs.py        ("WRONG" marks a failure; a display or QT_QPA_PLATFORM=offscreen)
"""
import json, os, sys, tempfile, time, types
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.dirname(HERE)]
HOME = tempfile.mkdtemp(); os.environ["HOME"] = os.environ["USERPROFILE"] = HOME
import engine
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication
bad = []
def say(what, good, more=""):
    print(f"   {what}:", "OK" if good else f"WRONG {more}"); good or bad.append(what)
fake = engine.load("fake_ft991a", "fake-ft991a.py"); sim = fake.Sim(); srv = fake.serve(sim, 0)
def raw(item):
    return {"opt": lambda: list(item["opts"])[0], "num": lambda: str(item["lo"]).zfill(item["digits"]),
            "sgn": lambda: "+" + "0" * (item["digits"] - 1), "ro": lambda: "12345"}[item["kind"]]()
for num, item in engine.MENU.items(): sim.menu_raw.setdefault(num, raw(item))
import ft991main as M
open(M.SETTINGS_FILE, "w").write(json.dumps(dict(host="127.0.0.1", port_cat=str(srv.getsockname()[1]), backend="cat", auto_connect=True, cw_open=False)))
app = QApplication([])
def pump(t):
    end = time.time() + t
    while time.time() < end: app.processEvents(); time.sleep(0.01)
def until(f, t=6.0):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        if f(): return True
        time.sleep(0.01)
    return False
args = types.SimpleNamespace(host=None, port=None, backend=None)
asked = []; answer = [True]
M.MainWindow.ask = lambda self, title, text: (asked.append(title), answer[0])[1]
w = M.MainWindow("t", args); w.show(); w.start_audio = lambda: None
until(lambda: w.radio.connected and w.radio.snapshot()["mode"])
logged = lambda text: text in w.log_box.toPlainText()

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
def press(button, seconds):                                  # as a hand does it, while the panel refreshes itself
    QTest.mousePress(button, Qt.MouseButton.LeftButton); pump(seconds); QTest.mouseRelease(button, Qt.MouseButton.LeftButton); pump(0.25)
print("--- 1. the window fits the screen")
bar = w.radio_tab.verticalScrollBar(); say("the Radio tab is whole", bar.maximum() == 0 and w.height() < 660, f"{w.height()} {bar.maximum()}")
class Low:                                                   # a low screen, with a Dock
    def availableGeometry(self): return QRect(0, 25, 1280, 500)
w.screen = Low; w.move(100, 300); w.fit_to_screen(); pump(0.2); g = w.frameGeometry()
say("on a low one it ends above the Dock", g.top() >= 25 and g.bottom() < 525, str(g)); say("and the tab scrolls to its end", bar.maximum() > 0)
say("nothing is cut off at the side", w.radio_tab.widget().width() >= w.radio_tab.widget().minimumSizeHint().width())
del w.screen; say("a long message does not make it grow", (lambda h: (w.log("long " * 100), pump(0.3), w.height() == h)[2])(w.height()) and w.status.toolTip().startswith("long"))

print("--- 2. the Radio tab")
say("RF is in percent", until(lambda: w.rf_lbl.text() == "100%"), w.rf_lbl.text()); w.rf.setValue(128); say("half is 50%", w.rf_lbl.text() == "50%"); w.functions._write_number("rfg", 128); say("and reaches the radio on its own scale", until(lambda: sim.fn["RG0"] == 128), str(sim.fn.get("RG0")))
shade = lambda b: b.grab().toImage().pixelColor(6, b.height() // 2)
w.radio.set_tuner(True); say("the ATU in line is green", until(lambda: w.atu.isChecked()) and (lambda c: c.green() > c.red() + 20)(shade(w.atu)))
w.radio.set_tuner(False); say("bypassed it is yellow", until(lambda: not w.atu.isChecked() and w.atu.isEnabled()) and (lambda c: c.red() > 200 and c.green() > 150 and c.blue() < 120)(shade(w.atu)))
op = w.cw.op; op._start_tone = lambda again=False: True
w.spot.click(); pump(0.3); say("Spot, and the CW window's shows it", op.spot and w.spot.isChecked() and w.cw.spot_btn.isChecked()); w.cw.spot_btn.click(); pump(0.3); say("either one stops it", not op.spot and not w.spot.isChecked())
op._start_tone = lambda again=False: False; w.spot.click(); pump(0.3); say("no sound output: it says so, and is not on", not w.spot.isChecked() and logged("Not done"))

import numpy as np
n = object.__new__(engine.Node); n.__dict__.update(raw_tap=None, nr=None, rxf=None, out_gain=1.0, out_ch=2, out_peak=0, in_peak=0, txq=[], tap=None, dump_p=None, silence=bytes(960), silence_out=bytes(1920)); heard = []; n.tap = heard.append
frames = [np.full(480, 1000, np.int16).tobytes(), None]; n.muted = False; n.jb = types.SimpleNamespace(pop=lambda: frames[0]); n.mix = lambda f: w.audio.mix(f, 48000)
def play():
    out = bytearray(1920); n.out_cb(out, 480, None, None); return np.frombuffer(bytes(out), np.int16)[::2].astype(float)
w.audio.report = lambda: (0, ""); w.audio.levels = lambda: (0.0, 0.0); w.audio.node = n; w.audio.stop, real_stop = (lambda *a, **k: None), w.audio.stop; opened = []; op._start_tone = lambda again=False: opened.append(1) or True
say("without Spot the sound is as it came", set(play()) == {1000.0}); w.spot.click(); pump(0.3); y = np.concatenate([play() for _ in range(100)]); y = y[4800:] - 1000
hz = np.abs(np.fft.rfft(y * np.hanning(len(y)))).argmax() * 48000 / len(y); say("Spot is mixed into the radio's sound, and opens no stream", w.spot.isChecked() and not opened and abs(hz - op.pitch) < 5, f"{hz} {op.pitch} {opened}")
say("it has no steps in it", np.abs(np.diff(y)).max() < 1.1 * np.abs(y).max() * 2 * np.pi * op.pitch / 48000 + 2); say("the meters and taps do not get it", set(np.frombuffer(heard[-1], np.int16)) == {1000}); frames[0] = None; say("it goes on when the radio's sound has gaps", np.abs(play()).max() > 100)
w.spot.click(); pump(0.2); play(); play(); say("off again, it is as it came", set(play()) == {0.0})
op.why_not = lambda: None; op.link.message = lambda *a: None; op.wpm = 20; say("a macro is sent", op.send_text("EA E")[0]); y = np.abs(np.concatenate([play() for _ in range(130)])); on = np.convolve(y, np.ones(96) / 96, "same") > y.max() * 0.3; e = np.flatnonzero(np.diff(on.astype(int))) / 48000
want = np.array([t for t, _d in engine.cw_morse_events("EA E", 20)[0]]) + 0.0025; say("heard in the radio's sound too, to the millisecond, with no stream", len(e) == len(want) and np.abs(e - want).max() < 0.0015 and not opened, f"{e} {want} {opened}")
op.send_text("TTTTT"); [play() for _ in range(5)]; op.stop(); play(); say("Stop ends it", set(play()) == {0.0}); w.spot.click(); pump(0.2)
n.raw_tap = (tci := []).append; frames[0] = np.full(480, 1000, np.int16).tobytes(); w.spot.click(); pump(0.2); play(); play(); n.out_peak = 0; press(w.mute, 0.25)
say("Mute: the radio is not heard", set(play()) == {0.0} and w.mute.isChecked() and w.mute.text() == "Muted"); say("TCI programs and the meter still get it", tci[-1] == frames[0] and n.out_peak == 1000)
w.spot.click(); pump(0.2); play(); say("Spot is heard", np.abs(play()).max() > 100); say("and it is kept", json.load(open(M.SETTINGS_FILE)).get("audio_muted") is True and M.AudioLink(dict(audio_muted=True), print).muted)
w.spot.click(); pump(0.2); play(); play(); press(w.mute, 0.25); say("off: heard again", set(play()) == {1000.0} and w.mute.text() == "Mute"); w.spot.click(); pump(0.2)
w.audio.node = None; pump(0.3); say("the sound stops: Spot plays by itself", opened and w.spot.isChecked()); w.spot.click(); pump(0.3); w.audio.stop = real_stop

w.cw.hide(); pump(0.2); seen = []
for seconds in (0.25, 0.25, 0.05, 0.4): press(w.cw_btn, seconds); seen.append((w.cw.isVisible(), w.cw_btn.isChecked()))
say("the CW button opens and closes its window, with slow clicks too", seen == [(True, True), (False, False)] * 2, str(seen))
w.cw.show(); w.cw.showMinimized(); pump(0.2); press(w.cw_btn, 0.2); say("and brings it back when it is minimized", w.cw.isVisible() and not w.cw.isMinimized())
on = []
for b in (w.spot, w.split, w.atu): b.clicked.connect(lambda *_: on.append(1)); press(b, 0.3); press(b, 0.3)
say("the other buttons that follow the radio take slow clicks", len(on) == 6, str(len(on))); op.set_spot(False)

print("--- 3. the Function tab")
F = w.functions_tab; w.tabs.setCurrentIndex(w.tabs.indexOf(F.parent().parent())); c = F.controls
say("the page is read", until(lambda: c["sql"].isEnabled())); F.pages.setCurrentIndex(2); say("another page at once", until(lambda: c["mic"].isEnabled(), 2))
c["prc"].click(); say("a switch", until(lambda: sim.fn["PR0"] == 2), str(sim.fn.get("PR0"))); sim.fn["MG"] = 77; say("a change at the radio shows", until(lambda: c["mic"].value() == 77))
answer[0] = False; c["vox"].click(); pump(0.5); say("VOX asks first", asked == ["VOX"] and sim.fn["VX"] == 0 and until(lambda: not c["vox"].isChecked())); answer[0] = True; c["vox"].click(); say("and then does it", until(lambda: sim.fn["VX"] == 1)); c["vox"].click(); say("off without a question", until(lambda: sim.fn["VX"] == 0) and len(asked) == 2)

print("--- 4. the Menu tab")
m = w.menu_tab; w.tabs.setCurrentWidget(m); m.section.setCurrentIndex(2); rows = m.rows
def pick(num, i): rows[num][1].setCurrentIndex(i); rows[num][1].activated.emit(i)
say("a section is read when it is shown", until(lambda: "11 of 11" in m.note.text()), m.note.text())
pick("012", 3); say("a list", until(lambda: sim.menu_raw["012"] == "3")); rows["014"][1].setValue(5); m._number("014", 30); say("a slider, as wide as the radio's own", until(lambda: sim.menu_raw["014"] == "30")); rows["017"][1].setText("42"); m._typed("017"); say("a number typed", until(lambda: sim.menu_raw["017"] == "0042"), sim.menu_raw["017"])
rows["017"][1].setText("77777"); m._typed("017"); say("not one that is too high", until(lambda: logged("must be from 0 to 9999")) and sim.menu_raw["017"] == "0042")
sim.menu_reject.add("013"); pick("013", 1); say("what the radio refuses goes back", until(lambda: logged("did not take")) and until(lambda: rows["013"][1].currentIndex() == 0)); sim.menu_reject.clear()
m.section.setCurrentIndex(4); until(lambda: "8 of 8" in m.note.text()); del asked[:]; answer[0] = False; pick("031", 0 if sim.menu_raw["031"] != "0" else 1); pump(0.4); say("CAT RATE asks first", len(asked) == 1 and sim.menu_raw["031"] == "0")
m.section.setCurrentIndex(5); say("a signed one", until(lambda: "7 of 7" in m.note.text()) and (m._number("035", -5), until(lambda: sim.menu_raw["035"] == "-05"))[1], sim.menu_raw["035"])
sim.tx = 1; until(lambda: w.radio.snapshot()["ptt"]); n = sim.menu_raw["037"]; rows["037"][1].click(); pump(0.4); say("nothing is written while it transmits", sim.menu_raw["037"] == n and logged("is transmitting")); say("SSNR learns nothing meanwhile", w.nr_tx_until > time.monotonic() + 1); sim.tx = 0
for i in range(len(engine.MENU_GROUPS)): m.section.setCurrentIndex(i); pump(0.05)
m.read_all(); say("all 153", until(lambda: len(w.radio.menu_snapshot()[0]) == 153, 20), str(len(w.radio.menu_snapshot()[0])))

print("--- 5. it opens as it was left")
w.tabs.setCurrentIndex(0); w.resize(520, 500); pump(0.2); quit_, QApplication.quit = QApplication.quit, lambda *_: None; w.close(); v = M.MainWindow("t", args); v.show(); pump(0.4)
say("its size", (v.width(), v.height()) == (520, 500), str(v.size())); v.close()
print("ALL OK" if not bad else f"WRONG: {bad}"); sys.stdout.flush(); os._exit(bool(bad))
