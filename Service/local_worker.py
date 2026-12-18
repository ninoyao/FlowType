"""Optional, isolated text worker. One pipe, one request in flight, no port."""
import asyncio
import json
import os
from pathlib import Path
import time


class TextWorker:
    def __init__(self, support: Path):
        self.root = support / "local-model"
        self.python = self.root / "venv/bin/python"
        self.script = support / "service/local_model.py"
        self.cwd = None
        self.process = None
        self.startup = None
        self.gate = asyncio.Lock()
        self.retry_after = 0

    @property
    def ready(self):
        return bool(self.process and self.process.returncode is None and
                    self.startup and self.startup.done() and not self.startup.cancelled()
                    and self.startup.result())

    def warm(self):
        if self.ready or (self.startup and not self.startup.done()):
            return
        if not self.python.is_file() or not self.script.is_file() or time.monotonic() < self.retry_after:
            return
        self.startup = asyncio.create_task(self._start())

    async def _start(self):
        try:
            # Avoid inheriting tokens, proxy settings or Python import overrides.
            env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
            if os.name == "nt":
                env.update({k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP") if k in os.environ})
            env.update(HF_HOME=str(self.root / "hf"), HF_HUB_OFFLINE="1",
                       TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                       TOKENIZERS_PARALLELISM="false")
            async with asyncio.timeout(45):
                self.process = await asyncio.create_subprocess_exec(
                    self.python, "-I", "-B", "-u", "-X", "utf8", self.script, "worker",
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, env=env, cwd=self.cwd,
                    creationflags=0x08000000 if os.name == "nt" else 0)
                if json.loads(await self.process.stdout.readline()) == {"ready": True}:
                    return True
        except (OSError, ValueError, TimeoutError):
            pass
        await self._terminate()
        self.retry_after = time.monotonic() + 60
        return False

    async def _terminate(self):
        process, self.process = self.process, None
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()

    async def stop(self):
        async with self.gate:
            if self.startup and not self.startup.done():
                self.startup.cancel()
                await asyncio.gather(self.startup, return_exceptions=True)
            self.startup = None
            self.retry_after = 0
            await self._terminate()

    async def generate(self, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n"
        if len(data) > 65536:
            raise ValueError("Text too long")
        async with self.gate:
            self.warm()
            if not self.ready:
                # The first dictation never waits for a cold model download or load.
                raise RuntimeError("Model not ready")
            proc = self.process
            try:
                proc.stdin.write(data)
                await proc.stdin.drain()
                reply = json.loads(await proc.stdout.readline())
                if not isinstance(reply, dict):
                    raise ValueError()
                return reply
            except (OSError, ValueError, asyncio.CancelledError):
                # Never consume a late response as the next user's text.
                await self._terminate()
                raise
