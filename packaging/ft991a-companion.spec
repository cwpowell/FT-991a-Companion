# -*- mode: python ; coding: utf-8 -*-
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

# PyInstaller recipe for FT-991A Companion, for macOS, Windows and Linux.
# Do not run it directly; use the build script for your system:
#     macOS:    bash packaging/build-macos.sh
#     Windows:  packaging\build-windows.bat
#     Linux:    bash packaging/build-linux.sh
#
# The program is a few Python files kept together, which PyInstaller finds by itself, and PyQt6, which it has its
# own hooks for. What the packaged program needs besides is the Opus library, which is added here:
#   Windows: Contributions/opus.dll
#   macOS and Linux:  the path in the LIBOPUS environment variable (the build script sets it)
# The sound library (PortAudio) comes inside the sounddevice package on macOS and Windows, and PyInstaller's own
# hook for sounddevice collects it. On Linux it is the system's own (libportaudio2).
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))
ICONS = os.path.join(ROOT, "packaging", "icons")
def _panel_version():
    """The version in ft991a-companion.py, unless the build script says otherwise."""
    import re
    with open(os.path.join(ROOT, "ft991a-companion.py"), encoding="utf-8") as f:
        m = re.search(r'^__version__ = "([^"]+)"', f.read(), re.M)
    return m.group(1) if m else "0.0.0"


VERSION = os.environ.get("PANEL_VERSION") or _panel_version()

binaries = []
if sys.platform == "win32":
    binaries.append((os.path.join(ROOT, "Contributions", "opus.dll"), "."))
elif os.environ.get("LIBOPUS"):
    binaries.append((os.environ["LIBOPUS"], "."))

a = Analysis(
    [os.path.join(ROOT, "ft991a-companion.py")],
    pathex=[ROOT],
    binaries=binaries,
    # the licence files travel inside every packaged program (see ft991about.py)
    datas=[(os.path.join(ROOT, name), "licenses") for name in ("LICENSE", "NOTICE.md", "THIRD-PARTY-LICENSES.txt")]
          + [(os.path.join(ICONS, "ft991a_128.png"), os.path.join("packaging", "icons"))],
    # rtmidi is for keys and paddles (only the helper process loads it), hid and evdev are for the knobs
    hiddenimports=["rtmidi", "hid", "ft991main", "ft991about", "ft991cw"]
                  + (["evdev"] if sys.platform.startswith("linux") else []),
    # numpy is needed (noise reduction); these are not, and leaving them out keeps the app smaller
    excludes=["tkinter", "PyQt6.QtWebEngineCore", "PyQt6.QtQml", "PyQt6.QtQuick", "matplotlib", "scipy", "pandas", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(
        pyz, a.scripts, [],
        exclude_binaries=True,
        name="FT-991A Companion",
        console=False,
        upx=False,
        argv_emulation=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="FT-991A Companion")
    app = BUNDLE(
        coll,
        name="FT-991A Companion.app",
        icon=os.path.join(ICONS, "ft991a.icns"),
        bundle_identifier="io.github.cwpowell.ft991a-companion",
        info_plist={
            "CFBundleName": "FT-991A Companion",
            "CFBundleDisplayName": "FT-991A Companion",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            # macOS refuses microphone access to an app that does not say why it wants it
            "NSMicrophoneUsageDescription":
                "FT-991A Companion sends your microphone to the radio when you transmit.",
        },
    )
else:
    # Windows and Linux: one file, no console window
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name="FT-991A-Companion",
        console=False,
        upx=False,
        icon=os.path.join(ICONS, "ft991a.ico"),      # used on Windows; ignored elsewhere
    )
