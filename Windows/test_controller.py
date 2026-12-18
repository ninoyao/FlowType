"""Offscreen lifecycle and audio tests. Do not access the user's desktop or microphone."""
import io
import ctypes
import threading
import time
import unittest
import wave
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock

import numpy as np
import win32con as vk
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QSystemTrayIcon

from backend import Take, join, limited
from capture import Recorder, Segments
from controller import Controller, review_due
from hotkeys import Gesture
import storage as store


class Contracts(unittest.TestCase):
    def test_atomic_save_retries_sharing_conflicts_and_cleans_up(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", root))
        store.write("keys.json", {"test": "old"})
        conflict = PermissionError()
        conflict.winerror = 5
        replace = store.os.replace

        def busy_once(src, dest):
            if rename.call_count == 1:
                raise conflict
            replace(src, dest)

        with patch("storage.os.replace", side_effect=busy_once) as rename:
            store.write("keys.json", {"test": "new"})
        self.assertEqual(rename.call_count, 2)
        with patch("storage.os.replace", side_effect=conflict), self.assertRaises(PermissionError):
            store.write("keys.json", {"test": "third"})
        self.assertEqual(store.read("keys.json"), {"test": "new"})
        self.assertEqual(list(root.iterdir()), [root / "keys.json"])

    def test_tap_chords_and_hold(self):
        gesture = Gesture()
        gesture.event("down", 1, False)
        gesture.event("shift", 1.1, False)
        self.assertEqual(gesture.event("up", 1.3, False), "translate")
        gesture.event("down", 2, False)
        gesture.event("interrupt", 2.1, False)
        self.assertIsNone(gesture.event("up", 2.3, False))
        gesture.event("down", 3, False)
        self.assertIsNone(gesture.event("up", 3.61, False))
        gesture.event("down", 4, True)
        self.assertIsNone(gesture.event("timer", 4.31, True))
        self.assertEqual(gesture.event("timer", 4.33, True), "toggle")
        gesture.event("interrupt", 4.5, True)
        self.assertEqual(gesture.event("up", 5, True), "release")
        self.assertIsNone(gesture.event("up", 6, True))

    def test_pause_and_tail(self):
        parts = Segments()
        parts.feed(np.full(83040, .1, dtype="float32"))
        parts.feed(np.zeros(5440, dtype="float32"))
        self.assertFalse(parts.split)
        parts.feed(np.zeros(160, dtype="float32"))
        self.assertTrue(parts.split)
        with wave.open(io.BytesIO(parts.pop())) as wav:
            self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 88640))
        parts.feed(np.zeros(1600, dtype="float32"))
        parts.finish(store.DEFAULTS)
        parts.feed(np.zeros(640, dtype="float32"))
        self.assertGreater(parts.remaining, 0)
        parts.feed(np.zeros(160, dtype="float32"))
        self.assertEqual(parts.remaining, 0)
        parts.finish({"silence_ms": 0, "tail_seconds": .2})
        parts.feed(np.zeros(1600, dtype="float32"))
        self.assertEqual(parts.remaining, 1600)

    def test_resample_and_close_on_cancel(self):
        take = Take(store.DEFAULTS | {"sound": False})
        rec = Recorder(take)
        stream = Mock(active=True)

        def fake_open(name, callback):
            for _ in range(10):
                callback(np.zeros((480, 1), dtype="float32"), 480, None, Mock(input_overflow=False))
            return stream, 48000
        with patch("capture._open", fake_open):
            rec.run(take.cancelled.set, self.fail)
        self.assertFalse(rec.active)
        stream.close.assert_called_once()

    def test_context_limit_and_join(self):
        self.assertEqual(join(["明天", " review ", "API.", "", "OK"]), "明天review API. OK")
        text = "a" * 800 + "b"
        ctx = dict(style="developer", before=text, app=text, title=text, ocr=text, unknown=text)
        self.assertEqual(limited(ctx, store.DEFAULTS, False),
                         dict(style="developer", app=text[:60], title=text[:120], before=text[-480:]))
        self.assertEqual(limited(ctx, store.DEFAULTS | {"polish_level": "raw"}, False),
                         {"style": "general"})

    def test_review_at_0315_and_catchup(self):
        now = datetime(2026, 12, 12, 3, 14)
        self.assertFalse(review_due(now, now.timestamp()))
        self.assertTrue(review_due(now.replace(minute=15), now.timestamp()))
        self.assertTrue(review_due(now.replace(hour=21), now.timestamp()))


class Lifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test-controller", "-platform", "offscreen"])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(store, ROOT=root, SUPPORT=root))
        store.setup()
        store.write("config.json", store.DEFAULTS | {"provider": "off", "sound": False})
        self.enterContext(patch("backend.ASR.warm"))
        self.decode = self.enterContext(patch("backend.ASR.decode", return_value=("Good morning", 12)))
        self.copy = self.enterContext(patch("controller.copy_text", return_value=True))
        self.target = self.enterContext(patch("controller.Target.capture")).return_value
        self.target.context.return_value = {"style": "chat"}

        def deliver(text, cfg):
            self.target.inserted_at = time.monotonic()
            return "inserted"

        def audio(rec, ready, segment):
            ready()
            segment(b"1" * 32044)
            rec.stop.wait(2)
            return b"2" * 32044
        self.target.paste.side_effect = deliver
        self.capture_run = Recorder.run
        self.enterContext(patch("capture._open", side_effect=AssertionError("Unexpected device access")))
        self.enterContext(patch.object(Recorder, "run", audio))
        self.controller = Controller(self.app, desktop=False)
        self.addCleanup(self.controller.close)
        self.wait(lambda: self.controller.ready and self.controller.last_health)

    def wait(self, condition):
        until = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), until, self.controller.phase)
            self.app.processEvents()
            time.sleep(.005)

    def history(self):
        with store.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM history")]

    def test_waveform_click_opens_menu_then_home(self):
        c = self.controller
        self.addCleanup(c.hub.close)
        self.addCleanup(c.menu.hide)
        self.assertIs(c.tray.contextMenu(), c.menu)
        c.tray.activated.emit(QSystemTrayIcon.Trigger)
        self.assertFalse(c.menu.isVisible())
        self.assertEqual(c.tray_click.interval(), self.app.doubleClickInterval())
        self.wait(c.menu.isVisible)
        self.assertFalse(c.hub.isVisible())
        first = c.menu.actions()[0]
        self.assertEqual(first.text(), c.t("Open FlowType", "打开 FlowType"))
        c.menu.hide()
        first.trigger()
        self.wait(c.hub.isVisible)
        self.assertEqual(c.hub.page, "home")
        self.assertTrue(c.hub.pool.waitForDone(5000))
        c.hub.close()
        c.tray.activated.emit(QSystemTrayIcon.Trigger)
        self.wait(c.menu.isVisible)
        c.menu.hide()
        c.menu.actions()[0].trigger()
        self.wait(c.hub.isVisible)
        self.assertTrue(c.hub.pool.waitForDone(5000))
        self.assertIsNone(c.take)

    def test_tray_double_click_opens_window_without_delayed_menu(self):
        c = self.controller
        self.addCleanup(c.hub.close)
        self.addCleanup(c.menu.hide)
        shown = Mock()
        c.menu.aboutToShow.connect(shown)
        c.tray.activated.emit(QSystemTrayIcon.Trigger)
        self.assertTrue(c.tray_click.isActive())
        c.tray.activated.emit(QSystemTrayIcon.DoubleClick)
        self.assertFalse(c.tray_click.isActive())
        self.assertTrue(c.hub.isVisible())
        self.assertEqual(c.hub.page, "home")
        QTest.qWait(self.app.doubleClickInterval() + 50)
        shown.assert_not_called()
        self.assertFalse(c.menu.isVisible())
        self.assertIsNone(c.take)
        self.assertTrue(c.hub.pool.waitForDone(5000))

    def test_tray_context_menu_and_shutdown_cancel_single_click(self):
        c = self.controller
        c.tray.activated.emit(QSystemTrayIcon.Trigger)
        c.tray.activated.emit(QSystemTrayIcon.Context)
        self.assertFalse(c.tray_click.isActive())
        self.assertFalse(c.hub.isVisible())
        c.tray.activated.emit(QSystemTrayIcon.Trigger)
        c.close()
        self.assertFalse(c.tray_click.isActive())

    def test_open_from_tray_restores_minimized_settings_draft(self):
        c = self.controller
        self.addCleanup(c.hub.close)
        self.enterContext(patch("capture.microphones", return_value=[]))
        c.hub.open_page("settings")
        c.hub.editor.quick.setText("Test word")
        c.hub.showMinimized()
        c.populate()
        c.menu.actions()[0].trigger()
        self.wait(lambda: not c.hub.isMinimized())
        self.assertTrue(c.hub.isVisible())
        self.assertEqual(c.hub.editor.quick.text(), "Test word")
        c.hub.showMinimized()
        c.tray.activated.emit(QSystemTrayIcon.DoubleClick)
        self.assertFalse(c.hub.isMinimized())
        self.assertEqual(c.hub.editor.quick.text(), "Test word")
        self.assertEqual(store.settings()["vocabulary"], [])

    def start_stream(self, device="cuda"):
        # Exercise Recorder and the real segmented capture path. Only the device
        # callback and ASR worker are synthetic.
        self.stream = None

        def fake_open(name, callback):
            self.stream = callback
            return Mock(active=True), 16000

        self.enterContext(patch("capture._open", fake_open))
        self.enterContext(patch.object(Recorder, "run", self.capture_run))
        c = self.controller
        c.cfg["tail_seconds"] = 0
        c.asr.device = device
        c.start()
        self.wait(lambda: self.stream and c.take.target.done())
        return c

    def feed(self, ms, level=.1):
        samples = np.full((16 * ms, 1), level, dtype="float32")
        self.stream(samples, len(samples), None, Mock(input_overflow=False))

    def idle_gpu(self):
        c = self.controller
        c.asr.device = "cuda"
        c.asr.park = Mock(return_value=True)
        c.asr.warm.reset_mock()
        c.setting("gpu_idle_minutes", 5)
        self.assertTrue(c.gpu_timer.isActive())
        self.assertEqual(c.gpu_timer.interval(), 300_000)
        c.gpu_timer.start(1)
        return c

    def test_idle_only_on_cuda_and_between_dictations(self):
        c = self.controller
        c.asr.device = "cpu"
        c.asr.park = Mock()
        c.setting("gpu_idle_minutes", 5)
        self.assertFalse(c.gpu_timer.isActive())
        c.asr.device = "cuda"
        for value in (0, 7, "10"):
            c.setting("gpu_idle_minutes", value)
            c.park_gpu()
            self.assertFalse(c.gpu_timer.isActive())
        for minutes, interval in ((30, 1_800_000), (60, 3_600_000), (10, 600_000)):
            c.setting("gpu_idle_minutes", minutes)
            self.assertTrue(c.gpu_timer.isActive())
            self.assertEqual(c.gpu_timer.interval(), interval)
        self.start_stream()
        self.assertFalse(c.gpu_timer.isActive())
        c.setting("gpu_idle_minutes", 20)
        c.park_gpu()
        c.asr.park.assert_not_called()
        self.assertFalse(c.gpu_timer.isActive())
        c.cancel()
        self.assertTrue(c.gpu_timer.isActive())
        self.assertEqual(c.gpu_timer.interval(), 1_200_000)
        c.close()
        self.assertFalse(c.gpu_timer.isActive())

    def test_menu_and_health_leave_model_asleep_until_disabled(self):
        c = self.idle_gpu()
        self.wait(lambda: c.gpu_state == "sleeping")
        c.populate()
        c.last_health = {}
        c.refresh()
        self.wait(lambda: c.last_health)
        self.assertEqual(c.hub.gpu_state, "sleeping")
        self.assertEqual(store.read("status.json")["gpuState"], "sleeping")
        c.asr.warm.assert_not_called()
        c.setting("gpu_idle_minutes", 0)
        self.wait(lambda: not c.warming)
        self.assertIsNone(c.gpu_state)
        c.asr.warm.assert_called_once()
        self.assertFalse(c.gpu_timer.isActive())

    def test_short_recording_during_park_waits_for_wake_without_losing_audio(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        c = self.idle_gpu()
        c.asr.park.side_effect = lambda: gate.wait(5)
        self.wait(lambda: c.gpu_state == "parking")
        self.start_stream()
        self.assertEqual(c.gpu_state, "waking")
        self.feed(400)
        c.stop()
        self.wait(lambda: c.phase == "recognizing")
        c.park_gpu()
        c.asr.park.assert_called_once()
        c.asr.warm.assert_not_called()
        self.decode.assert_not_called()
        gate.set()
        self.wait(lambda: c.phase == "idle")
        c.asr.warm.assert_called_once()
        self.assertIsNone(c.gpu_state)
        self.assertEqual(self.history()[0]["audio_ms"], 400)
        self.target.paste.assert_called_once()
        self.assertTrue(c.gpu_timer.isActive())
        self.assertEqual(c.gpu_timer.interval(), 300_000)

    def test_cancelling_during_wake_rearms_timer_only_after_wake(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        c = self.idle_gpu()
        self.wait(lambda: c.gpu_state == "sleeping")
        c.asr.warm.side_effect = lambda: gate.wait(5)
        self.start_stream()
        self.feed(400)
        c.cancel()
        self.assertEqual(c.gpu_state, "waking")
        self.assertFalse(c.gpu_timer.isActive())
        gate.set()
        self.wait(c.gpu_timer.isActive)
        self.assertIsNone(c.gpu_state)
        self.assertFalse(self.history())
        self.target.paste.assert_not_called()

    def check_one_finish(self, device):
        # The first short pause used to split a sentence. Only the longer
        # pause after 5.5 seconds should send a segment to the resident model.
        c = self.start_stream(device)
        self.decode.side_effect = [("嗯，明天下午三点，", 21), ("不对，四点见。", 15)]
        self.feed(2500)
        self.feed(270, 0)
        self.feed(2600)
        self.feed(390, 0)
        self.wait(lambda: c.take.results and c.take.results[0].done())
        self.app.processEvents()
        self.assertEqual(len(c.take.wavs), 1)
        self.assertEqual(self.decode.call_count, 1)
        self.assertEqual(c.phase, "recording")
        self.assertFalse(self.history())
        self.target.context.assert_not_called()
        self.target.paste.assert_not_called()
        self.copy.assert_not_called()
        self.assertFalse(any("明天" in widget.text() for widget in c.pill.findChildren(QLabel)))
        self.feed(1600)
        c.action("toggle")
        self.wait(lambda: c.phase == "idle")
        self.assertEqual(self.decode.call_count, 2)
        row, = self.history()
        self.assertEqual(row["raw"], "嗯，明天下午三点，不对，四点见。")
        self.assertEqual(row["output"], "明天下午四点见。")
        self.assertEqual(row["asr_ms"], 36)
        self.target.context.assert_called_once()
        self.target.paste.assert_called_once()
        self.assertEqual(self.target.paste.call_args.args[0], row["output"])
        scheduled = c.watch
        self.assertIsNotNone(scheduled)
        c.close()
        c.observe(scheduled)
        self.assertIsNone(c.watch)
        self.target.observe.assert_not_called()

    def test_gpu_keeps_intermediate_results_private_then_finishes_once(self):
        self.check_one_finish("cuda")

    def test_cpu_uses_same_segmentation_and_cleanup(self):
        self.check_one_finish("cpu")

    def test_short_pauses_do_not_create_independent_sentences(self):
        c = self.start_stream()
        for _ in range(2):
            self.feed(1800)
            self.feed(450, 0)
        self.feed(500)
        c.stop()
        self.wait(lambda: c.phase == "idle")
        self.assertEqual(self.decode.call_count, 1)
        self.assertEqual(self.history()[0]["audio_ms"], 5000)

    def test_cancel_after_background_recognition_discards_everything(self):
        c = self.start_stream()
        self.feed(5200)
        self.feed(400, 0)
        self.wait(lambda: c.take.results and c.take.results[0].done())
        c.action("escape")
        self.assertFalse(self.history() or Take.saved())
        self.assertEqual(c.phase, "idle")
        self.target.paste.assert_not_called()
        self.copy.assert_not_called()

    def test_verbatim_keeps_original_after_joining(self):
        c = self.controller
        c.setting("polish_level", "raw")
        self.decode.side_effect = [("嗯，明天下午三点，", 8), ("不对，四点见。", 12)]
        c.start()
        c.stop()
        self.wait(lambda: c.phase == "idle")
        row, = self.history()
        self.assertEqual(row["raw"], row["output"])
        self.assertEqual(row["status"], "raw")

    def test_concise_uses_original_shared_policy_once(self):
        c = self.controller
        c.setting("polish_level", "concise")
        self.decode.side_effect = [("我想问一下，", 8), ("明天能开会吗？", 12)]
        c.start()
        c.stop()
        self.wait(lambda: c.phase == "idle")
        row, = self.history()
        self.assertEqual(row["output"], "请问，明天能开会吗？")
        self.target.paste.assert_called_once()

    def test_shortcut_hook_passes_through_chords_and_filters_repeats(self):
        # Feed simulated structures directly to the callback. Nothing is installed.
        c = self.controller
        h = c.keys
        def send(key, flags=0):
            event = (ctypes.c_uint32 * 5)(key, 0, flags, 0, 0)
            return h._keyboard(0, 0, ctypes.addressof(event))
        with patch("hotkeys._user.CallNextHookEx", return_value=0), patch("hotkeys._down", return_value=False):
            self.assertEqual(send(vk.VK_RCONTROL), 0)
            self.assertEqual(send(ord("C")), 0)
            self.assertEqual(send(vk.VK_RCONTROL, 0x80), 0)
            self.assertIsNone(c.take)
            h.configure(c.cfg | {"trigger_key": "f8"})
            self.assertEqual(send(vk.VK_F8, 0x10), 0)
            self.assertEqual(send(vk.VK_F8), 1)
            self.assertEqual(send(vk.VK_F8), 1)
            self.assertEqual(send(vk.VK_F8, 0x80), 1)
            self.assertEqual(c.phase, "recording")
            self.assertEqual(send(vk.VK_ESCAPE), 1)
            self.assertEqual(send(vk.VK_ESCAPE, 0x80), 1)
            self.assertIsNone(c.take)

    def test_voice_edit_unavailable_does_not_insert_instruction(self):
        c = self.controller
        self.decode.side_effect = [("Make it", 8), ("shorter", 12)]
        self.target.selection.return_value = ""
        c.action("edit")
        c.action("edit")
        self.wait(lambda: c.phase == "idle")
        self.target.paste.assert_not_called()
        self.assertEqual(self.history(), [])

    def test_two_segments_finish_once_observe_and_repasting(self):
        c = self.controller
        self.decode.side_effect = [("Good", 8), ("morning", 12)]
        c.action("toggle")
        c.action("toggle")
        self.wait(lambda: c.phase == "idle")
        self.wait(lambda: self.history()[0]["ax_confirmed"] == 1)
        self.assertEqual(self.target.paste.call_count, 1)
        row, = self.history()
        self.assertEqual((row["raw"], row["asr_ms"], row["audio_ms"]), ("Good morning", 20, 2000))
        self.target.observe.return_value = "Good evening"
        c.before_return()
        self.wait(lambda: self.history()[0]["final"] == "Good evening")
        self.assertIsNone(c.watch)
        c.populate()
        c.action("repaste")
        self.wait(lambda: c.phase == "idle")
        self.assertEqual(self.target.paste.call_count, 2)
        self.assertEqual(len(self.history()), 1)

    def test_cancel_during_inference_discards_late_result(self):
        c = self.controller
        gate = threading.Event()
        self.decode.side_effect = lambda wav, abort: (gate.wait(2) and "Stale", 12)
        c.start()
        c.stop()
        self.wait(lambda: c.phase == "recognizing")
        c.action("escape")
        gate.set()
        c.recognition.submit(lambda: None).result()
        self.app.processEvents()
        self.assertEqual(c.phase, "idle")
        self.assertFalse(self.history())
        self.target.paste.assert_not_called()

    def test_failed_asr_preserves_audio_and_recovers_to_clipboard(self):
        c = self.controller
        self.decode.side_effect = OSError()
        c.start(True)
        c.stop()
        self.wait(lambda: c.phase == "idle")
        directory, = Take.saved()
        self.assertTrue((directory / "translate").exists())
        self.assertEqual(len(list(directory.glob("*.wav"))), 2)
        self.decode.side_effect = [("Hello", 1), ("world", 2)]
        c.recover()
        self.wait(lambda: c.phase == "idle")
        self.copy.assert_called_once_with("Hello world")
        self.assertFalse(Take.saved())
        self.target.paste.assert_not_called()
        self.assertEqual(self.history()[0]["mode"], "translate")
