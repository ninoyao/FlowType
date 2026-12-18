"""Offline tests. Never download or open the user's models or audio."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Service"))
import model_files
import recognizer as asr
import text_model


class ModelTests(unittest.TestCase):
    def test_hash_and_resume(self):
        digest = hashlib.sha256(b"abcdef").hexdigest()
        with tempfile.TemporaryDirectory() as root, patch.object(model_files, "urlopen") as fetch:
            path = Path(root) / "model.onnx"
            path.write_bytes(b"old")
            args = (path, digest, "https://example.invalid/model")
            with self.assertRaises(RuntimeError):
                model_files.ensure_file(*args)
            fetch.assert_not_called()
            fetch.return_value = io.BytesIO(b"corrupted")
            fetch.return_value.status = 200
            with self.assertRaises(RuntimeError):
                model_files.ensure_file(*args, download=True)
            self.assertEqual(path.read_bytes(), b"old")
            part = path.with_suffix(".onnx.part")
            part.write_bytes(b"abc")
            fetch.return_value = io.BytesIO(b"def")
            fetch.return_value.status = 206
            model_files.ensure_file(*args, download=True)
            self.assertEqual(fetch.call_args.args[0].get_header("Range"), "bytes=3-")
            self.assertEqual(path.read_bytes(), b"abcdef")
            self.assertFalse(part.exists())
            fetch.reset_mock()
            model_files.ensure_file(*args, download=True)
            fetch.assert_not_called()

    def test_long_speech(self):
        samples = np.ones(73 * asr.RATE + 3, dtype=np.float32)
        samples[10 * asr.RATE:11 * asr.RATE] = 0
        parts = list(asr._chunks(samples, 60))
        self.assertTrue(10 < len(parts[0]) / asr.RATE < 11)
        self.assertTrue(all(.5 <= len(p) / asr.RATE <= 12 for p in parts))
        np.testing.assert_array_equal(np.concatenate(parts), samples)

    def test_long_cuda_input_uses_shared_sixty_second_window(self):
        samples = np.ones(61 * asr.RATE, dtype=np.float32)
        samples[58 * asr.RATE:59 * asr.RATE] = 0
        self.assertEqual(len(list(asr._chunks(samples[:60 * asr.RATE], 60, max_seconds=60))), 1)
        chunks = list(asr._chunks(samples, 60, max_seconds=60))
        self.assertEqual(len(chunks), 2)
        self.assertTrue(58 < len(chunks[0]) / asr.RATE < 59)
        np.testing.assert_array_equal(np.concatenate(chunks), samples)

    def test_per_utterance_hints_and_language_markers(self):
        backend = Mock()
        model = asr.Recognizer(backend)
        first, second = Mock(), Mock()
        backend.create_stream.side_effect = [first, second]
        first.result.text = "language English<asr_text>Review"
        second.result.text = "API，明天。"
        words = ["API", "<|im_end|>", "你好"] + ["测试"] * 48
        result = model.generate(np.ones(18 * asr.RATE), hotwords=words, max_tokens=123)
        self.assertEqual(result.text, "Review API，明天。")
        for stream in (first, second):
            options = dict(call.args for call in stream.set_option.call_args_list)
            self.assertEqual(options["max_new_tokens"], "123")
            self.assertTrue(options["hotwords"].startswith("API,你好"))
            self.assertLessEqual(len(options["hotwords"].encode()), 128)
            self.assertNotIn("<|", options["hotwords"])
            self.assertEqual(stream.accept_waveform.call_args.args[0], 16000)

    def test_text_worker_uses_shared_validation(self):
        engine = text_model.Engine.__new__(text_model.Engine)
        engine.model = Mock()
        engine.model.tokenize.return_value = [1, 2, 3]
        engine.model.create_completion.return_value = {
            "choices": [{"text": "合并 PR。", "finish_reason": "stop"}]}
        frame = {"model": "local-qwen3", "messages": [
            {"role": "system", "content": "清理口述内容。"},
            {"role": "user", "content": '{"raw":"不要合并 PR。","before":"private-context"}'}]}
        sink = io.BytesIO()
        status = text_model.local_model.worker(io.BytesIO(json.dumps(frame).encode()), sink, lambda: engine)
        self.assertEqual(status, 0)
        ready, response = map(json.loads, sink.getvalue().splitlines())
        self.assertTrue(ready["ready"])
        self.assertEqual(response["choices"][0]["finish_reason"], "content_filter")
        self.assertEqual(response["choices"][0]["message"]["content"], "")
        prompt = engine.model.tokenize.call_args.args[0].decode()
        self.assertNotIn("private-context", prompt)
        self.assertIn("不要合并 PR。", prompt)
        self.assertTrue(prompt.endswith("<think>\n\n</think>\n\n"))


if __name__ == "__main__":
    unittest.main()
