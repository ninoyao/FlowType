"""Offscreen recording states, timing, input targets and accessibility."""
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from hud import Pill


class PillTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test-hud", "-platform", "offscreen"])

    def setUp(self):
        self.now = self.enterContext(patch("hud.time")).monotonic
        self.now.return_value = 10.
        self.pill = Pill()
        self.addCleanup(self.pill.close)

    def test_recording_is_waveform_and_elapsed_time_only(self):
        pill = self.pill
        pill.starting()
        self.assertEqual(pill.status.text(), "Starting mic")
        self.assertFalse(pill.done.isEnabled())
        pill.message("Recording", recording=True)
        self.assertTrue(pill.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(pill.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertEqual((pill.width(), pill.height()), (236, 46))
        self.assertEqual(pill.status.text(), "00:00")
        self.assertTrue(pill.meter.isVisible())
        width = pill.meter.width()
        for elapsed, clock in [(61.5, "01:01"), (3602, "60:02")]:
            self.now.return_value = 10 + elapsed
            pill._tick()
            self.assertEqual(pill.status.text(), clock)
        pill.message("Translate to English", recording=True, translating=True)
        self.assertEqual(pill.badge.text(), "EN")
        self.assertLess(pill.meter.width(), width)
        pill.message("译为英文", recording=True, translating=True, zh=True)
        visible = [w.text() for w in pill.findChildren(QLabel) if w.isVisible()]
        self.assertCountEqual(visible, ["00:00", "英"])
        self.assertEqual(pill.done.toolTip(), "完成并输入")
        self.assertIn("Esc", pill.discard.toolTip())
        self.assertEqual(pill.grab().toImage().pixelColor(0, 0).alpha(), 0)

    def test_stable_buttons_and_coalesced_processing(self):
        pill = self.pill
        stop, cancel = Mock(), Mock()
        pill.stop.connect(stop)
        pill.cancel.connect(cancel)
        pill.message("Recording", recording=True)
        cancel_rect = pill.discard.geometry()
        pill.done.click()
        pill.done.click()
        stop.assert_called_once()
        self.assertEqual(pill.mode, "tail")
        self.assertTrue(pill.escape.isVisible())
        self.assertTrue(pill.meter.isVisible())
        self.assertFalse(pill.done.isEnabled())
        self.assertFalse(pill.animation.isActive())
        pill.message("Transcribing…")
        self.assertEqual(pill.mode, "tail")
        self.now.return_value += .126
        pill._process()
        self.assertEqual(pill.status.text(), "Transcribing")
        self.assertTrue(pill.meter.isHidden())
        pill.message("Polishing…")
        pill.message("Translating…")
        self.assertEqual(pill.status.text(), "Transcribing")
        self.now.return_value += .166
        pill._process()
        self.assertEqual(pill.status.text(), "Translating")
        self.assertEqual(pill.discard.geometry(), cancel_rect)
        pill.discard.click()
        cancel.assert_called_once()
        pill.message("Copied to clipboard", transient=True)
        self.assertFalse(pill.discard.isEnabled())
        self.assertTrue(pill.timer.isActive())
        pill.hide()
        self.assertFalse(pill.timer.isActive())

    def test_tail_cancel_and_next_recording_discard_pending_updates(self):
        pill = self.pill
        pill.message("Recording", recording=True)
        pill.finishing()
        pill.message("Transcribing…")
        self.assertTrue(pill.transition.isActive())
        pill.hide()
        self.assertFalse(pill.transition.isActive())
        self.assertFalse(pill.animation.isActive())
        pill.starting(zh=True)
        self.assertEqual(pill.status.text(), "开启麦克风")
        pill.message("录音中", recording=True, zh=True)
        self.assertEqual(pill.status.text(), "00:00")
        self.assertTrue(pill.done.isEnabled())

    def test_waveform_decay_and_reduced_motion(self):
        pill = self.pill
        pill.reduced = pill.contrast = True
        pill.message("Recording", recording=True)
        pill.meter.meter(1.)
        self.now.return_value += .1
        pill._tick()
        self.assertGreater(pill.meter.envelope, .9)
        self.assertFalse(pill.grab().isNull())
        for _ in range(24):
            self.now.return_value += .1
            pill._tick()
        self.assertLess(max(pill.meter.values), .001)
        pill.finishing()
        self.now.return_value += .2
        pill._process()
        self.assertEqual(pill.status.text(), "Finishing")
        self.assertFalse(pill.animation.isActive())
