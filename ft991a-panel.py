#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
ft991a-panel.py - remote status and control panel for a Yaesu FT-991A.

Two connection types (choose in the window, or with --backend):
  hamlib  Hamlib's rigctld over TCP (default port 4532), using rigctld's plain-text protocol.
          Meters arrive calibrated by Hamlib (watts, SWR ratio).
  cat     Raw Yaesu CAT through a raw TCP serial server such as ser2net. Several programs
          share the serial line and each sees every reply, so the panel parses replies by
          their content. Meters arrive as raw 0-255 values: calibrate them with Cal PO and
          Cal SWR (the panel shows "uncalibrated" raw values until you do).

Shows:
  - VFO A and VFO B frequencies side by side (click VFO B to swap the two VFOs, so that
    B's frequency becomes the one in VFO A, the operating VFO), a Split button, the mode, and whether the radio is receiving, transmitting or tuning
  - frequency entry two ways: type a frequency, or click a digit (100 MHz ... 1 Hz) and use the
    mouse wheel (Up/Down keys, and Left/Right to move along the digits)
  - a C4FM button that switches between FM and C4FM on VHF/UHF
  - a bandwidth slider for SSB, CW and data modes (Raw CAT), and an AGC menu (off, fast, mid,
    slow, auto)
  - a Band pull-down beside the frequency entry: goes to the last frequency and mode used on a band
  - a push-to-talk button just above the log (so it is on every tab): one click (or one press of
    the space bar) to transmit, again to stop, with release safeguards and a time-out
  - a Hide log button, and noise reduction (spectral subtraction) on the audio you listen to
  - a Function tab with the radio's front-panel functions (preamp, attenuator, RF gain, squelch,
    contour, noise blanker, the radio's noise reduction, notches, speech processor, mic gain, monitor,
    VOX, CW keyer, repeater shift and tone, dial lock) and a Menu tab with all 153 of its menu
    items (both need the Raw CAT connection)
  - a separate CW window (button beside the log): a text box and five macros that cwdaemon, running on
    the radio's computer, sends as Morse, with Abort and the radio's CW zero-in
  - Mic level and Volume sliders, the same controls as on the Audio tab
  - an Audio tab with FreeDV-style routing: radio to computer, computer to speaker, mic to
    computer, computer to radio. Local radio: the radio's sound card is on this computer.
    Remote radio: the bridge on the server connects to the same radio-side endpoints (virtual
    cables such as BlackHole, or direct to the speakers and microphone). Volume and Mic level
    sliders and a Mic on/off button. The audio engine is in ft991audio.py (the client side of audio-bridge.py,
    which keeps running on the server) and has the bridge's own options under Advanced. The
    radio's own volume is never touched.
  - an S meter while receiving; power output, SWR and ALC while transmitting, with a power
    peak marker
  - drop-downs for mode and power setting (5, 25, 50, 75, 100 W; 5-50 W on 144/430 MHz)
  - an ATU button that puts the internal antenna tuner in line (ON) or bypasses it (OFF),
    and a Tune button that starts a tuning cycle
  - power on and power off buttons (Raw CAT connection only)

It keys the radio only with the PTT button (or the space bar), and for the tuner's tuning
carrier, which asks for confirmation first. The calibration buttons are hidden until you
press the Calibration button.

Python 3 and tkinter are needed; the Audio tab also needs the sounddevice package (and
opuslib for Opus).   python3 ft991a-panel.py [--host H --port P]

