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

# Build "FT-991A Panel.app" and a .dmg for the Mac you are running this on.
#   Apple Silicon Mac  ->  dist/ft-991a-apple-silicon-<version>.dmg
#   Intel Mac          ->  dist/ft-991a-intel-<version>.dmg
# A build only runs on the kind of Mac it was made on, so GitHub builds both (see
# .github/workflows/build.yml). You can also run this by hand on your own Mac.
#
# You need: Python 3.12 from python.org (it includes Tk), and Apple's command line tools (a C compiler and
# make: "xcode-select --install"), which build the Opus library. Homebrew and MacPorts are NOT needed.
set -euo pipefail
cd "$(dirname "$0")/.."

case "$(uname -m)" in
    arm64)  LABEL=apple-silicon ;;
    x86_64) LABEL=intel ;;
    *) echo "Unknown processor: $(uname -m)"; exit 1 ;;
esac
PYTHON="${PYTHON:-python3}"
# the version number lives in ft991a-panel.py (set PANEL_VERSION to override it)
export PANEL_VERSION="${PANEL_VERSION:-$("$PYTHON" packaging/version.py)}"
APP_NAME="FT-991A Panel"

echo "== $LABEL build, version $PANEL_VERSION, $($PYTHON --version)"
"$PYTHON" -c "import tkinter" 2>/dev/null || {
    echo "This Python has no tkinter. Install Python 3.12 from https://www.python.org/downloads/ and retry."
    exit 1; }

# 1. the Opus library, which goes inside the app. It is built here from Xiph's own release, checked against its
#    published SHA-256, rather than taken from Homebrew: Homebrew no longer supports Intel Macs (it would compile
#    Opus itself there anyway, for the build machine's own macOS only), and a library built for the build machine's
#    macOS can refuse to load on an older one. Here it is built for OPUS_MIN_MACOS and later. A finished build is
#    reused, so it is only compiled once per machine (delete build/opus-* to build it again).
OPUS_VERSION=1.6.1
OPUS_SHA256=6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1
OPUS_URL="https://downloads.xiph.org/releases/opus/opus-$OPUS_VERSION.tar.gz"
OPUS_MIN_MACOS="${OPUS_MIN_MACOS:-11.0}"
OPUS_DIR="$PWD/build/opus-$OPUS_VERSION-$LABEL"
LIBOPUS="$OPUS_DIR/install/lib/libopus.0.dylib"
if [ ! -f "$LIBOPUS" ]; then
    command -v cc >/dev/null 2>&1 && command -v make >/dev/null 2>&1 || {
        echo "A C compiler and make are needed to build the Opus library: run  xcode-select --install"; exit 1; }
    echo "== building the Opus library $OPUS_VERSION (for macOS $OPUS_MIN_MACOS and later)"
    rm -rf "$OPUS_DIR" && mkdir -p "$OPUS_DIR"
    curl -fsSL --retry 4 --retry-delay 5 -o "$OPUS_DIR/opus.tar.gz" "$OPUS_URL" || {
        echo "Could not download $OPUS_URL"; exit 1; }
    GOT="$(shasum -a 256 "$OPUS_DIR/opus.tar.gz" | awk '{print $1}')"
    [ "$GOT" = "$OPUS_SHA256" ] || {
        echo "!! The Opus download is not the published release (SHA-256 $GOT, expected $OPUS_SHA256)"; exit 1; }
    tar -xzf "$OPUS_DIR/opus.tar.gz" -C "$OPUS_DIR"
    (
        cd "$OPUS_DIR/opus-$OPUS_VERSION"
        export MACOSX_DEPLOYMENT_TARGET="$OPUS_MIN_MACOS"
        export CFLAGS="-O2 -mmacosx-version-min=$OPUS_MIN_MACOS"
        ./configure --quiet --prefix="$OPUS_DIR/install" --enable-shared --disable-static \
            --disable-doc --disable-extra-programs
        make -j"$(sysctl -n hw.ncpu 2>/dev/null || echo 2)" >/dev/null
        make install >/dev/null
    ) || { echo "The Opus library did not build"; exit 1; }
    [ -f "$LIBOPUS" ] || { echo "Cannot find $LIBOPUS after building Opus"; ls -l "$OPUS_DIR/install/lib" || true; exit 1; }
