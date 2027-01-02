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

"""The FT-991A Companion's audio engine: the client side of audio-bridge.py, the local audio paths, the noise
reduction and the receive filter. No user interface here: the panels import it."""
import argparse
import array
import collections
import ctypes
import errno
import math
import os
import queue
import socket
import struct
import sys
import tempfile
import threading
import time

try:
    import sounddevice as sd
    AUDIO_OK, AUDIO_ERR = True, None
except Exception as _exc:             # sounddevice is not installed, or PortAudio is missing
    sd, AUDIO_OK, AUDIO_ERR = None, False, _exc

def _app_dirs():
    """Folders where a library kept with the program may be: beside the packaged program, inside
    the packaged app, and beside this file. The first one has priority, so a newer opus.dll that
    you drop next to the program wins over the copy built into it."""
    dirs = []
    if getattr(sys, "frozen", False):                  # packaged with PyInstaller
        exe_dir = os.path.dirname(sys.executable)
        dirs += [exe_dir, getattr(sys, "_MEIPASS", None),
                 os.path.join(exe_dir, os.pardir, "Frameworks"),
                 os.path.join(exe_dir, os.pardir, "Resources")]
    dirs.append(os.path.dirname(os.path.abspath(__file__)))
    out = []
    for d in dirs:
        if d and os.path.isdir(d) and os.path.abspath(d) not in out:
            out.append(os.path.abspath(d))
    return out


def _find_bundled_opus(dirs=None, platform=None):
    """Path of an Opus library that was shipped with the program, or None."""
    names = {"win32": ("opus.dll", "libopus-0.dll"),
             "darwin": ("libopus.0.dylib", "libopus.dylib")}.get(platform or sys.platform,
                                                                ("libopus.so.0",))
    for d in (_app_dirs() if dirs is None else dirs):
        for name in names:
            path = os.path.join(d, name)
            if os.path.isfile(path):
                return path
    return None


_bundled_opus = _find_bundled_opus()
if sys.platform == "win32":
    # opuslib finds the DLL by searching PATH, which does not include the program's own
    # folder, so add the folders from _app_dirs() (the first one ends up first on PATH).
    for _d in reversed(_app_dirs()):
        os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(_d)
            except OSError:
                pass
elif _bundled_opus:
    # macOS app: opuslib asks ctypes.util.find_library("opus"), which knows nothing about the
    # app's own folders, so answer that one question with the library that came with the app.
    import ctypes.util
    _real_find_library = ctypes.util.find_library

    def _find_library(name, _real=_real_find_library, _path=_bundled_opus):
        return _path if name == "opus" else _real(name)

    ctypes.util.find_library = _find_library

try:
    import opuslib
    import opuslib.api.ctl as opus_ctl
    import opuslib.api.encoder as opus_enc
    from opuslib import constants as opus_const
    HAVE_OPUS, OPUS_ERR = True, None
except Exception as exc:  # ImportError, or "Could not find Opus library"
    HAVE_OPUS, OPUS_ERR = False, exc

if HAVE_OPUS:
    try:
        # opus_encoder_ctl() is a C *variadic* function. On Apple Silicon (and some
        # other ARM64 platforms) variadic arguments use a different calling
        # convention, so ctypes must be told the fixed arguments or every ctl call
        # fails with "invalid argument". opuslib does not do this itself.
        opus_enc.libopus_ctl.argtypes = [opus_enc.EncoderPointer, ctypes.c_int]
    except Exception:
        pass

ENGINE_VERSION = "2026-10-24a listen-only (rx_only) option; waits for missing audio devices; strict-clock pacing, Opus options"

# Let waiting threads (notably the packet-sending clock) get the interpreter lock quickly.
# The default 5 ms can delay a send tick enough to cause back-to-back packets, which some
# tunnels drop.
sys.setswitchinterval(0.0005)

MAGIC = 0xFD
T_PCM, T_HELLO, T_OPUS = 0, 1, 2
HDR = struct.Struct("!BBI")  # magic, type, sequence
PEER_TIMEOUT = 5.0  # no packets for this long = link considered down
OPUS_RATES = (8000, 12000, 16000, 24000, 48000)
OPUS_FRAME_MS = (5, 10, 20, 40, 60)

OPUS_BW = {"nb": "NARROWBAND", "wb": "WIDEBAND", "swb": "SUPERWIDEBAND",
           "fb": "FULLBAND"}
OPUS_SIGNALS = ("music", "voice", "auto")

LATENCY_CHOICES = ("Low", "Medium", "High")      # the sound device's own buffer: High is what PortAudio does by default


def pick_latency(choice, dev, kind):
    """The latency to ask PortAudio for, or None to leave its default (High). kind is "input" or "output".
    Medium is half way between the device's low and high values."""
    if choice not in ("Low", "Medium"):
        return None
    try:
        info = sd.query_devices(dev, kind) if dev is not None else sd.query_devices(kind=kind)
        low, high = float(info[f"default_low_{kind}_latency"]), float(info[f"default_high_{kind}_latency"])
    except Exception:
        return "low" if choice == "Low" else None
    return "low" if choice == "Low" else (low + high) / 2


DEFAULTS = dict(port=5800, bind="0.0.0.0", rate=48000, frame_ms=10, jitter_ms=80, latency="High",
                codec="pcm", bitrate=64000, opus_bw="nb", opus_signal="music", complexity=5, cbr=False, fec=False,
                loss=5, dump_play=None, dump_capture=None, out_channels=2,
                in_gain_db=0.0, out_gain_db=0.0, pace=True, rx_only=False)


def make_args(**kw):
    """Build an argparse-style settings object (used by the GUI)."""
    d = dict(DEFAULTS, host=None, in_dev=None, out_dev=None)
    d.update(kw)
    return argparse.Namespace(**d)


def check_args(a):
    """Return an error message string if the settings are unusable, else None."""
    if a.rate <= 0 or a.frame_ms <= 0 or (a.rate * a.frame_ms) % 1000:
        return "Sample rate x frame size must give a whole number of samples."
    if a.codec == "opus":
        if not HAVE_OPUS:
            return (f"Opus is unavailable: {OPUS_ERR}\n\nInstall with: pip install "
                    "opuslib (and the native libopus / opus.dll).")
        if a.rate not in OPUS_RATES:
            return f"Opus sample rate must be one of {OPUS_RATES}."
        if a.frame_ms not in OPUS_FRAME_MS:
            return f"Opus frame size must be one of {OPUS_FRAME_MS} ms."
        if not 6000 <= a.bitrate <= 510000:
            return "Opus bitrate must be between 6 and 510 kbps."
        if getattr(a, "opus_bw", "nb") not in OPUS_BW:
            return f"Opus bandwidth must be one of {tuple(OPUS_BW)}."
        if getattr(a, "opus_signal", "music") not in OPUS_SIGNALS:
            return f"Opus signal type must be one of {OPUS_SIGNALS}."
    elif a.rate * a.frame_ms // 1000 * 2 > 1400:
        return ("A PCM frame this large will not fit in one UDP packet. "
                "Lower the sample rate or frame size, or use Opus.")
    return None


def parse_dev(s):
    if s is None:
        return None
    if isinstance(s, int):
        return s
    return int(s) if s.isdigit() else s


def _peak(buf):
    """Peak absolute sample value (0..32768) of an int16 buffer."""
    a = array.array("h")
    a.frombytes(buf)
    return max(max(a), -min(a)) if len(a) else 0


def _apply_gain(buf, gain):
    """Scale an int16 buffer by a linear gain, clipping at full scale."""
    a = array.array("h")
    a.frombytes(buf)
    return array.array("h", [-32768 if v < -32768 else 32767 if v > 32767 else v
                             for v in (int(x * gain) for x in a)]).tobytes()


def _mix(a, b):
    """Add two equal-length int16 buffers sample by sample, clipping at full scale."""
    x, y = array.array("h"), array.array("h")
    x.frombytes(a)
    y.frombytes(b)
    return array.array("h", [-32768 if v < -32768 else 32767 if v > 32767 else v
                             for v in (p + q for p, q in zip(x, y))]).tobytes()


def _dup_stereo(mono):
    """Duplicate a mono int16 buffer into interleaved L=R stereo."""
    a = array.array("h")
    a.frombytes(mono)
    st = array.array("h", bytes(len(mono) * 2))
    st[0::2] = a
    st[1::2] = a
    return st.tobytes()


class _CaptureStderr:
    """Collects what C libraries (PortAudio) print on the stderr file descriptor while active, so
    a warning can be reported together with the device that caused it."""

    def __enter__(self):
        self.lines, self.ok = [], False
        try:
            sys.stderr.flush()
            self.tmp = tempfile.TemporaryFile(mode="w+b")
            self.saved = os.dup(2)
            os.dup2(self.tmp.fileno(), 2)
            self.ok = True
        except Exception:
            pass
        return self

    def __exit__(self, *exc):
        if self.ok:
            try:
                os.dup2(self.saved, 2)
                os.close(self.saved)
                self.tmp.seek(0)
                text = self.tmp.read().decode("utf-8", "replace")
                self.tmp.close()
                self.lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            except Exception:
                pass
        return False


