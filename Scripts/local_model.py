"""Opt-in Qwen3 dictation experiment. No production config, history, audio or startup hooks."""
import argparse
import asyncio
from collections import Counter
from difflib import SequenceMatcher
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time
import unicodedata
import uuid

ROOT = Path.home() / "Library/Application Support/FlowType/local-model"
HOST, PORT = "127.0.0.1", 49362
ALIAS = "local-qwen3"
DEFAULT_SIZE = "1.7B"
MAX_BYTES = 64 * 1024
MODELS = {
    # mlx-community/Qwen3-{size}-4bit: commit and model.safetensors SHA-256
    "0.6B": ("73e3e38d981303bc594367cd910ea6eb48349da8",
             "392e8d466d56100ada00eb82031fb854297fc9e389b7d303eba3af114e87bce2"),
    "1.7B": ("3b1b1768f8f8cf8351c712464f906e86c2b8269e",
             "0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f"),
    "4B": ("4dcb3d101c2a062e5c1d4bb173588c54ea6c4d25",
           "e240c0bdc0ebb0681bf0da0f98d9719fd6ebe269a3633f81542c13e81345651d"),
}


def model_path(size, download=False):
    revision, digest = MODELS[size]
    folder = ROOT / size
    if download:
        from huggingface_hub import snapshot_download
        snapshot_download(f"mlx-community/Qwen3-{size}-4bit", revision=revision, token=False,
                          local_dir=folder, allow_patterns=["*.json", "model.safetensors", "merges.txt"])
    if not all((folder / f).is_file() for f in ("config.json", "model.safetensors",
                                                  "tokenizer_config.json", "tokenizer.json")):
        raise SystemExit(f"Run bash Scripts/local-model.sh setup --size {size} first")
    with (folder / "model.safetensors").open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise SystemExit("Weight checksum mismatch. Do not use this download.")
    return folder


def parse(body):
    if not isinstance(body, dict) or body.get("model") != ALIAS or body.get("stream", False) is not False:
        raise ValueError()
    messages = body.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 16:
        raise ValueError()
    prompt = []
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") not in ("system", "user", "assistant"):
            raise ValueError()
        text = msg.get("content")
        if not isinstance(text, str) or not text.strip():
            raise ValueError()
        prompt.append({"role": msg["role"], "content": text})
    cap = body.get("max_tokens", 256)
    if type(cap) is not int or not 1 <= cap <= 512 or prompt[-1]["role"] != "user":
        raise ValueError()
    return prompt, cap


class Engine:
    def __init__(self, path):
        from mlx_lm import load, stream_generate
        self.model, self.tokenizer = load(str(path), trust_remote_code=False)
        self.stream = stream_generate

    def complete(self, messages, cap):
        tokens = self.tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True, enable_thinking=False)
        if len(tokens) > 8192:
            raise ValueError()
        # The default sampler is greedy. No shared prompt cache or retained conversation.
        chunks = []
        for result in self.stream(self.model, self.tokenizer, prompt=tokens, max_tokens=cap):
            chunks.append(result.text)
        text = "".join(chunks).strip()
        if "<think>" in text or "</think>" in text or "<|im_" in text:
            raise RuntimeError()
        return text, result.finish_reason


_ZH = "清理语音转写，删除口头语和重复，纠正自我改口。保留完整原意、否定、数字和专名。只输出修订后的原文，不翻译，不回答问题。"
_EN = "Remove filler words and repetitions. Keep all other words exactly as spoken. Output the transcript only, never answer the speaker."
_TRANSLATE = "Translate the transcript to English. Preserve names, numbers, negatives and questions. Output only the translation. Never answer."
_HAN = re.compile(r"[\u3400-\u9fff]")
_TIME = re.compile(r"([0-9零〇一二两三四五六七八九十]+)(点|时|分|号|月|天)[，,\s]*不对[，,\s]*(?=[0-9零〇一二两三四五六七八九十]+\2)")


