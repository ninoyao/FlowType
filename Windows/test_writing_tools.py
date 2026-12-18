from pathlib import Path
from tempfile import TemporaryDirectory
import json
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget
import storage as store
import writing_tools as tools


class TestWritingTools(TestCase):
    def test_roundtrip(self):
        app = QApplication.instance() or QApplication([])
        path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(store, "ROOT", path))
        store.write("config.json", {"private": "do not export", "vocabulary": ["Test"]})
        hub = QWidget()
        hub.t = lambda en, zh: en
        ui = tools.Tools(hub, "Data Bricks", "Databricks")
        ui.add()
        self.assertEqual(tools.current()["rules"][0]["value"], "Databricks")
        ui.kind.setCurrentIndex(1)
        ui.key.setText("test")
        ui.value.setPlainText("a\nb")
        ui.add()
        file = path / "shared.json"
        ui.write_export(str(file))
        data = json.loads(file.read_text())
        self.assertEqual(data["vocabulary"], ["Test"])
        self.assertEqual(data["rules"][1]["value"], "a\nb")
        self.assertNotIn("private", data)
        ui.items.setCurrentRow(0)
        ui.remove()
        self.assertEqual(len(tools.current()["rules"]), 1)
        hub.update_terms = lambda words: True
        with patch.object(tools.QFileDialog, "getOpenFileName", return_value=(str(file), "")), \
                patch.object(tools.QMessageBox, "question", return_value=tools.QMessageBox.Yes):
            ui.load(True)
        self.assertEqual(len(tools.current()["rules"]), 2)
        with patch.object(tools.QDialog, "exec", return_value=tools.QDialog.Rejected):
            self.assertFalse(tools.preview(hub.t, "Synthetic preview"))
        ui.close()
        hub.close()
