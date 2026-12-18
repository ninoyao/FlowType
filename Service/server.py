"""FlowType loopback API. One dedicated worker owns Metal and the resident model."""
import asyncio
import io
import os
import secrets
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID
from weakref import WeakValueDictionary

import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

import language
import storage as store
from local_worker import TextWorker

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
rewriter = TextWorker(store.SUPPORT)
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx")
model = None
secret = ""
locks: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()


def initialize():
    global model
    from mlx_audio.stt.utils import load_model
    resident = load_model(str(store.MODEL))
    resident.generate(np.zeros(16000, dtype=np.float32), max_tokens=8, verbose=False)
    model = resident


@asynccontextmanager
async def lifespan(app):
    global secret
    store.setup()
    secret = "Bearer " + (store.ROOT / ".token").read_text().strip()
    if len(secret) < 40:
        raise RuntimeError("Missing local bearer token")
    language.prepare()
    await asyncio.get_running_loop().run_in_executor(worker, initialize)
    if store.local_model(store.settings()):
        rewriter.warm()
    try:
        yield
    finally:
        await rewriter.stop()
        await language.close()
        worker.shutdown(wait=True)


async def authenticate(request: Request):
    auth = request.headers.get("authorization", "")
    if not secret or not secrets.compare_digest(auth.encode(), secret.encode()) or "origin" in request.headers:
        raise HTTPException(401)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
              dependencies=[Depends(authenticate)])


@app.get("/health")
async def health():
    from urllib.parse import urlsplit
    cfg = store.settings()
    if store.local_model(cfg):
        rewriter.warm()
    elif rewriter.startup is not None:
        await rewriter.stop()
    local = cfg["provider"] == "openai" and urlsplit(cfg["base_url"]).hostname in ("localhost", "127.0.0.1")
    return {"ready": model is not None, "model": "Qwen3-ASR-1.7B-8bit",
            "local_text_ready": rewriter.ready,
            "cloud": bool(store.key_for(cfg)) or local}


def decode(wav: bytes):
    try:
        with wave.open(io.BytesIO(wav), "rb") as f:
            if (f.getnchannels(), f.getframerate(), f.getsampwidth()) != (1, 16000, 2):
                raise ValueError()
            samples = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32)
    except (wave.Error, EOFError, ValueError):
        raise HTTPException(422, "Expected mono PCM16, 16kHz WAV") from None
    if not samples.size or np.max(np.abs(samples)) < 12:
        return ""
    samples *= 1 / 32768
    config, memory = store.settings(), store.read("memory.json")
    words = [w.strip()[:48] for w in list(reversed(config["vocabulary"])) + memory.get("hotwords", [])
             if isinstance(w, str) and w.strip() and "<|" not in w]
    hints = list(dict.fromkeys(words))[:48]
    result = model.generate(samples, hotwords=hints or None, verbose=False, chunk_duration=60,
                            max_tokens=min(1536, max(64, int(len(samples) / 16000 * 18 + 48))))
    return result.text.strip()


@app.post("/asr")
async def asr(request: Request):
    start = time.monotonic()
    wav = await request.body()
    if len(wav) > 128 * 1024 * 1024:
        raise HTTPException(413)
    text = await asyncio.get_running_loop().run_in_executor(worker, decode, wav)
    return {"text": text, "ms": round(1000 * (time.monotonic() - start))}


class Utterance(BaseModel):
    schema_version: Literal[1] = Field(default=1, alias="schema")
    id: UUID
    mode: Literal["translate", "dictate"]
    raw: str = Field(min_length=1, max_length=100000)
    context: dict[str, str] = Field(default_factory=dict)
    asr_ms: int = Field(ge=0)
    elapsed_ms: int = Field(ge=0)
    audio_ms: int | None = Field(default=None, strict=True, ge=0, le=2**63 - 1)
    benchmark: bool = False


@app.post("/finish")
async def finish(u: Utterance):
    async with locks.setdefault(u.id, asyncio.Lock()):
        return await _finish(u)