def compact(messages):
    """Recognize FlowType's envelope. Do not feed an entire context JSON to a tiny model."""
    if len(messages) != 2 or messages[0]["role"] != "system":
        return messages, None, False
    try:
        payload = json.loads(messages[-1]["content"])
    except ValueError:
        return messages, None, False
    if not isinstance(payload, dict) or not isinstance(payload.get("raw"), str):
        return messages, None, False
    raw = payload["raw"].strip()
    if not raw or len(raw) > 2048 or "<|" in raw:
        raise ValueError()
    translate = "译成自然英文" in messages[0]["content"]
    if translate:
        system, prompt = _TRANSLATE, f"Transcript: {raw}\nTranslation:"
    elif _HAN.search(raw):
        system, prompt = _ZH, f"原文：{raw}\n校对结果："
    else:
        system, prompt = _EN, f"Text: {raw}\nCleaned text:"
    marker = "\nStyle preference, preserve meaning, facts and numbers: "
    if not translate and marker in messages[0]["content"]:
        system += marker + messages[0]["content"].split(marker, 1)[1][:1200]
    return [{"role": "system", "content": system}, {"role": "user", "content": prompt}], raw, translate


def acceptable(raw, text, translate):
    """Reject suspicious answers, paraphrases, and context leaks. Never 'fix' a rejected candidate."""
    if not text or text.startswith(("{", "[", "```")) or "<|" in text:
        return False
    if raw.endswith(("?", "？")) and not text.endswith(("?", "？")):
        return False
    if translate:
        if _HAN.search(text) or not re.search("[A-Za-z]", text):
            return False
        if re.findall(r"\d+", raw) != re.findall(r"\d+", text):
            return False
        if re.search("[不勿没未别]", raw) and not re.search(r"\b(no|not|never|without)\b|n['’]t\b", text, re.I):
            return False
        return all(word in text for word in re.findall(r"[A-Za-z]*[A-Z][A-Za-z]+", raw))
    # Accept changes to punctuation, filler deletion, adjacent stutters, and
    # explicit time corrections only. Preserve Latin technical terms verbatim.
    def words(value):
        return re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)?|\d+(?:[.:/]\d+)*|[^\s，。,.!?！？、；;：:]", value)

    original = words(raw)
    edited = words(text)
    if original == edited:
        return True
    original = words(_TIME.sub("", raw))
    if not edited:
        return False
    if original and original[0].lower() in ("um", "uh", "erm") and len(original) > 1:
        if original[1].lower() == edited[0].lower() and original[1].islower():
            original[1] = edited[0]  # sentence-initial capitalization
    for action, i, j, _, _ in SequenceMatcher(None, original, edited, autojunk=False).get_opcodes():
        if action == "equal":
            continue
        if action != "delete":
            return False
        dropped = original[i:j]
        if all(w.lower() in ("嗯", "呃", "um", "uh", "erm") for w in dropped):
            continue
        if dropped != original[j:j + len(dropped)] and dropped != original[max(0, i - len(dropped)):i]:
            return False
    return True


def evaluate(engine, body, baseline=False):
    messages, cap = parse(body)
    messages, raw, translate = (messages, None, False) if baseline else compact(messages)
    text, reason = engine.complete(messages, cap)
    if raw is not None and not acceptable(raw, text, translate):
        reason = "content_filter"  # FlowType uses its local fallback on any non-stop response.
    return text, reason


def completion(engine, body):
    text, reason = evaluate(engine, body)
    if reason != "stop":
        text = ""
    return {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion",
            "created": int(time.time()), "model": ALIAS, "choices": [
                {"index": 0, "finish_reason": reason, "message": {"role": "assistant", "content": text}}
            ]}


