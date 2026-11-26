#!/usr/bin/env python3
"""Preflight locally defined copy risks in a batch.json or note.json.

Exit 0 when no blocking term is found; exit 1 on blocking terms or invalid input.
Review hits are reported for contextual assessment before final delivery.
"""

import argparse
import json
from pathlib import Path
import sys
import unicodedata


RULES_PATH = Path(__file__).with_name("xhs_copy_guard_rules.json")
TEXT_KEYS = {"title", "body", "subtitle", "text", "caption", "label", "headline", "标题", "正文", "标签", "封面文字"}


def normalize(value):
    return "".join(ch for ch in unicodedata.normalize("NFKC", value).lower() if unicodedata.category(ch) != "Cf")


def fields(payload):
    if isinstance(payload, dict) and isinstance(payload.get("notes"), list):
        for i, note in enumerate(payload["notes"], 1):
            if not isinstance(note, dict):
                continue
            prefix = f"笔记{i:02d}"
            for key in ("title", "title_keyword", "body", "tags", "title_options", "titles", "alternate_titles", "标题备选"):
                value = note.get(key)
                if isinstance(value, str):
                    yield f"{prefix}.{key}", value
                elif isinstance(value, list):
                    for j, part in enumerate(value, 1):
                        if isinstance(part, str):
                            yield f"{prefix}.{key}[{j}]", part
            for key in ("cover", "images"):
                yield from visual_fields(note.get(key), f"{prefix}.{key}")
    elif isinstance(payload, dict):
        for key in ("标题", "正文", "标签", "备选标题"):
            value = payload.get(key)
            if isinstance(value, str):
                yield key, value
            elif isinstance(value, list):
                for j, part in enumerate(value, 1):
                    if isinstance(part, str):
                        yield f"{key}[{j}]", part
        for key in ("封面文字", "cover", "images"):
            yield from visual_fields(payload.get(key), key)
    else:
        raise ValueError("输入须为 batch.json 或 note.json 对象")


def visual_fields(value, prefix):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in TEXT_KEYS and isinstance(child, str):
                yield f"{prefix}.{key}", child
            elif isinstance(child, (dict, list)):
                yield from visual_fields(child, f"{prefix}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value, 1):
            yield from visual_fields(child, f"{prefix}[{i}]")


def scan(payload, rules):
    hits = []
    for field, value in fields(payload):
        haystack = normalize(value)
        for rule in rules["rules"]:
            for term in rule["terms"]:
                if normalize(term) in haystack:
                    hits.append({"field": field, "term": term, "category": rule["category"],
                                 "severity": rule["severity"], "suggestion": rule["suggestion"]})
    return hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="batch.json or note.json")
    args = parser.parse_args()
    try:
        payload = json.loads(Path(args.path).read_text(encoding="utf-8"))
        rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
        hits = scan(payload, rules)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    blocked = [hit for hit in hits if hit["severity"] == "block"]
    reviews = [hit for hit in hits if hit["severity"] == "review"]
    print(json.dumps({"ok": not blocked, "blocked": blocked, "review": reviews,
                      "note": "review 命中需在正式交付或上传前按语境判断；零命中也不保证平台审核或流量。"},
                     ensure_ascii=False, indent=2))
    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