def _dev_name(dev):
    try:
        info = sd.query_devices(dev)
        if isinstance(info, (list, tuple)):          # a whole list came back: pick the device
            info = info[dev]
        return info["name"]
    except Exception:
        return str(dev)


def _logged_open(log, what, dev, fn, *args, **kw):
    """Run fn (opening or starting an audio stream) and report anything PortAudio prints while it
    runs, naming the device. Errors still raise as before."""
    cap = _CaptureStderr()
    cap.__enter__()
    try:
        result = fn(*args, **kw)
    except Exception:
        cap.__exit__(None, None, None)
        for line in cap.lines:
            log(f"PortAudio reported, {what} ({_dev_name(dev)}): {line}")
        raise
    cap.__exit__(None, None, None)
    for line in cap.lines:
        log(f"PortAudio reported, {what} ({_dev_name(dev)}): {line}  (the stream still opened, "
            "so this is only a warning)")
    return result


class WavDump:
    """Background writer that records mono int16 audio to a WAV file (debugging)."""

    def __init__(self, path, rate):
        import wave
        self.w = wave.open(path, "wb")
        self.w.setnchannels(1)
        self.w.setsampwidth(2)
        self.w.setframerate(rate)
        self.q = queue.SimpleQueue()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def put(self, data):
        self.q.put(data)

    def _run(self):
        while True:
            b = self.q.get()
            if b is None:
                break
            self.w.writeframes(b)

    def close(self):
        self.q.put(None)
        self.t.join(timeout=2)
        self.w.close()


class JitterBuffer:
    """Small FIFO of fixed-size PCM frames with prefill and bounded latency."""

    def __init__(self, prefill, maxframes):
        self.q = collections.deque()
        self.lock = threading.Lock()
        self.prefill = max(1, prefill)
        self.maxframes = maxframes
        self.primed = False
        self.underruns = 0
        self.overflows = 0

    def push(self, frame):
        with self.lock:
            self.q.append(frame)
            while len(self.q) > self.maxframes:
                self.q.popleft()
                self.overflows += 1

    def pop(self):
        with self.lock:
            if not self.primed:
                if len(self.q) >= self.prefill:
                    self.primed = True
                else:
                    return None
            if not self.q:
                self.primed = False
                self.underruns += 1
                return None
            return self.q.popleft()

    def level(self):
        with self.lock:
            return len(self.q)

    def resize(self, prefill, maxframes):
        """Change the depth while audio plays, and make it count at once. A queue that stands at the old depth
        would otherwise keep it until the next dropout. Deeper: pause until it has refilled to the new depth (one
        short gap, then the new margin is real). Shallower: shed the extra frames now (one small glitch)."""
        with self.lock:
            old = self.prefill
            self.prefill = max(1, prefill)
            self.maxframes = max(maxframes, self.prefill + 1)
            if self.prefill > old:
                self.primed = False
            elif self.prefill < old:                     # (the same depth changes nothing)
                while len(self.q) > self.prefill:
                    self.q.popleft()
                    self.overflows += 1
            while len(self.q) > self.maxframes:
                self.q.popleft()
                self.overflows += 1


