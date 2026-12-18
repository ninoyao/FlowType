"""Foreground identity, UI Automation text anchors and safe Windows delivery.

Run on the input worker. Never click, activate a window, or synthesize Enter.
"""
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import PureWindowsPath
from threading import local
from time import monotonic, sleep

import comtypes
from comtypes.client import CreateObject, GetModule
import pywintypes
import win32api
import win32con as wc
import win32gui as gui
import win32process

from target_clipboard import StagedText, copy_text, modifiers_down, send_paste, windows_text


_CHAT_OCR = {"wechat", "weixin", "wxwork", "feishu", "lark", "slack"}
_CHAT_PASTE = _CHAT_OCR | {"codex", "chatgpt"}
_CHAT = _CHAT_OCR | {"discord", "ms-teams", "teams", "whatsapp", "telegram"}
_DEVELOPER = {"codex", "code", "devenv", "cursor", "windowsterminal", "idea64",
              "pycharm64", "powershell", "pwsh", "cmd", "warp", "ghostty"}
_EMAIL = {"outlook", "olk", "thunderbird", "hxoutlook", "spark"}
_DENY_TITLE = ("登录", "密码", "login", "sign in", "password")
_INPUT_ERRORS = (OSError, pywintypes.error, comtypes.COMError, ValueError, AttributeError, TypeError)
_thread = local()


def _style(app):
    if app in _CHAT:
        return "chat"
    if app in _DEVELOPER:
        return "developer"
    if app in _EMAIL:
        return "email"
    return "general"


class _ThreadInfo(ct.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("active", wt.HWND),
                ("focus", wt.HWND), ("capture", wt.HWND), ("menu", wt.HWND),
                ("move", wt.HWND), ("caret", wt.HWND), ("rect", wt.RECT)]


@dataclass(frozen=True)
class _Window:
    hwnd: int
    pid: int
    focus: int
    exe: PureWindowsPath
    title: str

    @property
    def app(self):
        return self.exe.stem.casefold()

    @classmethod
    def current(cls):
        hwnd = gui.GetForegroundWindow()
        if not hwnd:
            return None
        tid, pid = win32process.GetWindowThreadProcessId(hwnd)
        info = _ThreadInfo(cbSize=ct.sizeof(_ThreadInfo))
        if not ct.windll.user32.GetGUIThreadInfo(tid, ct.byref(info)) or not info.focus or info.active != hwnd:
            return None
        if info.menu or info.move or pid == win32api.GetCurrentProcessId():
            return None
        handle = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            size = wt.DWORD(32768)
            path = ct.create_unicode_buffer(size.value)
            if not ct.windll.kernel32.QueryFullProcessImageNameW(wt.HANDLE(int(handle)), 0, path, ct.byref(size)):
                return None
        finally:
            handle.Close()
        return cls(hwnd, pid, info.focus, PureWindowsPath(path.value), gui.GetWindowText(hwnd))


def _automation():
    if not hasattr(_thread, "uia"):
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            _thread.owns_com = True
        except OSError as error:
            if error.winerror != -2147417850:  # RPC_E_CHANGED_MODE: already an STA
                raise
        api = GetModule("UIAutomationCore.dll")
        uia = CreateObject(api.CUIAutomation8, interface=api.IUIAutomation2)
        uia.ConnectionTimeout = 250
        uia.TransactionTimeout = 250
        _thread.uia = api, uia
    return _thread.uia


def _release_automation():
    """Release COM before a short-lived OCR thread terminates."""
    if hasattr(_thread, "uia"):
        del _thread.uia
    if getattr(_thread, "owns_com", False):
        _thread.owns_com = False
        comtypes.CoUninitialize()


