"""A shared, redacted view of local jobs for the CLI, MCP and dashboard."""

from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urlsplit

from . import browser_backend, cooldowns, job_store, session_broker
from .checkpoints import outcomes
from .config import Config
from .publisher_profiles import PUBLISHER_PROFILES
from .retry_policy import failure_category


def _system_proxy() -> bool | None:
    """Report only the presence of proxy settings. Never retain server names."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                for name in ("ProxyEnable", "AutoConfigURL"):
                    try:
                        if winreg.QueryValueEx(key, name)[0]:
                            return True
                    except FileNotFoundError:
                        pass
                return False
        except OSError:
            return None
    if sys.platform == "darwin":
        from urllib.request import getproxies_macosx
        return bool(getproxies_macosx())
    return None


def environment(cfg: Config) -> dict:
    institution = (cfg.carsi_idp_name or cfg.institution_name_en or cfg.institution_name_zh or cfg.school).strip()
    info = browser_backend.browser_info(cfg)
    managed = info.get("connection") != "attach"
    warnings = []
    try:
        network = browser_backend.publisher_network(cfg)
        planned = "direct" if browser_backend.publisher_launch_args(cfg) else "system"
    except (ValueError, browser_backend.BrowserBackendUnavailable):
        network, planned = "unknown", "unknown"
        warnings.append("invalid_network")
    if not managed:
        planned = "attached"
        warnings.append("attached_route_unknown")
    if not info["available"]:
        warnings.append("browser_unavailable")
    if not institution:
        warnings.append("institution_needed_only_for_sso")
    configured_proxy = _system_proxy()
    env_proxy = any(os.environ.get(k) for k in os.environ
                    if k.casefold() in {"all_proxy", "http_proxy", "https_proxy"})
    if configured_proxy or env_proxy:
        warnings.append("proxy_settings_detected")
    sessions = []
    for path in sorted(session_broker.BROKER_ROOT.glob("*/state.json")):
        state = session_broker.load_broker_state(path.parent.name)
        if not state or not session_broker.broker_is_running(path.parent.name):
            continue
        backend = state.get("backend") or "patchright"
        compatible = backend == info["backend"] and state.get("scope") == session_broker.session_scope(
            cfg, institution, backend
        )
        sessions.append({
            "browser": backend, "network": state.get("network") or "unknown",
            "compatible": compatible, "current_protocol": state.get("protocol", 1) >= 2,
            "previously_verified": [k for k in state.get("verified_publishers", []) if k in PUBLISHER_PROFILES]
                                   if compatible else [],
        })
    blocked = {}
    for key in PUBLISHER_PROFILES:
        if seconds := cooldowns.remaining(cfg.cache_dir, key):
            blocked[key] = seconds
    return {
        "browser": info["backend"], "available": info["available"], "preference": info["preference"],
        "institution_configured": bool(institution), "network_setting": network, "planned_route": planned,
        "system_proxy": configured_proxy, "environment_proxy": env_proxy,
        "campus_access": "not_measured", "sessions": sessions,
        "cooldown_seconds": blocked, "warnings": warnings,
    }


def library_url(resolver: str, doi: str) -> str:
    """Offer a user-initiated lookup. Never send metadata while building the view."""
    if not resolver or not doi:
        return ""
    try:
        parts = urlsplit(resolver)
        if (parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment
                or parts.username or parts.password or "\\" in resolver or any(c.isspace() for c in resolver)):
            return ""
        parts.port  # Reject invalid ports before displaying a link.
    except ValueError:
        return ""
    return resolver + "?" + urlencode({"url_ver": "Z39.88-2004", "rft_id": f"info:doi/{doi}"})


def _job_view(job: dict) -> dict:
    summary = job.get("summary") or {}
    live = job.get("progress", {})
    view = {k: job.get(k) for k in ("id", "status", "publisher", "created_at", "record_count")}
    view["verified"] = summary.get("verified_match", job.get("partial_verified", 0))
    view["completed"] = summary.get("success", job.get("partial_success", view["verified"]))
    view["manual_waits"] = summary.get("manual_waits", live.get("manual_waits", 0))
    view["progress"] = {k: live[k] for k in ("stage", "doi", "host", "publisher", "focus", "wait_id", "wait_started_at")
                        if k in live}
    view["browser"] = live.get("browser") or summary.get("browser_backend") or job.get("browser_backend", "")
    view["network"] = live.get("network") or summary.get("publisher_network") or "unknown"
    view["institution_configured"] = bool(job.get("institution"))
    view["supplementary_only"] = bool(job.get("supplementary_only"))
    return view


def _paper_view(record: dict, item: dict, route: str, resolver: str, active: str) -> dict:
    doi = record["doi"]
    reason = item.get("reason") or ""
    status = item.get("status", "pending")
    if active and active.casefold() == doi.casefold():
        status = "active"
    elif status == "success" and item.get("verified_match"):
        status = "verified"
    elif status == "success" and item.get("supplementary_paths"):
        status = "attachments"
    elif status in {"missing", "partial", "failed", "success"}:
        status = "missing"
    view = {
        "doi": doi, "title": record.get("title", ""), "publisher": item.get("publisher") or route,
        "status": status, "reason": reason if re.fullmatch("[a-z_]{1,80}", reason) else
                  (failure_category(reason) if reason else ""),
        "category": failure_category(reason) if reason else "",
        "verification": item.get("verification", ""), "version": item.get("version", "unknown"),
        "sso_attempted": bool(item.get("sso_attempted")), "access_signal": item.get("access_signal", ""),
        "waiting_stage": item.get("waiting_stage", ""), "recovered": bool(item.get("recovered")),
        "network": item.get("network", ""), "supplementary_count": len(item.get("supplementary_paths") or []),
    }
    if status == "missing" and view["category"] != "human_action":
        view["library"] = library_url(resolver, doi)
    return view


def snapshot(cfg: Config, job_id: str = "", *, limit: int = 20) -> dict:
    """Read progress without persisting a status, opening a tab or exporting paths."""
    jobs = [job_store.refresh_job(job, persist=False) for job in job_store.list_jobs(limit=limit)]
    jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
    jobs.sort(key=lambda j: 0 if j["status"] == "waiting" else
              2 if j["status"] in job_store.TERMINAL_STATUSES else 1)
    selected = next((j for j in jobs if j.get("id") == job_id), None)
    if job_id and not selected:
        selected = job_store.refresh_job(job_store.load_job(job_id), persist=False)
        jobs.insert(0, selected)
    if not selected and jobs:
        selected = jobs[0]
    report = {"jobs": [_job_view(job) for job in jobs], "selected": "", "papers": [], "counts": {}}
    if not selected:
        return report
    report["selected"] = selected["id"]
    dois = [r["doi"] for r in selected.get("records", [])]
    current = outcomes(Path(selected["output_dir"]), dois=dois) if selected.get("output_dir") else {}
    routes = selected.get("routes") or {}
    active = selected.get("progress", {}).get("doi", "")
    for record in selected.get("records", []):
        key = record["doi"].casefold()
        report["papers"].append(_paper_view(
            record, current.get(key, {}), routes.get(key) or selected.get("publisher", ""),
            cfg.library_resolver, active,
        ))
    report["counts"] = dict(Counter(p["status"] for p in report["papers"]))
    return report
