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

"""What the program says about itself: its licence, and the self-test that an installer build runs to prove that everything
is inside the packaged program."""
import sys
from pathlib import Path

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


def show_license(name, version, what="notice"):
    """What --license prints: the GPL notice, or one of the three texts in full."""
    d = license_dir()
    if what != "notice":
        if d is None:
            print(f"The licence files were not found next to the program. They are in {LICENSE_HOME}")
            return 1
        print((d / LICENSE_PARTS[what]).read_text(encoding="utf-8"))
        return 0
    print(LICENSE_NOTICE.format(name=name, version=version))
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


def run_selftest(path, version):
    """Write a short report of what this (packaged) program can see to the file path. The exit code: 1 if anything failed."""
    rows = []

    def check(name, fn):
        try:
            rows.append(("OK  ", name, str(fn())))
        except Exception as exc:
            rows.append(("FAIL", name, f"{type(exc).__name__}: {exc}"))

    def need(ok, why):
        if not ok:
            raise RuntimeError(why)

    def window():
        from PyQt6.QtCore import QT_VERSION_STR
        from PyQt6.QtWidgets import QApplication, QLabel
        app = QApplication.instance() or QApplication(sys.argv[:1])
        label = QLabel("FT-991A")
        need(not label.grab().isNull(), "Qt could not draw")
        return f"Qt {QT_VERSION_STR}, {app.platformName()}"

    def modules():
        import ft991main
        return f"ft991main and the rest, {ft991main.MainWindow.__name__}"

    def sound():
        import ft991audio as a
        need(a.AUDIO_OK, a.AUDIO_ERR)
        return f"sounddevice {a.sd.__version__}, {a.sd.get_portaudio_version()[1]}"

    def opus():
        import ft991audio as a
        need(a.HAVE_OPUS, a.OPUS_ERR)
        text = a.opuslib.api.info.get_version_string()
        text = text.decode("ascii", "replace") if isinstance(text, bytes) else text
        return f"{text} (shipped with the program: {a._bundled_opus or 'no, using the system copy'})"

    def noise():
        import ft991audio as a
        need(a.HAVE_NUMPY, "numpy is not installed, so SSNR is off")
        nr = a.SpectralNR(48000)                           # a real pass through the FFT, not just the import
        nr.enabled = True
        for _ in range(4):
            out = nr.process(bytes(960))
        need(len(out) == 960, "the noise reduction returned the wrong amount of audio")
        return f"numpy {a.np.__version__}, SSNR ran"

    def licences():
        d = license_dir()
        need(d or not getattr(sys, "frozen", False), "the licence files are not inside the packaged program")
        return f"{', '.join(LICENSE_FILES)} in {d}" if d else "not next to this file"

    def midi():
        import importlib.util
        need(importlib.util.find_spec("rtmidi"), "python-rtmidi is missing")       # (only the MIDI helper process loads it)
        return "python-rtmidi (keys and paddles)"

    def knobs():
        import hid
        hid.enumerate(0x0B33, 0x0020)
        if sys.platform.startswith("linux"):
            import evdev                                   # noqa: F401  (the PowerMate)
        return "hidapi (ShuttleXpress, PowerMate)"

    check("panel version", lambda: version)
    check("python", lambda: f"{sys.version.split()[0]} on {sys.platform}, packaged={bool(getattr(sys, 'frozen', False))}")
    for name, fn in (("Qt", window), ("the program's own modules", modules), ("sounddevice and PortAudio", sound),
                     ("Opus library", opus), ("numpy (noise reduction)", noise), ("MIDI library", midi),
                     ("knobs", knobs), ("licence files", licences)):
        check(name, fn)
    text = "\n".join(f"{status} {name}: {detail}" for status, name, detail in rows) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(text, end="")
    return 1 if any(status == "FAIL" for status, _, _ in rows) else 0
