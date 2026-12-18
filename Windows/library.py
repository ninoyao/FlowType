"""Hub queries and vocabulary rules shared by the Windows views."""
import math
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from statistics import median
from urllib.parse import urlsplit

import regex

import storage as store


_CHARACTERS = regex.compile(r"\X")
_VISIBLE = "trim(output, char(9,10,13,32,12288))<>''"
_EDITED = "final<>output AND trim(final, char(9,10,13,32,12288))<>''"


def _length(text):
    return len(text) if text.isascii() else len(_CHARACTERS.findall(text))


def records(query="", kind="all", limit=50, offset=0):
    condition = {"dictate": "mode='dictate'", "translate": "mode='translate'",
                 "edited": _EDITED}.get(kind, "1")
    # Use the service's short-lived read/write connection for WAL sidecars.
    # store.setup() has already migrated the schema before the tray starts.
    with store.db() as db:
        return db.execute(f"""
            SELECT id, created, raw, output, CASE WHEN {_EDITED} THEN final END AS final,
                   mode, status, asr_ms, polish_ms,
                   CASE WHEN ax_confirmed=1 AND total_ms>=0 THEN total_ms END AS total_ms
            FROM history WHERE {_VISIBLE} AND {condition}
            AND (?1='' OR instr(lower(output),lower(?1)) OR instr(lower(raw),lower(?1))
                       OR instr(lower(final),lower(?1)))
            ORDER BY created DESC, id DESC LIMIT ?2 OFFSET ?3
            """, (query.strip(), limit, offset)).fetchall()


@dataclass
class Summary:
    daily: Counter = field(default_factory=Counter)
    characters: int = 0
    audio_ms: int = 0
    rate: int | None = None
    median_ms: int | None = None
    streak: int = 0
    longest: int = 0


def summary(now=None):
    now = time.time() if now is None else now
    result = Summary()
    timings = []
    spoken = 0
    with store.db() as db:
        rows = db.execute(f"""
            SELECT created, CASE WHEN {_EDITED} THEN final ELSE output END,
                   CASE WHEN ax_confirmed=1 AND total_ms>=0 THEN total_ms END, audio_ms, raw
            FROM history WHERE {_VISIBLE} AND created<=?
            ORDER BY created DESC, id DESC""", (now,))
        for created, text, delay, duration, raw in rows:
            result.daily[date.fromtimestamp(created)] += 1
            result.characters += _length(text)
            if delay is not None and len(timings) < 100:
                timings.append(delay)
            if duration and duration > 0:
                result.audio_ms += duration
                spoken += _length(raw)
    if timings:
        result.median_ms = math.ceil(median(timings))
    if result.audio_ms:
        result.rate = int(spoken * 60_000 / result.audio_ms + 0.5)
    previous = None
    for day in sorted(result.daily):
        consecutive = previous and (day - previous).days == 1
        result.streak = result.streak + 1 if consecutive else 1
        result.longest = max(result.longest, result.streak)
        previous = day
    if previous and (date.fromtimestamp(now) - previous).days > 1:
        result.streak = 0
    return result


def parse_terms(text, zh=False):
    """Allow mixed delimiters, whitespace around quotes and quoted newlines."""
    terms, chars = [], []
    line, header = 1, None
    state = "plain"

    def invalid(en, cn):
        raise ValueError(f"第 {line} 行{cn}。" if zh else f"Line {line} {en}.")

    def finish():
        term = "".join(chars).strip()
        chars.clear()
        if not term:
            return
        if _length(term) > 48:
            invalid("has an entry longer than 48 characters", "的词条超过 48 个字符")
        if any(marker in term for marker in ("<|", "|>", "\0")):
            invalid("has an unsupported marker", "的词条含有不支持的特殊标记")
        terms.append(term)

    for char in text.lstrip("\ufeff").replace("\r\n", "\n"):
        if state == "quoted":
            if char == '"':
                state = "closed"
            else:
                chars.append(char)
        elif char in ",，\t\r\n":
            finish()
            state = "plain"
            if char in "\r\n" and header is None and terms:
                header = len(terms)
        elif state == "closed" and char == '"':
            chars.append(char)
            state = "quoted"
        elif state in ("closed", "trailing"):
            if not char.isspace():
                invalid("needs a separator after the closing quote", "的引号后缺少分隔符")
            state = "trailing"
        elif char == '"':
            if "".join(chars).strip():
                invalid("has a quote inside an entry", "的引号应放在词条开头")
            chars.clear()
            state = "quoted"
        else:
            chars.append(char)
        if char in "\r\n":
            line += 1
    if state == "quoted":
        invalid("is missing a closing quote", "的引号未闭合")
    finish()
    headers = {"词汇", "词条", "术语", "词语", "word", "words", "term", "terms", "vocabulary"}
    if header == 1 and len(terms) > 1 and terms[0].lower() in headers:
        terms.pop(0)
    return terms


def merge_terms(existing, new):
    """Latest spelling wins. ASR consumes the dictionary newest-first."""
    entries = {}
    for term in existing + new:
        key = term.lower()
        entries.pop(key, None)
        entries[key] = term
    return list(entries.values())


def valid_endpoint(endpoint):
    try:
        url = urlsplit(endpoint)
        local = url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")
        return bool((url.scheme == "https" or local) and url.hostname and
                    url.username is None and url.password is None and
                    url.port != 0 and not any(c in endpoint for c in "?#\\") and
                    not any(c.isspace() for c in endpoint))
    except ValueError:
        return False
