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
ft991a-companion.py - the FT-991A Companion in Qt 6, in the style of K3panel.

It is being built in stages beside ft991a-panel.py, which stays the program to use until everything has moved. So
far this one connects to the radio and has the CW window. Use one of the two at a time.

    python3 ft991a-companion.py [--host H --port P --backend cat|hamlib]

It needs Python 3.9 or later and PyQt6 (pip install PyQt6), and these files beside it: ft991cat.py, ft991cw.py and
ft991cwwin.py. Its settings are in ~/.ft991a-companion.json. The first time, it copies them from ft991a-panel.py's
file, which it never changes.
"""
import argparse
import json
import os
import queue
import sys
import time
from pathlib import Path

APP_NAME = "FT-991A Companion"
__version__ = "2.0.0a1"

SETTINGS_FILE = Path.home() / ".ft991a-companion.json"
OLD_SETTINGS = (Path.home() / ".ft991a-panel.json", Path.home() / ".ft991a_panel.json")
STALE_AFTER = 3.0                 # seconds without a reply before what is shown is greyed out


def load_settings():
    """This program's settings, or the older panel's the first time."""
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


def run(args):
    # Qt is imported here, so that the MIDI helper process, which is this same program, starts without it.
    from PyQt6.QtCore import QTimer
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import (QApplication, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                                 QPushButton, QSpinBox, QVBoxLayout, QWidget)
    from ft991cat import BACKENDS, LABEL_OF, CatRadio, Radio
    from ft991cwwin import CwWindow

    class MainWindow(QWidget):
        """The connection, what the radio is doing, and the log. The tabs of the full panel will come here. It is also
        the CW window's host (see ft991cwwin.py)."""

        def __init__(self):
            super().__init__()
            self.cfg = load_settings()
            self.logq = queue.Queue()
            self.radio = Radio(self.log)
            self.address = ""                              # plain copies of the fields: other threads read them
            self.closing = False
            self.setWindowTitle(f"{APP_NAME} {__version__}")
            lay = QVBoxLayout(self)
            row = QHBoxLayout()
            self.backend = QComboBox()
            self.backend.addItems(BACKENDS)
            kind = args.backend or self.cfg.get("backend", "cat")
            self.backend.setCurrentText(next((k for k, v in BACKENDS.items() if v == kind), "Raw CAT (ser2net)"))
            self.host_edit = QLineEdit(args.host or str(self.cfg.get("host", "")))
            self.host_edit.setPlaceholderText("the radio's computer")
            self.port_spin = QSpinBox()
            self.port_spin.setRange(1, 65535)
            self.show_port()
            if args.port:
                self.port_spin.setValue(args.port)
            self.backend.activated.connect(self.show_port)
            self.connect_btn = QPushButton("Connect")
            self.connect_btn.clicked.connect(self.toggle_connect)
            for w in (self.backend, self.host_edit, self.port_spin, self.connect_btn):
                row.addWidget(w, 1 if w is self.host_edit else 0)
            lay.addLayout(row)
            grid = QGridLayout()
            self.freq, self.mode, self.state = QLabel("—"), QLabel("—"), QLabel("Not connected")
            font = self.freq.font()
            font.setPointSize(font.pointSize() + 12)
            font.setBold(True)
            self.freq.setFont(font)
            grid.addWidget(self.freq, 0, 0)
            grid.addWidget(self.mode, 0, 1)
            grid.addWidget(self.state, 0, 2)
            grid.setColumnStretch(2, 1)
            self.cw_btn = QPushButton("CW window")
            self.cw_btn.clicked.connect(self.toggle_cw)
            grid.addWidget(self.cw_btn, 0, 3)
            lay.addLayout(grid)
            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setMaximumBlockCount(500)
            lay.addWidget(self.log_box, 1)
            self.resize(620, 300)
            self.address = self.host_edit.text().strip()
            self.cw = CwWindow(self)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.refresh)
            self.timer.start(100)
            if self.cfg.get("cw_open"):
                self.cw.show()
            if args.host:
                self.toggle_connect()

        def show_port(self, *_):
            """Each kind of connection has its own port, kept under the names that ft991a-panel.py uses."""
            kind = BACKENDS[self.backend.currentText()]
            default = 4532 if kind == "hamlib" else 4533
            try:
                self.port_spin.setValue(int(self.cfg.get(f"port_{kind}") or default))
            except (TypeError, ValueError):
                self.port_spin.setValue(default)

        # what the CW window asks of its host
        def log(self, text):
            self.logq.put(text)

        def save_cfg(self):
            try:
                write_settings(self.cfg)
            except OSError as exc:
                self.log(f"The settings could not be saved: {exc}")

        def default_host(self):
            return str(self.cfg.get("audio_host") or "").strip() or self.address

        def busy_reason(self):
            return None                                    # nothing here transmits, tunes or calibrates yet

        def toggle_connect(self):
            if self.radio.thread is not None:
                self.cw.op.stop()                          # nothing may go on being sent unseen
                self.radio.disconnect()
                self.connect_btn.setText("Connect")
                self.log("Disconnected")
                return
            self.address = self.host_edit.text().strip()
            if not self.address:
                self.log("Type the address of the radio's computer first")
                return
            kind = BACKENDS[self.backend.currentText()]
            self.cfg.update({"host": self.address, f"port_{kind}": self.port_spin.value(), "backend": kind})
            self.save_cfg()
            self.radio = (CatRadio if kind == "cat" else Radio)(self.log)
            self.radio.connect(self.address, self.port_spin.value())
            self.connect_btn.setText("Disconnect")

        def toggle_cw(self):
            if self.cw.isVisible():
                self.cw.close()
            else:
                self.cw.show()
                self.cw.raise_()

        def refresh(self):
            while True:
                try:
                    text = self.logq.get_nowait()
                except queue.Empty:
                    break
                self.log_box.appendPlainText(time.strftime("%H:%M:%S  ") + text)
            s = self.radio.snapshot()
            busy = self.radio.thread is not None
            live = self.radio.connected and time.time() - s["last_rx"] < STALE_AFTER
            for w in (self.host_edit, self.port_spin, self.backend):
                w.setEnabled(not busy)
            hz = s["freq"]
            self.freq.setText(f"{hz // 1_000_000}.{hz // 1000 % 1000:03d}.{hz % 1000:03d}" if hz else "—")
            self.freq.setEnabled(live)
            self.mode.setText(LABEL_OF.get(s["mode"], s["mode"] or "—"))
            self.mode.setEnabled(live)
            text, colour = (("Not connected", "gray") if not busy else ("Connecting...", "gray")
                            if not self.radio.connected else ("No answer from the radio", "#c62828") if not live else
                            ("TRANSMITTING", "#c62828") if s["ptt"] else ("Receiving", "#2e7d32"))
            self.state.setText(text)
            self.state.setStyleSheet(f"color: {colour}; font-weight: bold;")
            self.cw_btn.setText("Hide CW" if self.cw.isVisible() else "CW window")

        def closeEvent(self, ev):
            if not self.closing:
                self.closing = True
                self.timer.stop()
                self.cfg["cw_open"] = self.cw.isVisible()
                self.cw.shutdown()
                self.cw.close()
                self.radio.disconnect()
            ev.accept()
            QApplication.instance().quit()

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    icon = Path(__file__).resolve().parent / "packaging" / "icons" / "ft991a_128.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    return app.exec()


def main():
    ap = argparse.ArgumentParser(description="FT-991A Companion (Qt 6)")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    ap.add_argument("--host", help="the radio's computer (connects at once)")
    ap.add_argument("--port", type=int, help="the port of ser2net or rigctld")
    ap.add_argument("--backend", choices=("cat", "hamlib"), help="cat = raw Yaesu CAT through ser2net; hamlib = rigctld")
    ap.add_argument("--rtmidi-probe", metavar="FILE", help=argparse.SUPPRESS)      # used by the program itself
    ap.add_argument("--midi-helper", metavar="PORT", help=argparse.SUPPRESS)       # the MIDI helper process
    args = ap.parse_args()
    if args.midi_helper or args.rtmidi_probe:
        import ft991cw
        return (ft991cw.midi_helper_main(int(args.midi_helper)) if args.midi_helper
                else ft991cw.rtmidi_probe(args.rtmidi_probe))
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
