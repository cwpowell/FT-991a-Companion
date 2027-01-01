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

"""The Contour ShuttleXpress and the Griffin PowerMate, read on threads of their own. They only say what was turned and
pressed; the main window decides what it does. From K3panel's shuttle.py and powermate.py.

Both are read with hidapi (pip install hidapi). On Linux the kernel has its own PowerMate driver, so that one is read
through evdev there (pip install evdev). A device may be plugged in later: it is looked for until it is there."""
import sys
import threading

from PyQt6.QtCore import QObject, pyqtSignal

try:
    import hid
except Exception:
    hid = None
try:
    import evdev
except Exception:                                  # (always, except on Linux)
    evdev = None

_hid_lock = threading.Lock()                       # hidapi's list of devices is not for two threads at once


class KnobReader(QObject):
    status = pyqtSignal(str)                       # connected, waiting, in use, no access, no hidapi, no evdev, off
    VENDOR, PRODUCTS = 0, ()
    LOOK_EVERY = 1.5

    def __init__(self):
        super().__init__()
        self.now = "off"
        self._stop = None                          # each thread has its own, so an old one can never live on

    def _say(self, text):
        if text != self.now:
            self.now = text
            self.status.emit(text)

    def start(self):
        if self._stop is not None:
            return
        self._stop = threading.Event()
        self.now = ""
        threading.Thread(target=self._run, args=(self._stop,), daemon=True).start()

    def stop(self):
        if self._stop is not None:
            self._stop.set()
            self._stop = None
        self._say("off")

    def _run(self, stop):
        self._run_hid(stop)

    def _run_hid(self, stop):
        if hid is None:
            return None if stop.is_set() else self._say("no hidapi")
        while not stop.is_set():
            dev, state = self._open()
            if dev is None:
                if not stop.is_set():
                    self._say(state)
                stop.wait(self.LOOK_EVERY)
                continue
            self._say("connected")
            self.fresh()
            try:
                while not stop.is_set():
                    data = dev.read(8, timeout_ms=200)
                    if data and not stop.is_set():
                        self.report(data)
            except Exception:
                pass                               # it was unplugged: look for it again
            finally:
                self.let_go()
                try:
                    dev.close()
                except Exception:
                    pass
        return None

    def _open(self):
        """(the device, None) or (None, why not)."""
        with _hid_lock:
            try:
                found = [d for d in hid.enumerate(self.VENDOR, 0) if d.get("product_id") in self.PRODUCTS]
                if not found:
                    return None, "waiting"
                dev = hid.device()
            except Exception:
                return None, "waiting"
            try:
                if found[0].get("path"):
                    dev.open_path(found[0]["path"])
                else:
                    dev.open(self.VENDOR, found[0]["product_id"])
                return dev, None
            except Exception:
                return None, "in use"              # it is there, but another program has it (or there is no permission)

    def fresh(self):
        """A device was just opened."""

    def report(self, data):
        """Say what a report means."""

    def let_go(self):
        """The device is gone: nothing may be left turned or pressed."""


class ShuttleXpress(KnobReader):
    jog = pyqtSignal(int)                          # clicks of the wheel, clockwise positive
    ring = pyqtSignal(int)                         # the spring ring, -7 to 7; 0 at rest
    button = pyqtSignal(int, bool)                 # 0 to 4 from the left, pressed or let go
    VENDOR, PRODUCTS = 0x0B33, (0x0020,)

    def fresh(self):
        self._jog, self._ring, self._buttons = None, 0, 0

    def report(self, data):
        """Five bytes: the ring, the wheel's position (it wraps at 256), nothing, and the buttons."""
        if len(data) < 5:
            return
        ring = data[0] - 256 if data[0] > 127 else data[0]
        if ring != self._ring:
            self._ring = ring
            self.ring.emit(ring)
        if self._jog is not None and data[1] != self._jog:
            self.jog.emit((data[1] - self._jog + 128) % 256 - 128)
        self._jog = data[1]                        # the first report only says where the wheel is
        buttons = data[3] >> 4 | (data[4] & 1) << 4
        for i in range(5):
            if (buttons ^ self._buttons) >> i & 1:
                self.button.emit(i, bool(buttons >> i & 1))
        self._buttons = buttons

    def let_go(self):
        self.ring.emit(0)


class PowerMate(KnobReader):
    turned = pyqtSignal(int)                       # clicks, clockwise positive
    pressed = pyqtSignal(bool)
    VENDOR, PRODUCTS = 0x077D, (0x0410, 0x04AA)

    def fresh(self):
        self._down = 0

    def report(self, data):
        if data[0] & 1 != self._down:
            self._down = data[0] & 1
            self.pressed.emit(bool(self._down))
        if len(data) > 1 and data[1]:
            self.turned.emit(data[1] - 256 if data[1] > 127 else data[1])

    def let_go(self):
        if self._down:
            self.pressed.emit(False)

    def _run(self, stop):
        if not sys.platform.startswith("linux"):
            return self._run_hid(stop)
        if evdev is None:
            return None if stop.is_set() else self._say("no evdev")
        return self._run_evdev(stop)

    def _find_evdev(self):
        for path in evdev.list_devices():
            try:
                d = evdev.InputDevice(path)
            except PermissionError:
                return None, "no access"
            except OSError:
                continue
            if d.info.vendor == self.VENDOR or "powermate" in (d.name or "").lower():
                return d, None
            d.close()
        return None, "waiting"

    def _run_evdev(self, stop):
        import select
        code = evdev.ecodes
        while not stop.is_set():
            dev, state = self._find_evdev()
            if dev is None:
                if not stop.is_set():
                    self._say(state)
                stop.wait(self.LOOK_EVERY)
                continue
            self._say("connected")
            self.fresh()
            try:
                while not stop.is_set():
                    if not select.select([dev.fd], [], [], 0.2)[0]:
                        continue
                    for ev in dev.read():
                        if ev.type == code.EV_REL and ev.code == code.REL_DIAL and ev.value:
                            self.turned.emit(int(ev.value))
                        elif ev.type == code.EV_KEY and ev.code == code.BTN_0 and ev.value in (0, 1):
                            self._down = ev.value
                            self.pressed.emit(bool(ev.value))
            except OSError:
                pass
            finally:
                self.let_go()
                try:
                    dev.close()
                except OSError:
                    pass
        return None
