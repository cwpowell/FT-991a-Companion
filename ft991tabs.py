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

"""The Function tab (the radio's front-panel functions) and the Menu tab (its menu, items 001 to 153). What they show and
set comes from the tables in ft991cat.py. Both need the Raw CAT connection."""
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QScrollArea, QSlider, QTabWidget, QVBoxLayout, QWidget)

from ft991cat import (FN_PAGES, FUNCTIONS, MENU, MENU_GROUPS, MENU_WARN, menu_decode, menu_encode, menu_group_title,
                      menu_text)
from ft991widgets import RadioFunctions, WheelGuard

NEEDS_RAW = "It needs the Raw CAT connection. You are using Hamlib, which cannot reach this."


def _grey():
    label = QLabel()
    label.setStyleSheet("color: gray;")
    label.setWordWrap(True)
    return label


def _state(radio, text):
    return NEEDS_RAW if radio.units != "raw" else text if radio.connected else "Not connected to the radio."


class FunctionTab(QWidget):
    """Preamp, squelch, contour, notches, speech processor, VOX, keyer, repeater shift and the rest, in five pages. The
    page that shows is read every few seconds, so a change made on the radio appears here."""

    def __init__(self, host):
        super().__init__()
        self.host, self.controls, self.parts = host, {}, []
        lay = QVBoxLayout(self)
        self.pages = QTabWidget()
        for page, title in enumerate(FN_PAGES):
            w = QWidget()
            g = QGridLayout(w)
            g.setColumnStretch(1, 1)
            controls, labels = {}, {}
            for r, item in enumerate(f for f in FUNCTIONS if f["page"] == page):
                control = {"toggle": QCheckBox, "choice": QComboBox}.get(item["kind"])
                control = control() if control else QSlider(Qt.Orientation.Horizontal)
                g.addWidget(QLabel(item["label"]), r, 0)
                if item["kind"] == "slider":
                    value = labels[item["id"]] = QLabel()
                    value.setMinimumWidth(64)
                    g.addWidget(control, r, 1)
                    g.addWidget(value, r, 2)
                else:
                    g.addWidget(control, r, 1, 1, 2)
                controls[item["id"]] = control
            g.setRowStretch(g.rowCount(), 1)
            self.controls.update(controls)
            self.parts.append(RadioFunctions(host, controls, host.tell, labels))
            self.pages.addTab(w, title)
        self.pages.currentChanged.connect(self._on_page)
        lay.addWidget(self.pages)
        self.note = _grey()
        lay.addWidget(self.note)
        self.guard = WheelGuard(self)

    def _on_page(self, i):
        self.parts[i].read_at = 0.0                        # read it now

    def refresh(self):
        self.parts[self.pages.currentIndex()].refresh()
        text = _state(self.host.radio, "A change is sent to the radio at once and read back. What the radio does not "
                                       "answer in its present mode is greyed out.")
        if text != self.note.text():
            self.note.setText(text)


