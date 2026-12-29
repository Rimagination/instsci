"""School database for multi-university institutional access support."""

import json
import logging
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from . import config

logger = logging.getLogger(__name__)

_DEFAULT_KEY = b"wrdvpnisthebest!"
WEBVPN_DEFAULT_KEY = _DEFAULT_KEY  # Public alias for CLI display

_DATA_FILE = Path(__file__).parent / "data" / "webvpn.json"

_SCHOOL_TYPES = {"webvpn", "easyconnect", "atrust", "ezproxy"}


@dataclass
class SchoolEntry:
    """A university's institutional access configuration."""

    name: str           # e.g. "清华大学"
    province: str       # e.g. "北京"
    host: str           # Campus/library access URL.
    key: bytes          # AES encryption key for campus gateway URLs.
    iv: bytes           # AES encryption IV for campus gateway URLs.
    school_type: str = "webvpn"  # "webvpn", "easyconnect", "atrust", or "ezproxy"
    gateway: str = ""   # EasyConnect/aTrust gateway domain (e.g. "otrust.ouc.edu.cn")
    aliases: tuple[str, ...] = ()


def _parse_entry(name: str, province: str, info: dict) -> SchoolEntry:
    """Parse a single school entry from the JSON database."""
    if not name or not isinstance(info, dict):
        raise ValueError("expected a school name and an object")
    for key in ("host", "type", "gateway", "crypto_key", "crypto_iv"):
        if key in info and not isinstance(info[key], str):
            raise ValueError(f"{key} must be a string")
    host = info.get("host", "").strip()
    if "://" not in host:
        host = f"https://{host}"
    try:
        url = urlsplit(host)
        port = url.port
    except ValueError:
        raise ValueError("invalid host or port") from None
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or any(c.isspace() or c == "\\" for c in host) or port == 0):
        raise ValueError("expected an HTTP(S) host without credentials")

    school_type = info.get("type", "webvpn").strip().lower()
    if school_type not in _SCHOOL_TYPES:
        raise ValueError("type must be webvpn, easyconnect, atrust or ezproxy")
    aliases = info.get("aliases", [])
    if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
        raise ValueError("aliases must be an array of non-empty strings")

    key_str = info.get("crypto_key", "")
    iv_str = info.get("crypto_iv", "")

    key = key_str.encode("utf-8") if key_str else _DEFAULT_KEY
    iv = iv_str.encode("utf-8") if iv_str else key
    if len(key) not in {16, 24, 32} or len(iv) != 16:
        raise ValueError("crypto_key must be 16, 24 or 32 bytes and crypto_iv must be 16 bytes")

    gateway = info.get("gateway", "")

    return SchoolEntry(
        name=name, province=province, host=host,
        key=key, iv=iv, school_type=school_type,
        gateway=gateway, aliases=tuple(a.strip() for a in aliases),
    )


def _read_schools(path: Path) -> dict[str, SchoolEntry]:
    try:
        db = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("Cannot read %s (%s)", path, type(exc).__name__)
        return {}
    if not isinstance(db, dict):
        logger.warning("Ignoring %s: expected a mapping of regions to schools", path)
        return {}

    result = {}
    for province, schools in db.items():
        if not isinstance(schools, dict):
            logger.warning("Skipping region %r in %s: expected a mapping", province, path)
            continue
        for name, info in schools.items():
            try:
                entry = _parse_entry(name.strip(), province, info)
            except ValueError as exc:
                logger.warning("Skipping school %r in %s: %s", name, path, exc)
                continue
            result[entry.name.casefold()] = entry
    return result


@cache
def _builtin_schools() -> dict[str, SchoolEntry]:
    return _read_schools(_DATA_FILE)


def list_schools() -> list[SchoolEntry]:
    """Read local overrides on each lookup, including in long-lived MCP servers."""
    custom = _read_schools(config.DEFAULT_BASE_DIR / "schools.json")
    return list((_builtin_schools() | custom).values())


def search_schools(query: str) -> list[SchoolEntry]:
    """Search schools by name, province, or host.

    Supports partial matching. Returns matching schools.
    """
    query_lower = query.strip().casefold()
    results = []
    for entry in list_schools():
        if any(query_lower in text.casefold() for text in
               (entry.name, entry.province, entry.host, *entry.aliases)):
            results.append(entry)
    return results


def get_school(name: str) -> SchoolEntry:
    """Get a school by exact name or best fuzzy match.

    Raises ValueError if no match found.
    """
    query = name.strip().casefold()
    if not query:
        raise ValueError("School name cannot be empty.")
    schools = list_schools()

    # Exact match
    for s in schools:
        if s.name.casefold() == query:
            return s
    for s in schools:
        if any(alias.casefold() == query for alias in s.aliases):
            return s

    # Partial match (name contains query)
    matches = [s for s in schools if query in s.name.casefold()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        # Return shortest match (most specific)
        matches.sort(key=lambda s: len(s.name))
        return matches[0]

    # Fuzzy: query contains school name — return shortest (most specific) match
    reverse_matches = [s for s in schools if s.name.casefold() in query]
    if reverse_matches:
        reverse_matches.sort(key=lambda s: len(s.name))
        return reverse_matches[0]

    raise ValueError(
        f"School not found: '{name}'. "
        f"Use 'instsci schools' to list available schools."
    )
