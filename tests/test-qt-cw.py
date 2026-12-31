#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt CW window (ft991cwwin.py) against the simulated radio and the real keying-daemon.py, which keys nothing here
(--null) and says when the key would go down and up. No radio, sound card, MIDI device or screen is needed.

    python3 tests/test-qt-cw.py          ("WRONG" marks a failure)
"""
import importlib.util, json, os, queue, re, socket, subprocess, sys, tempfile, threading, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["FT991A_FAKE_RTMIDI"] = "1"
os.environ["FT991A_FAKE_PORTS_IN"] = os.environ["FT991A_FAKE_PORTS_OUT"] = '["Fake HaliKey", "Vail Audio Adapter"]'
MIDI_LOG = os.environ["FT991A_FAKE_LOG"] = os.path.join(tempfile.mkdtemp(), "midi.log")
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import ft991cw, ft991cwwin as W
from ft991cat import CatRadio
spec = importlib.util.spec_from_file_location("fake", os.path.join(ROOT, "fake-ft991a.py"))
fake = importlib.util.module_from_spec(spec); spec.loader.exec_module(fake)
bad = 0
def say(what, good, extra=""):
    global bad
    bad += not good
    print(f"   {what}: {extra} {'OK' if good else 'WRONG'}")
app = QApplication([])
ft991cw.MidiSupport.result = (True, "", ["Fake HaliKey", "Vail Audio Adapter"], ["Fake HaliKey", "Vail Audio Adapter"])
ft991cw.MidiSupport.check = classmethod(lambda cls, force=False: cls.result)       # the port list; the helper process is the real one
def until(f, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if f(): return True
        time.sleep(0.005)
    return bool(f())
def pump(seconds): until(lambda: False, seconds)
def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

print("--- 1. macros: what is sent for them")
ex = lambda t, **k: W.cw_expand(t, k.get("my", "NK8O"), k.get("call", "W1AW"), k.get("rst", "599"), k.get("n", 1))
say("calls, a cut report and a cut serial", ex("<CALL> DE <mycall> <RST> <CNTR>")[0] == "W1AW DE NK8O 5NN TTA")
say("serials 9, 10, 109", [W.cw_serial_text(n) for n in (9, 10, 109)] == ["TTN", "AT", "ATN"])
meant = dict(KN="-.--.", AR=".-.-.", BT="-...-", AS=".-...", SK="...-.-", VE="...-.", BK="-...-.-")
heard = {}
for name in W.CW_PROSIGNS:
    ch = ex(f"<{name}>")[0]; heard[name] = ft991cw.CW_MORSE.get(ch) if ft991cw.cwd_clean(ch) == ch else None
say("every prosign is the right Morse, and survives the clean-up", heard == meant)
say("a typed + is AR, as in K3panel", ex("TU +")[0] == "TU *")
say("no call, no my call, an unknown tag: refused", all(r[0] is None and r[1] for r in (ex("<CALL>", call=""), ex("<MYCALL>", my=""), ex("CQ <MYCAL>"))))
say("an old macro is converted", W.cw_convert_old_macro("TU 73 DE [MYCALL] < [call] >") == "TU 73 DE <MYCALL> <SK> <CALL> <BK>")

print("--- 2. the window, the simulated radio and the real daemon")
sim = fake.Sim(); srv = fake.serve(sim, 0); sim.mode = "3"
text_port, key_port = free_port(), free_port()
# the real daemon, except that its null key line also says exactly when each edge happened
WRAP = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('kd', sys.argv[1]); d = importlib.util.module_from_spec(s); "
        "s.loader.exec_module(d); d.NullKeyLine.__init__.__defaults__ = (None, True); sys.exit(d.main(sys.argv[2:]))")
daemon = subprocess.Popen([sys.executable, "-u", "-c", WRAP, os.path.join(ROOT, "keying-daemon.py"), "--null", "--bind", "127.0.0.1",
                           "--port", str(key_port), "--text-port", str(text_port), "--buffer-ms", "40", "--token", "77"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
edges, dlog = [], []
def read_daemon():
    for line in daemon.stdout:
        m = re.match(r"([\d.]+) key (DOWN|up)$", line)
        edges.append((float(m.group(1)), m.group(2) == "DOWN")) if m else dlog.append(line.strip())
threading.Thread(target=read_daemon, daemon=True).start()
class Host:
    def __init__(self, cfg): self.cfg, self.logq, self.saves, self.busy = cfg, queue.Queue(), 0, None; self.radio = CatRadio(self.log)
    def log(self, text): self.logq.put(text)
    def save_cfg(self): self.saves += 1; json.dumps(self.cfg)
    def default_host(self): return "127.0.0.1"
    def busy_reason(self): return self.busy
host = Host(dict(cw_mycall="nk8o", cw_wpm=30, cwd_port=str(text_port), keyd_port=str(key_port), keyd_token=77,
                 cw_macros=["CQ DE [MYCALL] K", "[CALL] TU <", "A", "B", "C"]))
w = W.CwWindow(host); w.show()
seen = []; tell = w._say; w._say = lambda ok, text: (seen.append(text), tell(ok, text))[1]
say("the Tk panel's macros became a profile, on F1 to F5", w.profile == "Imported" and w.cur["macros"][1][1] == "<CALL> TU <SK>" and w.cur["fkeys"]["F5"] == 4 and "Default" in w.profiles)
say("not connected: refused, in the window and not in a dialog", not w.send("TEST") and "not connected" in w.status.text() and app.activeModalWidget() is None)
host.radio.connect("127.0.0.1", srv.getsockname()[1])
say("connected, and in CW", until(lambda: host.radio.snapshot().get("mode") == "CW"))
def sent(value, wait=12):
    """Send it, and read back the Morse that the daemon keyed."""
    del edges[:]
    if not w.send(value): return None
    until(lambda: w.status.text().startswith("Sent, in"), wait); pump(0.05)
    dot = 1.2 / w.op.wpm; out = ""
    for (t0, a), (t1, b) in zip(edges, edges[1:]):
        n = (t1 - t0) / dot
        out += ("." if n < 2 else "-") if a else ("" if n < 2 else " " if n < 5 else " / ")
    return out
code = lambda t: " / ".join(" ".join(ft991cw.CW_MORSE[c] for c in x) for x in t.split())
until(lambda: any("6789" in l or str(text_port) in l for l in dlog), 3)
w.call_entry.setText("w1aw")
say("the daemon keys exactly the macro", sent("<CALL> TU <SK>") == code("W1AW TU <"), w.status.text())
w.select_profile("Default")
w.nr_entry.setText("7"); w.wpm.setCurrentText("40")
say("a speed and a number just typed count at once", sent("<RST> <CNTR>") == code("5NN TT7") and w.op.wpm == 40 and w.serial == 7)
say("INCR and CLRLOG act after sending", sent("TU <INCR> <CLRLOG>") == code("TU") and w.serial == 8 and w.call_entry.text() == "")
sim.mode = "2"; until(lambda: host.radio.snapshot()["mode"] == "USB")
say("not in CW: refused, and the number stays", not w.send("TU <INCR>") and "not in a CW mode" in w.status.text() and w.serial == 8)
sim.mode = "3"; until(lambda: host.radio.snapshot()["mode"] == "CW")
host.busy = "a noise calibration is running"; say("the host says busy: refused", not w.send("E") and host.busy in w.status.text()); host.busy = None

print("--- 3. Stop, function keys, the space bar")
del edges[:]; w.send("PARIS PARIS PARIS PARIS PARIS"); pump(0.6); n = len(edges); w._on_stop(); pump(0.1); m = len(edges); pump(1.0)
say("Stop ends a message at once, with the key up", n > 4 and len(edges) == m and not edges[-1][1])
w.fkey_combos[7].setCurrentText("F3"); w._on_fkey(7); w.fkey_combos[8].setCurrentText("F3"); w._on_fkey(8)
say("a function key sends one macro only", w.cur["fkeys"] == {"F3": 8} and w.buttons[8].text().startswith("F3") and w.fkey_combos[7].currentText() == "—")
w.edit_fields[8][1].setText("EE"); w._on_edit(8)
w.activateWindow(); w.entry.setFocus(); until(lambda: w.isActiveWindow(), 1); del edges[:]
QTest.keyClick(w.entry, Qt.Key.Key_F3); until(lambda: len(edges) >= 4, 3)
say("F3 sends it", [d for _t, d in edges] == [True, False] * 2)
until(lambda: not w.op.link.waiting); pump(1.6); del edges[:]
QTest.mouseClick(w.buttons[8], Qt.MouseButton.LeftButton); until(lambda: len(edges) >= 4, 3); until(lambda: not w.op.link.waiting); pump(0.2); n = len(edges)
QTest.keyClick(w.entry, Qt.Key.Key_Space); pump(0.4)
say("after a click, the space bar types and does not send again", n == 4 and len(edges) == 4 and w.entry.text() == " ")
w.entry.clear()

print("--- 4. the radio's own controls")
w.tabs.setCurrentIndex(2); w.radio_functions.read_at = 0
say("they are read", until(lambda: w.ml.isEnabled() and w.bk_delay.isEnabled() and w.apf_btn.isEnabled()) and w.ml.value() == 50 and w.bk_delay.value() == 300)
w.bk.click(); w.bk_delay.setValue(150); w.apf_btn.click()
say("they are written", until(lambda: sim.fn["BI"] == 1 and sim.fn["SD"] == 150 and sim.fn["CO02"] == 1))
sim.fn["ML1"] = 20; w.radio_functions.read_at = 0
say("a change at the radio is shown", until(lambda: w.ml.value() == 20))
v = w.vol.value(); p = QPointF(w.vol.rect().center())
app.sendEvent(w.vol, QWheelEvent(p, QPointF(w.vol.mapToGlobal(p.toPoint())), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
say("the mouse wheel does not change a setting", w.vol.value() == v)

print("--- 5. the key: the test key, paddles, a Vail adapter")
pump(1.6); say("no device is chosen: no key, and nothing to press first", not w.op.key_on and w.key_lamp.text() == "")
w._on_test_down(); w.op.test_key(False); pump(0.6)
del edges[:]; w._on_test_down(); pump(0.3); w.op.test_key(False); until(lambda: len(edges) >= 2, 2)
say("the test key keys for as long as it is held", len(edges) == 2 and abs(edges[1][0] - edges[0][0] - 0.3) < 0.06)
w.dev.setCurrentText("HaliKey paddles"); w._on_device()
say("choose the HaliKey, and it connects by itself", until(lambda: w.op.key_on) and w.op.midi_port == "Fake HaliKey" and w.op.sender.token == 77 and until(lambda: "●" in w.key_lamp.text(), 1), w.op.key_state)
pump(1.7); del edges[:]; w.wpm.setCurrentText("20"); w._set_wpm()
emit = lambda *m: w.op.source.helper.send({"cmd": "fake_emit", "input": None, "events": [dict(m=list(x)) for x in m]})
emit((0x90, 21, 127)); pump(0.12); emit((0x90, 20, 127)); pump(0.32); emit((0x80, 21, 127), (0x80, 20, 127)); pump(1.5)
marks = [round((b[0] - a[0]) / 0.06) for a, b in zip(edges[::2], edges[1::2])]
say("a squeeze makes dah dit dah ...", len(marks) >= 3 and all(m == (1 if i % 2 else 3) for i, m in enumerate(marks)), str(marks))
w.dev.setCurrentText("Vail adapter"); w._on_device(); until(lambda: w.op.key_on); pump(0.7)
ml = lambda: [tuple(json.loads(x)["m"]) for x in open(MIDI_LOG)]
say("a Vail Audio adapter is opened and set up; it makes the sidetone", w.op.midi_port == "Vail Audio Adapter" and (0xB0, 1, 30) in ml() and not w.op.keyer.local_tone, w.op.key_state)
w.wpm.setCurrentText("24"); w._set_wpm(); pump(0.2); say("a new speed reaches it", ml()[-1] == (0xB0, 1, 25))
w.comp_tone.click(); until(lambda: w.op.key_on); pump(0.3); say("Computer sidetone silences it", ml()[-1] == (0xB0, 64, 0) and w.op.keyer.local_tone)
w.vol.setValue(90); pump(0.1); say("and the Sidetone slider does not bring it back", ml()[-1] == (0xB0, 64, 0))
pump(0.6); del edges[:]; emit((0x90, 0, 64)); pump(0.2); emit((0x80, 0, 64)); until(lambda: len(edges) >= 2, 2)
say("its notes key the radio", [d for _t, d in edges] == [True, False])
both = ft991cw.MidiSupport.result; ft991cw.MidiSupport.result = (True, "", ["Fake HaliKey"], [])
del edges[:]; emit((0x90, 0, 64)); pump(0.2); w.op.sender.last_edge -= 20; w.op._try_at = 0
say("unplugged with the key down: noticed, and the key is let go", until(lambda: not w.op.key_on, 3) and until(lambda: edges and not edges[-1][1], 2) and "not plugged in" in w.op.key_state)
ft991cw.MidiSupport.result = both; W.CwOperator.LOOK_CLOSED = 0.3; w.op._try_at = 0
say("plugged in again: it connects by itself", until(lambda: w.op.key_on, 3), w.op.key_state)
w._on_monitor(); say("the Monitor borrows it", w.op.monitor is not None and not w.op.key_on, w.dev_note.text())
w._on_monitor(); say("and gives it back", until(lambda: w.op.key_on, 3))

print("--- 6. a lost connection, and what is kept")
pump(1.6); del edges[:]; w.send("PARIS PARIS PARIS PARIS"); pump(0.6); host.radio.disconnect(); pump(0.4); gone = not w.op.key_on; n = len(edges); pump(0.8)
say("the connection drops: sending stops", len(edges) == n and not edges[-1][1] and any("lost" in x for x in seen) and gone)
w.profile_combo.setCurrentText("Contest"); w._save_profile(); w.rows_spin.setValue(2)
say("a new profile has its own grid", len(w.buttons) == 8 and len(w.profiles["Default"]["macros"]) == 12)
w.shutdown(); w.close()
again = W.CwWindow(Host(json.loads(json.dumps(host.cfg))))
say("everything comes back", again.profile == "Contest" and again.serial == 8 and again.op.wpm == 24 and again.op.device == "Vail adapter" and again.op.vail_computer_tone and again.profiles == w.profiles)
again.shutdown(); daemon.terminate(); daemon.wait(5); srv.close()
print("ALL OK" if not bad else f"{bad} WRONG")
sys.stdout.flush(); os._exit(1 if bad else 0)
