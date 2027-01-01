#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version. See the LICENSE file or <https://www.gnu.org/licenses/>.
"""
ft991tci.py - a TCI server for the FT-991A panel, so WSJT-X, WSJT-Z, JTDX and other
digital-mode programs can use the radio with no virtual serial port and no virtual audio cable.

TCI is Expert Electronics' Transceiver Control Interface: one WebSocket that carries control as
text ("vfo:0,0,14074000;") and audio as binary blocks. The program connects to
127.0.0.1:<port>; frequency, mode, split and PTT become CAT commands through the panel's radio
object, received audio is copied from the panel's audio engine, and the program's transmit audio
goes to the audio bridge in place of the microphone.

This runs inside the panel, on the operating computer, and listens on the local machine only.
Nothing changes on the radio's computer: the audio bridge, the keying daemon and the CAT
connection are used as they always are, and the long-distance part of the audio stays UDP.

A binary block is a header of 16 little-endian uint32 words (receiver, sample rate, format,
codec, crc, length, type, channels, 8 reserved) then samples. "length" counts samples over both
channels. For transmit audio the server asks, with TX_CHRONO blocks, and the program answers with
as much as was asked for, so the pace is set here by the audio frame clock.

What this needs from the panel:
  radio  the panel's radio object: .snapshot() (a dict: freq, freq_b, mode, split, ptt,
         power_w), .connected, .set_freq("A" or "B", hz), .set_mode(ham), .set_split(bool),
         .set_power(watts), .set_ptt(bool), and, if it has it, .go_to(hz): VFO A, with its band
  host   .rate and .frame (the audio engine's sample rate and samples per frame),
         .tx_begin() -> "" or the reason it can't, .tx_push(pcm), .tx_backlog() (frames waiting),
         .tx_ok(), .tx_end(), .meters() -> (watts, swr), .s_dbm(), .operator_keying() -> bool,
         .bandwidth() -> the receive bandwidth in Hz or None, .set_bandwidth(hz) -> the one set or None
  and the panel gives received audio to rx_audio(pcm_or_None, rate, samples).

Derived from k3panel's TCI server, k3tci.py (NK8O, GPL-3.0-or-later). Details of what the WSJT-X family
expects follow K4 Companion's TCI server by Dale Farnsworth (GPL-3.0-or-later).

Only programs on this computer can connect: whatever connects can key the radio.
No Qt here, and no calls into it: everything runs on this module's own threads.
"""
import base64
import collections
import hashlib
import queue
import socket
import struct
import threading
import time

try:
    import numpy as np
except ImportError:                          # the panel says so, and doesn't start the server
    np = None

from ft991cat import band_of, bw_family, bw_hz, bw_plan, bw_steps

RX_AUDIO, TX_AUDIO, TX_CHRONO = 1, 2, 3
FLOAT32, INT16 = 3, 0
RATES = (8000, 12000, 24000, 48000)
WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

HAM_TO_TCI = {'LSB': 'lsb', 'USB': 'usb', 'CW': 'cw', 'CWR': 'cw', 'AM': 'am', 'AMN': 'am',
              'FM': 'nfm', 'FMN': 'nfm', 'FM-D': 'nfm', 'C4FM': 'nfm',
              'PKTUSB': 'digu', 'PKTLSB': 'digl', 'RTTY': 'digl', 'RTTYR': 'digu'}
TCI_TO_HAM = {'lsb': 'LSB', 'usb': 'USB', 'cw': 'CW', 'nfm': 'FM', 'fm': 'FM', 'am': 'AM',
              'sam': 'AM', 'digu': 'PKTUSB', 'digl': 'PKTLSB'}
VFO_LOW, VFO_HIGH = 30000, 470000000        # the FT-991A's receiving range, Hz
MIN_POWER, MAX_POWER = 5, 100               # watts, the FT-991A's own limits


