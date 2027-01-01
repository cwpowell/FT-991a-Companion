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

"""The pieces that the Qt windows share: the frequency display, the meter bar, controls that show and set the radio's
own functions, and a guard that keeps the mouse wheel from changing a setting."""
import time

from PyQt6.QtCore import QEvent, QObject, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QValidator
from PyQt6.QtWidgets import (QAbstractButton, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QProgressBar,
                             QSizePolicy, QSlider, QSpinBox, QWidget)

from ft991cat import FN, FREQ_MAX, FREQ_MIN


# As in K3panel: less room above and below the title of a box, so that the window fits a laptop's screen
TIGHT_BOXES = ("QGroupBox { margin-top: 7px; padding-top: 4px; }"
               "QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 7px; }")


class WheelGuard(QObject):
    """Over a slider, a list or a number the wheel would change it unnoticed: leave the wheel to the page."""

    def __init__(self, page):
        super().__init__(page)
        for kind in (QSlider, QSpinBox, QDoubleSpinBox, QComboBox):
            for w in page.findChildren(kind):
                w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                w.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Wheel:
            ev.ignore()
            return True
        return False


class FrequencyDisplay(QWidget):
    """K3panel's frequency display, with a digit more for 2 m and 70 cm. Click a digit to choose the step (the digits
    below it become 0); then the wheel or Up and Down tune by it, and Left and Right choose another."""
    tuned = pyqtSignal(int)                    # only when the operator tunes, not when the radio says where it is
    DIGITS = 9

    def __init__(self, points=22):
        super().__init__()
        self.hz, self.sel, self._wheel, self.role = 0, 6, 0, ""
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QHBoxLayout(self)
        lay.setSpacing(0)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.addStretch(1)
        self.font_plain = QFont("Menlo", points, QFont.Weight.Bold)
        self.font_plain.setStyleHint(QFont.StyleHint.Monospace)
        self.font_under = QFont(self.font_plain)
        self.font_under.setUnderline(True)
        self.labels, self.dots = [], []
        for i in range(self.DIGITS):
            if i in (3, 6):
                dot = QLabel(".")
                dot.setFont(self.font_plain)
                self.dots.append(dot)
                lay.addWidget(dot)
            label = QLabel("0")
            label.setFont(self.font_plain)
            label.mousePressEvent = lambda _e, k=i: self.select(k, snap=True)
            self.labels.append(label)
            lay.addWidget(label)
        lay.addStretch(1)
        self._show()

    def step(self):
        return 10 ** (self.DIGITS - 1 - self.sel)

    def select(self, i, snap=False):
        self.sel = max(0, min(self.DIGITS - 1, i))
        self.setFocus()
        low = self.hz - self.hz % self.step()
        if snap and low != self.hz and low >= FREQ_MIN:
            self.hz = low
            self.tuned.emit(self.hz)
        self._show()

    def set_hz(self, hz):
        if hz is not None and hz != self.hz:
            self.hz = int(hz)
            self._show()

    def bump(self, steps):
        hz = max(FREQ_MIN, min(FREQ_MAX, self.hz + steps * self.step()))
        if self.hz and hz != self.hz:
            self.hz = hz
            self._show()
            self.tuned.emit(hz)

    def _show(self):
        text = f"{self.hz:{self.DIGITS}d}" if self.hz else " " * self.DIGITS        # no zeros in front
        for i, label in enumerate(self.labels):
            label.setText(text[i])
            label.setFont(self.font_under if i == self.sel else self.font_plain)
        for dot, i in zip(self.dots, (2, 5)):
            dot.setText("." if text[i] != " " else " ")

    def set_role(self, role):
        """"tx": this VFO is the one to transmit on (light blue). "on": it is transmitting (dark blue). "": neither."""
        if role != self.role:
            self.role = role
            back, text = {"tx": ("#64b5f6", "black"), "on": ("#0d47a1", "white")}.get(role, ("transparent", ""))
            self.setStyleSheet(f"FrequencyDisplay {{ background-color: {back}; border-radius: 4px; }}"
                               + (f"QLabel {{ color: {text}; }}" if text else ""))

    def wheelEvent(self, ev):
        self._wheel += ev.angleDelta().y()            # a trackpad sends many small amounts: a step is 120
        steps = int(self._wheel / 120)
        if steps:
            self._wheel -= steps * 120
            self.bump(steps)
        ev.accept()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.bump(1 if k == Qt.Key.Key_Up else -1)
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.select(self.sel + (1 if k == Qt.Key.Key_Right else -1))
        else:
            super().keyPressEvent(ev)


class Capitals(QValidator):
    """Call signs: whatever is typed or pasted into the field becomes capitals."""

    def validate(self, text, pos):
        caps = "".join(c.upper() if len(c.upper()) == 1 else c for c in text)     # (as long as it was: the cursor stays)
        return QValidator.State.Acceptable, caps, pos


class OneLine(QLabel):
    """A grey note that never takes more than one line. What does not fit is cut off, and is in its tool tip."""

    def __init__(self, text=""):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def minimumSizeHint(self):
        return QSize(40, self.fontMetrics().lineSpacing() + 2)

    sizeHint = minimumSizeHint

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setPen(QColor("gray"))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self.fontMetrics().elidedText(" ".join(self.text().split()), Qt.TextElideMode.ElideRight, self.width()))