class Node:
    """One end of the bridge. start() runs it in background threads; stop() ends it."""

    def __init__(self, args, is_server, log=print):
        self.is_server = is_server
        self.args = args
        self.log = log
        self.rate = args.rate
        self.bs = self.rate * args.frame_ms // 1000  # samples per frame
        self.fb = self.bs * 2  # bytes per PCM frame (int16 mono)
        self.silence = bytes(self.fb)
        # Playback is opened stereo by default with the mono audio copied to both
        # channels. A mono stream is NOT upmixed by PipeWire/PulseAudio when the
        # device is named explicitly, so it would reach the left channel only.
        # Digital gain (linear), adjustable while running via set_gain_db().
        self.in_gain = 10 ** (getattr(args, "in_gain_db", 0.0) / 20)
        self.out_gain = 10 ** (getattr(args, "out_gain_db", 0.0) / 20)
        # Packet pacing: audio callbacks deliver frames unevenly (sometimes two back to
        # back), and unevenly spaced packets were dropped by the path out of a Mac
        # (20% loss for pairs, ~3% for loosely paced). Sending on a strict clock, one
        # packet per frame interval, gave 0% loss in testing.
        self.pace = bool(getattr(args, "pace", True))
        self.out_ch = int(getattr(args, "out_channels", 2) or 2)
        self.silence_out = bytes(self.fb * self.out_ch)
        self.in_dev = parse_dev(args.in_dev)
        self.out_dev = parse_dev(args.out_dev)
        self.codec = args.codec

        self.encoder = None
        self.decoder = None  # created lazily on first Opus packet
        if self.codec == "opus":
            self.encoder = self._make_encoder()

        prefill = max(1, args.jitter_ms // args.frame_ms)
        self.jb = JitterBuffer(prefill, prefill * 3 + 5)

        self.sock = None
        self.peer = None
        self.last_seen = 0.0
        self.stop_evt = threading.Event()
        self.threads = []
        self.in_stream = None
        self.out_stream = None
        self.dump_p = None  # WAV of what is PLAYED to the local output device
        self.dump_c = None  # WAV of what is CAPTURED from the local input device

        self.txq = queue.SimpleQueue()
        self.tx_seq = 0
        self.tx_bytes = 0
        self.expected = None
        self.late_run = 0
        self.late = 0      # packets that arrived out of order (after a later one)
        self.loss_events = 0   # number of separate gaps in the received sequence
        self.max_gap = 0       # longest gap seen, in packets
        self.gap_logs = 0
        self.tx_pkts = 0   # audio packets handed to the network successfully
        self._last_tx = 0.0
        self.tx_tight = 0      # sends less than half a frame after the previous one
        self.tx_slow = 0       # sends more than 1.5 frames after the previous one
        self._gap_max = 0.0    # longest send gap since stats() was last called
        self.tx_err = 0    # packets this end failed to send (local socket errors)
        self.last_tx_err = None
        self.rx_pkts = 0
        self.lost = 0
        self.bad = 0
        self.in_peak = 0   # peak-hold levels; a GUI may reset these to 0
        self.out_peak = 0
        self.tap = None    # panel addition: a function that also receives every played frame
        self.muted = False    # panel addition: the radio is not played. Taps, meters and self.mix go on
        self.mix = None       # panel addition (SPOT): a function that adds to what is played, and nowhere else
        self.raw_tap = None   # panel addition (TCI): gets every frame from the jitter buffer, or None for a missing one
        self.ext_tx = False   # panel addition (TCI): another source sends the transmit audio, so the microphone is ignored
        self.nr = None     # panel addition: noise reduction for the direct playback path
        self.rxf = None    # panel addition: the receive audio filter, for the direct playback path
        self.mix_mic = False                   # panel addition: the microphone drives the sending,
        self.cable_buf = bytearray()           # and what arrives on the capture device (a cable that
        self.cable_lock = threading.Lock()     # FreeDV writes to) is mixed in with it
        self.warned = set()
        self._snap_t = time.time()
        self._snap_bytes = 0

    # ---- opus helpers ----------------------------------------------------
    def _make_encoder(self):
        a = self.args
        enc = opuslib.Encoder(self.rate, 1, opuslib.APPLICATION_AUDIO)
        st = enc.encoder_state

        def ctl(name, req, val):
            try:
                opus_enc.encoder_ctl(st, req, val)
            except Exception as exc:
                raise RuntimeError(f"Could not set Opus {name} to {val}: {exc}. "
                                   "(Try --codec pcm / the PCM option as a "
                                   "workaround.)") from exc

        ctl("bitrate", opus_ctl.set_bitrate, a.bitrate)
        # FreeDV's modem signal lives below ~4 kHz and needs its waveform preserved, so by
        # default tell Opus to spend all its bits below 4 kHz and favour accuracy ("music").
        bw = getattr(a, "opus_bw", "nb")
        ctl("max bandwidth", opus_ctl.set_max_bandwidth,
            getattr(opus_const, "BANDWIDTH_" + OPUS_BW[bw]))
        sig = getattr(a, "opus_signal", "music")
        if sig == "music":
            ctl("signal type", opus_ctl.set_signal, opus_const.SIGNAL_MUSIC)
        elif sig == "voice":
            ctl("signal type", opus_ctl.set_signal, opus_const.SIGNAL_VOICE)
        ctl("complexity", opus_ctl.set_complexity, a.complexity)
        ctl("VBR", opus_ctl.set_vbr, 0 if a.cbr else 1)
        ctl("FEC", opus_ctl.set_inband_fec, 1 if a.fec else 0)
        ctl("packet-loss hint", opus_ctl.set_packet_loss_perc, a.loss if a.fec else 0)
        try:  # read back, to confirm the settings really reached libopus
            got = opus_enc.encoder_ctl(st, opus_ctl.get_bitrate)
            self.log(f"Opus encoder ready: {got} bit/s, bandwidth "
                     f"{getattr(a, 'opus_bw', 'nb')}, signal {getattr(a, 'opus_signal', 'music')}")
        except Exception:
            pass
        return enc

    def _decode_opus(self, payload, fec=False):
        """Decode one packet (or its FEC copy of the previous frame)."""
        try:
            pcm = self.decoder.decode(payload, self.bs, decode_fec=fec)
        except Exception:
            self.bad += 1
            return None
        if len(pcm) != self.fb:
            self.bad += 1
            self._warn_once("size", "WARNING: decoded Opus frame size mismatch - "
                            "check sample rate/frame size match on both ends")
            return None
        return pcm

    def _plc_opus(self):
        """Packet-loss concealment: ask the decoder to extrapolate one frame."""
        try:
            pcm = self.decoder.decode(b"", self.bs)
            if len(pcm) == self.fb:
                return pcm
        except Exception:
            pass
        return self.silence

    def set_gain_db(self, which, db):
        """which: 'in' = capture gain, 'out' = playback gain."""
        g = 10 ** (db / 20)
        if which == "in":
            self.in_gain = g
        else:
            self.out_gain = g

    def _warn_once(self, key, msg):
        if key not in self.warned:
            self.warned.add(key)
            self.log(msg)

    # ---- audio callbacks -------------------------------------------------
    def in_cb(self, indata, frames, t, status):
        if self.ext_tx:
            return
        data = bytes(indata)
        if self.mix_mic:                         # keep it for send_mic(); do not send it alone
            with self.cable_lock:
                self.cable_buf += data
                if len(self.cable_buf) > 12 * len(data):
                    del self.cable_buf[:len(self.cable_buf) - 3 * len(data)]
            return
        if self.in_gain != 1.0:
            data = _apply_gain(data, self.in_gain)
        d = self.dump_c
        if d is not None:
            d.put(data)
        p = _peak(data)
        if p > self.in_peak:
            self.in_peak = p
        self.txq.put(data)

    def send_mic(self, mic):
        """Panel addition: queue one microphone frame for sending, mixed with the frame that
        arrived on the capture device (silence unless a program writes to that cable). The
        microphone's own clock drives the sending, so it never depends on the cable stream."""
        if self.ext_tx:
            return
        data = mic
        with self.cable_lock:
            cb = self.cable_buf
            if len(cb) >= len(mic):
                cable = bytes(cb[:len(mic)])
                del cb[:len(mic)]
                data = _mix(mic, cable)
        if self.in_gain != 1.0:
            data = _apply_gain(data, self.in_gain)
        p = _peak(data)
        if p > self.in_peak:
            self.in_peak = p
        self.txq.put(data)

    def tci_flush(self):
        """Panel addition (TCI): empty the transmit queue, so that frames from another source start clean."""
        try:
            while True:
                self.txq.get_nowait()
        except queue.Empty:
            pass

    def out_cb(self, outdata, frames, t, status):
        f = self.jb.pop()
        raw = self.raw_tap
        if raw is not None:
            try:
                raw(f)
            except Exception:
                pass
        mix = self.mix
        if f is None:
            if mix is None:
                outdata[:] = self.silence_out
            else:
                f2 = mix(self.silence)
                outdata[:] = _dup_stereo(f2) if self.out_ch == 2 else f2
        else:
            if self.nr is not None:                # before the volume, or moving it would spoil the noise profile
                f = self.nr.process(f)
            if self.rxf is not None:
                f = self.rxf.process(f)
            if self.out_gain != 1.0:
                f = _apply_gain(f, self.out_gain)
            f2 = self.silence if self.muted else f
            if mix is not None:
                f2 = mix(f2)
            outdata[:] = _dup_stereo(f2) if self.out_ch == 2 else f2
            p = _peak(f)
            if p > self.out_peak:
                self.out_peak = p
            tap = self.tap
            if tap is not None:
                tap(f)
        d = self.dump_p
        if d is not None:
            d.put(self.silence if f is None else f)

    # ---- network threads -------------------------------------------------
    def peer_active(self):
        if self.peer is None:
            return False
        if self.is_server:
            return (time.time() - self.last_seen) < PEER_TIMEOUT
        return True

    def send_loop(self):
        interval = self.args.frame_ms / 1000
        next_t = time.monotonic()
        while not self.stop_evt.is_set():
            if self.pace:
                # strict clock: one packet per tick; tick slightly faster if frames pile up
                d = next_t - time.monotonic()
                if d > 0:
                    time.sleep(d)
                try:
                    data = self.txq.get_nowait()
                except queue.Empty:
                    data = b""  # nothing ready this tick
                # TCI keeps about a dozen frames waiting on purpose (ft991tci.LEAD_S). That is no
                # pile-up: hurrying then overflows the server's buffer, which drops 10% of the signal.
                piled = max(3, 200 // self.args.frame_ms) if self.ext_tx else 3
                next_t += interval if self.txq.qsize() < piled else interval * 0.9
                now = time.monotonic()
                if next_t < now - 0.05:  # fell behind (e.g. system stall): restart the clock
                    next_t = now
                if not data:
                    continue
            else:
                data = self.txq.get()
            if data is None or self.stop_evt.is_set():
                break
            if not self.peer_active():
                continue
            if self.encoder is not None:
                typ, payload = T_OPUS, self.encoder.encode(data, self.bs)
            else:
                typ, payload = T_PCM, data
            pkt = HDR.pack(MAGIC, typ, self.tx_seq) + payload
            self.tx_seq = (self.tx_seq + 1) & 0xFFFFFFFF
            self.tx_bytes += len(pkt)
            sent = False
            for _ in range(3):  # retry briefly if the OS send queue is full
                try:
                    self.sock.sendto(pkt, self.peer)
                    sent = True
                    self.tx_pkts += 1
                    now = time.monotonic()
                    if self._last_tx:
                        g = (now - self._last_tx) * 1000
                        if g < 0.5 * self.args.frame_ms:
                            self.tx_tight += 1
                        elif g > 1.5 * self.args.frame_ms:
                            self.tx_slow += 1
                        if g > self._gap_max:
                            self._gap_max = g
                    self._last_tx = now
                    break
                except OSError as exc:
                    self.last_tx_err = exc
                    if self.stop_evt.is_set():
                        break
                    if exc.errno in (errno.ENOBUFS, errno.EAGAIN, errno.EWOULDBLOCK):
                        time.sleep(0.002)
                        continue
                    break
            if not sent and not self.stop_evt.is_set():
                self.tx_err += 1
                self._warn_once("txerr", f"Send error: {self.last_tx_err!r} "
                                         "(further errors are counted in the status line)")

    def hello_loop(self):
        while True:
            try:
                self.sock.sendto(HDR.pack(MAGIC, T_HELLO, 0), self.peer)
            except OSError:
                pass
            if self.stop_evt.wait(1.0):
                break

    def recv_loop(self):
        while not self.stop_evt.is_set():
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                continue  # e.g. Windows ICMP "connection reset"; ignore
            if len(data) < HDR.size:
                continue
            magic, typ, seq = HDR.unpack_from(data)
            if magic != MAGIC:
                continue
            if self.is_server:
                if addr != self.peer:
                    self.log(f"Client connected from {addr[0]}:{addr[1]}")
                    self.expected = None
                    self.decoder = None  # fresh decoder state for new client
                self.peer = addr
            elif addr != self.peer:
                continue
            self.last_seen = time.time()

            if typ in (T_PCM, T_OPUS):
                self.handle_audio(typ, seq, data[HDR.size:])

    def handle_audio(self, typ, seq, payload):
        if typ == T_PCM:
            if len(payload) != self.fb:
                self.bad += 1
                self._warn_once("size", "WARNING: packet size mismatch - check "
                                "sample rate/frame size match on both ends")
                return
        else:
            if not HAVE_OPUS:
                self._warn_once("noopus", f"Peer is sending Opus but it is unavailable "
                                          f"here: {OPUS_ERR}")
                return
            if self.decoder is None:
                self.decoder = opuslib.Decoder(self.rate, 1)

        self.rx_pkts += 1
        frames = []
        if self.expected is not None:
            diff = (seq - self.expected) & 0xFFFFFFFF
            if diff == 0:
                self.late_run = 0
            elif diff < 50:  # small gap: conceal to keep timing
                self.late_run = 0
                self.lost += diff
                self.loss_events += 1
                if diff > self.max_gap:
                    self.max_gap = diff
                if diff >= 10 and self.gap_logs < 20:
                    self.gap_logs += 1
                    self.log(f"Gap of {diff} packets ({diff * self.args.frame_ms} ms)")
                if typ == T_OPUS:
                    for _ in range(diff - 1):
                        frames.append(self._plc_opus())
                    # recover the frame just before this one from in-band FEC
                    # (falls back to PLC if the stream carries no FEC)
                    frames.append(self._decode_opus(payload, fec=True) or self.silence)
                else:
                    frames.extend([self.silence] * diff)
            elif diff > 0x80000000:  # late / duplicate
                self.late += 1
                self.late_run += 1
                if self.late_run < 30:
                    return
                # Many "late" packets in a row means the sender restarted and its
                # sequence numbers began again: resynchronise instead of discarding.
                self.log("Sender restarted - resynchronising audio")
                self.late_run = 0
                if typ == T_OPUS:
                    self.decoder = opuslib.Decoder(self.rate, 1)
            else:  # large jump forward: just resync
                self.late_run = 0
        self.expected = (seq + 1) & 0xFFFFFFFF

        if typ == T_OPUS:
            pcm = self._decode_opus(payload)
            if pcm is None:
                pcm = self.silence
        else:
            pcm = payload
        frames.append(pcm)
        for f in frames:
            self.jb.push(f)

    # ---- lifecycle -------------------------------------------------------
    def start(self):
        """Open the socket and audio devices and start the worker threads.
        Raises on failure (after cleaning up)."""
        a = self.args
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if self.is_server:
                self.sock.bind((a.bind, a.port))
                self.log(f"Listening on UDP {a.bind}:{a.port}")
            else:
                ip = socket.gethostbyname(a.host)
                self.peer = (ip, a.port)
                self.log(f"Sending to {ip}:{a.port}")
            self.sock.settimeout(0.5)

            if a.dump_play:
                self.dump_p = WavDump(a.dump_play, self.rate)
                self.log(f"Recording audio played to the output device: {a.dump_play}")
            if a.dump_capture:
                self.dump_c = WavDump(a.dump_capture, self.rate)
                self.log(f"Recording audio captured from the input device: {a.dump_capture}")

            kw = dict(samplerate=self.rate, channels=1, dtype="int16",
                      blocksize=self.bs)
            choice = getattr(a, "latency", "High")
            if getattr(a, "rx_only", False):          # listen only: no microphone is opened and
                self.log("Listen-only: not opening an input device, sending no audio")
            else:                                    # nothing but keepalives goes to the other end
                ikw = dict(kw)
                lat = pick_latency(choice, self.in_dev, "input")
                if lat is not None:
                    ikw["latency"] = lat
                self.in_stream = _logged_open(
                    self.log, "opening the capture stream", self.in_dev, sd.RawInputStream,
                    device=self.in_dev, callback=self.in_cb, **ikw)
            okw = dict(kw)
            lat = pick_latency(choice, self.out_dev, "output")
            if lat is not None:
                okw["latency"] = lat
            while True:
                okw["channels"] = self.out_ch
                try:
                    self.out_stream = _logged_open(
                        self.log, "opening the playback stream", self.out_dev,
                        sd.RawOutputStream, device=self.out_dev, callback=self.out_cb, **okw)
                    break
                except Exception:
                    if self.out_ch == 2:  # device may be mono-only: fall back
                        self.log("Stereo playback not supported by this device; "
                                 "using mono")
                        self.out_ch = 1
                        self.silence_out = bytes(self.fb)
                    else:
                        raise
            if self.in_stream is not None:
                _logged_open(self.log, "starting the capture stream", self.in_dev,
                             self.in_stream.start)
            _logged_open(self.log, "starting the playback stream", self.out_dev,
                         self.out_stream.start)
        except Exception:
            self.stop()
            raise

        targets = [self.recv_loop, self.send_loop]
        if not self.is_server:
            targets.append(self.hello_loop)
        for fn in targets:
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self.threads.append(t)
        desc = f"Opus {self.args.bitrate // 1000} kbps" if self.codec == "opus" else "PCM"
        self.log(f"Bridge version {ENGINE_VERSION}")
        self.log(f"Audio running: tx={desc}, {self.rate} Hz, {a.frame_ms} ms frames, "
                 f"playback {'stereo (L=R)' if self.out_ch == 2 else 'mono'}")

    def stop(self):
        self.stop_evt.set()
        for s in (self.in_stream, self.out_stream):
            if s is not None:
                try:
                    s.stop()
                    s.close()
                except Exception:
                    pass
        self.in_stream = self.out_stream = None
        self.txq.put(None)
        for t in self.threads:
            t.join(timeout=2)
        self.threads = []
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        for attr in ("dump_p", "dump_c"):
            d = getattr(self, attr)
            setattr(self, attr, None)
            if d is not None:
                d.close()

    def set_jitter_ms(self, ms):
        """Change the receive buffer while running (the other direction's buffer is the other end's)."""
        ms = max(self.args.frame_ms, int(ms))
        prefill = max(1, ms // self.args.frame_ms)
        self.args.jitter_ms = ms
        self.jb.resize(prefill, prefill * 3 + 5)

    def device_latency_ms(self):
        """What PortAudio reports for the playback device's own buffer, in ms, or None."""
        try:
            return round(float(self.out_stream.latency) * 1000)
        except Exception:
            return None

    def stats(self):
        """Snapshot of link statistics. tx_kbps is averaged since the last call."""
        now = time.time()
        dt = max(now - self._snap_t, 1e-6)
        kbps = (self.tx_bytes - self._snap_bytes) * 8 / 1000 / dt
        self._snap_t, self._snap_bytes = now, self.tx_bytes
        linked = self.last_seen > 0 and (now - self.last_seen) < PEER_TIMEOUT
        gap_max, self._gap_max = self._gap_max, 0.0
        return dict(tx_tight=self.tx_tight, tx_slow=self.tx_slow, tx_gap_max=gap_max,
                    linked=linked, peer=self.peer if self.last_seen else None,
                    tx_kbps=kbps, rx=self.rx_pkts, lost=self.lost, bad=self.bad,
                    late=self.late, tx_err=self.tx_err, tx_pkts=self.tx_pkts,
                    loss_events=self.loss_events, max_gap=self.max_gap,
                    underruns=self.jb.underruns, dropped=self.jb.overflows,
                    buf=self.jb.level(), device_ms=self.device_latency_ms())

    # ---- command-line runner ---------------------------------------------
    def run(self):
        self.start()
        self.monitor()

    def monitor(self):
        """Print link statistics until Ctrl-C (the node must already be started)."""
        print("Ctrl-C to quit.")
        try:
            while True:
                time.sleep(5)
                s = self.stats()
                print(f"tx={s['tx_kbps']:.0f} kbps (payload+hdr)  rx={s['rx']} "
                      f"txpkts={s['tx_pkts']} lost={s['lost']} late={s['late']} "
                      f"txerr={s['tx_err']} events={s['loss_events']} longest={s['max_gap']} "
                      f"txgap(tight/slow/max)={s['tx_tight']}/{s['tx_slow']}/"
                      f"{s['tx_gap_max']:.0f}ms "
                      f"bad={s['bad']} underruns={s['underruns']} "
                      f"dropped={s['dropped']} buf={s['buf']}")
        except KeyboardInterrupt:
            print("\nStopping.")
        finally:
            self.stop()


VIRTUAL_CABLE_WORDS = ("blackhole", "soundflower", "loopback", "vb-audio", "vb-cable", "voicemeeter",
                       "virtual")


def is_virtual_cable(name):
    """Virtual audio cables (BlackHole, Soundflower ...) belong on the radio ends of the routing,
    never as your speakers or microphone."""
    low = name.lower()
    return any(word in low for word in VIRTUAL_CABLE_WORDS)


def pct_to_db(pct):
    """Slider percent to decibels: 100% is unity gain, 0% is silence."""
    return -120.0 if pct <= 0 else 20 * math.log10(pct / 100)


def level_pct(peak):
    """Map a 16-bit peak value to 0..1 over a -60..0 dBFS scale."""
    if peak <= 0:
        return 0.0
    db = 20 * math.log10(min(peak, 32768) / 32768)
    return max(0.0, min(1.0, (db + 60) / 60))


# ---- noise reduction: spectral subtraction, for the audio you listen to ------------------------
try:
    import numpy as np
    HAVE_NUMPY = True
except Exception:                      # the panel works without numpy; only noise reduction is off
    np = None
    HAVE_NUMPY = False

NR_LEVELS = list(range(1, 21))


class SpectralNR:
    """Spectral-subtraction noise reduction (Boll 1979, with Berouti's over-subtraction and
    spectral floor) for mono 16-bit audio, in real time.

    The audio is cut into 20 ms windows that overlap by half (a sine window, so the pieces add up
    to exactly the original when nothing is subtracted). For each window the noise power that the
    method has learned is subtracted from the signal's power, bin by bin:

        clean power = max(power - alpha * noise power, beta * power)

    alpha is the over-subtraction (larger where the signal is close to the noise, because that is
    where the noise estimate is least trustworthy) and beta is the spectral floor that stops bins
    being cut to nothing, which is what makes "musical noise". The power is smoothed over 3 bins
    and over time before it is compared, and the gain is smoothed too, for the same reason.

    Where the noise comes from:
      * after calibrate(), from a noise profile measured on a quiet frequency; it then only
        follows slow changes (for example the receiver's AGC), and only from frames that look like
        noise;
      * before that, from a tracker that follows the minimum quickly and creeps upward slowly.

    level (1 to 20) sets how much is taken out: alpha, the floor, and the smoothing. The
    "conditions" found at calibration (how steady the noise is) make it more cautious when the
    noise is not steady, because subtracting a noise estimate that keeps changing is what produces
    artefacts.

    The window pipeline always runs, with the same delay (about 20 ms) whether noise reduction is
    on or off, so switching it never makes a click. process() takes and returns bytes of the same
    length."""

    MIN_BIAS = 2.1             # taking a minimum under-estimates the mean; this corrects it

    def __init__(self, rate=48000, level=8):
        self.rate = int(rate)
        self.hop = max(16, int(round(self.rate * 0.010)))            # 10 ms
        self.n = 2 * self.hop                                         # 20 ms window, 50 % overlap
        self.bins = self.n // 2 + 1
        self.win = np.sin(np.pi * (np.arange(self.n) + 0.5) / self.n)
        self.enabled = False       # the on/off switch
        self.muted = False         # while calibrating, the speakers hear nothing
        self.hold = False          # while the radio transmits: the noise profile is not updated
        self._past = []            # the noise estimates of the last second, one each 100 ms
        self._held = None          # the one that is used while hold is on
        self._frames = 0
        self.capture = None        # while calibrating: a list that gets every window's power
        self.calibrated = False
        self.noise = None
        self._ps = self._sub = None          # the minimum-statistics tracker
        self._hist = []
        self._count = 0
        self.cond = 1.0            # 0.5 (unsteady noise) to 1.0 (steady noise)
        self.alpha_k = np.ones(self.bins)
        self.info = {}
        self.g_prev = np.ones(self.bins)
        self.p_prev = None
        self._in = np.zeros(0)
        self._out = np.zeros(self.n)           # primed with silence: a fixed delay, never short
        self._ola = np.zeros(self.hop)
        self.set_level(level)

    # ---- the level ---------------------------------------------------------------------------
    def set_level(self, level):
        self.level = int(max(1, min(20, level)))
        t = (self.level - 1) / 19.0
        caution = 0.6 + 0.4 * self.cond                       # 1.0 for steady noise, less otherwise
        self.alpha0 = 1.5 + 3.5 * t * caution                 # over-subtraction at low SNR
        self.depth_db = (9.0 + 21.0 * t) * caution            # the deepest cut, in dB (about)
        self.beta = 2.0 * 10 ** (-self.depth_db / 10.0)       # spectral floor, a fraction of the noise power
        self.p_smooth = min(0.9, 0.70 + 0.10 * t + 0.10 * (1.0 - self.cond))   # smoothing of power over time
        self.g_att = 0.30 + 0.20 * (1.0 - self.cond)          # gain may rise quickly ...
        self.g_rel = 0.60                                     # ... and falls more slowly

    # ---- the audio ---------------------------------------------------------------------------
    def process(self, data):
        x = np.frombuffer(data, dtype=np.int16).astype(np.float64)
        self._in = np.concatenate((self._in, x)) if len(self._in) else x
        made = []
        while len(self._in) >= self.n:
            made.append(self._frame(self._in[:self.n]))
            self._in = self._in[self.hop:]
        if made:
            self._out = np.concatenate([self._out] + made)
        k = len(x)
        y, self._out = self._out[:k], self._out[k:]
        if len(y) < k:                                        # cannot happen; never return short
            y = np.concatenate((y, np.zeros(k - len(y))))
        return np.clip(np.rint(y), -32768, 32767).astype(np.int16).tobytes()

    def _frame(self, frame):
        X = np.fft.rfft(frame * self.win)
        P = X.real * X.real + X.imag * X.imag
        if self.capture is not None:
            self.capture.append(P)
        Pn = self._track(P)
        if self.muted:
            gain = 0.0
        elif self.enabled:
            gain = self._gain(P, Pn)
        else:
            gain = 1.0
            self.g_prev[:] = 1.0                              # so that switching on fades in
            self.p_prev = None
        y = np.fft.irfft(X * gain, self.n) * self.win
        out = self._ola + y[:self.hop]
        self._ola = y[self.hop:]
        return out

    @staticmethod
    def _smooth(v):
        """1-2-1 smoothing across neighbouring bins."""
        s = np.empty_like(v)
        s[1:-1] = 0.25 * v[:-2] + 0.5 * v[1:-1] + 0.25 * v[2:]
        s[0] = 0.75 * v[0] + 0.25 * v[1]
        s[-1] = 0.75 * v[-1] + 0.25 * v[-2]
        return s

    def _track(self, P):
        """The noise power per bin. While the radio transmits (hold) it stays as it was a second before: the news that it
        transmits comes late, and by then the silence has already been taken for the noise."""
        if self.hold and self.capture is None:
            if self._held is None:
                self._held = self._past[0] if self._past else self.noise
                if self.calibrated:
                    self.noise = self._held
            if self._held is not None:
                return self._held
        elif self._held is not None:                   # receiving again: go on from what was held
            if not self.calibrated:
                self._ps = self._held / self.MIN_BIAS
                self._sub, self._hist, self._count = self._ps.copy(), [self._ps], 0
            self._held, self._past = None, [self._held]
        Pn = self._learn(P)
        self._frames += 1
        if self._frames % 10 == 0:
            self._past = self._past[-9:] + [Pn]
        return Pn

    def _learn(self, P):
        if self.calibrated:
            # follow slow changes (the receiver's AGC, say), only from bins that look like noise
            # (from the smoothed power, as the gain is judged against: following the raw power would
            # slowly make the profile spiky, and a steady line would then be cut far too little)
            Pn, Psm = self.noise, self._smooth(P)
            quiet = Psm < 2.5 * Pn
            self.noise = np.where(quiet, 0.995 * Pn + 0.005 * Psm, Pn)
            return self.noise
        # No profile: minimum statistics (after Martin). Smooth the power, take its minimum over
        # about 1.5 s (ten pieces of 150 ms), and correct for the bias of taking a minimum.
        if self._ps is None:
            self._ps = P.copy()
            self._sub = P.copy()
        self._ps = 0.85 * self._ps + 0.15 * P
        self._sub = np.minimum(self._sub, self._ps)
        self._count += 1
        if self._count >= 15:
            self._hist.append(self._sub)
            if len(self._hist) > 10:
                self._hist.pop(0)
            self._sub = self._ps.copy()
            self._count = 0
        est = self._sub
        for h in self._hist:
            est = np.minimum(est, h)
        return est * self.MIN_BIAS

    def _gain(self, P, Pn):
        Ps = self._smooth(P)
        if self.p_prev is not None:
            Ps = self.p_smooth * self.p_prev + (1.0 - self.p_smooth) * Ps
        self.p_prev = Ps
        snr_db = 10.0 * np.log10(np.maximum(Ps, 1e-9) / np.maximum(Pn, 1e-9))
        a = 1.0 + (self.alpha0 - 1.0) * np.clip((20.0 - snr_db) / 25.0, 0.0, 1.0)
        a = a * self.alpha_k
        clean = np.maximum(Ps - a * Pn, self.beta * Pn)
        g = np.minimum(1.0, np.sqrt(clean / np.maximum(Ps, 1e-9)))
        # Far below the noise is silence: the receiver is muted. Keep the gain at its floor, or the noise comes back at full
        # strength for a moment when the receiver does.
        g = np.where(Ps < 0.03 * Pn, min(1.0, np.sqrt(self.beta)), g)
        g = np.where(g > self.g_prev, self.g_att * self.g_prev + (1.0 - self.g_att) * g,
                     self.g_rel * self.g_prev + (1.0 - self.g_rel) * g)
        g = self._smooth(g)
        self.g_prev = g
        return g

    # ---- calibration -----------------------------------------------------------------------
    def dbfs(self, mean_power):
        """Noise level, in dB relative to full scale, from a mean power per bin."""
        total = 2.0 * mean_power.sum() - mean_power[0] - mean_power[-1]
        sigma2 = total / self.n / (self.n / 2.0)
        return 10.0 * np.log10(max(sigma2, 1e-12) / 32768.0 ** 2)

    def build_profile(self, frames):
        """Learn the noise from windows of noise-only audio (a list of power spectra) and tune
        the subtraction to the level and to how steady the noise is. Returns what it found."""
        P = np.asarray(frames, dtype=np.float64)
        mean = P.mean(axis=0)
        total = P.sum(axis=1)
        # How much the total power varies from window to window, compared with what steady Gaussian
        # noise of this very spectrum would show (a narrow receiver passband has few independent
        # bins, so even steady noise varies a good deal). 1.0 means steady.
        expected = float(np.sqrt((mean ** 2).sum()) / max(mean.sum(), 1e-9))
        nonstat = float(total.std() / max(total.mean(), 1e-9) / max(expected, 1e-9))
        v_k = P.std(axis=0) / np.maximum(mean, 1e-9)                  # 1.0 for Gaussian noise
        v = float(np.median(v_k))
        q = max(len(total) // 4, 1)
        trend_db = float(10.0 * np.log10(max(total[-q:].mean(), 1e-9) / max(total[:q].mean(), 1e-9)))
        self.cond = float(np.clip(1.0 - 0.6 * max(0.0, v - 1.2) - 0.35 * max(0.0, nonstat - 1.4),
                                  0.5, 1.0))
        self.alpha_k = self._smooth(1.0 + 0.3 * np.clip(v_k - 1.1, 0.0, 1.5))
        self.noise = self._smooth(mean)
        self.calibrated = True
        self._past, self._held = [], None
        self.g_prev[:] = 1.0
        self.p_prev = None
        self.set_level(self.level)
        self.info = dict(frames=len(frames), noise_dbfs=float(self.dbfs(mean)), nonstat=nonstat,
                         variability=v, trend_db=trend_db, cond=self.cond)
        return self.info

    def features(self, frames, lo_hz=300, hi_hz=2900):
        """How noise-like is a stretch of audio (a list of power spectra)? The scan for a quiet
        frequency uses this. Returns:
          peak_db   the highest narrow line above its surroundings (a carrier or a voice shows
                    here; steady noise stays under about 3 dB), and peak_hz, its pitch
          excess    that line height for every bin, to tell a line that stays at one pitch
                    on several frequencies (the receiver's own) from a signal
          nonstat   how much the total power moves, compared with steady noise of the same
                    spectrum (1.0 steady; speech and static crashes are several times that)
          dbfs      the level, in dB relative to full scale"""
        P = np.asarray(frames, dtype=np.float64)
        mean = P.mean(axis=0)
        lo = max(1, int(lo_hz * self.n / self.rate))
        hi = min(self.bins - 1, int(hi_hz * self.n / self.rate))
        seg = 10.0 * np.log10(np.maximum(self._smooth(mean)[lo:hi], 1e-9))
        k = 21                                                    # the local floor: the median over 21 bins
        pad = np.pad(seg, k // 2, mode="edge")
        floor = np.median(np.lib.stride_tricks.sliding_window_view(pad, k), axis=1)
        total = P[:, lo:hi].sum(axis=1)
        expected = np.sqrt((mean[lo:hi] ** 2).sum()) / max(mean[lo:hi].sum(), 1e-9)
        excess = seg - floor                     # how far each bin stands above its surroundings
        return dict(peak_db=float(excess.max()),
                    peak_hz=float((lo + int(excess.argmax())) * self.rate / self.n),
                    excess=excess, lo=lo,
                    nonstat=float(total.std() / max(total.mean(), 1e-9) / max(expected, 1e-9)),
                    dbfs=float(self.dbfs(mean)))

    def forget(self):
        self.calibrated = False
        self.noise = None
        self._ps = self._sub = None
        self._hist = []
        self._past, self._held = [], None
        self._count = 0
        self.cond = 1.0
        self.alpha_k = np.ones(self.bins)
        self.info = {}
        self.set_level(self.level)


# ---- the receive audio filter: a band-pass, set per mode, on the audio you listen to ---------------------------
# name, the radio's modes (as CAT names them), default (on, low cut, high cut), low cut range, high cut range
FILTER_GROUPS = (
    ("SSB", ("USB", "LSB"), (True, 100, 3000), (0, 1000), (1500, 5000)),
    ("CW", ("CW", "CWR"), (True, 400, 800), (100, 1000), (300, 2000)),
    ("AM", ("AM", "AMN"), (True, 100, 5000), (0, 1000), (2000, 10000)),
    ("FM", ("FM", "FMN", "C4FM"), (False, 300, 3000), (0, 1000), (2000, 8000)),
    ("Data", ("PKTUSB", "PKTLSB", "FM-D", "RTTY", "RTTYR"), (False, 100, 3000), (0, 1000), (1500, 5000)),
)
FILTER_MIN_WIDTH = 100        # Hz: the high cut is kept at least this far above the low cut


class RxAudioFilter:
    """A band-pass filter for mono 16-bit audio, in real time: what is below the low cut and above the high cut is
    taken out. It is a linear-phase FIR (a windowed sinc, Kaiser window, 2047 taps: at 48 kHz the edges are about
    100 Hz wide and the stop band is about 70 dB down), applied by FFT (overlap-save), so it does not colour or smear
    what it passes. It delays the audio by half its length (about 21 ms at 48 kHz) whether it is on or off: off is a
    filter that passes everything, so switching it, or moving a cut, never makes a click. A new setting is cross-faded
    in over one block. set_band() may be called from any thread; process() runs on the audio thread and takes and
    returns bytes of the same length."""

    TAPS = 2047

    def __init__(self, rate=48000):
        self.rate = int(rate)
        self.center = (self.TAPS - 1) // 2
        self.hist = np.zeros(self.TAPS - 1)
        self.taps = self._passthrough()
        self.band = None                      # (low, high) in effect, or None: everything passes
        self._pending = None
        self._lock = threading.Lock()
        self._spec = {}                       # FFT size -> the spectrum of self.taps

    def _passthrough(self):
        h = np.zeros(self.TAPS)
        h[self.center] = 1.0
        return h

    def design(self, low, high):
        """The taps of a band-pass from low to high Hz. A low cut of 20 Hz or less is no low cut; a high cut near
        half the sample rate is no high cut."""
        n = np.arange(self.TAPS) - self.center
        lowpass = lambda fc: 2 * fc / self.rate * np.sinc(2 * fc / self.rate * n)
        h = lowpass(high) if high < 0.49 * self.rate else self._passthrough()
        if low > 20:
            h = h - lowpass(low)
        return h * np.kaiser(self.TAPS, 7.0)

    def set_band(self, low=0, high=0, on=True):
        """Filter from low to high Hz (on), or pass everything (on=False). Nothing happens if it is already so."""
        band = (int(low), int(high)) if on else None
        if band == self.band:
            return
        taps = self.design(*band) if band else self._passthrough()
        with self._lock:
            self.band, self._pending = band, taps

    def _run(self, taps, spectrum, size, length):
        return np.fft.irfft(spectrum * np.fft.rfft(taps, size), size)[self.TAPS - 1:self.TAPS - 1 + length]

    def process(self, data):
        x = np.frombuffer(data, dtype=np.int16).astype(np.float64)
        length = len(x)
        if length == 0:
            return data
        seg = np.concatenate((self.hist, x))
        self.hist = seg[-(self.TAPS - 1):]
        size = 1 << int(np.ceil(np.log2(len(seg))))
        spectrum = np.fft.rfft(seg, size)
        h = self._spec.get(size)
        if h is None:
            h = self._spec[size] = np.fft.rfft(self.taps, size)
        y = np.fft.irfft(spectrum * h, size)[self.TAPS - 1:self.TAPS - 1 + length]
        with self._lock:
            new, self._pending = self._pending, None
        if new is not None:                   # cross-fade from the old filter to the new one over this block
            fade = np.linspace(0.0, 1.0, length)
            y = y * (1.0 - fade) + self._run(new, spectrum, size, length) * fade
            self.taps, self._spec = new, {}
        return np.clip(np.rint(y), -32768, 32767).astype(np.int16).tobytes()


class NoiseCalibrator:
    """Auto-calibrate for the noise reduction.

    It retunes VFO A to a quiet frequency beside the one you are on, listens to the noise there,
    teaches the noise reduction what that noise sounds like (and tunes the subtraction to the
    level and to how steady the noise is), and retunes to where you were.

    The radio is away from your frequency while it runs, so:
      * the speakers are silent, and PTT and Tune are refused until the radio is back;
      * anything unexpected (the audio stops, the mode changes, something keys the radio) first
        puts the radio back on your frequency, and only then ends;
      * if somebody else changes the frequency, or the connection is lost, it ends without
        touching the radio, because putting it "back" would then be the wrong thing to do.

    Candidates are tried nearest first. A frequency is taken as noise only if the audio there has no
    narrow line (a carrier, a whistle, a voice) and its power is steady (no speech, no static
    crashes, no fading). With nothing found it uses the least bad one and says so.

    The panel (p) has: nr (the SpectralNR, or None), radio, audio_running(), ptt_down, tune_deadline, append_log(text),
    and nr_refuse(text), nr_say(text), nr_running(on) and nr_turned_on(), which show what happens."""

    SETTLE = 1.2           # seconds to wait after a retune before listening (network, buffers, AGC)
    LISTEN = 1.5           # seconds to listen at each candidate frequency
    FINAL = 4.0            # seconds of noise to measure for the profile
    TUNE_WAIT = 3.0        # seconds for the radio to reach a frequency
    OFFSETS_KHZ = {"ssb": (3.75, -3.75, 6.25, -6.25, 8.75, -8.75),
                   "am": (10, -10, 15, -15, 20, -20),
                   "fm": (25, -25, 50, -50, 75, -75)}
    MAX_PEAK_DB, MAX_NONSTAT, SILENT_DBFS = 6.0, 2.5, -85.0
    COMMON_MIN = 3         # a line at the same pitch on this many frequencies belongs to the receiver
    SSB_MIN_APART = 3500   # Hz: nearer than this, the signal you are on is inside the audio passband

    def khz(self, hz):
        """An offset from the starting frequency, in kHz, as +3.75 or -6.25 (whole numbers without a tail)."""
        return f"{(hz - self.orig) / 1000:+.2f}".rstrip("0").rstrip(".")

    def candidates(self, orig, fam):
        """The frequencies to listen on, nearest first. For SSB-type modes they are 1.25 kHz away
        from the busy whole and half kilohertz (stations sit on round frequencies), counted on the
        absolute grid and not from where you happen to be tuned, and never nearer than 3.5 kHz."""
        out = []
        for k in self.OFFSETS_KHZ[fam]:
            hz = orig + int(round(1000 * k))
            if fam == "ssb":
                hz = 500 * round((hz - 250) / 500) + 250          # x.25 or x.75 kHz
                while abs(hz - orig) < self.SSB_MIN_APART:
                    hz += 500 if hz >= orig else -500
            if 30000 <= hz <= 470000000 and hz != orig and hz not in out:
                out.append(hz)
        return out

    def __init__(self, panel):
        self.p = panel
        self.active = False
        self.state = None

    @staticmethod
    def family(mode):
        if mode in ("AM", "AMN"):
            return "am"
        if mode in ("FM", "FMN", "FM-D"):
            return "fm"
        if mode == "C4FM":
            return None
        return "ssb"                       # SSB, CW, RTTY and the data modes

    def at(self, snap, hz):
        return snap.get("freq") is not None and abs(snap["freq"] - hz) < 5

    # ---- start and end ----------------------------------------------------------------------
    def start(self):
        p = self.p
        if self.active:
            return self.abort("cancelled by you")
        if not HAVE_NUMPY:
            return p.nr_refuse("Noise reduction needs numpy: pip install numpy")
        if p.nr is None or not p.audio_running():
            return p.nr_refuse("Start the audio first: the calibration listens to the radio's audio.")
        if not p.radio.connected:
            return p.nr_refuse("Connect to the radio first: the calibration retunes it.")
        s = p.radio.snapshot()
        if s.get("freq") is None or s.get("mode") is None:
            return p.nr_refuse("The radio's frequency and mode are not known yet.")
        if s.get("ptt") or p.ptt_down or s.get("tuning") or p.tune_deadline:
            return p.nr_refuse("Not while the radio is transmitting or tuning.")
        fam = self.family(s["mode"])
        if fam is None:
            return p.nr_refuse("C4FM is a digital mode, so noise reduction does not apply.")
        self.orig, self.mode = s["freq"], s["mode"]
        self.cands = self.candidates(self.orig, fam)
        if not self.cands:
            return p.nr_refuse("No frequency to listen on beside this one.")
        self.i, self.results, self.forced, self.uncertain = 0, [], False, False
        self.common = None                      # (pitch in Hz, on how many frequencies) of a receiver line
        self.wrong_since = None
        self.active = True
        p.nr.muted, p.nr.capture = True, None
        p.nr_running(True)
        p.append_log(f"Noise calibration: looking for a quiet frequency beside "
                     f"{self.orig / 1e6:.6f} MHz (the speakers are silent, PTT and Tune are off until "
                     "it is done)")
        self.tune(self.cands[0], "settle")

    def tune(self, hz, then):
        self.target, self.state, self.after, self.t0 = hz, "tuning", then, time.monotonic()
        self.p.radio.set_freq("A", int(hz))
        self.say(f"Calibrating: tuning to {hz / 1e6:.3f} MHz ...")

    def say(self, text):
        self.p.nr_say(text)

    def restore(self, message):
        """Put the radio back on the frequency you were on, then finish."""
        self.message, self.state, self.t0, self.retried = message, "restoring", time.monotonic(), False
        if self.p.nr is not None:
            self.p.nr.capture = None
        self.p.radio.set_freq("A", int(self.orig))
        self.say("Calibrating: returning to your frequency ...")

    def done(self, message):
        p = self.p
        if p.nr is not None:
            p.nr.muted, p.nr.capture = False, None
        self.active, self.state = False, None
        p.nr_running(False)
        p.nr_say(message)
        p.append_log("Noise calibration: " + message)

    def abort(self, reason, restore=True):
        if not self.active or self.state == "restoring":
            return
        radio = self.p.radio
        if restore and radio.connected:       # always: what the radio last said may be older than the last retune
            self.restore(f"stopped ({reason}); the radio is back on {self.orig / 1e6:.6f} MHz")
        else:
            self.done(f"stopped ({reason})")

    # ---- the steps, called every 100 ms by the panel's tick ----------------------------------
    def step(self):
        if not self.active:
            return
        p, now = self.p, time.monotonic()
        s = p.radio.snapshot()
        if not p.radio.connected:
            return self.done("the connection to the radio was lost; the radio was left as it is")
        if self.state == "restoring":
            return self.step_restoring(s, now)
        if p.nr is None or not p.audio_running():
            return self.abort("the audio stopped")
        if s.get("ptt") or p.ptt_down:
            return self.abort("the radio is transmitting")
        if s.get("mode") != self.mode:
            return self.abort("the mode was changed")
        if self.state != "tuning" and not self.at(s, self.target):
            self.wrong_since = self.wrong_since or now
            if now - self.wrong_since > 1.5:
                return self.done("the frequency was changed by something else; the radio was left as it is")
        else:
            self.wrong_since = None
        nr = p.nr
        if self.state == "tuning":
            if self.at(s, self.target):
                self.state, self.t0 = "settle", now
            elif now - self.t0 > self.TUNE_WAIT:
                self.abort("the radio did not tune")
        elif self.state == "settle":
            if now - self.t0 >= self.SETTLE:
                nr.capture, self.s_samples, self.cap_start = [], [], now
                self.state = "final" if self.forced else "listen"
        elif self.state in ("listen", "final"):
            if s.get("s_raw") is not None:
                self.s_samples.append(s["s_raw"])
            self.say(f"Calibrating: listening at {self.khz(self.target)} kHz ...")
            if self.state == "listen" and now - self.cap_start >= self.LISTEN:
                self.evaluate()
            elif self.state == "final" and now - self.cap_start >= self.FINAL:
                self.finish_profile()

    def evaluate(self):
        p, nr = self.p, self.p.nr
        frames = list(nr.capture)
        feat = (nr.features(frames) if len(frames) >= 60 else
                dict(peak_db=99.0, peak_hz=0.0, excess=np.full(8, 99.0), lo=0, nonstat=99.0, dbfs=-120.0))
        silent = feat["dbfs"] < self.SILENT_DBFS
        ok = (not silent and feat["peak_db"] < self.MAX_PEAK_DB and feat["nonstat"] < self.MAX_NONSTAT)
        s_avg = (sum(self.s_samples) / len(self.s_samples)) if self.s_samples else None
        self.results.append(dict(hz=self.target, ok=ok, silent=silent, s=s_avg, **feat))
        what = ("no sound (is the squelch closed?)" if silent else "noise only" if ok else
                "not clear: " + ("a carrier or a tone" if feat["peak_db"] >= self.MAX_PEAK_DB
                                else "unsteady, speech or static"))
        p.append_log(f"Noise calibration: {self.khz(self.target)} kHz: {what} "
                     f"(line {feat['peak_db']:.0f} dB at {feat['peak_hz']:.0f} Hz, "
                     f"steadiness {feat['nonstat']:.1f}, "
                     f"level {feat['dbfs']:.0f} dBFS"
                     + (f", S-meter {s_avg:.0f}" if s_avg is not None else "") + ")")
        if ok:                                     # keep listening here: the same audio becomes the profile
            self.state = "final"
            return
        nr.capture = []
        if self.try_common():
            return
        self.i += 1
        if self.i < len(self.cands):
            return self.tune(self.cands[self.i], "settle")
        usable = [r for r in self.results if not r["silent"]]
        if not usable:
            return self.abort("there was no sound on any of the frequencies tried; open the squelch")
        best = min(usable, key=lambda r: r["peak_db"] + 2.0 * max(0.0, r["nonstat"] - self.MAX_NONSTAT))
        self.uncertain, self.forced = True, True
        p.append_log(f"Noise calibration: no clear frequency; using {self.khz(best['hz'])} kHz")
        self.tune(best["hz"], "settle")

    def try_common(self):
        """Is the line that spoils the frequencies the receiver's own? A signal changes pitch when the
        radio is retuned, so a line at the SAME pitch on three or more different frequencies cannot be
        one: it comes from the receiver or the audio path (a spur, a tone, hum). It is then treated as
        part of the noise: left out when judging a frequency, and left in the profile, where the noise
        reduction takes it out like the rest. Returns True when it has chosen a frequency."""
        p, nr = self.p, self.p.nr
        usable = [r for r in self.results if not r["silent"]]
        if len(usable) < self.COMMON_MIN:
            return False
        stack = np.stack([r["excess"] for r in usable])
        count = (stack >= self.MAX_PEAK_DB).sum(axis=0)
        hit = count >= self.COMMON_MIN
        if not hit.any():
            return False
        mask = np.convolve(hit.astype(int), np.ones(7, dtype=int), "same") > 0      # a few bins either side
        for r in usable:
            rest = r["excess"][~mask]
            r["peak_rest"] = float(rest.max()) if rest.size else 0.0
        clear = [r for r in usable if r["peak_rest"] < self.MAX_PEAK_DB and r["nonstat"] < self.MAX_NONSTAT]
        if not clear:
            return False
        best = clear[0]                                           # the nearest: they were tried in order
        strongest = int(np.argmax(np.where(mask, stack.mean(axis=0), -1e9)))
        pitch = (usable[0]["lo"] + strongest) * nr.rate / nr.n
        self.common, self.forced = (pitch, int(count[strongest])), True
        p.append_log(f"Noise calibration: the same steady line, near {pitch:.0f} Hz, is on "
                     f"{int(count[strongest])} different frequencies, so it comes from the receiver and "
                     f"not from a signal. It is treated as noise. Using {self.khz(best['hz'])} kHz")
        self.tune(best["hz"], "settle")
        return True

    def finish_profile(self):
        p, nr = self.p, self.p.nr
        frames = list(nr.capture)
        nr.capture = None
        if len(frames) < 150:
            return self.abort("too little audio arrived to measure the noise")
        info = nr.build_profile(frames)
        nr.enabled = True
        p.nr_turned_on()
        steady = ("steady" if info["cond"] >= 0.9 else "fairly steady" if info["cond"] >= 0.7 else "unsteady")
        text = (f"calibrated at {self.khz(self.target)} kHz: noise {info['noise_dbfs']:.0f} dBFS, "
                f"{steady}"
                + (", level still changing" if abs(info["trend_db"]) > 3 else "")
                + (f", with a steady line near {self.common[0]:.0f} Hz that comes from the receiver, "
                   "so it is reduced too" if self.common else "")
                + (", NO CLEAR FREQUENCY, so it may include a signal" if self.uncertain else "")
                + f". Noise reduction is on, level {nr.level}.")
        p.append_log(f"Noise calibration: profile from {info['frames']} windows; steadiness "
                     f"{info['nonstat']:.2f}, variability {info['variability']:.2f}, trend "
                     f"{info['trend_db']:+.1f} dB, cautiousness {info['cond']:.2f}")
        self.restore(text)

    def step_restoring(self, s, now):
        if self.at(s, self.orig) and now - self.t0 > 0.8:       # (at once it may still be an answer from before)
            return self.done(self.message)
        if now - self.t0 > 4.0 and not self.retried:
            self.retried = True
            self.p.radio.set_freq("A", int(self.orig))
        elif now - self.t0 > 9.0:
            self.done(f"WARNING: could not confirm that the radio is back on {self.orig / 1e6:.6f} MHz; "
                      "check its frequency")


class AudioPath:
    """One local audio path: capture from one device and play on another, with a gain and peak
    meters. A receive path and a transmit path make up the local router that the Audio tab uses
    for a local radio, and for the virtual-cable end of a remote radio.

    Audio is passed as a stream of bytes, so it does not matter if the two devices call back
    with different block sizes. Device warnings and errors are logged, never swallowed."""
    PRIME, MAXQ = 3, 12                 # frames: start playing after 3 are queued, drop beyond 12

    def __init__(self, name, in_dev, out_dev, rate, frame_ms, stereo, log, latency="High"):
        # in_dev None: nothing is captured; audio is handed over with feed() instead
        self.name, self.in_dev, self.out_dev, self.log = name, in_dev, out_dev, log
        self.latency = latency
        self.rate, self.bs = rate, rate * frame_ms // 1000
        self.out_ch = 2 if stereo else 1
        self.sink = None                # a function that takes each captured frame (no output device)
        self.nr = None                  # noise reduction, for the receive path to the speakers
        self.rxf = None                 # the receive audio filter, for the same path
        self.buf, self.lock, self.primed = bytearray(), threading.Lock(), False
        self.gain, self.peak, self.peak_in = 1.0, 0, 0     # peak_in: before the gain, peak: after
        self.underruns = self.dropped = self.in_blocks = self.out_blocks = 0
        self.in_stream = self.out_stream = None
        self.warned = set()

    def set_gain_db(self, db):
        self.gain = 10 ** (db / 20)

    def _warn(self, key, msg):
        if key not in self.warned:
            self.warned.add(key)
            self.log(f"{self.name} path: {msg}")

    def start(self):
        kw = dict(samplerate=self.rate, channels=1, dtype="int16", blocksize=self.bs)
        try:
            if self.in_dev is not None:
                ikw = dict(kw)
                lat = pick_latency(self.latency, self.in_dev, "input")
                if lat is not None:
                    ikw["latency"] = lat
                self.in_stream = _logged_open(
                    self.log, f"opening the {self.name} path input", self.in_dev,
                    sd.RawInputStream, device=self.in_dev, callback=self._in_cb, **ikw)
            okw = dict(kw)
            lat = pick_latency(self.latency, self.out_dev, "output")
            if lat is not None:
                okw["latency"] = lat
            while self.out_dev is not None:
                okw["channels"] = self.out_ch
                try:
                    self.out_stream = _logged_open(
                        self.log, f"opening the {self.name} path output", self.out_dev,
                        sd.RawOutputStream, device=self.out_dev, callback=self._out_cb, **okw)
                    break
                except Exception:
                    if self.out_ch == 2:        # the device may be mono-only
                        self.log(f"{self.name} path: stereo is not supported by the output "
                                 "device; using mono")
                        self.out_ch = 1
                    else:
                        raise
            if self.in_stream is not None:
                _logged_open(self.log, f"starting the {self.name} path input", self.in_dev,
                             self.in_stream.start)
            if self.out_stream is not None:
                _logged_open(self.log, f"starting the {self.name} path output", self.out_dev,
                             self.out_stream.start)
        except Exception:
            self.stop()
            raise

    def stop(self):
        for st in (self.in_stream, self.out_stream):
            if st is not None:
                try:
                    st.stop()
                    st.close()
                except Exception:
                    pass
        self.in_stream = self.out_stream = None
        with self.lock:
            self.buf.clear()

    def _in_cb(self, indata, frames, t, status):
        try:
            if status:
                self._warn("in_status", f"the input device reported: {status}")
            self.in_blocks += 1
            self.feed(bytes(indata))
        except Exception as exc:
            self._warn("in_err", f"input error: {exc!r}")

    def feed(self, data):
        """Queue mono int16 audio for playback (the device callback or the engine calls this)."""
        try:
            p = _peak(data)
            if p > self.peak_in:
                self.peak_in = p
            if self.nr is not None:                # noise reduction, before the volume
                data = self.nr.process(data)
            if self.rxf is not None:               # then the band-pass filter
                data = self.rxf.process(data)
            if self.gain != 1.0:
                data = _apply_gain(data, self.gain)
                p = _peak(data)
            if p > self.peak:
                self.peak = p
            if self.sink is not None:            # capture-only path: hand the frame straight on
                self.sink(data)
                return
            with self.lock:
                self.buf += data
                limit = self.MAXQ * self.bs * 2
                if len(self.buf) > limit:        # the devices drift: drop the oldest audio
                    drop = len(self.buf) - self.PRIME * self.bs * 2
                    del self.buf[:drop]
                    self.dropped += drop // 2 // self.bs or 1
        except Exception as exc:
            self._warn("feed_err", f"audio error: {exc!r}")

    def _out_cb(self, outdata, frames, t, status):
        try:
            if status:
                self._warn("out_status", f"the output device reported: {status}")
            self.out_blocks += 1
            need = frames * 2                    # mono bytes wanted
            data = None
            with self.lock:
                if not self.primed and len(self.buf) >= self.PRIME * self.bs * 2:
                    self.primed = True
                if self.primed:
                    if len(self.buf) >= need:
                        data = bytes(self.buf[:need])
                        del self.buf[:need]
                    else:                        # ran dry: wait until a little is queued again
                        self.primed = False
                        self.underruns += 1
            if data is None:
                outdata[:] = bytes(frames * self.out_ch * 2)
            else:
                outdata[:] = _dup_stereo(data) if self.out_ch == 2 else data
        except Exception as exc:
            self._warn("out_err", f"output error: {exc!r}")
            try:
                outdata[:] = bytes(len(outdata))
            except Exception:
                pass