async def _finish(u: Utterance):
    start = time.monotonic()
    uid = str(u.id)
    with store.db() as con:
        known = con.execute("SELECT output,status,polish_ms FROM history WHERE id=?", (uid,)).fetchone()
        if known and not u.benchmark:
            return dict(known)
    try:
        config = store.settings()
        config["writing"] = {} if u.benchmark else store.read("writing.json")
        if u.benchmark:
            # Use the same offline polish path even when a live key is saved.
            config["provider"] = "off"
        text, status = await language.polish(u.raw, u.mode, u.context, store.recent(), config,
                                             store.read("memory.json"), store.key_for(config),
                                             local_infer=rewriter.generate)
        if not text.strip() and status != "duplicate":
            text, status = u.raw, "error"
    except Exception:
        # No request or cloud payload logging, even for malformed provider responses.
        text, status = u.raw, "error"
    took = round(1000 * (time.monotonic() - start))
    if u.benchmark:
        return {"output": u.raw, "status": "offline", "polish_ms": took}
    backend_ms = u.elapsed_ms + took
    with store.db() as con:
        con.execute("""INSERT OR IGNORE INTO history
            (id,created,raw,output,mode,status,asr_ms,polish_ms,total_ms,backend_ms,audio_ms)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (uid, time.time(), u.raw, text, u.mode, status, u.asr_ms, took,
             backend_ms, backend_ms, u.audio_ms or None))
    return {"output": text, "status": status, "polish_ms": took}


class Command(BaseModel):
    selection: str = Field(min_length=1, max_length=4000)
    instruction: str = Field(min_length=1, max_length=600)


@app.post("/command")
async def command(item: Command):
    # No history, surrounding text, OCR or automatic retry for selection edits.
    cfg = store.settings()
    text, status = await language.polish(item.instruction, "edit", {"selection": item.selection},
                                        [], cfg, {}, store.key_for(cfg), local_infer=rewriter.generate)
    return {"output": text, "status": status}


class Delivery(BaseModel):
    id: UUID
    total_ms: int = Field(strict=True, ge=0, le=2**63 - 1)


@app.post("/delivered")
async def delivered(item: Delivery):
    # Keep the first successful AX observation. A retry or subsequent re-paste
    # must never inflate the original end-to-end latency.
    params = (str(item.id), time.time() - 600)
    with store.db() as con:
        updated = con.execute("""UPDATE history SET total_ms=?, ax_confirmed=1
            WHERE id=? AND created>=? AND output<>'' AND ax_confirmed=0""",
            (item.total_ms, *params)).rowcount
        if updated:
            return {"ok": True}
        known = con.execute("""SELECT 1 FROM history
            WHERE id=? AND created>=? AND ax_confirmed=1""", params).fetchone()
        return {"ok": known is not None}


class Edit(BaseModel):
    id: UUID
    final: str = Field(min_length=1, max_length=100000)


@app.post("/edit")
async def edit(item: Edit):
    if not item.final.strip():
        raise HTTPException(422)
    with store.db() as con:
        found = con.execute("""UPDATE history SET final=?,edited=? WHERE id=? AND created>=?""",
                            (item.final, time.time(), str(item.id), time.time() - 600)).rowcount
        row = con.execute("SELECT output FROM history WHERE id=? AND mode='dictate' AND status NOT IN ('snippet','raw') AND ax_confirmed=1",
                          (str(item.id),)).fetchone() if found else None
    changes = language._changes(row[0], item.final) if row else set()
    return {"ok": bool(found), "suggestion": list(next(iter(changes))) if len(changes) == 1 else []}


@app.get("/history")
async def history():
    with store.db() as con:
        return {"items": [dict(row) for row in con.execute("""
            SELECT id,output,status,total_ms,backend_ms,ax_confirmed,audio_ms FROM history WHERE output<>''
            ORDER BY created DESC LIMIT 5""")]}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=49361, workers=1, access_log=False,
                proxy_headers=False, log_level="warning")
