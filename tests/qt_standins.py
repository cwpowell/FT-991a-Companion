# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the Qt tests share: no screen, a home folder of their own, sound devices that are not there, and the simulated
radio. Import it before anything else of the program."""
import array, importlib.util, json, math, os, socket, sys, tempfile, threading, time, types
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = os.environ["USERPROFILE"] = HOME = tempfile.mkdtemp()
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import numpy as np
import ft991audio as A
bad = []
def say(what, good, extra=""):
    bad.append(what) if not good else None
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

