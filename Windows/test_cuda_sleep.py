"""GPU lifecycle tests with in-memory stand-ins. Never import torch or load weights."""
import sys
import unittest
import weakref
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

import cuda_asr


class CudaSleep(unittest.TestCase):
    def setUp(self):
        torch = MagicMock()
        self.cuda = torch.cuda
        self.cuda.is_available.return_value = True
        self.cuda.mem_get_info.return_value = (6 * 1024**3, 0)
        self.cuda.OutOfMemoryError = MemoryError
        self.enterContext(patch.dict(sys.modules, torch=torch))
        self.collect = self.enterContext(patch("cuda_asr.gc.collect"))
        self.model = Mock()
        self.model.to.return_value = self.model
        processor = Mock()
        processor.apply_transcription_request.return_value.to.return_value = {
            "input_ids": SimpleNamespace(shape=(1, 32))}
        processor.decode.return_value = "hello"
        self.asr = cuda_asr.Recognizer(processor, self.model, None)

        self.streams = []
        self.steps = []

        def capture(model, capacity=2304, *, stream):
            self.assertIs(model, self.model)
            self.streams.append(stream)

            def decode(inputs, limit, interrupt):
                self.steps.append((capacity, limit))
                return [42]

            return SimpleNamespace(capacity=capacity, decode=decode)

        self.capture = self.enterContext(patch("cuda_asr.GreedyGraph", side_effect=capture))
        self.capture.SHORT = 512

    def test_idle_park_is_idempotent_and_drops_graphs_before_moving_weights(self):
        events = []
        self.cuda.synchronize.side_effect = lambda: events.append("sync")
        self.collect.side_effect = lambda: events.append("gc")
        self.cuda.empty_cache.side_effect = lambda: events.append("release")
        self.asr.graph, self.asr.short_graph = Mock(), Mock()
        refs = [weakref.ref(self.asr.graph), weakref.ref(self.asr.short_graph)]

        def move(device):
            self.assertTrue(all(ref() is None for ref in refs))
            events.append(device)

        self.model.to.side_effect = move
        self.asr.park()
        self.asr.park()
        self.assertEqual(events, ["sync", "cpu", "gc", "release"])
        with self.assertRaises(RuntimeError):
            self.asr.generate([0.0])
        self.asr.processor.apply_transcription_request.assert_not_called()

    def test_repeated_wakes_capture_both_shapes_on_one_stream_and_warm_in_order(self):
        self.asr._warm_graphs()
        for _ in range(3):
            previous = self.asr.graph, self.asr.short_graph
            self.asr.park()
            self.asr.resume()
            self.asr.resume()
            self.assertIsNot(self.asr.graph, previous[0])
            self.assertIsNot(self.asr.short_graph, previous[1])
        self.assertEqual(self.model.to.call_args_list, [call("cpu"), call("cuda")] * 3)
        self.cuda.Stream.assert_called_once_with()
        self.assertEqual(self.streams, [self.cuda.Stream.return_value] * 8)
        self.assertEqual(self.steps, [(2304, 8), (512, 8)] * 4)

    def test_insufficient_free_memory_does_not_move_weights(self):
        self.asr.park()
        self.cuda.mem_get_info.return_value = (4608 * 1024**2 - 1, 0)
        with self.assertRaisesRegex(RuntimeError, "insufficient"):
            self.asr.resume()
        self.model.to.assert_called_once_with("cpu")
        self.capture.assert_not_called()

    def test_wake_warmup_failure_releases_partial_graphs_and_propagates(self):
        self.asr.park()
        self.asr.processor.decode.side_effect = RuntimeError("warmup")
        with self.assertRaisesRegex(RuntimeError, "warmup"):
            self.asr.resume()
        self.assertIsNone(self.asr.graph)
        self.assertIsNone(self.asr.short_graph)
        self.assertEqual(self.model.to.call_args_list, [call("cpu"), call("cuda"), call("cpu")])

    def test_wake_can_skip_optional_short_graph_after_memory_pressure(self):
        self.asr._warm_graphs()
        self.asr.park()
        self.cuda.mem_get_info.side_effect = [(6 * 1024**3, 0), (1024**3 - 1, 0)]
        self.asr.resume()
        self.assertIsNone(self.asr.short_graph)
        self.assertIs(self.asr.graph_for(32, 64), self.asr.graph)
        self.assertEqual(self.steps, [(2304, 8), (512, 8), (2304, 8)])