Meter values come from Hamlib's own calibration tables. If your wattmeter disagrees, use
"Cal PO" / "Cal SWR" while transmitting into a dummy load to add correction points.
"""
APP_NAME = "FT-991a Companion"                   # shown in the title bar, --version and the report
__version__ = "1.9.0"      # shown in the title bar; the installers and the report use it too

import argparse
import array
import collections
import json
import math
import os
import queue
import re
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

# The engine: no user interface in these three files (they must stay beside this one).
from ft991audio import (
    sd, AUDIO_OK, AUDIO_ERR, _app_dirs, _bundled_opus, opuslib, HAVE_OPUS, OPUS_ERR, ENGINE_VERSION,
    OPUS_RATES, OPUS_FRAME_MS, OPUS_SIGNALS, LATENCY_CHOICES, pick_latency, DEFAULTS, make_args, check_args,
    JitterBuffer, Node, is_virtual_cable, pct_to_db, level_pct, np, HAVE_NUMPY, NR_LEVELS, SpectralNR,
    FILTER_GROUPS, FILTER_MIN_WIDTH, RxAudioFilter, AudioPath)
from ft991cat import (
    MODES, BANDS, BAND_BY_NAME, CAT_BAND, band_of, LABEL_OF, HAM_OF, BACKENDS, POWERS_HF, POWERS_VHF,
    POWER_WAIT, FREQ_MIN, FREQ_MAX, parse_frequency, bw_family, bw_steps, bw_hz, bw_plan, Radio, CatRadio,
    MENU, MENU_GROUPS, menu_group_title, MENU_WARN, menu_decode, menu_encode, menu_text, FN_PAGES, FUNCTIONS,
    FN, fn_text)
from ft991cw import (
    CWD_PORT, CWD_MACROS, cwd_clean, CwDaemonLink, KEYD_PORT, cw_morse_events, KeyEventSender, KEYER_MODES,
    KEYER_DEVICES, KEYER_DEVICE_OLD, HALIKEY_DIT, HALIKEY_DAH, DIT_DOWN, DIT_UP, DAH_DOWN, DAH_UP, VAIL_NOTES,
    VAIL_MODES_OFFERED, MAX_BURST, sleep_until, VailConfig, Sidetone, Keyer, rtmidi_probe, MidiSupport,
    midi_helper_main, MidiHelper, DeviceMonitor, MidiPaddles)

CFG_FILE = Path.home() / ".ft991a-panel.json"
OLD_CFG_FILE = Path.home() / ".ft991a_panel.json"      # the name before 1.1.2: read if the new one is not there yet

# The radio's own ALC meter reaches mid-scale when CAT reports about a quarter of full scale, so the
# reading is doubled to match what the radio shows. Green to 25 %, orange to 50 %, red above that.
ALC_SCALE = 2.0
ALC_WARN, ALC_BAD = 0.25, 0.50    # on the doubled scale (0-1)
BLUE, GREEN, AMBER, RED, GREY = "#2a7fd4", "#1a8f3c", "#d98a00", "#c62828", "#9a9a9a"
YELLOW = "#f2c200"                # the ATU light when the tuner is in line
S9_DEFAULT_RAW = 128              # assumed raw S-meter reading for S9 until you press Cal S9
NONE_LABEL = "(none - listen only)"     # no microphone: receive audio only
DIRECT_RX = "(direct: network to speakers)"      # remote radio, no virtual cable on receive
DIRECT_TX = "(direct: microphone to network)"    # remote radio, no virtual cable on transmit
BW_CHOICES = {"narrow": "nb", "wide": "wb", "super-wide": "swb", "full": "fb"}   # Opus bandwidth
PTT_TIMEOUT = 120.0               # seconds: push-to-talk lets go by itself after this long
PTT_IDLE_TEXT = "PTT  (click or press Space to talk)"
PTT_ON_TEXT = "TRANSMITTING - click or press Space to stop"
SEL_BLUE = "#cfe8ff"              # background of the selected VFO
VFO_FONT = ("Helvetica", 18, "bold")   # the frequency digits
TUNE_TIMEOUT = 25.0               # seconds before a stuck tuning cycle is stopped
TCI_PORT = 40003                  # TCI server for WSJT-X and others (local only); k3panel uses 40002, K4 Companion 40001
STALE_AFTER = 3.0                 # seconds without any reply before values are greyed out


def load_cfg():
    for path in (CFG_FILE, OLD_CFG_FILE):
        try:
            return json.loads(path.read_text())
        except Exception:
            continue
    return {}


def interp(points, x, origin):
    """Piecewise-linear correction. points = [(reading, true value), ...]; origin = true
    value at reading 0. Returns None if there are no points."""
    pts = {round(float(r), 3): float(v) for r, v in points if float(r) > 0}
    if not pts:
        return None
    seq = [(0.0, float(origin))] + sorted(pts.items())
    if x <= 0:
        return seq[0][1]
    for (x0, y0), (x1, y1) in zip(seq, seq[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    (x0, y0), (x1, y1) = seq[-2], seq[-1]       # beyond the last point: continue the slope
    return y1 + (y1 - y0) * (x - x1) / (x1 - x0)


class SettingsTab(ttk.Frame):
    """The radio's menu, items 001 to 153: read each item from the radio and change it, as the
    radio's own menu does. It needs the raw CAT connection (Hamlib has no way to reach the menu).

    Two-choice items that are OFF/ON or DISABLE/ENABLE are a check box, other lists are a pull-down,
    numbers are a slider (or an entry for the very wide ranges), and the frequency is an entry in
    MHz. A change is written at once and read back, so what is shown is always what the radio
    says. Nothing is written while the radio transmits, and a few items ask first."""

    TOGGLES = (("OFF", "ON"), ("DISABLE", "ENABLE"))

    def __init__(self, parent, panel):
        super().__init__(parent, padding=(6, 4))
        ttk.Style().configure("Compact.TButton", padding=(5, 1), width=0)
        self.panel = panel
        self.columnconfigure(0, weight=1)
        self.rows = {}            # menu number -> how it is drawn
        self.group_frames = {}
        self.shown = {}           # menu number -> the raw value that is on screen
        self.busy = set()         # items the user is changing right now
        self.pending = {}         # menu number -> (value written, time) until the radio answers
        self.group_index = None
        self.last_refresh = 0.0
        self.requested = set()    # sections already read from the radio since it connected
        self.was_talking = False

        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="Section:").grid(row=0, column=0)
        self.group_var = tk.StringVar()
        self.group_cb = ttk.Combobox(top, textvariable=self.group_var, state="readonly", width=27,
                                     values=[menu_group_title(i) for i in range(len(MENU_GROUPS))])
        self.group_cb.grid(row=0, column=1, padx=4)
        self.group_cb.bind("<<ComboboxSelected>>", lambda e: self.show_group(self.group_cb.current()))
        buttons = ttk.Frame(top)                       # on their own line, to keep the tab narrow
        buttons.grid(row=1, column=0, columnspan=2, sticky="w", pady=(3, 0))
        ttk.Button(buttons, text="Read section", style="Compact.TButton",
                   command=self.read_section).grid(row=0, column=0, padx=(0, 4))
        ttk.Button(buttons, text="Read all 153", style="Compact.TButton",
                   command=self.read_all).grid(row=0, column=1, padx=2)
        self.status = tk.StringVar()
        ttk.Label(self, textvariable=self.status, foreground="#555555", wraplength=430,
                  justify="left").grid(row=1, column=0, sticky="w", pady=(3, 3))
        box = ttk.Frame(self)
        box.grid(row=2, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(box, height=300, highlightthickness=0, yscrollincrement=20)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.canvas.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=sb.set)
        self.inner = ttk.Frame(self.canvas)
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))
        self._bind_wheel(self.canvas)
        self._bind_wheel(self.inner)
        self.group_cb.current(0)
        self.show_group(0, read=False)

    # ---- scrolling: the wheel scrolls the list and never changes a setting -------------
    def _bind_wheel(self, widget):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(seq, self._wheel)

    def _wheel(self, event):
        if getattr(event, "num", None) == 4:
            step = -1
        elif getattr(event, "num", None) == 5:
            step = 1
        else:
            step = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(step * 2, "units")
        return "break"             # a combo box under the pointer must not take the wheel

    # ---- sections and rows ---------------------------------------------------------------
    def numbers(self, index=None):
        if index is None:
            return sorted(MENU)
        _, first, last = MENU_GROUPS[index]
        return [f"{n:03d}" for n in range(first, last + 1)]

    def show_group(self, index, read=True):
        if self.group_index is not None:
            self.group_frames[self.group_index].grid_remove()
        self.group_index = index
        frame = self.group_frames.get(index) or self.build_group(index)
        frame.grid(row=0, column=0, sticky="ew")
        self.canvas.yview_moveto(0)
        self.group_var.set(menu_group_title(index))
        for num in self.numbers(index):
            self.shown.pop(num, None)               # draw the latest values again
        if read:
            self.read_section()

    def build_group(self, index):
        frame = ttk.Frame(self.inner)
        frame.columnconfigure(0, minsize=190)
        self._bind_wheel(frame)
        for r, num in enumerate(self.numbers(index)):
            self.add_row(frame, r, MENU[num])
        self.group_frames[index] = frame
        return frame

    def add_row(self, frame, r, item):
        num, kind = item["num"], item["kind"]
        label = ttk.Label(frame, text=f"{num}  {item['name']}", anchor="w")
        label.grid(row=r, column=0, sticky="w", pady=1)
        row = dict(item=item)
        extra = []
        if kind == "opt":
            labels = list(item["opts"].values())
            if tuple(labels) in self.TOGGLES:
                var = tk.IntVar(value=0)
                chk = ttk.Checkbutton(frame, variable=var, command=lambda n=num: self.on_toggle(n))
                chk.grid(row=r, column=1, sticky="w")
                lbl = ttk.Label(frame, text="", width=10)
                lbl.grid(row=r, column=2, sticky="w")
                row.update(ui="toggle", var=var, lbl=lbl)
                extra = [chk, lbl]
            else:
                var = tk.StringVar()
                cb = ttk.Combobox(frame, textvariable=var, values=labels, state="readonly", width=17)
                cb.grid(row=r, column=1, columnspan=2, sticky="w")
                cb.bind("<<ComboboxSelected>>", lambda e, n=num: self.on_choose(n))
                row.update(ui="choice", var=var)
                extra = [cb]
        elif kind in ("num", "sgn") and (item["hi"] - item["lo"]) / item["step"] <= 1000:
            var = tk.DoubleVar(value=item["lo"])
            sc = ttk.Scale(frame, from_=item["lo"], to=item["hi"], variable=var, length=150,
                           command=lambda v, n=num: self.on_slide(n))
            sc.grid(row=r, column=1, sticky="w")
            lbl = ttk.Label(frame, text="", width=11)
            lbl.grid(row=r, column=2, sticky="w")
            sc.bind("<ButtonPress-1>", lambda e, n=num: self.busy.add(n))
            sc.bind("<ButtonRelease-1>", lambda e, n=num: self.on_slide_done(n))
            sc.bind("<KeyRelease>", lambda e, n=num: self.on_slide_done(n))
            row.update(ui="slider", var=var, lbl=lbl)
            extra = [sc, lbl]
        elif kind in ("num", "hz"):
            var = tk.StringVar()
            ent = ttk.Entry(frame, textvariable=var, width=12)
            ent.grid(row=r, column=1, sticky="w")
            unit = "MHz" if kind == "hz" else (item["unit"] or f"{item['lo']} to {item['hi']}")
            lbl = ttk.Label(frame, text=unit)
            lbl.grid(row=r, column=2, sticky="w")
            ent.bind("<Return>", lambda e, n=num: self.on_entry(n))
            ent.bind("<FocusIn>", lambda e, n=num: self.busy.add(n))
            ent.bind("<FocusOut>", lambda e, n=num: self.entry_left(n))
            row.update(ui="entry", var=var)
            extra = [ent, lbl]
        else:                                           # read only
            var = tk.StringVar()
            lbl = ttk.Label(frame, textvariable=var)
            lbl.grid(row=r, column=1, columnspan=2, sticky="w")
            row.update(ui="ro", var=var)
            extra = [lbl]
        for w in [label] + extra:
            self._bind_wheel(w)
        self.rows[num] = row

    # ---- what is on screen ------------------------------------------------------------------
    @staticmethod
    def entry_text(item, raw):
        try:
            return f"{int(raw) / 1_000_000:.6f}" if item["kind"] == "hz" else str(int(raw))
        except ValueError:
            return raw

    @staticmethod
    def describe(item, raw):
        if item["kind"] == "opt":
            return item["opts"].get(raw, raw)
        if item["kind"] == "hz":
            return SettingsTab.entry_text(item, raw) + " MHz"
        if item["kind"] in ("num", "sgn"):
            return menu_text(item, menu_decode(item, raw))
        return raw

    def set_widget(self, num, raw):
        row, item = self.rows[num], self.rows[num]["item"]
        ui = row["ui"]
        if ui == "toggle":
            row["var"].set(1 if raw == list(item["opts"])[1] else 0)
            row["lbl"].configure(text=item["opts"].get(raw, f"({raw})"))
        elif ui == "choice":
            row["var"].set(item["opts"].get(raw, f"(unknown value {raw})"))
        elif ui == "slider":
            value = menu_decode(item, raw)
            if value is not None:
                row["var"].set(max(item["lo"], min(item["hi"], value)))
            row["lbl"].configure(text=menu_text(item, value))
        elif ui == "entry":
            row["var"].set(self.entry_text(item, raw))
        else:
            row["var"].set(raw)

    def refresh(self):
        """Called often by the panel while this tab is showing: bring the screen in line with
        what the radio has said, and check that writes were accepted."""
        now = time.monotonic()
        if now - self.last_refresh < 0.3:
            return
        self.last_refresh = now
        radio = self.panel.radio
        talking = self.can_talk()
        if talking != self.was_talking:                 # (re)connected: read what is shown again
            self.was_talking = talking
            self.requested.clear()
        if talking and self.group_index not in self.requested:
            self.read_section()
        vals, times = radio.menu_snapshot()
        for num, (payload, when) in list(self.pending.items()):
            item = MENU[num]
            if times.get(num, 0.0) > when:
                got = vals.get(num)
                if got != payload and not (got is not None and
                                           menu_decode(item, got) == menu_decode(item, payload)):
                    self.panel.append_log(f"Menu {num} {item['name']}: the radio did not accept "
                                          f"{self.describe(item, payload)}; it says "
                                          f"{self.describe(item, got) if got else '?'}")
                    self.shown.pop(num, None)           # put the control back to what the radio kept
                del self.pending[num]
            elif now - when > 5.0:
                self.panel.append_log(f"Menu {num} {item['name']}: no answer from the radio")
                self.shown.pop(num, None)
                del self.pending[num]
        for num, row in self.rows.items():
            raw = vals.get(num)
            if raw is None or num in self.busy or self.shown.get(num) == raw:
                continue
            self.shown[num] = raw
            self.set_widget(num, raw)
        if radio.units != "raw":
            self.status.set("The Menu tab needs the Raw CAT connection. You are using Hamlib, "
                            "which cannot reach the radio's menu.")
        elif not radio.connected:
            self.status.set("Not connected to the radio.")
        else:
            here = self.numbers(self.group_index)
            self.status.set(f"{sum(1 for n in here if n in vals)} of {len(here)} items in this "
                            f"section read; {len(vals)} of 153 in all. A change is written to "
                            "the radio as soon as you make it.")

    # ---- reading ------------------------------------------------------------------------------
    def can_talk(self):
        radio = self.panel.radio
        return radio.units == "raw" and radio.connected

    def read_section(self):
        if self.can_talk():
            self.requested.add(self.group_index)
            self.panel.radio.read_menus(self.numbers(self.group_index))

    def read_all(self):
        if self.can_talk():
            self.panel.radio.read_menus(self.numbers())
            self.panel.append_log("Reading all 153 menu items from the radio (a few seconds)")

    # ---- writing ------------------------------------------------------------------------------
    def width_for(self, num):
        vals, _ = self.panel.radio.menu_snapshot()
        raw = vals.get(num)
        return len(raw) if raw else None            # the radio's own reply decides the width

    def restore(self, num):
        self.shown.pop(num, None)                   # draw what the radio says again
        self.busy.discard(num)

    def commit(self, num, payload):
        p, item = self.panel, MENU[num]
        if not self.can_talk():
            messagebox.showinfo("Menu", "The Menu tab needs the Raw CAT connection to the "
                                            "radio.")
            return self.restore(num)
        if p.radio.snapshot().get("ptt"):
            messagebox.showinfo("Menu", "The radio is transmitting. Change menu items while it "
                                            "is receiving.")
            return self.restore(num)
        if self.shown.get(num) == payload:
            return
        warn = MENU_WARN.get(num)
        if warn and not messagebox.askokcancel(f"{num} {item['name']}", warn + "\n\nChange it anyway?"):
            return self.restore(num)
        p.radio.write_menu(num, payload)
        self.pending[num] = (payload, time.monotonic())
        p.append_log(f"Menu {num} {item['name']} set to {self.describe(item, payload)}")

    def on_toggle(self, num):
        keys = list(MENU[num]["opts"])
        self.commit(num, keys[1] if self.rows[num]["var"].get() else keys[0])

    def on_choose(self, num):
        item = MENU[num]
        label = self.rows[num]["var"].get()
        key = next((k for k, v in item["opts"].items() if v == label), None)
        if key is None:
            return self.restore(num)
        self.commit(num, key)

    @staticmethod
    def quantize(item, value):
        value = item["lo"] + round((float(value) - item["lo"]) / item["step"]) * item["step"]
        return max(item["lo"], min(item["hi"], value))

    def on_slide(self, num):
        item, row = MENU[num], self.rows[num]
        row["lbl"].configure(text=menu_text(item, self.quantize(item, row["var"].get())))

    def on_slide_done(self, num):
        self.busy.discard(num)
        item = MENU[num]
        value = self.quantize(item, self.rows[num]["var"].get())
        self.commit(num, menu_encode(item, value, self.width_for(num)))

    def entry_left(self, num):
        self.busy.discard(num)
        self.restore(num)                            # an edit that was not confirmed with Return

    def on_entry(self, num):
        item, row = MENU[num], self.rows[num]
        text = row["var"].get().strip()
        try:
            value = round(float(text) * 1_000_000) if item["kind"] == "hz" else int(text)
        except ValueError:
            messagebox.showinfo("Menu", f"'{text}' is not a number.")
            return self.restore(num)
        if not item["lo"] <= value <= item["hi"]:
            low, high = ((f"{item['lo'] / 1e6:g}", f"{item['hi'] / 1e6:g} MHz") if item["kind"] == "hz"
                         else (item["lo"], item["hi"]))
            messagebox.showinfo("Menu", f"{item['name']} must be from {low} to {high}.")
            return self.restore(num)
        self.busy.discard(num)
        self.commit(num, menu_encode(item, value, self.width_for(num)))


class CwKeyboard:
    """The inside of the CW window: type text, or press a macro, and cwdaemon (or the keying daemon) on the radio's
    computer keys the radio with it; a HaliKey MIDI key or paddles key it through the keying daemon. Abort stops
    everything at once. A tone made here is heard while you send, with a volume of its own, and SPOT holds it."""

    def __init__(self, page, tab):
        self.tab, self.panel = tab, tab.panel
        self.top = page.winfo_toplevel()                 # the CW window: its dialogs belong to it
        c = self.panel.cfg
        self.link = CwDaemonLink()
        self.text = tk.StringVar()
        self.wpm = tk.IntVar(value=max(5, min(60, int(c.get("cw_wpm", 20)))))
        self.mycall = tk.StringVar(value=str(c.get("cw_mycall", "")))
        self.theircall = tk.StringVar()
        self.host = tk.StringVar(value=str(c.get("cwd_host", "")))
        self.port = tk.StringVar(value=str(c.get("cwd_port", CWD_PORT)))
        self.status = tk.StringVar(value="Ready.")
        self.keyd_port = tk.StringVar(value=str(c.get("keyd_port", KEYD_PORT)))
        self.target_ok = True                 # kept up to date on the main thread, read by the paddles' threads
        self.pending_status = None            # a message from another thread, shown by refresh()
        self.pending_pitch = None             # the radio's CW pitch, found by another thread
        dev = KEYER_DEVICE_OLD.get(c.get("kdev", "None"), c.get("kdev", "None"))    # names saved before 1.6.0
        self.dev_type = tk.StringVar(value=dev if dev in KEYER_DEVICES else "None")
        self.dev_port = tk.StringVar(value=str(c.get("kport", "")))
        mode = c.get("kmode", KEYER_MODES[0])
        self.kmode = tk.StringVar(value=mode if mode in KEYER_MODES else KEYER_MODES[0])
        vmode = c.get("vmode", "Iambic B")
        self.vmode = tk.StringVar(value=vmode if vmode in VAIL_MODES_OFFERED else "Iambic B")    # the Vail adapter's own
        self.kswap = tk.BooleanVar(value=bool(c.get("kswap", False)))
        self.vail_audio = False               # the open device is a Vail Audio adapter: it makes the sidetone
        self.kmem = tk.StringVar(value=str(c.get("kmem", 33)))
        self.pitch = tk.StringVar(value=str(c.get("pitch", 600)))
        self.tone_vol = tk.IntVar(value=max(0, min(100, int(c.get("tone_vol", 70)))))
        self.spot_var = tk.BooleanVar(value=False)
        self.more_open = tk.BooleanVar(value=bool(c.get("cw_more", False)))
        self.hinted_silence = False
        self._tone_gen = 0                    # counts text sidetones: a new one or an Abort stops the one playing
        self._armed_with = None               # the settings the open device was opened with
        self.keyer_desc = ""
        self.source = None
        self.monitor = None                   # a DeviceMonitor, while one is running
        self.armed_var = tk.BooleanVar(value=False)
        self.sender = KeyEventSender()
        self.sender.token = int(c.get("keyd_token", 0) or 0) & 0xFFFF
        saved = c.get("cw_macros")
        macros = list(saved) if isinstance(saved, (list, tuple)) and len(saved) == 5 else list(CWD_MACROS)
        self.macros = [tk.StringVar(value=str(m)) for m in macros]
        box = ttk.Frame(page)
        box.grid(row=0, column=0, sticky="w")
        self.entry = ttk.Entry(box, textvariable=self.text, width=34)
        self.entry.grid(row=0, column=0, columnspan=3, sticky="w")
        self.entry.bind("<Return>", lambda e: self.on_send())
        self.send_btn = ttk.Button(box, text="Send", style="Compact.TButton", command=self.on_send)
        self.send_btn.grid(row=0, column=3, padx=(4, 1))
        self.abort_btn = ttk.Button(box, text="Abort", style="Compact.TButton", command=self.on_abort)
        self.abort_btn.grid(row=0, column=4, padx=1)
        ttk.Label(box, text="Speed").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.speed = ttk.Scale(box, from_=5, to=60, variable=self.wpm, length=120,
                               command=lambda v: self.on_speed())
        self.speed.grid(row=1, column=1, columnspan=2, sticky="w", pady=(6, 0))
        self.speed_lbl = ttk.Label(box, text="", width=8)
        self.speed_lbl.grid(row=1, column=3, columnspan=2, sticky="w", pady=(6, 0))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.speed.bind(seq, lambda e: "break")          # the wheel must never change a setting
        cf = ttk.Frame(box)
        cf.grid(row=2, column=0, columnspan=5, sticky="w", pady=(4, 0))
        ttk.Label(cf, text="My call").grid(row=0, column=0)
        ttk.Entry(cf, textvariable=self.mycall, width=9).grid(row=0, column=1, padx=(3, 10))
        ttk.Label(cf, text="Their call").grid(row=0, column=2)
        ttk.Entry(cf, textvariable=self.theircall, width=9).grid(row=0, column=3, padx=3)
        self.zero_btn = ttk.Button(cf, text="Zero in", style="Compact.TButton", command=self.on_zero_in)
        self.zero_btn.grid(row=0, column=4, padx=(10, 0))
        self.macro_btns = []
        for i, var in enumerate(self.macros):
            b = ttk.Button(box, text=f"F{i + 1}", width=3, style="Compact.TButton",
                           command=lambda k=i: self.on_macro(k))
            b.grid(row=3 + i, column=0, sticky="w", pady=1)
            self.macro_btns.append(b)
            ttk.Entry(box, textvariable=var, width=37).grid(row=3 + i, column=1, columnspan=4,
                                                            sticky="w", pady=1)
        hf = ttk.Frame(box)
        hf.grid(row=8, column=0, columnspan=5, sticky="w", pady=(4, 0))
        ttk.Label(hf, text="cwdaemon on").grid(row=0, column=0)
        ttk.Entry(hf, textvariable=self.host, width=17).grid(row=0, column=1, padx=3)
        ttk.Label(hf, text="port").grid(row=0, column=2)
        ttk.Entry(hf, textvariable=self.port, width=6).grid(row=0, column=3, padx=3)
        kf = ttk.Frame(box)
        kf.grid(row=9, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Label(kf, text="Key").grid(row=0, column=0)
        self.arm_chk = ttk.Checkbutton(kf, text="Arm", variable=self.armed_var, command=self.on_arm)
        self.arm_chk.grid(row=0, column=1, padx=(6, 2))
        ttk.Label(kf, text="daemon port").grid(row=0, column=2, padx=(8, 3))
        ttk.Entry(kf, textvariable=self.keyd_port, width=6).grid(row=0, column=3)
        self.test_key = ttk.Button(kf, text="Test key (hold)", style="Compact.TButton")
        self.test_key.grid(row=0, column=4, padx=(10, 0))
        self.test_key.bind("<ButtonPress-1>", self.on_key_press)
        self.test_key.bind("<ButtonRelease-1>", self.on_key_release)
        kfr = ttk.LabelFrame(box, text="MIDI key or paddles (HaliKey, Vail adapter)", padding=(6, 3))
        kfr.grid(row=10, column=0, columnspan=5, sticky="ew", pady=(6, 0))
        ttk.Label(kfr, text="Device").grid(row=0, column=0, sticky="w")
        self.dev_cb = ttk.Combobox(kfr, textvariable=self.dev_type, values=KEYER_DEVICES, state="readonly", width=22)
        self.dev_cb.grid(row=0, column=1, columnspan=3, sticky="w", pady=1)
        self.dev_cb.bind("<<ComboboxSelected>>", self.on_device_changed)
        ttk.Label(kfr, text="Port").grid(row=1, column=0, sticky="w")
        self.port_cb = ttk.Combobox(kfr, textvariable=self.dev_port, width=22, postcommand=self.refresh_ports_now)
        self.port_cb.grid(row=1, column=1, columnspan=3, sticky="w", pady=1)
        self.port_cb.bind("<<ComboboxSelected>>", self.restart_if_armed)
        ttk.Button(kfr, text="Refresh", style="Compact.TButton", command=self.refresh_ports_now).grid(row=1, column=4, padx=(4, 0))
        ttk.Label(kfr, text="Mode").grid(row=2, column=0, sticky="w")
        self.mode_cb = ttk.Combobox(kfr, textvariable=self.kmode, values=KEYER_MODES, state="readonly", width=10)
        self.mode_cb.grid(row=2, column=1, sticky="w", pady=1)
        self.mode_cb.bind("<<ComboboxSelected>>", self.restart_if_armed)
        ttk.Label(kfr, text="Dit memory %").grid(row=2, column=2, sticky="e", padx=(8, 3))
        self.mem_entry = ttk.Entry(kfr, textvariable=self.kmem, width=5)
        self.mem_entry.grid(row=2, column=3, sticky="w")
        for seq in ("<Return>", "<FocusOut>"):
            self.mem_entry.bind(seq, self.restart_if_armed, add="+")
        self.swap_chk = ttk.Checkbutton(kfr, text="Swap paddles", variable=self.kswap, command=self.on_swap)
        self.swap_chk.grid(row=2, column=4, sticky="w", padx=(6, 0))
        ttk.Label(kfr, text="Volume").grid(row=3, column=0, sticky="w")
        self.vol_scale = ttk.Scale(kfr, from_=0, to=100, variable=self.tone_vol, length=96,
                                   command=lambda v: self.on_volume())
        self.vol_scale.grid(row=3, column=1, sticky="w", pady=1)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.vol_scale.bind(seq, lambda e: "break")
        ttk.Label(kfr, text="Pitch Hz").grid(row=3, column=2, sticky="e", padx=(8, 3))
        self.pitch_entry = ttk.Entry(kfr, textvariable=self.pitch, width=5)
        self.pitch_entry.grid(row=3, column=3, sticky="w")
        for seq in ("<Return>", "<FocusOut>"):
            self.pitch_entry.bind(seq, lambda e: self.on_pitch(), add="+")
        self.spot_btn = ttk.Checkbutton(kfr, text="SPOT", style="Toolbutton", variable=self.spot_var, command=self.on_spot)
        self.spot_btn.grid(row=3, column=4, padx=(4, 0))
        for w in (self.dev_cb, self.port_cb, self.mode_cb):
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                w.bind(seq, lambda e: "break")
        self.more_btn = ttk.Button(kfr, text="", style="Compact.TButton", command=self.on_more)
        self.more_btn.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.mon_btn = ttk.Button(kfr, text="Monitor", style="Compact.TButton", command=self.on_monitor)
        self.mon_btn.grid(row=5, column=0, sticky="w", pady=(4, 0))
        self.mon_help = ttk.Label(kfr, foreground="#666666", wraplength=330, justify="left",
                                  text="Monitor keys nothing: it shows the notes the device sends when you press it.")
        self.mon_help.grid(row=5, column=1, columnspan=4, sticky="w", padx=(6, 0), pady=(4, 0))
        ttk.Label(box, textvariable=self.status, foreground="#333333", wraplength=380,
                  justify="left").grid(row=11, column=0, columnspan=5, sticky="w", pady=(4, 0))
        self.note_lbl = ttk.Label(box, foreground="#666666", wraplength=380, justify="left", text=(
            "Needs keying-daemon.py (or cwdaemon) on the radio's computer: see the README. Macros: [MYCALL] and "
            "[CALL] are replaced. Prosigns: * AR, = BT, < SK, ( KN, ! SN, & AS, > BK. + and - are left out."))
        self.note_lbl.grid(row=12, column=0, columnspan=5, sticky="w", pady=(4, 0))
        self.more_widgets = (self.mon_btn, self.mon_help, self.note_lbl)
        self.sidetone = Sidetone(int(self.pitch.get() or 600))
        self.keyer = Keyer(self.sender, self.sidetone, log=self.panel.logq.put)
        self.keyer.gate = self.thread_gate
        self.keyer.on_refused = self._refused_from_thread
        self.apply_more()
        self.on_volume()
        self.on_pitch()
        self.on_device_changed(refresh=False)                  # nothing native at start-up
        self.on_speed()

    def settings(self):
        """What the panel keeps between runs."""
        return dict(cw_wpm=self.wpm.get(), cw_mycall=self.mycall.get().strip(),
                    cw_macros=[m.get() for m in self.macros], cwd_host=self.host.get().strip(),
                    cwd_port=self.port.get().strip(), keyd_port=self.keyd_port.get().strip(),
                    keyd_token=self.sender.token, kdev=self.dev_type.get(), kport=self.dev_port.get(),
                    kmode=self.kmode.get(), vmode=self.vmode.get(), kswap=bool(self.kswap.get()),
                    kmem=self.kmem.get(), pitch=self.pitch.get(),
                    tone_vol=self.tone_vol.get(), cw_more=bool(self.more_open.get()))

    def on_speed(self):
        wpm = int(round(self.wpm.get()))
        self.speed_lbl.configure(text=f"{wpm} wpm")
        if hasattr(self, "keyer"):
            self.keyer.set_speed(wpm)
        self.vail_send(lambda: VailConfig.speed(wpm))          # the adapter keys at its own speed: keep it the same

    def on_volume(self):
        self.sidetone.set_volume_percent(self.tone_vol.get())
        self.vail_send(lambda: VailConfig.sidetone_level(int(self.tone_vol.get()), self.vail_audio))

    def on_pitch(self):
        try:
            hz = int(self.pitch.get() or 600)
        except ValueError:
            hz = 600
        self.sidetone.pitch = max(200, min(2000, hz))
        self.vail_send(lambda: VailConfig.pitch(self.sidetone.pitch, self.vail_audio))

    def on_swap(self):
        """Swap paddles: a Vail adapter is told at once; a HaliKey is re-opened with its notes the other way round."""
        if self.vail_open():
            self.vail_send(lambda: VailConfig.paddle_swap(bool(self.kswap.get())))
            self._armed_with = self.settings_key()
        else:
            self.restart_if_armed()

    def vail_open(self):
        """Is a Vail adapter open, with its MIDI output (so that it can be configured)?"""
        src = getattr(self, "source", None)
        return src is not None and getattr(src, "out_name", None) is not None and self.device_kind()["vail"]

    def vail_send(self, make):
        """Send the messages make() builds to the open Vail adapter, if there is one."""
        if self.vail_open() and not self.source.send(make()):
            self.panel.append_log("CW key: a setting could not be sent to the Vail adapter")

    def apply_more(self):
        """Show or hide what is below the More button: the Monitor and the notes at the bottom."""
        shown = bool(self.more_open.get())
        self.more_btn.configure(text="▾ Less" if shown else "▸ More")
        for w in self.more_widgets:
            if shown:
                w.grid()
            else:
                w.grid_remove()

    def on_more(self):
        self.more_open.set(not self.more_open.get())
        self.apply_more()

    def target(self):
        p = self.panel
        ah = getattr(p, "audio_host", None)           # (only there when the sound library is)
        host = self.host.get().strip() or (ah.get().strip() if ah else "") or p.host.get().strip()
        try:
            port = int(self.port.get().strip() or CWD_PORT)
        except ValueError:
            port = 0
        return (host, port) if host and 1024 <= port <= 65535 else None

    def reason_not_to_send(self):
        """Why nothing should be keyed now, or None. Main thread only (it reads the window's fields)."""
        self.target_ok = self.target() is not None
        return self.thread_gate()

    def thread_gate(self):
        """The same, safe to call from any thread, such as a paddle's: it reads no Tk variable. The address
        check is the flag the main thread last set."""
        p = self.panel
        radio, s = p.radio, p.radio.snapshot()
        if not radio.connected:
            return "the panel is not connected to the radio"
        if p.nr_cal.active:
            return "a noise calibration is running, and the radio is on another frequency"
        if (s.get("ptt") or p.ptt_down or s.get("tuning") or p.tune_deadline) \
                and not self.link.waiting and not self.sender.active():
            return "the radio is transmitting or tuning"
        if s.get("mode") not in ("CW", "CWR"):
            return "the radio is not in a CW mode (CW-U or CW-L)"
        if not self.target_ok:
            return "there is no usable cwdaemon address (a host, and a port from 1024 to 65535)"
        return None

    def refuse(self, why, what="Not sent"):
        self.status.set(f"{what}: {why}.")
        self.panel.append_log(f"CW keyboard: {what.lower()}: {why}")
        messagebox.showinfo("CW keyboard", f"{what}: {why}.", parent=self.top)

    def on_zero_in(self):
        """The radio's CW auto zero-in: it tunes itself to the signal it hears. It moves the radio, so
        it has the same refusals as sending."""
        p = self.panel
        radio, s = p.radio, p.radio.snapshot()
        why = None
        if radio.units != "raw" or not radio.connected:
            why = "zero in needs the Raw CAT connection to the radio"
        elif p.nr_cal.active:
            why = "a noise calibration is running, and the radio is on another frequency"
        elif s.get("ptt") or p.ptt_down or s.get("tuning") or p.tune_deadline:
            why = "the radio is transmitting or tuning"
        elif s.get("mode") not in ("CW", "CWR"):
            why = "the radio is not in a CW mode (CW-U or CW-L)"
        if why:
            return self.refuse(why, "Zero in not done")
        radio.zero_in()
        p.append_log("CW: zero in (the radio tunes itself to the signal it hears)")

    def substitute(self, text):
        mine, theirs = cwd_clean(self.mycall.get()), cwd_clean(self.theircall.get())
        if "[MYCALL]" in text.upper():
            if not mine:
                return None, "type your call sign in My call first"
            text = re.sub(r"\[MYCALL\]", mine, text, flags=re.I)
        if "[CALL]" in text.upper():
            if not theirs:
                return None, "type their call sign in Their call first"
            text = re.sub(r"\[CALL\]", theirs, text, flags=re.I)
        return text, None

    def send_text(self, raw):
        why = self.reason_not_to_send()
        if why:
            return self.refuse(why)
        text, problem = self.substitute(raw)
        if problem:
            return self.refuse(problem)
        text = cwd_clean(text)
        if not text:
            return self.refuse("there is nothing to send that cwdaemon can key")
        wpm = int(round(self.wpm.get()))
        target = self.target()
        self.link.message(target, text, wpm)
        self.play_text_tone(text, wpm)
        self.status.set(f"Sending at {wpm} wpm: {text}")
        self.panel.append_log(f"CW keyboard: sending at {wpm} wpm via {target[0]}:{target[1]}: {text}")

    def on_send(self):
        text = self.text.get()
        if text.strip():
            self.send_text(text)

    def on_macro(self, i):
        self.send_text(self.macros[i].get())

    def device_kind(self):
        t = self.dev_type.get()
        return dict(midi=t != "None", straight="straight" in t, vail=t.startswith("Vail"))

    def apply_device(self):
        """The Mode list belongs to the device: the panel's iambic A and B for a HaliKey, the adapter's own keyer modes
        for a Vail adapter (which keys itself, so the dit memory is not used)."""
        vail = self.device_kind()["vail"]
        self.mode_cb.configure(textvariable=self.vmode if vail else self.kmode,
                               values=VAIL_MODES_OFFERED if vail else KEYER_MODES, width=20 if vail else 10)
        self.mem_entry.configure(state="disabled" if vail else "normal")

    def on_device_changed(self, event=None, refresh=True):
        if self.monitor is not None:
            self.stop_monitor()
        self.apply_device()
        if event is not None and self.armed_var.get():
            self.panel.root.after_idle(self.restart_if_armed)
        if refresh:
            self.refresh_ports(prefer=event is not None)

    def refresh_ports_now(self):
        self.refresh_ports(force=True)

    def refresh_ports(self, force=False, prefer=False):
        """The list of MIDI ports. It is built from a look at the system in a separate process, so the Refresh button and
        opening the list look again (force): a device plugged in later appears. prefer: the device type was just
        changed, so a port of that kind (a HaliKey, a Vail adapter) replaces one of the other kind."""
        kind = self.device_kind()
        ports = MidiPaddles.ports(force=force) if kind["midi"] else []
        if kind["midi"] and MidiSupport.result is not None and not MidiSupport.result[0]:
            self.status.set(MidiSupport.result[1])
            self.panel.append_log("CW key: " + MidiSupport.result[1])
        self.port_cb.configure(values=ports)
        current = self.dev_port.get().strip()
        words = ("vail", "qt py") if kind["vail"] else ("halikey",)   # a plain Vail adapter's port can be named after
        mine = lambda name: any(w in name.lower() for w in words)       # its board, "QT Py M0"
        likely = [x for x in ports if mine(x)]
        if prefer and likely and not mine(current):           # the type changed: its own kind of port, if there is one
            self.dev_port.set(likely[0])
        elif ports and not current:                           # an EMPTY port is filled in (the device if it is there) ...
            self.dev_port.set(likely[0] if likely else ports[0])
        elif len(ports) == 1 and current not in ports:        # ... and a port that is gone is replaced if exactly one is there
            self.dev_port.set(ports[0])

    def _report_from_thread(self, text):
        """What a monitor or a paddle thread reports (no Tk here): the status line and the log."""
        self.pending_status = text
        self.panel.logq.put(text)

    def on_monitor(self):
        if self.monitor is not None:
            self.stop_monitor()
            self.status.set("Monitor stopped.")
            return
        if self.armed_var.get():
            return self.refuse("disarm first: the monitor and the keyer cannot both read the device", "Monitor not started")
        if not self.device_kind()["midi"]:
            return self.refuse("choose a MIDI device first", "Monitor not started")
        m = DeviceMonitor(self._report_from_thread)
        try:
            m.start_midi(self.dev_port.get().strip())
        except Exception as exc:
            m.stop()
            return self.refuse(str(exc) or type(exc).__name__, "Monitor not started")
        self.monitor = m
        self.hinted_silence = False
        self.mon_btn.configure(text="Stop monitor")
        self.status.set("Monitoring: press the key.")

    def stop_monitor(self):
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None
        self.mon_btn.configure(text="Monitor")

    def on_spot(self):
        """SPOT: hold the sidetone on, at the pitch, so that a signal can be tuned to match it. It also looks up the
        radio's own CW pitch, and uses that, so that matching the tone matches the radio's filter."""
        if self.spot_var.get():
            self.on_pitch()
            self.sidetone.failed = False                      # the user asked: try again
            if not self.sidetone.start():
                self.spot_var.set(False)
                return self.refuse(self.sidetone.error or "there is no sound output", "No tone")
            self.sidetone.set_spot(True)
            self.status.set(f"SPOT: a {self.sidetone.pitch} Hz tone. Tune the radio until the signal you hear matches it.")
            radio = self.panel.radio
            if radio.units == "raw" and radio.connected:
                threading.Thread(target=self._pitch_worker, daemon=True).start()
        else:
            self.sidetone.set_spot(False)
            self.status.set("SPOT off.")
            if not self.armed_var.get():
                self.sidetone.stop()                          # nothing else needs the sound output now

    def _pitch_worker(self):
        """Ask the radio for its CW pitch (KP: 300 Hz plus 10 Hz a step). Runs on its own thread: no Tk here."""
        radio = self.panel.radio
        t0 = time.monotonic()
        radio.read_functions(["KP;"])
        while time.monotonic() < t0 + 1.5:
            vals, times = radio.fn_snapshot()
            if "KP" in vals and times.get("KP", 0) >= t0:
                try:
                    self.pending_pitch = 300 + 10 * int(vals["KP"])
                except ValueError:
                    pass
                return
            time.sleep(0.05)

    def start_keyer(self):
        """Open the chosen device. Called when the window is armed."""
        self.stop_monitor()
        self.stop_keyer()
        kind = self.device_kind()
        if not kind["midi"]:
            self.keyer_desc = "no device chosen (the Test key and the text only)"
            self._armed_with = self.settings_key()
            return True
        if kind["vail"]:
            return self.start_vail()
        k = self.keyer
        try:
            k.mode = self.kmode.get()
            k.memory_percent = max(0, min(100, int(self.kmem.get() or 33)))
        except ValueError:
            return self.refuse("the dit memory must be a number of percent", "Keyer not started") and False
        k.straight = kind["straight"]
        k.local_tone = True
        self.vail_audio = False
        k.set_speed(int(round(self.wpm.get())))
        self.on_pitch()
        self.sidetone.failed = False                      # a new arming deserves a fresh try
        if not self.sidetone.start() and self.sidetone.error:
            self.panel.append_log(f"CW key: {self.sidetone.error}")
            self.status.set(f"{self.sidetone.error}: you will key without a sidetone. Use SPOT to check the sound output.")
        try:
            dits, dahs = [HALIKEY_DIT], [HALIKEY_DAH]
            if self.kswap.get() and not kind["straight"]:
                dits, dahs = dahs, dits
            self.source = MidiPaddles(k, dits, [] if kind["straight"] else dahs, on_lost=self._midi_lost)
            self.source.open(self.dev_port.get().strip())
        except Exception as exc:
            self.source = None
            self.refuse(str(exc) or type(exc).__name__, "Device not opened")
            return False
        self._armed_with = self.settings_key()
        self.keyer_desc = (f"{self.dev_type.get()} on {self.dev_port.get()}: "
                           f"{'STRAIGHT KEY' if k.straight else k.mode}")
        self.panel.append_log(f"CW key: {self.dev_type.get()} on {self.dev_port.get()}, "
                              f"{'straight key' if k.straight else k.mode}; {int(round(self.wpm.get()))} wpm")
        return True

    def start_vail(self):
        """A Vail adapter: it runs its own keyer (in the mode chosen here) and sends the keyed output as notes, whose
        edges go straight to the keying daemon. Its MIDI output is opened to set it up: MIDI mode, the keyer mode,
        the speed, the pitch, the paddle swap and (Vail Audio) the sidetone level. A Vail Audio adapter makes its own
        sidetone, so the panel's tone is quiet while it keys; a plain Vail adapter has the panel's tone."""
        k = self.keyer
        k.straight = True                                 # the edges are already keyed: pass them through
        k.set_speed(int(round(self.wpm.get())))
        self.on_pitch()
        port = self.dev_port.get().strip()
        try:
            self.source = MidiPaddles(k, VAIL_NOTES, [], on_lost=self._midi_lost, device_timing=False)
            self.source.open(port)
        except Exception as exc:
            self.source = None
            self.refuse(str(exc) or type(exc).__name__, "Device not opened")
            return False
        try:
            out = self.source.open_output(port)
        except Exception as exc:
            out = None
            self.panel.append_log(f"CW key: the Vail adapter's MIDI output was not opened ({exc}); it keys with the "
                                  f"settings it already has")
        self.vail_audio = VailConfig.is_audio(out or port)
        k.local_tone = not self.vail_audio
        if not self.vail_audio:
            self.sidetone.failed = False
            if not self.sidetone.start() and self.sidetone.error:
                self.panel.append_log(f"CW key: {self.sidetone.error}")
        hz, mode = self.sidetone.pitch, self.vmode.get()
        if out is not None:
            self.source.send(VailConfig.everything(mode, int(round(self.wpm.get())), hz, bool(self.kswap.get()),
                                                   int(self.tone_vol.get()), self.vail_audio))
        self._armed_with = self.settings_key()
        tone = "the adapter makes the sidetone" if self.vail_audio else "the sidetone is the panel's"
        self.keyer_desc = f"{'Vail Audio adapter' if self.vail_audio else 'Vail adapter'} on {port}: {mode} ({tone})"
        self.panel.append_log(f"CW key: {self.keyer_desc}; {int(round(self.wpm.get()))} wpm, {hz} Hz"
                              + ("" if out else "; NOT configured (no MIDI output)"))
        return True

    def stop_keyer(self):
        if self.source is not None:
            try:
                self.source.close()
            except Exception:
                pass
            self.source = None
        self.keyer.abort()                                # releases, clears what is already scheduled in the daemon
        if not self.spot_var.get():
            self.sidetone.stop()

    def _midi_lost(self, message):
        """The MIDI helper process died (this runs on its reader thread: no Tk here)."""
        self.pending_status = message
        self.panel.logq.put("CW key: " + message)

    def _refused_from_thread(self, why):
        """A paddle was refused (this runs on the paddle's thread: no Tk here)."""
        self.pending_status = f"Not keyed: {why}."
        self.panel.logq.put(f"CW key: not keyed: {why}")

    def key_target(self):
        host = self.target()
        try:
            port = int(self.keyd_port.get().strip() or KEYD_PORT)
        except ValueError:
            return None
        return (host[0], port) if host and 1024 <= port <= 65535 else None

    def settings_key(self):
        if self.device_kind()["vail"]:                    # speed, pitch, volume and the swap are sent live
            return (self.dev_type.get(), self.dev_port.get().strip(), self.vmode.get())
        return (self.dev_type.get(), self.dev_port.get().strip(), self.kmode.get(), self.kmem.get().strip(),
                bool(self.kswap.get()))

    def restart_if_armed(self, event=None):
        """The device and its settings are read when it is armed; a change while armed re-opens the device at once."""
        if not self.armed_var.get() or self.settings_key() == self._armed_with:
            return
        self.panel.append_log("CW key: the settings changed: re-opening the device")
        if self.start_keyer():
            self.status.set("Re-opened with the new settings: " + self.keyer_desc)
        else:
            self.armed_var.set(False)
            self.sender.disarm()

    def on_arm(self):
        if self.armed_var.get():
            target = self.key_target()
            if target is None:
                self.armed_var.set(False)
                return self.refuse("there is no usable address or port for the keying daemon", "Not armed")
            self.sender.set_target(target)
            self.sender.arm()
            self.panel.append_log(f"CW key: armed, keying daemon at {target[0]}:{target[1]}")
            if self.start_keyer():
                self.status.set(f"Armed: {self.keyer_desc}. Heartbeat to {target[0]}:{target[1]} every 100 ms.")
            else:
                self.armed_var.set(False)
                self.sender.disarm()
        else:
            self.stop_keyer()
            self.sender.disarm()
            self.status.set("Not armed.")
            self.panel.append_log("CW key: disarmed")

    def on_key_press(self, event=None):
        """The test key, held down like a straight key."""
        why = self.reason_not_to_send()
        if why:
            self.refuse(why, "Key not sent")
            return "break"
        target = self.key_target()
        if target is None:
            self.refuse("there is no usable address or port for the keying daemon", "Key not sent")
            return "break"
        if not self.sender.armed:                       # the first element is better when armed a moment before
            self.armed_var.set(True)
            self.sender.set_target(target)
            self.sender.arm()
            self.status.set("Armed now. The first element is best when you arm a moment before keying.")
        self.sender.set_target(target)
        self.sender.edge(True)
        if self.sidetone.start():
            self.sidetone.key(True)
        return None

    def on_key_release(self, event=None):
        if self.sender.down:
            self.sender.edge(False)
        self.sidetone.key(False)
        return None

    def play_text_tone(self, text, wpm):
        """What is typed or sent from a macro is sent by the daemon far away; the operator should hear it here, so the
        text is also sounded as a sidetone, with the same timing. (It starts at once: the radio starts after the network.)"""
        self.on_pitch()
        if not self.sidetone.start():
            return
        self._tone_gen += 1
        gen = self._tone_gen
        events, _total = cw_morse_events(text, wpm)

        def run():
            t0 = time.perf_counter() + 0.02
            for dt, state in events:
                sleep_until(t0 + dt)
                if gen != self._tone_gen:                          # Abort, or a newer message
                    return
                self.sidetone.key(state)
            if gen == self._tone_gen:
                self.sidetone.key(False)
        threading.Thread(target=run, daemon=True).start()

    def on_abort(self):
        self._tone_gen += 1                           # stops a text sidetone that is playing
        self.keyer.abort()                            # the burst, the sidetone and the key at the radio, at once
        self.sender.abort()                           # the key lets go at once, and whatever was pending is forgotten
        target = self.target()
        if target is None:
            return
        self.link.abort(target)                       # always allowed: it can only make the keying stop
        self.status.set("Aborted.")
        self.panel.append_log("CW keyboard: abort sent")

    def refresh(self, now):
        """Called often, whether or not the window is showing."""
        if self.sender.recently(1.0) or self.link.waiting:
            self.panel.radio.expect_tx(1.0)                         # poll the TX meters now, do not wait to be told
        if self.sender.recently(0.3) or self.link.waiting:
            self.panel.cw_live_until = time.time() + 0.9            # show the meters as live, holding their peaks
        self.target_ok = self.target() is not None
        m = self.monitor
        if m is not None and m.count == 0 and not self.hinted_silence and time.perf_counter() - m.started > 6.0:
            self.hinted_silence = True
            self.pending_status = ("Nothing received yet. Press the key. If it still shows nothing, unplug it, plug it in, "
                                   "press Refresh, and start the Monitor again.")
        if self.pending_pitch:
            hz, self.pending_pitch = self.pending_pitch, None
            self.pitch.set(str(hz))
            self.on_pitch()
            if self.spot_var.get():
                self.status.set(f"SPOT: the radio's CW pitch is {hz} Hz, and the tone matches it. Tune the signal to match it.")
        if self.pending_status:
            self.status.set(self.pending_status)
            self.pending_status = None
        if self.sender.down and not self.panel.radio.connected:
            self.sender.abort()                       # the radio is gone: never leave the key down
            self.status.set("Key released: the connection to the radio was lost.")
            self.panel.append_log("CW key: released, the connection to the radio was lost")
        for _token, took in self.link.poll():
            self.status.set(f"Finished, in {took:.1f} s.")
        for _token in self.link.overdue(now):
            self.status.set("No confirmation from cwdaemon. Is it running on the radio's computer, and is "
                            "the address right? (Nothing may have been sent.)")
            self.panel.append_log("CW keyboard: cwdaemon did not confirm that the message finished")


class CwWindow:
    """A separate window for sending CW: the text box, the speed, the call signs and the five macros.
    A button beside the log, on every tab of the main window, shows and hides it. It remembers where it
    was and whether it was open. Closing it with its own close button only hides it."""

    def __init__(self, panel):
        self.panel = panel
        c = panel.cfg
        self.top = tk.Toplevel(panel.root)
        self.top.withdraw()
        self.top.title(f"{APP_NAME}: CW")
        self.top.resizable(False, False)
        try:
            set_window_icon(self.top)
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self.hide)
        frame = ttk.Frame(self.top, padding=8)
        frame.grid(row=0, column=0)
        self.kb = CwKeyboard(frame, self)
        geometry = str(c.get("cw_win_geometry", ""))
        self.geometry = geometry if re.fullmatch(r"[+-]\d+[+-]\d+", geometry) else ""
        if c.get("cw_win_open", False):
            panel.root.after(400, self.show)

    def visible(self):
        return self.top.state() == "normal"

    def _place(self):
        """Put it back where it was if that is still on the screen, else beside the main window."""
        root = self.panel.root
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        m = re.fullmatch(r"([+-]\d+)([+-]\d+)", self.geometry)
        if m and -100 < int(m.group(1)) < sw - 120 and -20 < int(m.group(2)) < sh - 120:
            self.top.geometry(self.geometry)
        else:
            self.top.geometry(f"+{max(0, root.winfo_rootx() + root.winfo_width() + 12)}+{max(0, root.winfo_rooty())}")

    def show(self):
        self._place()
        self.top.deiconify()
        self.top.lift()
        self.panel.cw_btn.configure(text="Hide CW")

    def hide(self):
        if self.kb.sender.down:
            self.kb.sender.edge(False)                   # a hidden window must not leave the key down
        if self.visible():
            self.geometry = f"+{self.top.winfo_x()}+{self.top.winfo_y()}"
        self.top.withdraw()
        self.panel.cw_btn.configure(text="CW window")

    def toggle(self):
        self.hide() if self.visible() else self.show()

    def refresh(self):
        """Called by the panel's periodic update, whatever tab is showing and whether or not this window is:
        a key that is armed must still be watched (the radio's connection, the daemon's replies)."""
        self.kb.refresh(time.monotonic())

    def shutdown(self):
        """The panel is closing: a message that is being keyed must stop, as PTT lets go."""
        if self.kb.link.waiting or self.kb.sender.armed or self.kb.sender.down:
            self.kb.on_abort()
        self.kb.stop_monitor()
        self.kb.stop_keyer()
        self.kb.keyer.close()
        self.kb.sender.close()

    def settings(self):
        out = self.kb.settings()
        out.update(cw_win_open=self.visible(),
                   cw_win_geometry=(f"+{self.top.winfo_x()}+{self.top.winfo_y()}" if self.visible() else self.geometry))
        return out


