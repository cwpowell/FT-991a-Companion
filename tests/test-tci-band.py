#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""A program's frequency on another band also changes the radio's band (CatRadio.go_to), against the
simulated radio, whose band, as the real one's, does not follow a frequency by itself.

    python3 tests/test-tci-band.py        ("WRONG" marks a failure)
"""
import importlib.util, os, sys, time
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
ok = lambda c: "OK" if c else "WRONG"
try:
    import tkinter
except ImportError:
    for n in ("tkinter", "tkinter.messagebox", "tkinter.simpledialog", "tkinter.ttk"):
        sys.modules[n] = mock.MagicMock()
def load(name, path):
    s = importlib.util.spec_from_file_location(name, os.path.join(ROOT, path))
    m = importlib.util.module_from_spec(s); sys.modules[name] = m; s.loader.exec_module(m); return m
fp = load("ft991a_panel", "ft991a-panel.py"); fake = load("fake_ft991a", "fake-ft991a.py")

def until(f, t=5.0):
    end = time.time() + t
    while time.time() < end:
        if f(): return True
        time.sleep(0.02)
    return False

sim = fake.Sim(); srv = fake.serve(sim, 0); port = srv.getsockname()[1]
r = fp.CatRadio(lambda m: None); r.connect("127.0.0.1", port)
print("connected:                       ", ok(until(lambda: r.snapshot().get("freq") == 14074000)))
r.go_to(14078000); print("same band, frequency only:       ", ok(until(lambda: sim.freq == 14078000) and sim.band == 5 and not sim.stack))
r.go_to(7078000); print("other band, both change:         ", ok(until(lambda: sim.freq == 7078000 and sim.band == 3)))
print("the panel sees the mode it got:  ", ok(until(lambda: r.snapshot().get("mode") == "LSB", 1.0)))
r.set_split(True); until(lambda: r.snapshot().get("split"))
r.go_to(21078000); print("in split too, and split stays:   ", ok(until(lambda: sim.freq == 21078000 and sim.band == 7 and sim.tx_vfo == 1)))
r.set_split(False); until(lambda: not r.snapshot().get("split"))
r.go_to(9500000); print("outside the bands, no band key:  ", ok(until(lambda: sim.freq == 9500000) and sim.band == 7))
names = [b[0] for b in fp.BANDS]; print("every band has the radio's number:", ok(sorted(fp.CAT_BAND) == sorted(names)))
r.disconnect(); srv.close()
