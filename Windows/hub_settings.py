"""Windows preference editor. Drafts, including key changes, live until Save or Cancel."""
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDoubleSpinBox, QFileDialog, QLineEdit, QListWidget, QProgressBar,
    QSpinBox, QTabWidget, QWidget,
)

import library
import storage as store
from hub_widgets import (
    GPU_IDLE_CHOICES, CheckBox, button, column, combo, gpu_idle_minutes, label, panel, row, scroller, trigger_name,
)


_PRESETS = {
    "deepseek": ("openai", "https://api.deepseek.com/v1", "deepseek-flash"),
    "gemini": ("gemini", "https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash-lite"),
    "gemini3": ("gemini", "https://generativelanguage.googleapis.com/v1beta", "gemini-3.5-flash-lite"),
    "local": ("openai", "http://127.0.0.1:49362/v1", "local-qwen3"),
    "custom": ("openai", "https://api.openai.com/v1", ""),
}

_NOTES = {
    "陈述句末尾带句号": "Use periods at the end of statements.",
    "短消息末尾省略句号": "Omit the final period in short messages.",
    "中英文之间留空格": "Add spaces between Chinese and English.",
    "中英文之间不加空格": "Skip spaces between Chinese and English.",
    "长句按意群分行": "Break long sentences into lines by thought.",
    "短消息保持单段": "Keep short messages in one paragraph.",
    "润色超时较多，优先切换快模型，或适当增加 timeout_ms。":
        "Polishing often times out. Try a faster model or a longer timeout.",
    "润色中位耗时超过 650 毫秒，建议使用 Flash 模型并关闭深度思考。":
        "Median polishing time exceeds 650 ms. Try a Flash model with thinking turned off.",
    "识别中位耗时超过 350 毫秒，长句可在自然停顿处分段。":
        "Median transcription time exceeds 350 ms. Pause naturally to split long sentences.",
    "总耗时波动较大，若句尾完整，可尝试把尾音上限调至 0.2 秒。":
        "Latency varies. If word endings sound complete, try a 0.2 s recording tail.",
}