class FunctionTab(ttk.Frame):
    """The radio's front-panel functions: preamp, attenuator, RF gain, squelch, contour, the noise
    blanker and the radio's own noise reduction, notches, the speech processor, mic gain, monitor,
    VOX, the CW keyer, repeater shift and CTCSS tone, dial lock and fast step. They are in five
    small pages (see FUNCTIONS for each one). It needs the raw CAT connection.

    The tab reads the functions on the page that is showing every couple of seconds, so a change
    made on the radio itself appears here. A change you make is written at once and read back, and
    the control then shows what the radio kept. A function that the radio does not answer in its
    present mode (the manual notch in FM, say) is greyed out. The mouse wheel never changes one."""

    READ_EVERY = 2.0        # seconds between reads of a function that is on screen
    STALE_AFTER = 5.0       # no answer for this long (two reads missed) means the radio does not answer it now

    def __init__(self, parent, panel):
        super().__init__(parent, padding=(6, 4))
        self.panel = panel
        self.columnconfigure(0, weight=1)
        self.rows = {}            # function id -> its widgets
        self.shown = {}           # function id -> the raw value that is on screen
        self.busy = set()         # functions the user is changing right now (a slider being dragged)
        self.pending = {}         # function id -> (value written, time) until the radio answers
        self.asked = {}           # prefix -> when the last read was sent
        self.since = {}           # prefix -> when we began waiting for a first answer
        self.last_refresh = 0.0
        self.was_talking = False
        self.status = tk.StringVar()
        self.pnb = ttk.Notebook(self)
        self.pnb.grid(row=0, column=0, sticky="ew")
        self.pages, used = [], [0] * len(FN_PAGES)
        for title in FN_PAGES:
            page = ttk.Frame(self.pnb, padding=(4, 4))
            page.columnconfigure(0, minsize=150)
            self.pnb.add(page, text=title)
            self.pages.append(page)
        for item in FUNCTIONS:
            self.add_row(self.pages[item["page"]], used[item["page"]], item)
            used[item["page"]] += 1
        ttk.Label(self.pages[2], foreground="#666666", wraplength=380, justify="left", text=(
            "The VOX delay is the MIC or the DATA one, as menu 142 VOX SELECT says."
        )).grid(row=used[2], column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.pnb.bind("<<NotebookTabChanged>>", lambda e: self.on_page())
        ttk.Label(self, textvariable=self.status, foreground="#555555", wraplength=410,
                  justify="left").grid(row=1, column=0, sticky="w", pady=(4, 0))

    # ---- drawing -------------------------------------------------------------------------------
    def add_row(self, page, r, item):
        ident, kind = item["id"], item["kind"]
        ttk.Label(page, text=item["label"], anchor="w").grid(row=r, column=0, sticky="w", pady=2)
        row = dict(item=item, enabled=False)
        if kind == "toggle":                 # the check box and its ON/OFF text share one cell
            cell = ttk.Frame(page)
            cell.grid(row=r, column=1, columnspan=2, sticky="w")
            var = tk.IntVar(value=0)
            widget = ttk.Checkbutton(cell, variable=var, command=lambda i=ident: self.on_toggle(i))
            widget.grid(row=0, column=0)
            lbl = ttk.Label(cell, text="", width=14)
            lbl.grid(row=0, column=1, sticky="w", padx=(2, 0))
        else:
            lbl = ttk.Label(page, text="", width=14)
            lbl.grid(row=r, column=2, sticky="w")
            if kind == "choice":
                var = tk.StringVar()
                widget = ttk.Combobox(page, textvariable=var, values=list(item["opts"].values()),
                                      state="disabled", width=15)
                widget.grid(row=r, column=1, sticky="w")
                widget.bind("<<ComboboxSelected>>", lambda e, i=ident: self.on_choose(i))
            else:
                var = tk.DoubleVar(value=item["lo"])
                widget = ttk.Scale(page, from_=item["lo"], to=item["hi"], variable=var, length=125,
                                   command=lambda v, i=ident: self.on_slide(i))
                widget.grid(row=r, column=1, sticky="w")
            widget.bind("<ButtonPress-1>", lambda e, i=ident: self.busy.add(i))
            widget.bind("<ButtonRelease-1>", lambda e, i=ident: self.on_slide_done(i))
            widget.bind("<KeyRelease>", lambda e, i=ident: self.on_slide_done(i))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(seq, lambda e: "break")        # the wheel must never change a setting
        row.update(ui=kind, var=var, widget=widget, lbl=lbl)
        self.rows[ident] = row
        self.enable(row, False)

    @staticmethod
    def enable(row, on):
        w = row["widget"]
        if row["ui"] == "choice":
            w.configure(state="readonly" if on else "disabled")
        else:
            w.state(["!disabled"] if on else ["disabled"])
        row["enabled"] = on

    def set_widget(self, item, raw):
        row = self.rows[item["id"]]
        kind = item["kind"]
        if kind == "toggle":
            row["var"].set(1 if raw == item["opts"][1] else 0)
            row["lbl"].configure(text=fn_text(item, raw))
        elif kind == "choice":
            row["var"].set(fn_text(item, raw))
            row["lbl"].configure(text="")
        else:
            try:
                row["var"].set(max(item["lo"], min(item["hi"], int(raw))))
            except ValueError:
                pass
            row["lbl"].configure(text=fn_text(item, raw))

    def unavailable(self, item, text):
        row = self.rows[item["id"]]
        self.shown.pop(item["id"], None)
        self.enable(row, False)
        row["lbl"].configure(text=text)

    def set_status(self, text):
        if self.status.get() != text:
            self.status.set(text)
            self.panel.fit_window()                   # the text may need more or fewer lines

    # ---- the page that is showing ------------------------------------------------------------------
    def page_items(self):
        try:
            index = self.pnb.index("current")
        except tk.TclError:
            index = 0
        return [f for f in FUNCTIONS if f["page"] == index]

    def on_page(self):
        for f in self.page_items():
            self.asked.pop(f["prefix"], None)         # read this page now
            self.since.pop(f["prefix"], None)
        self.last_refresh = 0.0

    def can_talk(self):
        radio = self.panel.radio
        return radio.units == "raw" and radio.connected

    def refresh(self):
        """Called often by the panel while this tab is showing."""
        now = time.monotonic()
        if now - self.last_refresh < 0.25:
            return
        self.last_refresh = now
        radio = self.panel.radio
        talking = self.can_talk()
        if talking != self.was_talking:               # (re)connected, or lost: start again
            self.was_talking = talking
            self.asked.clear()
            self.since.clear()
            self.shown.clear()
            self.pending.clear()
        if radio.units != "raw":
            self.set_status("The Function tab needs the Raw CAT connection. You are using Hamlib, "
                            "which cannot reach these functions.")
        elif not radio.connected:
            self.set_status("Not connected to the radio.")
        else:
            self.set_status("A change is written to the radio at once and read back. A function "
                            "is greyed out when the radio does not answer it in its present mode.")
        items = self.page_items()
        if not talking:
            for f in FUNCTIONS:                       # every page, not only the one that is showing
                self.unavailable(f, "")
            return
        due = [f for f in items if now - self.asked.get(f["prefix"], -1e9) >= self.READ_EVERY]
        due = [f for f in due if f["id"] not in self.busy][:3]    # a few at a time: the line is shared
        if due:
            radio.read_functions([f["read"] for f in due])
            for f in due:
                self.asked[f["prefix"]] = now
                self.since.setdefault(f["prefix"], now)
        vals, times = radio.fn_snapshot()
        for ident, (payload, when) in list(self.pending.items()):
            item = FN[ident]
            if times.get(item["prefix"], 0.0) > when:
                got = vals.get(item["prefix"])
                if got != payload:
                    self.panel.append_log(f"Function {item['label']}: the radio did not accept "
                                          f"{fn_text(item, payload)}; it says "
                                          f"{fn_text(item, got) if got else '?'}")
                    self.shown.pop(ident, None)       # put the control back to what the radio kept
                del self.pending[ident]
            elif now - when > 4.0:
                self.panel.append_log(f"Function {item['label']}: no answer from the radio")
                self.shown.pop(ident, None)
                del self.pending[ident]
        for f in items:
            ident, prefix = f["id"], f["prefix"]
            raw = vals.get(prefix)
            fresh = raw is not None and now - times.get(prefix, 0.0) < self.STALE_AFTER
            if not fresh:
                waiting = raw is None and now - self.since.get(prefix, -1e9) < 2.0
                self.unavailable(f, "reading..." if waiting else "not in this mode")
                continue
            self.since.pop(prefix, None)
            if ident in self.busy or ident in self.pending:
                continue
            row = self.rows[ident]
            if self.shown.get(ident) == raw and row["enabled"]:
                continue
            self.shown[ident] = raw
            self.set_widget(f, raw)
            self.enable(row, True)

    # ---- writing -------------------------------------------------------------------------------------
    def restore(self, ident):
        self.shown.pop(ident, None)                   # draw what the radio says again
        self.busy.discard(ident)

    def commit(self, item, payload):
        p, ident = self.panel, item["id"]
        if not self.can_talk():
            messagebox.showinfo("Function", "The Function tab needs the Raw CAT connection to the "
                                            "radio.")
            return self.restore(ident)
        if item["rx"] and p.nr_cal.active:
            messagebox.showinfo("Function", "Not while the noise calibration is running: it would "
                                            "measure the wrong noise. Press Cancel on the Radio tab "
                                            "first.")
            return self.restore(ident)
        if self.shown.get(ident) == payload:
            return
        turning_on = item["kind"] != "toggle" or payload == item["opts"][1]
        if item["warn"] and turning_on and not messagebox.askokcancel(
                item["label"], item["warn"] + "\n\nChange it anyway?"):
            return self.restore(ident)
        p.radio.write_function(f"{item['prefix']}{payload};", item["read"])
        self.pending[ident] = (payload, time.monotonic())
        p.append_log(f"Function {item['label']} set to {fn_text(item, payload)}")
        if item["rx"] and p.nr is not None and p.nr.calibrated:
            p.append_log("The receiver changed, so the noise calibration may no longer match: "
                         "press Auto-calibrate again for the best result.")

    def on_toggle(self, ident):
        item = FN[ident]
        off, on = item["opts"]
        self.commit(item, on if self.rows[ident]["var"].get() else off)

    def on_choose(self, ident):
        item = FN[ident]
        label = self.rows[ident]["var"].get()
        key = next((k for k, v in item["opts"].items() if v == label), None)
        if key is None:
            return self.restore(ident)
        self.commit(item, key)

    @staticmethod
    def quantize(item, value):
        value = item["lo"] + round((float(value) - item["lo"]) / item["step"]) * item["step"]
        return int(max(item["lo"], min(item["hi"], value)))

    def on_slide(self, ident):
        item, row = FN[ident], self.rows[ident]
        row["lbl"].configure(text=item["fmt"](self.quantize(item, row["var"].get())))

    def on_slide_done(self, ident):
        self.busy.discard(ident)
        item = FN[ident]
        value = self.quantize(item, self.rows[ident]["var"].get())
        self.commit(item, f"{value:0{item['width']}d}")


class FilterTab(ttk.Frame):
    """The receive audio filter (RxAudioFilter): a low cut and a high cut for each kind of mode, used on the audio you
    listen to (never on the cable that FreeDV or WSJT-X reads). The settings for the radio's present mode are used,
    and they change by themselves when the mode changes. The mouse wheel never moves a slider."""

    def __init__(self, parent, panel):
        super().__init__(parent, padding=(6, 4))
        self.panel = panel
        saved = panel.cfg.get("rx_filters")
        saved = saved if isinstance(saved, dict) else {}
        self.rows = {}
        self.current = "?"                    # the group in effect ("?" until the first look at the mode)
        self.status = tk.StringVar()
        ttk.Label(self, wraplength=430, justify="left", foreground="#666666", text=(
            "A band-pass filter on the audio you hear (not on the cable that FreeDV or WSJT-X reads). "
            "It follows the radio's mode.")).grid(row=0, column=0, columnspan=6, sticky="w", pady=(0, 6))
        for col, text in ((0, "Mode"), (1, "On"), (2, "Low cut"), (4, "High cut")):
            ttk.Label(self, text=text).grid(row=1, column=col, sticky="w", padx=(0, 4))
        for i, (name, _modes, (on, low, high), lr, hr) in enumerate(FILTER_GROUPS):
            sv = saved.get(name) if isinstance(saved.get(name), dict) else {}
            try:
                low, high, on = int(sv.get("low", low)), int(sv.get("high", high)), bool(sv.get("on", on))
            except (TypeError, ValueError):
                pass
            v = dict(on=tk.BooleanVar(value=on), low=tk.IntVar(value=max(lr[0], min(lr[1], low))),
                     high=tk.IntVar(value=max(hr[0], min(hr[1], high))), lr=lr, hr=hr)
            r = 2 + i
            v["name"] = ttk.Label(self, text=name, width=7)
            v["name"].grid(row=r, column=0, sticky="w")
            ttk.Checkbutton(self, variable=v["on"], command=lambda n=name: self.changed(n, None)).grid(row=r, column=1)
            for key, col, rng in (("low", 2, lr), ("high", 4, hr)):
                sc = ttk.Scale(self, from_=rng[0], to=rng[1], variable=v[key], length=120,
                               command=lambda _v, n=name, k=key: self.changed(n, k))
                sc.grid(row=r, column=col, sticky="w", pady=1)
                for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                    sc.bind(seq, lambda e: "break")              # the wheel must never change a setting
                sc.bind("<ButtonRelease-1>", lambda e: self.panel.save_cfg(), add="+")
                v[key + "_lbl"] = ttk.Label(self, width=8)
                v[key + "_lbl"].grid(row=r, column=col + 1, sticky="w", padx=(4, 10))
            self.rows[name] = v
            self.show(name)
        bf = ttk.Frame(self)
        bf.grid(row=2 + len(FILTER_GROUPS), column=0, columnspan=6, sticky="w", pady=(6, 0))
        ttk.Button(bf, text="Defaults", style="Compact.TButton", command=self.defaults).grid(row=0, column=0)
        ttk.Label(self, textvariable=self.status, foreground="#333333", wraplength=430, justify="left").grid(
            row=3 + len(FILTER_GROUPS), column=0, columnspan=6, sticky="w", pady=(6, 0))
        self.refresh()

    @staticmethod
    def group_of(mode):
        for name, modes, *_rest in FILTER_GROUPS:
            if mode in modes:
                return name
        return None

    def values(self, name):
        v = self.rows[name]
        return bool(v["on"].get()), int(round(float(v["low"].get()))), int(round(float(v["high"].get())))

    def show(self, name):
        v = self.rows[name]
        _on, low, high = self.values(name)
        v["low_lbl"].configure(text="none" if low <= 20 else f"{low} Hz")
        v["high_lbl"].configure(text=f"{high / 1000:g} kHz" if high >= 2000 else f"{high} Hz")
        v["name"].configure(text=("\u25b8 " if name == self.current else "") + name)

    def changed(self, name, which):
        """A slider moved or the check box changed: round, keep the band at least FILTER_MIN_WIDTH wide (the slider
        that moved gives way), show it, and use it at once if it is the mode in effect."""
        v = self.rows[name]
        _on, low, high = self.values(name)
        low = int(round(low / 10.0)) * 10
        high = int(round(high / (50.0 if high >= 2000 else 10.0))) * (50 if high >= 2000 else 10)
        if which == "low" and low > high - FILTER_MIN_WIDTH:
            low = high - FILTER_MIN_WIDTH
        elif which == "high" and high < low + FILTER_MIN_WIDTH:
            high = low + FILTER_MIN_WIDTH
        v["low"].set(max(v["lr"][0], min(v["lr"][1], low)))
        v["high"].set(max(v["hr"][0], min(v["hr"][1], high)))
        self.show(name)
        if name == self.current:
            self.apply()
        if which is None:
            self.panel.save_cfg()

    def defaults(self):
        for name, _modes, (on, low, high), _lr, _hr in FILTER_GROUPS:
            v = self.rows[name]
            v["on"].set(on)
            v["low"].set(low)
            v["high"].set(high)
            self.show(name)
        self.apply()
        self.panel.save_cfg()

    def apply(self):
        """Give the filter the settings of the mode in effect (or let everything through), and say what it does."""
        name, rxf = self.current, getattr(self.panel, "rxf", None)
        on, low, high = self.values(name) if name in self.rows else (False, 0, 0)
        if rxf is not None:
            rxf.set_band(low, high, on)
        if not (HAVE_NUMPY and AUDIO_OK):
            text = "The filter needs numpy and the sounddevice package."
        elif name not in self.rows:
            text = "The radio's mode is not known yet: nothing is filtered."
        elif not on:
            text = f"{name}: off, everything is heard."
        else:
            text = f"{name}: {'no low cut' if low <= 20 else f'{low} Hz'} to {high} Hz."
        if rxf is None and HAVE_NUMPY and AUDIO_OK:
            text += " It works while the audio runs."
        self.status.set(text)

    def refresh(self, force=False):
        """Called every tick: follow the radio's mode."""
        group = self.group_of(self.panel.radio.snapshot().get("mode"))
        if group != self.current or force:
            old, self.current = self.current, group
            for n in (old, group):
                if n in self.rows:
                    self.show(n)
            self.apply()

    def settings(self):
        out = {}
        for name in self.rows:
            on, low, high = self.values(name)
            out[name] = dict(on=on, low=low, high=high)
        return out


class MeterBar(tk.Canvas):
    def __init__(self, master, width=430, height=7):
        super().__init__(master, width=width, height=height, highlightthickness=1,
                         highlightbackground="#888", background="#ececec")
        self.frac, self.peak, self.color = 0.0, None, BLUE
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, frac, color, peak=None):
        self.frac, self.color, self.peak = max(0.0, min(1.0, frac)), color, peak
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        self.create_rectangle(0, 0, w * self.frac, h, fill=self.color, width=0)
        for i in range(1, 10):
            x = w * i / 10
            self.create_line(x, h - 3, x, h, fill="#777")
        if self.peak is not None and self.peak > 0:
            x = min(w - 2, w * min(1.0, self.peak))
            self.create_line(x, 0, x, h, fill="#222", width=2)


