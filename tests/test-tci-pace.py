#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
"""The audio of a TCI program must leave at exactly its own speed, though TCI keeps a tenth of a second of it
waiting: any faster, and the server's buffer overflows and pieces of the signal are lost.

    python3 tests/test-tci-pace.py        ("WRONG" marks a failure)
"""
import importlib.util, os, sys, threading, time
from unittest import mock
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
for n in ("tkinter", "tkinter.messagebox", "tkinter.simpledialog", "tkinter.ttk", "sounddevice"):
    try:
        __import__(n)
    except Exception:
        sys.modules[n] = mock.MagicMock()
spec = importlib.util.spec_from_file_location("ft991a_panel", os.path.join(ROOT, "ft991a-panel.py"))
fp = importlib.util.module_from_spec(spec); sys.modules["ft991a_panel"] = fp; spec.loader.exec_module(fp)

class Sock:
    n = 0
    def sendto(self, data, to): self.n += 1

def speed(frame_ms, seconds=3.0):
    """Packets sent in a while, as a share of what the audio's own speed asks for."""
    node = fp.Node(fp.make_args(host="127.0.0.1", frame_ms=frame_ms, codec="pcm"), False, log=lambda m: None)
    node.sock, node.peer, node.ext_tx = Sock(), ("127.0.0.1", 1), True
    lead = 120 // frame_ms                    # what tcibridge.py keeps in hand
    stop = threading.Event()
    def feed():
        while not stop.is_set():
            while node.txq.qsize() < lead: node.txq.put(node.silence)
            time.sleep(0.002)
    threading.Thread(target=feed, daemon=True).start(); time.sleep(0.1)
    threading.Thread(target=node.send_loop, daemon=True).start()
    time.sleep(0.2); a, t = node.sock.n, time.monotonic(); time.sleep(seconds)
    share = (node.sock.n - a) * frame_ms / 1000 / (time.monotonic() - t)
    node.stop_evt.set(); stop.set()
    return share

for ms in (5, 10, 20):
    v = speed(ms); print(f"{ms:2} ms frames: {100 * v:5.1f}% of the right speed  ", "OK" if abs(v - 1) < 0.02 else "WRONG")
