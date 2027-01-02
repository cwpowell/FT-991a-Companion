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

"""The main window (Qt 6), laid out as K3panel's: the Radio, Audio and Server tabs, with Connect and a line that says
what is going on below them. It is also the CW window's host (see ft991cwwin.py)."""
import json
import os
import queue
import time
import types
from pathlib import Path

from PyQt6.QtCore import QByteArray, Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from ft991audio import (AUDIO_OK, FILTER_GROUPS, FILTER_MIN_WIDTH, HAVE_NUMPY, HAVE_OPUS, LATENCY_CHOICES, NR_LEVELS,
                        NoiseCalibrator)
from ft991cat import (BACKENDS, BAND_BY_NAME, BANDS, FREQ_MAX, FREQ_MIN, LABEL_OF, MODES, CatRadio, Radio, band_of, bw_family, bw_hz,
                      bw_plan, bw_steps, parse_frequency)
from ft991cwwin import CwWindow
from ft991link import AudioLink, audio_whole, filter_group, play_test_tone
from ft991tci import RadioRef, TciBridge, TciHost
from ft991knobs import PowerMate, ShuttleXpress
from ft991tabs import FunctionTab, MenuTab
from ft991widgets import (TIGHT_BOXES, FrequencyDisplay, MeterBar, OneLine, RadioFunctions, WheelGuard, WheelLabel)

SETTINGS_FILE = Path.home() / ".ft991a-companion.json"
OLD_SETTINGS = (Path.home() / ".ft991a-panel.json", Path.home() / ".ft991a_panel.json")
STALE_AFTER = 3.0                 # seconds without a reply before what is shown is greyed out
PTT_LIMIT = 120.0                 # seconds: PTT lets go by itself
TUNE_LIMIT = 25.0                 # seconds before a tuning cycle that is stuck is stopped
ALC_SCALE = 2.0                   # the radio's own ALC meter is at mid-scale when CAT says a quarter
TCI_PORT = 40003                  # K4-Companion uses 40001 and K3panel 40002
NR_HOLD = 1.5                     # seconds after transmitting before SSNR follows the noise again
# What a knob can adjust, as in K3panel
KNOB_FUNCTIONS = (("VFO A", "vfoa"), ("VFO B", "vfob"), ("CW speed", "wpm"), ("RIT", "rit"), ("XIT", "xit"),
                  ("Bandwidth", "bw"), ("Volume", "vol"))
KNOB_NAMES = {code: name for name, code in KNOB_FUNCTIONS}
POWERMATE_FUNCTIONS = ("vfoa", "rit", "wpm")          # a tap goes round these
SHUTTLE_DEFAULTS = ("vfoa", "vfob", "wpm", "rit", "bw")
KNOB_STATES = {"off": "off", "connected": "connected", "": "looking for it", "waiting": "not plugged in",
               "in use": "another program is using it (K3panel, or the maker's own driver)",
               "no access": "no permission to read it (see the udev rule in K3panel's notes)",
               "no hidapi": "it needs hidapi: python3 -m pip install hidapi",
               "no evdev": "it needs evdev: python3 -m pip install evdev"}
S9_RAW = 128                      # the S meter's reading at S9, unless it was calibrated


def load_settings():
    """This program's settings, or those of versions 1.x the first time."""
    for path in (SETTINGS_FILE,) + OLD_SETTINGS:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            continue
    return {}


def write_settings(data):
    """Written beside the file and moved over it, so that a crash cannot leave half a file."""
    part = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".part")
    part.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(part, SETTINGS_FILE)


def corrected(points, x, at_zero):
    """A meter reading by the correction points [(reading, true value), ...], or None if there are none."""
    pts = sorted({round(float(r), 3): float(v) for r, v in points if float(r) > 0}.items())
    if not pts:
        return None
    pts = [(0.0, float(at_zero))] + pts
    x = max(0.0, x)
    (x0, y0), (x1, y1) = next((p for p in zip(pts, pts[1:]) if x <= p[1][0]), (pts[-2], pts[-1]))
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def dotted(hz):
    return "—" if hz is None else f"{hz:,}".replace(",", ".")


class NoiseHost:
    """What the noise calibration (ft991audio.NoiseCalibrator) sees of the main window."""

    def __init__(self, window):
        self.w = window
        self.append_log, self.audio_running = window.log, lambda: window.audio.running

    radio = property(lambda self: self.w.radio)
    nr = property(lambda self: self.w.audio.nr)
    ptt_down = property(lambda self: bool(self.w.ptt_until))
    tune_deadline = property(lambda self: self.w.tune_until)

    def nr_refuse(self, text):
        self.w.tell(False, text.rstrip("."))

    def nr_say(self, text):
        self.w.nr_note.setText(text[:1].upper() + text[1:])
        self.w.nr_note_until = time.monotonic() + 15.0       # then the usual line comes back

    def nr_running(self, on):
        self.w.nr_cal_btn.setText("Cancel" if on else "Calibrate")

    def nr_turned_on(self):
        self.w.ssnr.setChecked(True)
        self.w.audio.set_ssnr(on=True)
        self.w.nr_mode = self.w.radio.snapshot()["mode"]


class TciView:
    """What the TCI server (ft991tci.TciHost) sees of the main window. It asks from its own threads: nothing here is Qt."""

    def __init__(self, window):
        self.w = window
        self.logq = types.SimpleNamespace(put=window.log)

    audio_node = property(lambda self: self.w.audio.node)
    radio = property(lambda self: self.w.radio)
    tci_meter = property(lambda self: self.w.tci_meter)
    ptt_down = property(lambda self: bool(self.w.ptt_until))
    tune_deadline = property(lambda self: self.w.tune_until)
    nr_cal = property(lambda self: self.w.nr_cal)
    cw_window = property(lambda self: types.SimpleNamespace(kb=self.w.cw.op))

    def s_meter_dbm(self):
        """The S meter in dBm: S9 is -73 dBm."""
        s, radio = self.w.radio.snapshot(), self.w.radio
        if radio.units != "raw":
            return -127 if s["s_db"] is None else -73 + s["s_db"]
        raw, s9 = s["s_raw"], self.w.s9()
        if raw is None:
            return -127
        return -73 - 6 * (9 - 9.0 * raw / s9) if raw <= s9 else -73 + 60.0 * (raw - s9) / (255 - s9)


