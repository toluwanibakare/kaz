"""Writes the user's name into their config.yaml without rewriting the rest of it (their comments and other
overrides stay exactly as they were)."""
from __future__ import annotations
import json
import re
from pathlib import Path


def set_user_name(path: Path, name: str) -> None:
    value = json.dumps(name, ensure_ascii=False)   # a JSON string is valid YAML and safely quoted
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = re.compile(r"^(assistant:[^\n]*\n(?:(?:[ \t]+[^\n]*|)\n)*?[ \t]+user_name:)[ \t]*[^\n#]*?(?=[ \t]*(?:#|$))", re.M)
    if line.search(text):
        text = line.sub(lambda m: f"{m.group(1)} {value}", text, count=1)
    elif re.search(r"^assistant:[^\n]*\n", text, re.M):
        text = re.sub(r"^(assistant:[^\n]*\n)", lambda m: f"{m.group(1)}  user_name: {value}\n", text, count=1, flags=re.M)
    else:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + f"assistant:\n  user_name: {value}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
