"""Optional Qwen3 CPU engine for FlowType's private rewriting worker."""
import os
from pathlib import Path
import sys

# The worker is launched with -I. Import app code only from its installation.
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "Scripts")]
# The isolated worker has no user profile. Keep Path.home() inside its own folder.
if __name__ == "__main__":
    os.environ.setdefault("USERPROFILE", str(Path.cwd()))
import local_model
from model_files import ensure_file


MODEL = Path("qwen3.gguf")
URL = ("https://huggingface.co/Qwen/Qwen3-1.7B-GGUF/resolve/"
       "90862c4b9d2787eaed51d12237eafdfe7c5f6077/Qwen3-1.7B-Q8_0.gguf")
DIGEST = "061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a"


class Engine:
    def __init__(self):
        from llama_cpp import Llama
        ensure_file(MODEL, DIGEST, URL)
        self.model = Llama(model_path=str(MODEL), n_ctx=8704, verbose=False,
                           n_threads=min(6, os.cpu_count() or 1))

    def complete(self, messages, cap):
        # Qwen3's chat template with enable_thinking=False.
        if any("<|" in msg["content"] for msg in messages):
            raise ValueError()
        prompt = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
        prompt += "<|im_start|>assistant\n<think>\n\n</think>\n\n"
        tokens = self.model.tokenize(prompt.encode(), add_bos=False, special=True)
        if len(tokens) > 8192:
            raise ValueError()
        self.model.reset()
        result = self.model.create_completion(prompt=tokens, max_tokens=cap,
                                              temperature=0, stop=["<|im_end|>"])
        choice = result["choices"][0]
        text = choice["text"].strip()
        if "<think>" in text or "</think>" in text or "<|im_" in text:
            raise RuntimeError()
        return text, choice["finish_reason"]


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        raise SystemExit(local_model.pipe_entry(Engine))
    if sys.argv[1:] != ["--download"]:
        raise SystemExit("Expected --download or worker")
    ensure_file(MODEL, DIGEST, URL, download=True)
    print("Verified Qwen3-1.7B Q8_0.")
