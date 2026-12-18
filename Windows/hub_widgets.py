"""Shared, window-local Qt presentation for the Windows library and preferences."""
import win32con
import win32gui
from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QTextEdit, QVBoxLayout, QWidget,
)


def ensure_visible(widget):
    # A launcher can request SW_HIDE for the first native ShowWindow call.
    # Qt still marks the widget visible, so repeating QWidget.show() won't help.
    if widget.isVisible() and QGuiApplication.platformName() == "windows":
        hwnd = int(widget.winId())
        if not win32gui.IsWindowVisible(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)


def is_chinese(config):
    choice = config.get("language", "system")
    if choice == "system":
        for tag in QLocale.system().uiLanguages():
            if tag.lower().startswith(("en", "zh")):
                return tag.lower().startswith("zh")
    return choice == "zh-Hans"


def trigger_name(config, zh):
    if config.get("trigger_key") == "f8":
        return "F8"
    return "右 Ctrl" if zh else "Right Ctrl"


GPU_IDLE_CHOICES = {
    0: ("Never", "从不"),
    5: ("5 minutes", "5 分钟"),
    10: ("10 minutes", "10 分钟"),
    20: ("20 minutes", "20 分钟"),
    30: ("30 minutes", "30 分钟"),
    60: ("1 hour", "1 小时"),
}


def gpu_idle_minutes(config):
    value = config.get("gpu_idle_minutes")
    return value if type(value) is int and value in GPU_IDLE_CHOICES else 0


def label(text, style="", wrap=False):
    # All user content (including transcripts and vocabulary) is plain text.
    result = QLabel()
    result.setTextFormat(Qt.PlainText)
    result.setText(text)
    result.setObjectName(style)
    result.setWordWrap(wrap)
    return result


class TranscriptText(QTextEdit):
    """Wrap even long identifiers. Keep an upper bound for very long recordings."""
    def __init__(self, text, expanded=True):
        super().__init__(readOnly=True, acceptRichText=False)
        self.expanded = expanded
        self.setFrameShape(QFrame.NoFrame)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)
        self.document().documentLayout().documentSizeChanged.connect(self.adjust)
        self.adjust()

    def adjust(self):
        height = int(self.document().size().height()) + 2
        self.setFixedHeight(min(300 if self.expanded else 90, height))


def button(text, action, style=""):
    result = QPushButton(text)
    result.setObjectName(style)
    result.setCursor(Qt.PointingHandCursor)
    result.clicked.connect(action)
    return result


class CheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(QPen(Qt.white, 2, Qt.SolidLine, Qt.RoundCap))
                y = self.height() // 2
                painter.drawLine(4, y, 7, y + 3)
                painter.drawLine(7, y + 3, 12, y - 3)


class Picker(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(self.palette().text().color(), 1.5))
            x, y = self.width() - 15, self.height() // 2
            painter.drawLine(x - 4, y - 2, x, y + 2)
            painter.drawLine(x, y + 2, x + 4, y - 2)


def combo(options, current):
    result = Picker()
    for key, name in options.items():
        result.addItem(name, key)
    result.setCurrentIndex(max(0, result.findData(current)))
    return result


def row(*items):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item, 1)
    return layout


def column(parent=None, padding=0, spacing=12):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(spacing)
    return layout


def panel(parent, title=None):
    frame = QFrame(objectName="panel")
    layout = column(frame, 17)
    if title:
        layout.addWidget(label(title, "section"))
    parent.addWidget(frame)
    return layout


def scroller():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    body = QWidget()
    scroll.setWidget(body)
    layout = column(body)
    layout.setContentsMargins(0, 0, 8, 8)
    layout.setAlignment(Qt.AlignTop)
    return scroll, layout


def stylesheet(dark):
    ink, muted = ("#eef2ff", "#abb6ca") if dark else ("#18213b", "#58677e")
    bg, paper = ("#141923", "#1e2635") if dark else ("#f6f8fc", "#ffffff")
    border, tint = ("#344255", "#293b60") if dark else ("#dfe5f1", "#e7eeff")
    accent = "#99baff" if dark else "#2359d5"
    return f"""
    QWidget {{
        color: {ink}; background: transparent; font-family: "Segoe UI", "Microsoft YaHei UI";
        font-size: 14px; selection-background-color: #255be0; selection-color: white;
    }}
    QMainWindow, QDialog, QScrollArea, QScrollBar {{ background: {bg}; }}
    #rail {{ background: {paper}; border-right: 1px solid {border}; }}
    #panel {{ background: {paper}; border: 1px solid {border}; border-radius: 12px; }}
    QLabel#title {{ font-size: 31px; font-weight: 700; }}
    QLabel#brand {{ font-size: 21px; font-weight: 700; }}
    QLabel#metric {{ font-size: 24px; font-weight: 600; }}
    QLabel#section {{ font-size: 16px; font-weight: 600; }}
    QLabel#subtle {{ color: {muted}; font-size: 13px; }}
    QLabel#accent {{ color: {accent}; font-size: 13px; font-weight: 600; }}
    QLabel#key {{ background: {bg}; border: 1px solid {border}; border-radius: 5px;
                  padding: 3px 7px; font-size: 13px; font-weight: 600; }}
    QPushButton, QLineEdit, QComboBox, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QListWidget {{
        background: {paper}; border: 1px solid {border}; border-radius: 6px;
        min-height: 22px; padding: 5px 10px;
    }}
    QComboBox QAbstractItemView, QToolTip, QMenu {{ background: {paper}; color: {ink}; }}
    QComboBox::drop-down {{ border: none; width: 28px; }}
    QComboBox::down-arrow {{ image: none; }}
    QScrollBar:vertical {{ width: 10px; }}
    QScrollBar::handle:vertical {{ background: {border}; min-height: 34px; border-radius: 5px; }}
    QScrollBar::handle:vertical:hover {{ background: {muted}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator {{ width: 12px; height: 12px; border-radius: 4px; background: {paper};
                             border: 2px solid {muted}; }}
    QCheckBox::indicator:checked {{ background: #255be0; border-color: #255be0; }}
    QCheckBox::indicator:disabled {{ border-color: {border}; }}
    QCheckBox::indicator:checked:disabled {{ background: {muted}; }}
    QPushButton:hover, QPushButton:checked, QListWidget::item:hover {{ background: {tint}; }}
    QPushButton#nav {{ text-align: left; padding: 9px 13px; background: transparent;
                      border: 1px solid transparent; font-size: 15px; }}
    QPushButton#nav:hover {{ background: {bg}; }}
    QPushButton#nav:checked {{ background: {tint}; color: {accent}; font-weight: 600; }}
    QPushButton#primary {{ background: #255be0; color: white; font-weight: 600; border-color: #255be0; }}
    QPushButton#primary:hover {{ background: #174dc9; }}
    QPushButton#link {{ color: {accent}; border-color: transparent; background: transparent; }}
    QPushButton#link:hover {{ background: {tint}; }}
    QPushButton:disabled, QCheckBox:disabled {{ color: {muted}; }}
    QPushButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus,
    QSpinBox:focus, QDoubleSpinBox:focus, QListWidget:focus {{ border-color: {accent}; }}
    QTabWidget::pane {{ border: 0; }}
    QTabBar::tab {{ padding: 8px 13px; border-bottom: 2px solid {border}; color: {muted}; }}
    QTabBar::tab:selected {{ border-color: {accent}; color: {accent}; font-weight: 600; }}
    QProgressBar {{ border: none; background: {border}; border-radius: 3px; }}
    QProgressBar::chunk {{ background: #3974ff; border-radius: 3px; }}
    """