def _plain(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


_MAX = 100_000


@dataclass(frozen=True)
class _Anchor:
    # Keep only adjacent text and process-local fingerprints, never a document.
    before: str
    left: int
    right: int
    fingerprint: tuple

    @classmethod
    def read(cls, pattern):
        ranges = pattern.GetSelection()
        if not ranges or ranges.Length != 1:
            return None
        selection = ranges.GetElement(0)
        prefix, suffix = pattern.DocumentRange, pattern.DocumentRange
        prefix.MoveEndpointByRange(1, selection, 0)
        suffix.MoveEndpointByRange(0, selection, 1)
        left, middle, right = [part.GetText(_MAX + 1) for part in (prefix, selection, suffix)]
        if len(left) + len(middle) + len(right) > _MAX:
            return None
        left, middle, right = map(_plain, (left, middle, right))
        return cls(left[-400:], len(left), len(right), (hash(left), hash(middle), hash(right)))

    def span(self, document):
        if len(document) > _MAX:
            return None
        value = _plain(document)
        end = len(value) - self.right
        if end < self.left or hash(value[:self.left]) != self.fingerprint[0] or hash(value[end:]) != self.fingerprint[2]:
            return None
        return value[self.left:end]


@dataclass(frozen=True)
class _Field:
    window: _Window
    identity: tuple
    writable: bool
    opaque: bool
    native: bool
    anchor: _Anchor | None

    def allowed(self, config):
        if self.writable:
            return True
        chosen = config.get("paste_apps", [])
        if any(self.window.exe == PureWindowsPath(path) for path in chosen if isinstance(path, str)):
            return True
        return self.window.app in _CHAT_PASTE and self.opaque


def _read(watching=None):
    window = _Window.current()
    if not window:
        return None
    api, uia = _automation()
    element = uia.GetFocusedElement()
    # Require explicit negative password metadata *before* asking for text.
    if (not element or element.CurrentProcessId != window.pid or not element.CurrentHasKeyboardFocus
            or not element.CurrentIsEnabled or element.GetCurrentPropertyValueEx(api.UIA_IsPasswordPropertyId, True) is not False):
        return None
    role = element.CurrentControlType
    identity = tuple(element.GetRuntimeId())
    if not identity:
        return None
    editable = role in (api.UIA_EditControlTypeId, api.UIA_DocumentControlTypeId, api.UIA_ComboBoxControlTypeId)
    opaque = role in (api.UIA_WindowControlTypeId, api.UIA_PaneControlTypeId, api.UIA_GroupControlTypeId,
                      api.UIA_CustomControlTypeId, api.UIA_DocumentControlTypeId)
    native = (editable and element.CurrentNativeWindowHandle == window.focus and
              gui.GetClassName(window.focus).lower() in {"edit", "richedit", "richedit20w", "richedit50w", "richeditd2dpt"})
    if native and gui.GetWindowLong(window.focus, wc.GWL_STYLE) & wc.ES_PASSWORD:
        return None
    writable = False
    anchor = None
    if editable:
        value = element.GetCurrentPattern(api.UIA_ValuePatternId)
        text = element.GetCurrentPattern(api.UIA_TextPatternId)
        pattern = text.QueryInterface(api.IUIAutomationTextPattern) if text else None
        if value:
            writable = not value.QueryInterface(api.IUIAutomationValuePattern).CurrentIsReadOnly
        elif pattern:
            writable = pattern.DocumentRange.GetAttributeValue(api.UIA_IsReadOnlyAttributeId) is False
        if native and gui.GetWindowLong(window.focus, wc.GWL_STYLE) & wc.ES_READONLY:
            writable = False
        if writable and pattern:
            if watching:
                # Notepad may add an unsaved marker after insertion. Only allow
                # this for the same native edit HWND and runtime identity.
                prior = watching.window
                if (identity != watching.identity or window.hwnd != prior.hwnd or window.pid != prior.pid
                        or window.focus != prior.focus or window.exe != prior.exe
                        or (window.title != prior.title and not (native and watching.native and window.app == "notepad"))):
                    return None
                return watching.anchor.span(pattern.DocumentRange.GetText(_MAX + 1))
            anchor = _Anchor.read(pattern)
            if anchor is None:
                return None  # unsupported selection or oversized document
    if watching or _Window.current() != window:
        return None
    return _Field(window, identity, writable, opaque, native, anchor)


def _focus(watching=None):
    try:
        return _read(watching)
    except _INPUT_ERRORS:
        return None  # UIA provider disappeared, access denied, stale COM object, etc.


def _replace(hwnd, text):
    # For native Windows edit controls, target the exact HWND and leave the
    # clipboard untouched. EM_REPLACESEL is undoable, unlike setting Value.
    return ct.windll.user32.SendMessageTimeoutW(
        wt.HWND(hwnd), wc.EM_REPLACESEL, 1, ct.c_wchar_p(windows_text(text)),
        wc.SMTO_ABORTIFHUNG, 300, None)


class Target:
    def __init__(self, field=None):
        self.field = field
        self.inserted_at = None
        self._ocr = None
        self._last = self._original = ""

    @classmethod
    def capture(cls, config=None, *, expected=None):
        if expected is not None and (not expected or gui.GetForegroundWindow() != expected):
            return cls()
        result = cls(_focus())
        if result.field and expected is not None and result.field.window.hwnd != expected:
            return cls()
        lines = result._ocr_lines(config or {})
        if lines:
            from target_ocr import start
            result._ocr = start(result.field, lines)
        return result

    def _ocr_lines(self, config):
        if (not self.field or not config.get("chat_ocr") or config.get("provider") == "off"
                or config.get("polish_level") == "raw" or self.field.window.app not in _CHAT_OCR
                or any(word in self.field.window.title.casefold() for word in _DENY_TITLE)):
            return 0
        return min(32, max(0, int(config.get("ocr_lines", 6))))

    def selection(self):
        if not self.field or not self.field.writable or not self.field.anchor or _focus() != self.field:
            return ""
        value = _focus(self.field)
        if value and len(value) <= 4000 and hash(value) == self.field.anchor.fingerprint[1]:
            return value
        return ""

    def context(self, config):
        if not self.field:
            return {}
        window = self.field.window
        lines = self._ocr_lines(config)
        ocr = ""
        if lines and self._ocr and self._ocr.done():
            ocr = "\n".join(self._ocr.result().splitlines()[-lines:])
        return {"app": window.exe.stem, "style": _style(window.app), "title": window.title[:140],
                "before": self.field.anchor.before if self.field.anchor else "", "ocr": ocr}

    def _verify(self, text):
        if not self.field.anchor:
            return "windowPasteRequested"
        for delay in (0.01, 0.04, 0.065):
            sleep(delay)
            if _focus(self.field) == _plain(text):
                self.inserted_at = monotonic()
                self._last = self._original = _plain(text)
                return "inserted"
        return "clipboard"

    def paste(self, text, config):
        if not text or "\0" in text:
            return "failed"
        if not self.field or not self.field.allowed(config) or _focus() != self.field:
            return "clipboard" if copy_text(text) else "failed"
        try:
            if self.field.native and self.field.writable:
                if _replace(self.field.window.focus, text):
                    result = self._verify(text)
                    if result != "clipboard":
                        return result
                return "clipboard" if copy_text(text) else "failed"

            # Repaste can be requested while its modifiers are still down.
            for _ in range(35):
                if not modifiers_down():
                    break
                sleep(0.01)
            staged = StagedText(text)
            if _focus() != self.field or not staged.current() or not send_paste():
                return "clipboard" if staged.current() else "failed"
            deadline = monotonic() + 0.18
            result = self._verify(text)
            if result == "clipboard":
                return result if staged.current() else "failed"
            sleep(max(0, deadline - monotonic()))
            try:
                staged.restore()
            except _INPUT_ERRORS:
                pass  # the application has already received the paste
            return result
        except _INPUT_ERRORS:
            return "failed"

    def observe(self):
        if not self._original or monotonic() - self.inserted_at > 120:
            return ""
        change = _focus(self.field)
        if not change or len(change) > len(self._original) * 2 + 64:
            self._original = ""
            return ""
        if change != self._last and change.strip():
            self._last = change
            return change
        return None
