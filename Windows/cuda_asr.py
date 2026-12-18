"""Optional, offline Qwen3-ASR on NVIDIA GPUs. Imported in the ASR process only."""
import argparse
import gc
import os
import sys
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Service"))
import storage as store
from backend import join
from model_files import ensure_file
from recognizer import RATE, _chunks, _hotwords


REPO = "https://huggingface.co/Qwen/Qwen3-ASR-1.7B-hf"
REVISION = "bcd2b5b7f32b480ab5790554cfa8347f246a14f3"
FILES = {
    "chat_template.jinja": "f50e6b694fbf4a683206e37869990d68333fe95d285730f084c838a34b0d98c2",
    "config.json": "117ac8e63e2af7cae3665e5a632d6eb03f5f384915519ceb6403c15ec6533f63",
    "generation_config.json": "9939fc9388b79bd70757f938b87381e817173d6a6158f5af6506c0b73e775c3c",
    "processor_config.json": "bc0b230081b44e629dd5b9045b78495615c1831b4b9f4cffe97bd37e82a6156a",
    "tokenizer_config.json": "945e980986de2ca7768f3326bfdbb4fbea3406f972b8ae0be233089f2b253c11",
    "tokenizer.json": "fe1fad59be22a41ee293363fcf95fdedbc7c93f3b49270b1d2e18bd1399a7a05",
    "model.safetensors": "2db53c7d81bd9b8cbc6a074e89be2c968a0d373fb4ee68bb1b1e14f7042dfee1",
}


def verify(download=False):
    root = store.ROOT / "model-cuda"
    for name, digest in FILES.items():
        ensure_file(root / name, digest, f"{REPO}/resolve/{REVISION}/{name}", download)
    return root


def _require_cuda(torch):
    if not torch.cuda.is_available() or torch.cuda.mem_get_info()[0] < 4608 * 1024**2:
        raise RuntimeError("CUDA unavailable or insufficient free video memory")


class GreedyGraph:
    """Replay the fixed single-token decoder. Audio prefill stays variable length."""
    # 60 s × 13 audio tokens, bounded hints, template and up to 1128 generated
    # tokens. Do not impose the small INT8 export's context on CUDA.
    LONG = 2304
    SHORT = 512

    def __init__(self, model, capacity=LONG, *, stream=None):
        import torch
        from transformers import StaticCache

        self.model = model
        self.capacity = capacity
        self.cache = StaticCache(config=model.config, max_cache_len=self.capacity)
        self.token = torch.zeros((1, 1), device=model.device, dtype=torch.long)
        self.eos = model.generation_config.eos_token_id
        self.graph = torch.cuda.CUDAGraph()
        # Replay reads this allocation by address. Keep a strong reference.
        self.positions = torch.arange(self.capacity, device=model.device)

        def step():
            # The cache length is a device tensor. Mask unused KV slots,
            # including any tokens from the previous phrase, on every replay.
            mask = (self.positions <= self.cache.get_seq_length()).view(1, 1, 1, -1)
            self.token.copy_(self.next_token(input_ids=self.token, attention_mask=mask))

        if stream is None:
            stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(3):
                step()
        torch.cuda.current_stream().wait_stream(stream)
        with torch.cuda.graph(self.graph, stream=stream):
            step()

    def next_token(self, **inputs):
        return self.model(**inputs, cache=self.cache, use_cache=True, logits_to_keep=1).logits.argmax(-1)

    def decode(self, inputs, limit, interrupt):
        self.cache.reset()
        self.token.copy_(self.next_token(**inputs))
        tokens = []
        for i in range(limit):
            if interrupt and interrupt():
                break
            if i:
                self.graph.replay()
            token = self.token.item()
            if token in self.eos:
                break
            tokens.append(token)
        return tokens


