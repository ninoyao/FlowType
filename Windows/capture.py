"""On-demand input, 10 ms RMS windows and ordered in-memory WAV segments."""
import io
import math
import queue
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress

import numpy as np
import sounddevice as sd
import soxr


_tones = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tones")


def _inputs():
    # WASAPI shared mode exposes full endpoint names, including non-ASCII names.
    host = next(h for h in sd.query_hostapis() if h["name"] == "Windows WASAPI")
    return [sd.query_devices(i) for i in host["devices"] if sd.query_devices(i)["max_input_channels"]]


def microphones():
    try:
        return list(dict.fromkeys(d["name"] for d in _inputs()))
    except (sd.PortAudioError, StopIteration, ValueError):
        return []


def cue(volume, start=True):
    # sd.play returns before playback finishes, but opening the output device
    # can still stall input processing or the hand-off of the last ASR segment.
    _tones.submit(_play, volume, start)


def _play(volume, start):
    """Short, enveloped two-note sound. A missing speaker must never block input."""
    with suppress(sd.PortAudioError, ValueError, OSError):
        rate = int(sd.query_devices(kind="output")["default_samplerate"])
        t = np.arange(round(.07 * rate), dtype=np.float32) / rate
        notes = [np.sin(2 * np.pi * f * t) * np.sin(np.pi * t / .07) ** 2 for f in (660, 880)]
        sd.play(np.concatenate(notes if start else notes[::-1]) * (.2 * volume), rate)


@contextmanager
def _mute():
    import comtypes
    from pycaw.pycaw import AudioUtilities

    endpoint = None
    comtypes.CoInitialize()
    try:
        with suppress(Exception):
            device = AudioUtilities.GetSpeakers().EndpointVolume
            if not device.GetMute():
                device.SetMute(1, None)
                endpoint = device
        yield
    finally:
        if endpoint is not None:
            with suppress(Exception):
                if endpoint.GetMute():
                    endpoint.SetMute(0, None)
        comtypes.CoUninitialize()


def _wav(pcm):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        stream.writeframes(pcm)
    return out.getvalue()


def _tail_seconds(config):
    seconds = config["tail_seconds"]
    return min(3, max(0, seconds)) if math.isfinite(seconds) else .3


class Segments:
    """App/Audio.swift DictationTake, created only for a confirmed trigger."""

    def __init__(self):
        self.index = 0
        self.level = 0.
        self.remaining = None
        self._reset_segment()

    def _reset_segment(self):
        self.pcm = bytearray()
        self.quiet = 0
        self.voiced = self.audible = False
        self.partial = np.empty(0, dtype=np.float32)

    @property
    def has_samples(self):
        return self.audible or self.index > 0

    @property
    def split(self):
        return (self.remaining is None and self.voiced
                and len(self.pcm) >= 88_000 * 2 and self.quiet >= 5_600)

    def finish(self, config):
        self.silence = min(1000, max(0, config["silence_ms"])) * 16
        self.remaining = int(_tail_seconds(config) * 16000)
        # Pre-stop samples stay in the WAV but cannot count toward tail silence.
        self.quiet = 0
        self.partial = np.empty(0, dtype=np.float32)

    def feed(self, samples):
        if self.remaining is not None:
            samples = samples[:self.remaining]
            self.remaining -= len(samples)
        if not len(samples):
            return
        samples = np.clip(np.nan_to_num(samples, posinf=0., neginf=0.), -1, 1)
        prior = len(self.partial)
        joined = np.concatenate((self.partial, samples))
        end = len(joined) // 160 * 160
        self.partial = joined[end:].copy()
        for i, frame in enumerate(joined[:end].reshape(-1, 160), 1):
            rms = math.sqrt(float(frame @ frame) / 160)
            self.level = min(1., max(0., (20 * math.log10(max(rms, .00001)) + 55) / 45))
            if rms < .005:
                self.quiet += 160
                if self.remaining is not None and self.silence and self.quiet >= self.silence:
                    self.remaining = 0
                    samples = samples[:i * 160 - prior]
                    self.partial = np.empty(0, dtype=np.float32)
                    break
            else:
                self.voiced = True
                self.quiet = 0

        pcm = (samples * 32767).astype("<i2")
        if not self.audible and np.any(np.abs(pcm) >= 12):
            self.audible = True
        self.pcm.extend(pcm.tobytes())

    def pop(self, final=False):
        # A silent remainder after a cut is only a completion marker.
        empty = final and self.index > 0 and not self.audible
        result = _wav(b"" if empty else self.pcm)
        self._reset_segment()
        self.index += 1
        return result


