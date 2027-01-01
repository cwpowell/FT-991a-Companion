#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The panel's side of the TCI server: TciHost, the audio Node hooks and the S-meter conversion,
with stand-ins for the window. (tests/test-ft991tci.py tests the server itself.)

    python3 tests/test-tci-panel.py        ("WRONG" marks a failure)
"""
import importlib.util, os, queue, sys, types
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
ok = lambda c: "OK" if c else "WRONG"
try:
    import tkinter
except ImportError:
    for n in ("tkinter", "tkinter.messagebox", "tkinter.simpledialog", "tkinter.ttk"):
        sys.modules[n] = mock.MagicMock()
spec = importlib.util.spec_from_file_location("ft991a_panel", os.path.join(ROOT, "ft991a-panel.py"))
fp = importlib.util.module_from_spec(spec); sys.modules["ft991a_panel"] = fp; spec.loader.exec_module(fp)
import ft991tci                                      # must be importable next to the panel

class Radio:
    units = "raw"
    def __init__(self, **kw): self.s = dict(ptt=False, tuning=False, s_raw=0, s_db=None); self.s.update(kw)
    def snapshot(self): return dict(self.s)

def node(rx_only=False):
    n = fp.Node.__new__(fp.Node)                      # no sound devices: only the queues and flags
    n.txq = queue.SimpleQueue(); n.ext_tx = False; n.raw_tap = None
    n.args = types.SimpleNamespace(rate=48000, rx_only=rx_only); n.bs = 480
    return n

def panel(radio=None, n=None):
    p = types.SimpleNamespace(audio_node=n, radio=radio or Radio(), ptt_down=False, tune_deadline=0.0,
                              nr_cal=types.SimpleNamespace(active=False), cw_window=None,
                              tci_meter=(12.5, 1.4), s9_raw=100, s_meter_dbm=None)
    p.s_meter_dbm = lambda: fp.Panel.s_meter_dbm(p)
    return p

# 1. no audio running: refuses with a reason
h = fp.TciHost(panel()); print("no audio -> reason given:       ", ok("not running" in h.tx_begin()))
# 2. no microphone: a program can transmit all the same
h = fp.TciHost(panel(n=node(rx_only=True))); print("no microphone: begins anyway:   ", ok(h.tx_begin() == ""))
# 3. normal: takes over, flushes, pushes, releases
n = node(); n.txq.put(b"stale"); h = fp.TciHost(panel(n=n))
r = h.tx_begin(); print("begin ok, queue flushed, owned: ", ok(r == "" and n.ext_tx and h.tx_backlog() == 0))
h.tx_push(b"abc"); print("push queues a frame:            ", ok(h.tx_backlog() == 1))
h.tx_end(); print("end releases and flushes:       ", ok(not n.ext_tx and h.tx_backlog() == 0))
h.tx_push(b"late"); print("push after end is dropped:     ", ok(h.tx_backlog() == 0))
# 4. the microphone path is ignored while TCI owns the audio
n = node(); n.ext_tx = True
n.in_cb(b"\0" * 960, 480, None, None); n.send_mic(b"\0" * 960)
print("microphone ignored during TCI:  ", ok(n.txq.qsize() == 0))
# 5. rate and frame follow the node
h = fp.TciHost(panel(n=node())); print("rate/frame from the node:       ", ok((h.rate, h.frame) == (48000, 480)))
# 6. meters
print("meters pass through:            ", ok(h.meters() == (12.5, 1.4)))
# 7. operator keying
p = panel(n=node()); h = fp.TciHost(p)
print("idle: operator not keying:      ", ok(not h.operator_keying()))
p.ptt_down = True; print("PTT: operator keying:           ", ok(h.operator_keying())); p.ptt_down = False
p.radio.s["tuning"] = True; print("tune: operator keying:          ", ok(h.operator_keying())); p.radio.s["tuning"] = False
p.nr_cal.active = True; print("calibration: operator keying:   ", ok(h.operator_keying())); p.nr_cal.active = False
# 8. S meter in dBm
p = panel(); p.radio.s["s_raw"] = 100
print("raw S9 = -73 dBm:               ", ok(abs(h.s_dbm() - 0) >= 0 and abs(fp.Panel.s_meter_dbm(p) + 73) < 0.01))
p.radio.s["s_raw"] = 0; print("raw 0 = about -127 dBm:         ", ok(abs(fp.Panel.s_meter_dbm(p) + 127) < 0.01))
p.radio.s["s_raw"] = 255; print("raw max = S9+60 = -13 dBm:      ", ok(abs(fp.Panel.s_meter_dbm(p) + 13) < 0.01))
p.radio.units = "hamlib"; p.radio.s["s_db"] = 20; print("hamlib +20 dB = -53 dBm:        ", ok(fp.Panel.s_meter_dbm(p) == -53))
p.radio.s["s_db"] = None; print("hamlib unknown = -127:          ", ok(fp.Panel.s_meter_dbm(p) == -127))
# 9. RadioRef follows a replaced radio
pp = types.SimpleNamespace(radio=Radio(freq=1)); ref = fp.RadioRef(pp); pp.radio = Radio(freq=2)
print("RadioRef follows the new radio: ", ok(ref.snapshot()["freq"] == 2))
# 10. the raw tap sees a missing frame too
n = node(); got = []; n.raw_tap = got.append
n.jb = types.SimpleNamespace(pop=lambda: None); n.tap = None; n.nr = None; n.out_gain = 1.0
try: n.out_cb(bytearray(960), 480, None, None)
except Exception: pass
print("raw tap called for a gap:       ", ok(got == [None]))
# 11. bandwidth: read, and set to the nearest width of this mode with as few changes as it takes
class BwRadio(Radio):
    can_bw = connected = True
    def set_bandwidth(self, *a): self.done = a
r = BwRadio(mode="PKTUSB", data_mode="1", bw_idx=21, narrow=False)
p = panel(radio=r); p.logq = queue.SimpleQueue(); h = fp.TciHost(p)
print("bandwidth read:                 ", ok(h.bandwidth() == 3200))
print("bandwidth set to the nearest:   ", ok(h.set_bandwidth(2810) == 2800 and r.done == (False, 18, False)))
print("a narrow one turns NARROW on:   ", ok(h.set_bandwidth(1500) == 1500 and r.done == (True, 7, True)))
r.s["mode"] = "FM"; print("no bandwidth in FM:             ", ok(h.bandwidth() is None and h.set_bandwidth(2800) is None))
r.s.update(mode="PKTUSB", bw_idx=None); print("not known yet:                  ", ok(h.bandwidth() is None))
