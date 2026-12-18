"""Windows shortcut detection. Forward unrelated events without recording key data."""
import ctypes as ct
from ctypes import wintypes as wt
import threading
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Signal
import win32api
import win32con as vk
import win32gui


class Gesture:
    def __init__(self):
        self.reset()

    def reset(self):
        self.pressed = self.holding = self.translate = False
        self.started = None

    def interrupt(self):
        if not self.holding:
            self.started = None

    def event(self, event, now, dual):
        if event == "interrupt":
            self.interrupt()
        elif event == "shift" and not self.holding:
            self.translate = True
        elif event in ("down", "translate") and not self.pressed:
            self.pressed = True
            self.started = now
            self.translate = event == "translate"
        elif event == "timer" and self.started is not None and not self.holding:
            if dual and now - self.started >= .320:
                self.holding = True
                return "translate" if self.translate else "toggle"
            if not dual and now - self.started > .600:
                self.interrupt()
        elif event == "up":
            action = None
            if self.holding:
                action = "release"
            elif self.started is not None and (dual or now - self.started <= .600):
                action = "translate" if self.translate else "toggle"
            self.reset()
            return action


_user = ct.WinDLL("user32", use_last_error=True)
_proc = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, wt.WPARAM, wt.LPARAM)
_user.SetWindowsHookExW.argtypes = [ct.c_int, _proc, wt.HINSTANCE, wt.DWORD]
_user.SetWindowsHookExW.restype = wt.HANDLE
_user.CallNextHookEx.argtypes = [wt.HANDLE, ct.c_int, wt.WPARAM, wt.LPARAM]
_user.CallNextHookEx.restype = ct.c_ssize_t
_user.UnhookWindowsHookEx.argtypes = [wt.HANDLE]


def _down(code):
    return bool(win32api.GetAsyncKeyState(code) & 0x8000)


class Hotkeys(QObject):
    raw = Signal(str, float)
    action = Signal(str)
    installed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.gesture = Gesture()
        self.timer = QTimer(self, interval=10)
        self.timer.timeout.connect(lambda: self._event("timer", time.monotonic()))
        self.raw.connect(self._event)
        self.active = self.dual = self.pending = self.recording = False
        self.f8_pressed = False
        self.before_return = None
        self.edit_key = None
        self.trigger = vk.VK_RCONTROL
        self.thread = None
        self.thread_id = None
        self.swallowed = set()

    def configure(self, config):
        key = config.get("edit_key")
        self.edit_key = ord(key) if key in ("E", "J", "K") else None
        self.trigger = vk.VK_F8 if config["trigger_key"] == "f8" else vk.VK_RCONTROL
        self.dual = config["trigger"] == "dual"
        self.reset()

    def reset(self):
        self.timer.stop()
        self.gesture.reset()
        self.pending = False

    def _event(self, event, now):
        if event in ("escape", "repaste", "edit"):
            self.action.emit(event)
            return
        if event == "timer" and self.recording and not self.gesture.holding:
            return
        result = self.gesture.event(event, now, self.dual or self.recording)
        self.pending = self.gesture.pressed
        if self.gesture.started is not None and not self.gesture.holding:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        if result:
            self.action.emit(result)

    def _keyboard(self, code, message, data):
        if code == 0:
            info = ct.cast(data, ct.POINTER(wt.DWORD))
            key, flags = info[0], info[2]
            if not flags & 0x10:  # Skip injected paste and accessibility events.
                up = bool(flags & 0x80)
                if key == vk.VK_F8 and self.f8_pressed:
                    if up:
                        self.raw.emit("up", time.monotonic())
                        self.f8_pressed = False
                    return 1
                if key == self.trigger:
                    if up:
                        self.raw.emit("up", time.monotonic())
                    elif not any(_down(k) for k in (vk.VK_LCONTROL, vk.VK_MENU, vk.VK_LWIN,
                                                   vk.VK_RWIN, vk.VK_RSHIFT)):
                        if key == vk.VK_F8 and _down(vk.VK_RCONTROL):
                            return _user.CallNextHookEx(None, code, message, data)
                        self.raw.emit("translate" if _down(vk.VK_LSHIFT) else "down", time.monotonic())
                        if key == vk.VK_F8:
                            self.f8_pressed = True
                            return 1
                elif key == vk.VK_LSHIFT:
                    if not up:
                        self.raw.emit("shift", time.monotonic())
                elif key in self.swallowed:
                    if up:
                        self.swallowed.discard(key)
                    return 1
                elif not up:
                    if self.pending or _down(self.trigger):
                        self.raw.emit("interrupt", time.monotonic())
                    if key == vk.VK_RETURN and self.before_return:
                        self.before_return()
                    if (key == self.edit_key and _down(vk.VK_LCONTROL) and _down(vk.VK_LMENU)
                            and not _down(vk.VK_SHIFT) and not _down(vk.VK_RMENU)):
                        self.swallowed.add(key)
                        self.raw.emit("edit", time.monotonic())
                        return 1
                    repaste = (key == ord("V") and _down(vk.VK_CONTROL) and _down(vk.VK_LMENU)
                               and not _down(vk.VK_SHIFT) and not _down(vk.VK_RMENU))
                    if repaste or (key == vk.VK_ESCAPE and self.active):
                        self.swallowed.add(key)
                        self.raw.emit("repaste" if repaste else "escape", time.monotonic())
                        return 1
        return _user.CallNextHookEx(None, code, message, data)

    def _mouse(self, code, message, data):
        if code == 0 and message in (0x201, 0x204, 0x207, 0x20A, 0x20B, 0x20E):
            if self.pending or _down(self.trigger):
                self.raw.emit("interrupt", time.monotonic())
        return _user.CallNextHookEx(None, code, message, data)

    def _listen(self):
        # Use a dedicated message pump. No device I/O, UIA or SQLite in hooks.
        keyboard, mouse = _proc(self._keyboard), _proc(self._mouse)
        module = win32api.GetModuleHandle(None)
        hooks = [_user.SetWindowsHookExW(13, keyboard, module, 0),
                 _user.SetWindowsHookExW(14, mouse, module, 0)]
        try:
            self.thread_id = win32api.GetCurrentThreadId()
            self.installed.emit(all(hooks))
            if all(hooks):
                win32gui.PumpMessages()
        finally:
            for hook in hooks:
                if hook:
                    _user.UnhookWindowsHookEx(hook)

    def start(self):
        self.thread = threading.Thread(target=self._listen, daemon=True)
        self.thread.start()

    def close(self):
        if self.thread_id and self.thread.is_alive():
            _user.PostThreadMessageW(self.thread_id, vk.WM_QUIT, 0, 0)
            self.thread.join(1)


class PowerEvents(QAbstractNativeEventFilter):
    def __init__(self, window, callback):
        super().__init__()
        self.callback = callback
        self.handle = wt.HWND(int(window.winId()))
        ct.windll.wtsapi32.WTSRegisterSessionNotification(self.handle, 0)

    def close(self):
        ct.windll.wtsapi32.WTSUnRegisterSessionNotification(self.handle)

    def nativeEventFilter(self, kind, message):
        msg = wt.MSG.from_address(int(message))
        if (msg.message == 0x218 and msg.wParam == 4 or
                msg.message == 0x2B1 and msg.wParam in (2, 4, 7)):
            self.callback()
        return False, 0
