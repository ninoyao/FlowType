"""Windows library and UI regression tests using only synthetic entries."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import win32con
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QTextEdit

import library
import storage as store
from hub import ActivityMap, Hub
from hub_widgets import ensure_visible
from hub_settings import Settings


class LibraryTests(TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(store, ROOT=path, SUPPORT=path))
        store.setup()

    def insert(self, rows):
        with store.db() as db:
            db.executemany("""
                INSERT INTO history (id,created,mode,raw,output,final,status,asr_ms,polish_ms,total_ms,
                    ax_confirmed,audio_ms) VALUES(?,?,?,?,?,?,'ok',7,8,?,?,?)
                """, rows)

    def test_wal_search_pagination_and_summary(self):
        now = datetime(2026, 3, 30, 12)

        def ago(n):
            return (now - timedelta(days=n)).timestamp()

        self.insert([
            ("a", ago(0), "dictate", "原稿", "FlowType", "改写👩‍💻", 650, 1, 1000),
            ("b", ago(0), "translate", "翻译", "100%_Z", None, 401, 1, 3000),
            ("c", ago(1), "dictate", "其他", "保留", "保留", 10, 0, None),
            ("d", ago(2), "dictate", "问句", "问句？", None, 20, 0, None),
            ("e", ago(3), "dictate", "", "　 ", None, 30, 1, 4000),
        ])
        self.assertEqual([x["id"] for x in library.records(limit=2, offset=1)], ["a", "c"])
        self.assertEqual(len(library.records("flowtype", "edited")), 1)
        self.assertEqual(len(library.records("改写")), 1)
        self.assertEqual(len(library.records("保留", "edited")), 0)
        self.assertEqual(len(library.records("原稿", "translate")), 0)
        self.assertEqual(len(library.records("%_", "translate")), 1)
        self.assertEqual(len(library.records("' OR 1=1 --")), 0)
        self.assertIsNone(library.records("问句")[0]["total_ms"])
        with store.db() as writer:
            writer.execute("DELETE FROM history")
            result = library.summary(ago(0))
            self.assertEqual(result.daily.total(), 4)
            self.assertEqual(result.median_ms, 526)
            self.assertEqual(result.audio_ms, 4000)
            self.assertEqual(result.rate, 60)
            self.assertEqual(result.characters, 14)
            self.assertEqual(result.streak, 3)
            self.assertEqual(library.summary(ago(-1)).streak, 3)
            self.assertEqual(library.summary(ago(-2)).streak, 0)
        self.assertEqual(library.records(), [])

    def test_only_latest_100_confirmed_samples(self):
        self.insert([(str(i), 1000 - i, "dictate", "a", "a", None, i, 1, None) for i in range(101)])
        self.assertEqual(library.summary().median_ms, 50)
        self.assertIsNone(library.summary().rate)

    def test_dictionary_csv(self):
        text = '\ufeff"词汇"\r\n "Smith, Jane" ， 飞书\tQwen3 ASR\n"""ASR"" 记录","two\nlines"'
        self.assertEqual(library.parse_terms(text), ["Smith, Jane", "飞书", "Qwen3 ASR", '"ASR" 记录', "two\nlines"])
        self.assertEqual(library.parse_terms("Word, Swift\n词汇"), ["Word", "Swift", "词汇"])
        self.assertEqual(library.merge_terms(["a", "B", "C"], ["A", "b"]), ["C", "A", "b"])
        full = "👩‍💻" * 48
        self.assertEqual(library.parse_terms(full), [full])
        for bad in [full + "a", "<|eot|>", "foo|>", "x\0y", '"abc', 'ab"c', '"a"b', '"a" "b"']:
            with self.assertRaisesRegex(ValueError, "第 2 行"):
                library.parse_terms("正常\n" + bad, zh=True)

    def test_provider_validation(self):
        for endpoint in ["https://example.com/v1", "http://localhost:8000", "http://127.0.0.1:8080/v1"]:
            self.assertTrue(library.valid_endpoint(endpoint))
        for endpoint in ["http://example.com", "https://a@b", "https://[", "https://foo:bad",
                         "http://localhost.example", "https://foo?q", "https://foo#fragment"]:
            self.assertFalse(library.valid_endpoint(endpoint))


class HubTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test-hub", "-platform", "offscreen"])

    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(store, ROOT=path, SUPPORT=path))
        store.setup()
        store.write("config.json", store.settings() | {"language": "en"})

    def test_gpu_sleep_minutes_save_and_reopen_in_both_languages(self):
        config = store.settings()
        config.pop("gpu_idle_minutes", None)
        editor = Settings(config, False, "speech")
        self.assertEqual(editor.gpu_idle.currentText(), "Never")
        self.assertEqual(editor.gpu_idle.accessibleName(), "GPU sleep")
        self.assertIn("NVIDIA", editor.gpu_idle.accessibleDescription())
        self.assertEqual([editor.gpu_idle.itemData(i) for i in range(editor.gpu_idle.count())],
                         [0, 5, 10, 20, 30, 60])
        self.assertEqual([editor.gpu_idle.itemText(i) for i in range(editor.gpu_idle.count())],
                         ["Never", "5 minutes", "10 minutes", "20 minutes", "30 minutes", "1 hour"])
        for minutes in (5, 10, 20, 30, 60, 0):
            with self.subTest(minutes=minutes):
                editor.gpu_idle.setCurrentIndex(editor.gpu_idle.findData(minutes))
                editor.save()
                value = store.read("config.json")["gpu_idle_minutes"]
                self.assertIs(type(value), int)
                self.assertEqual(value, minutes)
                editor = Settings(store.settings(), True, "speech")
                self.assertEqual(editor.gpu_idle.accessibleName(), "显卡休眠")
                expected = {0: "从不", 60: "1 小时"}.get(minutes, f"{minutes} 分钟")
                self.assertEqual(editor.gpu_idle.currentText(), expected)

    def test_invalid_gpu_sleep_falls_back_to_never(self):
        for value in (None, True, -1, 15, "5", 10.0, [20]):
            with self.subTest(value=value):
                editor = Settings(store.settings() | {"gpu_idle_minutes": value}, False, "speech")
                self.assertEqual(editor.gpu_idle.currentText(), "Never")
                editor.save()
                self.assertEqual(store.read("config.json")["gpu_idle_minutes"], 0)

    def test_provider_keys_never_follow_endpoint(self):
        store.write("keys.json", {store.settings()["base_url"]: "synthetic"})
        editor = Settings(store.settings(), False)
        self.assertEqual(editor.key.text(), "")
        editor.drop_key()
        editor.preset.setCurrentIndex(editor.preset.findData("custom"))
        editor.key.setText("never-transfer")
        editor.base.setText("https://example.com/v1/")
        editor.model.setText("test")
        self.assertEqual(editor.key.text(), "")
        editor.save()
        self.assertEqual(store.read("keys.json"), {})
        self.assertEqual(store.settings()["base_url"], "https://example.com/v1")
        editor.key.setText("synthetic")
        editor.save()
        self.assertEqual(store.key_for(store.settings()), "synthetic")

    def test_recover_native_window_only_when_qt_requested_visibility(self):
        hub = Hub()
        self.addCleanup(hub.close)
        with (patch("hub_widgets.QGuiApplication") as gui,
              patch("hub_widgets.win32gui") as native):
            gui.platformName.return_value = "windows"
            native.IsWindowVisible.return_value = False
            ensure_visible(hub)
            native.ShowWindow.assert_not_called()
            hub.show()
            ensure_visible(hub)
            native.ShowWindow.assert_called_once_with(int(hub.winId()), win32con.SW_SHOW)
            native.IsWindowVisible.return_value = True
            ensure_visible(hub)
            native.ShowWindow.assert_called_once()

    def test_local_timeout_defaults_and_preservation(self):
        editor = Settings(store.settings(), False)
        editor.preset.setCurrentIndex(editor.preset.findData("local"))
        self.assertEqual(editor.timeout.value(), 10000)
        editor.preset.setCurrentIndex(editor.preset.findData("off"))
        self.assertEqual(editor.timeout.value(), 1800)
        editor.preset.setCurrentIndex(editor.preset.findData("local"))
        editor.timeout.setValue(9820)
        folder = store.SUPPORT / "local-model"
        folder.mkdir()
        (folder / "qwen3.gguf").touch()
        editor.save()
        self.assertTrue(store.local_model(store.settings()))
        editor = Settings(store.settings(), True)
        self.assertEqual(editor.timeout.value(), 9820)
        editor.preset.setCurrentIndex(editor.preset.findData("deepseek"))
        self.assertEqual(editor.timeout.value(), 9820)

    def test_window_lifecycle_query_and_preferences(self):
        with store.db() as db:
            db.execute("""INSERT INTO history(id,created,mode,raw,output,status,asr_ms,polish_ms,total_ms)
                          VALUES('a',1000,'dictate','<raw>','text','fast',40,0,100)""")
        hub = Hub()
        self.addCleanup(hub.close)
        self.enterContext(patch("capture.microphones", return_value=["Test input"]))

        def load(page):
            hub.open_page(page)
            self.assertTrue(hub.pool.waitForDone(5000))
            self.app.processEvents()

        load("home")
        self.assertIsNotNone(hub.centralWidget().findChild(ActivityMap))
        load("history")
        self.assertEqual(hub.offset, 1)
        next(b for b in hub.centralWidget().findChildren(QPushButton) if b.text() == "Details").click()
        self.assertIn("<raw>", [w.toPlainText() for w in hub.centralWidget().findChildren(QTextEdit)])
        load("dictionary")
        self.assertTrue(hub.update_terms(["FlowType"]))
        load("audio")
        hub.editor.mic.setCurrentIndex(1)
        hub.set_status(True, True, .55)
        self.assertEqual(hub.editor.meter.value(), 55)
        hub.editor.tabs.setCurrentIndex(4)
        filler = next(c for c in hub.editor.findChildren(QCheckBox) if c.text() == "Learn filler words")
        filler.setChecked(False)
        hub.editor.review.click()
        self.assertTrue(hub.pool.waitForDone(5000))
        self.app.processEvents()
        self.assertIn("updated", store.read("memory.json"))
        hub.editor.quick.setText("Claude,飞书")
        hub.editor.save()
        self.assertTrue(hub.pool.waitForDone(5000))
        config = store.settings()
        self.assertEqual(config["microphone"], "Test input")
        self.assertEqual(config["vocabulary"], ["FlowType", "Claude", "飞书"])
        self.assertFalse(config["learn_fillers"])
        store.write("config.json", config | {"language": "zh-Hans", "appearance": "dark"})
        load("settings")
        self.assertTrue(hub.zh and hub.dark)
        hub.close()
        self.assertFalse(hub.isVisible())