class NoiseCalibrator:
    """Auto-calibrate for the noise reduction.

    It retunes VFO A to a quiet frequency beside the one you are on, listens to the noise there,
    teaches the noise reduction what that noise sounds like (and tunes the subtraction to the
    level and to how steady the noise is), and retunes to where you were.

    The radio is away from your frequency while it runs, so:
      * the speakers are silent, and PTT and Tune are refused until the radio is back;
      * anything unexpected (the audio stops, the mode changes, something keys the radio) first
        puts the radio back on your frequency, and only then ends;
      * if somebody else changes the frequency, or the connection is lost, it ends without
        touching the radio, because putting it "back" would then be the wrong thing to do.

    Candidates are tried nearest first. A frequency is taken as noise only if the audio there has no
    narrow line (a carrier, a whistle, a voice) and its power is steady (no speech, no static
    crashes, no fading). With nothing found it uses the least bad one and says so."""

    SETTLE = 1.2           # seconds to wait after a retune before listening (network, buffers, AGC)
    LISTEN = 1.5           # seconds to listen at each candidate frequency
    FINAL = 4.0            # seconds of noise to measure for the profile
    TUNE_WAIT = 3.0        # seconds for the radio to reach a frequency
    OFFSETS_KHZ = {"ssb": (3.75, -3.75, 6.25, -6.25, 8.75, -8.75),
                   "am": (10, -10, 15, -15, 20, -20),
                   "fm": (25, -25, 50, -50, 75, -75)}
    MAX_PEAK_DB, MAX_NONSTAT, SILENT_DBFS = 6.0, 2.5, -85.0
    COMMON_MIN = 3         # a line at the same pitch on this many frequencies belongs to the receiver
    SSB_MIN_APART = 3500   # Hz: nearer than this, the signal you are on is inside the audio passband

    def khz(self, hz):
        """An offset from the starting frequency, in kHz, as +3.75 or -6.25 (whole numbers without a tail)."""
        return f"{(hz - self.orig) / 1000:+.2f}".rstrip("0").rstrip(".")

    def candidates(self, orig, fam):
        """The frequencies to listen on, nearest first. For SSB-type modes they are 1.25 kHz away
        from the busy whole and half kilohertz (stations sit on round frequencies), counted on the
        absolute grid and not from where you happen to be tuned, and never nearer than 3.5 kHz."""
        out = []
        for k in self.OFFSETS_KHZ[fam]:
            hz = orig + int(round(1000 * k))
            if fam == "ssb":
                hz = 500 * round((hz - 250) / 500) + 250          # x.25 or x.75 kHz
                while abs(hz - orig) < self.SSB_MIN_APART:
                    hz += 500 if hz >= orig else -500
            if 30000 <= hz <= 470000000 and hz != orig and hz not in out:
                out.append(hz)
        return out

    def __init__(self, panel):
        self.p = panel
        self.active = False
        self.state = None

    @staticmethod
    def family(mode):
        if mode in ("AM", "AMN"):
            return "am"
        if mode in ("FM", "FMN", "FM-D"):
            return "fm"
        if mode == "C4FM":
            return None
        return "ssb"                       # SSB, CW, RTTY and the data modes

    def at(self, snap, hz):
        return snap.get("freq") is not None and abs(snap["freq"] - hz) < 5

    # ---- start and end ----------------------------------------------------------------------
    def start(self):
        p = self.p
        if self.active:
            return self.abort("cancelled by you")
        if not HAVE_NUMPY:
            return messagebox.showinfo("Noise reduction", "Noise reduction needs numpy: pip install numpy")
        if p.nr is None or not p.audio_running():
            return messagebox.showinfo("Noise reduction", "Start the audio first: the calibration listens "
                                                          "to the radio's audio.")
        if not p.radio.connected:
            return messagebox.showinfo("Noise reduction", "Connect to the radio first: the calibration "
                                                          "retunes it.")
        s = p.radio.snapshot()
        if s.get("freq") is None or s.get("mode") is None:
            return messagebox.showinfo("Noise reduction", "The radio's frequency and mode are not known yet.")
        if s.get("ptt") or p.ptt_down or s.get("tuning") or p.tune_deadline:
            return messagebox.showinfo("Noise reduction", "Not while the radio is transmitting or tuning.")
        fam = self.family(s["mode"])
        if fam is None:
            return messagebox.showinfo("Noise reduction", "C4FM is a digital mode, so noise reduction does "
                                                          "not apply.")
        self.orig, self.mode = s["freq"], s["mode"]
        self.cands = self.candidates(self.orig, fam)
        if not self.cands:
            return messagebox.showinfo("Noise reduction", "No frequency to listen on beside this one.")
        self.i, self.results, self.forced, self.uncertain = 0, [], False, False
        self.common = None                      # (pitch in Hz, on how many frequencies) of a receiver line
        self.wrong_since = None
        self.active = True
        p.nr.muted, p.nr.capture = True, None
        p.nr_btn.configure(text="Cancel")
        p.append_log(f"Noise calibration: looking for a quiet frequency beside "
                     f"{self.orig / 1e6:.6f} MHz (the speakers are silent, PTT and Tune are off until "
                     "it is done)")
        self.tune(self.cands[0], "settle")

    def tune(self, hz, then):
        self.target, self.state, self.after, self.t0 = hz, "tuning", then, time.monotonic()
        self.p.radio.set_freq("A", int(hz))
        self.say(f"Calibrating: tuning to {hz / 1e6:.3f} MHz ...")

    def say(self, text):
        self.p.nr_status.set(text)

    def restore(self, message):
        """Put the radio back on the frequency you were on, then finish."""
        self.message, self.state, self.t0, self.retried = message, "restoring", time.monotonic(), False
        self.p.nr.capture = None if self.p.nr else None
        self.p.radio.set_freq("A", int(self.orig))
        self.say("Calibrating: returning to your frequency ...")

    def done(self, message):
        p = self.p
        if p.nr is not None:
            p.nr.muted, p.nr.capture = False, None
        self.active, self.state = False, None
        p.nr_btn.configure(text="Auto-calibrate")
        p.nr_status.set(message)
        p.append_log("Noise calibration: " + message)

    def abort(self, reason, restore=True):
        if not self.active or self.state == "restoring":
            return
        radio = self.p.radio
        if restore and radio.connected and not self.at(radio.snapshot(), self.orig):
            self.restore(f"stopped ({reason}); the radio is back on {self.orig / 1e6:.6f} MHz")
        else:
            self.done(f"stopped ({reason})")

    # ---- the steps, called every 100 ms by the panel's tick ----------------------------------
    def step(self):
        if not self.active:
            return
        p, now = self.p, time.monotonic()
        s = p.radio.snapshot()
        if not p.radio.connected:
            return self.done("the connection to the radio was lost; the radio was left as it is")
        if self.state == "restoring":
            return self.step_restoring(s, now)
        if p.nr is None or not p.audio_running():
            return self.abort("the audio stopped")
        if s.get("ptt") or p.ptt_down:
            return self.abort("the radio is transmitting")
        if s.get("mode") != self.mode:
            return self.abort("the mode was changed")
        if self.state != "tuning" and not self.at(s, self.target):
            self.wrong_since = self.wrong_since or now
            if now - self.wrong_since > 1.5:
                return self.done("the frequency was changed by something else; the radio was left as it is")
        else:
            self.wrong_since = None
        nr = p.nr
        if self.state == "tuning":
            if self.at(s, self.target):
                self.state, self.t0 = "settle", now
            elif now - self.t0 > self.TUNE_WAIT:
                self.abort("the radio did not tune")
        elif self.state == "settle":
            if now - self.t0 >= self.SETTLE:
                nr.capture, self.s_samples, self.cap_start = [], [], now
                self.state = "final" if self.forced else "listen"
        elif self.state in ("listen", "final"):
            if s.get("s_raw") is not None:
                self.s_samples.append(s["s_raw"])
            self.say(f"Calibrating: listening at {self.khz(self.target)} kHz ...")
            if self.state == "listen" and now - self.cap_start >= self.LISTEN:
                self.evaluate()
            elif self.state == "final" and now - self.cap_start >= self.FINAL:
                self.finish_profile()

    def evaluate(self):
        p, nr = self.p, self.p.nr
        frames = list(nr.capture)
        feat = (nr.features(frames) if len(frames) >= 60 else
                dict(peak_db=99.0, peak_hz=0.0, excess=np.full(8, 99.0), lo=0, nonstat=99.0, dbfs=-120.0))
        silent = feat["dbfs"] < self.SILENT_DBFS
        ok = (not silent and feat["peak_db"] < self.MAX_PEAK_DB and feat["nonstat"] < self.MAX_NONSTAT)
        s_avg = (sum(self.s_samples) / len(self.s_samples)) if self.s_samples else None
        self.results.append(dict(hz=self.target, ok=ok, silent=silent, s=s_avg, **feat))
        what = ("no sound (is the squelch closed?)" if silent else "noise only" if ok else
                "not clear: " + ("a carrier or a tone" if feat["peak_db"] >= self.MAX_PEAK_DB
                                else "unsteady, speech or static"))
        p.append_log(f"Noise calibration: {self.khz(self.target)} kHz: {what} "
                     f"(line {feat['peak_db']:.0f} dB at {feat['peak_hz']:.0f} Hz, "
                     f"steadiness {feat['nonstat']:.1f}, "
                     f"level {feat['dbfs']:.0f} dBFS"
                     + (f", S-meter {s_avg:.0f}" if s_avg is not None else "") + ")")
        if ok:                                     # keep listening here: the same audio becomes the profile
            self.state = "final"
            return
        nr.capture = []
        if self.try_common():
            return
        self.i += 1
        if self.i < len(self.cands):
            return self.tune(self.cands[self.i], "settle")
        usable = [r for r in self.results if not r["silent"]]
        if not usable:
            return self.abort("there was no sound on any of the frequencies tried; open the squelch")
        best = min(usable, key=lambda r: r["peak_db"] + 2.0 * max(0.0, r["nonstat"] - self.MAX_NONSTAT))
        self.uncertain, self.forced = True, True
        p.append_log(f"Noise calibration: no clear frequency; using {self.khz(best['hz'])} kHz")
        self.tune(best["hz"], "settle")

    def try_common(self):
        """Is the line that spoils the frequencies the receiver's own? A signal changes pitch when the
        radio is retuned, so a line at the SAME pitch on three or more different frequencies cannot be
        one: it comes from the receiver or the audio path (a spur, a tone, hum). It is then treated as
        part of the noise: left out when judging a frequency, and left in the profile, where the noise
        reduction takes it out like the rest. Returns True when it has chosen a frequency."""
        p, nr = self.p, self.p.nr
        usable = [r for r in self.results if not r["silent"]]
        if len(usable) < self.COMMON_MIN:
            return False
        stack = np.stack([r["excess"] for r in usable])
        count = (stack >= self.MAX_PEAK_DB).sum(axis=0)
        hit = count >= self.COMMON_MIN
        if not hit.any():
            return False
        mask = np.convolve(hit.astype(int), np.ones(7, dtype=int), "same") > 0      # a few bins either side
        for r in usable:
            rest = r["excess"][~mask]
            r["peak_rest"] = float(rest.max()) if rest.size else 0.0
        clear = [r for r in usable if r["peak_rest"] < self.MAX_PEAK_DB and r["nonstat"] < self.MAX_NONSTAT]
        if not clear:
            return False
        best = clear[0]                                           # the nearest: they were tried in order
        strongest = int(np.argmax(np.where(mask, stack.mean(axis=0), -1e9)))
        pitch = (usable[0]["lo"] + strongest) * nr.rate / nr.n
        self.common, self.forced = (pitch, int(count[strongest])), True
        p.append_log(f"Noise calibration: the same steady line, near {pitch:.0f} Hz, is on "
                     f"{int(count[strongest])} different frequencies, so it comes from the receiver and "
                     f"not from a signal. It is treated as noise. Using {self.khz(best['hz'])} kHz")
        self.tune(best["hz"], "settle")
        return True

    def finish_profile(self):
        p, nr = self.p, self.p.nr
        frames = list(nr.capture)
        nr.capture = None
        if len(frames) < 150:
            return self.abort("too little audio arrived to measure the noise")
        info = nr.build_profile(frames)
        nr.enabled = True
        p.nr_on.set(True)
        steady = ("steady" if info["cond"] >= 0.9 else "fairly steady" if info["cond"] >= 0.7 else "unsteady")
        text = (f"calibrated at {self.khz(self.target)} kHz: noise {info['noise_dbfs']:.0f} dBFS, "
                f"{steady}"
                + (", level still changing" if abs(info["trend_db"]) > 3 else "")
                + (f", with a steady line near {self.common[0]:.0f} Hz that comes from the receiver, "
                   "so it is reduced too" if self.common else "")
                + (", NO CLEAR FREQUENCY, so it may include a signal" if self.uncertain else "")
                + f". Noise reduction is on, level {nr.level}.")
        p.append_log(f"Noise calibration: profile from {info['frames']} windows; steadiness "
                     f"{info['nonstat']:.2f}, variability {info['variability']:.2f}, trend "
                     f"{info['trend_db']:+.1f} dB, cautiousness {info['cond']:.2f}")
        self.restore(text)

    def step_restoring(self, s, now):
        if self.at(s, self.orig):
            return self.done(self.message)
        if now - self.t0 > 4.0 and not self.retried:
            self.retried = True
            self.p.radio.set_freq("A", int(self.orig))
        elif now - self.t0 > 9.0:
            self.done(f"WARNING: could not confirm that the radio is back on {self.orig / 1e6:.6f} MHz; "
                      "check its frequency")


class FreqDisplay(tk.Frame):
    """Nine-digit frequency readout (100 MHz down to 1 Hz).

    Click a digit to select it (it turns amber), then use the mouse wheel to change that digit.
    With the readout focused, Up/Down change the selected digit and Left/Right move the selection
    along the digits. on_change(hz) is called with the new frequency and returns True to accept it."""
    NDIG = 9
    SEL_BG = "#ffd966"

    def __init__(self, master, bg, on_change, font=("Helvetica", 26, "bold")):
        super().__init__(master, bg=bg, takefocus=True, highlightthickness=0)
        self.bg, self.on_change = bg, on_change
        self.value, self.sel, self.enabled = None, None, True
        self.digits, self.seps = [], []
        col = 0
        for i in range(self.NDIG):
            lb = tk.Label(self, text="-", font=font, bg=bg, padx=0, pady=0, width=1)
            lb.grid(row=0, column=col)
            lb.bind("<Button-1>", lambda e, i=i: self.select(i))
            self.digits.append(lb)
            col += 1
            if i in (2, 5):
                sp = tk.Label(self, text=".", font=font, bg=bg, padx=0, pady=0)
                sp.grid(row=0, column=col)
                self.seps.append(sp)
                col += 1
        for w in [self] + self.digits + self.seps:
            w.bind("<MouseWheel>", self._wheel)             # Windows and macOS
            w.bind("<Button-4>", self._wheel)               # Linux
            w.bind("<Button-5>", self._wheel)
        self.bind("<Up>", lambda e: self._step(+1))
        self.bind("<Down>", lambda e: self._step(-1))
        self.bind("<Left>", lambda e: self._move(-1))
        self.bind("<Right>", lambda e: self._move(+1))

    def set_value(self, hz):
        self.value = hz
        text = "-" * self.NDIG if hz is None else f"{hz:09d}"
        for i, lb in enumerate(self.digits):
            ch = text[i]
            if hz is not None and i < 2 and set(text[:i + 1]) == {"0"}:
                ch = " "                                    # no leading zeros before the MHz digit
            lb.configure(text=ch)

    def set_bg(self, bg):
        self.bg = bg
        self.configure(bg=bg)
        for w in self.seps:
            w.configure(bg=bg)
        self._paint()

    def select(self, pos):
        self.sel = pos
        self._paint()
        self.focus_set()

    def _paint(self):
        for i, lb in enumerate(self.digits):
            lb.configure(bg=self.SEL_BG if i == self.sel else self.bg)

    def _move(self, d):
        self.select(5 if self.sel is None else max(0, min(self.NDIG - 1, self.sel + d)))

    def _step(self, sign):
        if self.value is None or self.sel is None or not self.enabled:
            return
        new = self.value + sign * 10 ** (self.NDIG - 1 - self.sel)
        new = max(FREQ_MIN, min(FREQ_MAX, new))
        if new != self.value and self.on_change(new):
            self.set_value(new)

    def _wheel(self, event):
        if self.sel is None:                                # nothing selected yet: use the digit
            hovered = event.widget in self.digits           # under the pointer, else 1 kHz
            self.select(self.digits.index(event.widget) if hovered else 5)
        up = event.num == 4 or getattr(event, "delta", 0) > 0
        self._step(+1 if up else -1)


class RadioRef:
    """The panel's radio, looked up each time it is used: the panel makes a new radio object when
    the connection type changes, and the TCI server must always talk to the current one."""

    def __init__(self, panel):
        self._panel = panel

    def __getattr__(self, name):
        return getattr(self._panel.radio, name)


class TciHost:
    """What ft991tci.py needs from the panel's audio engine and meters. Its methods run on the
    TCI server's own threads, so nothing here touches Tk: it uses the audio Node and values that
    the panel's own tick stores."""

    def __init__(self, panel):
        self.p = panel

    def _node(self):
        return self.p.audio_node

    @property
    def rate(self):
        n = self._node()
        return int(n.args.rate) if n is not None else 48000

    @property
    def frame(self):
        n = self._node()
        return int(n.bs) if n is not None else 480

    def tx_begin(self):
        n = self._node()
        if n is None:
            return ("the panel's audio is not running (start it on the Audio tab; a local sound card is "
                    "not supported for TCI yet)")
        if n.args.rx_only:
            return "the panel's audio is listen-only, so it has no way to send audio to the radio"
        n.tci_flush()
        n.ext_tx = True                      # the microphone and the cable stop here
        return ""

    def tx_end(self):
        n = self._node()
        if n is not None:
            n.ext_tx = False
            n.tci_flush()

    def _bw_family(self):
        r = self.p.radio
        s = r.snapshot()
        known = r.can_bw and r.connected and s["bw_idx"] is not None and s["narrow"] is not None
        return (bw_family(s["mode"], s["data_mode"]) if known else None), s

    def bandwidth(self):
        fam, s = self._bw_family()
        return bw_hz(fam, s["narrow"], s["bw_idx"]) if fam else None

    def set_bandwidth(self, hz):
        """The nearest width that the radio has in this mode."""
        fam, s = self._bw_family()
        if fam is None:
            return None
        hz = min(bw_steps(fam), key=lambda w: abs(w - hz))
        narrow, idx = bw_plan(fam, hz, bool(s["narrow"]))
        self.p.radio.set_bandwidth(narrow, idx, narrow != bool(s["narrow"]))
        self.p.logq.put(f"TCI: bandwidth -> {hz} Hz")
        return hz

    def tx_push(self, pcm):
        n = self._node()
        if n is not None and n.ext_tx:
            n.txq.put(pcm)

    def tx_backlog(self):
        n = self._node()
        return n.txq.qsize() if n is not None else 0

    def tx_ok(self):
        return self._node() is not None

    def meters(self):
        return self.p.tci_meter

    def s_dbm(self):
        return self.p.s_meter_dbm()

    def operator_keying(self):
        p = self.p
        s = p.radio.snapshot()
        if p.ptt_down or s.get("tuning") or p.tune_deadline or p.nr_cal.active:
            return True
        kb = getattr(getattr(p, "cw_window", None), "kb", None)
        if kb is not None:
            try:
                return bool(kb.sender.recently(1.0) or kb.link.waiting)
            except Exception:
                pass
        return False


