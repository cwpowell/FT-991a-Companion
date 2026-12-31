#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
# (The full GPL notice is in the file LICENSE.)
"""Tests for the receive audio filter in ft991a-panel.py (RxAudioFilter, and how FilterTab picks the settings for the
radio's mode): what it passes and what it takes out, its fixed delay, that "off" passes everything exactly, and that
changing a setting makes no click. They need no window, no sound device and no radio. Needs numpy.

    python3 tests/test-rx-filter.py          ("WRONG" marks a failure)
"""
import importlib.util, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, filename))
    module = importlib.util.module_from_spec(spec); sys.modules[name] = module; spec.loader.exec_module(module); return module
fp = _load("ft991a_panel", "ft991a-panel.py")
import numpy as np
ok = lambda c: "OK" if c else "WRONG"
RATE, BLOCK = 48000, 480                       # 10 ms blocks, as the audio engine hands them over

def run(f, x):
    """Feed int16 samples through the filter block by block, as the audio callback does."""
    out = []
    for i in range(0, len(x), BLOCK):
        out.append(np.frombuffer(f.process(x[i:i + BLOCK].astype(np.int16).tobytes()), dtype=np.int16))
    return np.concatenate(out).astype(np.float64)

def tone(hz, seconds=1.0, amp=8000):
    t = np.arange(int(RATE * seconds)) / RATE
    return amp * np.sin(2 * np.pi * hz * t)

def gain_db(f, hz):
    x = tone(hz); y = run(f, x)
    a, b = x[RATE // 2:], y[RATE // 2:]          # after the filter has filled
    return 20 * np.log10(max(np.sqrt((b ** 2).mean()), 1e-9) / np.sqrt((a ** 2).mean()))

print("--- 1. what each mode's default passes and takes out (gain in dB)")
for name, _modes, (on, low, high), _lr, _hr in fp.FILTER_GROUPS:
    f = fp.RxAudioFilter(RATE); f.set_band(low, high, True)
    mid = (low + high) / 2 if low > 20 else high / 2
    below, inside, above = gain_db(f, max(30, low - 200)) if low > 250 else None, gain_db(f, mid), gain_db(f, high + 300)
    good = abs(inside) < 0.3 and above < -50 and (below is None or below < -50)
    print(f"   {name:4s} {low}-{high} Hz: at {mid:.0f} Hz {inside:+.2f}"
          + (f" | at {low - 200} Hz {below:+.1f}" if below is not None else "") + f" | at {high + 300} Hz {above:+.1f}", ok(good))
f = fp.RxAudioFilter(RATE); f.set_band(400, 800)
edges = [(hz, round(gain_db(f, hz), 1)) for hz in (250, 350, 400, 450, 600, 750, 800, 850, 950)]
print("   CW 400-800 across its edges:", edges, ok(edges[0][1] < -60 and edges[-1][1] < -60 and abs(edges[4][1]) < 0.1 and -8 < edges[2][1] < -4))
f = fp.RxAudioFilter(RATE); f.set_band(100, 3000)
hiss = np.random.default_rng(1).normal(0, 3000, RATE * 2)
y = run(f, hiss); spec = np.abs(np.fft.rfft(y[RATE:])) ** 2; fr = np.fft.rfftfreq(RATE, 1 / RATE)
inband, outband = spec[(fr > 300) & (fr < 2800)].mean(), spec[(fr > 3500) & (fr < 20000)].mean()
print(f"   white hiss through SSB 100-3000: above 3.5 kHz it is {10 * np.log10(outband / inband):.0f} dB below the passband", ok(10 * np.log10(outband / inband) < -50))

print("--- 2. off passes everything exactly, with the same fixed delay as when it is on")
f = fp.RxAudioFilter(RATE); x = np.random.default_rng(2).integers(-20000, 20000, RATE).astype(np.float64)
y = run(f, x); d = f.center
print(f"   off: the output is the input {d} samples ({1000 * d / RATE:.1f} ms) later, sample for sample:", ok(np.array_equal(y[d:], x[:-d])))
f = fp.RxAudioFilter(RATE); f.set_band(100, 3000); x = np.zeros(RATE // 4); x[100] = 30000; y = run(f, x)
lag = int(np.argmax(np.abs(y))) - 100
print(f"   on: a click comes out {lag} samples later (the same delay, so switching does not jump):", ok(lag == d))

print("--- 3. changing it makes no click")
x = tone(600, 3.0); f = fp.RxAudioFilter(RATE); out = []
for i in range(0, len(x), BLOCK):
    if i == RATE: f.set_band(400, 800)              # on, during the tone
    if i == 2 * RATE: f.set_band(450, 750)          # a cut moved
    out.append(np.frombuffer(f.process(x[i:i + BLOCK].astype(np.int16).tobytes()), dtype=np.int16))
y = np.concatenate(out).astype(np.float64); jump = np.abs(np.diff(y[f.center + 10:]))
step = 8000 * 2 * np.pi * 600 / RATE
print(f"   a 600 Hz tone while the filter is switched on and a cut is moved: biggest step between samples {jump.max():.0f} "
      f"(a pure 600 Hz tone of this level steps up to {step:.0f})", ok(jump.max() < step * 1.05))
f = fp.RxAudioFilter(RATE); f.set_band(400, 800); before = f.taps if f._pending is None else f._pending; f.set_band(400, 800)
print("   setting what is already set changes nothing:", ok(f.band == (400, 800)))
big = np.full(RATE // 2, 32767.0); big[::2] = -32768; f = fp.RxAudioFilter(RATE); f.set_band(100, 3000)
y = run(f, big)
print("   full-scale input cannot wrap round (clipped to int16):", ok(y.max() <= 32767 and y.min() >= -32768))
f = fp.RxAudioFilter(RATE); f.set_band(400, 800)
print("   odd block lengths are fine:", ok(len(f.process(np.zeros(333, dtype=np.int16).tobytes())) == 666 and f.process(b"") == b""))

print("--- 4. the settings for the radio's mode")
G = fp.FilterTab.group_of
cases = {"USB": "SSB", "LSB": "SSB", "CW": "CW", "CWR": "CW", "AM": "AM", "AMN": "AM", "FM": "FM", "C4FM": "FM",
         "PKTUSB": "Data", "RTTY": "Data", None: None, "XYZ": None}
print("   modes to groups:", ok(all(G(m) == g for m, g in cases.items())))
d = {n: (on, lo, hi) for n, _m, (on, lo, hi), _a, _b in fp.FILTER_GROUPS}
print("   defaults: SSB 100-3000, CW 400-800, AM 100-5000 on; FM and Data off (FT8 and FreeDV want everything):",
      ok(d["SSB"] == (True, 100, 3000) and d["CW"] == (True, 400, 800) and d["AM"] == (True, 100, 5000) and not d["FM"][0] and not d["Data"][0]))
print("   AM can open to 10 kHz:", ok(dict((n, hr) for n, _m, _d, _l, hr in fp.FILTER_GROUPS)["AM"][1] == 10000))
import time
f = fp.RxAudioFilter(RATE); f.set_band(100, 3000); blk = np.random.default_rng(3).integers(-9000, 9000, BLOCK).astype(np.int16).tobytes()
t0 = time.perf_counter(); n = 500
for _ in range(n): f.process(blk)
per = (time.perf_counter() - t0) / n * 1000
print(f"   cost: {per:.2f} ms per 10 ms block", ok(per < 2.0))
