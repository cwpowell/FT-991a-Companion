#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The noise reduction must not learn from the audio while the radio transmits (CW sidetone or silence),
or its noise profile decays and then cannot climb back when receive returns.

    python3 tests/test-nr-hold.py          ("WRONG" marks a failure)
"""
import importlib.util, os, sys, types, time
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
ok = lambda c: "OK" if c else "WRONG"
import numpy as np
import engine as fp

rate = 48000; rng = np.random.default_rng(1)
def noise(sec, amp):
    return (rng.normal(0, amp, int(rate * sec))).astype(np.int16).tobytes()
def run(nr, data):
    for i in range(0, len(data), 960): nr.process(data[i:i + 960])
def level(nr): return float(np.mean(nr.noise))

nr = fp.SpectralNR(rate, 10); nr.enabled = True
run(nr, noise(3, 300)); frames = []; nr.capture = frames; run(nr, noise(3, 300)); nr.capture = None
nr.build_profile(frames); base = level(nr)

# 1. transmitting (quiet audio), no hold: the profile falls
a = fp.SpectralNR(rate, 10); a.enabled = True; a.build_profile(frames)
run(a, noise(6, 5)); print("profile falls without a hold:", ok(level(a) < 0.3 * base))
# 2. with hold: it does not
b = fp.SpectralNR(rate, 10); b.enabled = True; b.build_profile(frames); b.hold = True
run(b, noise(6, 5)); print("profile kept with a hold:    ", ok(abs(level(b) - base) < 0.02 * base))
# 3. after release the noise is reduced as at first
b.hold = False; run(b, noise(2, 300))
out = []
for i in range(0, 48000, 960):
    d = noise(0.02, 300); out.append(np.frombuffer(b.process(d), np.int16).std())
print("noise still cut after a transmit:", ok(np.mean(out[10:]) < 0.8 * 300))
# 4. calibrated or not, the noise is cut again at once after a transmission that is noticed 0.4 s late
def after(calibrated):
    """(what SSNR leaves of the noise before a transmission, and from 0.1 to 0.4 s after it)"""
    nr = fp.SpectralNR(rate, 8); nr.enabled = True
    if calibrated: nr.build_profile(frames)
    out = []
    for i in range(1200):                                  # 10 ms each: 6 s of noise, 3 s of silence, 3 s of noise
        nr.hold = 640 <= i < 1050; out.append(np.frombuffer(nr.process(noise(0.01, 3 if 600 <= i < 900 else 300)), np.int16))
    y = np.concatenate(out).astype(float); return y[rate * 4:int(rate * 5.9)].std(), y[int(rate * 9.1):int(rate * 9.4)].std()
for name, calibrated in (("calibrated", True), ("not calibrated", False)):
    b, a = after(calibrated); print(f"{name}: no burst of noise after a transmission:", ok(a < 1.3 * b and b < 200), f"{b:.0f} {a:.0f}")
