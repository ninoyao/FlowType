"""Desktop editor for the portable rules file. Never export provider settings."""
import json
from PySide6.QtCore import QSaveFile, QIODevice
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QPushButton)
import storage as store
import writing
from hub_widgets import button, column, combo, label, row


def preview(t, output):
    dialog = QDialog()
    dialog.setWindowTitle(t("Replace selected text?", "替换选中文字？"))
    dialog.resize(510, 325)
    layout = column(dialog, 16)
    text = QPlainTextEdit()
    text.setReadOnly(True)
    text.setPlainText(output)
    layout.addWidget(text)
    cancel = button(t("Cancel", "取消"), dialog.reject)
    cancel.setDefault(True)
    layout.addLayout(row(None, cancel, button(t("Replace", "替换"), dialog.accept, "primary")))
    return dialog.exec() == QDialog.Accepted


def news(t):
    QMessageBox.information(None, t("What’s new in 1.4", "1.4 更新说明"), t(
        "Dictionary → Writing tools adds replacements, snippets, translation terms and app modes. "
        "Save corrections from History. Try automatic lists, paragraphs and coding rules.\n\n"
        "Enable a voice edit shortcut to revise selected text with a preview. "
        "Cloud edits send the selection and instruction to your provider.",
        "在「词典 → 写作工具」添加纠错、快捷短语、翻译术语和应用模式。历史记录可直接添加纠错。"
        "可开启列表、分段和编程规则。\n\n启用语音编辑快捷键后，可修改选中文字，预览后替换。云端编辑会发送所选文字和指令。"))


def current():
    path = store.ROOT / "writing.json"
    if not path.exists():
        return dict(version=1, rules=[], lists=False, paragraphs=False, coding=False, active="")
    data = store.read("writing.json")
    if not writing.profile(data):
        raise ValueError()
    return data


def upsert(data, kind, key, value):
    data["rules"] = [r for r in data["rules"] if (r["kind"], r["key"].lower()) != (kind, key.lower())]
    data["rules"].append(dict(kind=kind, key=key, value=value))


def save(data):
    if not writing.profile(data) or len(json.dumps(data, ensure_ascii=False).encode()) > 8000000:
        raise ValueError()
    store.write("writing.json", data)


