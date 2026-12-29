"""Plan automatic publisher groups. Only a browser can establish access."""

from __future__ import annotations

from typing import Iterable
from urllib.parse import quote, urlsplit

import requests

from .publisher_profiles import PUBLISHER_PROFILES, get_publisher_profile, infer_publisher_profile


def profile_key(profile) -> str:
    return next((k for k, value in PUBLISHER_PROFILES.items() if value == profile), "unknown")


def _publisher_host(url: str) -> str:
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"} or parts.username or parts.password:
            return "unknown"
        host = (parts.hostname or "").rstrip(".").casefold()
    except ValueError:
        return "unknown"
    for key, profile in PUBLISHER_PROFILES.items():
        if any(host == domain or host.endswith("." + domain) for domain in profile.base_domains):
            return key
    return "unknown"


def _landing_profile(doi: str) -> str:
    """Read DOI redirect metadata only. Do not follow arbitrary redirect targets."""
    try:
        url = "https://doi.org/" + quote(doi, safe="/")
        with requests.get(url, stream=True, allow_redirects=False, timeout=(3, 6)) as response:
            if response.is_redirect:
                return _publisher_host(response.headers.get("Location", ""))
    except requests.RequestException:
        pass
    return "unknown"


def plan_routes(records: Iterable, publisher: str = "auto", *, resolve: bool = False) -> dict[str, str]:
    """Prefer explicit profiles. An input URL is a hint, never a navigation target."""
    explicit = publisher.strip().casefold() != "auto"
    selected = profile_key(get_publisher_profile(publisher)) if explicit else ""
    routes = {}
    for record in records:
        key = selected or profile_key(infer_publisher_profile(record.doi))
        if not explicit and resolve:
            hint = _publisher_host(record.url)
            if key == "unknown" or hint not in ("unknown", key):
                # A conflicting hint without independent evidence is ambiguous.
                key = _landing_profile(record.doi)
        routes[record.doi.casefold()] = key
    return routes


def partition(records: Iterable, routes: dict[str, str]) -> dict[str, list]:
    groups = {}
    for record in records:
        key = routes.get(record.doi.casefold(), "unknown")
        if key not in PUBLISHER_PROFILES:
            key = "unknown"
        groups.setdefault(key, []).append(record)
    return groups