class MainWindow(QWidget):
    def __init__(self, title, args):
        super().__init__()
        self.cfg = load_settings()
        self.logq = queue.Queue()
        self.radio = Radio(self.log)
        self.audio = AudioLink(self.cfg, self.log)
        self.address = ""                                  # a plain copy of the field: other threads read it
        self.busy = None                                   # why nothing else may key or tune now: other threads read it
        self.closing = False
        self.hold = {}                                     # control -> until when what the radio says is not shown on it
        self.to_send = {}                                  # VFO -> a frequency on its way
        self.band_mem = self._read_bands()
        self.ptt_until = self.tune_until = 0.0             # 0: not transmitting, not tuning
        self.meter_peak = {}
        self.live_until = 0.0                              # keying CW: show the transmit meters until then
        self.audio_wanted = False
        self.next_report = 0.0
        self.filter_shown = None
        self.nr_cal = NoiseCalibrator(NoiseHost(self))
        self.nr_note_until = self.nr_tx_until = 0.0
        self.nr_mode = None                                # the mode that the noise was measured in
        self.sent = {}                                     # VFO -> the frequency last sent to it
        self.clar_hz = 0                                   # the RIT and XIT offset that is shown
        self.sending = False                               # a timer is running that will send what is in to_send
        self.tci, self.tci_meter = None, (0.0, 1.0)        # the TCI server while it is on; (watts, SWR) for it
        self.tci_host = TciHost(TciView(self))
        self.audio.tap = self._tci_audio
        self.shuttle, self.powermate = ShuttleXpress(), PowerMate()
        self.ring, self.ring_ticks = 0, 0
        self.pm_down_at, self.pm_moved, self.pm_fine = 0.0, False, False
        self.fitted = False
        QApplication.instance().setStyleSheet(TIGHT_BOXES)
        self.setWindowTitle(title)
        if self.cfg.get("win_geom"):
            self.restoreGeometry(QByteArray.fromBase64(str(self.cfg["win_geom"]).encode("ascii", "ignore")))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)
        self.tabs = QTabWidget()
        self.radio_tab = self._scrolled(self._radio_tab())
        self.functions_tab, self.menu_tab = FunctionTab(self), MenuTab(self)
        for page, name in ((self.radio_tab, "Radio"), (self._scrolled(self.functions_tab), "Function"),
                           (self.menu_tab, "Menu"), (self._scrolled(self._audio_tab()), "Audio"),
                           (self._scrolled(self._knobs_tab()), "Knobs"), (self._scrolled(self._bridge_tab()), "Bridge")):
            self.tabs.addTab(page, name)
        self.server_tab = self._server_tab(args)
        self.tabs.addTab(self.server_tab, "Server")
        lay.addWidget(self.tabs)
        row = QHBoxLayout()
        self.lamp = QLabel()
        self.lamp.setFixedSize(14, 14)
        self.state = QLabel()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setMinimumWidth(100)
        self.connect_btn.clicked.connect(self.toggle_connect)
        for w in (self.lamp, self.state):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.connect_btn)
        lay.addLayout(row)
        self.status = OneLine("Not connected.")
        lay.addWidget(self.status)
        self.guards = [WheelGuard(self.tabs.widget(i)) for i in range(self.tabs.count())]
        for b in self.findChildren(QPushButton):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)       # the space bar is for PTT: it must not press a button
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        space.setAutoRepeat(False)
        space.activated.connect(self._space)
        self.address = self.host_edit.text().strip()
        self.cw = CwWindow(self)
        self.audio.mix = self.cw.op.sidetone.mix
        self._fill_devices()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(100)
        if self.cfg.get("cw_open"):
            self.cw.show()
        self.tci_on.setChecked(bool(self.cfg.get("tci_on", False)))      # (starts it)
        if args.host or self.address and self.auto.isChecked():
            QTimer.singleShot(200, self.toggle_connect)

    # ---- what the CW window asks of its host --------------------------------------------------------------------
    def log(self, text):
        self.logq.put(text)

    def save_cfg(self):
        try:
            write_settings(self.cfg)
        except OSError as exc:
            self.log(f"The settings could not be saved: {exc}")

    def default_host(self):
        return self.address

    def busy_reason(self):
        return self.busy

    def tell(self, ok, text):
        """What came of something. It is never a dialog."""
        self.log(text if ok else f"Not done: {text}")
        return ok

    def ask(self, title, text):
        """True if the operator agrees."""
        ok = QMessageBox.StandardButton.Ok
        return QMessageBox.warning(self, title, text + "\n\nChange it anyway?", ok | QMessageBox.StandardButton.Cancel,
                                   QMessageBox.StandardButton.Cancel) == ok

    # ---- the window's size -----------------------------------------------------------------------------------------
    @staticmethod
    def _scrolled(page):
        """A page that scrolls when the screen is too low for it, and looks the same when it is not."""
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        for w in (page, area.viewport()):
            w.setAutoFillBackground(False)
        area.setMinimumWidth(page.minimumSizeHint().width() + area.verticalScrollBar().sizeHint().width())
        return area

    def fit_to_screen(self):
        """As high as the Radio tab needs, or as it was left, but always inside what the Dock and the menu bar leave."""
        room = self.screen().availableGeometry()
        frame = self.frameGeometry().size() - self.size()
        if not self.cfg.get("win_geom"):
            page = self.radio_tab.widget()
            around = self.height() - self.radio_tab.viewport().height()
            self.resize(max(self.minimumSizeHint().width(), 480), page.sizeHint().height() + around)
        self.resize(min(self.width(), room.width() - frame.width()), min(self.height(), room.height() - frame.height()))
        at = self.frameGeometry()
        self.move(max(room.left(), min(at.left(), room.right() + 1 - at.width())),
                  max(room.top(), min(at.top(), room.bottom() + 1 - at.height())))

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self.fitted:
            self.fitted = True
            QTimer.singleShot(0, self.fit_to_screen)       # (its title bar is known only when it is on the screen)

    # ---- the Radio tab ----------------------------------------------------------------------------------------------
    @staticmethod
    def _button(text, slot=None, tip="", check=False, width=None):
        b = QPushButton(text)
        b.setCheckable(check)
        b.setToolTip(tip)
        if slot:
            b.clicked.connect(slot)
        if width:
            b.setFixedWidth(width)
        return b

    @staticmethod
    def _slider(lo, hi, value, slot, tip=""):
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setValue(value)
        s.setToolTip(tip)
        s.valueChanged.connect(slot)
        return s

    def _radio_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(2, 1, 2, 1)
        lay.setSpacing(2)

        box = QGroupBox("VFO")
        g = QGridLayout(box)
        self.vfo, self.vfo_name, self.entry = {}, {}, {}
        for col, v in enumerate("AB"):
            name = QLabel(f"VFO {v}")
            name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            show = FrequencyDisplay()
            show.tuned.connect(lambda hz, k=v: self.tune(k, hz))
            entry = QLineEdit()
            entry.setPlaceholderText(f"{v} MHz → Enter")
            entry.returnPressed.connect(lambda k=v: self._typed(k))
            for r, x in enumerate((name, show, entry)):
                g.addWidget(x, r, col)
            self.vfo[v], self.vfo_name[v], self.entry[v] = show, name, entry
        row = QHBoxLayout()
        row.addWidget(self._button("A ▶ B", lambda: self._vfo_command("AB;"), "Copy VFO A to VFO B"))
        row.addWidget(self._button("A ◀▶ B", lambda: self._vfo_command("SV;"), "Swap the VFOs"))
        row.addWidget(self._button("B ▶ A", lambda: self._vfo_command("BA;"), "Copy VFO B to VFO A"))
        g.addLayout(row, 3, 0, 1, 2)
        lay.addWidget(box)

        box = QGroupBox("Mode / Band / Filter")
        g = QGridLayout(box)
        self.mode, self.bw, self.band, self.agc = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        for label, ham in MODES:
            self.mode.addItem(label, ham)
        self.band.addItems([b[0] for b in BANDS])
        self.agc.addItems(list(CatRadio.AGC_SET))
        self.mode.activated.connect(lambda _=0: self._on_mode())
        self.bw.activated.connect(lambda _=0: self._on_bw())
        self.band.activated.connect(lambda _=0: self._on_band())
        self.agc.activated.connect(lambda _=0: self._on_agc())
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for col, (label, x) in enumerate((("Mode", self.mode), ("BW", self.bw), ("Band", self.band))):
            g.addWidget(QLabel(label), 0, 2 * col, right)
            g.addWidget(x, 0, 2 * col + 1)
            g.setColumnStretch(2 * col + 1, 1)
        g.addWidget(QLabel("AGC"), 1, 0, right)
        g.addWidget(self.agc, 1, 1)
        row = QHBoxLayout()
        self.split = self._button("Split", self._on_split, "Receive on VFO A, transmit on VFO B", check=True)
        self.cw_btn = self._button("CW", self.toggle_cw, "Open or close the CW window", check=True)
        self.spot = self._button("Spot", self._on_spot, "A tone at the radio's CW pitch, here and not on the air: tune until "
                                 "the signal you hear matches it. It is the SPOT of the CW window.", check=True)
        for x in (self.split, self.cw_btn, self.spot):
            row.addWidget(x)
        g.addLayout(row, 1, 2, 1, 4)
        row = QHBoxLayout()
        self.rit = self._button("RIT", lambda on: self._on_clarifier(rit=on), "Shift what you hear, not what you send",
                                check=True, width=50)
        self.xit = self._button("XIT", lambda on: self._on_clarifier(xit=on), "Shift what you send, not what you hear",
                                check=True, width=50)
        self.clar = WheelLabel("0 Hz")
        self.clar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.clar.setMinimumWidth(80)
        self.clar.setToolTip("The RIT and XIT offset. The mouse wheel changes it here, 10 Hz a step, and turns RIT on.")
        self.clar.stepped.connect(lambda n: self._shift(10 * n))
        down, up = (self._button(t, lambda _=False, n=n: self._shift(n), "10 Hz. Hold it to go on.", width=34)
                    for t, n in (("−", -10), ("+", 10)))
        for b in (down, up):
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(300)
            b.setAutoRepeatInterval(80)
        clear = self._button("Clr", lambda: self._shift(None), "Set the offset to 0", width=44)
        for x in (self.rit, self.xit, down, self.clar, up, clear):
            row.addWidget(x)
        row.addStretch(1)
        self.clar_controls = (self.rit, self.xit, down, self.clar, up, clear)
        g.addLayout(row, 2, 0, 1, 6)
        lay.addWidget(box)

        box = QGroupBox("Meters / Gain")
        g = QGridLayout(box)
        g.setVerticalSpacing(3)
        self.meters = {}
        for i, (key, name) in enumerate((("s", "S"), ("po", "PWR"), ("alc", "ALC"), ("swr", "SWR"),
                                         ("rx", "Audio in"), ("mic", "Mic"))):
            self.meters[key] = MeterBar(name)
            g.addWidget(self.meters[key], i // 2, 2 * (i % 2), 1, 2)
        self.preamp, self.att = QComboBox(), self._button("Atten", tip="The radio's attenuator", width=64)
        self.preamp.setToolTip("The radio's receive preamplifier")
        self.vol_lbl, self.mic_lbl, self.rf_lbl = QLabel(), QLabel(), QLabel()
        self.vol = self._slider(0, 200, self.audio.volume, self._on_volume,
                                "How loud the radio is here. The radio's own volume is not changed. 100% is as received.")
        self.mic = self._slider(0, 200, self.audio.mic_level, self._on_mic_level,
                                "How strongly this computer's microphone is sent")
        self.mute = self._button("Mute", self._on_mute, "Do not play the radio on this computer. FreeDV, WSJT-Z and other "
                                 "TCI programs still get its sound, and Spot and your CW sidetone are still heard.", check=True,
                                 width=62)
        self.mute.setStyleSheet("QPushButton:checked { background-color: #e53935; color: white; }")
        self.mute.setChecked(self.audio.muted)
        self.mute.setText("Muted" if self.audio.muted else "Mute")
        self.rf = QSlider(Qt.Orientation.Horizontal)
        self.rf.setToolTip("The radio's RF gain")
        for r, col, label, x, value in ((3, 0, "Vol", self.vol, self.vol_lbl), (3, 2, "Mic", self.mic, self.mic_lbl),
                                        (4, 0, "RF", self.rf, self.rf_lbl)):
            sub = QHBoxLayout()
            name = QLabel(label)
            name.setFixedWidth(28)
            value.setFixedWidth(42)
            for y in (name, x, value) + ((self.preamp, self.att) if x is self.rf else (self.mute,) if x is self.vol else ()):
                sub.addWidget(y)
            g.addLayout(sub, r, col, 1, 4 if x is self.rf else 2)
        lay.addWidget(box)
        self.ptt = self._button("PTT", self._on_ptt, "Click to transmit, and again to stop. The space bar does the same.",
                                check=True)
        self.ptt.setMinimumWidth(110)
        self.ptt.setStyleSheet("QPushButton { font-weight: bold; } "
                               "QPushButton:checked { background-color: #e53935; color: white; }")

        box = QGroupBox("Noise")
        g = QGridLayout(box)
        g.setVerticalSpacing(3)
        row = QHBoxLayout()
        self.ssnr = QCheckBox("SSNR")
        self.ssnr.setToolTip("Noise reduction on this computer, in what you hear. It changes nothing that you send.")
        self.ssnr.setChecked(bool(self.cfg.get("nr_on", False)))
        self.ssnr.clicked.connect(self._on_ssnr)
        self.nr_level = QComboBox()
        for n in NR_LEVELS:
            self.nr_level.addItem(str(n), n)
        self.nr_level.setCurrentIndex(audio_whole(self.cfg.get("nr_level"), 8, 1, 20) - 1)
        self.nr_level.setToolTip("How strongly SSNR works, 1 to 20")
        self.nr_level.activated.connect(lambda _=0: self._on_ssnr_level())
        self.nr_cal_btn = self._button("Calibrate", self._on_calibrate,
                                       "Tunes to a quiet frequency nearby for a few seconds, learns the noise, and comes back")
        self.nb = self._button("NB", tip="The radio's noise blanker")
        self.notch = self._button("Notch", tip="The radio's auto notch: takes out steady tones, and a CW signal too")
        self.dnr = self._button("DNR", tip="The radio's own noise reduction. With SSNR it is better left off.")
        for x in (self.ssnr, QLabel("Level"), self.nr_level, self.nr_cal_btn):
            row.addWidget(x)
        row.addStretch(1)
        for x in (self.nb, self.notch, self.dnr):
            x.setMaximumWidth(62)
            row.addWidget(x)
        g.addLayout(row, 0, 0)
        self.nr_note = OneLine()
        g.addWidget(self.nr_note, 1, 0)
        lay.addWidget(box)

        box = QGroupBox("Transmit")
        g = QGridLayout(box)
        self.tune_btn = self._button("ATU Tune", self._on_tune, "Tune the antenna tuner. The radio transmits a carrier.")
        self.atu = self._button("ATU", self._on_atu, "The antenna tuner: in line, or bypassed", check=True)
        self.atu.setStyleSheet("QPushButton:checked { background-color: #66bb6a; color: black; }"
                               "QPushButton:!checked:enabled { background-color: #ffd600; color: black; }")     # bypassed
        self.power_lbl = QLabel("PWR —")
        self.power_lbl.setFixedWidth(76)
        self.power = QSlider(Qt.Orientation.Horizontal)
        self.power.setRange(5, 100)
        self.power.setToolTip("The radio's power")
        self.power.valueChanged.connect(lambda v: self.power_lbl.setText(f"PWR {v} W"))
        self.power.sliderReleased.connect(lambda: self._on_power(self.power.value()))
        self.power.actionTriggered.connect(
            lambda _a: None if self.power.isSliderDown() else self._on_power(self.power.sliderPosition()))
        for col, x in enumerate((self.ptt, self.atu, self.tune_btn)):
            g.addWidget(x, 0, col)
            g.setColumnStretch(col, 1)
        row = QHBoxLayout()
        row.addWidget(self.power_lbl)
        row.addWidget(self.power)
        g.addLayout(row, 1, 0, 1, 3)
        lay.addWidget(box)
        lay.addStretch(1)
        self.functions = RadioFunctions(
            self, dict(rfg=self.rf, ipo=self.preamp, att=self.att, nb=self.nb, dnr=self.dnr, anf=self.notch),
            self.tell, dict(rfg=self.rf_lbl))
        self._on_volume(self.audio.volume)
        self._on_mic_level(self.audio.mic_level)
        return w

    def _why_not(self):
        """Why the radio may not be changed now, or None."""
        s = self.radio.snapshot()
        return ("not connected to the radio" if not self.radio.connected else
                "a TCI program is transmitting" if self.tci_transmitting() else
                "the radio is transmitting" if s["ptt"] or self.ptt_until else
                "the antenna tuner is tuning" if self.tune_until or s["tuning"] else
                "the noise is being measured on another frequency (Cancel stops it)" if self.nr_cal.active else None)

    def _may(self):
        """May the radio be changed now? It says why not."""
        why = self._why_not()
        return self.tell(False, why) if why else True

    def _held(self, name, seconds=1.5):
        self.hold[name] = time.monotonic() + seconds

    def _free(self, name):
        return time.monotonic() >= self.hold.get(name, 0.0)

    def tune(self, v, hz):
        """Tune a VFO. A burst of steps is sent as one command."""
        if v == "B" and not self.radio.can_vfo:
            self.tell(False, "VFO B needs the Raw CAT connection")
        elif self._may():
            self._send_soon(v, hz)
            self._held("vfo" + v)
            return True
        self.vfo[v].set_hz(self.radio.snapshot()["freq" if v == "A" else "freq_b"] or 0)
        return False

    def _send_soon(self, what, value):
        """Send the newest value of something in a moment. However fast a knob turns, the radio's line has to keep up
        (it takes about 30 commands a second, and the meters need some of them)."""
        self.to_send[what] = value
        if not self.sending:
            self.sending = True
            QTimer.singleShot(60, self._send_waiting)

    def _send_waiting(self):
        line = getattr(self.radio, "userq", None)
        if line is not None and line.qsize() > 3:              # it is behind: wait, and send only what is newest then
            QTimer.singleShot(40, self._send_waiting)
            return
        self.sending = False
        waiting, self.to_send = self.to_send, {}
        if self._why_not():
            return
        for what, value in waiting.items():
            if what == "clar":
                self.radio.set_offset(value)
            elif what == "bw":
                self._set_bandwidth(value)
            else:
                self._go(value, what)

    def _go(self, hz, v="A"):
        """A VFO to hz. VFO A, after a jump to another band: the radio's band key comes first, or the radio keeps the old
        band's settings. A small step is sent by itself, also over the edge of a band."""
        radio = self.radio
        now = radio.snapshot()["freq" if v == "A" else "freq_b"]
        last = now if self._free("sent" + v) else self.sent.get(v)
        self.sent[v] = hz
        self._held("sent" + v, 2.5)
        if radio.units != "raw":
            radio.set_freq(v, hz)
        elif v == "A" and last and abs(hz - last) > 200_000 and band_of(hz) != band_of(last):
            radio.go_to(hz)
        else:
            radio.send(f"F{v}{hz:09d};")                       # the next poll reads it back

    # ---- RIT and XIT --------------------------------------------------------------------------------------------------
    def _on_clarifier(self, rit=None, xit=None):
        if self.radio.units != "raw":
            self.tell(False, "it needs the Raw CAT connection")
        elif self._may():
            self._held("clar_on")
            self.radio.set_clarifier(rit, xit)

    def _shift(self, hz, quiet=False, which="rit"):
        """Move the RIT and XIT offset by hz, or to 0 (None). It turns RIT (or XIT) on."""
        if self.radio.units != "raw":
            return None if quiet else self.tell(False, "it needs the Raw CAT connection")
        if self._why_not():
            return None if quiet else self._may()
        offset = 0 if hz is None else max(-9999, min(9999, self.clar_hz + hz))
        button = self.xit if which == "xit" else self.rit
        if hz is not None and not button.isChecked() and (which == "xit" or quiet or not self.xit.isChecked()):
            button.setChecked(True)
            self._on_clarifier(**{which: True})
        self._show_offset(offset)
        self._held("clar")
        self._send_soon("clar", offset)
        return True

    def _show_offset(self, hz):
        self.clar_hz = hz
        self.clar.setText(f"{hz:+d} Hz" if hz else "0 Hz")

    def _typed(self, v):
        try:
            hz = parse_frequency(self.entry[v].text())
        except ValueError as exc:
            return self.tell(False, str(exc))
        if self.tune(v, hz):
            self.vfo[v].set_hz(hz)
            self.entry[v].clear()
        return True

    def _vfo_command(self, cmd):
        if self.radio.units != "raw":
            return self.tell(False, "it needs the Raw CAT connection")
        if self._may():
            for c in (cmd, "FA;", "FB;", "IF;"):
                self.radio.send(c)
        return True

    def _on_mode(self):
        if self._may():
            self._held("mode")
            self.radio.set_mode(self.mode.currentData())
        else:
            self.hold.pop("mode", None)

    def _on_bw(self):
        s = self.radio.snapshot()
        if bw_family(s["mode"], s["data_mode"]) and self._may():
            self._held("bw")
            self._set_bandwidth(self.bw.currentData())

    def _set_bandwidth(self, hz):
        s = self.radio.snapshot()
        family = bw_family(s["mode"], s["data_mode"])
        if family and hz in bw_steps(family):
            narrow, idx = bw_plan(family, hz, bool(s["narrow"]))
            self.radio.set_bandwidth(narrow, idx, narrow != bool(s["narrow"]))

    def _on_agc(self):
        if self._may():
            self._held("agc")
            self.radio.set_agc(self.radio.AGC_SET[self.agc.currentText()])

    def _read_bands(self):
        out, saved = {}, self.cfg.get("band_memory")
        for name, v in (saved.items() if isinstance(saved, dict) else ()):
            try:
                if band_of(int(v[0])) == name and v[1] in LABEL_OF:
                    out[name] = [int(v[0]), v[1]]
            except (TypeError, ValueError, IndexError, KeyError):
                pass
        return out

    def _on_band(self):
        """Go to where the band was last used, or to its usual place the first time."""
        name = self.band.currentText()
        if not self._may():
            return
        hz, ham = self.band_mem.get(name) or BAND_BY_NAME[name][3:5]
        for what in ("band", "vfoA", "mode"):
            self._held(what, 2.0)
        self.vfo["A"].set_hz(hz)
        self.mode.setCurrentIndex(self.mode.findData(ham))
        if self.radio.units == "raw":
            self.radio.go_to(hz)
        else:
            self.radio.set_freq("A", hz)
        self.sent["A"] = hz
        self._held("sentA", 2.5)
        self.radio.set_mode(ham)
        self.log(f"{name}: {dotted(hz)} {LABEL_OF.get(ham, ham)}")

    def _on_split(self, on):
        s = self.radio.snapshot()
        if self._may():
            if on and self.radio.units == "raw" and s["freq_b"] is None:
                self.tell(False, "VFO B's frequency is not known yet")
            else:
                self._held("split")
                self.radio.set_split(on)

    def _on_power(self, watts):
        if self.radio.connected:
            self._held("power")
            self.radio.set_power(watts)

    def _on_atu(self, on):
        if self._may():
            self._held("atu")
            self.radio.set_tuner(on)

    def _on_tune(self):
        if self.tune_until or self.radio.snapshot()["tuning"]:
            self.radio.tune_stop()
            self.tune_until = 0.0
            self.log("Tuning stopped")
        elif self.busy:
            self.tell(False, self.busy)
        elif self.cw.op.link.waiting or self.cw.op.sender.active():
            self.tell(False, "CW is being sent")
        elif self._may():
            self.radio.tune_start()
            self.tune_until = time.monotonic() + TUNE_LIMIT
            self.log("Tuning started")
        self._set_busy()

    # ---- PTT ----------------------------------------------------------------------------------------------------------
    def _space(self):
        """The space bar is PTT, except where it types."""
        w = QApplication.focusWidget()
        if isinstance(w, QLineEdit):
            w.insert(" ")
        elif not isinstance(w, (QSpinBox, QPlainTextEdit)):
            self.ptt.click()

    def _on_ptt(self, on):
        if not on:
            return self.ptt_off()
        if self.tci_transmitting():                        # PTT is also the stop button
            self.ptt.setChecked(False)
            self.tci.abort("the operator pressed PTT")
            return None
        s = self.radio.snapshot()
        why = ("not connected to the radio" if not self.radio.connected else
               "the antenna tuner is tuning" if self.tune_until or s["tuning"] else
               "the noise is being measured on another frequency (Cancel stops it)" if self.nr_cal.active else
               "CW is being sent" if self.cw.op.link.waiting or self.cw.op.sender.active() else None)
        if why:
            self.ptt.setChecked(False)
            return self.tell(False, why)
        self.ptt_until = time.monotonic() + max(5.0, float(self.cfg.get("ptt_timeout", PTT_LIMIT)))
        self._set_busy()
        self.audio.set_mic(True)
        self.radio.set_ptt(True)
        self.log("PTT on" + ("" if self.audio.running and self.audio.has_mic else " (no microphone is being sent)"))
        return True

    def ptt_off(self, why=""):
        if not self.ptt_until:
            return
        self.ptt_until = 0.0
        self.audio.set_mic(False)
        radio = self.radio
        radio.set_ptt(False)
        # and once more, to be sure, unless PTT is on again by then
        QTimer.singleShot(150, lambda: None if self.ptt_until else radio.set_ptt(False))
        self.ptt.setChecked(False)
        self._set_busy()
        self.log("PTT off" + why)

    def _set_busy(self):
        self.busy = ("PTT is on" if self.ptt_until else "a TCI program is transmitting" if self.tci_transmitting() else
                     "the antenna tuner is tuning" if self.tune_until else
                     "the noise is being measured on another frequency" if self.nr_cal.active else None)

    # ---- the Bridge tab: TCI, for WSJT-Z, Subspace, FreeDV and others on this computer ------------------------------
    def _bridge_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("TCI server (WSJT-Z, Subspace, FreeDV)")
        g = QGridLayout(box)
        g.setColumnStretch(1, 1)
        self.tci_on, self.tci_port = QCheckBox("Enable TCI on port"), QSpinBox()
        self.tci_on.setToolTip("Control, receive audio and transmit audio over one connection, with no serial ports or "
                               "virtual cables.\nOnly programs on this computer can connect.")
        self.tci_port.setRange(1024, 65535)
        self.tci_port.setValue(audio_whole(self.cfg.get("tci_port"), TCI_PORT, 1024, 65535))
        self.tci_port.setToolTip("40003 is what the other programs expect here. K3panel uses 40002, K4-Companion 40001.")
        self.tci_level_lbl = QLabel()
        self.tci_level = self._slider(1, 100, audio_whole(self.cfg.get("tci_level"), 50, 1, 100), self._on_tci_level,
                                      "The transmit audio level. Turn it up until ALC just starts to move, then back a little.")
        self.tci_level.sliderReleased.connect(self.save_cfg)
        self.tci_note = self._note("Off.")
        self.tci_on.toggled.connect(self._on_tci)
        g.addWidget(self.tci_on, 0, 0)
        g.addWidget(self.tci_port, 0, 1, Qt.AlignmentFlag.AlignLeft)
        g.addWidget(QLabel("TX level"), 1, 0)
        g.addWidget(self.tci_level, 1, 1)
        g.addWidget(self.tci_level_lbl, 1, 2)
        g.addWidget(self.tci_note, 2, 0, 1, 3)
        lay.addWidget(box)
        box = QGroupBox("In the program")
        g = QVBoxLayout(box)
        g.addWidget(self._note(
            "WSJT-Z: Rig = TCI Client RX1, TCI Server = 127.0.0.1:40003, PTT = CAT, Mode = Data/Pkt, and Use TCI Audio "
            "on the Audio tab.\n\n"
            "Subspace: Settings, TCI, Use TCI instead of Hamlib, and the Yaesu FT-991A.\n\n"
            "FreeDV: Settings, Radio, Network Radio, and the Yaesu FT-991A (TCI).\n\n"
            "The programs hear the radio before SSNR, the receive filter and Vol, so those can be set as you like. PTT on "
            "the Radio tab, or the space bar, stops a program that is transmitting."))
        lay.addWidget(box)
        lay.addStretch(1)
        self._on_tci_level(self.tci_level.value())
        return w

    def tci_transmitting(self):
        return self.tci is not None and self.tci.transmitting()

    def _tci_audio(self, frame, node):
        """From the audio's own thread: every frame from the radio, before the noise reduction, the filter and Vol."""
        tci = self.tci
        if tci is not None and node is self.audio.node:
            tci.rx_audio(frame, int(node.args.rate), int(node.bs))

    def _on_tci_level(self, v):
        self.tci_level_lbl.setText(f"{v}%")
        self.cfg["tci_level"] = v
        if self.tci is not None:
            self.tci.level = v / 100.0

    def _on_tci(self, on):
        if on and self.tci is None:
            port = self.tci_port.value()
            tci = TciBridge(RadioRef(self), self.tci_host, log=self.log)
            tci.level = self.tci_level.value() / 100.0
            try:
                if not HAVE_NUMPY:
                    raise OSError("it needs numpy: python3 -m pip install numpy")
                tci.start(port)
            except OSError as exc:
                self.tci_on.blockSignals(True)
                self.tci_on.setChecked(False)
                self.tci_on.blockSignals(False)
                self.tci_note.setText(f"Could not start on port {port}: {exc}. Is another copy open?")
                self.log(f"TCI: could not start on port {port}: {exc}")
                return                                     # (it is tried again the next time the program starts)
            self.tci = tci
            self.log(f"TCI: listening on 127.0.0.1:{port}")
        elif not on and self.tci is not None:
            tci, self.tci = self.tci, None
            tci.stop()
            self.log("TCI: stopped")
            self.tci_note.setText("Off.")
        self.tci_port.setEnabled(not on)
        self.cfg.update(tci_on=on, tci_port=str(self.tci_port.value()))
        self.save_cfg()
        self._show_tci()

    def _show_tci(self):
        """About once a second."""
        tci = self.tci
        if tci is None:
            return
        n = tci.client_count()
        if tci.transmitting():
            text = "Transmitting for the program."
        elif not n:
            text = "Listening. No program is connected."
        else:
            sound = {"": "it has not asked for audio.", "ok": "receive audio is flowing.",
                     "none": "it asks for audio, but none comes: is the audio running?"}[tci.audio_state()]
            text = f"{n} program{'s' if n > 1 else ''} connected; {sound}"
        if n and not self.radio.connected:
            text += " The radio is not connected."
        if text != self.tci_note.text():
            self.tci_note.setText(text)

    # ---- SSNR: the noise reduction on this computer ---------------------------------------------------------------
    def _on_ssnr(self, on):
        self.audio.set_ssnr(on=on)
        self.nr_note_until = 0.0
        self.save_cfg()

    def _on_ssnr_level(self):
        self.audio.set_ssnr(level=self.nr_level.currentData())
        self.save_cfg()

    def _on_calibrate(self):
        if not self.nr_cal.active and (self.cw.op.link.waiting or self.cw.op.sender.active()):
            self.tell(False, "CW is being sent")
        else:
            self.nr_cal.start()                            # or cancel it, if it is running
        self._set_busy()

    def _watch_noise(self, s, now):
        self.nr_cal.step()
        nr, op = self.audio.nr, self.cw.op
        if s["ptt"] or s["tuning"] or self.ptt_until or self.tune_until or op.sender.recently(1.0) or op.link.waiting:
            self.nr_tx_until = now + NR_HOLD
        if nr is not None:
            nr.hold = now < self.nr_tx_until               # what is heard while transmitting is not the noise
        self.nr_cal_btn.setEnabled(nr is not None and self.radio.connected)
        if self.nr_cal.active or now < self.nr_note_until:
            return
        ssnr = self.audio.ssnr
        if not HAVE_NUMPY:
            text = "SSNR needs numpy: python3 -m pip install numpy"
        elif ssnr is None or not ssnr.calibrated:
            text = "Not calibrated. It follows the noise by itself; Calibrate makes it better."
        else:
            i = ssnr.info
            steady = "steady" if i["cond"] >= 0.9 else "fairly steady" if i["cond"] >= 0.7 else "unsteady"
            text = f"Calibrated in {LABEL_OF.get(self.nr_mode, 'another mode')}: noise {i['noise_dbfs']:.0f} dBFS, {steady}."
            if s["mode"] and s["mode"] != self.nr_mode:
                text += " The mode is another now: calibrate again."
        if text != self.nr_note.text():
            self.nr_note.setText(text)

    # ---- the Knobs tab ------------------------------------------------------------------------------------------------
    def _knobs_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        c = self.cfg
        box = QGroupBox("Griffin PowerMate")
        g = QGridLayout(box)
        g.setColumnStretch(3, 1)
        self.pm_on, self.pm_note, self.pm_func = QCheckBox("Enable"), self._note(), QComboBox()
        for code in POWERMATE_FUNCTIONS:
            self.pm_func.addItem("Tune" if code == "vfoa" else KNOB_NAMES[code], code)
        self.pm_func.setCurrentIndex(max(0, self.pm_func.findData(c.get("knob_func"))))
        self.pm_func.activated.connect(lambda _=0: self._on_knob_settings())
        g.addWidget(self.pm_on, 0, 0)
        g.addWidget(QLabel("The knob adjusts"), 0, 1)
        g.addWidget(self.pm_func, 0, 2)
        g.addWidget(self.pm_note, 1, 0, 1, 4)
        g.addWidget(self._note("Tap the knob to change what it adjusts. Press and turn for 1 Hz steps."), 2, 0, 1, 4)
        lay.addWidget(box)
        box = QGroupBox("Contour ShuttleXpress")
        g = QGridLayout(box)
        g.setColumnStretch(1, 1)
        self.sx_on, self.sx_note, self.sx_button, self.sx_name = QCheckBox("Enable"), self._note(), [], []
        g.addWidget(self.sx_on, 0, 0, 1, 2)
        g.addWidget(self.sx_note, 1, 0, 1, 2)
        g.addWidget(QLabel("A button chooses what the wheel and the ring adjust:"), 2, 0, 1, 2)
        for i, usual in enumerate(SHUTTLE_DEFAULTS):
            box_i = QComboBox()
            for name, code in KNOB_FUNCTIONS:
                box_i.addItem(name, code)
            at = box_i.findData(c.get(f"sx_btn_{i}"))
            box_i.setCurrentIndex(at if at >= 0 else box_i.findData(usual))
            box_i.activated.connect(lambda _=0: self._on_knob_settings())
            name = QLabel()
            self.sx_button.append(box_i)
            self.sx_name.append(name)
            g.addWidget(name, 3 + i, 0)
            g.addWidget(box_i, 3 + i, 1)
        g.addWidget(self._note("The ring sweeps while you hold it, faster the further you turn it."), 8, 0, 1, 2)
        lay.addWidget(box)
        row = QHBoxLayout()
        self.knob_step = QComboBox()
        for hz in (1, 5, 10, 20, 50, 100, 500, 1000):
            self.knob_step.addItem(f"{hz} Hz", hz)
        self.knob_step.setCurrentIndex(max(0, self.knob_step.findData(audio_whole(c.get("knob_step"), 10, 1, 1000))))
        self.knob_step.setToolTip("How far one click tunes, for the VFOs, RIT and XIT")
        self.knob_step.activated.connect(lambda _=0: self._on_knob_settings())
        row.addWidget(QLabel("Step for each click"))
        row.addWidget(self.knob_step)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        self.sx_active = audio_whole(c.get("sx_active"), 0, 0, 4)
        self._name_buttons()
        self.ring_timer = QTimer(self)
        self.ring_timer.timeout.connect(self._ring_tick)
        self.shuttle.jog.connect(lambda n: self.knob(self._shuttle_function(), n))
        self.shuttle.ring.connect(self._on_ring)
        self.shuttle.button.connect(self._on_shuttle_button)
        self.powermate.turned.connect(self._on_powermate)
        self.powermate.pressed.connect(self._on_powermate_press)
        for reader, check, note, key in ((self.shuttle, self.sx_on, self.sx_note, "sx_enable"),
                                         (self.powermate, self.pm_on, self.pm_note, "pm_enable")):
            reader.status.connect(lambda state, n=note, r=reader: self._on_knob_state(r, n, state))
            check.toggled.connect(lambda on, r=reader, k=key: self._on_knob_enable(r, k, on))
            self._on_knob_state(reader, note, "off")
            check.setChecked(c.get(key) is True)
        return w

    @staticmethod
    def _on_knob_state(reader, note, state):
        if state != "off" and reader.now == "off":
            return                                         # from a thread that was told to stop meanwhile
        note.setText("Status: " + KNOB_STATES.get(state, state) + ".")
        note.setStyleSheet("color: #2e7d32; font-weight: bold;" if state == "connected" else "color: gray;")

    def _on_knob_enable(self, reader, key, on):
        if self.cfg.get(key, False) != on:
            self.cfg[key] = on
            self.save_cfg()
        if on:
            reader.start()
        else:
            reader.stop()
            if reader is self.shuttle:
                self._on_ring(0)

    def _on_knob_settings(self):
        self.cfg.update(knob_func=self.pm_func.currentData(), knob_step=self.knob_step.currentData(),
                        sx_active=self.sx_active, **{f"sx_btn_{i}": b.currentData() for i, b in enumerate(self.sx_button)})
        self.save_cfg()

    def _name_buttons(self):
        for i, label in enumerate(self.sx_name):
            label.setText(f"{'▸ ' if i == self.sx_active else ''}Button {i + 1}")
            label.setStyleSheet("font-weight: bold;" if i == self.sx_active else "")

    def _shuttle_function(self):
        return self.sx_button[self.sx_active].currentData()

    def _on_shuttle_button(self, i, down):
        if down and i < len(self.sx_button):
            self.sx_active = i
            self._name_buttons()
            self._on_knob_settings()
            self.log(f"ShuttleXpress: {KNOB_NAMES[self._shuttle_function()]}")

    def _on_ring(self, position):
        self.ring = position
        if position and not self.ring_timer.isActive():
            self.ring_ticks = 0
            self.ring_timer.start(100)
            self._ring_tick()
        elif not position:
            self.ring_timer.stop()

    def _ring_tick(self):
        """The ring is a speed. Tuning moves that many steps each time; the speed, the volume and the bandwidth move one
        step, more often the further it is turned, or they would be at their end at once."""
        way, far = (1 if self.ring > 0 else -1), abs(self.ring)
        what = self._shuttle_function()
        if what in ("vfoa", "vfob", "rit", "xit"):
            self.knob(what, self.ring)
        elif self.ring_ticks % max(1, 8 - far) == 0:
            self.knob(what, way)
        self.ring_ticks += 1

    def _on_powermate(self, clicks):
        self.pm_moved = True
        self.knob(self.pm_func.currentData(), clicks, fine=self.pm_fine)

    def _on_powermate_press(self, down):
        if down:
            self.pm_down_at, self.pm_moved, self.pm_fine = time.monotonic(), False, True
            return
        self.pm_fine = False
        if not self.pm_moved and time.monotonic() - self.pm_down_at < 0.4:       # a tap, and not press and turn
            self.pm_func.setCurrentIndex((self.pm_func.currentIndex() + 1) % self.pm_func.count())
            self._on_knob_settings()
            self.log(f"PowerMate: {self.pm_func.currentText()}")

    def knob(self, what, clicks, fine=False):
        """Turn something by a number of clicks. It is quiet when it cannot: a knob turns many times a second."""
        if what == "vol":
            return self.vol.setValue(self.vol.value() + 4 * clicks)
        if what == "wpm":
            return self.cw.change_wpm(clicks)
        step = clicks * (1 if fine else self.knob_step.currentData())
        if what in ("rit", "xit"):
            return self._shift(step, quiet=True, which=what)
        if self._why_not() or what == "vfob" and not self.radio.can_vfo:
            return None
        if what == "bw":
            at = self.bw.currentIndex() + clicks
            if self.bw.count() and self.bw.isEnabled():
                self.bw.setCurrentIndex(max(0, min(self.bw.count() - 1, at)))
                self._held("bw")
                self._send_soon("bw", self.bw.currentData())
            return None
        v = "B" if what == "vfob" else "A"
        if self.vfo[v].hz:
            hz = max(FREQ_MIN, min(FREQ_MAX, self.vfo[v].hz + step))
            self.vfo[v].set_hz(hz)
            self.tune(v, hz)
        return None

    # ---- the Audio tab ------------------------------------------------------------------------------------------------
    @staticmethod
    def _note(text=""):
        label = QLabel(text)
        label.setStyleSheet("color: gray;")
        label.setWordWrap(True)
        return label

    def _audio_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("Devices")
        g = QGridLayout(box)
        g.setColumnStretch(1, 1)
        self.out_box, self.in_box = QComboBox(), QComboBox()
        for x in (self.out_box, self.in_box):
            x.setMinimumContentsLength(18)
            x.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            x.activated.connect(lambda _=0: self._on_device())
        g.addWidget(QLabel("Output (speaker)"), 0, 0)
        g.addWidget(self.out_box, 0, 1)
        g.addWidget(self._button("Test", self._on_test_tone, "Play a second of tone on the output"), 0, 2)
        g.addWidget(QLabel("Input (mic)"), 1, 0)
        g.addWidget(self.in_box, 1, 1)
        g.addWidget(self._button("Rescan", self._on_rescan, "Look for devices that were plugged in later"), 1, 2)
        lay.addWidget(box)
        box = QGroupBox("Bridge (audio-bridge.py on the radio's computer)")
        g = QGridLayout(box)
        g.setColumnStretch(1, 1)
        c = self.cfg
        self.audio_host = QLineEdit(str(c.get("audio_host") or ""))
        self.audio_host.setPlaceholderText("the same as the radio")
        self.audio_port, self.jitter = QSpinBox(), QSpinBox()
        self.audio_port.setRange(1, 65535)
        self.audio_port.setValue(audio_whole(c.get("audio_port"), 5800, 1, 65535))
        self.jitter.setRange(20, 1000)
        self.jitter.setSingleStep(10)
        self.jitter.setSuffix(" ms")
        self.jitter.setValue(audio_whole(c.get("audio_jitter"), 110, 20, 1000))
        self.jitter.setToolTip("How much audio waits here, to ride out an uneven network. Choppy: more. Too late: less.")
        self.codec, self.latency = QComboBox(), QComboBox()
        self.codec.addItems(["pcm", "opus"] if HAVE_OPUS else ["pcm"])
        self.codec.setCurrentText("opus" if c.get("audio_codec") == "opus" else "pcm")
        self.codec.setToolTip("It must be the one that the bridge uses")
        self.latency.addItems(LATENCY_CHOICES)
        self.latency.setCurrentText(c.get("audio_latency") if c.get("audio_latency") in LATENCY_CHOICES else "High")
        self.latency.setToolTip("The sound device's own buffer")
        for x in (self.audio_port, self.jitter):
            x.setKeyboardTracking(False)
        self.jitter.valueChanged.connect(lambda ms: (self.audio.set_jitter(ms), self.save_cfg()))
        self.audio_host.editingFinished.connect(self._on_audio_setting)
        self.audio_port.valueChanged.connect(self._on_audio_setting)
        self.codec.activated.connect(self._on_audio_setting)
        self.latency.activated.connect(self._on_audio_setting)
        for r, row in enumerate((("Address", self.audio_host, "UDP port", self.audio_port),
                                 ("Codec", self.codec, "Buffer", self.latency))):
            g.addWidget(QLabel(row[0]), r, 0)
            g.addWidget(row[1], r, 1)
            g.addWidget(QLabel(row[2]), r, 2)
            g.addWidget(row[3], r, 3)
        g.addWidget(QLabel("Jitter"), 2, 0)
        g.addWidget(self.jitter, 2, 1)
        self.audio_btn = self._button("Start audio", self._on_audio_button)
        g.addWidget(self.audio_btn, 2, 2, 1, 2)
        lay.addWidget(box)
        self.filter_box = QGroupBox("Receive filter")
        row = QHBoxLayout(self.filter_box)
        self.f_on, self.f_low, self.f_high = QCheckBox("On"), QSpinBox(), QSpinBox()
        self.f_on.clicked.connect(self._on_filter)
        row.addWidget(self.f_on)
        for label, x in (("from", self.f_low), ("to", self.f_high)):
            x.setSuffix(" Hz")
            x.setSingleStep(50)
            x.setKeyboardTracking(False)
            x.valueChanged.connect(self._on_filter)
            row.addWidget(QLabel(label))
            row.addWidget(x)
        row.addStretch(1)
        self.filter_box.setToolTip("Applied to what you hear. Each kind of mode has its own, and it changes with the mode.")
        lay.addWidget(self.filter_box)
        self.audio_note = self._note()
        lay.addWidget(self.audio_note)
        lay.addStretch(1)
        return w

    def _fill_devices(self):
        self.audio.scan()
        for box, which, listed in ((self.out_box, "speakers", self.audio.outputs), (self.in_box, "mic", self.audio.inputs)):
            box.clear()
            box.addItem("System default", None)
            if which == "mic":
                box.addItem("None (listen only)", "none")
            for _i, name, system in listed:
                box.addItem(name if sum(e[1] == name for e in listed) == 1 else f"{name} ({system})", [name, system])
            want = self.audio.chosen(which)
            at = next((i for i in range(box.count()) if box.itemData(i) == want), -1)
            if at < 0:
                box.addItem(f"{want[0]} (not plugged in)", want)
                at = box.count() - 1
            box.setCurrentIndex(at)
        self._tone_output()

    def _tone_output(self):
        """The CW sidetone goes to the same output as the radio."""
        found, dev = self.audio.index("speakers")
        tone = self.cw.op.sidetone
        dev = dev if found else None
        if tone.device != dev:
            was = tone.stream is not None
            tone.stop()
            tone.device, tone.failed = dev, False
            if was:
                tone.start()

    def _on_device(self):
        self.audio.choose("speakers", self.out_box.currentData())
        self.audio.choose("mic", self.in_box.currentData())
        self._tone_output()
        self._restart_audio()

    def _on_audio_setting(self, *_):
        new = dict(audio_host=self.audio_host.text().strip(), audio_port=str(self.audio_port.value()),
                   audio_codec=self.codec.currentText(), audio_latency=self.latency.currentText())
        if any(self.cfg.get(k) != v for k, v in new.items()):
            self.cfg.update(new)
            self._restart_audio()

    def _restart_audio(self):
        self.save_cfg()
        if self.audio.running:
            self._stop_audio("the audio was changed")
            self.start_audio()

    def _stop_audio(self, why):
        self.ptt_off(f" ({why})")
        if self.tci is not None:
            self.tci.abort(why)
        self.nr_cal.abort(why)                             # it goes back to your frequency first
        self.audio.stop()

    def start_audio(self):
        self.audio_wanted = True
        host = str(self.cfg.get("audio_host") or "").strip() or self.address
        if not host:
            return self.tell(False, "type the address of the radio's computer on the Server tab first")
        ok, text = self.audio.start(host)
        self.audio.follow_mode(self.radio.snapshot()["mode"])
        self.audio_note.setText(text)
        self.log(f"Audio: {'started, ' if ok else 'not started: '}{text}")
        return ok

    def _on_audio_button(self):
        if self.audio.running:
            self.audio_wanted = False
            self._stop_audio("the audio was stopped")
        else:
            self.start_audio()

    def _on_rescan(self):
        """PortAudio only looks again when nothing is open, so everything that sounds is closed first."""
        op, was = self.cw.op, self.audio.running
        op.disconnect_key("looking for sound devices")
        op.sidetone.stop()
        self.cw.spot_btn.setChecked(False)
        op.spot = False
        self._stop_audio("looking for sound devices")
        self.audio.scan(again=True)
        self._fill_devices()
        op.key_changed()
        if was:
            self.start_audio()

    def _on_test_tone(self):
        found, dev = self.audio.index("speakers")
        try:
            if not AUDIO_OK:
                raise RuntimeError("the sounddevice package is missing")
            if not found:
                raise RuntimeError("that output is not plugged in")
            QTimer.singleShot(1500, play_test_tone(dev))
        except Exception as exc:
            self.tell(False, f"the tone could not be played: {exc}")

    def _show_filter(self, mode):
        group = filter_group(mode)
        if group == self.filter_shown:
            return
        self.filter_shown = group
        self.filter_box.setEnabled(bool(group) and HAVE_NUMPY)
        self.filter_box.setTitle(f"Receive filter: {group}" if group else "Receive filter")
        if group:
            on, low, high = self.audio.filter_settings(group)
            _n, _m, _d, lows, highs = next(f for f in FILTER_GROUPS if f[0] == group)
            for x, limits, value in ((self.f_low, lows, low), (self.f_high, highs, high)):
                x.blockSignals(True)
                x.setRange(*limits)
                x.setValue(value)
                x.blockSignals(False)
            self.f_on.setChecked(on)
        self.audio.follow_mode(mode)

    def _on_filter(self, *_):
        if self.filter_shown:
            low = min(self.f_low.value(), self.f_high.value() - FILTER_MIN_WIDTH)
            self.audio.keep_filter(self.filter_shown, self.f_on.isChecked(), max(self.f_low.minimum(), low),
                                   self.f_high.value())
            group, self.filter_shown = self.filter_shown, None
            self._show_filter(next(f[1][0] for f in FILTER_GROUPS if f[0] == group))
            self.save_cfg()

    def _on_volume(self, v):
        self.vol_lbl.setText(f"{v}%")
        self.audio.set_volume(v)

    def _on_mute(self, on):
        self.audio.set_muted(on)
        self.mute.setText("Muted" if on else "Mute")
        self.save_cfg()

    def _on_mic_level(self, v):
        self.mic_lbl.setText(f"{v}%")
        self.audio.set_mic_level(v)

    # ---- the Server tab ------------------------------------------------------------------------------------------------
    def _server_tab(self, args):
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("Radio")
        g = QGridLayout(box)
        g.setColumnStretch(1, 1)
        self.backend = QComboBox()
        self.backend.addItems(BACKENDS)
        kind = args.backend or self.cfg.get("backend", "cat")
        self.backend.setCurrentText(next((k for k, v in BACKENDS.items() if v == kind), "Raw CAT (ser2net)"))
        self.backend.activated.connect(self._show_port)
        self.host_edit = QLineEdit(args.host or str(self.cfg.get("host", "")))
        self.host_edit.setPlaceholderText("the radio's computer")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self._show_port()
        if args.port:
            self.port_spin.setValue(args.port)
        g.addWidget(QLabel("Connection"), 0, 0)
        g.addWidget(self.backend, 0, 1, 1, 3)
        for col, x in enumerate((QLabel("Address"), self.host_edit, QLabel("Port"), self.port_spin)):
            g.addWidget(x, 1, col)
        self.auto = QCheckBox("Connect when the program starts")
        self.auto.setChecked(bool(self.cfg.get("auto_connect", True)))
        self.auto.clicked.connect(lambda on: (self.cfg.update(auto_connect=on), self.save_cfg()))
        g.addWidget(self.auto, 2, 0, 1, 4)
        row = QHBoxLayout()
        self.on_btn = self._button("Radio on", lambda: self._on_radio_power(True), "Switch the radio on")
        self.off_btn = self._button("Radio off", lambda: self._on_radio_power(False), "Switch the radio off")
        row.addWidget(self.on_btn)
        row.addWidget(self.off_btn)
        g.addLayout(row, 3, 0, 1, 4)
        lay.addWidget(box)
        lay.addWidget(QLabel("Log"))
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(500)
        lay.addWidget(self.log_box, 1)
        return w

    def _show_port(self, *_):
        """Each kind of connection has its own port, kept under the names of versions 1.x."""
        kind = BACKENDS[self.backend.currentText()]
        self.port_spin.setValue(audio_whole(self.cfg.get(f"port_{kind}"), 4532 if kind == "hamlib" else 4533, 1, 65535))

    def _on_radio_power(self, on):
        if not self.radio.can_power:
            self.tell(False, "it needs the Raw CAT connection")
        elif self.radio.connected and (on or self._may()):
            self.radio.power(on)
            self.log(f"Radio {'on' if on else 'off'}: asked for")

    def toggle_connect(self):
        """The radio and its sound together."""
        if self.radio.thread is not None:
            self.ptt_off(" (disconnecting)")
            if self.tci is not None:
                self.tci.abort("the panel disconnected")
            self.nr_cal.abort("disconnecting")
            self.cw.op.stop()                              # nothing may go on being sent unseen
            self.cw.op.disconnect_key("the radio is not connected")
            self._let_go()
            self.audio_wanted = False
            self.audio.stop()
            self.radio.disconnect()
            self.log("Disconnected")
            return
        self.address = self.host_edit.text().strip()
        if not self.address:
            self.tabs.setCurrentWidget(self.server_tab)
            self.tell(False, "type the address of the radio's computer first")
            return
        kind = BACKENDS[self.backend.currentText()]
        self.cfg.update({"host": self.address, f"port_{kind}": self.port_spin.value(), "backend": kind})
        self.save_cfg()
        self.radio = (CatRadio if kind == "cat" else Radio)(self.log)
        self.radio.connect(self.address, self.port_spin.value())
        self.start_audio()

    def _let_go(self):
        """Before the connection is closed: stop a tuning cycle and a noise calibration, and give what was asked for time to be sent."""
        self.nr_cal.abort("disconnecting")
        if self.radio.connected:
            if self.tune_until:
                self.radio.tune_stop()
                self.tune_until = 0.0
            time.sleep(0.5 if self.nr_cal.active else 0.3)
        self._set_busy()

    def _on_spot(self, on):
        self.tell(*self.cw.op.set_spot(on))

    def toggle_cw(self, _on=False):
        if self.cw.isVisible() and not self.cw.isMinimized():
            self.cw.close()
        else:
            self.cw.showNormal()                       # (out of the Dock too)
            self.cw.raise_()
            self.cw.activateWindow()

    # ---- ten times a second -------------------------------------------------------------------------------------------
    def refresh(self):
        while True:
            try:
                text = self.logq.get_nowait()
            except queue.Empty:
                break
            self.log_box.appendPlainText(time.strftime("%H:%M:%S  ") + text)
            self.status.setText(text)
        radio, now = self.radio, time.monotonic()
        s = radio.snapshot()
        busy = radio.thread is not None
        live = radio.connected and time.time() - s["last_rx"] < STALE_AFTER
        self._watch_noise(s, now)
        self._watch_transmit(s, now)
        text, colour = (("Not connected", "#9e9e9e") if not busy else ("Connecting…", "#fb8c00") if not radio.connected
                        else ("No answer: is the radio on?", "#fb8c00") if not live else
                        ("Tuning", "#e53935") if s["tuning"] else
                        ("TRANSMITTING", "#e53935") if s["ptt"] else ("Receiving", "#43a047"))
        if text != self.state.text():
            self.state.setText(text)
            self.state.setStyleSheet("font-weight: bold;" + (f" color: {colour};" if s["ptt"] and live else ""))
            self.lamp.setStyleSheet(f"background-color: {colour}; border-radius: 7px;")
        self.connect_btn.setText("Disconnect" if busy else "Connect")
        for w in (self.host_edit, self.port_spin, self.backend):
            w.setEnabled(not busy)
        self._show_radio(s, live)
        self._show_meters(s, live, now)
        self._show_filter(s["mode"])
        self.audio_btn.setText("Stop audio" if self.audio.running else "Start audio")
        if now >= self.next_report:
            self.next_report = now + 1.0
            self._show_tci()
            if self.audio.running:
                self.audio_note.setText(self.audio.report()[1])
            elif not self.audio_wanted:
                self.audio_note.setText("The audio is not running. Connect starts it with the radio.")
        # Not setDown(): that would let go of the button while the mouse is pressing it, and the click would be lost
        if self.cw_btn.isChecked() != self.cw.isVisible():
            self.cw_btn.setChecked(self.cw.isVisible())
        for b in (self.spot, self.cw.spot_btn):
            if b.isChecked() != self.cw.op.spot:
                b.setChecked(self.cw.op.spot)
        if self.isVisible():
            for page, what in ((self.radio_tab, self.functions), (self.functions_tab, self.functions_tab),
                               (self.menu_tab, self.menu_tab)):
                if page.isVisible():
                    what.refresh()

    def _watch_transmit(self, s, now):
        if self.ptt_until and not self.radio.connected:
            self.ptt_off(": the connection was lost. The radio's own time-out (menu 036) ends the transmission")
        elif self.ptt_until and now > self.ptt_until:
            self.ptt_off(" (it was on too long)")
        if self.tune_until:
            if now > self.tune_until:
                self.radio.tune_stop()
                self.tune_until = 0.0
                self.log("Tuning took too long, and was stopped")
            elif not s["tuning"] and not s["ptt"] and now > self.tune_until - TUNE_LIMIT + 2.0:
                self.tune_until = 0.0
                self.log("Tuning finished")
        self._set_busy()

    def _pick(self, box, index, name):
        if self._free(name) and index != box.currentIndex() and not box.view().isVisible():
            box.setCurrentIndex(index)

    def _show_radio(self, s, live):
        radio, raw = self.radio, self.radio.units == "raw"
        for v, key in (("A", "freq"), ("B", "freq_b")):
            self.vfo[v].setEnabled(live and s[key] is not None)
            if s[key] is not None and (self._free("vfo" + v) or s[key] == self.vfo[v].hz):
                self.vfo[v].set_hz(s[key])
        split = bool(s["split"])
        # as in K3panel: light blue for the VFO that transmits, dark blue while it does
        on_air = live and bool(s["ptt"] or s["tuning"] or self.ptt_until or self.tci_transmitting()
                               or time.monotonic() < self.live_until)
        for v in "AB":
            self.vfo[v].set_role("" if not live or (v == "B") != split else "on" if on_air else "tx")
        for v, role in (("A", "receive" if split else "receive and transmit"), ("B", "transmit" if split else "")):
            self.vfo_name[v].setText(f"VFO {v}" + (f": {role}" if role and live else ""))
        for w in (self.mode, self.band, self.power, self.ptt, self.tune_btn, self.split):
            w.setEnabled(live or w is self.ptt and bool(self.ptt_until))
        self._pick(self.mode, self.mode.findData(s["mode"]), "mode")
        name = band_of(s["freq"])
        self._pick(self.band, self.band.findText(name) if name else -1, "band")
        if live and name and s["mode"] and not s["ptt"] and self._free("band") and self._free("vfoA") \
                and self._free("mode") and not self.nr_cal.active:
            self.band_mem[name] = [s["freq"], s["mode"]]
            self.cfg["band_memory"] = self.band_mem
        family = bw_family(s["mode"], s["data_mode"]) if radio.can_bw else None
        steps = bw_steps(family) if family else []
        if [self.bw.itemData(i) for i in range(self.bw.count())] != steps:
            self.bw.clear()
            for hz in steps:
                self.bw.addItem(f"{hz} Hz", hz)
        known = bool(steps) and s["bw_idx"] is not None and s["narrow"] is not None
        self.bw.setEnabled(live and known)
        if known:
            self._pick(self.bw, self.bw.findData(bw_hz(family, s["narrow"], s["bw_idx"])), "bw")
        for w in self.clar_controls:
            w.setEnabled(live and raw and s.get("clar") is not None)
        if s.get("clar") is not None and self._free("clar") and s.get("clar") != self.clar_hz:
            self._show_offset(s.get("clar"))
        self.agc.setEnabled(live and s["agc"] is not None)
        if s["agc"] is not None:
            self._pick(self.agc, self.agc.findText(radio.AGC_NAME.get(s["agc"], "")), "agc")
        for w, value, name in ((self.split, split, "split"), (self.atu, bool(s["tuner"]), "atu"),
                               (self.rit, bool(s.get("rit")), "clar_on"), (self.xit, bool(s.get("xit")), "clar_on")):
            if self._free(name) and w.isChecked() != value:
                w.setChecked(value)
        self.atu.setEnabled(live and s["tuner"] is not None and not s["tuning"])
        self.atu.setText("ATU in line" if self.atu.isChecked() else "ATU bypassed")
        self.ptt.setText("Stop TCI" if self.tci_transmitting() else "PTT")
        self.tune_btn.setText("Stop tuning" if self.tune_until or s["tuning"] else "ATU Tune")
        tx_hz = (s["freq_b"] if split else s["freq"]) or 0
        most = 50 if tx_hz > 100_000_000 else 100
        if self.power.maximum() != most:
            self.power.setMaximum(most)
        if s["power_w"] is not None and self._free("power") and not self.power.isSliderDown():
            self.power.setValue(s["power_w"])
        for w in (self.on_btn, self.off_btn):
            w.setEnabled(raw and radio.connected)

    def s9(self):
        """The S meter's raw reading at S9."""
        return audio_whole(self.cfg.get("s9_raw"), S9_RAW, 1, 254)

    def _peak(self, key, value, now, keying):
        """While CW is keyed the readings come and go with the elements: hold the highest for a moment."""
        old, at = self.meter_peak.get(key, (0, 0.0))
        if keying and value < old and now - at < 0.7:
            return old
        self.meter_peak[key] = (value, now)
        return value

    def _show_meters(self, s, live, now):
        m, raw = self.meters, self.radio.units == "raw"
        rx, mic = self.audio.levels()
        for key, value, on in (("rx", rx, self.audio.running), ("mic", mic, self.audio.mic_live)):
            if on:
                m[key].show_value(value, "", MeterBar.AMBER if value > 0.95 else MeterBar.BLUE)
            else:
                m[key].idle()
        op = self.cw.op
        if op.sender.recently(0.3) or op.link.waiting:
            self.live_until = now + 0.9
        keying = now < self.live_until
        if live and not s["ptt"] and (s["s_raw"] if raw else s["s_db"]) is not None:
            if raw:
                value, s9 = s["s_raw"], self.s9()
                over = 60.0 * (value - s9) / (255 - s9)
                text = f"{9 * value / s9:.0f}" if value <= s9 else f"9+{over:.0f} dB"
                m["s"].show_value(value / 255, text, MeterBar.BLUE if value <= s9 else MeterBar.AMBER)
            else:
                db = s["s_db"]
                m["s"].show_value((db + 54) / 114, f"{max(0, 9 + db / 6):.0f}" if db <= 0 else f"9+{db:.0f} dB",
                                  MeterBar.BLUE if db <= 0 else MeterBar.AMBER)
        else:
            m["s"].idle()
        if not (live and (s["ptt"] or keying)):
            for key in ("po", "swr", "alc"):
                m[key].idle()
            self.tci_meter = (0.0, 1.0)
            return
        ends = "_raw" if raw else ""
        po = self._peak("po", (s["po_raw"] if raw else s["po_w"]) or 0, now, keying)
        watts = corrected(self.cfg.get("cal_po" + ends) or [], po, 0.0)
        watts = po if watts is None and not raw else watts
        full = 50.0 if self.power.maximum() == 50 else 100.0
        if watts is None:                                      # not calibrated: do not make up watts
            m["po"].show_value(po / 255, f"{po / 2.55:.0f}% of scale")
        else:
            m["po"].show_value(watts / full, f"{watts:.0f} W")
        swr = self._peak("swr", (s["swr_raw"] if raw else s["swr"]) or 0, now, keying)
        ratio = corrected(self.cfg.get("cal_swr" + ends) or [], swr, 1.0)
        ratio = max(1.0, swr) if ratio is None and not raw else ratio
        if ratio is None:
            m["swr"].show_value(swr / 255, f"{swr / 2.55:.0f}% of scale")
        else:
            m["swr"].show_value((ratio - 1) / 4, f"{ratio:.1f}", MeterBar.RED if ratio >= 3 else
                                MeterBar.AMBER if ratio >= 2 else MeterBar.GREEN)
        self.tci_meter = (watts or 0.0, ratio or 1.0)
        alc = min(1.0, ALC_SCALE * ((s["alc_raw"] or 0) / 255 if raw else s["alc"] or 0.0))
        alc = self._peak("alc", alc, now, keying)
        m["alc"].show_value(alc, f"{100 * alc:.0f}%", MeterBar.RED if alc > 0.5 else MeterBar.AMBER if alc > 0.25
                            else MeterBar.GREEN)

    def closeEvent(self, ev):
        if not self.closing:
            self.closing = True
            self.timer.stop()
            self.cfg["cw_open"] = self.cw.isVisible()
            self.cfg["win_geom"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.shuttle.stop()
            self.powermate.stop()
            self.ring_timer.stop()
            self.ptt_off(" (closing)")
            if self.tci is not None:
                self.tci.stop()                            # (it unkeys for a program that is transmitting)
            self.cw.shutdown()
            self.cw.close()
            self._let_go()
            self.audio.stop()
            self.radio.disconnect()
            self.save_cfg()
        ev.accept()
        QApplication.instance().quit()