class Tools(QDialog):
    def __init__(self, hub, source="", target=""):
        super().__init__(hub)
        self.hub = hub
        self.t = t = hub.t
        self.data = current()
        self.setWindowTitle(t("Writing tools", "写作工具"))
        self.resize(655, 610)
        body = column(self, 22)
        self.kind = combo(dict(zip(writing.KINDS, [
            t("Replacement", "指定纠错"), t("Snippet", "快捷短语"), t("Translation", "翻译术语"),
            t("Mode", "写作模式"), t("App", "应用规则"), t("Project", "项目词汇")])), "replace")
        body.addLayout(row(self.kind, None, button(t("Add filenames", "从文件名添加"), self.files),
                           button(t("Sync file", "同步文件"), lambda: self.load(True)), button(t("Import", "导入"), lambda: self.load(False)), button(t("Export dictionary & rules", "导出词典和规则"), self.export)))
        self.key = QLineEdit(source)
        self.value = QPlainTextEdit()
        self.value.setPlainText(target)
        self.value.setMaximumHeight(90)
        body.addWidget(self.key)
        body.addWidget(self.value)
        self.note = label("")
        body.addLayout(row(self.note, None, button(t("Remove", "删除"), self.remove),
                           button(t("Add or update", "添加或更新"), self.add, "primary")))
        self.items = QListWidget()
        self.items.itemClicked.connect(self.select)
        body.addWidget(self.items)
        self.flags = []
        for field, title in zip(writing.FLAGS, [t("Lists", "编号列表"), t("Paragraphs", "分段"), t("Coding in IDEs", "编程规则")]):
            check = QCheckBox(title)
            check.setChecked(self.data.get(field) is True)
            self.flags.append(check)
        self.active = QLineEdit(self.data.get("active", ""))
        self.active.setPlaceholderText(t("Default mode name", "默认模式名称"))
        body.addLayout(row(*self.flags, self.active))
        self.shortcut = combo({"": t("Off", "关闭")} | {s: "Ctrl + Left Alt + " + s for s in "EJK"},
                              store.settings().get("edit_key", ""))
        body.addLayout(row(label(t("Voice edit", "语音编辑")), self.shortcut, None,
                           button(t("Save options", "保存选项"), self.options)))
        body.addWidget(label(t("Select text, press the edit shortcut, speak and press again. Cloud edits send the selection "
                               "and instruction. Verbatim skips rules.",
                               "选中文字，按编辑快捷键说出指令，再按一次。云端编辑会发送所选文字和指令。原样听写跳过规则。"), "subtle", True))
        self.kind.currentIndexChanged.connect(self.refresh)
        self.refresh(False)
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)

    def refresh(self, reset=True):
        if reset is not False:
            self.key.clear()
            self.value.clear()
        t = self.t
        self.key.setPlaceholderText(["Data Bricks → Databricks", t("Speak this trigger alone", "单独说出触发词"),
                                    "皇室战争 → Clash Royale", t("Mode name → style prompt", "模式名称 → 风格提示词"),
                                    t("App name → mode name", "应用名 → 模式名称"), "player ID → player_id"][self.kind.currentIndex()])
        self.items.clear()
        self.rows = [r for r in self.data["rules"] if r["kind"] == self.kind.currentData()]
        for r in self.rows:
            self.items.addItem(r["key"] + "   →   " + r["value"][:80].replace("\n", " "))

    def select(self, item):
        r = self.rows[self.items.row(item)]
        self.key.setText(r["key"])
        self.value.setPlainText(r["value"])

    def commit(self, data):
        try:
            save(data)
            self.data = data
            self.refresh()
            self.note.setText(self.t("Saved", "已保存"))
            return True
        except (OSError, ValueError):
            self.note.setText(self.t("Check size and format", "请检查长度和格式"))
            return False

    def add(self):
        data = self.data.copy()
        upsert(data, self.kind.currentData(), self.key.text().strip(), self.value.toPlainText().strip())
        self.commit(data)

    def remove(self):
        i = self.items.currentRow()
        if i >= 0:
            self.commit(self.data | {"rules": [r for r in self.data["rules"] if r != self.rows[i]]})

    def options(self):
        data = self.data | {k: c.isChecked() for k, c in zip(writing.FLAGS, self.flags)}
        data["active"] = self.active.text().strip()
        if self.commit(data):
            try:
                store.write("config.json", store.settings() | {"edit_key": self.shortcut.currentData()})
                self.hub.changed.emit()
            except OSError:
                self.note.setText(self.t("Shortcut not saved", "快捷键保存失败"))

    def files(self):
        paths, _ = QFileDialog.getOpenFileNames(self)
        if not paths or len(paths) > 1000:
            return
        data = self.data.copy()
        for path in paths:
            name = Path(path).name
            upsert(data, "project", name.replace(".", " dot ").replace("_", " "), name)
        self.kind.setCurrentIndex(self.kind.findData("project"))
        self.commit(data)

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "FlowType", "FlowType-writing.json", "*.json")
        if path:
            try:
                self.write_export(path)
            except OSError:
                self.note.setText(self.t("Export failed", "导出失败"))

    def write_export(self, path):
        data = {field: self.data[field] for field in ("version", "rules", "active", *writing.FLAGS)}
        data["vocabulary"] = store.settings()["vocabulary"]
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        dest = QSaveFile(path)
        if (len(payload) > 8000000 or not dest.open(QIODevice.WriteOnly) or
                dest.write(payload) != len(payload) or not dest.commit()):
            raise OSError()

    def load(self, sync=False):
        path, _ = QFileDialog.getOpenFileName(self, "FlowType", "", "*.json")
        if not path:
            return
        try:
            if Path(path).stat().st_size > 8000000:
                raise ValueError()
            imported = json.loads(Path(path).read_text(encoding="utf-8"))
            if (not writing.profile(imported) or not isinstance(imported.get("active"), str)
                    or not all(isinstance(imported.get(k), bool) for k in writing.FLAGS)):
                raise ValueError()
            words = imported.get("vocabulary", [])
            if not isinstance(words, list) or not all(isinstance(s, str) and 0 < len(s) <= 48 and "\0" not in s and "<|" not in s and "|>" not in s for s in words):
                raise ValueError()
            prompt = self.t("Merge trusted rules and terms? Matching rules will be updated.",
                            "合并受信任的规则和词条？同名规则将更新。")
            if sync:
                prompt = self.t("Use a trusted file. File rules and options win conflicts. Write your merged dictionary, snippets and prompts back to this file?",
                                "仅使用可信文件。文件中的同名规则和选项优先。将合并后的本机词典、短语和提示词写回此文件？")
            if QMessageBox.question(self, "FlowType", prompt, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                return
            data = self.data.copy()
            for r in imported["rules"]:
                upsert(data, r["kind"], r["key"], r["value"])
            if sync:
                data.update({field: imported[field] for field in (*writing.FLAGS, "active")})
            if self.commit(data) and (not words or self.hub.update_terms(words)) and sync:
                self.write_export(path)
                self.active.setText(data["active"])
                for key, check in zip(writing.FLAGS, self.flags):
                    check.setChecked(data[key])
                self.note.setText(self.t("Synced", "已同步"))
        except (OSError, ValueError):
            self.note.setText(self.t("Couldn’t import", "导入失败"))


def show(hub, source="", target=""):
    try:
        Tools(hub, source, target).exec()
    except (ValueError, OSError):
        QMessageBox.warning(hub, "FlowType", hub.t("Invalid rules file", "规则文件损坏，已阻止覆盖"))