class MenuTab(QWidget):
    """The radio's menu by sections. A section is read when it is shown. A change is written at once and read back, never
    while the radio transmits, and the few risky items ask first."""
    TOGGLES = (["OFF", "ON"], ["DISABLE", "ENABLE"])

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.pages, self.rows = {}, {}                     # section -> its page; item -> (what it is, control, label)
        self.shown, self.written = {}, {}                  # item -> what is on screen; (value, when) until it is confirmed
        self.asked, self.was_talking, self.next = set(), False, 0.0
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.section = QComboBox()
        self.section.addItems([menu_group_title(i) for i in range(len(MENU_GROUPS))])
        self.section.currentIndexChanged.connect(self.show_section)
        row.addWidget(self.section, 1)
        for text, slot, tip in (("Read", self.read_section, "Read this section again"),
                                ("Read all", self.read_all, "Read all 153 items (a few seconds)")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(b)
        lay.addLayout(row)
        self.note = _grey()
        lay.addWidget(self.note)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        lay.addWidget(self.area, 1)
        self.guards = [WheelGuard(self)]
        self.show_section(0)

    @staticmethod
    def numbers(section):
        _title, first, last = MENU_GROUPS[section]
        return [f"{n:03d}" for n in range(first, last + 1)]

    def talking(self):
        return self.host.radio.units == "raw" and self.host.radio.connected

    # ---- the sections ----------------------------------------------------------------------------------------------
    def show_section(self, i):
        old = self.area.takeWidget()
        if old is not None:
            old.hide()
        if i not in self.pages:
            self.pages[i] = self._page(i)
        self.area.setWidget(self.pages[i])
        self.pages[i].show()
        self.next = 0.0

    def _page(self, section):
        page = QWidget()
        g = QGridLayout(page)
        g.setVerticalSpacing(3)
        g.setColumnStretch(1, 1)
        for r, num in enumerate(self.numbers(section)):
            item = MENU[num]
            value = QLabel("…")
            value.setMinimumWidth(70)
            what, w = self._control(num, item)
            g.addWidget(QLabel(f"{num}  {item['name']}"), r, 0)
            if w is None:
                g.addWidget(value, r, 1, 1, 2)
            else:
                w.setEnabled(False)
                g.addWidget(w, r, 1)
                g.addWidget(value, r, 2)
            self.rows[num] = (what, w, value)
        g.setRowStretch(g.rowCount(), 1)
        self.guards.append(WheelGuard(page))
        return page

    def _control(self, num, item):
        kind = item["kind"]
        if kind == "opt" and list(item["opts"].values()) in self.TOGGLES:
            w = QCheckBox()
            w.clicked.connect(lambda on: self.commit(num, list(item["opts"])[1 if on else 0]))
            return "toggle", w
        if kind == "opt":
            w = QComboBox()
            for raw, text in item["opts"].items():
                w.addItem(text, raw)
            w.activated.connect(lambda _=0: self.commit(num, w.currentData()))
            return "choice", w
        if kind in ("num", "sgn") and (item["hi"] - item["lo"]) / item["step"] <= 1000:
            w = QSlider(Qt.Orientation.Horizontal)         # it counts steps, so it stops only where the radio can
            w.setRange(0, (item["hi"] - item["lo"]) // item["step"])
            w.setMinimumWidth(110)
            number = lambda steps: item["lo"] + steps * item["step"]
            w.valueChanged.connect(lambda v: self.rows[num][2].setText(menu_text(item, number(v))))
            w.sliderReleased.connect(lambda: self._number(num, number(w.value())))
            w.actionTriggered.connect(
                lambda _a: None if w.isSliderDown() else self._number(num, number(w.sliderPosition())))
            return "slider", w
        if kind == "num":
            w = QLineEdit()
            w.returnPressed.connect(lambda: self._typed(num))
            w.editingFinished.connect(lambda: self.shown.pop(num, None))      # not confirmed with Return: put it back
            return "entry", w
        return "ro", None

    # ---- reading ---------------------------------------------------------------------------------------------------
    def read_section(self):
        if self.talking():
            self.asked.add(self.section.currentIndex())
            self.host.radio.read_menus(self.numbers(self.section.currentIndex()))

    def read_all(self):
        if self.talking():
            self.asked.update(range(len(MENU_GROUPS)))
            self.host.radio.read_menus(sorted(MENU))
            self.host.log("Reading all 153 menu items from the radio (a few seconds)")

    @staticmethod
    def describe(item, raw):
        if item["kind"] == "opt":
            return item["opts"].get(raw, f"({raw})")
        return menu_text(item, menu_decode(item, raw)) if item["kind"] in ("num", "sgn") else raw

    def refresh(self):
        """Call it often while the tab shows."""
        now, radio, talking = time.monotonic(), self.host.radio, self.talking()
        if now < self.next:
            return
        self.next = now + 0.25
        if talking != self.was_talking:                    # connected again, or lost: what is known is old
            self.was_talking = talking
            self.asked.clear()
            self.written.clear()
            self.shown.clear()
        section = self.section.currentIndex()
        if talking and section not in self.asked:
            self.read_section()
        vals, times = radio.menu_snapshot()
        for num, (value, at) in list(self.written.items()):
            item, got = MENU[num], vals.get(num)
            if times.get(num, 0.0) > at:
                if got != value and menu_decode(item, got) != menu_decode(item, value):
                    self.host.tell(False, f"menu {num} {item['name']}: the radio did not take "
                                          f"{self.describe(item, value)}; it says {self.describe(item, got)}")
            elif now - at > 5.0:
                self.host.tell(False, f"menu {num} {item['name']}: no answer from the radio")
            else:
                continue
            self.shown.pop(num, None)
            del self.written[num]
        here = self.numbers(section)
        for num in here:
            what, w, label = self.rows[num]
            raw = vals.get(num)
            if w is not None and w.isEnabled() != (talking and raw is not None):
                w.setEnabled(talking and raw is not None)
            if raw is None or num in self.written or self.shown.get(num) == raw \
                    or what == "slider" and w.isSliderDown() or what == "choice" and w.view().isVisible() \
                    or what == "entry" and w.hasFocus() and w.isModified():
                continue
            self.shown[num] = raw
            self._show(MENU[num], raw, what, w, label)
        text = _state(radio, f"{sum(n in vals for n in here)} of {len(here)} items read. A change is sent to the radio "
                             "as soon as you make it.")
        if text != self.note.text():
            self.note.setText(text)

    def _show(self, item, raw, what, w, label):
        if what == "slider":
            value = menu_decode(item, raw)
            if value is not None:
                w.blockSignals(True)
                w.setValue(round((value - item["lo"]) / item["step"]))
                w.blockSignals(False)
        elif what == "toggle":
            w.setChecked(raw == list(item["opts"])[1])
        elif what == "choice":
            w.setCurrentIndex(w.findData(raw))
        elif what == "entry":
            w.setText(raw.lstrip("0") or "0")
            w.setModified(False)
        label.setText("" if what == "choice" and w.currentIndex() >= 0 else
                      (item["unit"] or f"{item['lo']} to {item['hi']}") if what == "entry" else self.describe(item, raw))

    # ---- writing ---------------------------------------------------------------------------------------------------
    def _number(self, num, value):
        raw = self.host.radio.menu_snapshot()[0].get(num)
        self.commit(num, menu_encode(MENU[num], value, len(raw) if raw else None))     # as wide as the radio's own

    def _typed(self, num):
        item, w = MENU[num], self.rows[num][1]
        text = w.text().strip()
        w.setModified(False)
        if text.isascii() and text.isdigit() and item["lo"] <= int(text) <= item["hi"]:
            self._number(num, int(text))
        else:
            self.host.tell(False, f"{item['name']} must be from {item['lo']} to {item['hi']}")
            self.shown.pop(num, None)

    def commit(self, num, value):
        radio, item = self.host.radio, MENU[num]
        if self.shown.get(num) == value and num not in self.written:
            return
        s = radio.snapshot()
        why = ("it needs the Raw CAT connection to the radio" if not self.talking() else
               "the radio is transmitting: change its menu while it receives" if s.get("ptt") or s.get("tuning") else None)
        if why:
            self.host.tell(False, why)
        elif num not in MENU_WARN or self.host.ask(f"{num} {item['name']}", MENU_WARN[num]):
            if self.talking() and not radio.snapshot().get("ptt"):             # (still so, after the question)
                self.written[num] = (value, time.monotonic())
                radio.write_menu(num, value)
                self.host.log(f"Menu {num} {item['name']} set to {self.describe(item, value)}")
                return
        self.shown.pop(num, None)                          # show what the radio has
