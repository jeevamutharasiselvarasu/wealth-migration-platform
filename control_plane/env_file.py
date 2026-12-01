"""Load the repo-root .env into os.environ for runs without Docker (Option B).

Docker passes .env in through docker-compose; uvicorn started by hand does not read it.
Existing non-empty environment variables always win, values are never logged, and no
extra dependency is needed. Set XODUS_LOAD_DOTENV=0 to switch it off.
"""
import os
import sys
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / ".env"


def parse_env_text(text: str) -> dict:
    out = {}
    for raw in text.splitlines():
        line = raw.strip().lstrip("﻿")
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def load_env_file(path=None) -> list:
    """Set variables from the file that are not already set. Returns the names that were set."""
    if os.environ.get("XODUS_LOAD_DOTENV", "1").strip().lower() in ("0", "false", "no", "off"):
        return []
    path = Path(path) if path else DEFAULT_PATH
    if not path.is_file():
        return []
    try:
        values = parse_env_text(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return []
    applied = []
    for key, value in values.items():
        if value and not os.environ.get(key, ""):
            os.environ[key] = value
            applied.append(key)
    return applied


def load_default_unless_testing() -> list:
    """Called once from ui/app.py; skipped under pytest so a developer's .env cannot change test results."""
    if "pytest" in sys.modules:
        return []
    return load_env_file()
