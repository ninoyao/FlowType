"""Tray application and the lifecycle of a dictation."""
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import suppress
from datetime import datetime, timedelta

import regex
import win32gui
from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMenu, QSystemTrayIcon
import writing_tools

import storage as store
from backend import ASR, Backend, Take, join
from capture import Recorder, cue
from hotkeys import Hotkeys, PowerEvents
from hub import Hub
from hub_widgets import ensure_visible, gpu_idle_minutes, is_chinese, trigger_name
from hud import Pill, icon
from target import Target, copy_text


def review_due(now, updated):
    scheduled = now.replace(hour=3, minute=15, second=0, microsecond=0)
    if now < scheduled:
        scheduled -= timedelta(days=1)
    return updated < scheduled.timestamp()


class Controller(QObject):
    dispatch = Signal(object)

    def __init__(self, app, *, desktop=True):
        super().__init__()
        self.dispatch.connect(self._dispatch, Qt.QueuedConnection)
        self.app = app
        self.desktop = desktop
        self.take = self.recorder = self.watch = None
        self.phase = "idle"
        self.last_delivery = ""
        self.ram = []
        self.retry_index = 0
        self.ready = self.hooks = self.closed = self.warming = False
        self.suggestion = None
        self.last_health = {}
        self.asr = ASR()
        self.backend = Backend()
        self.audio = ThreadPoolExecutor(1, "audio")
        self.recognition = ThreadPoolExecutor(1, "recognition")
        self.input = ThreadPoolExecutor(1, "focus")
        self.maintenance = ThreadPoolExecutor(1, "maintenance")
        self.keys = Hotkeys()
        self.keys.before_return = self.before_return
        self.keys.action.connect(self.action)
        self.keys.installed.connect(self._installed)
        self.hub = Hub()
        self.pill = Pill()
        self.pill.stop.connect(self.stop)
        self.pill.cancel.connect(self.cancel)
        self.hub.changed.connect(self.reload)
        self.hub.preview.connect(self.preview)
        self.icons = icon(), icon(True)
        app.setWindowIcon(self.icons[0])
        self.tray = QSystemTrayIcon(self.icons[0], self)
        self.menu = QMenu()
        self.tray_click = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self.tray_click.timeout.connect(self.show_tray_menu)
        self.menu.aboutToShow.connect(self.tray_click.stop)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.activate)
        self.menu.aboutToShow.connect(self.populate)
        self.meter = QTimer(self, interval=25)
        self.meter.timeout.connect(self.update_meter)
        self.timer = QTimer(self, interval=30000)
        self.timer.timeout.connect(self.refresh)
        self.gpu_timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self.gpu_timer.timeout.connect(self.park_gpu)
        self.gpu_state = None
        self.gpu_minutes = 0
        self.power = None
        self.reload()
        self.warm()
        if desktop:
            self.power = PowerEvents(self.hub, self.sleep)
            app.installNativeEventFilter(self.power)
            self.tray.show()
            self.keys.start()
            self.timer.start()
            self.review()
        app.aboutToQuit.connect(self.close)

    def _dispatch(self, fn):
        if not self.closed:
            fn()

    def then(self, future, handler):
        future.add_done_callback(lambda f: self.dispatch.emit(lambda: handler(f)))

    def t(self, en, cn):
        return cn if self.zh else en

    def note(self, en, cn):
        self.pill.message(self.t(en, cn), transient=True, zh=self.zh)

    def reload(self):
        self.cfg = store.settings()
        self.zh = is_chinese(self.cfg)
        self.keys.configure(self.cfg)
        self.tray.setToolTip("FlowType  ·  " + trigger_name(self.cfg, self.zh))
        minutes = gpu_idle_minutes(self.cfg)
        if self.gpu_minutes != minutes:
            self.gpu_minutes = minutes
            if not minutes and self.gpu_state in ("parking", "sleeping"):
                self.warm()
            self.schedule_gpu_sleep()
        self.then(self.backend.submit(self.backend.refresh()), self.health)

    def _installed(self, ok):
        self.hooks = ok
        if not ok:
            self.note("Shortcut unavailable. Use the tray menu.", "快捷键不可用，请使用托盘菜单")
        self.sync()

    def can_park_gpu(self):
        return (self.gpu_minutes > 0 and not self.closed and self.ready and not self.warming
                and self.gpu_state is None and not self.take and self.asr.device == "cuda")

    def schedule_gpu_sleep(self):
        self.gpu_timer.stop()
        if self.can_park_gpu():
            self.gpu_timer.start(self.gpu_minutes * 60_000)

    def park_gpu(self):
        if not self.can_park_gpu():
            return
        self.gpu_state = "parking"
        self.then(self.recognition.submit(self.asr.park), self.parked)
        self.sync()

    def parked(self, future):
        # A new take or disabling the timer may already have queued a wake
        # behind this operation. Do not overwrite that newer state.
        if self.gpu_state != "parking":
            return
        if not future.exception() and future.result():
            self.gpu_state = "sleeping"
        else:
            self.gpu_state = None
            self.ready = self.asr.device is not None
            self.schedule_gpu_sleep()
        self.sync()

    def warm(self):
        if not self.closed and not self.warming:
            self.gpu_timer.stop()
            self.warming = True
            if self.gpu_state in ("parking", "sleeping"):
                self.gpu_state = "waking"
            self.then(self.recognition.submit(self.asr.warm), self.warmed)

    def warmed(self, future):
        self.warming = False
        self.gpu_state = None
        self.ready = not future.exception()
        if not self.ready and not self.take:
            self.note("Speech model unavailable. Run setup again.", "识别模型不可用，请重新运行安装脚本")
        self.schedule_gpu_sleep()
        self.sync()

    def refresh(self):
        self.then(self.backend.submit(self.backend.refresh()), self.health)
        if not self.take:
            self.review()

    def review(self):
        def run():
            if review_due(datetime.now(), store.read("memory.json").get("updated", 0)):
                with store.db() as db:
                    has_history = db.execute("SELECT 1 FROM history LIMIT 1").fetchone()
                if has_history:
                    store.review_week()
        self.maintenance.submit(run)

    def health(self, future):
        if not future.exception():
            self.last_health = future.result()
        self.sync()

    def sync(self):
        recording = self.phase == "recording"
        self.keys.recording = recording
        self.keys.active = self.phase not in ("idle", "pasting")
        self.tray.setIcon(self.icons[recording])
        self.hub.set_status(self.ready, recording, gpu_state=self.gpu_state)
        if recording:
            self.meter.start()
        else:
            self.meter.stop()
        status = dict(pid=os.getpid(), hotkey=self.hooks, recording=recording,
                      asrDevice=self.asr.device, cudaFallback=self.asr.fallback, phase=self.phase,
                      gpuIdleMinutes=self.gpu_minutes, gpuState=self.gpu_state,
                      audioActive=bool(self.recorder and self.recorder.active), service=self.ready,
                      lastDelivery=self.last_delivery, triggerKey=self.cfg["trigger_key"],
                      localTextReady=self.last_health.get("local_text_ready", False),
                      cloudConfigured=self.last_health.get("cloud", False) and not store.local_model(self.cfg))
        with suppress(OSError):
            if status != store.read("status.json"):
                store.write("status.json", status)

    def update_meter(self):
        if self.recorder and self.phase == "recording":
            self.pill.meter.meter(self.recorder.level)
            self.hub.set_status(self.ready, True, self.recorder.level, self.gpu_state)

    def preview(self, volume):
        if not self.take:
            self.audio.submit(cue, volume)
            QTimer.singleShot(300, lambda: self.audio.submit(cue, volume, False)
                              if not self.closed and not self.take else None)

    def action(self, event):
        if event == "escape":
            self.cancel()
        elif event == "edit":
            if not self.take:
                self.start(editing=True)
            elif self.take.editing and self.phase == "recording":
                self.stop()
        elif event == "repaste":
            self.repaste()
        elif event in ("toggle", "translate", "release"):
            if self.phase == "recording":
                self.stop()
            elif event != "release" and not self.take:
                self.start(event == "translate")

    def prepare_recognition(self):
        self.gpu_timer.stop()
        if self.gpu_state or not self.ready:
            self.warm()

    def start(self, translate=False, editing=False):
        if self.closed or self.take:
            return
        cfg = self.cfg.copy()
        cfg["chat_ocr"] = bool(cfg.get("chat_ocr") and store.key_for(cfg)
                               and cfg["polish_level"] != "raw" and not store.local_model(cfg))
        if editing:
            cfg["chat_ocr"] = False
        take = self.take = Take(cfg, translate=translate, editing=editing)
        self.phase = "recording"
        take.target = self.capture_target(cfg)
        rec = self.recorder = Recorder(take)
        self.pill.starting(zh=self.zh)
        job = self.audio.submit(rec.run,
                                lambda: self.dispatch.emit(lambda: self.started(take)),
                                lambda wav: self.dispatch.emit(lambda: self.segment(take, wav)))
        # Capture immediately, even while a transfer is in progress. Qt
        # dispatches segments later, behind the wake on the serial ASR queue.
        self.prepare_recognition()
        self.sync()
        self.then(job, lambda f: self.recorded(take, f))

    def capture_target(self, cfg=None):
        # A previous UIA operation may still be running on the input worker.
        # Don't adopt a new foreground window while waiting for it.
        hwnd = win32gui.GetForegroundWindow() if self.desktop else None
        return self.input.submit(Target.capture, cfg, expected=hwnd)

    def started(self, take):
        if self.take is take and self.phase == "recording":
            text = self.t("Translate to English", "译为英文") if take.translate else self.t("Recording", "录音中")
            if take.editing:
                text = self.t("Speak your edit", "说出修改要求")
            self.pill.message(text, recording=True, translating=take.translate, zh=self.zh)
            self.sync()

    def stop(self):
        if self.phase == "recording":
            self.phase = "stopping"
            self.take.stopped = time.monotonic()
            self.recorder.stop.set()
            self.pill.finishing()
            self.sync()

    def sleep(self):
        self.keys.reset()
        self.watch = None
        self.cancel()

    def cancel(self):
        if self.take and self.phase != "pasting":
            self.take.cancelled.set()
            if self.take.finish_job:
                self.take.finish_job.cancel()
            self.clear()

    def clear(self):
        self.take = self.recorder = None
        self.phase = "idle"
        self.pill.hide()
        self.schedule_gpu_sleep()
        self.sync()

    def segment(self, take, wav):
        if take is self.take:
            take.wavs.append(wav)
            take.results.append(self.recognition.submit(self.asr.decode, wav, take.cancelled))

    def recorded(self, take, future):
        if take is not self.take:
            return
        if future.exception() or not future.result():
            self.cancel()
            self.note("Check the microphone and privacy settings", "请检查麦克风和隐私设置")
            return
        self.segment(take, future.result())
        self.transcribe(take)

    def transcribe(self, take):
        self.phase = "recognizing"
        self.pill.message(self.t("Transcribing…", "识别中…"), zh=self.zh)
        self.sync()
        # The single recognition executor preserves segment order. Completing
        # the last segment means every earlier job has also settled.
        self.then(take.results[-1], lambda _: self.recognized(take))

    def recognized(self, take):
        if take is not self.take:
            return
        if any(f.exception() for f in take.results):
            self.ready = False
            self.clear()
            if take.editing:
                self.note("Edit canceled", "未修改")
                return
            try:
                take.preserve()
                self.note("Couldn’t transcribe. Retry from the tray.", "识别失败，录音已暂存，请从托盘重试")
            except OSError:
                if take not in self.ram:
                    self.ram.append(take)
                self.note("Recording in memory. Retry before quitting.", "录音仅在内存，退出前请重试")
            return
        self.ready = True
        raw = join(f.result()[0] for f in take.results)
        cost = sum(f.result()[1] for f in take.results)
        if not raw:
            self.clear()
            self.note("No speech detected", "没有识别到语音")
            return
        self.phase = "polishing"
        if self.last_health.get("cloud") and (take.translate or take.cfg["polish_level"] != "raw"):
            self.pill.message(self.t("Translating…", "翻译中…") if take.translate else
                              self.t("Polishing…", "润色中…"), zh=self.zh)

        def context():
            if take.target:
                if take.editing:
                    return {"selection": take.target.result().selection()}
                return take.target.result().context(take.cfg)
            return {}

        def finish(future):
            if self.take is take:
                data = {} if future.exception() else future.result()
                job = self.backend.submit(self.backend.finish(take, raw, data, cost))
                take.finish_job = job
                self.then(job, lambda f: self.finished(take, raw, f))
        self.then(self.input.submit(context), finish)

    def finished(self, take, raw, future):
        if take is not self.take:
            return
        response = {} if future.exception() else future.result()
        status = response.get("status", "error")
        if take.editing:
            if status != "ok" or not response.get("output"):
                self.clear()
                self.note("Check selection and text model", "请检查选区和文字模型")
                return
            def verify(preview):
                if self.take is not take:
                    return

                def checked(f):
                    if self.take is not take:
                        return
                    if f.exception() or not f.result():
                        self.clear()
                        self.note("Selection changed. Edit canceled.", "选区已变，未修改")
                    elif preview:
                        self.pill.hide()
                        accepted = writing_tools.preview(self.t, response["output"])
                        if self.take is not take:
                            return
                        if accepted:
                            QTimer.singleShot(250, lambda: verify(False))
                        else:
                            self.clear()
                    else:
                        self.paste(take, response["output"])

                self.then(self.input.submit(take.target.result().selection), checked)
            verify(True)
            return
        if status == "duplicate":
            self.clear()
            self.note("Already in the field", "输入框已有这段文字")
            return
        text = response.get("output") or raw
        fallback = status != "ok" and (take.translate or status not in ("raw", "fast", "offline", "snippet"))
        self.paste(take, text, fallback)

    def paste(self, take, text, fallback=False):
        self.watch = None
        self.phase = "pasting"
        self.pill.hide()
        self.sync()

        def deliver():
            if not take.target or take.target.exception():
                return "clipboard" if copy_text(text) else "failed"
            return take.target.result().paste(text, take.cfg)

        def done(future):
            if self.take is not take:
                return
            result = self.last_delivery = "failed" if future.exception() else future.result()
            if result == "inserted" and take.wavs and not take.editing:
                target = take.target.result()
                ms = max(0, round((target.inserted_at - take.stopped) * 1000))
                self.backend.submit(self.backend.delivered(take.id, ms))
                watch = self.watch = (take.id, target)
                for seconds in (6, 18):
                    QTimer.singleShot(seconds * 1000, lambda: self.observe(watch))
                QTimer.singleShot(120000, lambda: self.expire(watch))
            if result == "clipboard" and take.recovery:
                shutil.rmtree(take.recovery, ignore_errors=True)
            if result == "clipboard" and take in self.ram:
                self.ram.remove(take)
            self.clear()
            if result == "failed":
                self.note("Paste failed. Check History.", "粘贴失败，请查看历史记录")
            elif result == "clipboard":
                self.note("Copied to clipboard", "已复制到剪贴板")
            elif fallback:
                if take.translate:
                    self.note("Translation unavailable. Used original.", "翻译不可用，已使用原稿")
                else:
                    self.note("Used local result", "已使用本地结果")
            if self.hub.isVisible() and self.hub.page == "history":
                self.hub.refresh()
        self.then(self.input.submit(deliver), done)

    def expire(self, watch):
        if self.watch is watch:
            self.watch = None

    def before_return(self):
        # The hook must forward Return unchanged, even if a UIA provider hangs.
        # Give the input worker a bounded chance to sample before chat clears.
        watch = self.watch
        if watch and not self.closed:
            future = self.input.submit(watch[1].observe)
            self.dispatch.emit(lambda: self.observe(watch, last=True, sample=future))
            wait([future], timeout=.018)

    def observe(self, watch, last=False, sample=None):
        if not watch or watch is not self.watch:
            return
        if last:
            self.watch = None
        uid, target = watch

        def done(f):
            change = "" if f.exception() else f.result()
            if change == "":
                self.expire(watch)
            elif change:
                def suggested(job):
                    if not job.exception() and job.result():
                        pair = job.result().get("suggestion")
                        if pair and len(pair) == 2:
                            self.suggestion = pair
                            if not self.take:
                                self.note("Save this correction in the tray", "可在托盘记住这次纠错")
                self.then(self.backend.submit(self.backend.edit(uid, change)), suggested)
        self.then(sample or self.input.submit(target.observe), done)

    def recover(self):
        if self.closed or self.take:
            return
        saved = self.ram + Take.saved()
        for _ in saved:
            item = saved[self.retry_index % len(saved)]
            self.retry_index += 1
            try:
                take = item if isinstance(item, Take) else Take.recover(self.cfg, item)
                break
            except (ValueError, OSError):
                continue
        else:
            self.note("Recording unavailable", "找不到可恢复的录音")
            return
        take.target = None
        take.cancelled.clear()
        take.stopped = time.monotonic()
        self.prepare_recognition()
        take.results = [self.recognition.submit(self.asr.decode, wav, take.cancelled) for wav in take.wavs]
        self.take = take
        self.transcribe(take)

    @staticmethod
    def recent():
        with store.db() as db:
            return [r[0] for r in db.execute(
                "SELECT output FROM history WHERE output<>'' ORDER BY created DESC LIMIT 5")]

    def repaste(self):
        if self.take:
            return
        latest = self.recent()
        if latest:
            take = self.take = Take(self.cfg)
            take.target = self.capture_target()
            self.paste(take, latest[0])
        else:
            self.note("No recent transcripts", "暂无转写")

    def activate(self, reason):
        # Windows sends the first click before it can recognize a double-click.
        # Popping up the menu immediately would intercept the second click.
        self.tray_click.stop()
        if self.closed:
            return
        if reason == QSystemTrayIcon.DoubleClick:
            self.menu.hide()
            self.hub.reopen(home=True)
        elif reason == QSystemTrayIcon.Trigger and not self.menu.isVisible():
            self.tray_click_pos = QCursor.pos()
            self.tray_click.start(self.app.doubleClickInterval())

    def show_tray_menu(self):
        if not self.closed and not self.menu.isVisible():
            self.menu.popup(self.tray_click_pos)
            ensure_visible(self.menu)

    def setting(self, key, value):
        cfg = store.settings()
        cfg[key] = value
        store.write("config.json", cfg)
        self.reload()
        if self.hub.isVisible():
            self.hub.open_page(self.hub.page)

    def populate(self):
        menu, t = self.menu, self.t
        menu.clear()

        def item(name, fn=None):
            action = menu.addAction(name)
            if fn:
                action.triggered.connect(lambda: QTimer.singleShot(80, fn))
            else:
                action.setEnabled(False)
            return action

        item(t("Open FlowType", "打开 FlowType"), lambda: self.hub.reopen(home=True))
        if self.gpu_state == "sleeping":
            item(t("Speech model asleep · Dictate to wake", "语音模型已休眠 · 听写时自动唤醒"))
        elif self.gpu_state == "parking":
            item(t("Moving speech model to memory…", "语音模型正转入内存…"))
        elif self.gpu_state == "waking":
            item(t("Waking speech model…", "正在唤醒语音模型…"))
        elif self.ready and self.asr.device:
            if self.asr.device == "cuda":
                item(t("Speech recognition · NVIDIA CUDA", "语音识别 · NVIDIA CUDA"))
            elif self.asr.fallback:
                item(t("GPU unavailable · Using CPU", "显卡暂不可用 · 已回退 CPU"))
            else:
                item(t("Speech recognition · CPU", "语音识别 · CPU"))
        if not self.ready:
            if self.warming:
                item(t("Loading speech model…", "正在加载语音模型…"))
            else:
                item(t("Retry loading model", "重新加载识别模型"), self.warm)
        elif self.cfg["polish_level"] == "raw":
            item(t("Verbatim dictation", "原样听写"))
        elif store.local_model(self.cfg):
            item(t("Local Qwen3", "本地 Qwen3") if self.last_health.get("local_text_ready")
                 else t("Model not ready · Local rules", "模型未就绪 · 本地规则"))
        elif self.last_health.get("cloud"):
            item(t("Dictation and polishing", "听写与润色"))
        else:
            item(t("On-device dictation", "本地听写"))
        if not self.take:
            key = trigger_name(self.cfg, self.zh)
            item(t("Start dictation", "开始听写") + "\t" + key, self.start)
            item(t("Translate to English", "翻译为英文") + "\tShift+" + key, lambda: self.start(True))
            if self.ram or Take.saved():
                item(t("Retry saved recording", "重试暂存录音"), self.recover)
        elif self.phase != "pasting":
            if self.phase == "recording":
                item(t("Finish and insert", "完成并输入"), self.stop)
            item(t("Cancel", "取消") + "\tEsc", self.cancel)
        recent = self.recent()
        if recent:
            menu.addSeparator()
            if not self.take:
                item(t("Paste last result", "重贴上次结果") + "\tCtrl+Alt+V", self.repaste)
            item(t("Recent · Click to copy", "最近输入 · 点按复制"))
            for text in recent:
                chars = regex.findall(r"\X", " ".join(text.split()))
                title = "".join(chars[:17]) + "…" if len(chars) > 18 else "".join(chars)
                item(title.replace("&", "&&"), lambda text=text: self.input.submit(copy_text, text))
        menu.addSeparator()
        item(t("Writing tools…", "写作工具…"), lambda: writing_tools.show(self.hub))
        item(t("What’s new in 1.4", "1.4 更新说明"), lambda: writing_tools.news(t))
        if self.suggestion:
            pair = self.suggestion
            def remember():
                try:
                    data = writing_tools.current()
                    writing_tools.upsert(data, "replace", *pair)
                    writing_tools.save(data)
                    self.suggestion = None
                    self.note("Correction saved", "已记住纠错")
                except (ValueError, OSError):
                    self.note("Couldn’t save", "无法保存")
            item(t("Remember", "记住纠错") + " · " + " → ".join(pair), remember)
        for page, title in (("history", t("History", "历史记录")), ("dictionary", t("Dictionary", "词典"))):
            item(title, lambda page=page: self.hub.open_page(page))
        if not self.hub.editor:
            sound = item(t("Interaction sounds", "录音提示音"), lambda: self.setting("sound", not self.cfg["sound"]))
            sound.setCheckable(True)
            sound.setChecked(self.cfg["sound"])
            language = menu.addMenu(t("Language / 语言", "语言 / Language"))
            for code, name in (("system", t("System default", "跟随系统")), ("zh-Hans", "简体中文"), ("en", "English")):
                action = language.addAction(name)
                action.setCheckable(True)
                action.setChecked(self.cfg.get("language", "system") == code)
                action.triggered.connect(lambda checked, code=code: self.setting("language", code))
        item(t("Settings…", "设置…"), lambda: self.hub.open_page("settings"))
        menu.addSeparator()
        item(t("Quit FlowType", "退出 FlowType"), self.app.quit)

    def close(self):
        if self.closed:
            return
        self.closed = True
        # A queued edit check can run after shutdown if Qt keeps processing
        # events. Retire its target before shutting down the input executor.
        self.watch = None
        self.timer.stop()
        self.gpu_timer.stop()
        self.tray_click.stop()
        self.keys.close()
        if self.power:
            self.app.removeNativeEventFilter(self.power)
            self.power.close()
        self.cancel()
        self.tray.hide()
        self.asr.closing.set()
        self.audio.shutdown(cancel_futures=True)
        self.recognition.shutdown(cancel_futures=True)
        self.asr.stop()
        self.input.shutdown(cancel_futures=True)
        self.maintenance.shutdown(cancel_futures=True)
        self.backend.close()
        with suppress(OSError):
            (store.ROOT / "status.json").unlink(missing_ok=True)