class Resampler:
    """Streaming rate change by a ratio of whole numbers, with one continuous
    low-pass filter: no seams between blocks, and no aliases or images to spoil
    weak-signal decoding."""

    def __init__(self, src, dst):
        g = np.gcd(src, dst)
        self.up, self.down = dst // g, src // g
        if self.up == self.down:
            return
        rate = src * self.up
        cutoff = 0.47 * min(src, dst)
        n = int(5.5 * rate / (0.06 * min(src, dst))) | 1
        t = np.arange(n) - (n - 1) / 2
        h = np.sinc(2 * cutoff / rate * t) * np.blackman(n)
        self.h = h * (self.up / h.sum())
        self.tail = np.zeros(n - 1)
        self.phase = 0                       # of the next output, in filtered samples

    def process(self, x):
        if self.up == self.down:
            return np.asarray(x, dtype=np.float32)
        z = np.zeros(len(x) * self.up)
        z[::self.up] = x
        z = np.concatenate([self.tail, z])
        self.tail = z[len(z) - (len(self.h) - 1):]
        y = np.convolve(z, self.h, 'valid')
        out = y[self.phase::self.down]
        self.phase = (self.phase - len(y)) % self.down
        return out.astype(np.float32)


class _Client:
    MAX_QUEUE = 400

    def __init__(self, sock):
        self.sock = sock
        self.rate = 48000
        self.audio = False
        self.rx_resampler = None
        self.sent = {}                       # last state told, by key
        self.out = queue.Queue(self.MAX_QUEUE)
        self.closed = False

    def frame(self, opcode, payload):
        n = len(payload)
        if n < 126:
            head = bytes((0x80 | opcode, n))
        elif n < 65536:
            head = bytes((0x80 | opcode, 126)) + struct.pack('>H', n)
        else:
            head = bytes((0x80 | opcode, 127)) + struct.pack('>Q', n)
        try:
            self.out.put_nowait(head + payload)
        except queue.Full:                   # program has stopped reading
            if opcode != 2:
                self.close()

    def text(self, s):
        self.frame(1, s.encode())

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class TciBridge:
    """See the module's note for what radio and host must offer. Give received audio to
    rx_audio(pcm_or_None, rate, samples)."""

    LEAD_S = 0.12                            # transmit audio kept in hand
    ASK_TIMEOUT = 0.5                        # an unanswered request is lost by then
    STALL = 2.0                              # no transmit audio for this long: unkey
    KEY_GRACE = 2.0                          # the radio must report transmitting by then
    MAX_TX = 1900.0                          # longer than FST4W-1800
    POWER_GAP = 0.15                         # between power changes sent to the radio

    def __init__(self, radio, host, log=print):
        self.radio = radio
        self.host = host
        self.log = log
        self.level = 0.5                     # transmit audio, 0-1 of the program's
        self.running = False
        self._srv = None
        self._clients = []
        self._lock = threading.RLock()
        self._hold = {}                      # key -> (value asked for, until)
        self._tx = None                      # the client transmitting
        self._power = None                   # RF power asked for, not yet sent
        self._power_next = 0.0
        self._band_until = 0.0               # a band change is settling until then
        self._mode_sent = (None, 0.0)        # the mode last sent to the radio, and how long to go by it
        self.rx_sent = 0.0                   # when receive audio last went out
        self._tx_audio = False               # ...with its own audio
        self._was_connected = None
        self.link_rate, self.frame = 48000, 480
        self._reset_tx()

    # ---------- lifecycle ----------
    def start(self, port):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):      # Windows
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(('127.0.0.1', int(port)))
        except OSError:
            srv.close()
            raise
        srv.listen(4)
        self._srv = srv
        self.running = True
        for target in (self._accept, self._engine):
            threading.Thread(target=target, name='tci', daemon=True).start()

    def stop(self):
        self.running = False
        self._end_tx('server stopped')
        if self._srv:
            try:                             # wakes the thread that waits for programs, or the port stays taken
                self._srv.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._srv.close()
            self._srv = None
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            c.close()

    def audio_state(self):
        """Receive audio, for the panel: '' (not asked for), 'none' or 'ok'."""
        if not any(c.audio for c in list(self._clients)):
            return ''
        return 'ok' if time.monotonic() - self.rx_sent < 2 else 'none'

    def transmitting(self):
        return self._tx is not None

    def abort(self, why='stopped from the panel'):
        """Unkey now (the panel's PTT button is also the stop button)."""
        self._end_tx(why)

    def client_count(self):
        with self._lock:
            return len(self._clients)

    # ---------- WebSocket ----------
    def _accept(self):
        while self.running:
            try:
                sock, _ = self._srv.accept()
            except (OSError, AttributeError):
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._serve, args=(sock,), name='tci-client',
                             daemon=True).start()

    def _handshake(self, sock):
        data = b''
        sock.settimeout(5)
        while b'\r\n\r\n' not in data:
            more = sock.recv(4096)
            if not more or len(data) > 16384:
                return None
            data += more
        head, _, rest = data.partition(b'\r\n\r\n')
        lines = head.decode('latin1').split('\r\n')
        hdrs = {}
        for line in lines[1:]:
            k, _, v = line.partition(':')
            hdrs[k.strip().lower()] = v.strip()
        key = hdrs.get('sec-websocket-key')
        # A web page open in a browser can reach 127.0.0.1 too, and browsers
        # always say where the page came from. Never let one key the radio.
        if (not lines[0].startswith('GET ') or not key
                or hdrs.get('origin', '').lower().startswith(('http://', 'https://'))):
            sock.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
            return None
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        sock.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                      f'Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n').encode())
        sock.settimeout(None)
        return rest

    def _serve(self, sock):
        c = _Client(sock)
        try:
            rest = self._handshake(sock)
            if rest is None:
                sock.close()
                return
            threading.Thread(target=self._writer, args=(c,), name='tci-write',
                             daemon=True).start()
            with self._lock:
                self._clients.append(c)
                self._greet(c)
            self._read(c, rest)
        except OSError:
            pass
        except Exception as e:
            self.log(f'TCI client error: {e!r}')
        finally:
            c.closed = True
            with self._lock:
                if c in self._clients:
                    self._clients.remove(c)
                mine = c is self._tx
            if mine:
                self._end_tx('the program disconnected')
            try:
                c.out.put_nowait(None)
            except queue.Full:
                pass
            sock.close()

    @staticmethod
    def _writer(c):
        while not c.closed:
            try:
                data = c.out.get(timeout=1)
            except queue.Empty:
                continue
            if data is None:
                return
            try:
                c.sock.sendall(data)
            except OSError:
                return

    def _read(self, c, data):
        message, kind = b'', None
        while self.running and not c.closed:
            while True:                      # every whole frame in hand
                if len(data) < 2:
                    break
                fin, op, n, at = data[0] & 0x80, data[0] & 15, data[1] & 127, 2
                masked = data[1] & 0x80
                if n == 126:
                    if len(data) < 4:
                        break
                    n, at = struct.unpack('>H', data[2:4])[0], 4
                elif n == 127:
                    if len(data) < 10:
                        break
                    n, at = struct.unpack('>Q', data[2:10])[0], 10
                if n > 1 << 22:
                    return
                need = at + (4 if masked else 0) + n
                if len(data) < need:
                    break
                body = data[need - n:need]
                if masked and n:
                    mask = np.frombuffer(data[at:at + 4], np.uint8)
                    body = (np.frombuffer(body, np.uint8) ^ np.resize(mask, n)).tobytes()
                data = data[need:]
                if op == 8:
                    c.frame(8, body[:2])
                    time.sleep(0.05)
                    return
                if op == 9:
                    c.frame(10, body)
                    continue
                if op == 10:
                    continue
                if op:
                    message, kind = b'', op
                message += body
                if fin:
                    if kind == 1:
                        self._on_text(c, message.decode('utf-8', 'replace'))
                    elif kind == 2:
                        self._on_binary(c, message)
                    message = b''
            more = c.sock.recv(65536)
            if not more:
                return
            data += more

    # ---------- state: radio -> programs ----------
    def _freq(self, which):
        s = self.radio.snapshot()
        v = s.get('freq_b' if which == 'B' else 'freq')
        return int(v) if v else 0

    def _mode(self):
        """The radio's mode, or the one just sent to it, which it may not have reported yet."""
        ham, until = self._mode_sent
        return ham if time.monotonic() < until else self.radio.snapshot().get('mode')

    def _set_mode(self, ham):
        self._mode_sent = (ham, time.monotonic() + 2.0)
        self.radio.set_mode(ham)

    def _ready(self):
        """Is there a radio, and is it known where it is? Until then programs are told that it is stopped."""
        return bool(self.radio.connected and self.radio.snapshot().get('freq'))

    def _states(self):
        s = self.radio.snapshot()
        if not s.get('freq'):
            return []                        # nothing is known yet: don't make it up
        a = int(s.get('freq') or 0)
        b = int(s.get('freq_b') or 0) or a
        md = HAM_TO_TCI.get(s.get('mode') or '', 'usb')
        tx = self._tx is not None or bool(s.get('ptt'))
        yes = lambda v: 'true' if v else 'false'
        watts, swr = self.host.meters() if tx else (0.0, 0.0)
        pw = s.get('power_w')
        return [('vfo:0,0', a), ('vfo:0,1', b), ('dds:0', a),
                ('modulation:0', md), ('split_enable:0', yes(s.get('split'))),
                ('trx:0', yes(tx)),
                ('tx_power', f'{watts:.1f}'), ('tx_swr', f'{swr:.1f}'),
                ] + ([('drive', int(pw))] if pw else [])        # watts, not percent

    @staticmethod
    def _line(key, value):
        return f'{key}{"," if ":" in key else ":"}{value};'

    def _greet(self, c):
        # version 2.0 tells WSJT-Z K4 that "drive" sets the radio's RF power, in watts
        for s in ('protocol:ft991a-companion,2.0;', 'device:FT-991A;', 'receive_only:false;',
                  'trx_count:1;', 'channels_count:2;', f'vfo_limits:{VFO_LOW},{VFO_HIGH};',
                  'if_limits:-24000,24000;',
                  'modulations_list:am,lsb,usb,cw,nfm,digl,digu;',
                  f'audio_samplerate:{c.rate};', 'rx_enable:0,true;', 'tune:0,false;'):
            c.text(s)
        self._tell(c)
        c.text('start;' if self._ready() else 'stop;')
        c.text('ready;')

    def _tell(self, c):
        now = time.monotonic()
        for key, value in self._states():
            asked = self._hold.get(key)
            if asked:
                # The radio's report of a change comes a moment after
                # it: until then, don't repeat the old value as news.
                if str(value) == asked[0] or now > asked[1]:
                    self._hold.pop(key, None)
                else:
                    continue
            if c.sent.get(key) != value:
                c.sent[key] = value
                c.text(self._line(key, value))

    def _answer(self, c, key, value, asked=False):
        """Confirm a program's setting to it at once; others hear when the radio agrees."""
        if asked:
            self._hold[key] = (str(value), time.monotonic() + 2.0)
        c.sent[key] = value
        c.text(self._line(key, value))

    # ---------- commands: program -> radio ----------
    def _on_text(self, c, text):
        for cmd in text.split(';'):
            name, _, rest = cmd.strip().partition(':')
            args = [a.strip() for a in rest.split(',')] if rest else []
            if not name:
                continue
            try:
                self._command(c, name.lower(), args)
            except (ValueError, IndexError, OverflowError):
                self.log(f'TCI: not understood: {cmd.strip()};')

    def _command(self, c, name, args):
        if name == 'trx':                    # keying takes its own lock order
            self._trx(c, args)
            return
        with self._lock:
            radio = self.radio
            yes = lambda v: 'true' if v else 'false'
            if name in ('vfo', 'dds'):
                if int(args[0]) != 0:
                    return
                channel = int(args[1]) if name == 'vfo' else 0
                which = 'B' if channel == 1 else 'A'
                key = f'vfo:0,{channel}' if name == 'vfo' else 'dds:0'
                cur = self._freq(which)
                if len(args) > (2 if name == 'vfo' else 1) and radio.connected \
                        and (which == 'A' or getattr(radio, 'can_vfo', True)):
                    hz = int(float(args[-1]))
                    if VFO_LOW <= hz <= VFO_HIGH:
                        change = hz != cur
                        if change:           # go_to also changes the radio's band
                            if which == 'A' and hasattr(radio, 'go_to'):
                                mode, was = self._mode(), band_of(cur)
                                radio.go_to(hz)
                                if band_of(hz) not in (None, was):
                                    # The band brings back its own last mode. Data and CW are kept all
                                    # the same; voice takes the band's sideband unless one is asked for.
                                    self._band_until = time.monotonic() + 2.0
                                    if mode and mode not in ('USB', 'LSB'):
                                        self._set_mode(mode)
                            else:
                                radio.set_freq(which, hz)
                        self._answer(c, key, hz, asked=change)
                        return
                self._answer(c, key, cur or self._freq('A'))
            elif name == 'modulation':
                if int(args[0]) != 0:
                    return
                ham = TCI_TO_HAM.get(args[1].lower()) if len(args) > 1 else None
                now = self._mode()
                if len(args) > 1 and args[1].lower() in ('cw', 'am', 'nfm') \
                        and HAM_TO_TCI.get(now or '') == args[1].lower():
                    ham = now                # it is in one already: CW-L stays CW-L, FM-N stays FM-N
                if ham and radio.connected:
                    # (after a band change what is known of the mode may be from before it)
                    change = ham != now or time.monotonic() < self._band_until
                    if change:
                        self._set_mode(ham)
                    self._answer(c, 'modulation:0', args[1].lower(), asked=change)
                else:
                    self._answer(c, 'modulation:0', HAM_TO_TCI.get(now or '', 'usb'))
            elif name == 'rx_filter_band':   # rx_filter_band:0; asks, ...:0,low,high; sets
                if int(args[0]) != 0:
                    return
                width = None                 # its center can't be set: 1500 Hz is taken for it
                if len(args) > 2 and radio.connected:
                    width = self.host.set_bandwidth(abs(int(float(args[2])) - int(float(args[1]))))
                width = width or self.host.bandwidth()
                if width:
                    low = 1500 - width // 2
                    c.text(f'rx_filter_band:0,{low},{low + width};')
            elif name == 'split_enable':
                if len(args) < 2 or int(args[0]) != 0:
                    return
                want = args[1].lower() == 'true'
                is_split = bool(radio.snapshot().get('split'))
                if want != is_split and radio.connected and getattr(radio, 'can_split', True):
                    radio.set_split(want)
                self._answer(c, 'split_enable:0', yes(want), asked=want != is_split)
            elif name == 'drive':            # drive:W; or, ESDR3 style, drive:0,W;
                if args and radio.connected:
                    if len(args) > 1 and int(args[0]) != 0:
                        return
                    watts = max(MIN_POWER, min(MAX_POWER, int(float(args[-1]))))
                    self._power = watts      # the engine sends it, a slider moves fast
                    self._answer(c, 'drive', watts, asked=True)
            elif name == 'audio_samplerate':
                rate = int(args[0])
                if rate in RATES and rate != c.rate:
                    c.rate, c.rx_resampler = rate, None
                c.text(f'audio_samplerate:{c.rate};')
            elif name == 'audio_start':
                trx = int(args[0]) if args else 0
                if trx == 0:
                    c.audio = True
                    c.text('audio_start:0;')
            elif name == 'audio_stop':
                c.audio = False
                c.text('audio_stop:0;')
            elif name == 'rx_smeter':
                c.text(f'rx_smeter:0,0,{int(self.host.s_dbm())};')
            elif name == 'rx_enable':
                c.text(f'rx_enable:{args[0]},{yes(args[0] == "0")};')
            elif name == 'tune':
                c.text('tune:0,false;')      # programs tune with a tone and trx
            elif name in ('start', 'stop'):  # never turns the radio on or off
                c.text('start;' if self._ready() else 'stop;')

    # ---------- receive audio ----------
    def rx_audio(self, pcm, rate, samples):
        """From the audio engine's playback thread: one frame of received audio at `rate`, or
        None where the jitter buffer had none (the program's time base needs silence there)."""
        if not self.running or not any(c.audio for c in list(self._clients)):
            return
        self._send_rx(bytes(2 * samples) if pcm is None else pcm, rate)

    def _send_rx(self, pcm, rate):
        x = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768
        with self._lock:
            clients = [c for c in self._clients if c.audio]
        for c in clients:
            rs = c.rx_resampler
            if rs is None or rs[0] != rate:
                rs = c.rx_resampler = (rate, Resampler(rate, c.rate))
            y = np.repeat(np.clip(rs[1].process(x), -1, 1), 2).astype('<f4')
            c.frame(2, self._header(c.rate, len(y), RX_AUDIO) + y.tobytes())
            self.rx_sent = time.monotonic()

    @staticmethod
    def _header(rate, length, kind):
        return struct.pack('<16I', 0, rate, FLOAT32, 0, 0, length, kind, 2, *([0] * 8))

    # ---------- transmit ----------
    def _reset_tx(self):
        self._tx_buf = np.zeros(0, dtype=np.float32)
        self._tx_rs = None
        self._tx_asked = collections.deque()  # (samples at the link rate, when)
        self._tx_heard = self._tx_began = 0.0

    def _trx(self, c, args):
        if int(args[0]) != 0:
            return
        if len(args) > 1 and args[1].lower() == 'true':
            self._begin_tx(c)
        elif len(args) > 1:
            with self._lock:
                mine = c is self._tx
            if mine:
                self._end_tx()
        with self._lock:
            key = 'trx:0'
            value = 'true' if c is self._tx else 'false'
            c.sent[key] = value
            c.text(self._line(key, value))

    def _begin_tx(self, c):
        # Programs set the mode and key at once. Let the radio confirm the mode
        # first, for a moment, so that it isn't keyed half way through.
        until = time.monotonic() + 0.3
        while time.monotonic() < until:
            with self._lock:
                asked = self._hold.get('modulation:0')
            mode = self.radio.snapshot().get('mode') or ''
            if not asked or HAM_TO_TCI.get(mode) == asked[0]:
                break
            time.sleep(0.01)
        with self._lock:
            if self._tx is not None or not self.radio.connected:
                return
            if self.radio.snapshot().get('ptt'):
                self.log('TCI: transmit refused, the radio is already keyed')
                return
            if self.host.operator_keying():
                self.log('TCI: transmit refused, the panel is keying (PTT, Tune or CW)')
                return
            if c.audio:
                why = self.host.tx_begin()
                if why:
                    self.log(f'TCI: transmit refused, {why}')
                    return
            self._reset_tx()
            self._hold.pop('trx:0', None)
            self._tx, self._tx_audio = c, c.audio
            self.link_rate, self.frame = int(self.host.rate), int(self.host.frame)
            self._tx_rs = Resampler(c.rate, self.link_rate)
            self._tx_heard = self._tx_began = time.monotonic()
        self.radio.set_ptt(True)

    def _end_tx(self, why=''):
        with self._lock:
            if self._tx is None:
                return
            self._tx = None
            audio, self._tx_audio = self._tx_audio, False
            # the radio's own report of receive is a little behind
            self._hold['trx:0'] = ('false', time.monotonic() + 2.0)
        self.radio.set_ptt(False)
        if audio:
            self.host.tx_end()               # the microphone path comes back, and the queue is emptied
        self._reset_tx()
        # and once more shortly, to be sure, as the panel's own PTT does
        # (but not if the operator is keying by then, or it would cut that off)
        threading.Timer(0.2, lambda: None if self._tx or self.host.operator_keying()
                        else self.radio.set_ptt(False)).start()
        if why:
            self.log(f'TCI: transmit stopped, {why}')

    def _on_binary(self, c, m):
        if len(m) < 64:
            return
        w = struct.unpack('<16I', m[:64])
        fmt, length, kind = w[2], w[5], w[6]
        if kind != TX_AUDIO:
            return
        data = m[64:]
        if fmt == FLOAT32:                   # only `length` samples are audio
            x = np.frombuffer(data[:min(len(data) // 4, length) * 4], '<f4')
        elif fmt == INT16:
            x = np.frombuffer(data[:min(len(data) // 2, length) * 2], '<i2') / 32768
        else:
            return
        with self._lock:
            if c is not self._tx or not self._tx_audio:
                return
            if self._tx_asked:
                self._tx_asked.popleft()
            self._tx_heard = time.monotonic()
            left = np.nan_to_num(np.asarray(x[0::2], dtype=np.float32))
            y = self._tx_rs.process(left) * self.level
            self._tx_buf = np.concatenate([self._tx_buf, y])
            while len(self._tx_buf) >= self.frame:
                block, self._tx_buf = self._tx_buf[:self.frame], self._tx_buf[self.frame:]
                self.host.tx_push(np.clip(block * 32767, -32767, 32767).astype('<i2').tobytes())

    def _engine(self):
        """Every 10 ms: keep transmit audio in hand, watch for trouble, and tell
        the programs what has changed at the radio."""
        next_tell = 0.0
        while self.running:
            time.sleep(0.01)
            try:
                now = time.monotonic()
                stop = None
                with self._lock:
                    c = self._tx
                    if c is not None:
                        s = self.radio.snapshot()
                        if not self.radio.connected:
                            stop = 'the radio connection was lost'
                        elif now - self._tx_began > self.KEY_GRACE and s.get('ptt') is False:
                            stop = 'the radio is not transmitting (or the panel unkeyed it)'
                        elif now - self._tx_began > self.MAX_TX:
                            stop = 'it was too long'
                        elif self._tx_audio and not self.host.tx_ok():
                            stop = 'the panel\'s audio stopped'
                        elif self._tx_audio and now - self._tx_heard > self.STALL:
                            stop = 'the program stopped sending audio'
                        elif self._tx_audio:
                            self._ask(c, now)
                if stop:
                    self._end_tx(stop)
                with self._lock:
                    if self._power is not None and now >= self._power_next:
                        watts, self._power = self._power, None
                        self._power_next = now + self.POWER_GAP
                        if self.radio.connected:
                            self.radio.set_power(watts)
                if now >= next_tell:
                    next_tell = now + 0.05
                    connected = self._ready()
                    with self._lock:
                        for cl in self._clients:
                            self._tell(cl)
                            if self._was_connected not in (None, connected):
                                cl.text('start;' if connected else 'stop;')
                        self._was_connected = connected
            except Exception as e:
                self.log(f'TCI error (continuing): {e!r}')

    def _ask(self, c, now):
        """Ask for audio until about LEAD_S is in hand. With 10 ms frames and a 10 ms engine tick,
        asking for one frame per tick would only ever keep pace; asking until the lead is full
        catches up after a late tick."""
        while self._tx_asked and now - self._tx_asked[0][1] > self.ASK_TIMEOUT:
            self._tx_asked.popleft()
        have = (self.host.tx_backlog() * self.frame + len(self._tx_buf)
                + sum(n for n, _ in self._tx_asked))
        for _ in range(12):
            if self.LEAD_S * self.link_rate - have < self.frame:
                return
            self._tx_asked.append((self.frame, now))
            have += self.frame
            c.frame(2, self._header(c.rate, 2 * self.frame * c.rate // self.link_rate, TX_CHRONO))


class RadioRef:
    """The panel's radio, looked up each time it is used: the panel makes a new radio object when
    the connection type changes, and the TCI server must always talk to the current one."""

    def __init__(self, panel):
        self._panel = panel

    def __getattr__(self, name):
        return getattr(self._panel.radio, name)


class TciHost:
    """What ft991tci.py needs from the panel's audio engine and meters. Its methods run on the
    TCI server's own threads, so nothing here touches Qt: it uses the audio Node and values that
    the panel's own tick stores. The panel (p) has: audio_node, radio, tci_meter, s_meter_dbm(), logq, ptt_down,
    tune_deadline, nr_cal and cw_window. A microphone is not needed: the audio is the program's."""

    def __init__(self, panel):
        self.p = panel

    def _node(self):
        return self.p.audio_node

    @property
    def rate(self):
        n = self._node()
        return int(n.args.rate) if n is not None else 48000

    @property
    def frame(self):
        n = self._node()
        return int(n.bs) if n is not None else 480

    def tx_begin(self):
        n = self._node()
        if n is None:
            return ("the panel's audio is not running (start it on the Audio tab; a local sound card is "
                    "not supported for TCI yet)")
        n.tci_flush()
        n.ext_tx = True                      # the microphone and the cable stop here
        return ""

    def tx_end(self):
        n = self._node()
        if n is not None:
            n.ext_tx = False
            n.tci_flush()

    def _bw_family(self):
        r = self.p.radio
        s = r.snapshot()
        known = r.can_bw and r.connected and s["bw_idx"] is not None and s["narrow"] is not None
        return (bw_family(s["mode"], s["data_mode"]) if known else None), s

    def bandwidth(self):
        fam, s = self._bw_family()
        return bw_hz(fam, s["narrow"], s["bw_idx"]) if fam else None

    def set_bandwidth(self, hz):
        """The nearest width that the radio has in this mode."""
        fam, s = self._bw_family()
        if fam is None:
            return None
        hz = min(bw_steps(fam), key=lambda w: abs(w - hz))
        narrow, idx = bw_plan(fam, hz, bool(s["narrow"]))
        self.p.radio.set_bandwidth(narrow, idx, narrow != bool(s["narrow"]))
        self.p.logq.put(f"TCI: bandwidth -> {hz} Hz")
        return hz

    def tx_push(self, pcm):
        n = self._node()
        if n is not None and n.ext_tx:
            n.txq.put(pcm)

    def tx_backlog(self):
        n = self._node()
        return n.txq.qsize() if n is not None else 0

    def tx_ok(self):
        return self._node() is not None

    def meters(self):
        return self.p.tci_meter

    def s_dbm(self):
        return self.p.s_meter_dbm()

    def operator_keying(self):
        p = self.p
        s = p.radio.snapshot()
        if p.ptt_down or s.get("tuning") or p.tune_deadline or p.nr_cal.active:
            return True
        kb = getattr(getattr(p, "cw_window", None), "kb", None)
        if kb is not None:
            try:
                return bool(kb.sender.recently(1.0) or kb.link.waiting)
            except Exception:
                pass
        return False
