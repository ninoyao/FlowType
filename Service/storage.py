"""Private, per-user storage. Audio and screen/AX context never enter history."""
import json
import os
import secrets
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

_default = Path(os.environ["LOCALAPPDATA"]) / "FlowType" if os.name == "nt" else Path.home() / ".config/flowtype"
ROOT = Path(os.environ.get("FLOWTYPE_HOME", _default))
SUPPORT = ROOT if os.name == "nt" else Path.home() / "Library/Application Support/FlowType"
MODEL = SUPPORT / "model"
DEFAULTS = {
    "polish_level": "natural", "fast_path": True, "app_style": True, "learn_fillers": True,
    "trigger": "tap", "trigger_key": "fn", "tail_seconds": 0.3, "silence_ms": 50, "ocr_lines": 6,
    "mute": False, "sound": True, "sound_volume": 0.55, "provider": "openai", "model": "deepseek-flash",
    "base_url": "https://api.deepseek.com/v1", "timeout_ms": 1800, "vocabulary": [],
}
if os.name == "nt":
    DEFAULTS.update(trigger_key="rctrl", chat_ocr=False)


def read(name, fallback=None):
    try:
        data = json.loads((ROOT / name).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (ValueError, OSError):
        pass
    return fallback if fallback is not None else {}


def write(name, data):
    f = tempfile.NamedTemporaryFile(mode="w", dir=ROOT, delete=False, encoding="utf-8")
    try:
        with f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        # Windows readers can briefly deny delete sharing. Keep the old file
        # intact until the atomic rename succeeds, including for keys.json.
        for attempt in range(5):
            try:
                os.replace(f.name, ROOT / name)
                return
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or attempt == 4:
                    raise
                time.sleep(.01 * 2 ** attempt)
    finally:
        Path(f.name).unlink(missing_ok=True)


def settings():
    return DEFAULTS | read("config.json")


def local_model(config):
    return (config["provider"] == "openai" and
            config.get("model", "").strip() == "local-qwen3" and
            config["base_url"].strip().rstrip("/") == "http://127.0.0.1:49362/v1")


def key_for(config):
    if config["provider"] == "off" or local_model(config):
        return ""
    # A change of endpoint must never forward a key saved for another host.
    return read("keys.json").get(config["base_url"].strip().rstrip("/"), "")


@contextmanager
def db():
    con = sqlite3.connect(ROOT / "history.sqlite3", timeout=2)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def setup():
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        ROOT.chmod(0o700)
    if not (ROOT / "config.json").exists():
        write("config.json", DEFAULTS)
    if not (ROOT / ".token").exists():
        (ROOT / ".token").write_text(secrets.token_hex(32))
    with db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS history (
            id TEXT PRIMARY KEY, created REAL NOT NULL, raw TEXT NOT NULL, output TEXT NOT NULL,
            final TEXT, mode TEXT NOT NULL, status TEXT NOT NULL, asr_ms INTEGER NOT NULL,
            polish_ms INTEGER NOT NULL, total_ms INTEGER NOT NULL, edited REAL,
            backend_ms INTEGER, ax_confirmed INTEGER NOT NULL DEFAULT 0, audio_ms INTEGER
        );
        CREATE INDEX IF NOT EXISTS by_time ON history(created DESC);
        """)
        # Service and review LaunchAgents may start together. Serialize the
        # schema check and migration so neither sees a partially upgraded table.
        con.execute("BEGIN IMMEDIATE")
        columns = {r["name"] for r in con.execute("PRAGMA table_info(history)")}
        if "backend_ms" not in columns:
            con.execute("ALTER TABLE history ADD COLUMN backend_ms INTEGER")
            con.execute("UPDATE history SET backend_ms=total_ms")
        if "ax_confirmed" not in columns:
            con.execute("ALTER TABLE history ADD COLUMN ax_confirmed INTEGER NOT NULL DEFAULT 0")
        if "audio_ms" not in columns:
            # Recognition and delivery latencies cannot recover recording duration.
            con.execute("ALTER TABLE history ADD COLUMN audio_ms INTEGER")


def recent():
    with db() as con:
        return [r[0] for r in con.execute("""
            SELECT coalesce(final,output) FROM history WHERE created>=? AND status NOT IN ('raw','snippet') AND output<>''
            ORDER BY created DESC LIMIT 3""", (time.time() - 600,))]


def review_week():
    import language
    with db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM history WHERE status<>'snippet' AND created>=? ORDER BY created", (time.time() - 7 * 86400,))]
    # Do not mix clipboard-only results, old estimates or failed AX checks
    # into the measured stop-to-visible-text distribution.
    for row in rows:
        if not row["ax_confirmed"]:
            row["total_ms"] = None
    memory = language.review(rows, learn_fillers=settings().get("learn_fillers", True))
    memory["ax_confirmed_samples"] = sum(row["ax_confirmed"] for row in rows)
    backend = sorted(row["backend_ms"] for row in rows if row["backend_ms"] is not None)
    if backend:
        memory["latency"]["backend_ms"] = {
            f"p{p}": backend[(p * len(backend) - 1) // 100] for p in (50, 95)
        }
    memory["updated"] = int(time.time())
    write("memory.json", memory)


if __name__ == "__main__":
    import sys
    setup()
    if "--review" in sys.argv:
        review_week()
