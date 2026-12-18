"""Opt-in, RAM-only OCR for a single verified chat window."""
import ctypes as ct
from concurrent.futures import Future
from functools import cache
from threading import Lock, Thread

import win32gui as gui

_busy = Lock()


def _crop(width, height, lines):
    if width <= 400 or height <= 300 or width * height > 16_000_000 or lines < 1:
        return None
    # Omit the sidebar, toolbar and bottom composer in custom chat layouts.
    bottom = height - min(170, round(height * 0.23)) - 8
    top = max(60, bottom - (80 + min(lines, 32) * 46))
    return min(round(width * 0.34), 340), top, width - 10, bottom


def _excerpt(hwnd, lines):
    import numpy as np

    left, top, right, bottom = gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    bounds = _crop(width, height, lines)
    if not bounds:
        return None
    x, y, end_x, end_y = bounds
    dc = gui.CreateCompatibleDC(0)
    try:
        # A top-down, 32-bit DIB. PrintWindow targets the HWND directly. Never
        # use a desktop screenshot, which could include unrelated windows.
        info = (ct.c_int32 * 10)(40, width, -height, (32 << 16) | 1)
        bits = ct.c_void_p()
        create = ct.windll.gdi32.CreateDIBSection
        create.restype = ct.c_void_p
        bitmap = create(ct.c_void_p(dc), ct.byref(info), 0, ct.byref(bits), None, 0)
        if not bitmap:
            return None
        try:
            old = gui.SelectObject(dc, bitmap)
            try:
                if not ct.windll.user32.PrintWindow(ct.c_void_p(hwnd), ct.c_void_p(dc), 2):
                    return None
                ct.windll.gdi32.GdiFlush()
                data = (ct.c_ubyte * (width * height * 4)).from_address(bits.value)
                return np.frombuffer(data, np.uint8).reshape(height, width, 4)[y:end_y, x:end_x, :3].copy()
            finally:
                gui.SelectObject(dc, old)
        finally:
            gui.DeleteObject(bitmap)
    finally:
        gui.DeleteDC(dc)


@cache
def _engine():
    # The CPU package includes both Chinese and English weights.
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(use_cls=False, intra_op_num_threads=2, inter_op_num_threads=1)


def _recognize(image, lines):
    results, _ = _engine()(image)
    rows = []
    for box, text, _ in sorted(results or [], key=lambda row: row[0][0][1]):
        x, y = box[0]
        height = box[2][1] - y
        if not rows or y - rows[-1][0] > height * 0.5:
            rows.append((y, []))
        rows[-1][1].append((x, text))
    return "\n".join(" ".join(text for _, text in sorted(row)) for _, row in rows[-lines:])


def start(field, lines):
    if not _busy.acquire(blocking=False):
        return None
    future = Future()

    def run():
        from target import _focus, _release_automation
        result = ""
        try:
            if _focus() == field:
                image = _excerpt(field.window.hwnd, lines)
                if image is not None and _focus() == field:
                    result = _recognize(image, lines)
        except Exception:
            pass  # OCR failure must never affect dictation
        finally:
            _release_automation()
            future.set_result(result)
            _busy.release()

    Thread(target=run, daemon=True, name="chat-ocr").start()
    return future