class Panel:
    def __init__(self, root, args):
        self.root = root
        root.title(f"{APP_NAME} {__version__}")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.cfg = load_cfg()
        self.logq = queue.SimpleQueue()
        self.backend = args.backend or self.cfg.get("backend", "hamlib")
        if self.backend not in ("hamlib", "cat"):
            self.backend = "hamlib"
        # correction points are kept separately: Hamlib's watts and the raw CAT scale differ
        self.cal_sets = {
            "hamlib": {"po": [tuple(p) for p in self.cfg.get("cal_po", [])],
                       "swr": [tuple(p) for p in self.cfg.get("cal_swr", [])]},
            "cat": {"po": [tuple(p) for p in self.cfg.get("cal_po_raw", [])],
                    "swr": [tuple(p) for p in self.cfg.get("cal_swr_raw", [])]}}
        self.ports = {"hamlib": str(self.cfg.get("port_hamlib", self.cfg.get("port", 4532))),
                      "cat": str(self.cfg.get("port_cat", ""))}
        if args.port:
            self.ports[self.backend] = str(args.port)
        self.radio = self.make_radio()
        self.cal = self.cal_sets[self.backend]
        self.host = tk.StringVar(value=args.host or self.cfg.get("host", ""))
        self.port = tk.StringVar(value=self.ports[self.backend])
        self.backend_var = tk.StringVar(
            value=next(k for k, v in BACKENDS.items() if v == self.backend))
        self.freq_hold = {}           # VFO -> (Hz you just set, show it until this time)
        self._pending_freq, self._freq_job = {}, {}
        self._bw_family, self._bw_steps, self._bw_updating = None, [], False
        self.bw_hold_until, self._bw_job, self._bw_target = 0.0, None, None
        self.agc_hold_until = 0.0
        self.ptt_down, self._ptt_job, self._ptt_auto_mic = False, None, False
        self.s9_calibrated = isinstance(self.cfg.get("s9_raw"), int)
        self.s9_raw = self.cfg["s9_raw"] if self.s9_calibrated else S9_DEFAULT_RAW
        self.show_cal = bool(self.cfg.get("show_cal", False))
        self.show_delay = bool(self.cfg.get("show_delay", False))
        try:
            jit = max(20, min(1000, int(self.cfg.get("audio_jitter", 110))))
        except (TypeError, ValueError):
            jit = 110
        self.audio_jitter = tk.StringVar(value=str(jit))          # the receive buffer, in ms: changed live from the Radio tab
        self.jit_val = tk.IntVar(value=min(800, jit))
        lat = self.cfg.get("audio_latency", "High")
        self.audio_latency = tk.StringVar(value=lat if lat in LATENCY_CHOICES else "High")     # the sound device's own buffer
        self.delay_txt = tk.StringVar(value="Audio is not running.")
        self.latency_pending = False                              # the buffer was changed while audio runs: waits for a restart
        self.drop_hist = collections.deque()                      # (time, underruns), to say how many dropouts in the last minute
        self.log_hidden = bool(self.cfg.get("log_hidden", False))
        self._tick_errors = set()                # errors in the periodic update already reported
        self.band_var = tk.StringVar(value="Band")
        self.band_hold = None                    # (band, until): wait for the radio to follow a pick
        self.band_mem = {}                       # band -> [frequency, mode] last used on it
        saved = self.cfg.get("band_memory")
        for name, v in (saved.items() if isinstance(saved, dict) else ()):
            try:
                if name in BAND_BY_NAME and band_of(int(v[0])) == name and str(v[1]) in LABEL_OF:
                    self.band_mem[name] = [int(v[0]), str(v[1])]
            except (TypeError, ValueError, IndexError, KeyError):
                pass                             # a damaged entry is just forgotten
        self._vfo_shown = None
        self.status = tk.StringVar(value="Not connected")
        self.mode_var = tk.StringVar()
        self.power_var = tk.StringVar()
        self.po_peak, self.po_peak_t = 0.0, 0.0
        self.cw_live_until = 0.0         # while keying CW: show the meters as live (the window sets this)
        self.meter_hold = {}
        self._atu_led_color = None
        self.band_hf = True
        self.pending_power = (None, 0.0)
        self.pending_mode = (None, 0.0)
        self.tune_deadline = 0.0
        self.build()
        self.apply_geometry()
        self.tick()
        if args.host:
            self.toggle_connect()
        elif self.cfg.get("auto_connect", True) and self.host.get().strip() and str(self.port.get()).strip().isdigit():
            self.append_log(f"Auto-connect: the radio at {self.host.get().strip()}:{self.port.get().strip()}")
            self.toggle_connect()
        self._auto_audio_id = self.root.after(2500, self.auto_audio)

    # ---- layout -------------------------------------------------------------------
    def build(self):
        """A narrow layout (about 450 px wide): short rows, small digits, compact meters."""
        r = self.root
        r.columnconfigure(0, weight=1)
        r.rowconfigure(0, weight=1)
        # Mic level and Volume are software gains on this computer, shown on both tabs
        self.a_rx_pct = int(self.cfg.get("audio_rx_pct", 100))
        self.a_tx_pct = int(self.cfg.get("audio_tx_pct", 100))
        self.rx_var, self.tx_var = tk.IntVar(value=self.a_rx_pct), tk.IntVar(value=self.a_tx_pct)
        self.a_rx_lbl = tk.StringVar(value=f"{self.a_rx_pct}%")
        self.a_tx_lbl = tk.StringVar(value=f"{self.a_tx_pct}%")
        outer = ttk.Frame(r, padding=6)
        outer.grid(sticky="nsew")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)             # the log takes whatever room is left
        self.nb = ttk.Notebook(outer)               # tabs: Radio, Audio, Function, Menu
        self.nb.grid(row=0, column=0, sticky="ew")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.fit_window(shrink=True))
        main = ttk.Frame(self.nb, padding=6)
        main.columnconfigure(0, weight=1)
        self.nb.add(main, text="Radio")
        audio_tab = ttk.Frame(self.nb, padding=6)
        audio_tab.columnconfigure(1, weight=1)
        self.nb.add(audio_tab, text="Audio")
        self.build_audio(audio_tab)
        self.filter_tab = FilterTab(self.nb, self)
        self.nb.add(self.filter_tab, text="Filter")

        # ---- connection: two short rows
        f = ttk.Frame(main)
        f.grid(row=0, column=0, sticky="ew")
        ttk.Label(f, text="Host:").grid(row=0, column=0)
        self.host_e = ttk.Entry(f, textvariable=self.host, width=15)
        self.host_e.grid(row=0, column=1, padx=3)
        ttk.Label(f, text="Port:").grid(row=0, column=2)
        self.port_e = ttk.Entry(f, textvariable=self.port, width=6)
        self.port_e.grid(row=0, column=3, padx=3)
        self.conn_btn = ttk.Button(f, text="Connect", width=10, command=self.toggle_connect)
        self.conn_btn.grid(row=0, column=4, padx=3)
        self.backend_cb = ttk.Combobox(f, textvariable=self.backend_var, values=list(BACKENDS),
                                       width=18, state="readonly")
        self.backend_cb.grid(row=1, column=0, columnspan=3, sticky="w", pady=(3, 0))
        self.backend_cb.bind("<<ComboboxSelected>>", self.on_backend)
        self.status_lbl = ttk.Label(f, textvariable=self.status,
                                    font=("TkDefaultFont", 10, "bold"))
        self.status_lbl.grid(row=1, column=3, columnspan=2, sticky="w", padx=6, pady=(3, 0))

        # ---- VFO A and B, RX/TX state, and the typed frequency entry
        f = ttk.Frame(main)
        f.grid(row=1, column=0, sticky="ew", pady=(8, 2))
        f.columnconfigure(2, weight=1)
        self.vfo_frames = {}
        self.vfo_normal_bg = self.root.cget("bg")
        for col, which in enumerate(("A", "B")):
            fr = tk.Frame(f, bg=self.vfo_normal_bg, padx=6, pady=2,
                          cursor="hand2" if which == "B" else "")
            fr.grid(row=0, column=col, padx=(0, 6), sticky="w")
            cap = tk.Label(fr, text="VFO " + which, font=("Helvetica", 9),
                           bg=self.vfo_normal_bg, fg="#555555")
            cap.grid(row=0, column=0, sticky="w")
            val = FreqDisplay(fr, self.vfo_normal_bg,
                              lambda hz, v=which: self.on_freq_change(v, hz), font=VFO_FONT)
            val.grid(row=1, column=0, sticky="w")
            for w in (fr, cap):                    # the area around the digits: click B to swap
                w.bind("<Button-1>", lambda e, v=which: self.on_vfo_click(v))
            self.vfo_frames[which] = (fr, cap, val)
        self.state_lbl = tk.Label(f, text="--", width=6, font=("Helvetica", 13, "bold"),
                                  fg="white", bg=GREY)
        self.state_lbl.grid(row=0, column=2, padx=4, sticky="e")
        ef = ttk.Frame(f)
        ef.grid(row=1, column=0, columnspan=3, sticky="w", pady=(3, 0))
        self.band_cb = ttk.Combobox(ef, textvariable=self.band_var, width=5, state="readonly",
                                    values=[b[0] for b in BANDS])
        self.band_cb.grid(row=0, column=0, padx=(0, 6))
        self.band_cb.bind("<<ComboboxSelected>>", self.on_band)
        ttk.Label(ef, text="Go to:").grid(row=0, column=1)
        self.entry_var = tk.StringVar()
        self.freq_entry = ttk.Entry(ef, textvariable=self.entry_var, width=11)
        self.freq_entry.grid(row=0, column=2, padx=3)
        self.freq_entry.bind("<Return>", lambda e: self.on_freq_entry("A"))
        ttk.Button(ef, text="Set A", width=5, command=lambda: self.on_freq_entry("A")).grid(
            row=0, column=3, padx=1)
        ttk.Button(ef, text="Set B", width=5, command=lambda: self.on_freq_entry("B")).grid(
            row=0, column=4, padx=1)
        ttk.Label(ef, text="Type a frequency: 14.074  7074k  145.5m", foreground="#666666").grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(1, 0))

        # ---- push to talk, just above the log and so on every tab: click once to transmit,
        #      click again to stop (the space bar does too)
        self.ptt_lbl = tk.Label(outer, text=PTT_IDLE_TEXT, relief="raised", bd=3,
                                padx=6, pady=7, font=("Helvetica", 13, "bold"), fg="#999999",
                                bg=self.vfo_normal_bg)
        self.ptt_lbl.grid(row=1, column=0, sticky="ew", pady=(6, 2))
        self.ptt_lbl.bind("<ButtonPress-1>", self.ptt_toggle)
        self.bind_space_ptt()
        r.bind("<FocusOut>", self.on_focus_out)

        # ---- controls: mode, C4FM, power on the first row; ATU, tune, split, radio power below
        f = ttk.Frame(main)
        f.grid(row=2, column=0, sticky="ew", pady=4)
        ttk.Label(f, text="Mode:").grid(row=0, column=0)
        self.mode_cb = ttk.Combobox(f, textvariable=self.mode_var, width=8, state="readonly",
                                    values=[label for label, _ in MODES])
        self.mode_cb.grid(row=0, column=1, padx=3)
        self.mode_cb.bind("<<ComboboxSelected>>", self.on_mode)
        self.c4fm_btn = ttk.Button(f, text="C4FM: --", width=9, command=self.on_c4fm)
        self.c4fm_btn.grid(row=0, column=2, padx=(0, 8))
        ttk.Label(f, text="Power:").grid(row=0, column=3)
        self.power_cb = ttk.Combobox(f, textvariable=self.power_var, width=6, state="readonly",
                                     values=[f"{p} W" for p in POWERS_HF])
        self.power_cb.grid(row=0, column=4, padx=3)
        self.power_cb.bind("<<ComboboxSelected>>", self.on_power)
        g = ttk.Frame(f)
        g.grid(row=1, column=0, columnspan=5, sticky="w", pady=(4, 0))
        # ttk buttons are at least 11 characters wide unless told otherwise; width=0 means "as wide
        # as the label"
        ttk.Style().configure("Compact.TButton", padding=(5, 1), width=0)
        # a light for the antenna tuner: green when it is off, yellow when it is in line
        self.atu_led = tk.Canvas(g, width=16, height=16, highlightthickness=0)
        self.atu_led.grid(row=0, column=0, padx=(0, 3))
        self.atu_dot = self.atu_led.create_oval(2, 2, 14, 14, fill=GREY, outline="#555")
        self.tuner_btn = ttk.Button(g, text="ATU", style="Compact.TButton", command=self.on_tuner)
        self.tuner_btn.grid(row=0, column=1, padx=(0, 3))
        self.tune_btn = ttk.Button(g, text="Tune", style="Compact.TButton", command=self.on_tune)
        self.tune_btn.grid(row=0, column=2, padx=2)
        self.split_btn = ttk.Button(g, text="Split: --", style="Compact.TButton",
                                    command=self.on_split)
        self.split_btn.grid(row=0, column=3, padx=2)
        self.pon_btn = ttk.Button(g, text="Power on", style="Compact.TButton",
                                  command=lambda: self.on_power_switch(True))
        self.pon_btn.grid(row=0, column=4, padx=(8, 2))
        self.poff_btn = ttk.Button(g, text="Power off", style="Compact.TButton",
                                   command=lambda: self.on_power_switch(False))
        self.poff_btn.grid(row=0, column=5, padx=2)

        # ---- bandwidth
        bf = ttk.Frame(main)
        bf.grid(row=3, column=0, sticky="ew", pady=(0, 2))
        bf.columnconfigure(1, weight=1)
        ttk.Label(bf, text="Width:").grid(row=0, column=0, padx=(0, 6))
        self.bw_scale = ttk.Scale(bf, from_=0, to=20, orient="horizontal",
                                  command=self.on_bw_slide)
        self.bw_scale.grid(row=0, column=1, sticky="ew")
        self.bw_label = tk.StringVar(value="--")
        ttk.Label(bf, textvariable=self.bw_label, width=10).grid(row=0, column=2, padx=4)
        self.bw_scale.state(["disabled"])
        ttk.Label(bf, text="AGC:").grid(row=0, column=3, padx=(4, 0))
        self.agc_var = tk.StringVar()
        self.agc_cb = ttk.Combobox(bf, textvariable=self.agc_var, width=5, state="disabled",
                                   values=list(CatRadio.AGC_SET))
        self.agc_cb.grid(row=0, column=4, padx=(3, 0))
        self.agc_cb.bind("<<ComboboxSelected>>", self.on_agc)
        ttk.Label(bf, text="Mic level:").grid(row=1, column=0, padx=(0, 6), sticky="w")
        self.r_tx_scale = ttk.Scale(bf, from_=0, to=200, orient="horizontal",
                                    variable=self.tx_var, command=self.on_audio_tx_slide)
        self.r_tx_scale.grid(row=1, column=1, sticky="ew")
        ttk.Label(bf, textvariable=self.a_tx_lbl, width=6).grid(row=1, column=2, padx=6, sticky="w")
        ttk.Label(bf, text="Volume:").grid(row=2, column=0, padx=(0, 6), sticky="w")
        self.r_rx_scale = ttk.Scale(bf, from_=0, to=200, orient="horizontal",
                                    variable=self.rx_var, command=self.on_audio_rx_slide)
        self.r_rx_scale.grid(row=2, column=1, sticky="ew")
        ttk.Label(bf, textvariable=self.a_rx_lbl, width=6).grid(row=2, column=2, padx=6, sticky="w")
        if not AUDIO_OK:                    # no sound library: the level sliders have nothing to do
            self.r_tx_scale.state(["disabled"])
            self.r_rx_scale.state(["disabled"])
            self.a_tx_lbl.set("no audio")
            self.a_rx_lbl.set("no audio")

        # ---- noise reduction: below the ATU and the sliders, above the meters
        self.build_nr(main, row=4)

        # ---- meters
        m = ttk.LabelFrame(main, text="Meters", padding=(6, 3))
        m.grid(row=5, column=0, sticky="ew", pady=4)
        m.columnconfigure(1, weight=1)
        self.bars, self.texts = {}, {}
        for i, (key, label) in enumerate((("s", "S meter"), ("po", "Power"),
                                          ("swr", "SWR"), ("alc", "ALC"))):
            ttk.Label(m, text=label + ":").grid(row=i, column=0, sticky="e", pady=0)
            bar = MeterBar(m, width=170)
            bar.grid(row=i, column=1, sticky="ew", padx=6)
            txt = tk.StringVar(value="--")
            ttk.Label(m, textvariable=txt, width=17).grid(row=i, column=2, sticky="w")
            self.bars[key], self.texts[key] = bar, txt
        # the same two level meters as on the Audio tab: audio from the radio, and your microphone
        ttk.Label(m, text="Audio in:").grid(row=4, column=0, sticky="e", pady=0)
        self.r_rx_bar = MeterBar(m, width=170)
        self.r_rx_bar.grid(row=4, column=1, sticky="ew", padx=6)
        ttk.Label(m, text="Mic:").grid(row=5, column=0, sticky="e", pady=0)
        self.r_tx_bar = MeterBar(m, width=170)
        self.r_tx_bar.grid(row=5, column=1, sticky="ew", padx=6)
        # calibration: a small toggle; its buttons appear on the line below when wanted
        self.cal_toggle = ttk.Button(m, text="Calibration", width=12, command=self.toggle_cal)
        self.cal_toggle.grid(row=6, column=0, columnspan=2, sticky="w", pady=(3, 0))
        b = ttk.Frame(m)
        self.cal_frame = b
        b.grid(row=7, column=0, columnspan=3, sticky="w", pady=(3, 0))
        ttk.Button(b, text="Cal PO", width=7, command=lambda: self.calibrate("po")).grid(
            row=0, column=0, padx=1)
        ttk.Button(b, text="Cal SWR", width=7, command=lambda: self.calibrate("swr")).grid(
            row=0, column=1, padx=1)
        ttk.Button(b, text="Cal S9", width=7, command=self.calibrate_s9).grid(
            row=0, column=2, padx=1)
        ttk.Button(b, text="Clear", width=6, command=self.clear_cal).grid(
            row=0, column=3, padx=1)
        self.cal_txt = tk.StringVar()
        ttk.Label(b, textvariable=self.cal_txt).grid(row=1, column=0, columnspan=4,
                                                      sticky="w", pady=(2, 0))
        self.apply_cal_visibility()
        # audio delay: choppy or dropping out? Raise the jitter. Too much delay? Lower it. Hidden until wanted.
        if AUDIO_OK:
            self.delay_toggle = ttk.Button(m, text="Audio delay", width=14, command=self.toggle_delay)
            self.delay_toggle.grid(row=6, column=2, sticky="e", pady=(3, 0))
            d = ttk.Frame(m)
            self.delay_frame = d
            d.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(3, 0))
            ttk.Label(d, text="Jitter:").grid(row=0, column=0, sticky="e")
            self.jit_scale = ttk.Scale(d, from_=20, to=800, variable=self.jit_val, length=190,
                                       command=self.on_jitter_slide)
            self.jit_scale.grid(row=0, column=1, padx=6)
            self.jit_scale.bind("<ButtonRelease-1>", self.apply_jitter)
            self.jit_scale.bind("<KeyRelease>", self.apply_jitter)
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.jit_scale.bind(seq, lambda e: "break")           # the wheel must never change a setting
            self.jit_lbl = ttk.Label(d, text="", width=8)
            self.jit_lbl.grid(row=0, column=2, sticky="w")
            ttk.Label(d, text="Buffer:").grid(row=1, column=0, sticky="e", pady=(2, 0))
            self.r_lat_cb = ttk.Combobox(d, textvariable=self.audio_latency, values=LATENCY_CHOICES, width=8,
                                         state="readonly")
            self.r_lat_cb.grid(row=1, column=1, sticky="w", padx=6, pady=(2, 0))
            self.r_lat_cb.bind("<<ComboboxSelected>>", self.on_latency_changed)
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.r_lat_cb.bind(seq, lambda e: "break")
            self.restart_btn = ttk.Button(d, text="Restart audio", width=14, command=self.restart_audio)
            self.restart_btn.grid(row=1, column=2, sticky="w", pady=(2, 0))
            ttk.Label(d, textvariable=self.delay_txt, foreground="#555555", wraplength=420,
                      justify="left").grid(row=2, column=0, columnspan=3, sticky="w", pady=(3, 0))
            ttk.Label(d, foreground="#777777", text="Choppy? Raise the jitter. Too much delay? Lower it.").grid(
                row=3, column=0, columnspan=3, sticky="w", pady=(1, 0))
            self.jit_lbl.configure(text=f"{self.audio_jitter.get()} ms")     # (only the label: the saved value stays as it is)
            self.apply_delay_visibility()

        # ---- log, with a button to hide it
        lh = ttk.Frame(outer)
        lh.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        lh.columnconfigure(0, weight=1)
        ttk.Label(lh, text="Log").grid(row=0, column=0, sticky="w")
        self.cw_btn = ttk.Button(lh, text="CW window", style="Compact.TButton",
                                 command=self.toggle_cw_window)
        self.cw_btn.grid(row=0, column=1, sticky="e", padx=(0, 4))
        self.log_btn = ttk.Button(lh, text="Hide log", style="Compact.TButton",
                                  command=self.toggle_log)
        self.log_btn.grid(row=0, column=2, sticky="e")
        box = ttk.Frame(outer)
        self.log_box = box
        box.grid(row=3, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.log = tk.Text(box, height=5, width=32, state="disabled", wrap="word")
        self.log.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(box, command=self.log.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=sb.set)
        self.update_cal_text()
        self.function_tab = FunctionTab(self.nb, self)
        self.nb.add(self.function_tab, text="Function")
        self.settings_tab = SettingsTab(self.nb, self)
        self.nb.add(self.settings_tab, text="Menu")
        self.cw_window = CwWindow(self)
        self.apply_log_visibility()

    def build_nr(self, parent, row):
        """The noise reduction controls (spectral subtraction on the audio you listen to), on the
        Radio tab: a check box, the level, and the automatic calibration."""
        ttk.Style().configure("Compact.TButton", padding=(5, 1), width=0)
        nrf = ttk.Frame(parent)
        nrf.grid(row=row, column=0, sticky="ew", pady=(2, 0))
        self.nr_chk = ttk.Checkbutton(nrf, text="Noise reduction", variable=self.nr_on,
                                      command=self.on_nr_toggle)
        self.nr_chk.grid(row=0, column=0)
        ttk.Label(nrf, text="Level").grid(row=0, column=1, padx=(10, 3))
        self.nr_cb = ttk.Combobox(nrf, textvariable=self.nr_level, state="readonly", width=3,
                                  values=[str(n) for n in NR_LEVELS])
        self.nr_cb.grid(row=0, column=2)
        self.nr_cb.bind("<<ComboboxSelected>>", lambda e: self.on_nr_level())
        self.nr_btn = ttk.Button(nrf, text="Auto-calibrate", style="Compact.TButton",
                                 command=self.nr_cal.start)
        self.nr_btn.grid(row=0, column=3, padx=(12, 0))
        ttk.Label(nrf, textvariable=self.nr_status, foreground="#666666", wraplength=420,
                  justify="left").grid(row=1, column=0, columnspan=4, sticky="w", pady=(1, 0))
        if not (HAVE_NUMPY and AUDIO_OK):               # nothing to work on, or nothing to do it with
            for w in (self.nr_chk, self.nr_cb, self.nr_btn):
                w.configure(state="disabled")
        self.refresh_nr_status()

    def toggle_cw_window(self):
        self.cw_window.toggle()

    # ---- the log can be hidden -----------------------------------------------------------
    def toggle_log(self):
        self.log_hidden = not self.log_hidden
        self.apply_log_visibility()
        self.fit_window(shrink=True)

    def apply_log_visibility(self):
        """Show or hide the log. It keeps collecting messages while hidden, and the Copy report
        button still includes them."""
        outer = self.log_box.master
        if self.log_hidden:
            self.log_box.grid_remove()
            outer.rowconfigure(3, weight=0)           # no empty space where the log was
            self.log_btn.configure(text="Show log")
        else:
            self.log_box.grid()
            outer.rowconfigure(3, weight=1)
            self.log_btn.configure(text="Hide log")

    # ---- the Band pull-down --------------------------------------------------------------
    def on_band(self, _event=None):
        """Go to a band: the last frequency and mode used on it, or its usual starting point the
        first time. This tunes VFO A, as the Set A button does."""
        name = self.band_var.get()
        band = BAND_BY_NAME.get(name)
        if not band:
            return
        _n, lo, hi, hz, ham = band
        last = self.band_mem.get(name)
        if last and lo <= last[0] <= hi:
            hz, ham = last
        if not self.on_freq_change("A", hz):          # it says why when it refuses
            self.band_hold = None
            self.update_band(self.radio.snapshot())   # put the pull-down back
            return
        self.band_hold = (name, time.time() + 1.5)
        self.vfo_frames["A"][2].set_value(hz)
        if ham in LABEL_OF:
            self.mode_var.set(LABEL_OF[ham])
            # the frequency goes out after a short pause (so that a burst of wheel clicks is one
            # command), and the mode must follow it, not run ahead of it
            self.root.after(160, lambda: self._band_mode(ham))
        self.append_log(f"Band {name}: VFO A -> {self.fmt_freq(hz)}, {LABEL_OF.get(ham, ham)}")

    def _band_mode(self, ham):
        if self.radio.connected and not self.radio.snapshot().get("ptt"):
            self.pending_mode = (ham, time.time())
            self.radio.set_mode(ham)

    def update_band(self, s):
        """Keep the pull-down showing the band the radio is on, and remember where it is on it."""
        hz = s.get("freq")
        name = band_of(hz) or "Band"
        if name != "Band" and s.get("mode") and not s.get("ptt") and not self.band_hold:
            self.band_mem[name] = [int(hz), s["mode"]]      # not while the radio is catching up
        if self.band_hold:
            held, until = self.band_hold
            if time.time() < until and name != held:
                return                                 # the radio has not followed the pick yet
            self.band_hold = None
        if self.band_var.get() != name:
            self.band_var.set(name)

    # ---- Audio tab: four endpoints, as in FreeDV's audio settings ------------------------
    HINT_REMOTE = ("Remote: the bridge on the server carries the radio's audio. A radio end set to "
                   "(direct) connects the network straight to your speakers or mic. A virtual "
                   "cable (BlackHole on a Mac, VB-Cable on Windows) connects through the cable, "
                   "which FreeDV can share. The server serves one client at a time.")
    HINT_LOCAL = ("Local: choose the radio's own sound card (its USB codec) for radio to "
                  "computer and computer to radio. Nothing goes over the network.")

    def build_audio(self, tab):
        self.audio_node, self.rx_router, self.tx_router = None, None, None
        self.a_tx_cable, self.mic_on, self.audio_ready = False, False, AUDIO_OK
        self.a_disp = {"rx": 0.0, "tx": 0.0}
        self.a_diag = {"net": 0, "cable": 0, "spk": 0}      # receive peaks over the last second
        self.a_txdiag = {"mic": 0, "sent": 0, "alc": 0.0, "tx": 0}   # transmit peaks, last second
        self.a_tick, self.a_was_linked = 0, False
        self.a_detail_text = ""
        self.nr, self.nr_cal = None, NoiseCalibrator(self)      # noise reduction (when the audio runs)
        self.rxf = None                                         # the receive audio filter (when the audio runs)
        self.nr_on = tk.BooleanVar(value=bool(self.cfg.get("nr_on", False)))   # shown on the Radio tab
        self.nr_level = tk.StringVar(value=str(int(self.cfg.get("nr_level", 8))))
        self.nr_status = tk.StringVar(value="")
        self.tci, self.tci_host, self.tci_meter = None, TciHost(self), (0.0, 1.0)
        self.tci_on = tk.BooleanVar(value=bool(self.cfg.get("tci_on", False)))
        self.tci_port = tk.StringVar(value=str(self.cfg.get("tci_port", TCI_PORT)))
        self.tci_level = tk.DoubleVar(value=float(self.cfg.get("tci_level", 50)))
        self.tci_status = tk.StringVar(value="Off")
        self._tci_next = 0.0
        if not AUDIO_OK:
            ttk.Label(tab, justify="left", wraplength=380, text=(
                "Audio streaming is not available:\n" + str(AUDIO_ERR) + "\n\nInstall the "
                "sounddevice package (pip install sounddevice). The rest of the panel works "
                "without it.")).grid(row=0, column=0, columnspan=3, sticky="w")
            return
        c = self.cfg
        adv = c.get("audio_adv", {})
        self.audio_mode = tk.StringVar(value=c.get("audio_mode", "remote"))
        self.audio_all_devices = tk.BooleanVar(value=bool(c.get("audio_all_devices", False)))
        self._reset_noted = set()
        self.audio_host = tk.StringVar(value=c.get("audio_host", ""))
        self.audio_port = tk.StringVar(value=str(c.get("audio_port", 5800)))
        self.audio_codec = tk.StringVar(value=c.get("audio_codec", "pcm"))
        self.audio_rate = tk.StringVar(value=str(adv.get("rate", 48000)))
        self.audio_frame = tk.StringVar(value=str(adv.get("frame", 10)))
        self.audio_pace = tk.BooleanVar(value=adv.get("pace", True))
        self.audio_stereo = tk.BooleanVar(value=adv.get("stereo", True))
        self.audio_bitrate = tk.StringVar(value=str(adv.get("bitrate", 64)))
        self.audio_bw = tk.StringVar(value=adv.get("bw", "narrow"))
        self.audio_signal = tk.StringVar(value=adv.get("signal", "music"))
        self.audio_fec = tk.BooleanVar(value=adv.get("fec", False))
        self.audio_loss = tk.StringVar(value=str(adv.get("loss", 5)))
        self.a_show_adv = bool(adv.get("show", False))
        self.a_radio_in, self.a_spk = tk.StringVar(), tk.StringVar()
        self.a_mic, self.a_radio_out = tk.StringVar(), tk.StringVar()
        dv = c.get("audio_devices", {})      # (name, api) lists, or "direct" / "none" / None
        self.a_want = {"radio_in": dv.get("radio_in"),
                       "speakers": dv.get("speakers", dv.get("out")),   # older settings used in/out
                       "mic": dv.get("mic", dv.get("in")),
                       "radio_out": dv.get("radio_out")}
        self.a_in_map, self.a_out_map, self.a_dup_map, self.a_key = {}, {}, {}, {}
        self.a_allowed = {"radio_in": set(), "radio_out": set()}
        self.audio_status = tk.StringVar(value="Stopped")
        self.a_hint = tk.StringVar()
        bold = ("TkDefaultFont", 10, "bold")

        mf = ttk.Frame(tab)
        mf.grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(mf, text="Radio:").grid(row=0, column=0)
        self.a_mode_rbs = [
            ttk.Radiobutton(mf, text="Remote (server)", variable=self.audio_mode,
                            value="remote", command=self.on_audio_mode),
            ttk.Radiobutton(mf, text="Local (sound card)", variable=self.audio_mode,
                            value="local", command=self.on_audio_mode)]
        self.a_mode_rbs[0].grid(row=0, column=1, padx=(8, 4))
        self.a_mode_rbs[1].grid(row=0, column=2, padx=4)
        f = ttk.Frame(tab)
        f.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        ttk.Label(f, text="Server:").grid(row=0, column=0)
        self.a_host_e = ttk.Entry(f, textvariable=self.audio_host, width=15)
        self.a_host_e.grid(row=0, column=1, padx=3)
        ttk.Label(f, text="UDP:").grid(row=0, column=2)
        self.a_port_e = ttk.Entry(f, textvariable=self.audio_port, width=6)
        self.a_port_e.grid(row=0, column=3, padx=3)
        self.a_btn = ttk.Button(f, text="Start audio", width=11, command=self.toggle_audio)
        self.a_btn.grid(row=0, column=4, padx=3)
        ttk.Label(tab, textvariable=self.a_hint, foreground="#666666", wraplength=380,
                  justify="left").grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 2))

        ttk.Label(tab, text="Receive", font=bold).grid(row=3, column=0, columnspan=3,
                                                       sticky="w", pady=(4, 0))
        ttk.Label(tab, text="Radio to computer:").grid(row=4, column=0, sticky="w")
        self.a_radio_in_cb = ttk.Combobox(tab, textvariable=self.a_radio_in, width=21,
                                          state="readonly")
        self.a_radio_in_cb.grid(row=4, column=1, sticky="ew", padx=4, pady=1)
        self.a_radio_in_cb.bind("<<ComboboxSelected>>", lambda e: self.on_audio_dev_pick("radio_in"))
        ttk.Label(tab, text="Computer to speaker:").grid(row=5, column=0, sticky="w")
        self.a_spk_cb = ttk.Combobox(tab, textvariable=self.a_spk, width=21, state="readonly")
        self.a_spk_cb.grid(row=5, column=1, sticky="ew", padx=4, pady=1)
        self.a_spk_cb.bind("<<ComboboxSelected>>", lambda e: self.on_audio_dev_pick("speakers"))
        ttk.Button(tab, text="Test", width=7, command=self.test_speakers).grid(row=5, column=2)
        ttk.Label(tab, text="Volume:").grid(row=6, column=0, sticky="w")
        self.a_rx_scale = ttk.Scale(tab, from_=0, to=200, orient="horizontal",
                                    variable=self.rx_var, command=self.on_audio_rx_slide)
        self.a_rx_scale.grid(row=6, column=1, sticky="ew", padx=4)
        ttk.Label(tab, textvariable=self.a_rx_lbl, width=6).grid(row=6, column=2, sticky="w")
        ttk.Label(tab, text="Level:").grid(row=7, column=0, sticky="w")
        self.a_rx_bar = MeterBar(tab, width=200)
        self.a_rx_bar.grid(row=7, column=1, sticky="ew", padx=4, pady=1)
        ttk.Label(tab, text="Transmit", font=bold).grid(row=10, column=0, columnspan=3,
                                                        sticky="w", pady=(8, 0))
        ttk.Label(tab, text="Mic to computer:").grid(row=11, column=0, sticky="w")
        self.a_mic_cb = ttk.Combobox(tab, textvariable=self.a_mic, width=21, state="readonly")
        self.a_mic_cb.grid(row=11, column=1, sticky="ew", padx=4, pady=1)
        self.a_mic_cb.bind("<<ComboboxSelected>>", lambda e: self.on_audio_dev_pick("mic"))
        ttk.Button(tab, text="Rescan", width=7, command=self.refresh_audio_devices).grid(
            row=11, column=2)
        ttk.Label(tab, text="Computer to radio:").grid(row=12, column=0, sticky="w")
        self.a_radio_out_cb = ttk.Combobox(tab, textvariable=self.a_radio_out, width=21,
                                           state="readonly")
        self.a_radio_out_cb.grid(row=12, column=1, sticky="ew", padx=4, pady=1)
        self.a_radio_out_cb.bind("<<ComboboxSelected>>",
                                 lambda e: self.on_audio_dev_pick("radio_out"))
        self.a_all_ck = ttk.Checkbutton(tab, text="Show all", variable=self.audio_all_devices,
                                        command=self.apply_audio_devices)
        self.a_all_ck.grid(row=12, column=2)
        ttk.Label(tab, text="Mic level:").grid(row=13, column=0, sticky="w")
        self.a_tx_scale = ttk.Scale(tab, from_=0, to=200, orient="horizontal",
                                    variable=self.tx_var, command=self.on_audio_tx_slide)
        self.a_tx_scale.grid(row=13, column=1, sticky="ew", padx=4)
        ttk.Label(tab, textvariable=self.a_tx_lbl, width=6).grid(row=13, column=2, sticky="w")
        ttk.Label(tab, text="Level:").grid(row=14, column=0, sticky="w")
        self.a_tx_bar = MeterBar(tab, width=200)
        self.a_tx_bar.grid(row=14, column=1, sticky="ew", padx=4, pady=1)
        self.mic_btn = ttk.Button(tab, text="Mic: OFF", width=10, command=self.toggle_mic)
        self.mic_btn.grid(row=15, column=0, sticky="w", pady=(3, 0))
        ttk.Label(tab, text="The microphone is sent only while Mic is ON, or while PTT is on.",
                  foreground="#666666", wraplength=250, justify="left").grid(
            row=15, column=1, columnspan=2, sticky="w", padx=4, pady=(3, 0))

        ttk.Separator(tab).grid(row=16, column=0, columnspan=3, sticky="ew", pady=6)
        g = ttk.Frame(tab)
        g.grid(row=17, column=0, columnspan=3, sticky="w", pady=(0, 2))
        ttk.Label(g, text="Codec:").grid(row=0, column=0)
        codecs = ["pcm", "opus"] if HAVE_OPUS else ["pcm"]
        self.a_codec_cb = ttk.Combobox(g, textvariable=self.audio_codec, values=codecs, width=5,
                                       state="readonly")
        self.a_codec_cb.grid(row=0, column=1, padx=3)
        self.a_codec_cb.bind("<<ComboboxSelected>>", lambda e: self.update_adv_states())
        ttk.Label(g, text="Jitter:").grid(row=0, column=2, padx=(8, 0))
        self.a_jit_e = ttk.Entry(g, textvariable=self.audio_jitter, width=4)
        self.a_jit_e.grid(row=0, column=3, padx=3)
        for seq in ("<Return>", "<FocusOut>"):
            self.a_jit_e.bind(seq, self.apply_jitter)
        ttk.Label(g, text="ms").grid(row=0, column=4)
        self.a_adv_btn = ttk.Button(g, text="Advanced", width=11, command=self.toggle_adv)
        self.a_adv_btn.grid(row=0, column=5, padx=(14, 0))

        # the bridge's own options, hidden until wanted
        h = ttk.Frame(tab)
        self.a_adv = h
        h.grid(row=18, column=0, columnspan=3, sticky="w", pady=(2, 2))
        ttk.Label(h, text="Rate:").grid(row=0, column=0, sticky="e")
        self.a_rate_cb = ttk.Combobox(h, textvariable=self.audio_rate, width=6, state="readonly",
                                      values=[str(r) for r in OPUS_RATES])
        self.a_rate_cb.grid(row=0, column=1, padx=3, pady=1)
        ttk.Label(h, text="Hz   Frame:").grid(row=0, column=2, sticky="e")
        self.a_frame_cb = ttk.Combobox(h, textvariable=self.audio_frame, width=3, state="readonly",
                                       values=[str(m) for m in OPUS_FRAME_MS])
        self.a_frame_cb.grid(row=0, column=3, padx=3)
        ttk.Label(h, text="ms").grid(row=0, column=4, sticky="w")
        ttk.Label(h, text="  Buffer:").grid(row=0, column=5, sticky="e")
        self.a_lat_cb = ttk.Combobox(h, textvariable=self.audio_latency, width=7, state="readonly",
                                     values=LATENCY_CHOICES)
        self.a_lat_cb.grid(row=0, column=6, padx=3)
        self.a_lat_cb.bind("<<ComboboxSelected>>", self.on_latency_changed)
        self.a_pace_ck = ttk.Checkbutton(h, text="Smooth packet timing", variable=self.audio_pace)
        self.a_pace_ck.grid(row=1, column=0, columnspan=3, sticky="w")
        self.a_stereo_ck = ttk.Checkbutton(h, text="Stereo playback", variable=self.audio_stereo)
        self.a_stereo_ck.grid(row=1, column=3, columnspan=3, sticky="w", padx=(6, 0))
        ttk.Label(h, text="Opus:").grid(row=2, column=0, sticky="e")
        o = ttk.Frame(h)
        o.grid(row=2, column=1, columnspan=5, sticky="w")
        self.a_bitrate_e = ttk.Entry(o, textvariable=self.audio_bitrate, width=4)
        self.a_bitrate_e.grid(row=0, column=0, padx=3)
        ttk.Label(o, text="kbps").grid(row=0, column=1)
        self.a_bw_cb = ttk.Combobox(o, textvariable=self.audio_bw, width=9, state="readonly",
                                    values=list(BW_CHOICES))
        self.a_bw_cb.grid(row=0, column=2, padx=(8, 3))
        self.a_signal_cb = ttk.Combobox(o, textvariable=self.audio_signal, width=6,
                                        state="readonly", values=list(OPUS_SIGNALS))
        self.a_signal_cb.grid(row=0, column=3, padx=3)
        self.a_fec_ck = ttk.Checkbutton(h, text="Loss protection (FEC), expected loss",
                                        variable=self.audio_fec)
        self.a_fec_ck.grid(row=3, column=0, columnspan=4, sticky="w")
        self.a_loss_e = ttk.Entry(h, textvariable=self.audio_loss, width=3)
        self.a_loss_e.grid(row=3, column=4, padx=3)
        ttk.Label(h, text="%").grid(row=3, column=5, sticky="w")
        ttk.Label(h, text="Remote: the server must use the same codec, rate and frame size.",
                  foreground="#666666").grid(row=4, column=0, columnspan=6, sticky="w")

        ttk.Label(tab, textvariable=self.audio_status, wraplength=380, justify="left").grid(
            row=19, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Button(tab, text="Copy report", width=12, command=self.copy_report).grid(
            row=20, column=0, sticky="w", pady=(4, 0))
        ttk.Label(tab, text="Copies the settings, status and log, to paste into a message.",
                  foreground="#666666", wraplength=250, justify="left").grid(
            row=20, column=1, columnspan=2, sticky="w", padx=4, pady=(4, 0))
        ttk.Separator(tab).grid(row=21, column=0, columnspan=3, sticky="ew", pady=6)
        tf = ttk.Frame(tab)
        tf.grid(row=22, column=0, columnspan=3, sticky="ew")
        ttk.Label(tf, text="TCI for WSJT-X, JTDX and loggers", font=bold).grid(
            row=0, column=0, columnspan=4, sticky="w")
        self.tci_chk = ttk.Checkbutton(tf, text="Enable on port", variable=self.tci_on,
                                       command=self.tci_toggle)
        self.tci_chk.grid(row=1, column=0, sticky="w")
        self.tci_port_e = ttk.Entry(tf, textvariable=self.tci_port, width=6)
        self.tci_port_e.grid(row=1, column=1, padx=3)
        ttk.Label(tf, text="TX level:").grid(row=2, column=0, sticky="w")
        self.tci_scale = ttk.Scale(tf, from_=1, to=100, orient="horizontal", variable=self.tci_level,
                                   command=self.tci_level_changed, length=150)
        self.tci_scale.grid(row=2, column=1, columnspan=2, sticky="w", padx=3)
        self.tci_lbl = ttk.Label(tf, text=f"{int(self.tci_level.get())}%", width=5)
        self.tci_lbl.grid(row=2, column=3, sticky="w")
        ttk.Label(tf, textvariable=self.tci_status, foreground="#666666", wraplength=380,
                  justify="left").grid(row=3, column=0, columnspan=4, sticky="w", pady=(2, 0))
        self.a_hint.set(self.HINT_REMOTE if self.audio_mode.get() == "remote" else self.HINT_LOCAL)
        self.apply_adv_visibility()
        if self.tci_on.get():
            self.root.after(800, self.tci_toggle)         # it was on when the panel closed
        self.refresh_audio_devices(reinit=False)
        self.update_adv_states()

    # ---- TCI server (ft991tci.py) ---------------------------------------------------------------
    def tci_toggle(self):
        """Start or stop the TCI server for other programs on this computer."""
        if not self.tci_on.get():
            self.tci_stop()
            self.tci_status.set("Off")
            return
        if self.tci is not None:
            return
        try:
            port = int(self.tci_port.get())
            if not 1024 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.tci_on.set(False)
            self.tci_status.set("The port must be a number from 1024 to 65535.")
            return
        try:
            import ft991tci
        except ImportError as exc:
            self.tci_on.set(False)
            self.tci_status.set(f"TCI is not available: ft991tci.py is missing ({exc}).")
            return
        if not HAVE_NUMPY:
            self.tci_on.set(False)
            self.tci_status.set("TCI needs numpy (pip install numpy).")
            return
        bridge = ft991tci.TciBridge(RadioRef(self), self.tci_host, log=self.logq.put)
        bridge.level = max(0.01, min(1.0, float(self.tci_level.get()) / 100.0))
        try:
            bridge.start(port)
        except OSError as exc:
            self.tci_on.set(False)
            self.tci_status.set(f"Could not start TCI on port {port}: {exc}")
            self.append_log(f"TCI: could not listen on 127.0.0.1:{port}: {exc}")
            return
        self.tci = bridge
        self.tci_port_e.configure(state="disabled")
        self.append_log(f"TCI: listening on 127.0.0.1:{port} (only programs on this computer can connect)")
        self.save_cfg()

    def tci_stop(self):
        bridge, self.tci = self.tci, None
        if bridge is not None:
            bridge.stop()
            self.append_log("TCI: stopped")
        try:
            self.tci_port_e.configure(state="normal")
        except (AttributeError, tk.TclError):
            pass
        n = self.audio_node
        if n is not None and n.ext_tx:
            n.ext_tx = False

    def tci_level_changed(self, value=None):
        v = int(round(float(self.tci_level.get())))
        self.tci_lbl.configure(text=f"{v}%")
        if self.tci is not None:
            self.tci.level = max(0.01, min(1.0, v / 100.0))

    def tci_transmitting(self):
        return self.tci is not None and self.tci.transmitting()

    def tci_rx_tap(self, frame, node):
        """From the audio engine: every received frame, before volume and noise reduction."""
        b = self.tci
        if b is not None and node is self.audio_node:
            b.rx_audio(frame, int(node.args.rate), int(node.bs))

    def tci_refresh(self, now):
        """About once a second: say what the TCI server is doing."""
        if now < self._tci_next:
            return
        self._tci_next = now + 1.0
        b = self.tci
        if b is None:
            return
        n = b.client_count()
        if b.transmitting():
            text = "Transmitting for the connected program."
        elif n == 0:
            text = f"Listening on 127.0.0.1:{self.tci_port.get()}. No program is connected."
        else:
            audio = {"": "audio not requested", "ok": "receive audio flowing",
                     "none": "receive audio requested, none arriving (is the audio running?)"}[b.audio_state()]
            text = f"{n} program{'s' if n != 1 else ''} connected; {audio}."
        if text != self.tci_status.get():
            self.tci_status.set(text)

    def s_meter_dbm(self):
        """The S meter's reading in dBm (S9 = -73 dBm), for TCI."""
        s = self.radio.snapshot()
        if self.radio.units == "raw":
            raw = s.get("s_raw")
            if raw is None:
                return -127
            s9 = max(1, self.s9_raw)
            if raw <= s9:
                return -73 - 6 * (9 - 9.0 * raw / s9)
            return -73 + 60.0 * (raw - s9) / max(1, 255 - s9)
        db = s.get("s_db")
        return -127 if db is None else -73 + db

    def audio_running(self):
        return (self.audio_node is not None or self.rx_router is not None
                or self.tx_router is not None)

    def has_mic_path(self):
        """Is there a microphone path that the Mic button and PTT can open?"""
        node = self.audio_node
        return self.tx_router is not None or (
            node is not None and not node.args.rx_only and not self.a_tx_cable)

    def on_audio_mode(self):
        self.a_hint.set(self.HINT_REMOTE if self.audio_mode.get() == "remote" else self.HINT_LOCAL)
        self.apply_audio_devices()
        self.update_adv_states()
        self.save_cfg()

    def toggle_adv(self):
        self.a_show_adv = not self.a_show_adv
        self.apply_adv_visibility()
        self.fit_window(shrink=True)
        self.save_cfg()

    def apply_adv_visibility(self):
        if self.a_show_adv:
            self.a_adv.grid()
            self.a_adv_btn.configure(text="Advanced \u25be")
        else:
            self.a_adv.grid_remove()
            self.a_adv_btn.configure(text="Advanced \u25b8")

    def update_adv_states(self):
        """Lock every setting while audio runs. Network settings apply to a remote radio only,
        and the Opus options only to the Opus codec."""
        running = self.audio_running()
        remote = self.audio_mode.get() == "remote"
        net = "disabled" if (running or not remote) else "normal"
        for w in (self.a_host_e, self.a_port_e, self.a_pace_ck):
            w.configure(state=net)
        self.a_jit_e.configure(state="normal" if remote else "disabled")      # the jitter can change while audio runs
        if hasattr(self, "jit_scale"):
            self.jit_scale.state(["!disabled"] if remote else ["disabled"])
            self.restart_btn.configure(state="normal" if running else "disabled")
        if not running:
            self.latency_pending = False
            self.drop_hist.clear()
            self.delay_txt.set("Audio is not running.")
        self.a_codec_cb.configure(state="disabled" if (running or not remote) else "readonly")
        for w in (self.a_radio_in_cb, self.a_spk_cb, self.a_mic_cb, self.a_radio_out_cb,
                  self.a_rate_cb, self.a_frame_cb):
            w.configure(state="disabled" if running else "readonly")
        self.a_stereo_ck.configure(state="disabled" if running else "normal")
        self.a_all_ck.configure(state="disabled" if running else "normal")
        for rb in self.a_mode_rbs:
            rb.configure(state="disabled" if running else "normal")
        opus = remote and self.audio_codec.get() == "opus"
        on = "disabled" if (running or not opus) else "normal"
        for w in (self.a_bitrate_e, self.a_loss_e, self.a_fec_ck):
            w.configure(state=on)
        for w in (self.a_bw_cb, self.a_signal_cb):
            w.configure(state="disabled" if (running or not opus) else "readonly")

    def refresh_audio_devices(self, reinit=True):
        if not self.audio_ready:
            return
        if reinit and not self.audio_running():
            try:                                  # make PortAudio re-scan (private API: guarded)
                sd._terminate()
                sd._initialize()
            except Exception:
                pass
        self.a_in_map, self.a_out_map, self.a_dup_map, self.a_key = {}, {}, {}, {}
        try:
            apis = sd.query_hostapis()
            for i, d in enumerate(sd.query_devices()):
                api = apis[d["hostapi"]]["name"]
                label = f"{i}: {d['name']} [{api}]"
                self.a_key[label] = (d["name"], api)
                if d["max_input_channels"] > 0:
                    self.a_in_map[label] = i
                if d["max_output_channels"] > 0:
                    self.a_out_map[label] = i
                if d["max_input_channels"] > 0 and d["max_output_channels"] > 0:
                    self.a_dup_map[label] = i     # a virtual cable can be both played to and read
        except Exception as exc:
            self.append_log(f"Could not list audio devices: {exc}")
        self.apply_audio_devices()

    def _find_audio_label(self, want, mp):
        """Dropdown label for a saved (name, api); exact match, else a unique name match."""
        if not want or isinstance(want, str):
            return ""
        want = tuple(want)
        for label in mp:
            if self.a_key.get(label) == want:
                return label
        same = [lb for lb in mp if self.a_key.get(lb, ("",))[0] == want[0]]
        return same[0] if len(same) == 1 else ""

    def _device_present(self, want):
        want = tuple(want)
        return any(v == want or v[0] == want[0] for v in self.a_key.values())

    def apply_audio_devices(self):
        """Fill the four dropdowns with the devices that suit each role: real speakers and
        microphones for your ends, and (remote radio) virtual cables for the radio ends. Tick
        'All devices' to list everything. A saved device that is present but does not suit its
        role is replaced by a default, and a saved device that is missing stays visible as
        '(not present)' so what you chose is never silently swapped for another."""
        remote = self.audio_mode.get() == "remote"
        show_all = self.audio_all_devices.get()
        virt = lambda lb: is_virtual_cable(self.a_key[lb][0])
        keep = lambda mp: {lb: i for lb, i in mp.items() if show_all or not virt(lb)}
        # Remote radio ends. The bridge PLAYS the radio's audio into one cable (needs an output
        # device) and READS the transmit audio from another (needs an input device). BlackHole is
        # both; Windows cables such as VB-Cable are separate one-way devices.
        if show_all:
            cab_out, cab_in = dict(self.a_out_map), dict(self.a_in_map)
        else:
            cab_out = {lb: i for lb, i in self.a_out_map.items() if virt(lb)}
            cab_in = {lb: i for lb, i in self.a_in_map.items() if virt(lb)}
            if remote and not cab_out:              # no virtual cable found: offer what can work
                cab_out = dict(self.a_dup_map) or dict(self.a_out_map)
            if remote and not cab_in:
                cab_in = dict(self.a_dup_map) or dict(self.a_in_map)
        try:
            defaults = {"in": sd.default.device[0], "out": sd.default.device[1]}
        except Exception:
            defaults = {}
        spec = (
            ("radio_in", self.a_radio_in_cb, self.a_radio_in,
             cab_out if remote else keep(self.a_in_map),
             (DIRECT_RX, "direct") if remote else None, "Radio to computer"),
            ("speakers", self.a_spk_cb, self.a_spk, keep(self.a_out_map), None,
             "Computer to speaker"),
            ("mic", self.a_mic_cb, self.a_mic, keep(self.a_in_map), (NONE_LABEL, "none"),
             "Mic to computer"),
            ("radio_out", self.a_radio_out_cb, self.a_radio_out,
             cab_in if remote else keep(self.a_out_map),
             (DIRECT_TX, "direct") if remote else None, "Computer to radio"),
        )
        self.a_allowed = {key: set(mp) for key, _cb, _var, mp, _sp, _what in spec}
        for key, cb, var, mp, special, what in spec:
            want = self.a_want.get(key)
            values = ([special[0]] if special else []) + list(mp)
            label = ""
            if special and want == special[1]:
                label = special[0]
            else:
                label = self._find_audio_label(want, mp)
                if not label and isinstance(want, (list, tuple)) and want:
                    if self._device_present(want):    # there, but not suited to this role
                        if (key, tuple(want)) not in self._reset_noted:
                            self._reset_noted.add((key, tuple(want)))
                            self.logq.put(f"{what}: {want[0]} does not suit this role, so a "
                                          "default was chosen instead.")
                        self.a_want[key] = want = None
                    else:                             # not plugged in at the moment
                        label = f"(not present) {want[0]} [{want[1]}]"
                        values.insert(0, label)
                if not label and (not want or want in ("direct", "none")):
                    if key in ("speakers", "mic"):    # suggest the system default, else the first
                        dflt = defaults.get("out" if key == "speakers" else "in")
                        label = next((lb for lb, i in mp.items() if i == dflt),
                                     next(iter(mp), ""))
                    elif special:                     # remote radio ends start as (direct)
                        label = special[0]
            cb["values"] = values
            var.set(label)

    def on_audio_dev_pick(self, key):
        var = {"radio_in": self.a_radio_in, "speakers": self.a_spk, "mic": self.a_mic,
               "radio_out": self.a_radio_out}[key]
        label = var.get()
        if label in (DIRECT_RX, DIRECT_TX):
            self.a_want[key] = "direct"
        elif label == NONE_LABEL:
            self.a_want[key] = "none"
        elif label in self.a_key:
            self.a_want[key] = self.a_key[label]
        else:
            return
        self.save_cfg()
        self.apply_audio_devices()

    def test_speakers(self):
        """Play a short 1 kHz tone on the chosen speakers, to tell a speaker problem from a
        routing problem. It works whether or not audio is running."""
        if not self.audio_ready:
            return
        label = self.a_spk.get()
        if label not in self.a_out_map:
            messagebox.showinfo("Audio", "Choose the speakers (computer to speaker) first.")
            return
        rate, state = 48000, {"n": 0}
        period = array.array("h", [int(8000 * math.sin(2 * math.pi * i / 48)) for i in range(48)])

        def cb(outdata, frames, t, status):
            n = state["n"]
            mono = array.array("h", (period[(n + i) % 48] for i in range(frames)))
            state["n"] = n + frames
            if state["n"] > rate * 1.2:                       # about 1.2 seconds
                outdata[:] = bytes(len(outdata))
                raise sd.CallbackStop
            out = array.array("h", bytes(frames * state["ch"] * 2))
            for c in range(state["ch"]):
                out[c::state["ch"]] = mono
            outdata[:] = out.tobytes()

        for ch in (2, 1):
            state["ch"], state["n"] = ch, 0
            try:
                stream = sd.RawOutputStream(device=self.a_out_map[label], samplerate=rate,
                                            channels=ch, dtype="int16", blocksize=480, callback=cb)
                stream.start()
                self.append_log(f"Playing a test tone on {self.a_key[label][0]} ...")
                self.root.after(1800, lambda: (stream.stop(), stream.close()))
                return
            except Exception as exc:
                last = exc
        messagebox.showerror("Audio", f"Could not play on that device:\n{last}")

    def toggle_audio(self):
        if self.audio_running():
            self.audio_stop()
        else:
            self.audio_start()

    def audio_start(self, quiet=False):
        """quiet: started by itself when the program opened: say what stops it in the log, not in a dialog."""
        if self.audio_running():
            return
        remote = self.audio_mode.get() == "remote"
        info = (lambda msg: self.append_log("Audio: not started automatically: " + msg)) if quiet \
            else (lambda msg: messagebox.showinfo("Audio", msg))
        try:
            port, jitter = int(self.audio_port.get()), int(self.audio_jitter.get())
            rate, frame = int(self.audio_rate.get()), int(self.audio_frame.get())
            bitrate, loss = int(self.audio_bitrate.get()) * 1000, int(self.audio_loss.get())
        except ValueError:
            info("The port, jitter, rate, frame size, bitrate and loss fields must be whole "
                 "numbers.")
            return
        if remote and not 1 <= port <= 65535:
            info("The UDP port must be between 1 and 65535.")
            return
        rin, spk, mic, rout = (self.a_radio_in.get(), self.a_spk.get(), self.a_mic.get(),
                               self.a_radio_out.get())
        if spk not in self.a_out_map:
            info("Choose the speakers (computer to speaker).")
            return
        if not self.audio_all_devices.get():
            for label, what in ((spk, "Computer to speaker"), (mic, "Mic to computer")):
                if label in self.a_key and is_virtual_cable(self.a_key[label][0]):
                    info(f"{what} is a virtual cable. Virtual cables belong on the radio ends "
                         "(Radio to computer and Computer to radio). Choose your real speakers "
                         "and microphone here, or tick Show all if you really mean it.")
                    return
        if mic == NONE_LABEL:
            mic_idx = None
        elif mic in self.a_in_map:
            mic_idx = self.a_in_map[mic]
        else:
            info("Choose the microphone (mic to computer), or '(none - listen only)'.")
            return
        if remote:
            rx_cable, tx_cable = rin != DIRECT_RX, rout != DIRECT_TX
            ends = ((rx_cable, "radio_in", rin, "Radio to computer", "played into"),
                    (tx_cable, "radio_out", rout, "Computer to radio", "recorded from"))
            for cable, key, label, what, verb in ends:
                if cable and label not in self.a_allowed[key]:
                    info(f"{what} must be (direct) or a virtual audio cable that can be {verb}, "
                         "such as BlackHole on a Mac or VB-Cable on Windows.")
                    return
            if rx_cable and tx_cable and rin == rout:
                info("Radio to computer and Computer to radio must be two different cables.")
                return
            idx_rin = self.a_out_map[rin] if rx_cable else None     # the bridge plays into it
            idx_rout = self.a_in_map[rout] if tx_cable else None    # the bridge records from it
            host = self.audio_host.get().strip() or self.host.get().strip()
            if not host:
                info("Enter the server's address (or the radio's host).")
                return
        else:
            rx_cable = tx_cable = True              # the local router does all the work
            if rin not in self.a_in_map:
                info("Choose the radio's sound card input (radio to computer).")
                return
            if mic_idx is not None and rout not in self.a_out_map:
                info("Choose the radio's sound card output (computer to radio).")
                return
            idx_rin = self.a_in_map[rin]
            idx_rout = self.a_out_map[rout] if mic_idx is not None else None
        stereo = self.audio_stereo.get()
        log = lambda m: self.logq.put("Audio: " + m)
        rx_router = tx_router = node = None
        try:
            if rx_cable:
                # remote: the engine hands its received audio over in memory (it also plays it into
                # the cable for FreeDV), so the cable is never opened a second time to be read back
                rx_router = AudioPath("receive", None if remote else idx_rin,
                                      self.a_out_map[spk], rate, frame, stereo, log,
                                      latency=self.audio_latency.get())
                rx_router.set_gain_db(pct_to_db(self.a_rx_pct))
            if mic_idx is not None and tx_cable:
                # remote: the microphone goes straight to the bridge in memory (nothing is written
                # into the cable, so the cable is opened once, only to be read for FreeDV's audio)
                tx_router = AudioPath("transmit", mic_idx, None if remote else idx_rout,
                                      rate, frame, stereo, log, latency=self.audio_latency.get())
                tx_router.set_gain_db(-120.0)       # the microphone starts muted
            if remote:
                node_in = idx_rout if tx_cable else mic_idx
                args = make_args(
                    host=host, port=port, rate=rate, frame_ms=frame, jitter_ms=jitter,
                    codec=self.audio_codec.get(), bitrate=bitrate,
                    opus_bw=BW_CHOICES.get(self.audio_bw.get(), "nb"),
                    opus_signal=self.audio_signal.get(), fec=self.audio_fec.get(),
                    loss=max(0, min(100, loss)), in_dev=node_in,
                    out_dev=idx_rin if rx_cable else self.a_out_map[spk],
                    out_channels=2 if stereo else 1, pace=self.audio_pace.get(),
                    latency=self.audio_latency.get(),
                    in_gain_db=0.0 if tx_cable else -120.0,
                    out_gain_db=0.0 if rx_cable else pct_to_db(self.a_rx_pct),
                    rx_only=node_in is None)
                err = check_args(args)
                if err:
                    (self.append_log("Audio: not started automatically: " + err) if quiet else messagebox.showerror("Audio", err))
                    return
                node = Node(args, False, log=log)
                node.raw_tap = lambda f, n=node: self.tci_rx_tap(f, n)
                if rx_router is not None:
                    node.tap = rx_router.feed
                if tx_router is not None:
                    node.mix_mic = True
                    tx_router.sink = node.send_mic
            for part in (node, rx_router, tx_router):      # the bridge first, then the paths
                if part is not None:
                    part.start()
        except Exception as exc:
            for part in (rx_router, tx_router, node):
                if part is not None:
                    try:
                        part.stop()
                    except Exception:
                        pass
            (self.append_log(f"Audio: could not start automatically: {exc}") if quiet else messagebox.showerror("Audio", f"Could not start the audio:\n{exc}"))
            return
        self.rx_router, self.tx_router, self.audio_node = rx_router, tx_router, node
        self.nr = None
        if HAVE_NUMPY:
            self.nr = SpectralNR(rate, int(self.nr_level.get()))
            self.nr.enabled = self.nr_on.get()
            target = rx_router if rx_router is not None else node     # the speakers' path only:
            target.nr = self.nr                                       # not the cable that FreeDV reads
            self.rxf = RxAudioFilter(rate)
            target.rxf = self.rxf
        self.filter_tab.refresh(force=True)
        self.refresh_nr_status()
        self.a_tx_cable = tx_cable
        self.mic_on = False
        self.mic_btn.configure(text="Mic: OFF")
        for key in ("radio_in", "speakers", "mic", "radio_out"):      # remember what worked
            self.on_audio_dev_pick(key)
        self.a_btn.configure(text="Stop audio")
        self.a_was_linked = False
        self.audio_status.set("Connecting..." if remote else "Local audio running.")
        self.update_adv_states()
        self.fit_window()
        where = f"to {host}:{port}" if remote else "locally"
        self.append_log(f"Audio started {where} ("
                        + ("microphone muted" if self.has_mic_path() else "listen only") + ")")

    # ---- noise reduction ---------------------------------------------------------------------
    def on_nr_toggle(self):
        if self.nr is not None:
            self.nr.enabled = self.nr_on.get()
        self.refresh_nr_status()
        self.save_cfg()

    def on_nr_level(self):
        if self.nr is not None:
            self.nr.set_level(int(self.nr_level.get()))
        self.refresh_nr_status()
        self.save_cfg()

    def refresh_nr_status(self):
        if self.nr_cal.active:
            return                                   # the calibration is writing its own progress
        level = self.nr_level.get()
        if not HAVE_NUMPY:
            text = "Noise reduction needs numpy (pip install numpy), which is not installed."
        elif not AUDIO_OK:
            text = "Noise reduction works on the audio, which needs the sounddevice package."
        elif self.nr is None:
            text = (f"{'On' if self.nr_on.get() else 'Off'}, level {level}. Works while the audio runs.")
        elif self.nr.calibrated:
            info = self.nr.info
            text = (f"{'On' if self.nr.enabled else 'Off'}, level {level}. Calibrated: noise "
                    f"{info['noise_dbfs']:.0f} dBFS, "
                    f"{'steady' if info['cond'] >= 0.9 else 'fairly steady' if info['cond'] >= 0.7 else 'unsteady'}.")
        else:
            text = (f"{'On' if self.nr.enabled else 'Off'}, level {level}. Not calibrated (it follows the "
                    "noise by itself).")
        self.nr_status.set(text)

    NR_HOLD_AFTER = 1.5        # seconds after transmitting before the noise profile adapts again

    def nr_hold_update(self, snap):
        """Keep the noise profile from learning while the radio transmits (PTT, Tune, CW keying).
        Called from the audio status tick; a hold lasts NR_HOLD_AFTER seconds past the last sign."""
        nr = self.nr
        if nr is None:
            return
        now = time.time()
        kb = getattr(getattr(self, "cw_window", None), "kb", None)
        tx = bool(snap.get("ptt") or self.ptt_down or snap.get("tuning") or self.tune_deadline)
        if kb is not None:
            try:
                tx = tx or kb.sender.recently(1.0) or bool(kb.link.waiting)
            except Exception:
                pass
        if tx:
            self._nr_tx_until = now + self.NR_HOLD_AFTER
        nr.hold = now < getattr(self, "_nr_tx_until", 0.0)

    def audio_stop(self):
        if self.nr_cal.active:
            self.nr_cal.abort("the audio was stopped")
        self.nr = None
        self.rxf = None
        parts = (self.rx_router, self.tx_router, self.audio_node)
        self.rx_router = self.tx_router = self.audio_node = None
        for part in parts:
            if part is not None:
                part.stop()
        self.mic_on = False
        if self.audio_ready:
            self.mic_btn.configure(text="Mic: OFF")
            self.a_btn.configure(text="Start audio")
            self.update_adv_states()
            self.audio_status.set("Stopped")
            for bar in (self.a_rx_bar, self.r_rx_bar, self.a_tx_bar, self.r_tx_bar):
                bar.set(0, GREY)
            self.append_log("Audio stopped")

    def apply_rx_gain(self):
        db = pct_to_db(self.a_rx_pct)
        if self.rx_router is not None:
            self.rx_router.set_gain_db(db)
        elif self.audio_node is not None:
            self.audio_node.set_gain_db("out", db)

    def apply_mic_gain(self):
        db = pct_to_db(self.a_tx_pct) if self.mic_on else -120.0
        if self.tx_router is not None:
            self.tx_router.set_gain_db(db)
        elif self.audio_node is not None and self.has_mic_path():
            self.audio_node.set_gain_db("in", db)

    def toggle_mic(self):
        if not self.audio_running():
            self.append_log("Start the audio first")
            return
        if not self.has_mic_path():
            self.append_log("There is no microphone to switch (listen only, or the transmit audio "
                            "comes from the radio cable)")
            return
        self.mic_on = not self.mic_on
        self.mic_btn.configure(text="Mic: ON" if self.mic_on else "Mic: OFF")
        self.apply_mic_gain()
        self.append_log("Microphone audio is being sent" if self.mic_on
                        else "Microphone muted")

    def on_audio_rx_slide(self, value):
        self.a_rx_pct = max(0, min(200, int(round(float(value)))))
        if AUDIO_OK:
            self.a_rx_lbl.set(f"{self.a_rx_pct}%")
        self.apply_rx_gain()

    def on_audio_tx_slide(self, value):
        self.a_tx_pct = max(0, min(200, int(round(float(value)))))
        if AUDIO_OK:
            self.a_tx_lbl.set(f"{self.a_tx_pct}%")
        self.apply_mic_gain()

    def receive_diagnosis(self):
        """Peak levels (percent of full scale) at each stage of the receive path over the last
        second, and a plain hint about the first silent stage."""
        dg, node, rxr = self.a_diag, self.audio_node, self.rx_router
        pct = lambda v: f"{v * 100 // 32768}%"
        net, src, spk = dg["net"], dg["cable"], dg["spk"]
        self.a_diag = {"net": 0, "cable": 0, "spk": 0}
        no_spk = (" Audio reaches the speaker stage but nothing plays: check Volume and the "
                  "speaker device, and try the Test button.")
        if self.a_rx_pct == 0:
            no_spk = " Volume is at 0%."
        if node is not None:                          # remote radio
            parts = [f"from the network {pct(net)}", f"to the speakers {pct(spk)}"]
            hint = ""
            if node.stats()["linked"] and net == 0:
                hint = (" The server is sending silence: check the radio's squelch, mode and "
                        "receive audio, and the input device the bridge uses on the server.")
            elif net > 0 and spk == 0:
                hint = no_spk
        else:                                         # local radio
            parts = [f"from the radio's sound card {pct(src)}", f"to the speakers {pct(spk)}"]
            hint = ""
            if src == 0:
                hint = (" Nothing arrives from the radio's input device: check the device chosen "
                        "for Radio to computer and the radio's own audio settings. On a Mac, "
                        "also check that this program may use the microphone.")
            elif spk == 0:
                hint = no_spk
        return "Receive levels, last second: " + ", ".join(parts) + "." + hint

    def transmit_diagnosis(self):
        """Peak levels (percent of full scale) on the transmit side over the last second."""
        node, txr = self.audio_node, self.tx_router
        d, self.a_txdiag = self.a_txdiag, {"mic": 0, "sent": 0, "alc": 0.0, "tx": 0}
        pct = lambda v: f"{v * 100 // 32768}%"
        if txr is None:
            if node is not None and not node.args.rx_only:       # only a program on the cable (FreeDV)
                return f"Transmit: audio from the radio cable sent to the server {pct(d['sent'])}."
            return ""
        parts = [f"microphone {pct(d['mic'])} ({'Mic ON' if self.mic_on else 'Mic muted'})",
                 (f"sent to the server {pct(d['sent'])}" if node is not None
                  else f"to the radio {pct(d['sent'])}")]
        if d["tx"]:
            parts.append(f"radio ALC {d['alc'] * 100:.0f}%")
        hint = ""
        snap = self.radio.snapshot()
        if (self.mic_on and d["tx"] >= 8 and d["sent"] > 0 and d["alc"] < 0.06
                and snap.get("mode") in ("USB", "LSB", "PKTUSB", "PKTLSB")):
            hint = (" Your audio is leaving the panel, but the radio's ALC is not moving, so the "
                    "audio is not reaching the radio, or is far too quiet. On the radio's computer, "
                    "check that the sound card's volume is up and not muted, and that the bridge "
                    "uses the right output device; then the radio's own settings for this mode.")
        elif self.mic_on:
            if d["mic"] == 0:
                hint = (" The microphone is silent: check the microphone and its level in the "
                        "system sound settings, and that this program may use the microphone "
                        "(macOS: System Settings, Privacy and Security, Microphone).")
            elif d["sent"] == 0:
                hint = " The microphone is live but nothing is being sent."
        return "Transmit levels, last second: " + ", ".join(parts) + "." + hint

    def update_audio(self, now):
        if not self.audio_ready or not self.audio_running():
            return
        node, rxr, txr = self.audio_node, self.rx_router, self.tx_router
        rx_peak = tx_peak = 0
        dg = self.a_diag
        if rxr is not None:
            rx_peak, rxr.peak = rxr.peak, 0
            cable, rxr.peak_in = rxr.peak_in, 0
            dg["cable"], dg["spk"] = max(dg["cable"], cable), max(dg["spk"], rx_peak)
        if node is not None:
            p, node.out_peak = node.out_peak, 0
            dg["net"] = max(dg["net"], p)
            if rxr is None:                             # direct: the network audio plays right here
                rx_peak = p
                dg["spk"] = max(dg["spk"], p)
        td = self.a_txdiag
        snap = self.radio.snapshot()
        self.nr_hold_update(snap)
        if snap.get("ptt"):                               # the radio's ALC shows audio reaching it
            td["tx"] += 1
            td["alc"] = max(td["alc"], self.alc_fraction(snap, self.radio.units == "raw"))
        if txr is not None:
            tx_peak, txr.peak = txr.peak, 0
            mic, txr.peak_in = txr.peak_in, 0
            td["mic"] = max(td["mic"], mic)
        if node is not None:
            sent, node.in_peak = node.in_peak, 0
            td["sent"] = max(td["sent"], sent)
            if txr is None:
                tx_peak = sent
        elif txr is not None:                           # local radio: what goes to the radio's input
            td["sent"] = max(td["sent"], tx_peak)
        self.a_disp["rx"] = max(level_pct(rx_peak), self.a_disp["rx"] - 0.06)
        self.a_disp["tx"] = max(level_pct(tx_peak), self.a_disp["tx"] - 0.06)
        rx_color = BLUE if self.a_disp["rx"] < 0.9 else AMBER
        tx_color = GREEN if (self.mic_on or txr is None) else GREY
        for bar in (self.a_rx_bar, self.r_rx_bar):
            bar.set(self.a_disp["rx"], rx_color)
        for bar in (self.a_tx_bar, self.r_tx_bar):
            bar.set(self.a_disp["tx"], tx_color)
        self.a_tick += 1
        if self.a_tick % 10:                            # the text below changes about once a second
            return
        head, detail = [], []
        if node is not None:
            st = node.stats()
            self.delay_readout(st, now)
            if st["linked"] != self.a_was_linked:
                self.a_was_linked = st["linked"]
                self.append_log("Audio link up" if st["linked"] else "Audio link lost")
            head.append("Connected to the server." if st["linked"] else "No data from the server.")
            detail.append(f"RX {st['rx']} packets; lost {st['lost']} ({st['loss_events']} events, "
                          f"longest {st['max_gap']}); late {st['late']}; bad {st['bad']}; underruns "
                          f"{st['underruns']}; dropped {st['dropped']}; buffer {st['buf']} frames.")
            detail.append(f"TX {st['tx_kbps']:.0f} kbps ({st['tx_pkts']} packets, errors "
                          f"{st['tx_err']}); send timing {st['tx_tight']} too close, {st['tx_slow']} "
                          f"too late, longest gap {st['tx_gap_max']:.0f} ms.")
        else:
            head.append("Local audio running.")
        for r in (rxr, txr):
            if r is not None:
                detail.append(f"{r.name.capitalize()} path: underruns {r.underruns}, dropped "
                              f"{r.dropped}.")
        levels = [self.receive_diagnosis()]
        tx = self.transmit_diagnosis()
        if tx:
            levels.append(tx)
        # the levels say where the audio stops, so they come first. The packet counters are shown
        # only while Advanced is open (a report always includes them).
        self.a_detail_text = "\n".join(detail)
        self.audio_status.set("\n".join(head + levels + (detail if self.a_show_adv else [])))
        self.fit_window()

    def size_notebook(self):
        """Make the notebook as tall as the tab that is showing. By default a ttk notebook is as
        tall as its tallest tab, which left blank space under the shorter ones."""
        try:
            tab = self.nb.nametowidget(self.nb.select())
        except (tk.TclError, KeyError):
            return
        self.root.update_idletasks()
        want = tab.winfo_reqheight()
        if int(self.nb.cget("height") or 0) != want:
            self.nb.configure(height=want)

    def fit_window(self, shrink=False):
        """Fit the window to the tab that is showing: grow it when the content needs more room
        (the status text changes length), and, after a tab change, shrink it so no space is
        wasted."""
        r = self.root
        self.size_notebook()
        r.update_idletasks()
        need = min(r.winfo_reqheight(), r.winfo_screenheight() - 80)
        if need > r.winfo_height() + 1 or (shrink and need < r.winfo_height() - 1):
            r.geometry(f"{r.winfo_width()}x{need}")

    def build_report(self):
        """Settings, status and the recent log as plain text, to paste into a message. IPv4
        addresses are hidden."""
        def safe(fn):                      # a report must never fail because one detail is unreadable
            try:
                return fn()
            except Exception as exc:
                return f"(unavailable: {type(exc).__name__}: {exc})"

        dev = {k: v.get() for k, v in (("radio to computer", self.a_radio_in),
                                       ("computer to speaker", self.a_spk),
                                       ("mic to computer", self.a_mic),
                                       ("computer to radio", self.a_radio_out))}
        snap = self.radio.snapshot()
        log_lines = self.log.get("1.0", "end").strip().splitlines()[-30:]
        lines = [
            f"{APP_NAME} report",
            f"panel version: {__version__}",
            f"engine: {ENGINE_VERSION}",
            f"python {sys.version.split()[0]} on {sys.platform}, "
            f"packaged={bool(getattr(sys, 'frozen', False))}",
            "sounddevice: " + (safe(lambda: f"ok, PortAudio {sd.get_portaudio_version()[1]}")
                               if AUDIO_OK else str(AUDIO_ERR)),
            f"opus: {'yes' if HAVE_OPUS else 'no'}, shipped copy: {_bundled_opus or 'none'}",
            "",
            f"radio audio: {self.audio_mode.get()}   running: {'yes' if self.audio_running() else 'no'}",
            f"server: {self.audio_host.get().strip() or '(radio host)'}:{self.audio_port.get()}",
            f"codec: {self.audio_codec.get()}, rate {self.audio_rate.get()}, frame "
            f"{self.audio_frame.get()} ms, jitter {self.audio_jitter.get()} ms, "
            f"smooth timing {self.audio_pace.get()}, stereo {self.audio_stereo.get()}",
            *[f"{k}: {v}" for k, v in dev.items()],
            f"Mic: {'ON' if self.mic_on else 'OFF'}   Mic level {self.a_tx_pct}%   Volume {self.a_rx_pct}%"
            f"   mic path: {self.has_mic_path()}",
            f"radio link: {'connected' if self.radio.connected else 'not connected'} "
            f"({self.radio.units}); freq {snap.get('freq')}; mode {snap.get('mode')}; "
            f"transmitting {snap.get('ptt')}; power {snap.get('po_w')}; alc {snap.get('alc')}",
            "",
            "status text:",
            self.audio_status.get(),
            self.a_detail_text,
            "",
            "log (last 30 lines):",
            *log_lines,
        ]
        text = "\n".join(lines)
        return re.sub(r"\b(?!127\.0\.0\.1\b)\d{1,3}(?:\.\d{1,3}){3}\b", "<ip address>", text)

    def copy_report(self):
        text = self.build_report()
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()
        path = Path.home() / "ft991a-panel-report.txt"
        try:
            path.write_text(text, encoding="utf-8")
            where = f" and saved as {path}"
        except OSError:
            where = ""
        self.append_log(f"Report copied to the clipboard{where}")

    def apply_geometry(self):
        r = self.root
        r.update_idletasks()
        m = re.match(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$", self.cfg.get("geometry2", "") or "")
        if m:
            sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
            gw = min(max(int(m.group(1)), 400, r.winfo_reqwidth()), sw)    # never clip the controls
            gh = min(max(int(m.group(2)), 360, r.winfo_reqheight()), sh)
            x = min(max(int(m.group(3)), 100 - gw), sw - 100)
            y = min(max(int(m.group(4)), 0), sh - 100)
            r.geometry(f"{gw}x{gh}{x:+d}{y:+d}")
        else:
            r.geometry(f"{r.winfo_reqwidth()}x{r.winfo_reqheight()}")
        r.minsize(400, 360)
        self.fit_window(shrink=True)

    # ---- helpers ------------------------------------------------------------------
    def append_log(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", f"{time.strftime('%H:%M:%S')}  {msg}\n")
        if int(self.log.index("end-1c").split(".")[0]) > 200:
            self.log.delete("1.0", "40.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def make_radio(self):
        cls = Radio if self.backend == "hamlib" else CatRadio
        return cls(lambda m: self.logq.put(m))

    def on_backend(self, _event=None):
        new = BACKENDS.get(self.backend_var.get(), "hamlib")
        if new == self.backend:
            return
        if self.radio.thread is not None and not self.radio.stop_evt.is_set():
            # connected: the type cannot change until you disconnect
            self.backend_var.set(next(k for k, v in BACKENDS.items() if v == self.backend))
            self.append_log("Disconnect before changing the connection type")
            return
        self.ports[self.backend] = self.port.get()
        self.backend = new
        self.radio = self.make_radio()
        self.cal = self.cal_sets[new]
        self.port.set(self.ports[new])
        self.update_cal_text()
        self.append_log("Connection type: " + self.backend_var.get())

    def toggle_delay(self):
        self.show_delay = not self.show_delay
        self.apply_delay_visibility()
        self.fit_window(shrink=True)
        self.save_cfg()

    def apply_delay_visibility(self):
        if self.show_delay:
            self.delay_frame.grid()
            self.delay_toggle.configure(text="Audio delay \u25be")
        else:
            self.delay_frame.grid_remove()
            self.delay_toggle.configure(text="Audio delay \u25b8")

    def on_jitter_slide(self, value):
        """While the slider moves: show the number only. The change is made when it is let go."""
        ms = int(round(float(value) / 10.0) * 10)
        self.audio_jitter.set(str(ms))
        self.jit_lbl.configure(text=f"{ms} ms")

    def apply_jitter(self, event=None):
        """Make the jitter in the box or on the slider the running one: it applies to what you hear, at once."""
        try:
            ms = int(self.audio_jitter.get())
        except ValueError:
            ms = None
        if ms is None:
            ms = int(round(self.jit_val.get()))
            self.audio_jitter.set(str(ms))
            return
        ms = max(20, min(1000, ms))
        self.audio_jitter.set(str(ms))
        self.jit_val.set(min(800, ms))
        if hasattr(self, "jit_lbl"):
            self.jit_lbl.configure(text=f"{ms} ms")
        node = self.audio_node
        if node is not None and getattr(node.args, "jitter_ms", None) != ms:
            node.set_jitter_ms(ms)
            self.append_log(f"Audio: jitter buffer {ms} ms")
        self.save_cfg()

    def on_latency_changed(self, event=None):
        """The device buffer is chosen when the streams are opened, so a change waits for a restart."""
        self.save_cfg()
        if self.audio_running():
            self.latency_pending = True
            self.append_log(f"Audio: the {self.audio_latency.get()} buffer applies when the audio restarts")

    def restart_audio(self):
        if not self.audio_running():
            return
        self.audio_stop()
        self.root.after(600, self.audio_start)               # let the sound devices close before they are opened again

    def delay_readout(self, st, now):
        """The line under the delay controls, once a second: where the buffer stands, and how often it has run dry."""
        self.drop_hist.append((now, st["underruns"]))
        while self.drop_hist and now - self.drop_hist[0][0] > 60:
            self.drop_hist.popleft()
        drops = st["underruns"] - self.drop_hist[0][1]
        frame = getattr(self.audio_node.args, "frame_ms", 10) if self.audio_node is not None else 10
        text = (f"Queue {st['buf'] * frame} ms of {self.audio_node.args.jitter_ms} ms. Dropouts in the last minute: "
                f"{drops}. Dropped to catch up: {st['dropped']}.")
        if st.get("device_ms") is not None:
            text += f" Sound device buffer: {st['device_ms']} ms."
        if self.latency_pending:
            text += " Restart audio to use the new buffer."
        self.delay_txt.set(text)

    def toggle_cal(self):
        self.show_cal = not self.show_cal
        self.apply_cal_visibility()
        self.fit_window(shrink=True)
        self.save_cfg()

    def apply_cal_visibility(self):
        if self.show_cal:
            self.cal_frame.grid()
            self.cal_toggle.configure(text="Calibration \u25be")
        else:
            self.cal_frame.grid_remove()
            self.cal_toggle.configure(text="Calibration \u25b8")

    @staticmethod
    def fmt_freq(hz):
        return "---.---.---" if hz is None else f"{hz:,}".replace(",", ".")

    def set_vfo_highlight(self, sel, split=False):
        """Light blue behind the operating VFO (always A: CAT cannot operate on B). With Raw CAT
        the captions say what each VFO does: A is RX and TX normally; with split on, A is RX
        only and B is TX."""
        raw = self.radio.units == "raw"
        for which, (fr, cap, val) in self.vfo_frames.items():
            on = which == sel
            bg = SEL_BLUE if on else self.vfo_normal_bg
            for w in (fr, cap):
                w.configure(bg=bg)
            val.set_bg(bg)
            text = "VFO " + which
            if raw:
                if split:
                    text += "  (RX)" if which == "A" else "  (TX)"
                elif on:
                    text += "  (RX/TX)"
            cap.configure(text=text)

    def on_vfo_click(self, which):
        """VFO A is always the operating VFO, so clicking it does nothing. Clicking VFO B swaps
        the two VFOs, so B's frequency moves into A. Click B again to swap back."""
        if which == "A":
            return
        if not self.radio.can_vfo:
            self.append_log("Swapping the VFOs needs the Raw CAT connection")
            return
        if not self.can_send():
            return
        s = self.radio.snapshot()
        if s["ptt"]:
            self.append_log("Not swapping the VFOs while transmitting")
            return
        if s["freq_b"] is None:
            self.append_log("VFO B's frequency is not known yet")
            return
        self.radio.swap_vfo()
        self.append_log(f"VFOs swapped: A was {self.fmt_freq(s['freq'])}, "
                        f"B was {self.fmt_freq(s['freq_b'])}")

    def on_split(self):
        """Toggle split. Split on: receive on VFO A, transmit on VFO B."""
        if not self.radio.can_split:
            return
        if not self.can_send():
            return
        s = self.radio.snapshot()
        if s["ptt"]:
            self.append_log("Not changing split while transmitting")
            return
        if s["split"] is None:
            self.append_log("The split state is not known yet; try again in a moment")
            return
        on = not s["split"]
        if on and self.radio.units == "raw" and s["freq_b"] is None:
            self.append_log("VFO B's frequency is not known yet")
            return
        self.radio.set_split(on)
        if on:
            where = f" ({self.fmt_freq(s['freq_b'])})" if s["freq_b"] is not None else ""
            self.append_log(f"Split ON: receive on VFO A, transmit on VFO B{where}")
        else:
            self.append_log("Split OFF: transmit on VFO A")

    # ---- frequency: digit scrolling and typed entry ---------------------------------
    def on_freq_change(self, which, hz):
        """Called by a digit tuner with a new frequency. Returns True if it was accepted."""
        if not self.radio.connected:
            self.append_log("Not connected")
            return False
        if which == "B" and not self.radio.can_vfo:
            self.append_log("Changing VFO B needs the Raw CAT connection")
            return False
        if self.radio.snapshot()["ptt"]:
            self.append_log("Not changing the frequency while transmitting")
            return False
        self.freq_hold[which] = (hz, time.time() + 1.5)
        self._pending_freq[which] = hz
        if self._freq_job.get(which) is None:          # a burst of wheel clicks sends one command
            self._freq_job[which] = self.root.after(70, lambda w=which: self._send_freq(w))
        return True

    def _send_freq(self, which):
        self._freq_job[which] = None
        hz = self._pending_freq.pop(which, None)
        if hz is not None:
            self.radio.set_freq(which, hz)

    def on_freq_entry(self, which):
        text = self.entry_var.get()
        if not text.strip():
            return
        try:
            hz = parse_frequency(text)
        except ValueError as exc:
            self.append_log(str(exc))
            return
        if self.on_freq_change(which, hz):
            self.vfo_frames[which][2].set_value(hz)
            self.append_log(f"VFO {which} -> {self.fmt_freq(hz)}")
            self.entry_var.set("")

    def show_freq(self, which, hz):
        hold = self.freq_hold.get(which)
        if hold and time.time() < hold[1] and hz != hold[0]:
            return                                      # keep what you set until the radio confirms
        fd = self.vfo_frames[which][2]
        if fd.value != hz:
            fd.set_value(hz)

    # ---- push to talk ---------------------------------------------------------------
    def ptt_toggle(self, event=None):
        """One click (or one press of the space bar) starts transmitting, the next stops it."""
        if self.ptt_down:
            self.ptt_release()
        else:
            self.ptt_press()

    def bind_space_ptt(self):
        """The space bar toggles PTT from anywhere in the window. A space typed into a text box
        is left alone, key auto-repeat is ignored, and the space bar no longer 'presses' a
        button that happens to have the keyboard focus."""
        self._space_held, self._space_job = False, None
        r = self.root
        for cls in ("TButton", "TCheckbutton", "TRadiobutton", "TCombobox", "TScale", "TNotebook"):
            r.bind_class(cls, "<KeyPress-space>", self.on_space_press)     # replaces the default
            r.bind_class(cls, "<KeyRelease-space>", self.on_space_release)
        r.bind_all("<KeyPress-space>", self.on_space_press)
        r.bind_all("<KeyRelease-space>", self.on_space_release)

    TYPING_WIDGETS = ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "Listbox")

    def _space_for_ptt(self, event):
        w = event.widget
        try:
            if w.winfo_toplevel() is not self.root:
                return False                     # a dialog or a drop-down list, not this window
            return w.winfo_class() not in self.TYPING_WIDGETS
        except tk.TclError:
            return False

    def on_space_press(self, event):
        if not self._space_for_ptt(event):
            return None                          # typing, or another window: do nothing here
        if self._space_job is not None:          # X11 auto-repeat: a release, then a press at once
            self.root.after_cancel(self._space_job)
            self._space_job = None
            return "break"
        if self._space_held:                     # auto-repeat on Windows and macOS
            return "break"
        self._space_held = True
        self.ptt_toggle()
        return "break"

    def on_space_release(self, event):
        if not self._space_for_ptt(event) or not self._space_held:
            return None
        if self._space_job is not None:
            self.root.after_cancel(self._space_job)
        self._space_job = self.root.after(60, self._space_clear)    # a repeat would cancel this
        return "break"

    def _space_clear(self):
        self._space_held, self._space_job = False, None

    def ptt_press(self, event=None):
        """Start transmitting. PTT lets go when you toggle it off, on a time-out, when the
        connection drops and when the panel closes (and, if you ask for it, when the window loses
        focus)."""
        if self.ptt_down:
            return
        if not self.radio.connected:
            self.append_log("PTT: not connected to the radio")
            return
        if self.tci_transmitting():
            self.tci.abort("the operator pressed PTT")      # the panel's PTT is also the stop button
            return
        if self.radio.snapshot().get("tuning") or self.tune_deadline:
            self.append_log("PTT: the antenna tuner is tuning")
            return
        if self.nr_cal.active:
            self.append_log("PTT: the noise calibration has the radio on another frequency; press "
                            "Cancel first")
            return
        self.ptt_down = True
        if self.audio_running() and self.has_mic_path() and not self.mic_on:
            self._ptt_auto_mic = True            # the microphone is live only while PTT is held
            self.mic_on = True
            self.mic_btn.configure(text="Mic: ON")
            self.apply_mic_gain()
        self.radio.set_ptt(True)
        self.ptt_lbl.configure(text=PTT_ON_TEXT, bg=RED, fg="white", relief="sunken")
        limit = float(self.cfg.get("ptt_timeout", PTT_TIMEOUT))
        self._ptt_job = self.root.after(
            int(limit * 1000), lambda: self.ptt_release(reason=f" (time-out after {limit:.0f} s)"))
        self.append_log("PTT on" + ("" if self.audio_running() else " (the audio is not running)"))

    def ptt_release(self, event=None, reason=""):
        if not self.ptt_down:
            return
        self.ptt_down = False
        if self._ptt_job is not None:
            self.root.after_cancel(self._ptt_job)
            self._ptt_job = None
        self.radio.set_ptt(False)
        self.root.after(150, lambda: self.radio.set_ptt(False))     # and once more, to be sure
        if self._ptt_auto_mic:
            self._ptt_auto_mic = False
            self.mic_on = False
            self.mic_btn.configure(text="Mic: OFF")
            self.apply_mic_gain()
        self.ptt_lbl.configure(text=PTT_IDLE_TEXT, bg=self.vfo_normal_bg, relief="raised")
        self.append_log("PTT off" + reason)

    def on_focus_out(self, event):
        """Clicking another window does NOT stop PTT. Set "ptt_release_on_focus_loss": true in
        the settings file if you would rather it let go when the window loses focus."""
        if (event.widget is self.root and self.ptt_down
                and self.cfg.get("ptt_release_on_focus_loss", False)):
            self.ptt_release(reason=" (the window lost focus)")

    def update_ptt(self):
        if self.ptt_down and not self.radio.connected:
            self.ptt_release(reason=" - connection lost; the radio's TX time-out (menu 036) "
                                    "will end the transmission")
        if not self.ptt_down:
            ready = self.radio.connected and self.radio.can_ptt
            self.ptt_lbl.configure(fg="#222222" if ready else "#999999",
                                   cursor="hand2" if ready else "")

    # ---- AGC --------------------------------------------------------------------------
    def on_agc(self, event=None):
        label = self.agc_var.get()
        code = self.radio.AGC_SET.get(label)
        if code is None or not self.radio.connected:
            return
        self.agc_hold_until = time.time() + 1.5
        self.radio.set_agc(code)
        self.append_log(f"AGC -> {label}")

    def update_agc(self, s, now):
        ok = self.radio.connected and s["agc"] is not None
        self.agc_cb.configure(state="readonly" if ok else "disabled")
        if not self.radio.connected:
            self.agc_var.set("")
        elif ok and now >= self.agc_hold_until:
            name = self.radio.AGC_NAME.get(s["agc"], "")
            if name and self.agc_var.get() != name:
                self.agc_var.set(name)

    # ---- C4FM / FM ------------------------------------------------------------------
    def on_c4fm(self):
        s = self.radio.snapshot()
        if s["freq"] is None or s["freq"] < 100_000_000:
            self.append_log("C4FM is only used on 144 and 430 MHz")
            return
        if not self.can_send():
            return
        if s["ptt"]:
            self.append_log("Not changing the mode while transmitting")
            return
        target = "FM" if s["mode"] == "C4FM" else "C4FM"
        self.pending_mode = (target, time.time())
        self.mode_var.set(LABEL_OF.get(target, target))
        self.radio.set_mode(target)
        self.append_log(f"Mode -> {LABEL_OF.get(target, target)}")

    # ---- bandwidth --------------------------------------------------------------------
    def on_bw_slide(self, value):
        if self._bw_updating or not self._bw_steps:
            return
        pos = max(0, min(len(self._bw_steps) - 1, int(round(float(value)))))
        hz = self._bw_steps[pos]
        self.bw_label.set(f"{hz} Hz")
        self.bw_hold_until = time.time() + 1.5
        self._bw_target = hz
        if self._bw_job is not None:
            self.root.after_cancel(self._bw_job)
        self._bw_job = self.root.after(180, self._send_bw)    # send when the slider settles

    def _send_bw(self):
        self._bw_job = None
        s = self.radio.snapshot()
        fam = bw_family(s["mode"], s["data_mode"])
        if fam is None or self._bw_target is None or not self.radio.connected:
            return
        cur = bool(s["narrow"])
        narrow, idx = bw_plan(fam, self._bw_target, cur)
        self.radio.set_bandwidth(narrow, idx, narrow != cur)
        self.append_log(f"Bandwidth -> {self._bw_target} Hz")

    def update_bandwidth(self, s, now):
        fam = bw_family(s["mode"], s["data_mode"]) if self.radio.can_bw else None
        if fam != self._bw_family:                       # a different mode: new range for the slider
            self._bw_family = fam
            self._bw_steps = bw_steps(fam) if fam else []
            self.bw_scale.configure(to=max(1, len(self._bw_steps) - 1))
        known = fam and self.radio.connected and s["bw_idx"] is not None and s["narrow"] is not None
        if not known:
            self.bw_scale.state(["disabled"])
            if not self.radio.can_bw:
                self.bw_label.set("Raw CAT only")
            elif not self.radio.connected or s["mode"] is None:
                self.bw_label.set("--")
            else:
                self.bw_label.set("fixed" if fam is None else "--")
            return
        self.bw_scale.state(["!disabled"])
        if now < self.bw_hold_until:
            return                                       # you are moving it: do not fight the poll
        hz = bw_hz(fam, s["narrow"], s["bw_idx"])
        if hz in self._bw_steps:
            self._bw_updating = True
            self.bw_scale.set(self._bw_steps.index(hz))
            self._bw_updating = False
        self.bw_label.set("--" if hz is None else f"{hz} Hz")

    def calibrate_s9(self):
        s = self.radio.snapshot()
        if self.radio.units != "raw":
            messagebox.showinfo("Calibrate", "With the Hamlib connection the S meter is "
                                "already calibrated by Hamlib.")
            return
        raw = s["s_raw"]
        if s["ptt"] or raw is None or raw <= 0:
            messagebox.showinfo("Calibrate", "Receive a signal you know to be S9 (read it on "
                                "the radio's own meter), then press Cal S9.")
            return
        self.s9_raw, self.s9_calibrated = raw, True
        self.save_cfg()
        self.append_log(f"S9 reference set to raw {raw}")

    def update_cal_text(self):
        self.cal_txt.set(f"corrections: PO {len(self.cal['po'])}, "
                         f"SWR {len(self.cal['swr'])}")

    def save_cfg(self):
        self.ports[self.backend] = self.port.get()
        data = dict(host=self.host.get(), backend=self.backend,
                    port_hamlib=self.ports["hamlib"], port_cat=self.ports["cat"],
                    geometry2=self.root.geometry(),
                    cal_po=self.cal_sets["hamlib"]["po"], cal_swr=self.cal_sets["hamlib"]["swr"],
                    cal_po_raw=self.cal_sets["cat"]["po"], cal_swr_raw=self.cal_sets["cat"]["swr"],
                    tune_confirm=self.cfg.get("tune_confirm", False),
                    ptt_timeout=self.cfg.get("ptt_timeout", PTT_TIMEOUT),
                    ptt_release_on_focus_loss=self.cfg.get("ptt_release_on_focus_loss", False),
                    show_cal=self.show_cal,
                    log_hidden=self.log_hidden,
                    band_memory=self.band_mem,
                    auto_connect=bool(self.cfg.get("auto_connect", True)),
                    **(self.cw_window.settings() if hasattr(self, "cw_window") else {}),
                    **(dict(rx_filters=self.filter_tab.settings()) if hasattr(self, "filter_tab") else {}),
                    s9_raw=self.s9_raw if self.s9_calibrated else None)
        if self.audio_ready:
            data.update(audio_mode=self.audio_mode.get(),
                        nr_on=self.nr_on.get(), nr_level=int(self.nr_level.get()),
                        tci_on=self.tci_on.get(), tci_port=self.tci_port.get().strip(),
                        tci_level=int(round(self.tci_level.get())),
                        audio_all_devices=self.audio_all_devices.get(),
                        audio_host=self.audio_host.get().strip(), audio_codec=self.audio_codec.get(),
                        audio_port=self.audio_port.get(), audio_jitter=self.audio_jitter.get(),
                        audio_latency=self.audio_latency.get(), show_delay=self.show_delay,
                        audio_rx_pct=self.a_rx_pct, audio_tx_pct=self.a_tx_pct,
                        audio_devices=self.a_want,
                        audio_adv=dict(rate=self.audio_rate.get(), frame=self.audio_frame.get(),
                                       pace=self.audio_pace.get(), stereo=self.audio_stereo.get(),
                                       bitrate=self.audio_bitrate.get(), bw=self.audio_bw.get(),
                                       signal=self.audio_signal.get(), fec=self.audio_fec.get(),
                                       loss=self.audio_loss.get(), show=self.a_show_adv))
        try:
            CFG_FILE.write_text(json.dumps(data, indent=2))
        except OSError:
            pass

    # ---- actions ------------------------------------------------------------------
    def toggle_connect(self):
        if self.radio.thread is not None and not self.radio.stop_evt.is_set():
            if self.ptt_down:
                self.ptt_release(reason=" (disconnecting)")
                time.sleep(0.3)                      # let the release reach the radio first
            self.radio.disconnect()
            self.conn_btn.configure(text="Connect")
            self.host_e.configure(state="normal")
            self.port_e.configure(state="normal")
            self.backend_cb.configure(state="readonly")
            return
        try:
            port = int(self.port.get())
        except ValueError:
            messagebox.showerror("Port", "The port must be a number.")
            return
        host = self.host.get().strip()
        if not host:
            messagebox.showerror("Host", "Enter the server's host name or IP address.")
            return
        self.radio.connect(host, port)
        self.conn_btn.configure(text="Disconnect")
        self.host_e.configure(state="disabled")
        self.port_e.configure(state="disabled")
        self.backend_cb.configure(state="disabled")
        self.save_cfg()

    def auto_audio(self):
        """Start the audio at the last known server too, as the radio was, if it was set up before. It never shows a
        dialog: whatever stops it is logged (the Audio tab says more, and Start audio tries again)."""
        if not self.cfg.get("auto_connect", True) or not getattr(self, "audio_ready", False):
            return
        if not self.cfg.get("audio_mode") or self.audio_running():
            return                                          # never set up, or already running
        self.append_log("Auto-connect: starting the audio at the last server")
        self.audio_start(quiet=True)

    def can_send(self):
        if not self.radio.connected:
            self.append_log("Not connected")
            return False
        return True

    def on_mode(self, _event=None):
        ham = HAM_OF.get(self.mode_var.get())
        if ham and self.can_send():
            self.pending_mode = (ham, time.time())
            self.radio.set_mode(ham)
            self.append_log(f"Mode -> {self.mode_var.get()}")

    def on_power(self, _event=None):
        try:
            watts = int(self.power_var.get().split()[0])
        except (ValueError, IndexError):
            return
        if self.can_send():
            self.pending_power = (watts, time.time())
            self.radio.set_power(watts)
            self.append_log(f"Power -> {watts} W")

    def on_tuner(self):
        """Toggle the internal ATU: ON puts it in line, OFF bypasses it."""
        s = self.radio.snapshot()
        if self.tune_deadline or s.get("tuning"):
            return                      # tuning in progress; use the Tune button
        if not self.can_send():
            return
        if s["tuner"] is None:
            self.append_log("The ATU state is not known yet; try again in a moment")
            return
        on = not s["tuner"]
        self.radio.set_tuner(on)
        self.append_log("ATU -> " + ("ON (in line)" if on else "OFF (bypassed)"))

    def on_tune(self):
        if not self.can_send():
            return
        if self.nr_cal.active:
            self.append_log("Tune: the noise calibration has the radio on another frequency; press "
                            "Cancel first")
            return
        if self.tune_deadline or self.radio.snapshot().get("tuning"):   # already tuning: stop
            self.radio.tune_stop()
            self.tune_deadline = 0.0
            self.append_log("Tuning stop requested")
            return
        if self.cfg.get("tune_confirm", False):        # off unless you turn it on in the settings file
            if not messagebox.askokcancel(
                    "Start tuning",
                    "The tuner transmits a carrier while it tunes.\n\nMake sure the antenna "
                    "(or dummy load) is connected and the frequency is clear.\n\n"
                    "Start tuning?"):
                return
        self.radio.tune_start()
        self.tune_deadline = time.time() + TUNE_TIMEOUT
        self.append_log("Tuning started")

    def on_power_switch(self, on):
        if not self.radio.can_power:
            self.append_log("Power control needs the Raw CAT connection")
            return
        if not self.radio.connected:
            self.append_log("Not connected")
            return
        if not on and self.radio.snapshot()["ptt"]:
            messagebox.showinfo("Power off", "The radio is transmitting. Stop transmitting first.")
            return
        word = "on" if on else "off"
        self.radio.power(on)
        self.append_log(f"Power {word.upper()} requested (dummy data, then PS{int(on)}; "
                        f"after {POWER_WAIT} s)")

    def calibrate(self, which):
        s = self.radio.snapshot()
        raw = self.radio.units == "raw"
        if raw:
            reading = s["po_raw"] if which == "po" else s["swr_raw"]
        else:
            reading = s["po_w"] if which == "po" else s["swr"]
        floor = 1.0 if (which == "swr" and not raw) else 0
        if not s["ptt"] or reading is None or reading <= floor:
            messagebox.showinfo("Calibrate", "Transmit first (for example into a dummy "
                                "load) so there is a reading to correct.")
            return
        unit = "power in watts" if which == "po" else "SWR (for example 1.5)"
        shown = f"the radio reports raw {reading}" if raw else f"Hamlib reports {reading:.2f}"
        val = simpledialog.askfloat("Calibrate", f"Actual {unit} when {shown}:",
                                    parent=self.root, minvalue=0.0)
        if val is None:
            return
        tol = 0.05 if (which == "swr" and not raw) else 0.5
        self.cal[which] = [p for p in self.cal[which] if abs(p[0] - reading) > tol] + [(reading, val)]
        self.update_cal_text()
        self.save_cfg()
        self.append_log(f"Correction point added: {which.upper()} {reading:g} -> {val}")

    def clear_cal(self):
        if messagebox.askyesno("Clear corrections", "Remove all correction points?"):
            self.cal["po"], self.cal["swr"] = [], []
            self.update_cal_text()
            self.save_cfg()

    def on_close(self):
        for job in ("_tick_id", "_auto_audio_id"):                 # nothing may fire into a window that is gone
            try:
                self.root.after_cancel(getattr(self, job))
            except (AttributeError, tk.TclError):
                pass
        if self.nr_cal.active:
            self.nr_cal.abort("closing")
            time.sleep(0.5)                          # let the retune reach the radio first
        if self.ptt_down:
            self.ptt_release(reason=" (closing)")
            time.sleep(0.3)                          # let the release reach the radio first
        self.cw_window.shutdown()
        self.save_cfg()
        self.tci_stop()
        self.audio_stop() if self.audio_running() else None
        self.radio.disconnect()
        self.root.destroy()

    # ---- periodic update ------------------------------------------------------------
    def tick(self):
        """Runs ten times a second. If something in it fails, the panel says so once and keeps
        running: the PTT time-out, the meters and the frequency all depend on this loop."""
        try:
            self._tick()
        except Exception as exc:
            key = (type(exc).__name__, str(exc))
            if key not in self._tick_errors:
                self._tick_errors.add(key)
                self.append_log(f"Internal error (the panel keeps running): {key[0]}: {key[1]}")
                traceback.print_exc()
        finally:
            self._tick_id = self.root.after(100, self.tick)

    def _tick(self):
        try:
            while True:
                self.append_log(self.logq.get_nowait())
        except queue.Empty:
            pass
        now = time.time()
        self.tci_refresh(now)
        s = self.radio.snapshot()
        connected = self.radio.connected
        fresh = connected and (now - s["last_rx"]) < STALE_AFTER
        if not self.radio.thread or self.radio.stop_evt.is_set():
            self.status.set("Not connected")
        elif not connected:
            self.status.set("Connecting...")
        elif not fresh:
            self.status.set("No reply (radio off?)" if self.radio.units == "raw"
                            else "No reply from radio")
        else:
            self.status.set("Connected")
        self.status_lbl.configure(foreground=GREEN if fresh else AMBER if connected else GREY)

        self.show_freq("A", s["freq"])
        self.show_freq("B", s["freq_b"])
        tx_vfo = s["vfo_sel"] or "A"                 # the VFO that transmits (CAT: FT)
        split = bool(s["split"])
        if (split, self.radio.units) != self._vfo_shown:
            self._vfo_shown = (split, self.radio.units)
            self.set_vfo_highlight("A", split)       # VFO A is the operating VFO
        tx_freq = s["freq_b"] if (tx_vfo == "B" and s["freq_b"] is not None) else s["freq"]
        if tx_freq is not None:
            hf = tx_freq <= 100_000_000
            if hf != self.band_hf:
                self.band_hf = hf
                self.power_cb.configure(values=[f"{p} W" for p in (POWERS_HF if hf else POWERS_VHF)])
        if s["mode"]:
            pm, pmt = self.pending_mode
            label = LABEL_OF.get(s["mode"], s["mode"])
            if not (pm and now - pmt < 1.5 and s["mode"] != pm) and self.mode_var.get() != label:
                self.mode_var.set(label)
        pw, pwt = self.pending_power
        if s["power_w"] is not None and not (pw and now - pwt < 1.5 and s["power_w"] != pw):
            text = f"{s['power_w']} W"
            if self.power_var.get() != text:
                self.power_var.set(text)

        transmitting = bool(s["ptt"])
        tuning = (bool(self.tune_deadline) and transmitting) or bool(s.get("tuning"))
        if not fresh:
            self.state_lbl.configure(text="--", bg=GREY)
        elif tuning:
            self.state_lbl.configure(text="TUNING", bg=AMBER)
        elif transmitting:
            self.state_lbl.configure(text="TX", bg=RED)
        else:
            self.state_lbl.configure(text="RX", bg=GREEN)

        if self.tune_deadline:
            started = self.tune_deadline - TUNE_TIMEOUT
            if not transmitting and now > started + 2.0:
                self.tune_deadline = 0.0                # tuning has finished by itself
            elif now > self.tune_deadline:
                self.tune_deadline = 0.0
                if transmitting:                        # still keyed after the time limit
                    self.radio.tune_stop()
                    self.append_log("Tuning timed out - stop sent")
        self.tune_btn.configure(
            text="Stop tune" if (self.tune_deadline or s.get("tuning")) else "Tune")
        if self.tune_deadline or s.get("tuning"):
            led = YELLOW if int(now * 3) % 2 else "#6b5a00"          # flashes while tuning
        else:
            led = GREY if s["tuner"] is None else YELLOW if s["tuner"] else GREEN
        if led != self._atu_led_color:
            self._atu_led_color = led
            self.atu_led.itemconfigure(self.atu_dot, fill=led)

        vhf = s["freq"] is not None and s["freq"] >= 100_000_000
        self.c4fm_btn.configure(
            text="C4FM: " + ("--" if s["mode"] is None else "ON" if s["mode"] == "C4FM" else "OFF"),
            state="normal" if (self.radio.connected and vhf) else "disabled")
        self.update_band(s)
        self.update_bandwidth(s, now)
        self.update_agc(s, now)
        self.update_ptt()
        self.update_audio(now)
        self.nr_cal.step()
        self.filter_tab.refresh()
        if self.nb.select() == str(self.function_tab):
            self.function_tab.refresh()
        self.cw_window.refresh()
        if self.nb.select() == str(self.settings_tab):
            self.settings_tab.refresh()
        self.split_btn.configure(
            text="Split: " + ("--" if s["split"] is None else "ON" if s["split"] else "OFF"),
            state="normal" if (self.radio.can_split and self.radio.connected) else "disabled")
        can = "normal" if (self.radio.can_power and self.radio.connected) else "disabled"
        self.pon_btn.configure(state=can)
        self.poff_btn.configure(state=can)
        self.update_meters(s, fresh and transmitting, now)

    @staticmethod
    def alc_fraction(s, raw_mode):
        """The ALC reading as a fraction of the radio's own meter scale (see ALC_SCALE)."""
        raw = ((s["alc_raw"] or 0) / 255) if raw_mode else (s["alc"] or 0.0)
        return min(1.0, raw * ALC_SCALE)

    def update_s_meter(self, s, now):
        rx_live = (self.radio.connected and not s["ptt"]
                   and (now - s["last_rx"]) < STALE_AFTER)
        if self.radio.units == "raw":
            raw = s["s_raw"]
            if rx_live and raw is not None:
                s9 = max(1, self.s9_raw)
                if raw <= s9:
                    label = f"S{9.0 * raw / s9:.0f}"
                else:
                    label = f"S9+{60.0 * (raw - s9) / max(1, 255 - s9):.0f} dB"
                self.bars["s"].set(raw / 255, BLUE if raw <= s9 else AMBER)
                # a "~" means the S scale is still approximate (press Cal S9 to fix it)
                self.texts["s"].set(f"{'' if self.s9_calibrated else '~'}{label} ({raw})")
                return
        else:
            db = s["s_db"]                      # Hamlib: dB relative to S9
            if rx_live and db is not None:
                label = f"S{max(0.0, 9 + db / 6):.0f}" if db <= 0 else f"S9+{db:.0f} dB"
                self.bars["s"].set((db + 54) / 114, BLUE if db <= 0 else AMBER)
                self.texts["s"].set(label)
                return
        self.bars["s"].set(0, GREY)
        self.texts["s"].set("--")

    def update_meters(self, s, live, now):
        self.update_s_meter(s, now)
        hinted = now < self.cw_live_until                   # keying CW: the readings exist only while the key is down
        live = live or hinted

        def held(name, value):
            """While keying, hold the highest reading for 0.7 s: the polls are few and the elements short."""
            if not hinted:
                self.meter_hold.pop(name, None)
                return value
            old, t = self.meter_hold.get(name, (0, 0.0))
            if value >= old or now - t > 0.7:
                self.meter_hold[name] = (value, now)
                return value
            return old
        raw_mode = self.radio.units == "raw"
        full_scale = 100.0 if self.band_hf else 50.0
        # power out
        po_read = held("po", (s["po_raw"] if raw_mode else s["po_w"]) or 0)
        true_po = interp(self.cal["po"], po_read, 0.0)
        watts = true_po if true_po is not None else (None if raw_mode else po_read)
        if live:
            frac = watts / full_scale if watts is not None else po_read / 255
            if frac >= self.po_peak or now - self.po_peak_t > 2.5:
                self.po_peak, self.po_peak_t = frac, now
            self.bars["po"].set(frac, BLUE, self.po_peak)
            if watts is None:
                self.texts["po"].set(f"raw {po_read} (uncal.)")
            elif true_po is None:
                self.texts["po"].set(f"{watts:.0f} W")
            else:
                src = f"raw {po_read}" if raw_mode else f"Hamlib {po_read:.0f}"
                self.texts["po"].set(f"{watts:.0f} W ({src})")
        else:
            if now - self.po_peak_t > 2.5:
                self.po_peak = 0.0
            self.bars["po"].set(0, GREY, self.po_peak if self.po_peak else None)
            self.texts["po"].set("--")
        # SWR
        swr_read = held("swr", (s["swr_raw"] or 0) if raw_mode else (s["swr"] or 1.0))
        true_swr = interp(self.cal["swr"], swr_read, 1.0)
        ratio = true_swr if true_swr is not None else (None if raw_mode else swr_read)
        if live and ratio is None:
            self.bars["swr"].set(swr_read / 255, BLUE)
            self.texts["swr"].set(f"raw {swr_read} (uncal.)")
        elif live:
            color = RED if ratio >= 3.0 else AMBER if ratio >= 2.0 else BLUE
            self.bars["swr"].set(min(1.0, (ratio - 1.0) / 4.0), color)   # 1:1 .. 5:1 across the bar
            self.texts["swr"].set(f"{ratio:.1f} : 1")
        else:
            self.bars["swr"].set(0, GREY)
            self.texts["swr"].set("--")
        self.tci_meter = ((watts or 0.0) if live else 0.0, (ratio or 1.0) if live else 1.0)
        # ALC
        alc = held("alc", self.alc_fraction(s, raw_mode))
        if live:
            shown = round(100 * alc)                # the colour follows the number that is shown
            color = RED if shown > 100 * ALC_BAD else AMBER if shown > 100 * ALC_WARN else GREEN
            self.bars["alc"].set(alc, color)
            self.texts["alc"].set(f"{100 * alc:.0f}%")
        else:
            self.bars["alc"].set(0, GREY)
            self.texts["alc"].set("--")


def set_window_icon(root):
    """Show the panel's icon on the window (the Dock on a Mac). A packaged app already has its
    icon built in; this is for running the script directly from the repository."""
    for d in _app_dirs():
        path = os.path.join(d, "packaging", "icons", "ft991a_128.png")
        if os.path.isfile(path):
            try:
                root.iconphoto(True, tk.PhotoImage(file=path))
            except tk.TclError:
                pass
            return


LICENSE_FILES = ("LICENSE", "NOTICE.md", "THIRD-PARTY-LICENSES.txt")
LICENSE_NOTICE = """{name} {version}
Copyright (C) 2026  Charles W. Powell, NK8O

This program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even
the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public
License for more details.

You should have received a copy of the GNU General Public License along with this program. If not, see
<https://www.gnu.org/licenses/>.
"""


def license_dir():
    """The folder with LICENSE, NOTICE.md and THIRD-PARTY-LICENSES.txt: inside a packaged program (the
    build puts them in a "licenses" folder, which in a Mac app is in Contents/Resources), or beside this
    file when the program is run from its source. None if they are not there."""
    here = Path(__file__).resolve().parent
    bases = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        bases += [Path(bundle) / "licenses", Path(bundle).parent / "Resources" / "licenses"]
    bases += [Path(sys.executable).resolve().parent / "licenses", here, here / "licenses"]
    for d in bases:
        if all((d / name).is_file() for name in LICENSE_FILES):
            return d
    return None


LICENSE_PARTS = {"full": "LICENSE", "credits": "NOTICE.md", "third-party": "THIRD-PARTY-LICENSES.txt"}
LICENSE_HOME = "https://github.com/cwpowell/FT-991a-Companion"


def show_license(what="notice"):
    """What --license prints: the GPL notice, or one of the three texts in full."""
    d = license_dir()
    if what != "notice":
        if d is None:
            print(f"The licence files were not found next to the program. They are in {LICENSE_HOME}")
            return 1
        print((d / LICENSE_PARTS[what]).read_text(encoding="utf-8"))
        return 0
    print(LICENSE_NOTICE.format(name=APP_NAME, version=__version__))
    print("More:  --license full         the GNU General Public License, version 3")
    print("       --license credits      credits, and where the source code is")
    print("       --license third-party  the licences of the software that is included")
    print("       --save-license FOLDER  copy the three files into a folder")
    print(f"Source code: {LICENSE_HOME}")
    return 0


def save_license(folder):
    """Copy LICENSE, NOTICE.md and THIRD-PARTY-LICENSES.txt into a folder (a packaged program keeps
    them inside itself, and a Windows program has no console to print them on)."""
    d = license_dir()
    if d is None:
        print(f"The licence files were not found next to the program. They are in {LICENSE_HOME}")
        return 1
    import shutil
    target = Path(folder).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    for name in LICENSE_FILES:
        shutil.copyfile(d / name, target / name)
    print(f"Copied {', '.join(LICENSE_FILES)} to {target}")
    return 0


def run_selftest(path):
    """Write a short report of what this (packaged) program can see: Tk, the sound library,
    the Opus library, the TCI server. A build runs it to prove that everything was really bundled. Returns the
    exit code: 1 if anything failed."""
    rows = []

    def check(name, fn):
        try:
            rows.append(("OK  ", name, str(fn())))
        except Exception as exc:
            rows.append(("FAIL", name, f"{type(exc).__name__}: {exc}"))

    def need(ok, why):
        if not ok:
            raise RuntimeError(why)

    check("panel version", lambda: __version__)
    check("python", lambda: f"{sys.version.split()[0]} on {sys.platform}, "
                            f"packaged={bool(getattr(sys, 'frozen', False))}")
    check("tkinter and Tcl", lambda: "Tcl " + tk.Tcl().eval("info patchlevel"))

    def sound():
        need(AUDIO_OK, AUDIO_ERR)
        return f"sounddevice {sd.__version__}, {sd.get_portaudio_version()[1]}"

    def opus():
        need(HAVE_OPUS, OPUS_ERR)
        version = opuslib.api.info.get_version_string()
        if isinstance(version, bytes):
            version = version.decode("ascii", "replace")
        return f"{version} (shipped with the program: {_bundled_opus or 'no, using the system copy'})"

    check("sounddevice and PortAudio", sound)
    check("Opus library", opus)

    def numpy_ok():
        need(HAVE_NUMPY, "numpy is not installed, so noise reduction is off")
        nr = SpectralNR(48000)                      # a real pass through the FFT, not just the import
        nr.enabled = True
        for _ in range(4):
            out = nr.process(bytes(960))
        need(len(out) == 960, "the noise reduction returned the wrong amount of audio")
        return f"numpy {np.__version__}, noise reduction ran"

    check("numpy (noise reduction)", numpy_ok)

    def tci_server():
        import ft991tci                             # loaded only when TCI is turned on, so easily left out
        return f"ft991tci, {ft991tci.TciBridge.__name__}"

    check("TCI server", tci_server)

    def licences():
        d = license_dir()
        if d:
            return f"{', '.join(LICENSE_FILES)} in {d}"
        need(not getattr(sys, "frozen", False),
             "the licence files (LICENSE, NOTICE.md, THIRD-PARTY-LICENSES.txt) are not inside the "
             "packaged program")
        return "not next to this file (fine when it is run on its own)"

    check("licence files", licences)

    def midi_library():
        import importlib.util
        if importlib.util.find_spec("rtmidi") is None:          # is it there? (it is only ever loaded in the MIDI helper process)
            need(not getattr(sys, "frozen", False), "python-rtmidi is not inside the packaged program")
            return "not installed (fine when run from source: the HaliKey is off)"
        return "python-rtmidi (the HaliKey MIDI)"

    check("MIDI library", midi_library)
    text = "\n".join(f"{status} {name}: {detail}" for status, name, detail in rows) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(text, end="")
    return 1 if any(status == "FAIL" for status, _, _ in rows) else 0


def main():
    ap = argparse.ArgumentParser(description="FT-991A remote panel")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    ap.add_argument("--host", help="server host (connects immediately)")
    ap.add_argument("--port", type=int, help="TCP port: rigctld (default 4532) or the ser2net port")
    ap.add_argument("--backend", choices=("hamlib", "cat"),
                    help="hamlib = rigctld (default); cat = raw Yaesu CAT through ser2net")
    ap.add_argument("--license", nargs="?", const="notice", choices=("notice", "full", "credits", "third-party"),
                    help="show the licence (GNU GPL version 3 or later) and exit; 'full' prints the whole "
                         "GPL, 'credits' the notices, 'third-party' the licences of the included software")
    ap.add_argument("--rtmidi-probe", metavar="FILE", help=argparse.SUPPRESS)      # used by the panel itself
    ap.add_argument("--midi-helper", metavar="PORT", help=argparse.SUPPRESS)       # the MIDI helper process
    ap.add_argument("--save-license", metavar="FOLDER",
                    help="copy the licence files (LICENSE, NOTICE.md, THIRD-PARTY-LICENSES.txt) into FOLDER and exit")
    ap.add_argument("--selftest", metavar="FILE",
                    help="check that Tk, the sound library and Opus are present, write the "
                         "report to FILE and exit (used by the installer builds)")
    args = ap.parse_args()
    if args.midi_helper:
        return midi_helper_main(int(args.midi_helper))
    if args.rtmidi_probe:
        return rtmidi_probe(args.rtmidi_probe)
    if args.license:
        return show_license(args.license)
    if args.save_license:
        return save_license(args.save_license)
    if args.selftest:
        return run_selftest(args.selftest)
    root = tk.Tk()
    set_window_icon(root)

    def show_error(exc_type, exc, tb):
        import traceback
        traceback.print_exception(exc_type, exc, tb)
        messagebox.showerror("Unexpected error", f"{exc_type.__name__}: {exc}")

    root.report_callback_exception = show_error
    Panel(root, args)
    root.mainloop()


if __name__ == "__main__":
    sys.exit(main())
