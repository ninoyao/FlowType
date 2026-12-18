"""Replay text cleanup offline. Print only aggregate, fixed-schema metrics."""

import argparse
import json
import math
import os
import sqlite3
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "Tests" / "fixtures" / "polish.json"
GROUPS = ("simple", "preserve", "mixed", "filler", "repeat", "self_correction")
sys.path.insert(0, str(ROOT / "Service"))


def history_rows(path):
    """No UUIDs, timestamps, keys, settings or audio enter the replay."""
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.row_factory = sqlite3.Row
        columns = {row["name"] for row in db.execute("PRAGMA table_info(history)")}
        confirmed = "ax_confirmed" if "ax_confirmed" in columns else "0 AS ax_confirmed"
        for row in db.execute(f"""SELECT raw,output,final,mode,status,asr_ms,polish_ms,total_ms,
                                 {confirmed} FROM history"""):
            yield dict(row)


def distance(a, b):
    """Unit-cost Levenshtein distance via bit-parallel row updates."""
    if a == b:
        return 0
    if len(a) > len(b):
        a, b = b, a
    if not a:
        return len(b)
    positions = {}
    for i, char in enumerate(a):
        positions[char] = positions.get(char, 0) | (1 << i)
    last = 1 << (len(a) - 1)
    positive, negative, edits = ~0, 0, len(a)
    for char in b:
        match = positions.get(char, 0)
        vertical = match | negative
        horizontal = (((positive & match) + positive) ^ positive) | match
        plus = negative | ~(horizontal | positive)
        minus = positive & horizontal
        edits += bool(plus & last) - bool(minus & last)
        plus = (plus << 1) | 1
        positive = (minus << 1) | ~(vertical | plus)
        negative = plus & vertical
    return edits


def content(text):
    return Counter(c for c in text.casefold() if c.isalnum())


def rate(numerator, denominator):
    return round(numerator / denominator, 5) if denominator else None


def timings(values):
    if not values:
        return {"n": 0, "p50": None, "p95": None}
    ordered = sorted(values)
    return {"n": len(ordered), **{
        f"p{p}": round(ordered[math.ceil(p * len(ordered) / 100) - 1], 4) for p in (50, 95)
    }}


def score(table, raw, target, candidates):
    baseline = distance(raw, target)
    table["rows"] += 1
    table["chars"] += len(target)
    table["raw_errors"] += baseline
    table["raw_wrong"] += raw != target
    needed = content(raw) & content(target)
    for name, candidate in candidates.items():
        delta = distance(candidate, target)
        missing = sum((needed - content(candidate)).values())
        table[name + "_errors"] += delta
        table[name + "_fixed"] += raw != target and candidate == target
        table[name + "_damaged"] += raw == target and candidate != target
        table[name + "_improved"] += delta < baseline
        table[name + "_worsened"] += delta > baseline
        table[name + "_lost"] += missing
        table[name + "_overdeleted"] += missing > 0


def quality(table, variants):
    n, chars, wrong = table["rows"], table["chars"], table["raw_wrong"]
    result = {"n": n, "reference_chars": chars, "raw_inexact": wrong}
    for name in ("raw", *variants):
        errors = table[name + "_errors"]
        metrics = {"edit_distance": errors, "average_edits": rate(errors, n), "cer": rate(errors, chars)}
        if name == "raw":
            metrics["exact_rate"] = rate(n - wrong, n)
        else:
            fixed, damaged = table[name + "_fixed"], table[name + "_damaged"]
            metrics.update(
                exact_rate=rate(n - wrong + fixed - damaged, n),
                correction_rate=rate(fixed, wrong),
                regression_rate=rate(damaged, n - wrong),
                improved=table[name + "_improved"], worsened=table[name + "_worsened"],
                lost_content_chars=table[name + "_lost"],
                overdeletion_proxy=rate(table[name + "_overdeleted"], n),
            )
        result[name] = metrics
    return result


def normalized(value):
    return unicodedata.normalize("NFC", value or "")