def _open(name, callback):
    try:
        inputs = _inputs()
    except (sd.PortAudioError, StopIteration):
        inputs = []
    devices = [d for d in inputs if d["name"] == name]
    # Let PortAudio try the default input if a previously chosen device disappeared.
    for selected in [*devices, None]:
        d = selected if selected is not None else sd.query_devices(kind="input")
        rate = int(d["default_samplerate"])
        try:
            stream = sd.InputStream(device=d["index"], samplerate=rate, channels=1,
                                    blocksize=rate // 100, dtype="float32", callback=callback)
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            return stream, rate
        except sd.PortAudioError:
            continue
    raise OSError("Microphone unavailable")


class Recorder:
    """One recorder per take. Run on a serial worker so streams never overlap."""
    def __init__(self, take):
        self.take = take
        self.stop = threading.Event()
        self.active = False
        self.level = 0.

    def run(self, ready, segment):
        cfg = self.take.cfg
        tail = _tail_seconds(cfg)
        cancelled = self.take.cancelled
        frames = queue.Queue(maxsize=200)
        overflow = threading.Event()

        def audio(data, count, timing, status):
            try:
                if status.input_overflow:
                    overflow.set()
                frames.put_nowait((time.monotonic(), data[:, 0].copy()))
            except queue.Full:
                overflow.set()

        if cancelled.is_set():
            return
        stream, rate = _open(cfg.get("microphone", ""), audio)
        self.active = True
        parts = Segments()
        mute = None
        first = None
        try:
            converter = soxr.ResampleStream(rate, 16000, 1, quality="LQ")
            pending = None

            def feed(samples):
                parts.feed(samples)
                self.level = parts.level
                if parts.split and not cancelled.is_set():
                    segment(parts.pop())

            def consume(samples):
                nonlocal pending
                if pending is not None:
                    # The converter may still be holding samples captured
                    # before key-up. They must not count against the tail.
                    n = min(pending, len(samples))
                    feed(samples[:n])
                    samples = samples[n:]
                    pending -= n
                    if not pending:
                        parts.finish(cfg)
                        pending = None
                feed(samples)

            last_frame = time.monotonic()
            while not cancelled.is_set():
                now = time.monotonic()
                if overflow.is_set() or not stream.active:
                    raise OSError("Input interrupted")
                if parts.remaining == 0:
                    break
                # Even a zero tail must drain already queued input. Poll so
                # cancellation doesn't wait two seconds on a stalled device.
                timeout = .025
                if self.stop.is_set():
                    timeout = min(timeout, max(0, self.take.stopped + tail - now))
                try:
                    captured, data = frames.get(timeout=timeout)
                except queue.Empty:
                    if self.stop.is_set() and time.monotonic() >= self.take.stopped + tail:
                        break
                    if now - last_frame > 2:
                        raise OSError("Input stalled")
                    continue
                last_frame = now
                if cancelled.is_set():
                    return
                if self.stop.is_set() and captured > self.take.stopped:
                    if captured > self.take.stopped + tail:
                        break
                    if parts.remaining is None and pending is None:
                        pending = round(converter.delay())
                if first is None:
                    first = now
                    ready()
                    if cfg["sound"] and not self.stop.is_set():
                        cue(cfg["sound_volume"])
                if cfg["mute"] and mute is None and not self.stop.is_set() and (not cfg["sound"] or now - first > .2):
                    context = _mute()
                    context.__enter__()
                    mute = context
                consume(converter.resample_chunk(data))
            # Flush the resampler's delayed audio, including with a zero tail.
            if not cancelled.is_set():
                consume(converter.resample_chunk(np.empty(0, dtype=np.float32), last=True))
        finally:
            self.active = False
            if mute:
                mute.__exit__(None, None, None)
            stream.close()
        if not cancelled.is_set():
            if first is not None and cfg["sound"]:
                cue(cfg["sound_volume"], start=False)
            if first is None:
                return None
            return parts.pop(final=True) if parts.has_samples else _wav(b"")
