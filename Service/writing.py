"""Portable, explicit writing rules. No provider, history or file access here."""
import re
from functools import lru_cache

KINDS = ("replace", "snippet", "glossary", "mode", "app", "project")
FLAGS = ("lists", "paragraphs", "coding")


def profile(data):
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("rules"), list):
        return {}
    if len(data["rules"]) > 1000:
        return {}
    result = {k: {} for k in KINDS}
    for row in data["rules"]:
        if not isinstance(row, dict):
            return {}
        kind, key, value = (row.get(k) for k in ("kind", "key", "value"))
        if (kind not in KINDS or not isinstance(key, str) or not isinstance(value, str)
                or not key.strip() or not value.strip() or len(key) > 120 or len(value) > 4000
                or "\x00" in key + value or "\n" in key or "\r" in key):
            return {}
        result[kind][key.strip().lower()] = value.strip()
    result.update({k: data.get(k) is True for k in FLAGS})
    active = data.get("active")
    result["active"] = active.lower() if isinstance(active, str) else ""
    return result


@lru_cache(maxsize=8)
def pattern(keys):
    def literal(k):
        left = r"(?<![a-z0-9_])" if re.match("[a-z0-9_]", k) else ""
        right = r"(?![a-z0-9_])" if re.match("[a-z0-9_]", k[-1]) else ""
        return left + re.escape(k) + right
    return re.compile("|".join(map(literal, sorted(keys, key=len, reverse=True))), re.I)


def replace(text, rules):
    if not rules:
        return text
    parts, cursor, size = [], 0, 0
    for hit in pattern(tuple(rules)).finditer(text):
        value = rules.get(hit[0].lower(), hit[0])
        size += len(value) + hit.start() - cursor
        if size > 100000:
            return text
        parts.extend((text[cursor:hit.start()], value))
        cursor = hit.end()
    parts.append(text[cursor:])
    return "".join(parts) if size + len(text) - cursor <= 100000 else text


def trigger(text):
    return text.strip().rstrip("。.!！?？,，").strip().lower()


def instruction(p, app):
    mode = p.get("app", {}).get(app.strip().lower(), p.get("active", ""))
    return p.get("mode", {}).get(mode.lower(), "")[:1200]


def coding(text, p):
    def identifier(match):
        words = re.findall("[a-zA-Z]+|[0-9]+", match[2])
        if match[1].lower().startswith("snake"):
            return "_".join(w.lower() for w in words)
        return words[0].lower() + "".join(w.title() for w in words[1:])
    text = replace(text, p.get("project", {}))
    text = re.sub(r"\b((?:snake|camel) case) +([a-z0-9]+(?: +[a-z0-9]+){0,5})", identifier, text, flags=re.I)
    text = re.sub(r"\b([\w-]+) dot (py|md|js|ts|sql|swift|json|txt|java)\b",
                  lambda m: m[1]+"."+m[2].lower(), text, flags=re.I)
    return replace(text, {"select star from": "SELECT * FROM", "group by": "GROUP BY",
                          "order by": "ORDER BY", "left join": "LEFT JOIN", "underscore": "_"})


def layout(text, p):
    if p.get("lists") and "\n" not in text:
        parts = re.split(r"(?:^|[，,。.;；:：]\s*)(首先|其次|然后|最后|第一点|第二点|第三点|first\b|second\b|third\b|finally\b|next\b)[，,、:： ]*", text, flags=re.I)
        if (len(parts) >= 5 and parts[1].lower() in ("首先", "第一点", "first")
                and all(part.strip() for part in parts[2::2])):
            items = [f"{i}. {item.strip()}" for i, item in enumerate(parts[2::2], 1)]
            return "\n".join(([parts[0].strip()] if parts[0].strip() else []) + items)
    if p.get("paragraphs"):
        return re.sub(r"(?<=[。！？.!?]) *(?=另外|接下来|另一方面|Meanwhile\b|In addition\b|Separately\b)",
                      "\n\n", text, flags=re.I)
    return text


def offline_edit(selection, command):
    action = trigger(command)
    if action in ("uppercase", "upper case", "转大写", "大写"):
        return selection.upper()
    if action in ("lowercase", "lower case", "转小写", "小写"):
        return selection.lower()
    if action in ("bullet points", "make a list", "转成列表", "项目符号"):
        return "\n".join("- " + s.strip() for s in re.split(r"\n+|(?<=[。！？])|(?<=[.!?]) +", selection) if s.strip())
    return ""
