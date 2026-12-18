"""Windows CPU adapter for the resident Qwen3-ASR recognizer in Service/server.py."""
import argparse
import os
import re
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Service"))
import storage as store
from backend import join
from model_files import ensure_file


# Apache-2.0 conversion of Qwen/Qwen3-ASR-1.7B. Download only these artifacts.
REPO = "https://huggingface.co/thieunv-asilla/sherpa-onnx-qwen3-asr-1.7B-int8"
REVISION = "69eb686fd94a4a865bb5340a3d6ac0d7f1fec0d5"
FILES = {
    "conv_frontend.onnx": "3cb27a9fe94d95c938e476f2012b21aba2ec0bfceef33b0e58acd208946bafdd",
    "encoder.int8.onnx": "a5deedae034ece715de8ed204378d8c77f889af3a60c2566581135e84cced7cd",
    "decoder.int8.onnx": "c43c853fa6e97d08365cb8a5502b360b595cd43c00dc60e4d8ca7cc18cad460b",
    "tokenizer/merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    "tokenizer/vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
    "tokenizer/tokenizer_config.json": "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c",
}
RATE = 16000


def verify(download=False):
    for name, digest in FILES.items():
        ensure_file(store.MODEL / name, digest, f"{REPO}/resolve/{REVISION}/{name}", download)


def _hotwords(words):
    # Byte-level BPE never needs more tokens than UTF-8 bytes. Leave room in
    # the 512-token KV cache for ~156 audio tokens (12 s), template and output.
    selected = []
    remaining = 128
    for word in words or ():
        if "<|" in word:
            continue
        size = len(word.encode()) + 1
        if size <= remaining:
            selected.append(word)
            remaining -= size
    return ",".join(selected)


def _chunks(samples, seconds, *, max_seconds=12):
    # Normal speech has already been split on pauses in the audio capture
    # layer. Split uninterrupted speech near a quiet point to avoid truncation.
    limit = min(max_seconds, max(1, int(seconds))) * RATE
    frame = RATE // 10
    while len(samples) > limit:
        end = min(limit, len(samples) - RATE // 2)
        start = end - min(limit // 2, 3 * RATE)
        frames = samples[start:end].reshape(-1, frame)
        quiet = int(np.argmin(np.mean(frames * frames, axis=1)))
        cut = start + quiet * frame + frame // 2
        yield samples[:cut]
        samples = samples[cut:]
    if len(samples):
        yield samples


class Recognizer:
    def __init__(self, backend):
        self.backend = backend

    def generate(self, samples, *, hotwords=None, chunk_duration=60, max_tokens=256, verbose=False):
        hints = _hotwords(hotwords)
        parts = []
        for chunk in _chunks(samples, chunk_duration):
            stream = self.backend.create_stream()
            stream.set_option("hotwords", hints)
            stream.set_option("max_new_tokens", str(min(256, max_tokens)))
            stream.accept_waveform(RATE, chunk)
            self.backend.decode_stream(stream)
            # Some generations spell the language marker as multiple tokens,
            # bypassing sherpa's token-ID based prefix removal.
            parts.append(re.sub(r"^(?:language [^<>\n]{1,48})?<asr_text>", "", stream.result.text.strip()))
        return SimpleNamespace(text=join(parts))


def load():
    from sherpa_onnx import OfflineRecognizer
    verify()
    root = store.MODEL
    model = Recognizer(OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(root / "conv_frontend.onnx"),
        encoder=str(root / "encoder.int8.onnx"),
        decoder=str(root / "decoder.int8.onnx"),
        tokenizer=str(root / "tokenizer"),
        num_threads=min(6, os.cpu_count() or 1),
    ))
    model.generate(np.zeros(RATE, dtype=np.float32), max_tokens=8)
    return model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cuda", action="store_true", help="Test the optional NVIDIA backend without fallback")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--download", action="store_true")
    group.add_argument("--verify", action="store_true")
    group.add_argument("--test-wav", nargs="+", help="Transcribe mono 16 kHz PCM16 WAV files")
    args = parser.parse_args()
    if args.cuda and not args.test_wav:
        parser.error("--cuda requires --test-wav")
    if not args.test_wav:
        verify(download=args.download)
        print("Verified Qwen3-ASR-1.7B INT8.")
        return
    if args.cuda:
        import cuda_asr
        model = cuda_asr.load()
    else:
        model = load()
    print("NVIDIA CUDA" if args.cuda else "CPU")
    for path in args.test_wav:
        with wave.open(path, "rb") as f:
            if (f.getnchannels(), f.getframerate(), f.getsampwidth()) != (1, RATE, 2):
                parser.error("Expected mono PCM16, 16 kHz WAV")
            samples = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32)
        start = time.perf_counter()
        result = model.generate(samples / 32768, hotwords=["Alex", "API", "review"])
        if not result.text:
            raise SystemExit("Empty transcript")
        print(f"{1000 * (time.perf_counter() - start):.0f} ms  {result.text}")


if __name__ == "__main__":
    main()