fi
export LIBOPUS
MINOS="$(otool -l "$LIBOPUS" | awk '/LC_BUILD_VERSION/{f=1} f && /minos/{print $2; exit}')"
echo "== Opus library $OPUS_VERSION: $LIBOPUS ($(lipo -archs "$LIBOPUS"), for macOS ${MINOS:-?} and later)"

# 2. build tools in a private virtual environment
VENV="build/venv-$LABEL"
"$PYTHON" -m venv "$VENV"
# shellcheck disable=SC1091
. "$VENV/bin/activate"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet pyinstaller sounddevice opuslib numpy python-rtmidi

# 3. the app
rm -rf "dist/$LABEL" "build/work-$LABEL"
pyinstaller --noconfirm --clean --distpath "dist/$LABEL" --workpath "build/work-$LABEL" packaging/ft991a-panel.spec
APP="dist/$LABEL/$APP_NAME.app"
[ -d "$APP" ] || { echo "The app was not built"; exit 1; }

echo "== libraries inside the app:"
find "$APP" \( -name "libopus*" -o -name "libportaudio*" \) -exec ls -l {} \; || true

# 4. sign it "ad hoc". Apple Silicon will not run unsigned code at all, and this is the most
#    that is possible without a paid Apple Developer account.
codesign --force --deep --sign - "$APP"
codesign --verify --deep "$APP" && echo "== signature ok (ad hoc)"

# 5. check that everything really went into the app: Tk, PortAudio and Opus
mkdir -p build
SELFTEST="build/selftest-$LABEL.txt"
if ! "$APP/Contents/MacOS/$APP_NAME" --selftest "$SELFTEST"; then
    echo "!! THE SELF-TEST FAILED: something is missing from the app (see above)."; exit 1
fi

# 5b. the app must be the version this build says it is. What the program reports and the version
#     in its Info.plist must both equal PANEL_VERSION, which is what the files are named after.
BUILT="$("$APP/Contents/MacOS/$APP_NAME" --version | awk '{print $NF}')"
PLIST="$(python -c 'import plistlib, sys; print(plistlib.load(open(sys.argv[1], "rb")).get("CFBundleShortVersionString", ""))' "$APP/Contents/Info.plist")"
if [ "$BUILT" != "$PANEL_VERSION" ] || [ "$PLIST" != "$PANEL_VERSION" ]; then
    echo "!! VERSION MISMATCH: this build is meant to be $PANEL_VERSION, but the program says '$BUILT' and Info.plist says '$PLIST'."
    exit 1
fi
echo "== version $PANEL_VERSION confirmed (the program and Info.plist agree)"

# 6. the disk image: the app, and a shortcut to Applications to drag it onto
STAGE="build/dmg-$LABEL"
rm -rf "$STAGE" && mkdir -p "$STAGE" "dist"
cp -R "$APP" "$STAGE/"
cp LICENSE NOTICE.md THIRD-PARTY-LICENSES.txt "$STAGE/"      # the licence goes with the app
ln -s /Applications "$STAGE/Applications"
DMG="dist/ft-991a-$LABEL-$PANEL_VERSION.dmg"
rm -f dist/ft-991a-"$LABEL"*.dmg
for attempt in 1 2 3; do
    if hdiutil create -volname "FT-991A Panel" -srcfolder "$STAGE" -ov -format UDZO "$DMG"; then
        break
    fi
    echo "hdiutil failed (attempt $attempt of 3)"
    [ "$attempt" = 3 ] && { echo "Could not make the disk image"; exit 1; }
    sleep 10
done
echo "== built $DMG ($(du -h "$DMG" | cut -f1))"
