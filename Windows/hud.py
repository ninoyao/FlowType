"""Nonactivating recording controls following App/HUD.swift."""
import math
import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget


def icon(active=False):
    result = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        canvas = QPixmap(size, size)
        canvas.fill(Qt.transparent)
        p = QPainter(canvas)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 32, size / 32)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#de4145" if active else "#2359d5"))
        p.drawRoundedRect(QRectF(0, 0, 32, 32), 8, 8)
        p.setBrush(Qt.white)
        for i, h in enumerate((8, 16, 24, 14, 8)):
            p.drawRoundedRect(QRectF(4 + 5.25 * i, 16 - h / 2, 3, h), 1.5, 1.5)
        p.end()
        result.addPixmap(canvas)
    return result


class Meter(QWidget):
    """Sample microphone levels independently of the audio callback rate."""

    def reset(self):
        self.values = [0.] * 25
        self.level = self.envelope = self.phase = 0.
        self.last = self.received = time.monotonic()

    def meter(self, value):
        self.received = time.monotonic()
        self.level = min(1., max(0., value)) if math.isfinite(value) else 0.

    def advance(self, now, reduced):
        dt = min(.1, max(0., now - self.last))
        self.last = now
        if now - self.received > .125:
            self.level = 0.
        speed = .024 if self.level > self.envelope else .074
        self.envelope += (self.level - self.envelope) * (1 - math.exp(-dt / speed))
        self.phase += dt
        while self.phase >= .055:
            self.values.pop(0)
            self.values.append(self.envelope)
            self.phase -= .055
        self.values[-1] = self.envelope
        self.reduced = reduced
        self.update()

    def paintEvent(self, event):
        count = min(24, max(2, self.width() // 4))
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(Qt.white)
            for i, level in enumerate(self.values[-count:]):
                if self.reduced:
                    level = self.envelope * (1 - .87 * abs(2 * i + 1 - count) / count)
                height = 3 + level * 24
                p.drawRoundedRect(QRectF(4 * i, (self.height() - height) / 2, 2.5, height), 1.25, 1.25)


class Action(QPushButton):
    def __init__(self, parent, done):
        super().__init__(parent)
        self.done = done
        self.setGeometry(194 if done else 4, 4, 38, 38)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            fill = (194 if self.isDown() else 255) if self.done else (102 if self.isDown() else 52 if self.underMouse() else 38)
            p.setBrush(QColor(255, 255, 255, fill))
            if self.parent().contrast or self.underMouse():
                p.setPen(QPen(Qt.white, 1))
            p.drawEllipse(QRectF(4, 4, 30, 30))
            p.setPen(QPen(Qt.black if self.done else Qt.white, 2, Qt.SolidLine, Qt.RoundCap))
            if self.done:
                p.drawLine(13, 19, 17, 23)
                p.drawLine(17, 23, 25, 15)
            else:
                p.drawLine(14, 14, 24, 24)
                p.drawLine(14, 24, 24, 14)


class Pill(QWidget):
    stop = Signal()
    cancel = Signal()

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.mode = "message"
        self.zh = False
        self.next_label = 0.
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)
        self.transition = QTimer(self, singleShot=True)
        self.transition.timeout.connect(self._process)
        self.animation = QTimer(self)
        self.animation.timeout.connect(self._tick)
        self.meter = Meter(self)
        self.discard = Action(self, False)
        self.done = Action(self, True)
        # Cancel on mouse-down so the result cannot be pasted before release.
        self.discard.pressed.connect(self.cancel)
        self.done.clicked.connect(self._finish_click)
        self.status = QLabel(self)
        self.badge = QLabel(self, objectName="badge")
        self.escape = QLabel("Esc", self, objectName="escape")
        for label in (self.status, self.badge, self.escape):
            label.setTextFormat(Qt.PlainText)
            label.setAlignment(Qt.AlignCenter)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.badge.setGeometry(50, 13, 23, 20)
        self.escape.setGeometry(196, 14, 30, 18)
        self.setStyleSheet("""
            QLabel { color: white; }
            #badge { background: rgba(255,255,255,41); border-radius: 5px;
                     font: 600 11px "Segoe UI", "Microsoft YaHei UI"; }
            #escape { border: 1px solid rgba(255,255,255,82); border-radius: 5px;
                      font: 500 11px "Segoe UI"; }
        """)
        self.font_label = QFont("Segoe UI")
        self.font_label.setPixelSize(13)
        self.font_label.setWeight(QFont.Medium)
        self.font_time = QFont("Consolas")
        self.font_time.setPixelSize(14)
        self.hints = QApplication.styleHints()
        preferences = self.hints.accessibility()
        self.reduced = preferences.motionPreference().name == "ReducedMotion"
        self.contrast = preferences.contrastPreference().name == "HighContrast"

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(Qt.black if self.contrast else QColor(19, 19, 19, 250))
            p.setPen(QPen(Qt.white if self.contrast else QColor(255, 255, 255, 46), 1))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(.75, .75, -.75, -.75), 23, 23)
            if self.mode == "processing":
                ring = QRectF(self.status.x() - 23, 17, 12, 12)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(255, 255, 255, 128 if self.contrast else 54), 2))
                p.drawEllipse(ring)
                elapsed = 0 if self.reduced else (time.monotonic() - self.start) % 1.12
                p.setPen(QPen(Qt.white, 2, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(ring, round((112 - elapsed * 360 / 1.12) * 16), -114 * 16)

    def _mode(self, mode, translating=False):
        self.mode = mode
        for button, visible in ((self.discard, mode != "message"), (self.done, mode == "recording")):
            button.setEnabled(visible)
            button.setVisible(visible)
        self.meter.setVisible(mode in ("recording", "tail"))
        self.badge.setVisible(translating)
        self.escape.setVisible(mode in ("tail", "processing"))
        self.animation.stop()
        if mode == "recording" or (mode == "processing" and not self.reduced):
            self.animation.start(83 if self.reduced else 25)
        self.update()

    def _place(self, width=236):
        if not self.isVisible() or self.width() != width:
            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            area = screen.availableGeometry()
            self.setGeometry(area.center().x() - width // 2, area.bottom() - 46 - 28, width, 46)
        self.show()

    def _tick(self):
        if self.mode == "recording":
            now = time.monotonic()
            seconds = max(0, int(now - self.start))
            clock = f"{seconds // 60:02}:{seconds % 60:02}"
            if self.status.text() != clock:
                self.status.setText(clock)
                width = self.status.fontMetrics().horizontalAdvance(clock) + 2
                self.status.setGeometry(186 - width, 0, width, 46)
                left = 51 if self.badge.isHidden() else 81
                self.meter.setGeometry(left, 0, 186 - width - 10 - left, 46)
            self.meter.advance(now, self.reduced)
        else:
            self.update()

    def _finish_click(self):
        self.finishing()
        self.stop.emit()

    def _localize(self, zh):
        self.zh = zh
        self.badge.setText("英" if zh else "EN")
        self.done.setAccessibleName("完成并输入" if zh else "Finish and insert")
        self.discard.setAccessibleName("取消" if zh else "Cancel")
        self.done.setToolTip(self.done.accessibleName())
        self.discard.setToolTip("取消（Esc）" if zh else "Cancel (Esc)")

    def starting(self, *, zh=False):
        self.timer.stop()
        self._localize(zh)
        self.next_label = 0.
        self._process("开启麦克风" if zh else "Starting mic")

    def finishing(self):
        # Freeze the last recording frame for the short audio tail. Hide the
        # checkmark immediately. Esc is a hint, never a second click target.
        if self.mode == "recording" and self.isVisible():
            self._mode("tail", not self.badge.isHidden())
            self.next_label = time.monotonic() + .125
            self._process("收尾中" if self.zh else "Finishing")

    def _process(self, text=None):
        self.transition.stop()
        if text is not None:
            self.pending = text.strip("… .")
        now = time.monotonic()
        if now < self.next_label:
            self.transition.start(math.ceil(1000 * (self.next_label - now)))
            return
        if self.mode != "processing":
            self.start = now
        self.next_label = now + .165
        self._mode("processing")
        self.status.setFont(self.font_label)
        self.status.setText(self.pending)
        width = self.status.fontMetrics().horizontalAdvance(self.pending) + 2
        self.status.setGeometry(130 - width // 2, 0, width, 46)
        self._place()

    def message(self, text, *, recording=False, transient=False, zh=False, translating=False):
        self.timer.stop()
        self.transition.stop()
        self._localize(zh)
        if not recording and not transient:
            self.finishing()
            self._process(text)
            return
        self.next_label = 0.
        if recording:
            self.start = time.monotonic()
            self.meter.reset()
            self.status.clear()
            self.status.setFont(self.font_time)
            self._mode("recording", translating)
            self._tick()
            self._place()
        else:
            self._mode("message")
            self.status.setFont(self.font_label)
            self.status.setText(text)
            width = max(236, self.status.fontMetrics().horizontalAdvance(text) + 40)
            self.status.setGeometry(0, 0, width, 46)
            self._place(width)
            self.timer.start(2500)

    def hideEvent(self, event):
        self.next_label = 0.
        self.timer.stop()
        self.transition.stop()
        self.animation.stop()
        self.mode = "message"
        super().hideEvent(event)