def evaluate(rows, policy, *, history=False, level="natural"):
    config = {"polish_level": level, "fast_path": True, "learn_fillers": True, "vocabulary": []}
    # Current learned terms could encode the answers to historical corrections.
    memory = {}
    counts = Counter()
    latency = defaultdict(list)
    overall, polished = Counter(), Counter()
    groups = defaultdict(Counter)
    for row in rows:
        counts["rows"] += 1
        mode = row.get("mode", "dictate")
        if mode == "translate":
            counts["translations_skipped"] += 1
            continue
        raw = normalized(row.get("raw"))
        output = normalized(row.get("output"))
        if mode != "dictate" or not raw.strip() or (history and not output.strip()):
            counts["unusable"] += 1
            continue
        counts["dictations"] += 1
        start = time.perf_counter_ns()
        local = policy.local_clean(raw, config, memory)
        simple = policy.simple(local, config, memory)
        latency["replay_local"].append((time.perf_counter_ns() - start) / 1e6)
        local = normalized(local)
        counts["local_changed"] += raw != local
        counts["edits_from_raw"] += distance(raw, local)
        counts["simple"] += simple
        if local != raw:
            counts["shortened"] += 2 * sum(map(str.isalnum, local)) < sum(map(str.isalnum, raw))
        target = normalized(row.get("final" if history else "reference"))
        if history:
            confirmed = row.get("ax_confirmed") == 1
            ok = row.get("status") == "ok"
            counts["confirmed"] += confirmed
            counts["recorded_changed"] += raw != output
            counts["recorded_ok"] += ok
            if ok:
                # The production guard checks the already cleaned source. Prefix
                # context is intentionally unavailable for historical replays.
                allowed = policy.safe(local, output, config, memory)
                counts["recorded_flagged"] += not allowed
            for name in ("asr_ms", "polish_ms", "total_ms"):
                if (name == "total_ms" and not confirmed) or (name == "polish_ms" and not ok):
                    continue
                value = row.get(name)
                if isinstance(value, int) and value >= 0:
                    latency[name].append(value)
            if target == output:
                counts["same_as_output"] += 1
                continue
        if not target.strip():
            counts["unlabeled"] += 1
            continue
        candidates = {"local": local}
        if history:
            candidates["recorded"] = output
            counts["confirmed_edits"] += confirmed
            if ok:
                gated = local if simple or level == "raw" or not allowed else output
                score(polished, raw, target, candidates | {"simulated_gate": gated})
        elif row.get("category") in GROUPS:
            score(groups[row["category"]], raw, target, candidates)
        score(overall, raw, target, candidates)

    n = counts["dictations"]
    result = {
        "dataset": "history" if history else "synthetic",
        "level": level,
        "coverage": {key: counts[key] for key in
                     ("rows", "translations_skipped", "unusable", "dictations", "unlabeled")},
        "replay": {"change_rate": rate(counts["local_changed"], n),
                   "average_edits_from_raw": rate(counts["edits_from_raw"], n),
                   "simple_rate": rate(counts["simple"], n),
                   "large_reductions": counts["shortened"]},
        "timing_ms": {"replay_local": timings(latency["replay_local"])},
    }
    if history:
        result["coverage"].update(
            same_as_output=counts["same_as_output"], edited=overall["rows"],
            observed_edit_rate=rate(overall["rows"], n),
            ax_confirmed=counts["confirmed"],
            ax_observed_edit_rate=rate(counts["confirmed_edits"], counts["confirmed"]),
            recorded_change_rate=rate(counts["recorded_changed"], n),
            recorded_ok=counts["recorded_ok"],
            flagged_ok=counts["recorded_flagged"],
        )
        result["timing_ms"].update({
            "recorded_asr": timings(latency["asr_ms"]),
            "recorded_polish_ok": timings(latency["polish_ms"]),
            "recorded_ax_delivery": timings(latency["total_ms"]),
        })
        result["edited_only"] = quality(overall, ("local", "recorded"))
        result["edited_ok_only"] = quality(polished, ("local", "recorded", "simulated_gate"))
    else:
        result["labeled"] = quality(overall, ("local",))
        result["by_category"] = {
            key: {"n": group["rows"], "raw_cer": rate(group["raw_errors"], group["chars"]),
                  "local_cer": rate(group["local_errors"], group["chars"]),
                  "regressions": group["local_damaged"]}
            for key, group in groups.items()
        }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="Read local history instead of synthetic fixtures.")
    parser.add_argument("--level", choices=("natural", "raw", "concise"), default="natural")
    args = parser.parse_args(argv)
    try:
        # A policy diagnostic or exception must not leak user text or a database path.
        with redirect_stdout(None), redirect_stderr(None):
            import policy
            if args.history:
                default = Path(os.environ["LOCALAPPDATA"]) / "FlowType" if os.name == "nt" else Path.home() / ".config/flowtype"
                home = Path(os.environ.get("FLOWTYPE_HOME", default))
                # Close a partially consumed cursor even if a policy raises.
                with closing(history_rows(home / "history.sqlite3")) as rows:
                    report = evaluate(rows, policy, history=True, level=args.level)
            else:
                rows = json.loads(FIXTURES.read_text(encoding="utf-8"))
                report = evaluate(rows, policy, history=False, level=args.level)
    except Exception:
        print("Evaluation failed. Check the Python environment and local data source.", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
