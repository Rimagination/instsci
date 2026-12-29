"""Honor publisher throttling across batches, including broker restarts."""

from __future__ import annotations

from email.utils import parsedate_to_datetime
import math
from pathlib import Path
import time

from .artifacts import read_json, write_json

DEFAULT_SECONDS = 15 * 60


def retry_after(response) -> int:
    value = (getattr(response, "headers", None) or {}).get("retry-after", "")
    if not value or not isinstance(value, str):
        return DEFAULT_SECONDS
    try:
        delay = int(value) if value.strip().isdigit() else math.ceil(
            parsedate_to_datetime(value).timestamp() - time.time()
        )
        return delay if delay > 0 else DEFAULT_SECONDS
    except (ValueError, TypeError, OSError, OverflowError):
        return DEFAULT_SECONDS


def remaining(cache_dir: str, key: str) -> int:
    entry = read_json(Path(cache_dir) / "publisher-cooldowns" / f"{key}.json", {})
    try:
        return max(0, math.ceil(float(entry["until"]) - time.time()))
    except (KeyError, TypeError, ValueError, OverflowError):
        return 0


def remember(cache_dir: str, key: str, seconds: int = 0) -> None:
    seconds = seconds or DEFAULT_SECONDS
    if remaining(cache_dir, key) < seconds:
        write_json(Path(cache_dir) / "publisher-cooldowns" / f"{key}.json",
                   {"until": time.time() + seconds})