class WheelLabel(QLabel):
    """A reading that the mouse wheel steps."""
    stepped = pyqtSignal(int)
    _wheel = 0

    def wheelEvent(self, ev):
        self._wheel += ev.angleDelta().y()
        steps = int(self._wheel / 120)
        if steps:
            self._wheel -= steps * 120
            self.stepped.emit(steps)
        ev.accept()


class MeterBar(QProgressBar):
    """K3panel's meter: a bar with its reading written in it."""
    BLUE, GREEN, AMBER, RED = "#1e88e5", "#43a047", "#fb8c00", "#e53935"

    def __init__(self, name):
        super().__init__()
        self.name, self._shown = name, None
        self.setRange(0, 200)
        self.setFixedHeight(16)
        self.idle()

    def show_value(self, fraction, text, colour=BLUE):
        now = (int(round(200 * max(0.0, min(1.0, fraction)))), text, colour)
        if now == self._shown:                        # repaint only a real change
            return
        if self._shown is None or self._shown[2] != colour:
            self.setStyleSheet("QProgressBar { border: 1px solid #777; border-radius: 3px; text-align: center; }"
                               f"QProgressBar::chunk {{ background-color: {colour}; }}")
        self._shown = now
        self.setValue(now[0])
        self.setFormat(f"{self.name} {text}")

    def idle(self):
        self.show_value(0, "—")


class RadioFunctions:
    """Ties controls to the radio's own functions (their names are in ft991cat.FN): reads them, shows what the radio
    says, and writes a change. A function that the radio does not answer in its present mode is greyed out.
    controls is {name: a button, check box, slider, number or list}; a slider's label may be given in labels."""
    READ_EVERY, ANSWER_WITHIN = 3.0, 8.0

    def __init__(self, host, controls, tell, labels=None):
        self.host, self.controls, self.tell, self.labels = host, controls, tell, labels or {}
        self.shown, self.written, self.read_at = {}, {}, 0.0
        for name, w in controls.items():
            item = FN[name]
            if isinstance(w, QAbstractButton):
                off, on = item["opts"]
                w.setCheckable(True)
                w.clicked.connect(lambda down, n=name, a=off, b=on: self.write(n, b if down else a))
            elif isinstance(w, QComboBox):
                for value, text in item["opts"].items():
                    w.addItem(text, value)
                w.activated.connect(lambda _=0, n=name, c=w: self.write(n, c.currentData()))
            else:
                w.setRange(item["lo"], item["hi"])
                w.setSingleStep(item["step"])
                if isinstance(w, QSlider):
                    w.valueChanged.connect(lambda v, n=name: self._label(n, v))
                    w.sliderReleased.connect(lambda n=name, s=w: self._write_number(n, s.value()))
                    w.actionTriggered.connect(lambda _a, n=name, s=w: None if s.isSliderDown() else
                                              self._write_number(n, s.sliderPosition()))
                else:
                    w.setKeyboardTracking(False)
                    w.valueChanged.connect(lambda v, n=name: self._write_number(n, v))
            w.setEnabled(False)

    def _label(self, name, value):
        if name in self.labels:
            self.labels[name].setText(FN[name]["fmt"](value))

    def _write_number(self, name, value):
        item = FN[name]
        value = max(item["lo"], min(item["hi"], round(value / item["step"]) * item["step"]))
        self.write(name, f"{value:0{item['width']}d}")

    def write(self, name, value):
        radio, item = self.host.radio, FN[name]
        why = None
        if radio.units != "raw" or not radio.connected:
            why = "it needs the Raw CAT connection to the radio"
        elif item["rx"]:
            why = self.host.busy_reason()
        if why:
            self.tell(False, why)
        if why or item["warn"] and value != item["opts"][0] and not self.host.ask(item["label"], item["warn"]):
            self.shown.clear()                        # put the control back
            return
        self.written[name] = (value, time.monotonic())
        radio.write_function(f"{item['prefix']}{value};", item["read"])

    def refresh(self):
        """Call it often while the controls can be seen."""
        radio, now = self.host.radio, time.monotonic()
        talking = radio.units == "raw" and radio.connected
        sending = bool(radio.snapshot().get("ptt"))
        if talking and not sending and now - self.read_at > self.READ_EVERY:
            self.read_at = now
            radio.read_functions([FN[n]["read"] for n in self.controls])
        vals, times = radio.fn_snapshot()
        for name, w in self.controls.items():
            prefix = FN[name]["prefix"]
            when, raw = times.get(prefix, 0.0), vals.get(prefix)
            known = talking and raw is not None and (now - when < self.ANSWER_WITHIN or sending and w.isEnabled())
            if w.isEnabled() != known:
                w.setEnabled(known)
            if not known:
                continue
            if name in self.written:
                value, at = self.written[name]
                if when <= at and now - at < 4.0:
                    continue                          # it has not answered yet
                del self.written[name]
                if raw != value:
                    self.tell(False, f"the radio did not take {FN[name]['label']}")
                    self.shown.pop(name, None)
            if raw == self.shown.get(name) or isinstance(w, QSlider) and w.isSliderDown() \
                    or isinstance(w, QSpinBox) and w.hasFocus():
                continue
            self.shown[name] = raw
            w.blockSignals(True)
            if isinstance(w, QAbstractButton):
                w.setChecked(raw == FN[name]["opts"][1])
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(w.findData(raw))
            else:
                w.setValue(int(raw))
                self._label(name, int(raw))
            w.blockSignals(False)
