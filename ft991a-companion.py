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
far this one has the radio's controls and meters, its sound with SSNR, the knobs, TCI, and the CW window with logging.
Use one of the two at a time.

    python3 ft991a-companion.py [--host H --port P --backend cat|hamlib]

It needs Python 3.9 or later, PyQt6, sounddevice and numpy, and the ft991*.py files beside it. Its
settings are in ~/.ft991a-companion.json. The first time, it copies them from ft991a-panel.py's file, which it never
changes.
"""
import argparse
import sys
from pathlib import Path

APP_NAME = "FT-991A Companion"
__version__ = "2.0.0a5"


def run(args):
    # Qt is imported here, so that the MIDI helper process, which is this same program, starts without it.
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication
    from ft991main import MainWindow
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    icon = Path(__file__).resolve().parent / "packaging" / "icons" / "ft991a_128.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow(f"{APP_NAME} {__version__}", args)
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
