"""Tests with a hidden, owned edit control and synthetic data only."""
import ctypes as ct
from concurrent.futures import Future
from dataclasses import replace
from pathlib import PureWindowsPath
from unittest import TestCase
from unittest.mock import Mock, patch

import win32con as wc
import win32gui as gui
from comtypes.client import CreateObject, GetModule

import target as t
import target_clipboard as clipboard
from target_ocr import _crop


WINDOW = t._Window(1, 2, 3, PureWindowsPath("C:/Program Files/Test/Slack.exe"), "Example")
FIELD = t._Field(WINDOW, (5, 6), False, True, False, None)


class TargetTests(TestCase):
    def test_capture_does_not_follow_a_window_change_before_worker_runs(self):
        with patch.object(gui, "GetForegroundWindow", return_value=2), patch.object(t, "_focus") as read:
            self.assertIsNone(t.Target.capture(expected=1).field)
            read.assert_not_called()

    def test_native_selection_and_amendments(self):
        # Explicit HWND throughout. Never resolve real focus, send keystrokes or
        # read/write the user's clipboard, even if a test assertion fails.
        owner = gui.CreateWindowEx(0, "STATIC", "", wc.WS_OVERLAPPEDWINDOW, 0, 0, 500, 300, 0, 0, 0, None)
        self.addCleanup(gui.DestroyWindow, owner)
        left, right = "明天🗓️去", "，可以吗？"
        child = gui.CreateWindowEx(0, "EDIT", left + "上海" + right, wc.WS_CHILD | wc.WS_VISIBLE,
                                   0, 0, 400, 40, owner, 0, 0, None)
        offset = len(left.encode("utf-16-le")) // 2
        gui.SendMessage(child, wc.EM_SETSEL, offset, offset + 2)
        api = GetModule("UIAutomationCore.dll")
        uia = CreateObject(api.CUIAutomation8, interface=api.IUIAutomation2)
        element = uia.ElementFromHandle(child)
        pattern = element.GetCurrentPattern(api.UIA_TextPatternId).QueryInterface(api.IUIAutomationTextPattern)
        anchor = t._Anchor.read(pattern)
        self.assertEqual(anchor.before, left)
        self.assertEqual(anchor.span(left + "巴黎" + right), "巴黎")
        self.assertIsNone(anchor.span(left + "巴黎！"))
        self.assertIsNone(anchor.span("不同内容"))
        window = replace(WINDOW, hwnd=owner, pid=element.CurrentProcessId, focus=child)

        class Focused:
            CurrentHasKeyboardFocus = True

            def __getattr__(self, name):
                return getattr(element, name)

        client = Mock()
        client.GetFocusedElement.return_value = Focused()
        with (patch.object(t._Window, "current", return_value=window),
              patch.object(t, "_automation", return_value=(api, client)), patch.object(t, "copy_text") as copy,
              patch.object(t, "StagedText", side_effect=AssertionError)):
            target = t.Target.capture()
            self.assertEqual(target.context({})["before"], left)
            self.assertEqual(target.selection(), "上海")
            self.assertEqual(target.paste("London", {}), "inserted")
            copy.assert_not_called()
            self.assertEqual(gui.GetWindowText(child), left + "London" + right)
            self.assertIsNotNone(target.inserted_at)
            self.assertIsNone(target.observe())
            gui.SetWindowText(child, left + "北京" + right)
            self.assertEqual(target.observe(), "北京")
            self.assertIsNone(target.observe())
            gui.SetWindowText(child, left + right)
            self.assertEqual(target.observe(), "")
            gui.SetWindowText(child, left + "下一条" + right)
            self.assertEqual(target.observe(), "")

    def test_no_read_when_password_or_unknown(self):
        uia = Mock()
        element = uia.GetFocusedElement.return_value
        element.CurrentProcessId = WINDOW.pid
        for flag in [True, None, object()]:
            element.GetCurrentPropertyValueEx.return_value = flag
            with patch.object(t._Window, "current", return_value=WINDOW), patch.object(t, "_automation", return_value=(Mock(), uia)):
                self.assertEqual(t.Target.capture().context({}), {})
        element.GetCurrentPattern.assert_not_called()

    def test_allowlist_requires_exact_executable(self):
        self.assertTrue(FIELD.allowed({}))
        field = replace(FIELD, opaque=False)
        self.assertFalse(field.allowed({}))
        self.assertFalse(field.allowed({"paste_apps": ["C:/Other/Slack.exe"]}))
        self.assertTrue(field.allowed({"paste_apps": ["c:/program files/test/slack.exe"]}))
        self.assertEqual(t._style("slack"), "chat")
        self.assertEqual(t._style("outlook"), "email")
        self.assertEqual(t._style("code"), "developer")
        self.assertEqual(t._style("code-other"), "general")

    def test_foreground_change_never_sends_paste(self):
        moved = replace(FIELD, window=replace(WINDOW, title="Another chat"))
        with (patch.object(t, "_focus", return_value=moved), patch.object(t, "copy_text", return_value=True) as copy,
              patch.object(t, "StagedText") as stage, patch.object(t, "send_paste") as send):
            self.assertEqual(t.Target(FIELD).paste("Test", {}), "clipboard")
            copy.assert_called_once_with("Test")
            stage.assert_not_called()
            send.assert_not_called()

    def test_check_again_after_clipboard_stage(self):
        with (patch.object(t, "_focus", side_effect=[FIELD, None]), patch.object(t, "StagedText") as stage,
              patch.object(t, "modifiers_down", return_value=False), patch.object(t, "send_paste") as send):
            self.assertEqual(t.Target(FIELD).paste("Test", {}), "clipboard")
            stage.return_value.restore.assert_not_called()
            send.assert_not_called()

    def test_new_copy_wins(self):
        with (patch.object(clipboard, "_open"), patch.object(clipboard, "_set_bytes"),
              patch.object(clipboard, "board") as board,
              patch.object(clipboard, "_snapshot", return_value={13: b"old"})):
            board.GetClipboardSequenceNumber.return_value = 10
            staged = clipboard.StagedText("Test")
            board.GetClipboardSequenceNumber.return_value = 11
            staged.restore()
            board.EmptyClipboard.assert_called_once()

    def test_numeric_buffers_use_real_handles_during_staging_and_restore(self):
        # Exercise the actual Windows allocator but never open the user's clipboard.
        original = {49155: b"1", 49156: b"201920", 13: "测试\0".encode("utf-16-le")}
        received = {}
        memory = clipboard._memory

        def receive(fmt, handle):
            self.assertIsInstance(handle, int)
            self.assertGreater(handle, 1)
            self.addCleanup(memory.GlobalFree, handle)
            ptr = memory.GlobalLock(handle)
            self.assertTrue(ptr)
            try:
                size = len(original[fmt]) if fmt in original else 4
                received[fmt] = ct.string_at(ptr, size)
            finally:
                memory.GlobalUnlock(handle)

        with (patch.object(clipboard, "_open"), patch.object(clipboard, "board") as board,
              patch.object(clipboard, "_snapshot", return_value=original)):
            board.RegisterClipboardFormat.side_effect = [49152, 49153, 49154]
            board.SetClipboardData.side_effect = receive
            staged = clipboard.StagedText("Test")
            staged.restore()
        self.assertEqual(received, {49152: b"Flow", 49153: bytes(4), 49154: bytes(4), **original})

    def test_failed_transfer_releases_the_allocation(self):
        memory = clipboard._memory
        with (patch.object(clipboard, "board") as board,
              patch.object(memory, "GlobalFree", wraps=memory.GlobalFree) as free):
            board.SetClipboardData.side_effect = OSError("Unavailable")
            with self.assertRaises(OSError):
                clipboard._set_bytes(49152, b"1")
            free.assert_called_once_with(board.SetClipboardData.call_args.args[1])

    def test_chat_ocr_opt_in_and_timing(self):
        target = t.Target(FIELD)
        target._ocr = Future()
        config = {"chat_ocr": True, "ocr_lines": 2}
        self.assertEqual(target.context(config)["ocr"], "")
        target._ocr.set_result("old\nQwen3 ASR\n明天见")
        self.assertEqual(target.context(config)["ocr"], "Qwen3 ASR\n明天见")
        for off in ({}, {"chat_ocr": False}, config | {"provider": "off"}, config | {"ocr_lines": 0}):
            self.assertEqual(target.context(off)["ocr"], "")
        target.field = replace(FIELD, window=replace(WINDOW, title="Sign In"))
        self.assertEqual(target.context(config)["ocr"], "")
        self.assertIsNone(_crop(1080, 750, 0))
        left, top, right, bottom = _crop(1080, 750, 6)
        self.assertTrue(left > 0 and right < 1080 and 0 < top < bottom < 750)
