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

"""The radio's sound: audio from the bridge on the radio's computer to the speakers, and the microphone back to it. No
Qt here. The engine is in ft991audio.py; this chooses the devices and opens and closes it."""
import array
import math
import time

import ft991audio as A
from ft991audio import (FILTER_GROUPS, HAVE_NUMPY, LATENCY_CHOICES, Node, RxAudioFilter, SpectralNR, check_args,
                        level_pct, make_args, pct_to_db)

OPUS_WIDTHS = {"narrow": "nb", "wide": "wb", "super-wide": "swb", "full": "fb"}     # as versions 1.x saved them


def audio_whole(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def filter_group(mode):
    """The kind of mode whose receive filter is used, or None."""
    return next((name for name, modes, *_rest in FILTER_GROUPS if mode in modes), None)


class AudioLink:
    """settings (a dict that is kept between runs) uses the names of versions 1.x. log may be called from any thread."""

    def __init__(self, settings, log):
        self.cfg, self.log = settings, lambda text: log("Audio: " + text)
        self.node, self.rx_filter = None, None
        self.tap = None                                  # gets what the radio sends, as it came: tap(frame or None, node)
        self.muted = bool(settings.get("audio_muted", False))
        self.mix = None                                  # adds to what is played: mix(frame, rate) gives the frame
        self.ssnr = None                                 # kept when the audio stops, with the noise that it learned
        self.mic_live, self.has_mic = False, False
        self.linked = False
        self.outputs, self.inputs = [], []               # [(index, name, sound system)]
        self.volume = audio_whole(settings.get("audio_rx_pct"), 100, 0, 200)
        self.mic_level = audio_whole(settings.get("audio_tx_pct"), 100, 0, 200)
        self._peaks = [0.0, 0.0]
        self._drops = []

    @property
    def running(self):
        return self.node is not None

    # ---- devices ----------------------------------------------------------------------------------------------
    def scan(self, again=False):
        """List the sound devices. again: also look for what was plugged in since. Nothing may be playing then."""
        self.outputs, self.inputs = [], []
        if not A.AUDIO_OK:
            return
        try:
            if again:
                A.sd._terminate()                         # the only way to make PortAudio look again
                A.sd._initialize()
            systems = A.sd.query_hostapis()
            for i, d in enumerate(A.sd.query_devices()):
                entry = (i, d["name"], systems[d["hostapi"]]["name"])
                if d["max_output_channels"] > 0:
                    self.outputs.append(entry)
                if d["max_input_channels"] > 0:
                    self.inputs.append(entry)
        except Exception as exc:
            self.log(f"could not list the sound devices: {exc}")

    def chosen(self, which):
        """What is chosen for "speakers" or "mic": [name, system], None for the system's default, or "none"."""
        saved = self.cfg.get("audio_devices")
        want = (saved if isinstance(saved, dict) else {}).get(which)
        return list(want) if isinstance(want, (list, tuple)) and len(want) == 2 else "none" if want == "none" else None

    def choose(self, which, want):
        saved = self.cfg.get("audio_devices")
        self.cfg["audio_devices"] = dict(saved if isinstance(saved, dict) else {}, **{which: want})

    def index(self, which):
        """(found, device number). The number is None for the system's default."""
        want = self.chosen(which)
        if want is None:
            return True, None
        listed = self.outputs if which == "speakers" else self.inputs
        same = [e for e in listed if e[1] == want[0]]
        exact = [e for e in same if e[2] == want[1]]
        pick = exact or (same if len(same) == 1 else [])
        return (True, pick[0][0]) if pick else (False, None)

    # ---- start and stop ------------------------------------------------------------------------------------------
    def start(self, host):
        """(True, what is running) or (False, why not)."""
        if self.running:
            return True, "already running"
        if not A.AUDIO_OK:
            return False, f"the sounddevice package is missing ({A.AUDIO_ERR}): pip install sounddevice"
        if not self.outputs:
            self.scan()
        c = self.cfg
        adv = c.get("audio_adv") if isinstance(c.get("audio_adv"), dict) else {}
        found, out_dev = self.index("speakers")
        if not found:
            return False, f"the output {self.chosen('speakers')[0]} is not there: choose another on the Audio tab"
        found, in_dev = (False, None) if self.chosen("mic") == "none" else self.index("mic")
        if not found and self.chosen("mic") != "none":
            self.log(f"the microphone {self.chosen('mic')[0]} is not there: listening only")
        latency = c.get("audio_latency")
        args = make_args(
            host=host, port=audio_whole(c.get("audio_port"), 5800, 1, 65535),
            rate=audio_whole(adv.get("rate"), 48000, 8000, 48000), frame_ms=audio_whole(adv.get("frame"), 10, 5, 60),
            jitter_ms=audio_whole(c.get("audio_jitter"), 110, 20, 1000),
            codec="opus" if c.get("audio_codec") == "opus" else "pcm",
            bitrate=audio_whole(adv.get("bitrate"), 64, 6, 510) * 1000,
            opus_bw=OPUS_WIDTHS.get(adv.get("bw"), "nb"), opus_signal=adv.get("signal", "music"),
            fec=bool(adv.get("fec", False)), loss=audio_whole(adv.get("loss"), 5, 0, 100), in_dev=in_dev, out_dev=out_dev,
            out_channels=2 if adv.get("stereo", True) else 1, pace=bool(adv.get("pace", True)),
            latency=latency if latency in LATENCY_CHOICES else "High",
            in_gain_db=-120.0, out_gain_db=pct_to_db(self.volume), rx_only=not found)
        problem = check_args(args)
        if problem:
            return False, problem
        node = Node(args, False, log=self.log)
        try:
            node.start()
        except Exception as exc:
            if not found:
                return False, f"it could not be started: {exc}"
            self.log(f"the microphone could not be opened, so listening only: {exc}")
            args.rx_only, found = True, False                 # the speakers may still work
            node = Node(args, False, log=self.log)
            try:
                node.start()
            except Exception as again:
                return False, f"it could not be started: {again}"
        self.has_mic, self.mic_live, self.linked, self._drops = bool(found), False, False, []
        if HAVE_NUMPY:
            self.rx_filter = RxAudioFilter(args.rate)
            node.rxf = self.rx_filter
            if self.ssnr is None or self.ssnr.rate != args.rate:
                self.ssnr = SpectralNR(args.rate)
            self.ssnr.muted, self.ssnr.capture = False, None
            self.set_ssnr()
            node.nr = self.ssnr
        node.raw_tap = lambda frame, n=node: self.tap(frame, n) if self.tap else None
        node.muted = self.muted
        node.mix = lambda frame: self.mix(frame, args.rate) if self.mix else frame
        self.node = node
        return True, f"{host}:{args.port}, " + ("microphone muted until PTT" if self.has_mic else "listening only")

    def stop(self):
        node, self.node, self.rx_filter = self.node, None, None
        self.mic_live = self.linked = False
        if node is not None:
            node.stop()
            self.log("stopped")

    # ---- while it runs -----------------------------------------------------------------------------------------------
    def set_volume(self, percent):
        self.volume = self.cfg["audio_rx_pct"] = audio_whole(percent, 100, 0, 200)
        if self.node is not None:
            self.node.set_gain_db("out", pct_to_db(self.volume))

    def set_muted(self, on):
        """Stop playing the radio here. TCI programs still get its sound, and SPOT and the CW sidetone are still heard."""
        self.muted = self.cfg["audio_muted"] = bool(on)
        if self.node is not None:
            self.node.muted = self.muted

    def set_mic_level(self, percent):
        self.mic_level = self.cfg["audio_tx_pct"] = audio_whole(percent, 100, 0, 200)
        self.set_mic(self.mic_live)

    def set_mic(self, live):
        """Send the microphone, or silence."""
        self.mic_live = bool(live) and self.has_mic
        if self.node is not None and self.has_mic:
            self.node.set_gain_db("in", pct_to_db(self.mic_level) if self.mic_live else -120.0)

    @property
    def nr(self):
        """The noise reduction that is at work, or None."""
        return self.ssnr if self.node is not None else None

    def set_ssnr(self, on=None, level=None):
        """Switch the noise reduction, or set its level (1 to 20)."""
        if on is not None:
            self.cfg["nr_on"] = bool(on)
        if level is not None:
            self.cfg["nr_level"] = audio_whole(level, 8, 1, 20)
        if self.ssnr is not None:
            self.ssnr.enabled = bool(self.cfg.get("nr_on", False))
            self.ssnr.set_level(audio_whole(self.cfg.get("nr_level"), 8, 1, 20))

    def set_jitter(self, ms):
        self.cfg["audio_jitter"] = str(audio_whole(ms, 110, 20, 1000))
        if self.node is not None:
            self.node.set_jitter_ms(int(self.cfg["audio_jitter"]))

    def filter_settings(self, group):
        """(on, low cut, high cut) for a kind of mode: what was saved, or its usual values."""
        usual = next(g for g in FILTER_GROUPS if g[0] == group)
        saved = self.cfg.get("rx_filters")
        v = saved.get(group) if isinstance(saved, dict) else None
        v = v if isinstance(v, dict) else {}
        (on, low, high), lows, highs = usual[2:]
        return bool(v.get("on", on)), audio_whole(v.get("low"), low, *lows), audio_whole(v.get("high"), high, *highs)

    def keep_filter(self, group, on, low, high):
        saved = self.cfg.get("rx_filters")
        self.cfg["rx_filters"] = dict(saved if isinstance(saved, dict) else {},
                                      **{group: dict(on=bool(on), low=int(low), high=int(high))})

    def follow_mode(self, mode):
        """Use the receive filter of the radio's mode."""
        if self.rx_filter is not None:
            group = filter_group(mode)
            on, low, high = self.filter_settings(group) if group else (False, 0, 0)
            self.rx_filter.set_band(low, high, on)

    def levels(self):
        """(received, microphone) from 0 to 1, falling slowly, for the meters."""
        node = self.node
        if node is None:
            self._peaks = [0.0, 0.0]
            return 0.0, 0.0
        now, node.out_peak, node.in_peak = (node.out_peak, node.in_peak), 0, 0
        self._peaks = [max(level_pct(p), old - 0.06) for p, old in zip(now, self._peaks)]
        return tuple(self._peaks)

    def report(self):
        """Once a second: (linked, a line for the Audio tab)."""
        node = self.node
        if node is None:
            return False, "The audio is not running."
        st, now = node.stats(), time.monotonic()
        if st["linked"] != self.linked:
            self.linked = st["linked"]
            self.log("the bridge answers" if self.linked else "nothing comes from the bridge any more")
        self._drops = [d for d in self._drops if now - d[0] < 60] + [(now, st["underruns"])]
        if not self.linked:
            return False, ("Nothing comes from the bridge. Is audio-bridge.py running on the radio's computer, with the "
                           "same codec? It serves one panel at a time: is another one open?")
        text = (f"Receiving. Queue {st['buf'] * node.args.frame_ms} of {node.args.jitter_ms} ms; dropouts in the last "
                f"minute: {st['underruns'] - self._drops[0][1]}; packets lost: {st['lost']} of {st['rx'] + st['lost']}.")
        return True, text + ("" if self.has_mic else " Listening only.")


def play_test_tone(device):
    """A second of 1 kHz on an output. Returns what must be called to close it, after the tone. Raises on failure."""
    wave = [int(8000 * math.sin(2 * math.pi * i / 48)) for i in range(48)]
    state = {"n": 0}
    last = None
    for channels in (2, 1):
        def play(out, frames, _time, _status, ch=channels):
            n, state["n"] = state["n"], state["n"] + frames
            loud = n < 48000
            out[:] = array.array("h", [wave[(n + i) % 48] if loud else 0 for i in range(frames)
                                       for _c in range(ch)]).tobytes()
        try:
            stream = A.sd.RawOutputStream(device=device, samplerate=48000, channels=channels, dtype="int16", callback=play)
            stream.start()
            return lambda: (stream.stop(), stream.close())
        except Exception as exc:
            last = exc
    raise last
