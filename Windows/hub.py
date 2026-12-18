"""Windows tray companion. Closing the library never stops the dictation controller."""
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QToolTip, QWidget,
)

import library
import writing_tools
import storage as store
from hud import icon
from hub_settings import Settings
from hub_widgets import (
    TranscriptText, button, column, combo, ensure_visible, is_chinese, label, panel, row, scroller,
    stylesheet, trigger_name,
)


def glyph(code, color):
    image = QPixmap(36, 36)
    image.fill(Qt.transparent)
    image.setDevicePixelRatio(2)
    with QPainter(image) as p:
        font = QFont("Segoe MDL2 Assets")
        font.setPixelSize(16)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(image.rect().adjusted(0, 0, -18, -18), Qt.AlignCenter, code)
    return QIcon(image)


class ActivityMap(QWidget):
    """Monday-based calendar with local dates and the same bins as Overview.swift."""
    def __init__(self, daily, zh, dark):
        super().__init__()
        self.daily = daily
        self.zh = zh
        self.today = date.today()
        self.start = self.today - timedelta(days=24 * 7 + self.today.weekday())
        self.colors = (["#303e56", "#2d5291", "#3364c3", "#588cff", "#99baff"] if dark else
                       ["#edf1f8", "#cfdeff", "#9ab9ff", "#5e90ff", "#255be0"])
        self.setMouseTracking(True)
        self.setFixedHeight(169)
        self.setAccessibleName("近 25 周听写次数" if zh else "Dictations over the last 25 weeks")

    @property
    def pitch(self):
        return (self.width() - 42) / 25

    def mouseMoveEvent(self, event):
        x, y = event.position().toTuple()
        week = int((x - 34) // self.pitch)
        weekday = int(y // 19)
        day = self.start + timedelta(days=7 * week + weekday)
        if 0 <= week < 25 and 0 <= weekday < 7 and day <= self.today:
            n = self.daily[day]
            text = f"{day}  ·  {n} 次听写" if self.zh else f"{day}  ·  {n} dictation{'s' if n != 1 else ''}"
            QToolTip.showText(event.globalPosition().toPoint(), text, self)
        else:
            QToolTip.hideText()

    def paintEvent(self, event):
        days = ["一", "三", "五", "日"] if self.zh else ["Mon", "Wed", "Fri", "Sun"]
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            font = self.font()
            font.setPixelSize(12)
            p.setFont(font)
            ink = self.palette().text().color()
            ink.setAlpha(175)
            p.setPen(ink)
            for i, caption in enumerate(days):
                p.drawText(0, 14 + i * 38, caption)
            for i in range(175):
                day = self.start + timedelta(days=i)
                if day > self.today:
                    break
                x = 34 + (i // 7 + .5) * self.pitch
                y = 19 * (i % 7) + 10
                n = self.daily[day]
                index = sum(n >= k for k in (1, 3, 7, 15))
                p.setPen(QPen(QColor(self.colors[-1]), 1.5) if day == self.today else Qt.NoPen)
                p.setBrush(QColor(self.colors[index]))
                side = min(15, self.pitch - 4)
                p.drawRoundedRect(QRectF(x - side / 2, y - side / 2, side, side), 3, 3)
                if i % 7 == 0 and day.day <= 7:
                    p.setPen(ink)
                    caption = f"{day.month}月" if self.zh else day.strftime("%b")
                    p.drawText(QRectF(min(x - 20, self.width() - 40), 142, 40, 18), Qt.AlignCenter, caption)


class AddWords(QDialog):
    def __init__(self, hub):
        super().__init__(hub)
        self.hub = hub
        self.setWindowTitle(hub.t("New terms", "新词"))
        self.resize(490, 365)
        body = column(self, 22)
        body.addWidget(label(hub.t("Add terms", "添加词条"), "section"))
        body.addWidget(label(hub.t('Separate terms with commas, tabs or new lines. Quote names containing commas.',
                                   "用逗号、制表符或换行分隔词条。含逗号的短语请用英文双引号括起来。"), "subtle", True))
        self.terms = QPlainTextEdit(placeholderText='FlowType, 飞书, "Smith, Jane"')
        self.terms.setTabChangesFocus(True)
        body.addWidget(self.terms)
        self.message = label("", "subtle", True)
        body.addWidget(self.message)
        save = button(hub.t("Add terms", "添加词条"), self.submit, "primary")
        save.setDefault(True)
        body.addLayout(row(button(hub.t("Import CSV…", "导入 CSV…"), self.import_file), None,
                           button(hub.t("Cancel", "取消"), self.reject), save))
        self.terms.setFocus()

    def import_file(self):
        t = self.hub.t
        name, _ = QFileDialog.getOpenFileName(self, t("Import terms", "导入词条"), "", "*.csv *.txt")
        if not name:
            return
        try:
            with Path(name).open("rb") as f:
                data = f.read(1_048_577)
            if len(data) > 1_048_576:
                self.message.setText(t("Choose a file up to 1 MB.", "请选择不超过 1 MB 的文件。"))
                return
            # Re-quote parsed values so a header in a second imported CSV is
            # dropped and its literal commas survive the editable preview.
            words = library.parse_terms(data.decode("utf-8-sig"), self.hub.zh)
            self.terms.appendPlainText("\n".join('"' + word.replace('"', '""') + '"' for word in words))
            self.message.clear()
        except (OSError, UnicodeError):
            self.message.setText(t("Choose a UTF-8 CSV or text file.", "请选择 UTF-8 编码的 CSV 或文本文件。"))
        except ValueError as exc:
            self.message.setText(str(exc))

    def submit(self):
        try:
            words = library.parse_terms(self.terms.toPlainText(), self.hub.zh)
            if not words:
                self.message.setText(self.hub.t("Enter at least one term.", "请至少输入一个词条。"))
            elif self.hub.update_terms(words):
                self.accept()
        except ValueError as exc:
            self.message.setText(str(exc))


class Hub(QMainWindow):
    changed = Signal()
    preview = Signal(float)
    _loaded = Signal(int, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("FlowType")
        self.setWindowIcon(icon())
        self.setMinimumSize(795, 510)
        self.resize(1080, 755)
        self.page = "home"
        self.ready = self.recording = False
        self.gpu_state = None
        self.editor = None
        self.generation = 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        QApplication.instance().aboutToQuit.connect(self.pool.waitForDone)
        self._loaded.connect(self._receive)
        self.timer = QTimer(self, singleShot=True, interval=150)
        self.timer.timeout.connect(self.filter)
        for key, action in [
            ("Ctrl+1", lambda: self.open_page("home")),
            ("Ctrl+2", lambda: self.open_page("history")),
            ("Ctrl+3", lambda: self.open_page("dictionary")),
            ("Ctrl+,", lambda: self.open_page("settings")),
            ("Ctrl+F", self.find), ("Ctrl+N", self.add_words), ("Ctrl+W", self.close),
            ("Ctrl+R", self.refresh), ("F5", self.refresh),
        ]:
            QShortcut(QKeySequence(key), self).activated.connect(action)

    def t(self, en, cn):
        return cn if self.zh else en

    def closeEvent(self, event):
        self.hide()
        self.timer.stop()
        self.generation += 1
        self.pool.clear()
        self.editor = None
        self.display = None
        if self.centralWidget():
            self.takeCentralWidget().deleteLater()
        event.ignore()

    def set_status(self, ready, recording, level=0.0, gpu_state=None):
        self.ready = ready
        self.recording = recording
        self.gpu_state = gpu_state
        if not self.centralWidget():
            return
        if self.editor:
            self.editor.set_meter(recording, level)
        if recording:
            state = self.t("Recording", "录音中")
        elif gpu_state == "sleeping":
            state = self.t("Model asleep", "语音模型已休眠")
        elif gpu_state == "parking":
            state = self.t("Freeing GPU memory", "正在释放显存")
        elif gpu_state == "waking":
            state = self.t("Waking model…", "正在唤醒模型…")
        elif not ready:
            state = self.t("Waiting for service", "等待识别服务")
        else:
            state = self.t("Ready to dictate", "可以开始听写")
        self.status.setText(state)
        self.dot.setStyleSheet("color: " + ("#e05b4d" if recording else "#25b583" if ready else "#efa335"))

    def present(self):
        self.showNormal() if self.isMinimized() else self.show()
        ensure_visible(self)
        self.raise_()
        self.activateWindow()

    def reopen(self, *, home=False):
        # Re-launch keeps the current page. The tray opens Home unless the
        # user is editing preferences, just like the Mac status menu.
        if self.centralWidget() is None or (home and not self.editor):
            self.open_page()
        else:
            self.present()

    def open_page(self, name="home"):
        if self.editor and name == "settings":
            # Reopening settings from the tray should preserve the current draft.
            self.present()
            return
        self.timer.stop()
        self.pool.clear()
        self.generation += 1
        self.config = store.settings()
        self.zh = is_chinese(self.config)
        theme = self.config.get("appearance", "system")
        self.dark = (QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
                     if theme == "system" else theme == "dark")
        self.page = name if name in ("home", "history", "dictionary") else "settings"
        self.editor = None
        self.display = None
        self.setStyleSheet(stylesheet(self.dark))
        t = self.t
        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        rail = QFrame(objectName="rail")
        rail.setFixedWidth(189)
        nav = column(rail, 13, 5)
        nav.setContentsMargins(13, 34, 13, 16)
        brand = label("FlowType", "brand")
        logo = label("")
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        nav.addLayout(row(None, logo, brand, None))
        nav.addSpacing(23)
        names = {
            "home": (t("Home", "首页"), "\ue80f", "Ctrl+1"),
            "history": (t("History", "历史记录"), "\ue81c", "Ctrl+2"),
            "dictionary": (t("Dictionary", "词典"), "\ue82d", "Ctrl+3"),
            "settings": (t("Settings", "设置"), "\ue713", "Ctrl+,"),
        }
        for page, (title, code, key) in names.items():
            if page == "settings":
                nav.addStretch()
                self.dot = label("●")
                self.status = label("", "subtle")
                nav.addLayout(row(None, self.dot, self.status, None))
                nav.addSpacing(10)
            tab = button("  " + title, lambda checked=False, p=page: self.open_page(p), "nav")
            tab.setIcon(glyph(code, "#dce6ff" if self.dark else "#354568"))
            tab.setToolTip(key)
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
            tab.setChecked(page == self.page)
            nav.addWidget(tab)
        outer.addWidget(rail)
        self.body = column(spacing=17)
        self.body.setContentsMargins(32, 28, 24, 20)
        outer.addLayout(self.body, 1)
        self.setCentralWidget(central)
        title = t("Type with your voice", "说话就能打字") if self.page == "home" else names[self.page][0]
        self.header = row(label(title, "title"), None)
        self.body.addLayout(self.header)
        if self.page == "settings":
            self.editor = Settings(self.config, self.zh, name)
            self.editor.preview.connect(self.preview.emit)
            self.editor.saved.connect(self.saved)
            self.editor.cancelled.connect(lambda: self.open_page("home"))
            self.editor.review_requested.connect(self.run_review)
            self.body.addWidget(self.editor)
        elif self.page == "home":
            self.header.addWidget(button(t("History", "历史记录"), lambda: self.open_page("history")))
            self.body.addStretch()
            self.load(library.summary, self.overview)
        else:
            self.collection()
        self.set_status(self.ready, self.recording, gpu_state=self.gpu_state)
        self.present()

    def saved(self):
        self.changed.emit()
        self.open_page("home")

    def run_review(self):
        def review():
            store.review_week()
            return True

        self.editor.review.setEnabled(False)
        self.load(review, self.editor.reviewed)

    def refresh(self):
        if self.page == "home":
            self.open_page("home")
        elif self.page != "settings":
            self.filter()

    def load(self, read, display):
        # SQLite and weekly learning should not block the hotkey/UI thread.
        self.generation += 1
        generation = self.generation
        self.display = display

        def work():
            try:
                value = read()
            except Exception:
                value = None
            if generation == self.generation:
                self._loaded.emit(generation, value)

        self.pool.clear()
        self.pool.start(work)

    def _receive(self, generation, value):
        if generation != self.generation:
            return
        if self.page == "home":
            self.body.takeAt(1)
        if value is None and not self.editor:
            target = self.body if self.page == "home" else self.listing
            target.addWidget(button(self.t("Couldn’t read history. Try again", "暂时无法读取历史，请重试"),
                                    self.refresh))
        else:
            self.display(value)

    def overview(self, stats):
        t = self.t
        scroll, body = scroller()
        self.body.addWidget(scroll)
        small = self.width() < 980
        main = column()
        side = column()
        if small:
            body.addLayout(main)
            body.addLayout(side)
        else:
            block = QWidget()
            block.setFixedWidth(215)
            block.setLayout(side)
            body.addLayout(row(main, block))
        side.setAlignment(Qt.AlignTop)
        main.setAlignment(Qt.AlignTop)

        def metric(box, title, value, unit=""):
            text = "—" if value is None else f"{value:,}" if isinstance(value, int) else value
            box.addLayout(row(label(text, "metric"), label(unit, "subtle"), None))
            box.addWidget(label(title, "subtle"))

        seconds = max(1, stats.audio_ms // 1000) if stats.audio_ms else None
        if seconds and seconds >= 3600:
            time, unit = seconds // 3600, t(f"hr {seconds % 3600 // 60} min", f"小时 {seconds % 3600 // 60} 分")
        elif seconds and seconds >= 60:
            time, unit = seconds // 60, t(f"min {seconds % 60} sec", f"分 {seconds % 60} 秒")
        else:
            time, unit = seconds, t("sec", "秒")
        metrics = [
            (t("Characters dictated", "口述字数"), stats.characters, t("chars", "字")),
            (t("Median input delay", "停录到输入 · 中位数"), stats.median_ms, t("ms", "毫秒")),
            (t("Average speed", "平均口述速度"), stats.rate, t("chars/min", "字 / 分钟")),
            (t("Total dictation time", "总口述时间"), time, unit),
        ]
        for n in (0, 2):
            pair = row()
            for item in metrics[n:n + 2]:
                tile = panel(pair)
                tile.setSpacing(5)
                metric(tile, *item)
                if item == metrics[1]:
                    tile.parentWidget().setToolTip(t("Based on the latest 100 confirmed pastes.",
                                                     "仅统计最近 100 次已确认的实际粘贴延迟。"))
            main.addLayout(pair)
        chart = panel(main)
        heatmap = ActivityMap(stats.daily, self.zh, self.dark)
        legend = row(label(t("Less", "少"), "subtle"))
        legend.setSpacing(4)
        for color in heatmap.colors:
            square = label("")
            square.setFixedSize(11, 11)
            square.setStyleSheet(f"background: {color}; border-radius: 2px")
            legend.addWidget(square)
        legend.addWidget(label(t("More", "多"), "subtle"))
        heading = row(label(t("Activity", "听写活动"), "section"), label(t("Last 25 weeks", "近 25 周"), "subtle"), None)
        heading.addLayout(legend)
        chart.addLayout(heading)
        chart.addWidget(heatmap)
        streaks = row()
        for caption, number in [
            (t("Active days", "活跃天数"), len(stats.daily)),
            (t("Current streak", "当前连续天数"), stats.streak),
            (t("Longest streak", "最长连续天数"), stats.longest),
        ]:
            tile = column(spacing=3)
            metric(tile, caption, number, t("day" if number == 1 else "days", "天"))
            streaks.addLayout(tile, 1)
        chart.addLayout(streaks)
        custom = len(self.config["vocabulary"])
        recent = len(store.read("memory.json").get("hotwords", []))
        report = panel(main)
        summary = column(spacing=4)
        summary.addWidget(label(t("Personalization", "个性化"), "section"))
        summary.addWidget(label(t(f"Custom terms · {custom}     Recent terms · {recent}",
                                  f"{custom} 个手动词条  ·  {recent} 个近期热词"), "subtle"))
        report.addLayout(row(summary, button(t("View report", "查看报告"), lambda: self.open_page("personalization"))))

        shortcuts = panel(side)
        shortcuts.addLayout(row(label(t("Shortcuts", "快捷键"), "section"), None,
                                button(t("Edit", "设置"), lambda: self.open_page("settings"), "link")))
        primary = trigger_name(self.config, self.zh)
        for caption, keys in [
            (t("Start or stop", "开始或结束听写"), primary),
            (t("Translate to English", "翻译成英文"), primary + t(" + Left Shift", " + 左 Shift")),
            (t("Cancel", "取消"), "Esc"), (t("Paste last result", "重贴上次结果"), "Ctrl + Alt + V"),
        ]:
            shortcuts.addWidget(label(caption, "subtle"))
            shortcuts.addLayout(row(label(keys, "key"), None))
        audio = panel(side, t("Microphone", "麦克风"))
        audio.addWidget(label(self.config.get("microphone") or t("System default", "系统默认"), "subtle", True))
        audio.addWidget(button(t("Audio settings", "音频设置"), lambda: self.open_page("audio")))

    def collection(self):
        t = self.t
        if self.page == "history":
            self.header.addWidget(label(t("Saved only on this PC", "仅保存在这台电脑上"), "subtle"))
            self.header.addWidget(button(t("Refresh", "刷新"), self.refresh))
            kinds = {"all": t("All", "全部"), "dictate": t("Dictation", "听写"),
                     "translate": t("Translation", "翻译"), "edited": t("Edited", "已改写")}
        else:
            self.header.addWidget(button(t("Writing tools", "写作工具"), lambda: writing_tools.show(self)))
            self.header.addWidget(button(t("+  New term", "+  新词"), self.add_words, "primary"))
            kinds = {"all": t("All", "全部"), "custom": t("Custom", "手动添加"), "learned": t("Learned", "自动添加")}
        self.kind = combo(kinds, "all")
        self.kind.setMinimumWidth(146)
        self.kind.setAccessibleName(t("Filter", "筛选"))
        self.search = QLineEdit(placeholderText=t("Search · Ctrl+F", "搜索 · Ctrl+F"), clearButtonEnabled=True)
        self.kind.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(lambda: self.timer.start())
        self.body.addLayout(row(self.kind, self.search))
        self.scroll = None
        self.filter()

    def find(self):
        if self.page not in ("history", "dictionary"):
            self.open_page("history")
        self.search.setFocus()
        self.search.selectAll()

    def filter(self):
        self.timer.stop()
        if self.scroll:
            self.body.removeWidget(self.scroll)
            self.scroll.deleteLater()
        self.scroll, self.listing = scroller()
        self.body.addWidget(self.scroll)
        self.day = None
        self.seen_ids = set()
        self.offset = 0
        self.more = None
        self.show_more()

    def show_more(self):
        if self.more:
            self.listing.removeWidget(self.more)
            self.more.deleteLater()
            self.more = None
        query = self.search.text().strip()
        kind = self.kind.currentData()
        offset = self.offset
        if self.page == "history":
            self.load(lambda: library.records(query, kind, 51, offset), self.show_items)
        else:
            custom = store.settings()["vocabulary"]
            learned = store.read("memory.json").get("hotwords", [])
            entries = []
            seen = set()
            for source, terms in [("custom", reversed(custom)), ("learned", learned)]:
                for word in terms:
                    if word.lower() in seen:
                        continue
                    seen.add(word.lower())
                    if kind in ("all", source) and query.lower() in word.lower():
                        entries.append((word, source))
            self.show_items(entries[offset:offset + 51])

    def show_items(self, items):
        t = self.t
        if not items and not self.offset:
            if self.search.text() or self.kind.currentData() != "all":
                message = t("No matches. Try another word or filter.", "没有匹配项，请尝试其他词语或筛选条件。")
            elif self.page == "history":
                primary = trigger_name(self.config, self.zh)
                message = t(f"Dictate with {primary} to see your text here.", f"用 {primary} 完成听写后，文字会出现在这里。")
            else:
                message = t("Add names, products or technical terms to use in your next dictation.",
                            "添加常用的人名、产品或专业术语，下一次听写就能用。")
            panel(self.listing).addWidget(label(message, "subtle", True))
        for item in items[:50]:
            self.offset += 1
            if self.page == "history":
                if item["id"] in self.seen_ids:
                    continue
                self.seen_ids.add(item["id"])
                self.transcript(item)
            else:
                self.term(*item)
        if len(items) > 50:
            self.more = button(t("Load more", "加载更多"), self.show_more)
            self.listing.addWidget(self.more)

    def transcript(self, item):
        t = self.t
        created = datetime.fromtimestamp(item["created"])
        if self.day != created.date():
            self.day = created.date()
            ago = (date.today() - self.day).days
            caption = {0: t("Today", "今天"), 1: t("Yesterday", "昨天")}.get(ago, str(self.day))
            self.listing.addWidget(label(caption, "section"))
        status = item["status"]
        if item["mode"] == "translate":
            badge = t("Translated", "已译英") if status == "ok" else t("Translation unavailable", "翻译未完成")
        else:
            badge = {"snippet": t("Snippet", "快捷短语"), "fast": t("Fast path", "短句加速"), "raw": t("Verbatim", "原样"),
                     "guarded": t("Safety fallback", "校验回退"), "timeout": t("Local fallback", "本地回退"),
                     "error": t("Local fallback", "本地回退"), "offline": t("Local cleanup", "本地整理"),
                     "ok": t("Polished", "已润色")}.get(status, t("Dictation", "听写"))
        if item["final"]:
            badge += t("  ·  Edited", "  ·  已改写")
        result = item["final"] or item["output"]
        box = panel(self.listing)
        more = button(t("Details", "详情"), lambda: expand(), "link")
        more.setCheckable(True)
        box.addLayout(row(label(created.strftime("%H:%M"), "subtle"), label(badge, "accent"), None,
                          self.copy_button(result), more))
        body = TranscriptText(result, expanded=False)
        box.addWidget(body)
        details = QWidget()
        details.hide()
        box.addWidget(details)

        def expand():
            show = more.isChecked()
            body.expanded = show
            body.adjust()
            if show and not details.layout():
                content = column(details, spacing=8)
                content.addWidget(button(t("Add correction", "添加纠错"), lambda: writing_tools.show(
                    self, item["output"] if item["final"] else item["raw"], result)))
                for key, title in [("output", t("Before edits", "输入时")), ("raw", t("Original transcript", "识别原稿"))]:
                    if key == "output" and not item["final"]:
                        continue
                    content.addLayout(row(label(title, "subtle"), None, self.copy_button(item[key])))
                    content.addWidget(TranscriptText(item[key]))
                timing = [f"{t('Speech', '识别')} {item['asr_ms']} ms", f"{t('Polish', '润色')} {item['polish_ms']} ms"]
                if item["total_ms"] is not None:
                    timing.append(f"{t('Input delay', '停录到输入')} {item['total_ms']} ms")
                content.addWidget(label("   ·   ".join(timing), "subtle", True))
            details.setVisible(show)

    def copy_button(self, text):
        def copy():
            QApplication.clipboard().setText(text)
            btn.setText(self.t("Copied", "已复制"))
            QTimer.singleShot(1300, btn, lambda: btn.setText(self.t("Copy", "复制")))

        btn = button(self.t("Copy", "复制"), copy)
        return btn

    def add_words(self):
        if self.page != "dictionary":
            self.open_page("dictionary")
        if AddWords(self).exec() == QDialog.Accepted:
            self.kind.setCurrentIndex(0)
            self.search.clear()
            self.filter()

    def term(self, word, kind):
        t = self.t
        custom = kind == "custom"
        source = t("Custom", "手动添加") if custom else t("Learned", "近期热词")

        def change():
            if custom:
                prompt = QMessageBox(self)
                prompt.setWindowTitle(t("Remove term", "移除词条"))
                prompt.setTextFormat(Qt.PlainText)
                prompt.setText(t(f'Remove “{word}” from custom terms?', f"从手动词典移除“{word}”？"))
                prompt.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
                prompt.setDefaultButton(QMessageBox.Cancel)
                if prompt.exec() != QMessageBox.Yes:
                    return
            if self.update_terms([word], custom):
                self.filter()

        entry = label(word, "", True)
        entry.setTextInteractionFlags(Qt.TextSelectableByMouse)
        action = button(t("Remove", "移除") if custom else t("Pin", "固定"), change)
        line = panel(self.listing)
        line.setContentsMargins(16, 10, 12, 10)
        line.addLayout(row(entry, None, label(source, "subtle"), action))

    def update_terms(self, words, remove=False):
        cfg = store.settings()
        if remove:
            cfg["vocabulary"] = [w for w in cfg["vocabulary"] if w.lower() != words[0].lower()]
        else:
            cfg["vocabulary"] = library.merge_terms(cfg["vocabulary"], words)
        try:
            store.write("config.json", cfg)
        except OSError:
            QMessageBox.warning(self, "FlowType", self.t("Couldn’t save terms.", "词条保存失败。"))
            return False
        self.changed.emit()
        return True