class Settings(QWidget):
    preview = Signal(float)
    saved = Signal()
    cancelled = Signal()
    review_requested = Signal()

    def __init__(self, config, zh, tab="general"):
        super().__init__()
        self.config = config | {"gpu_idle_minutes": gpu_idle_minutes(config)}
        self.zh = zh
        self.values = {}
        self.removed = set()
        self.stored = set(store.read("keys.json"))
        root = column(self, spacing=16)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        t = self.t
        for title, build in [
            (t("General", "常规"), self.general), (t("Audio", "音频"), self.audio),
            (t("Speech && polish", "识别与润色"), self.speech), (t("Paste targets", "粘贴目标"), self.paste),
            (t("Personalization", "个性化"), self.personal),
        ]:
            scroll, body = scroller()
            body.setContentsMargins(0, 15, 8, 6)
            build(body)
            self.tabs.addTab(scroll, title)
        self.tabs.currentChanged.connect(self.current_tab)
        self.tabs.setCurrentIndex({"audio": 1, "speech": 2, "paste": 3, "personalization": 4}.get(tab, 0))
        self.message = label("", "subtle", True)
        root.addLayout(row(self.message, None, button(t("Cancel", "取消"), self.cancelled.emit),
                           button(t("Save", "保存"), self.save, "primary")))
        for key, action in [("Ctrl+S", self.save), ("Escape", self.cancelled.emit)]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)

    def t(self, en, cn):
        return cn if self.zh else en

    def current_tab(self, index):
        if index == 1:
            self.scan()

    def choice(self, parent, key, title, labels):
        widget = combo(labels, self.config.get(key))
        widget.setAccessibleName(title)
        widget.setFixedWidth(235)
        self.values[key] = widget.currentData
        parent.addLayout(row(label(title), None, widget))
        return widget

    def toggle(self, parent, key, title, description):
        check = CheckBox(title)
        check.setChecked(bool(self.config.get(key)))
        parent.addWidget(check)
        parent.addWidget(label(description, "subtle", True))
        self.values[key] = check.isChecked
        return check

    def number(self, parent, key, title, suffix, low, high, step, scale=1):
        field = QSpinBox() if isinstance(step, int) else QDoubleSpinBox()
        field.setRange(low, high)
        field.setButtonSymbols(field.ButtonSymbols.PlusMinus)
        field.setSingleStep(step)
        field.setSuffix(suffix)
        field.setValue(round(self.config[key] * scale) if scale != 1 else self.config[key])
        field.setFixedWidth(125)
        field.setAccessibleName(title)
        self.values[key] = field.value if scale == 1 else lambda: field.value() / scale
        parent.addLayout(row(label(title), None, field))
        return field

    def general(self, body):
        t = self.t
        box = panel(body, t("General", "常规"))
        system = t("System default", "跟随系统")
        self.choice(box, "language", t("App language", "界面语言"),
                    {"system": system, "en": "English", "zh-Hans": "简体中文"})
        self.choice(box, "appearance", t("Appearance", "外观"),
                    {"system": system, "light": t("Light", "浅色"), "dark": t("Dark", "深色")})
        self.quick = QLineEdit(placeholderText=t("Name, product or technical term", "人名、产品或术语"))
        self.quick.setFixedWidth(235)
        box.addLayout(row(label(t("Add a term", "快捷加词")), None, self.quick))
        box = panel(body, t("Shortcuts", "快捷键"))
        hotkey = self.choice(box, "trigger_key", t("Start or stop dictation", "开始或结束听写"),
                             {"rctrl": t("Right Ctrl", "右 Ctrl"), "f8": "F8"})
        self.choice(box, "trigger", t("Trigger mode", "触发方式"),
                    {"tap": t("Tap to toggle", "轻按开关"), "dual": t("Tap or hold", "轻按或长按")})
        keys = label("", "key")

        def translate():
            name = trigger_name({"trigger_key": hotkey.currentData()}, self.zh)
            keys.setText(name + t(" + Left Shift", " + 左 Shift"))

        hotkey.currentIndexChanged.connect(translate)
        translate()
        box.addLayout(row(label(t("Translate to English", "翻译成英文")), None, keys))
        box.addLayout(row(label(t("Cancel", "取消")), None, label("Esc", "key")))
        box.addLayout(row(label(t("Paste last result", "重贴上次结果")), None, label("Ctrl + Alt + V", "key")))
        box.addWidget(label(t("Translation requires a polishing model. If it fails, you get the original transcript.",
                              "翻译需要配置润色模型。翻译不可用时保留原稿。"), "subtle", True))

    def paste(self, body):
        t = self.t
        box = panel(body, t("Allow a paste without a readable field", "允许在无法读取输入框时直接粘贴"))
        box.addWidget(label(t(
            "Select trusted apps that hide their input field. FlowType cannot verify these pastes or learn edits. "
            "In terminals, pasted line breaks can run commands.",
            "仅添加隐藏输入框的可信应用。FlowType 无法确认粘贴结果或学习改写。粘贴到终端时，换行符可能直接执行命令。"),
            "subtle", True))
        self.apps = QListWidget()
        self.apps.setMinimumHeight(160)
        self.apps.addItems(self.config.get("paste_apps", []))
        self.values["paste_apps"] = self.app_paths
        box.addWidget(self.apps)
        remove = button(t("Remove", "移除"), lambda: self.apps.takeItem(self.apps.currentRow()))
        remove.setEnabled(False)
        self.apps.currentRowChanged.connect(lambda index: remove.setEnabled(index >= 0))
        box.addLayout(row(button(t("Add app…", "添加应用…"), self.add_apps), remove, None))

    def app_paths(self):
        return [self.apps.item(n).text() for n in range(self.apps.count())]

    def add_apps(self):
        paths, _ = QFileDialog.getOpenFileNames(self, self.t("Add apps", "添加应用"), "", "*.exe")
        seen = {os.path.normcase(p) for p in self.app_paths()}
        for name in paths:
            path = Path(name)
            if path.is_absolute() and path.suffix.lower() == ".exe" and os.path.normcase(name) not in seen:
                self.apps.addItem(str(path))
                seen.add(os.path.normcase(name))

    def audio(self, body):
        t = self.t
        box = panel(body, t("Input device", "输入设备"))
        self.mic = combo({"": t("System default", "系统默认")}, "")
        self.mic.setAccessibleName(t("Microphone", "麦克风"))
        self.mic.setMinimumContentsLength(10)
        self.mic.setSizeAdjustPolicy(self.mic.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        preferred = self.config.get("microphone", "")
        if preferred:
            self.mic.addItem(preferred, preferred)
            self.mic.setCurrentIndex(1)
        self.values["microphone"] = self.mic.currentData
        refresh = button(t("Refresh", "刷新"), self.scan)
        refresh.setFixedWidth(96)
        box.addLayout(row(self.mic, refresh))
        box.addWidget(label(t("If this device disconnects, FlowType uses the system default.",
                              "设备断开时自动使用系统默认输入。"), "subtle", True))
        self.meter = QProgressBar(textVisible=False)
        self.meter.setFixedHeight(7)
        self.meter.setValue(0)
        self.meter.setAccessibleName(t("Input level", "输入电平"))
        self.mic_state = label(t("Idle · Starts on demand", "待机 · 按需开启"), "subtle")
        box.addLayout(row(self.mic_state, self.meter))
        box = panel(body, t("Sound", "声音"))
        sound = self.toggle(box, "sound", t("Recording sounds", "录音提示音"),
                            t("Play distinct tones when recording starts and stops.", "开始和结束录音时播放不同的短音。"))
        volume = self.number(box, "sound_volume", t("Volume", "提示音音量"), "%", 10, 100, 5, 100)
        preview = button(t("Preview sounds", "试听提示音"), lambda: self.preview.emit(volume.value() / 100))
        box.addLayout(row(None, preview))
        for widget in (volume, preview):
            widget.setEnabled(sound.isChecked())
            sound.toggled.connect(widget.setEnabled)
        self.toggle(box, "mute", t("Mute other audio", "录音时静音"),
                    t("Mute supported output devices temporarily during recording.", "录音期间暂时静音，结束后恢复。"))

    def scan(self):
        from capture import microphones
        preferred = self.mic.currentData()
        self.mic.clear()
        self.mic.addItem(self.t("System default", "系统默认"), "")
        for name in microphones():
            self.mic.addItem(name, name)
        if preferred and self.mic.findData(preferred) < 0:
            self.mic.addItem(self.t("Disconnected · ", "已断开 · ") + preferred, preferred)
        self.mic.setCurrentIndex(max(0, self.mic.findData(preferred)))

    def set_meter(self, recording, level):
        self.mic_state.setText(self.t("Recording", "录音中") if recording else
                               self.t("Idle · Starts on demand", "待机 · 按需开启"))
        self.meter.setValue(int(level * 100) if recording else 0)

    def speech(self, body):
        t = self.t
        box = panel(body, t("Dictation", "听写"))
        self.gpu_idle = self.choice(
            box, "gpu_idle_minutes", t("GPU sleep", "显卡休眠"),
            {minutes: t(*labels) for minutes, labels in GPU_IDLE_CHOICES.items()},
        )
        sleep_hint = t("NVIDIA only. After the idle period, the model moves to system memory "
                       "and wakes automatically on your next dictation.",
                       "仅适用于 NVIDIA 显卡。空闲超时后，模型暂存到系统内存，下次听写自动唤醒。")
        self.gpu_idle.setAccessibleDescription(sleep_hint)
        box.addWidget(label(sleep_hint, "subtle", True))
        level = self.choice(box, "polish_level", t("Polishing level", "润色程度"),
                            {"raw": t("Verbatim", "原样"), "natural": t("Natural", "自然"),
                             "concise": t("Concise", "精简")})
        hint = label("", "subtle", True)
        box.addWidget(hint)
        style = self.toggle(box, "app_style", t("Match the app", "按应用调整风格"),
                            t("Adapt to chat, coding and email without translating.", "根据聊天、编程或邮件场景调整措辞。"))
        fast = self.toggle(box, "fast_path", t("Faster short phrases", "短句加速"),
                           t("In Natural mode, handle simple phrases locally.", "自然档下，在本机直接整理简单短句。"))

        def update():
            key = level.currentData()
            style.setEnabled(key != "raw")
            fast.setEnabled(key == "natural")
            hint.setText({
                "raw": t("Keep the transcript unchanged. Translation still uses your chosen model.",
                         "听写保留原稿。翻译快捷键仍会调用所选模型。"),
                "natural": t("Remove fillers and repetition while keeping your tone.", "去掉水词和重复，保留原有语气。"),
                "concise": t("Tighten wording while preserving meaning.", "精简措辞，保留原意。"),
            }[key])

        level.currentIndexChanged.connect(update)
        update()
        self.provider(panel(body, t("Polishing & translation", "润色与翻译")))
        box = panel(body, t("End of speech", "收尾"))
        self.number(box, "tail_seconds", t("Maximum time after stopping", "尾音上限"), " s", 0, 3, .05)
        self.number(box, "silence_ms", t("Stop after silence", "静音收尾"), " ms", 0, 1000, 10)
        box.addWidget(label(t("A zero maximum stops immediately. Zero silence disables early stopping.",
                              "尾音上限设为零会立即停止。静音收尾设为零会关闭提前停止。"), "subtle", True))
        box = panel(body, t("Chat recognition", "聊天区识别"))
        self.toggle(box, "chat_ocr", t("Allow local screen text recognition", "允许在本机识别聊天区文字"), t(
            "Read recent lines in supported chat windows for polishing. Only matching terms can reach the model. "
            "Screenshots are never saved or uploaded. Set lines to zero to disable.",
            "润色时在本机读取支持的聊天窗口下方文字。仅将匹配词提供给模型，截图不保存、不上传。行数设为零可关闭。"))
        self.number(box, "ocr_lines", t("Recent lines", "最下方行数"), "", 0, 20, 1)

    def provider(self, box):
        t = self.t
        cfg = self.config
        current = (cfg["provider"], cfg["base_url"].strip().rstrip("/"), cfg["model"])
        selected = next((name for name, value in _PRESETS.items() if current == value), "custom")
        if cfg["provider"] == "off":
            selected = "off"
        self.preset = combo({
            "off": t("Local transcription only", "仅本地转写"),
            "local": t("Local Qwen3 (experimental)", "本地 Qwen3（实验性）"),
            "deepseek": "DeepSeek Flash", "gemini": "Gemini 2.5 Flash Lite", "gemini3": "Gemini 3.5 Flash Lite",
            "custom": t("OpenAI-compatible API", "OpenAI 兼容接口"),
        }, selected)
        box.addWidget(self.preset)
        self.base = QLineEdit(placeholderText=t("Endpoint (HTTPS or localhost)", "接口地址（HTTPS 或本机）"))
        self.model = QLineEdit(placeholderText=t("Model name", "模型名称"))
        box.addWidget(self.base)
        box.addWidget(self.model)
        self.key = QLineEdit(echoMode=QLineEdit.Password)
        self.key.setAccessibleName(t("API key", "API 密钥"))
        self.remove_key = button(t("Remove key", "移除密钥"), self.drop_key)
        box.addLayout(row(self.key, self.remove_key))
        self.advice = label("", "subtle", True)
        self.advice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.advice)
        self.timeout = self.number(box, "timeout_ms", t("Request timeout", "请求超时"), " ms", 100, 15000, 100)
        self.previous_preset = selected
        self.base.textChanged.connect(self.update_key)
        self.preset.currentIndexChanged.connect(self.select_provider)
        self.select_provider()
        if selected == "custom":
            self.base.setText(current[1])
            self.model.setText(current[2])

    def select_provider(self):
        t = self.t
        name = self.preset.currentData()
        if self.previous_preset != name:
            if name == "local":
                self.timeout.setValue(10000)
            elif self.previous_preset == "local" and self.timeout.value() == 10000:
                self.timeout.setValue(1800)
        self.previous_preset = name
        _, base, model = _PRESETS.get(name, ("off", "", ""))
        self.base.setText(base)
        self.model.setText(model)
        self.base.setVisible(name == "custom")
        self.model.setVisible(name == "custom")
        self.update_key()
        if name == "off":
            hint = t("Local cleanup still works. Translation is off.", "仍可在本机整理文字。此模式不翻译。")
        elif name == "local":
            hint = t("Quit FlowType from the tray, then install the text model once from the project folder.",
                     "请先从托盘退出 FlowType，再在项目目录安装本地文本模型。") + "\n.\\Windows\\install.ps1 -LocalText"
        else:
            hint = t("The provider may receive your transcript, app name, window title, preceding text, "
                     "recent history, vocabulary and learned preferences. Audio stays on this PC. "
                     "Choose local transcription only to disable external requests.",
                     "模型可能接收转写、应用、标题、光标前文、近期记录、词条和偏好。音频留在本机。选择“仅本地转写”可停用外部请求。")
        self.advice.setText(hint)

    def endpoint(self):
        return self.base.text().strip().rstrip("/")

    def drop_key(self):
        self.removed.add(self.endpoint())
        self.update_key()

    def update_key(self):
        # Never populate a password edit with a stored key. Changing the endpoint
        # invalidates even an unsaved draft before a different host can be selected.
        self.key.clear()
        enabled = self.preset.currentData() not in ("local", "off")
        self.key.setVisible(enabled)
        endpoint = self.endpoint()
        saved = endpoint in self.stored - self.removed
        self.remove_key.setVisible(enabled and saved)
        if saved:
            prompt = self.t("API key saved · Type to replace", "密钥已保存 · 输入以更换")
        elif library.valid_endpoint(endpoint) and urlsplit(endpoint).hostname in ("127.0.0.1", "localhost"):
            prompt = self.t("API key · Optional for local servers", "API 密钥 · 本机服务可留空")
        else:
            prompt = self.t("API key · Leave blank for on-device processing", "API 密钥 · 留空使用本地处理")
        self.key.setPlaceholderText(prompt)

    def personal(self, body):
        t = self.t
        notes = store.read("memory.json")
        box = panel(body, t("Last 7 days", "最近 7 天"))
        n, m = notes.get("samples", 0), notes.get("edits", 0)
        box.addWidget(label(t(f"Dictations · {n}       Edits · {m}", f"{n} 条记录  ·  {m} 条改写")))
        stamp = notes.get("updated")
        if stamp:
            date = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
            box.addWidget(label(t("Last updated ", "上次更新 ") + date, "subtle"))
        self.review = button(t("Review now", "立即复盘"), self.review_requested.emit)
        box.addLayout(row(label(t("On-device review runs daily at 03:15 using saved settings.",
                                  "每天 03:15 按已保存的设置在本机复盘。"), "subtle", True), None, self.review))
        box = panel(body, t("Filler words", "个人口头禅"))
        self.toggle(box, "learn_fillers", t("Learn filler words", "学习口头禅"),
                    t("Learn which fillers you often delete and remove them when appropriate.",
                      "从你反复删去的口头禅中学习，润色时结合语境处理。"))
        if notes.get("fillers"):
            box.addWidget(label("  ·  ".join(notes["fillers"]), "", True))
        corrections = [f"{old}  →  {new}" for old, new in sorted(notes.get("corrections", {}).items())]
        for title, values in [
            (t("Common corrections", "常见纠错"), corrections),
            (t("Writing preferences", "表达偏好"), notes.get("preferences", [])),
            (t("Recent terms", "近期热词"), ["  ·  ".join(notes.get("hotwords", []))]),
            (t("Suggested adjustments", "调优建议"), notes.get("suggestions", [])),
        ]:
            box = panel(body, title)
            text = "\n".join(values if self.zh else [_NOTES.get(v, v) for v in values])
            box.addWidget(label(text or t("Waiting for more examples", "等待更多样本"), "subtle", True))

    def reviewed(self, ok):
        self.review.setEnabled(True)
        if not ok:
            self.message.setText(self.t("Couldn’t review local history.", "暂时无法复盘本地记录。"))
            return
        # Refresh the report without discarding unsaved preferences on any tab.
        index = 4
        draft = self.values["learn_fillers"]()
        scroll = self.tabs.widget(index)
        scroll.takeWidget().deleteLater()
        body = QWidget()
        content = column(body)
        content.setContentsMargins(0, 15, 8, 6)
        content.setAlignment(Qt.AlignTop)
        self.config["learn_fillers"] = draft
        self.personal(content)
        scroll.setWidget(body)

    def save(self):
        cfg = store.settings()
        cfg.update({key: read() for key, read in self.values.items()})
        try:
            terms = library.parse_terms(self.quick.text(), self.zh)
        except ValueError as exc:
            self.tabs.setCurrentIndex(0)
            self.message.setText(str(exc))
            return
        if terms:
            cfg["vocabulary"] = library.merge_terms(cfg["vocabulary"], terms)
        name = self.preset.currentData()
        if name == "off":
            cfg["provider"] = "off"
        else:
            cfg.update(provider=_PRESETS[name][0], base_url=self.endpoint(), model=self.model.text().strip())
            if not cfg["model"] or not library.valid_endpoint(cfg["base_url"]):
                self.tabs.setCurrentIndex(2)
                self.message.setText(self.t("Check the model and HTTPS endpoint.", "请检查模型名称和 HTTPS 地址。"))
                return
            if store.local_model(cfg) and not (store.SUPPORT / "local-model" / "qwen3.gguf").is_file():
                self.tabs.setCurrentIndex(2)
                self.message.setText(self.t("Install the local text model first.", "请先安装本地文本模型。"))
                return
        draft = self.key.text().strip() if name != "off" and not store.local_model(cfg) else ""
        try:
            if self.removed or draft:
                keys = store.read("keys.json")
                for endpoint in self.removed:
                    keys.pop(endpoint, None)
                if draft:
                    keys[cfg["base_url"]] = draft
                store.write("keys.json", keys)
            store.write("config.json", cfg)
        except OSError:
            self.message.setText(self.t("Couldn’t save. Check file permissions.", "未能保存，请检查文件权限。"))
            return
        self.key.clear()
        self.saved.emit()