class Recognizer:
    def __init__(self, processor, model, interrupt):
        self.processor = processor
        self.model = model
        self.interrupt = interrupt
        self.graph = None
        self.short_graph = None
        self._capture_stream = None
        self._parked = False

    def _warm_graphs(self):
        import torch
        # Captures are serial. Reuse one stream for both shapes and all wake
        # cycles so cuBLAS does not retain workspaces for new streams each time.
        if self._capture_stream is None:
            self._capture_stream = torch.cuda.Stream()
        silence = np.zeros(RATE, dtype=np.float32)
        with torch.inference_mode():
            self.graph = GreedyGraph(self.model, stream=self._capture_stream)
        self.generate(silence, max_tokens=8)
        # Always warm the full graph first. A short cache is optional.
        if torch.cuda.mem_get_info()[0] >= 1024**3:
            try:
                with torch.inference_mode():
                    self.short_graph = GreedyGraph(self.model, GreedyGraph.SHORT, stream=self._capture_stream)
                self.generate(silence, max_tokens=8)
            except torch.cuda.OutOfMemoryError:
                self.short_graph = None

    def park(self):
        """Release GPU weights and decoder caches between serial requests."""
        if self._parked:
            return
        import torch
        torch.cuda.synchronize()
        # Replays reference the old weights by address. Drop both graphs and
        # their static KV tensors before moving any of the weights.
        self.short_graph = self.graph = None
        self.model.to("cpu")
        self._parked = True
        gc.collect()
        torch.cuda.empty_cache()

    def resume(self):
        """Move the same model back to CUDA and capture fresh decoder graphs."""
        if not self._parked:
            return
        import torch
        _require_cuda(torch)
        self._parked = False
        try:
            self.model.to("cuda").eval()
            self._warm_graphs()
        except Exception:
            # Preserve the original failure for the worker's CPU fallback.
            with suppress(Exception):
                self.park()
            raise

    def graph_for(self, length, limit):
        # Size for the entire prompt (including hotwords) and worst-case
        # completion. Never shorten a generation to fit the smaller cache.
        for graph in (self.short_graph, self.graph):
            if graph is not None and length + limit <= graph.capacity:
                return graph
        return None

    def generate(self, samples, *, hotwords=None, chunk_duration=60, max_tokens=256, verbose=False):
        if self._parked:
            raise RuntimeError("Resume the CUDA recognizer before decoding")
        import torch
        parts = []
        hints = _hotwords(hotwords)
        with torch.inference_mode():
            for chunk in _chunks(samples, chunk_duration, max_seconds=60):
                inputs = self.processor.apply_transcription_request(
                    audio=chunk, prompt=hints or None, return_tensors="pt"
                ).to(device=self.model.device, dtype=self.model.dtype)
                length = inputs["input_ids"].shape[1]
                limit = min(max_tokens, max(64, int(len(chunk) / RATE * 18 + 48)))
                graph = self.graph_for(length, limit)
                if graph is not None:
                    tokens = graph.decode(inputs, limit, self.interrupt)
                else:
                    result = self.model.generate(
                        **inputs, do_sample=False, max_new_tokens=limit,
                        stopping_criteria=[self.interrupt] if self.interrupt else None,
                    )
                    tokens = result[0, length:]
                if self.interrupt and self.interrupt():
                    return SimpleNamespace(text="")
                if len(tokens):
                    parts.append(self.processor.decode(tokens, return_format="transcription_only"))
        return SimpleNamespace(text=join(parts))


def load(cancel=None):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import torch

    _require_cuda(torch)
    from transformers import AutoProcessor, Qwen3ASRForConditionalGeneration

    torch.set_num_threads(2)
    root = verify()
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    processor = AutoProcessor.from_pretrained(root, local_files_only=True)
    model = Qwen3ASRForConditionalGeneration.from_pretrained(
        root, dtype=dtype, local_files_only=True, use_safetensors=True
    ).to("cuda").eval()

    def interrupt(*args, **kwargs):
        return bool(cancel.value)

    recognizer = Recognizer(processor, model, interrupt if cancel is not None else None)
    recognizer._warm_graphs()
    return recognizer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    verify(download=args.download)
    print("Verified Qwen3-ASR-1.7B CUDA model.")