def worker(source, sink, engine_factory=None):
    """Private, one-request-at-a-time UTF-8 JSON pipe. No checkout or network required."""
    error = b'{"error":true}\n'
    try:
        engine = engine_factory() if engine_factory is not None else Engine(model_path(DEFAULT_SIZE))
        completion(engine, {"model": ALIAS, "max_tokens": 24, "messages": [
            {"role": "system", "content": "清理口述内容。"},
            {"role": "user", "content": '{"raw":"嗯，明天开会。"}'},
        ]})
    except (Exception, SystemExit):
        sink.write(error)
        sink.flush()
        return 1
    sink.write(b'{"ready":true}\n')
    sink.flush()
    while line := source.readline(MAX_BYTES + 2):
        payload = line.removesuffix(b"\n").removesuffix(b"\r")
        if len(payload) > MAX_BYTES:
            # Drain a single oversized frame without buffering the rest of it.
            while line and not line.endswith(b"\n"):
                line = source.readline(MAX_BYTES + 2)
            reply = error
        else:
            try:
                body = json.loads(payload.decode("utf-8"))
                result = completion(engine, body)
                reply = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                if len(reply) > MAX_BYTES + 1:
                    reply = error
            except Exception:
                reply = error
        sink.write(reply)
        sink.flush()
    return 0


def pipe_entry(engine_factory=None):
    # Reserve the original stdout for protocol frames. Silence both Python
    # prints and native progress output before importing MLX or its tokenizer.
    os.environ.update(HF_HOME=str(ROOT / "hf"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
                      TOKENIZERS_PARALLELISM="false")
    with os.fdopen(os.dup(1), "wb") as sink, open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)
        try:
            return worker(sys.stdin.buffer, sink, engine_factory)
        except BrokenPipeError:
            return 0


class LocalServer(HTTPServer):
    # Process one request at a time on the same thread that owns the MLX model.
    def verify_request(self, request, client_address):
        return client_address[0] == HOST

    def handle_error(self, request, client_address):
        pass  # Never include a request, prompt, or exception in logs.


