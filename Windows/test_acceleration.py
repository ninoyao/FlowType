"""Offline accelerator selection and cancellation. No real device or dependencies."""
import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

import backend
import cuda_asr


class Parking(unittest.TestCase):
    """The real worker loop with a fake model, pipe and process."""
    def setUp(self):
        self.enterContext(patch("backend.multiprocessing.get_context", side_effect=AssertionError))
        with patch("backend.Path.is_file", return_value=False):
            self.asr = backend.ASR()
        self.asr.cuda_enabled = True
        self.wav = b"w" * 100

    def start(self, device):
        self.asr.device = device
        self.asr.process = Mock()
        self.asr.process.is_alive.return_value = True
        self.asr.interrupt = SimpleNamespace(value=0) if device == "cuda" else None
        self.asr.pipe = Mock()
        self.asr.pipe.recv.return_value = "hello"
        return self.asr.pipe

    def test_worker_acknowledges_commands_separately_from_speech(self):
        pipe = Mock()
        pipe.recv_bytes.side_effect = [backend._PARK, backend._RESUME, self.wav, b""]
        server = Mock()
        server.decode.return_value = "park"
        with patch.dict(sys.modules, server=server), patch.object(cuda_asr, "load") as load:
            backend._recognize(pipe, "cuda", None)
        self.assertEqual(load.return_value.method_calls, [call.park(), call.resume()])
        self.assertEqual(pipe.send.call_args_list,
                         [call("cuda"), call(backend._PARK), call(backend._RESUME), call("park")])
        server.decode.assert_called_once_with(self.wav)
        pipe.close.assert_called_once()

    def test_worker_exception_is_not_reported_as_success_or_leaked(self):
        pipe = Mock()
        pipe.recv_bytes.side_effect = [backend._PARK, b""]
        with patch.dict(sys.modules, server=Mock()), patch.object(cuda_asr, "load") as load:
            load.return_value.park.side_effect = RuntimeError("private input")
            backend._recognize(pipe, "cuda", None)
        self.assertEqual(pipe.send.call_args_list, [call("cuda"), call(None)])
        pipe.close.assert_called_once()

    def test_park_and_warm_are_idempotent_and_keep_the_same_worker(self):
        self.assertFalse(self.asr.sleeping)
        self.assertFalse(self.asr.park())
        pipe = self.start("cuda")
        pipe.recv.side_effect = [backend._PARK, backend._RESUME]
        self.assertTrue(self.asr.park())
        self.assertTrue(self.asr.park())
        self.assertTrue(self.asr.sleeping)
        self.assertEqual(self.asr.device, "cuda")
        self.asr.interrupt.value = 1
        pipe.send_bytes.side_effect = lambda _: self.assertEqual(self.asr.interrupt.value, 0)
        self.asr.warm()
        self.asr.warm()
        self.assertFalse(self.asr.sleeping)
        self.assertFalse(self.asr.fallback)
        self.assertEqual(pipe.send_bytes.call_args_list, [call(backend._PARK), call(backend._RESUME)])
        pipe.close.assert_not_called()

    def test_park_failure_releases_worker_and_cuda_can_restart_on_demand(self):
        for reply in (None, "park", EOFError(), TimeoutError()):
            with self.subTest(reply=reply):
                pipe = self.start("cuda")
                process = self.asr.process
                pipe.recv.side_effect = [reply]
                with patch.object(self.asr, "_start") as start:
                    self.assertFalse(self.asr.park())
                    self.assertFalse(self.asr.sleeping)
                    self.assertFalse(self.asr.fallback)
                    self.assertIsNone(self.asr.device)
                    self.assertIsNone(self.asr.process)
                    pipe.close.assert_called_once()
                    process.close.assert_called_once()
                    start.assert_not_called()
                    self.asr.warm()
                    start.assert_called_once_with("cuda")

    def test_decode_resumes_if_needed_and_skips_empty_or_cancelled_audio(self):
        pipe = self.start("cuda")
        pipe.recv.side_effect = [backend._PARK, backend._RESUME, "hello"]
        self.assertTrue(self.asr.park())
        cancelled = threading.Event()
        self.assertEqual(self.asr.decode(b"x" * 44, cancelled), ("", 0))
        cancelled.set()
        self.assertEqual(self.asr.decode(self.wav, cancelled), ("", 0))
        self.assertTrue(self.asr.sleeping)
        self.assertEqual(self.asr.decode(self.wav, threading.Event())[0], "hello")
        self.assertEqual(pipe.send_bytes.call_args_list,
                         [call(backend._PARK), call(backend._RESUME), call(self.wav)])

    def test_cancel_during_resume_drains_ack_without_sending_abandoned_audio(self):
        pipe = self.start("cuda")
        pipe.recv.side_effect = [backend._PARK, backend._RESUME, "next"]
        self.assertTrue(self.asr.park())
        cancelled = threading.Event()
        pipe.send_bytes.side_effect = lambda _: cancelled.set()
        self.assertEqual(self.asr.decode(self.wav, cancelled), ("", 0))
        self.assertFalse(self.asr.sleeping)
        self.assertFalse(self.asr.fallback)
        self.assertEqual(self.asr.decode(b"x" * 100, threading.Event())[0], "next")
        self.assertEqual(pipe.send_bytes.call_args_list,
                         [call(backend._PARK), call(backend._RESUME), call(b"x" * 100)])

    def test_failed_resume_switches_to_cpu_once_and_decodes_same_wav(self):
        pipe = self.start("cuda")
        pipe.recv.side_effect = [backend._PARK, None]
        self.assertTrue(self.asr.park())
        with patch.object(self.asr, "_start", side_effect=self.start) as start:
            self.assertEqual(self.asr.decode(self.wav, threading.Event())[0], "hello")
            self.assertFalse(self.asr.sleeping)
            self.assertEqual(self.asr.device, "cpu")
            self.assertTrue(self.asr.fallback)
            self.assertFalse(self.asr.park())
            self.asr.warm()
            start.assert_called_once_with("cpu")
        self.asr.pipe.send_bytes.assert_called_once_with(self.wav)
        pipe.close.assert_called_once()

    def test_shutdown_during_resume_cannot_create_another_worker(self):
        pipe = self.start("cuda")
        pipe.recv.return_value = backend._PARK
        self.assertTrue(self.asr.park())
        pipe.send_bytes.side_effect = lambda _: self.asr.closing.set()
        with patch.object(self.asr, "_start") as start:
            self.assertEqual(self.asr.decode(self.wav, threading.Event()), ("", 0))
            self.assertFalse(self.asr.park())
            self.assertFalse(self.asr.fallback)
            self.assertFalse(self.asr.sleeping)
            self.assertIsNone(self.asr.device)
            start.assert_not_called()
        pipe.close.assert_called_once()

    def test_dead_parked_worker_falls_back_without_sending_resume(self):
        pipe = self.start("cuda")
        pipe.recv.return_value = backend._PARK
        self.assertTrue(self.asr.park())
        self.asr.process.is_alive.return_value = False
        with patch.object(self.asr, "_start", side_effect=self.start) as start:
            self.asr.warm()
            self.asr.warm()
            start.assert_called_once_with("cpu")
        pipe.send_bytes.assert_called_once_with(backend._PARK)
        self.assertFalse(self.asr.sleeping)
        self.assertTrue(self.asr.fallback)

    def test_cancel_with_broken_pipe_does_not_retry_or_disable_cuda(self):
        pipe = self.start("cuda")
        cancelled = threading.Event()
        pipe.send_bytes.side_effect = lambda _: cancelled.set()
        pipe.recv.side_effect = EOFError()
        with patch.object(self.asr, "_start") as start:
            self.assertEqual(self.asr.decode(self.wav, cancelled), ("", 0))
            start.assert_not_called()
        pipe.close.assert_called_once()
        self.assertFalse(self.asr.fallback)
        self.assertIsNone(self.asr.device)


