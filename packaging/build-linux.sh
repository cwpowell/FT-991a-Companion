#!/bin/bash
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

# Build "FT-991A-Companion", one file that needs no Python, for Linux:
#   dist/ft-991a-linux-<x86_64 or aarch64>-<version>.tar.gz
# It runs on this system's version of glibc and later ones, so build it on the oldest system that it is for.
#
# You need Python 3.9 or later with venv, a C compiler (for evdev), and the library libopus0, which goes inside. The
# sound library is the system's own, here and wherever the program runs: sudo apt install libportaudio2
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
# the version number lives in ft991a-companion.py (set PANEL_VERSION to override it)
export PANEL_VERSION="${PANEL_VERSION:-$("$PYTHON" packaging/version.py)}"
NAME=FT-991A-Companion
echo "== Linux $(uname -m) build, version $PANEL_VERSION, $($PYTHON --version)"

# 1. the Opus library, which goes inside
library() { ldconfig -p | awk -v name="$1" '$1 == name {print $NF; exit}'; }
export LIBOPUS="${LIBOPUS:-$(library libopus.so.0)}"
#    (and Qt's own needs for a window, which go inside when they are here: without them no window opens, and the
#    self-test on a system with no display would not notice)
for name in libopus.so.0 libportaudio.so.2 libxcb-cursor.so.0 libxcb-icccm.so.4 libxcb-image.so.0 libxcb-keysyms.so.1 \
            libxcb-randr.so.0 libxcb-render-util.so.0 libxcb-shape.so.0 libxcb-xkb.so.1 libxkbcommon-x11.so.0; do
    [ -n "$(library "$name")" ] || { echo "$name is missing. Install the libraries first: sudo apt install libopus0 \
libportaudio2 libegl1 libgl1 libdbus-1-3 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1"; exit 1; }
done

# 2. build tools in a private virtual environment
VENV=build/venv-linux
"$PYTHON" -m venv "$VENV"
# shellcheck disable=SC1091
. "$VENV/bin/activate"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r packaging/requirements.txt

# 3. the program
rm -f "dist/$NAME"
pyinstaller --noconfirm --clean --distpath dist --workpath build/work-linux packaging/ft991a-companion.spec

# 4. check that everything really went into it, and that it is the version this build says it is
#    (on a display of its own if xvfb is installed, or else without one)
if command -v xvfb-run >/dev/null; then SCREEN=(xvfb-run -a env QT_QPA_PLATFORM=xcb); else SCREEN=(env QT_QPA_PLATFORM=offscreen); fi
"${SCREEN[@]}" "$PWD/dist/$NAME" --selftest build/selftest-linux.txt || { echo "!! THE SELF-TEST FAILED: something is missing (see above)."; exit 1; }
BUILT="$("dist/$NAME" --version | awk '{print $NF}')"
[ "$BUILT" = "$PANEL_VERSION" ] || { echo "!! VERSION MISMATCH: meant to be $PANEL_VERSION, but the program says '$BUILT'."; exit 1; }

# 5. the archive
STAGE="build/ft-991a-$PANEL_VERSION"
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp "dist/$NAME" LICENSE NOTICE.md THIRD-PARTY-LICENSES.txt packaging/icons/ft991a_128.png "$STAGE/"
TAR="dist/ft-991a-linux-$(uname -m)-$PANEL_VERSION.tar.gz"
rm -f dist/ft-991a-linux-*.tar.gz
tar -czf "$TAR" -C build "$(basename "$STAGE")"
echo "== built $TAR ($(du -h "$TAR" | cut -f1))"