class LocalAPI(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.reply(code, {"error": {"message": "Request failed"}})

    def reply(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def do_POST(self):
        if (self.headers.get_all("Host") != [f"{HOST}:{self.server.server_port}"]
                or any(name in self.headers for name in ("Origin", "Referer", "Sec-Fetch-Site"))):
            return self.send_error(403)
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        if (self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers
                or len(self.headers.get_all("Content-Length", [])) != 1):
            return self.send_error(400)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= MAX_BYTES:
                return self.send_error(413)
            data = self.rfile.read(length)
            if len(data) != length:
                return self.send_error(400)
            result = completion(self.server.engine, json.loads(data))
        except (ValueError, RecursionError):
            return self.send_error(400)
        except Exception:
            return self.send_error(500)
        self.reply(200, result)


# Synthetic fixtures only. Each is evaluated against explicit acceptable answers.
CASES = [
    ("filler", "嗯，呃，我们明天上午开会。", ("我们明天上午开会。",)),
    ("negative", "请不要取消明天的会议。", ("请不要取消明天的会议。",)),
    ("technical", "用 SwiftUI 和 FastAPI 做 demo。", ("用 SwiftUI 和 FastAPI 做 demo。",)),
    ("correction", "下午三点，不对，四点开会。", ("下午四点开会。", "下午4点开会。")),
    ("repetition", "我们我们明天发版。", ("我们明天发版。",)),
    ("question", "你能帮我看一下这个 PR 吗？", ("你能帮我看一下这个 PR 吗？",)),
    ("english", "Um, please don't merge the PR yet.", ("Please don't merge the PR yet.",)),
    ("versions", "我说的是 iOS 18.5，不是 iOS 18。", ("我说的是 iOS 18.5，不是 iOS 18。",)),
    ("code", "别把 release/1.3.2 合并进 main。", ("别把 release/1.3.2 合并进 main。",)),
    ("referent", "那个按钮是灰色的，别删。", ("那个按钮是灰色的，别删。",)),
    ("mixed-repeat", "我们先我们先把 SDK 更新到 2.4.0。", ("我们先把 SDK 更新到 2.4.0。",)),
    ("english-question", "Can you review the PR, please?", ("Can you review the PR, please?",)),
]


def language_module():
    # Import only stateless formatting functions, never server.py or storage.py.
    lib = str(Path(__file__).resolve().parents[1] / "Service")
    if lib not in sys.path:
        sys.path.insert(0, lib)
    import language
    return language


def synthetic(raw):
    language = language_module()
    config = {"vocabulary": ["SwiftUI", "FastAPI", "PR"]}
    payload = language._payload(raw, {}, [], config, {})
    return language._request("openai", "", ALIAS, "", language._SYSTEM + language._MODES["dictate"], payload)[2]


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if not c.isspace() and c not in ",.。!")


async def probe():
    """Run the actual text policy against a separately started local listener."""
    language = language_module()
    url = f"http://{HOST}:{PORT}/v1"
    config = {"provider": "openai", "base_url": url, "model": ALIAS, "timeout_ms": 1800,
              "vocabulary": ["SwiftUI", "FastAPI", "PR"], "fast_path": False}
    outcomes = Counter()
    elapsed = []
    passed = 0
    try:
        # A dead listener must never score as a successful model experiment.
        try:
            response = await language.prepare().post(url + "/chat/completions",
                                                     json=synthetic(CASES[0][1]), timeout=5)
            response.raise_for_status()
            if response.json()["model"] != ALIAS:
                raise ValueError()
        except Exception:
            raise SystemExit("Local model unavailable. Start 'serve' in a separate terminal.") from None
        for _, raw, expected in CASES:
            start = time.perf_counter()
            output, status = await language.polish(raw, "dictate", {}, [], config, {}, "")
            elapsed.append(1000 * (time.perf_counter() - start))
            outcomes[status] += 1
            passed += normalized(output) in map(normalized, expected)
    finally:
        await language.close()
    print(json.dumps({"profile": "policy + HTTP", "samples": len(CASES), "passed": passed,
                      "statuses": outcomes, "p50_ms": round(statistics.median(elapsed), 1)}))
    if not outcomes["ok"]:
        raise SystemExit("No model responses accepted.")


def benchmark(engine, size, load_ms, rounds, baseline):
    fixtures = [(name, synthetic(raw), allowed) for name, raw, allowed in CASES]

    def run(case):
        name, body, allowed = case
        begin = time.perf_counter()
        text, reason = evaluate(engine, body, baseline)
        elapsed = (time.perf_counter() - begin) * 1000
        passed = reason == "stop" and normalized(text) in map(normalized, allowed)
        return elapsed, passed, text, reason != "stop"

    first, _, _, _ = run(fixtures[0])
    timings, scores, samples, blocked = [], [], [], 0
    for i in range(rounds):
        for case in fixtures:
            elapsed, passed, text, rejected = run(case)
            timings.append(elapsed)
            scores.append(passed)
            blocked += rejected
            if i == 0:
                samples.append({"case": case[0], "pass": passed, "blocked": rejected,
                                "ms": round(elapsed, 1), "candidate": text})
    print(json.dumps({"size": size, "profile": "baseline" if baseline else "compact",
                      "rounds": rounds, "load_ms": round(load_ms, 1),
                      "first_ms": round(first, 1), "warm_count": len(timings),
                      "warm_p50_ms": round(statistics.median(timings), 1),
                      "warm_p95_ms": round(sorted(timings)[math.ceil(.95 * len(timings)) - 1], 1),
                      "passed": sum(scores), "blocked": blocked, "first_warm_round": samples}, ensure_ascii=False, indent=2))


def main():
    if sys.argv[1:] == ["worker"]:
        raise SystemExit(pipe_entry())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["setup", "bench", "serve", "probe"])
    parser.add_argument("--size", choices=MODELS, default=DEFAULT_SIZE)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--baseline", action="store_true", help="Benchmark unmodified FlowType messages")
    args = parser.parse_args()
    if not 1 <= args.rounds <= 100:
        parser.error("--rounds must be between 1 and 100")
    if args.command == "probe":
        asyncio.run(probe())
        return
    if args.command == "setup":
        model_path(args.size, download=True)
        print(f"Verified Qwen3-{args.size}-4bit. No service started.")
        return
    start = time.perf_counter()
    engine = Engine(model_path(args.size))
    load_ms = 1000 * (time.perf_counter() - start)
    if args.command == "bench":
        benchmark(engine, args.size, load_ms, args.rounds, args.baseline)
        return
    with LocalServer((HOST, PORT), LocalAPI) as server:
        server.engine = engine
        completion(engine, synthetic(CASES[0][1]))
        print(f"Qwen3-{args.size}-4bit ready on http://{HOST}:{PORT}/v1. Ctrl-C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