class Acceleration(unittest.TestCase):
    def setUp(self):
        with patch("backend.Path.is_file", return_value=False):
            self.asr = backend.ASR()

    def test_cpu_install_never_probes_cuda(self):
        with patch.object(self.asr, "_start") as start:
            self.asr.warm()
            start.assert_called_once_with("cpu")

    def test_cuda_load_error_disables_it_for_session(self):
        self.asr.cuda_enabled = True
        with patch.object(self.asr, "_start", side_effect=[OSError(), None, None]) as start:
            self.asr.warm()
            self.asr.warm()
            self.assertTrue(self.asr.fallback)
            self.assertEqual(start.call_args_list, [call("cuda"), call("cpu"), call("cpu")])

    def test_cuda_native_failure_replays_same_segment_on_cpu(self):
        def start(device):
            self.asr.device = device
            self.asr.process = Mock()
            self.asr.pipe = Mock()
            self.asr.pipe.recv.return_value = "hello"

        self.asr.cuda_enabled = True
        start("cuda")
        gpu = self.asr.pipe
        gpu.recv.side_effect = EOFError()
        wav = b"w" * 100
        with patch.object(self.asr, "_start", side_effect=start):
            result = self.asr.decode(wav, threading.Event())
        self.assertEqual(result[0], "hello")
        self.assertEqual(self.asr.device, "cpu")
        self.assertTrue(self.asr.fallback)
        for pipe in gpu, self.asr.pipe:
            pipe.send_bytes.assert_called_once_with(wav)

    def test_interrupt_drains_cancelled_segment_and_reuses_gpu(self):
        asr = self.asr
        asr.device = "cuda"
        asr.process = Mock()
        asr.interrupt = SimpleNamespace(value=0)
        asr.pipe = Mock()
        asr.pipe.recv.side_effect = ["abandoned", "next"]
        abort = threading.Event()
        asr.pipe.send_bytes.side_effect = lambda wav: abort.set()
        self.assertEqual(asr.decode(b"w" * 100, abort), ("", 0))
        self.assertTrue(asr.interrupt.value)
        self.assertEqual(asr.decode(b"x" * 100, threading.Event())[0], "next")
        self.assertFalse(asr.interrupt.value)
        asr.process.terminate.assert_not_called()

    def test_empty_final_marker_does_not_load_or_send_to_model(self):
        with patch.object(self.asr, "_start") as start:
            self.assertEqual(self.asr.decode(b"w" * 44, threading.Event()), ("", 0))
            start.assert_not_called()

    def test_offline_startup_verifies_only_pinned_files(self):
        with patch("cuda_asr.ensure_file") as check:
            root = cuda_asr.verify()
            for filename, digest in cuda_asr.FILES.items():
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
                check.assert_any_call(root / filename, digest,
                                      f"{cuda_asr.REPO}/resolve/{cuda_asr.REVISION}/{filename}", False)
            self.assertEqual(check.call_count, len(cuda_asr.FILES))

    def test_graph_selection_includes_prompt_and_full_generation_budget(self):
        recognizer = cuda_asr.Recognizer(None, None, None)
        short = recognizer.short_graph = SimpleNamespace(capacity=512)
        full = recognizer.graph = SimpleNamespace(capacity=2304)
        self.assertIs(recognizer.graph_for(256, 256), short)
        self.assertIs(recognizer.graph_for(257, 256), full)
        self.assertIs(recognizer.graph_for(256, 257), full)
        self.assertIs(recognizer.graph_for(1176, 1128), full)
        self.assertIsNone(recognizer.graph_for(1177, 1128))
        self.assertIs(recognizer.graph_for(30, 64), short)

    def test_missing_short_graph_keeps_original_cuda_path(self):
        recognizer = cuda_asr.Recognizer(None, None, None)
        self.assertIsNone(recognizer.graph_for(30, 64))
        full = recognizer.graph = SimpleNamespace(capacity=2304)
        self.assertIs(recognizer.graph_for(30, 64), full)
        self.assertIsNone(recognizer.graph_for(2300, 64))

    def test_short_graph_only_uses_spare_memory_and_can_fail_independently(self):
        torch = MagicMock()
        torch.cuda.OutOfMemoryError = MemoryError
        torch.cuda.is_available.return_value = True
        full = SimpleNamespace(capacity=2304)
        short = SimpleNamespace(capacity=512)
        for spare, second, expected in (
            (1024**3 - 1, short, full),
            (1024**3, MemoryError(), full),
            (1024**3, short, short),
        ):
            torch.cuda.mem_get_info.side_effect = [(6 * 1024**3, 0), (spare, 0)]
            with (self.subTest(spare=spare, graph=second), patch.dict(os.environ),
                  patch.dict(sys.modules, torch=torch, transformers=MagicMock()),
                  patch("cuda_asr.verify"), patch.object(cuda_asr.Recognizer, "generate"),
                  patch("cuda_asr.GreedyGraph", side_effect=[full, second]) as capture):
                recognizer = cuda_asr.load()
                self.assertEqual(capture.call_count, 1 if spare < 1024**3 else 2)
                self.assertIs(recognizer.graph_for(40, 100), expected)
                self.assertIs(recognizer.graph_for(500, 300), full)

    def test_graph_resets_each_phrase_and_stops_before_special_tokens(self):
        graph = cuda_asr.GreedyGraph.__new__(cuda_asr.GreedyGraph)
        graph.cache = Mock()
        graph.token = Mock()
        graph.eos = [99, 100]
        graph.token.item.side_effect = [8, 3, 99, 2, 100]
        graph.next_token = Mock()
        graph.graph = Mock()
        self.assertEqual(graph.decode({}, 25, None), [8, 3])
        self.assertEqual(graph.decode({}, 25, None), [2])
        self.assertEqual(graph.cache.reset.call_count, 2)
        self.assertEqual(graph.graph.replay.call_count, 3)
        self.assertEqual(graph.decode({}, 25, lambda: True), [])
        self.assertEqual(graph.graph.replay.call_count, 3)
