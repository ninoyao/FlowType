"""Synthetic 16 kHz audio and fake input streams. Never open devices."""
import io
import threading
import time
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import soxr

from capture import Recorder, Segments


def tone(ms, level=.08):
    t = np.arange(16 * ms) / 16000
    return (level * np.sin(2 * np.pi * 300 * t)).astype("float32")


def silence(ms):
    return np.zeros(ms * 16, dtype="float32")


def pcm(wav):
    with wave.open(io.BytesIO(wav)) as reader:
        assert reader.getparams()[:3] == (1, 2, 16000)
        return reader.readframes(reader.getnframes())


class Pauses(unittest.TestCase):
    def test_requires_voice_duration_and_350_ms_of_silence(self):
        parts = Segments()
        parts.feed(silence(6500))
        self.assertFalse(parts.split)
        self.assertFalse(parts.has_samples)

        parts = Segments()
        parts.feed(tone(5140))
        parts.feed(silence(350))
        self.assertFalse(parts.split)
        parts.feed(silence(10))
        self.assertTrue(parts.split)
        self.assertEqual(len(pcm(parts.pop())), 88_000 * 2)
        self.assertEqual(parts.index, 1)
        self.assertFalse(parts.split)
        self.assertFalse(parts.voiced)
        self.assertFalse(parts.audible)
        self.assertTrue(parts.has_samples)
        self.assertEqual(parts.quiet, 0)
        self.assertEqual(len(parts.partial), 0)

        parts.feed(np.full(96_000, -.5, dtype="float32"))
        parts.feed(np.zeros(5599, dtype="float32"))
        self.assertFalse(parts.split)
        parts.feed(np.zeros(1, dtype="float32"))
        self.assertTrue(parts.split)
        second = pcm(parts.pop())
        self.assertEqual(len(second), (96_000 + 5_600) * 2)
        self.assertEqual(second[:2], bytes([1, 192]))
        self.assertEqual(parts.index, 2)

    def test_uninterrupted_speech_is_not_split_by_elapsed_time(self):
        samples = tone(24000)
        for at in (10100, 20250):
            samples[at * 16:(at + 100) * 16] = 0
        parts = Segments()
        for start in range(0, len(samples), 1037):
            parts.feed(samples[start:start + 1037])
            self.assertFalse(parts.split)
        self.assertEqual(pcm(parts.pop(final=True)), (samples * 32767).astype("<i2").tobytes())

    def test_fixed_rms_and_complete_block_at_cut(self):
        parts = Segments()
        parts.feed(np.full(88_000, .0049, dtype="float32"))
        self.assertTrue(parts.audible)
        self.assertFalse(parts.voiced)
        self.assertFalse(parts.split)
        parts.feed(np.full(160, .0051, dtype="float32"))
        self.assertTrue(parts.voiced)
        self.assertEqual(parts.quiet, 0)
        parts.feed(np.zeros(5639, dtype="float32"))
        self.assertTrue(parts.split)
        self.assertEqual(len(pcm(parts.pop())), (88_000 + 160 + 5639) * 2)
        self.assertEqual(len(parts.partial), 0)

    def test_only_digital_silence_after_a_cut_is_an_empty_marker(self):
        for value in (0, 11, -11, 12, -12):
            with self.subTest(value=value):
                parts = Segments()
                parts.feed(tone(5500))
                parts.feed(silence(350))
                self.assertTrue(parts.split)
                parts.pop()
                parts.finish({"silence_ms": 50, "tail_seconds": .3})
                tail = silence(50)
                tail[-1] = value / 32767
                parts.feed(tail)
                self.assertEqual(parts.audible, abs(value) >= 12)
                self.assertEqual(len(parts.pop(final=True)), 44 + (1600 if abs(value) >= 12 else 0))

    def test_tail_bounds_match_original_preferences(self):
        parts = Segments()
        parts.finish({"silence_ms": 4000, "tail_seconds": 18})
        self.assertEqual(parts.silence, 16000)
        self.assertEqual(parts.remaining, 48000)

    def test_tail_restarts_silence_after_speech_and_caps_oversized_blocks(self):
        parts = Segments()
        parts.feed(tone(20))
        parts.feed(silence(109))
        parts.finish({"silence_ms": 50, "tail_seconds": .3})
        parts.feed(silence(40))
        parts.feed(tone(10))
        parts.feed(np.zeros(799, dtype="float32"))
        self.assertGreater(parts.remaining, 0)
        parts.feed(np.full(513, 0., dtype="float32"))
        self.assertEqual(parts.remaining, 0)
        self.assertEqual(len(pcm(parts.pop(final=True))), (20 + 109 + 40 + 10 + 50) * 32)

    def test_no_split_while_stopping_and_no_input_beyond_tail(self):
        parts = Segments()
        parts.feed(tone(6000))
        parts.finish({"silence_ms": 0, "tail_seconds": .5})
        parts.feed(silence(400))
        self.assertFalse(parts.split)
        parts.feed(tone(250))
        self.assertEqual(parts.remaining, 0)
        self.assertEqual(len(pcm(parts.pop(final=True))), 6500 * 32)

        parts = Segments()
        parts.feed(np.array([np.nan, np.inf, -np.inf], dtype="float32"))
        parts.finish({"silence_ms": 50, "tail_seconds": 0})
        parts.feed(tone(30))
        self.assertFalse(parts.has_samples)
        self.assertEqual(pcm(parts.pop(final=True)), bytes(6))

    def test_recorder_submits_only_complete_segments_in_order(self):
        cfg = {"sound": False, "mute": False, "silence_ms": 0, "tail_seconds": 0}
        take = SimpleNamespace(cfg=cfg, cancelled=threading.Event())
        rec = Recorder(take)
        committed = []
        blocks = [tone(1400), tone(1600), silence(220), tone(2600), silence(350),
                  tone(12000), silence(350), tone(150)]

        class Stream:
            @property
            def active(self):
                take.stopped = time.monotonic()
                rec.stop.set()
                return True

            def close(self):
                pass

        def fake_open(name, callback):
            for block in blocks:
                callback(block[:, None], len(block), None, SimpleNamespace(input_overflow=False))
            return Stream(), 16000

        with patch("capture._open", fake_open):
            last = rec.run(lambda: None, committed.append)
        self.assertEqual([len(pcm(item)) // 32 for item in committed], [6170, 12350])
        self.assertEqual(len(pcm(last)), 150 * 32)
        self.assertEqual(b"".join(map(pcm, [*committed, last])), (np.concatenate(blocks) * 32767).astype("<i2").tobytes())


class StopTiming(unittest.TestCase):
    def capture(self, rate, tail, sound=False):
        cfg = {"sound": sound, "sound_volume": .1, "mute": False, "silence_ms": 0, "tail_seconds": tail}
        take = SimpleNamespace(cfg=cfg, cancelled=threading.Event())
        rec = Recorder(take)
        stream = Mock(active=True)
        clock = Mock()
        status = SimpleNamespace(input_overflow=False)
        # A non-round number of input blocks leaves data in the resampler.
        n = rate // 100
        samples = np.sin(2 * np.pi * 300 * np.arange(n * 97) / rate).astype("float32") * .08

        def fake_open(name, callback):
            clock.monotonic.return_value = 1.
            for block in samples.reshape(-1, n, 1):
                callback(block, n, None, status)
            take.stopped = 1.001
            rec.stop.set()
            clock.monotonic.return_value = 1.01
            for _ in range(20):
                callback(np.zeros((n, 1), dtype="float32"), n, None, status)
            return stream, rate

        with patch("capture._open", fake_open), patch("capture.time", clock):
            result = rec.run(lambda: None, self.fail)
        stream.close.assert_called_once()
        self.assertFalse(rec.active)
        return samples, pcm(result)

    def test_zero_tail_drains_all_pre_stop_input(self):
        for rate in (44100, 48000):
            with self.subTest(rate=rate):
                samples, data = self.capture(rate, 0)
                converter = soxr.ResampleStream(rate, 16000, 1, quality="LQ")
                output = converter.resample_chunk(samples, last=True)
                self.assertEqual(data, (output * 32767).astype("<i2").tobytes())

    def test_resampler_delay_does_not_consume_tail_budget(self):
        for rate in (44100, 48000):
            _, data = self.capture(rate, .05)
            self.assertEqual(len(data), (970 + 50) * 32)

    def test_slow_output_device_does_not_delay_final_segment(self):
        release = threading.Event()
        started = threading.Event()
        finished = threading.Event()

        def play(volume, start):
            started.set()
            release.wait(2)
            finished.set()

        with patch("capture._play", side_effect=play) as output:
            try:
                self.capture(48000, 0, sound=True)
                self.assertTrue(started.wait(1))
                self.assertFalse(finished.is_set())
                output.assert_called_once_with(.1, False)
            finally:
                release.set()
