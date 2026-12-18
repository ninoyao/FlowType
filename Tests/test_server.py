"""End-to-end ASGI checks with a temporary home, fake MLX and in-memory cloud."""

import asyncio
import io
import json
import os
import sys
import tempfile
import time
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Service"))


def wav(amplitude=1024, rate=16000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as channel:
        channel.setparams((1, 2, rate, 0, "NONE", "NONE"))
        channel.writeframes(amplitude.to_bytes(2, "little", signed=True) * 1600)
    return buffer.getvalue()


class Service(unittest.TestCase):
    def assert_private(self, path):
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            return
        # Windows synthesizes POSIX mode bits. Inspect who can access the file.
        import win32security as security
        sd = security.GetFileSecurity(str(path), security.DACL_SECURITY_INFORMATION |
                                      security.OWNER_SECURITY_INFORMATION)
        allowed = {"S-1-5-18", "S-1-5-32-544", "S-1-3-4",
                   security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())}
        acl = sd.GetSecurityDescriptorDacl()
        self.assertIsNotNone(acl)
        for index in range(acl.GetAceCount()):
            (kind, _), _, sid = acl.GetAce(index)
            if kind == security.ACCESS_ALLOWED_ACE_TYPE:
                self.assertIn(security.ConvertSidToStringSid(sid), allowed)

    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.enterClassContext(patch.dict(os.environ, FLOWTYPE_HOME=str(cls.home)))
        cls.addClassCleanup(os.umask, os.umask(0o077))
        import server
        cls.store = server.store
        if cls.store.ROOT != cls.home:
            raise RuntimeError("Tests require an isolated FLOWTYPE_HOME")

        cls.audio_calls = []
        cls.cloud_calls = []

        def fake_generate(samples, **options):
            cls.audio_calls.append((len(samples), options))
            return SimpleNamespace(text="  测试 FlowType  ")

        async def fake_cloud(request):
            cls.cloud_calls.append(request)
            if cls.delay:
                await asyncio.sleep(cls.delay)
            if isinstance(cls.reply, Exception):
                raise cls.reply
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                                                        "message": {"content": cls.reply}}]})

        model = SimpleNamespace(generate=fake_generate)
        cloud = httpx.AsyncClient(transport=httpx.MockTransport(fake_cloud))
        cls.enterClassContext(patch.object(server.language, "_client", cloud))
        cls.addClassCleanup(setattr, server, "model", None)
        cls.addClassCleanup(setattr, server, "secret", "")
        # Exercise the real startup, model warmup, auth token setup and worker.
        with patch.dict(sys.modules, {"mlx_audio.stt.utils": SimpleNamespace(
                load_model=lambda _: model)}):
            cls.client = cls.enterClassContext(TestClient(server.app))
        cls.auth = {"Authorization": "Bearer " + (cls.home / ".token").read_text().strip()}

    def setUp(self):
        self.assertEqual(self.store.ROOT, self.home)
        with self.store.db() as con:
            con.execute("DELETE FROM history")
        for filename in ("keys.json", "memory.json", "config.json", "writing.json"):
            self.store.write(filename, {})
        self.cloud_calls.clear()
        self.audio_calls.clear()
        type(self).reply = "四点。"
        type(self).delay = 0

    def enable_cloud(self):
        self.store.write("keys.json", {self.store.settings()["base_url"]: "test-only"})

    def utterance(self, raw="三点不对四点"):
        return {"id": str(uuid4()), "mode": "dictate", "raw": raw,
                "context": {"app": "Demo", "title": "temporary-title", "before": "temporary-prefix",
                            "ocr": "temporary-chat"}, "asr_ms": 180, "elapsed_ms": 240}

    def post(self, path, body):
        result = self.client.post(path, headers=self.auth, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def get(self, path):
        result = self.client.get(path, headers=self.auth)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_command_is_private_and_never_returns_instruction_on_failure(self):
        item = {"selection": "A test.", "instruction": "Make it friendly"}
        self.assertEqual(self.post("/command", item)["output"], "")
        self.assertEqual(self.post("/command", item | {"instruction": "大写。"})["output"], "A TEST.")
        self.enable_cloud()
        type(self).reply = "Welcome!"
        self.assertEqual(self.post("/command", item)["output"], "Welcome!")
        body = json.loads(self.cloud_calls[-1].content)
        self.assertEqual(json.loads(body["messages"][1]["content"]), item)
        self.assertEqual(self.get("/history")["items"], [])
        self.assertEqual(self.client.post("/command", headers=self.auth,
                         json=item | {"selection": ""}).status_code, 422)

    def test_rule_changes_are_live_and_snippets_are_not_context(self):
        self.enable_cloud()
        rule = {"kind": "snippet", "key": "template", "value": "Line one\\nLine two"}
        self.store.write("writing.json", {"version": 1, "rules": [rule]})
        reply = self.post("/finish", self.utterance("Template。"))
        self.assertEqual(reply["output"], rule["value"])
        self.assertEqual(self.store.recent(), [])
        self.assertFalse(self.cloud_calls)
        self.store.write("writing.json", {"version": 1, "rules": [dict(rule, value="New")]})
        self.assertEqual(self.post("/finish", self.utterance("template"))["output"], "New")
        self.store.write("config.json", {"polish_level":"raw"})
        self.assertEqual(self.post("/finish", self.utterance("Template"))["output"], "Template")

    def test_one_click_correction_requires_verified_edit(self):
        data = self.utterance("Use Data Bricks")
        self.post("/finish", data)
        item = {"id": data["id"], "final": "Use Databricks"}
        self.assertEqual(self.post("/edit", item)["suggestion"], [])
        self.post("/delivered", {"id": data["id"], "total_ms": 320})
        self.assertEqual(self.post("/edit", item)["suggestion"], ["Data Bricks", "Databricks"])

    def test_schema_and_private_modes(self):
        self.enable_cloud()
        data = self.utterance("嗯，好的。")
        invalid = self.client.post("/finish", headers=self.auth, json=data | {"schema": 2})
        self.assertEqual(invalid.status_code, 422)
        reply = self.post("/finish", data | {"schema": 1})
        self.assertEqual((reply["status"], reply["output"]), ("fast", "好的。"))
        self.store.write("config.json", {"polish_level": "raw"})
        data = self.utterance("呃，明天。")
        reply = self.post("/finish", data)
        self.assertEqual((reply["status"], reply["output"]), ("raw", data["raw"]))
        self.assertNotIn(data["raw"], self.store.recent())
        self.assertFalse(self.cloud_calls)

    def test_worker_does_not_send_keys_or_use_http(self):
        from unittest.mock import AsyncMock
        import server
        endpoint = "http://127.0.0.1:49362/v1"
        self.store.write("keys.json", {endpoint: "test-only"})
        self.store.write("config.json", {"base_url": endpoint, "model": "local-qwen3"})
        self.assertEqual(self.store.key_for(self.store.settings()), "")
        self.assertEqual(self.store.key_for(self.store.settings() | {"model": "other"}), "test-only")
        generate = AsyncMock(return_value={"choices": [{"message": {"content": "四点。"}}]})
        with patch.object(server.rewriter, "generate", generate):
            result = self.post("/finish", self.utterance())
            self.assertEqual(result["status"], "ok")
            self.assertFalse(self.cloud_calls)
            self.assertNotIn("temporary-", str(generate.call_args))
            self.assertNotIn("test-only", str(generate.call_args))

    def test_weekly_filler_learning_is_optional(self):
        for word in ("开会", "先等等", "之后再说"):
            data = self.utterance("怎么说呢，" + word)
            self.post("/finish", data)
            self.post("/edit", {"id": data["id"], "final": word})
        self.store.review_week()
        self.assertEqual(self.store.read("memory.json")["fillers"], ["怎么说呢"])
        sample = "怎么说呢，约个时间"
        self.assertEqual(self.post("/finish", self.utterance(sample))["output"], "约个时间")
        self.store.write("config.json", {"learn_fillers": False})
        self.assertEqual(self.post("/finish", self.utterance(sample))["output"], sample)
        self.store.review_week()
        self.assertEqual(self.store.read("memory.json")["fillers"], [])

    def test_authentication(self):
        for method, path, kwargs in [
                ("GET", "/history", {}), ("GET", "/health", {}),
                ("POST", "/edit", {"json": {"id": str(uuid4()), "final": "编辑"}}),
                ("POST", "/delivered", {"json": {"id": str(uuid4()), "total_ms": 315}}),
                ("POST", "/asr", {"content": wav()}),
                ("POST", "/finish", {"json": self.utterance()})]:
            for headers in [{}, {"Authorization": "Bearer wrong"},
                            self.auth | {"Origin": "https://example.org"}]:
                result = self.client.request(method, path, headers=headers, **kwargs)
                self.assertEqual(result.status_code, 401, (path, result.text))
        self.assertTrue(self.get("/health")["ready"])
        self.assertFalse(self.get("/health")["cloud"])
        self.assertEqual(self.get("/history")["items"], [])
        self.assertFalse(self.audio_calls or self.cloud_calls)
        for name in (".token", "history.sqlite3", "config.json"):
            self.assert_private(self.home / name)

    def test_audio_and_hotwords(self):
        self.store.write("config.json", {"vocabulary": ["Swift", "FlowType"]})
        self.store.write("memory.json", {"hotwords": ["FlowType", "飞书"]})
        for invalid in [b"invalid", wav(rate=44100)]:
            response = self.client.post("/asr", content=invalid, headers=self.auth)
            self.assertEqual(response.status_code, 422)
        silence = self.client.post("/asr", content=wav(0), headers=self.auth)
        self.assertEqual(silence.json()["text"], "")
        self.assertFalse(self.audio_calls)
        response = self.client.post("/asr", content=wav(), headers=self.auth)
        self.assertEqual(response.json()["text"], "测试 FlowType")
        (length, options), = self.audio_calls
        self.assertEqual(length, 1600)
        self.assertEqual(options["hotwords"], ["FlowType", "Swift", "飞书"])
        self.assertFalse(self.cloud_calls)

    def test_history_edit_and_idempotent_finish(self):
        self.enable_cloud()
        self.assertTrue(self.get("/health")["cloud"])
        data = self.utterance()
        first = self.post("/finish", data)
        self.assertEqual((first["output"], first["status"]), ("四点。", "ok"))
        second = self.post("/finish", data | {"raw": "重试不覆盖"})
        self.assertEqual(second, first)
        self.assertEqual(len(self.cloud_calls), 1)
        for new in ["四点半。", "四点半开会"]:
            self.assertTrue(self.post("/edit", {"id": data["id"], "final": new})["ok"])
        self.assertEqual(self.store.recent(), ["四点半开会"])
        records = self.get("/history")["items"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["output"], "四点。")
        self.assertEqual(records[0]["total_ms"], 240 + first["polish_ms"])
        with self.store.db() as con:
            row = dict(con.execute("SELECT * FROM history").fetchone())
        self.assertEqual((row["raw"], row["output"], row["final"]),
                         (data["raw"], "四点。", "四点半开会"))
        self.assertNotIn("temporary-", str(row))
        self.post("/finish", self.utterance("下一条"))
        prompt = json.loads(self.cloud_calls[-1].content)["messages"][-1]["content"]
        self.assertEqual(json.loads(prompt)["recent"], ["四点半开会"])

    def test_concurrent_finish_is_coalesced(self):
        self.enable_cloud()
        type(self).delay = .075
        data = self.utterance()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.post("/finish", data), range(4)))
        self.assertEqual(results, [results[0]] * 4)
        self.assertEqual(results[0]["output"], "四点。")
        self.assertEqual(len(self.cloud_calls), 1)
        self.assertEqual(len(self.get("/history")["items"]), 1)

    def test_delivery_is_first_ax_confirmation_only(self):
        self.post("/finish", self.utterance("剪贴板"))
        item = self.utterance()
        result = self.post("/finish", item)
        backend_ms = item["elapsed_ms"] + result["polish_ms"]
        report = {"id": item["id"], "total_ms": backend_ms + 53}
        self.assertTrue(self.post("/delivered", report)["ok"])
        self.assertTrue(self.post("/delivered", report | {"total_ms": 9876})["ok"])
        self.assertEqual(self.post("/finish", item), result)
        actual, copied = self.get("/history")["items"]
        self.assertEqual(actual["total_ms"], report["total_ms"])
        self.assertEqual(actual["backend_ms"], backend_ms)
        self.assertEqual(actual["ax_confirmed"], 1)
        self.assertEqual(copied["ax_confirmed"], 0)
        self.assertEqual(copied["total_ms"], copied["backend_ms"])
        self.store.review_week()
        memory = self.store.read("memory.json")
        self.assertEqual(memory["ax_confirmed_samples"], 1)
        self.assertEqual(memory["latency"]["total_ms"]["p50"], report["total_ms"])
        self.assertIn("backend_ms", memory["latency"])

    def test_delivery_rejects_unknown_stale_and_invalid_reports(self):
        item = self.utterance()
        report = {"id": item["id"], "total_ms": 500}
        self.assertFalse(self.post("/delivered", report)["ok"])
        self.post("/finish", item)
        for invalid in [-1, 2**64, True, 44.5]:
            response = self.client.post("/delivered", headers=self.auth,
                                        json=report | {"total_ms": invalid})
            self.assertEqual(response.status_code, 422)
        with self.store.db() as con:
            con.execute("UPDATE history SET created=? WHERE id=?", (time.time() - 610, item["id"]))
        self.assertFalse(self.post("/delivered", report)["ok"])
        self.assertEqual(self.get("/history")["items"][0]["ax_confirmed"], 0)

    def test_legacy_history_is_preserved_and_not_counted_as_measured(self):
        item = self.utterance()
        self.post("/finish", item)
        before, = self.get("/history")["items"]
        with self.store.db() as con:
            con.execute("ALTER TABLE history DROP COLUMN backend_ms")
            con.execute("ALTER TABLE history DROP COLUMN ax_confirmed")
            con.execute("ALTER TABLE history DROP COLUMN audio_ms")
        self.store.setup()
        self.store.setup()
        restored, = self.get("/history")["items"]
        self.assertEqual(restored, before)
        self.assertIsNone(restored["audio_ms"])
        self.store.review_week()
        memory = self.store.read("memory.json")
        self.assertEqual(memory["ax_confirmed_samples"], 0)
        self.assertNotIn("total_ms", memory["latency"])
        self.assertEqual(memory["latency"]["backend_ms"]["p95"], before["total_ms"])

    def test_audio_duration_is_optional_and_idempotent(self):
        measured = self.utterance("实测时长") | {"audio_ms": 2570}
        self.post("/finish", measured)
        self.post("/finish", measured | {"audio_ms": 9999})
        self.post("/finish", self.utterance("旧版本"))
        self.post("/finish", self.utterance("无时长") | {"audio_ms": 0})
        for invalid in [-1, 2**64, False, 12.5, "12"]:
            response = self.client.post("/finish", headers=self.auth,
                                        json=self.utterance() | {"audio_ms": invalid})
            self.assertEqual(response.status_code, 422)
        self.store.setup()
        values = {row["output"]: row["audio_ms"] for row in self.get("/history")["items"]}
        self.assertEqual(values, {"实测时长": 2570, "旧版本": None, "无时长": None})

    def test_benchmark_never_calls_cloud_or_commits(self):
        existing = self.utterance("保留旧记录")
        self.post("/finish", existing)
        before = self.get("/history")
        self.enable_cloud()
        audio = self.client.post("/asr", content=wav(), headers=self.auth).json()
        self.assertEqual(len(self.audio_calls), 1)
        benchmark = self.utterance(audio["text"]) | {"benchmark": True, "mode": "translate"}
        for uid in (benchmark["id"], existing["id"]):
            result = self.post("/finish", benchmark | {"id": uid})
            self.assertEqual(result["status"], "offline")
            self.assertEqual(result["output"], audio["text"])
            self.assertGreaterEqual(result["polish_ms"], 0)
        self.assertFalse(self.cloud_calls)
        self.assertEqual(self.get("/history"), before)
        self.assertEqual(self.store.recent(), ["保留旧记录"])

    def test_review_refreshes_next_asr_and_cloud_prompt(self):
        for prefix in ("今天用", "明天用"):
            item = self.utterance(prefix + "飞鼠。")
            self.post("/finish", item)
            self.post("/edit", {"id": item["id"], "final": prefix + "飞书"})
        self.store.review_week()
        self.assertEqual(self.store.read("memory.json")["corrections"], {"飞鼠": "飞书"})
        self.client.post("/asr", content=wav(), headers=self.auth)
        self.assertIn("飞书", self.audio_calls[0][1]["hotwords"])
        self.enable_cloud()
        self.post("/finish", self.utterance("继续用飞鼠"))
        prompt = json.loads(self.cloud_calls[-1].content)["messages"][-1]["content"]
        self.assertEqual(json.loads(prompt)["corrections"], {"飞鼠": "飞书"})

    def test_no_cloud_and_failed_polish(self):
        data = self.utterance() | {"mode": "translate"}
        first = self.post("/finish", data)
        self.assertEqual((first["output"], first["status"]), (data["raw"], "offline"))
        self.enable_cloud()
        self.store.write("config.json", {"base_url": "https://other.invalid/v1"})
        self.assertEqual(self.post("/finish", self.utterance())["status"], "offline")
        self.assertFalse(self.cloud_calls)
        self.store.write("config.json", {})
        for reply, status in [(httpx.ReadTimeout("timeout"), "timeout"),
                              (httpx.ConnectError("offline"), "error"), ("", "error")]:
            type(self).reply = reply
            item = self.utterance("原文保留")
            result = self.post("/finish", item)
            self.assertEqual((result["status"], result["output"]), (status, item["raw"]))
        self.assertEqual(len(self.cloud_calls), 3)
        self.assertEqual(len(self.get("/history")["items"]), 5)

    def test_recent_edit_and_review_windows(self):
        now = time.time()
        week = 7 * 86400
        for age in [week + 10, week - 10, 610, 590]:
            data = self.utterance(str(age))
            self.post("/finish", data)
            with self.store.db() as con:
                con.execute("UPDATE history SET created=? WHERE id=?", (now - age, data["id"]))
            edited = self.post("/edit", {"id": data["id"], "final": "刚编辑"})
            self.assertEqual(edited["ok"], age < 600)
        self.assertEqual(self.store.recent(), ["刚编辑"])
        for number in range(4):
            self.post("/finish", self.utterance("新" + str(number)))
        self.assertEqual(self.store.recent(), ["新3", "新2", "新1"])
        self.assertEqual(len(self.get("/history")["items"]), 5)
        self.store.review_week()
        memory = self.store.read("memory.json")
        self.assertEqual(memory["samples"], 7)
        self.assertEqual(memory["edits"], 1)
        self.assertFalse(self.cloud_calls)
        self.assert_private(self.home / "memory.json")


if __name__ == "__main__":
    unittest.main()
