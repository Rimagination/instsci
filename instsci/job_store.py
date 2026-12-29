"""Persistent job records for long-running InstSci browser work."""

from __future__ import annotations

from datetime import datetime
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from .artifacts import read_json as _read_json, write_json
from . import job_control
from .checkpoints import history, outcomes, verified_artifact
from .config import DEFAULT_BASE_DIR
from .session_broker import broker_dir, broker_is_running
from .retry_policy import failure_category


JOBS_ROOT = DEFAULT_BASE_DIR / "jobs"

TERMINAL_STATUSES = {"completed", "failed", "canceled", "needs_attention"}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_job_id() -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"


def job_path(job_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", job_id):
        raise FileNotFoundError("Invalid job ID")
    return JOBS_ROOT / f"{job_id}.json"


def save_job(job: dict[str, Any]) -> None:
    job["updated_at"] = now_iso()
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
    write_json(job_path(str(job["id"])), job)


def load_job(job_id: str) -> dict[str, Any]:
    path = job_path(job_id)
    job = _read_json(path)
    if not isinstance(job, dict) or job.get("id") != job_id:
        raise FileNotFoundError(f"Job not found or unreadable: {job_id}")
    return job


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    if not JOBS_ROOT.exists():
        return []
    paths = sorted(JOBS_ROOT.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    jobs = []
    for path in paths:
        try:
            jobs.append(load_job(path.stem))
        except FileNotFoundError:
            continue
        if len(jobs) >= max(1, limit):
            break
    return jobs


def create_job(
    *,
    publisher: str,
    broker_publisher: str,
    records: list[dict[str, Any]],
    output_dir: str,
    institution: str,
    institution_aliases: list[str],
    browser_profile: str,
    browser_backend: str = "",
    publisher_network: str = "auto",
    broker_job: dict[str, Any],
    command: str,
    login_timeout: int,
    pdf_timeout: int,
    post_login_hold: int,
    post_run_hold: int,
    carsi_portal_preauth: bool = False,
    include_supplementary: bool = False,
    supplementary_only: bool = False,
    supplementary_fast: bool = False,
    retry_failed: bool = True,
    target_verified: int = 0,
    attempt_cache: str = "",
    skip_attempted: bool = False,
    parent_job_id: str = "",
    resume_from: str = "",
    routes: dict[str, str] | None = None,
) -> dict[str, Any]:
    job = {
        "id": new_job_id(),
        "kind": "publisher_papers",
        "status": "queued",
        "publisher": publisher,
        "broker_publisher": broker_publisher,
        "records": records,
        "record_count": len(records),
        "output_dir": str(Path(output_dir).resolve()),
        "resume_from": resume_from,
        "routes": routes or {},
        "institution": institution,
        "institution_aliases": institution_aliases,
        "browser_profile": browser_profile,
        "browser_backend": browser_backend,
        "publisher_network": publisher_network,
        "broker_job_id": broker_job["id"],
        "queue_job_path": broker_job["job_path"],
        "done_path": broker_job["done_path"],
        "command": command,
        "login_timeout": login_timeout,
        "pdf_timeout": pdf_timeout,
        "post_login_hold": post_login_hold,
        "post_run_hold": post_run_hold,
        "carsi_portal_preauth": bool(carsi_portal_preauth),
        "include_supplementary": bool(include_supplementary),
        "supplementary_only": bool(supplementary_only),
        "supplementary_fast": bool(supplementary_fast),
        "retry_failed": bool(retry_failed),
        "target_verified": int(target_verified or 0),
        "attempt_cache": str(attempt_cache or ""),
        "skip_attempted": bool(skip_attempted),
        "parent_job_id": parent_job_id,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    save_job(job)
    return job


def refresh_job(job: dict[str, Any], *, persist: bool = True) -> dict[str, Any]:
    status = str(job.get("status") or "queued")
    job.pop("progress", None)
    if status == "canceled":
        return job

    done_path = Path(str(job.get("done_path") or ""))
    queue_path = Path(str(job.get("queue_job_path") or ""))
    output_dir = Path(str(job.get("output_dir") or ""))
    summary_path = output_dir / "summary.json"
    summary: dict[str, Any] | None = None

    if done_path.is_file():
        summary = _read_json(done_path)
    elif job.get("output_dir") and summary_path.is_file():
        candidate = _read_json(summary_path)
        if isinstance(candidate, dict) and (
            (candidate.get("job_id") and candidate.get("job_id") == job.get("broker_job_id"))
            or (not queue_path.is_file() and not candidate.get("job_id"))
        ):
            summary = candidate

    if isinstance(summary, dict):
        job["summary"] = summary
        job["summary_path"] = str(summary_path if summary_path.exists() else done_path)
        if summary.get("canceled"):
            job["status"] = "canceled"
        elif summary.get("error"):
            job["status"] = "failed"
        elif int(summary.get("missing") or 0) or int(summary.get("unverified") or 0):
            job["status"] = "needs_attention"
        else:
            job["status"] = "completed"
    elif status in TERMINAL_STATUSES:
        job["status"] = status
    else:
        queued = _read_json(queue_path) if queue_path.is_file() else None
        alive = broker_is_running(str(job.get("broker_publisher") or job.get("publisher") or ""))
        if not alive or not isinstance(queued, dict):
            job["status"] = "stalled"
        elif queued.get("started_at"):
            job["status"] = "running"
        else:
            job["status"] = "queued"
        if job.get("output_dir") and job["status"] != "queued":
            current = outcomes(output_dir, dois=[r["doi"] for r in job["records"]] if "records" in job else None)
            job["partial_success"] = sum(1 for r in current.values() if r.get("status") == "success")
            job["partial_count"] = len(current)
            job["partial_verified"] = sum(1 for r in current.values() if r.get("verified_match"))
        if job["status"] != "stalled":
            directory = job_control.control_dir(queue_path)
            live = job_control.progress(queue_path)
            if live:
                job["progress"] = live
            if (directory / "cancel").exists():
                job["status"] = "canceling"
            elif (directory / "pause").exists():
                job["status"] = "paused" if live.get("status") == "paused" or not queued.get("started_at") else "pausing"
            elif live.get("wait_id") and live.get("status") == "waiting":
                job["status"] = "waiting"

    if persist:
        save_job(job)
    return job


def _own_queue_file(job: dict) -> Path:
    path = Path(job.get("queue_job_path") or "")
    if not job.get("broker_job_id") or path.name != f"{job['broker_job_id']}.json":
        raise ValueError("No matching queue file for this job.")
    return path


def retire_stalled(job: dict) -> None:
    """Prevent a replacement broker from also executing the orphaned request."""
    if job.get("queue_job_path") and Path(job["queue_job_path"]).is_file():
        job_control.request(_own_queue_file(job), "cancel")


def control_job(job_id: str, action: str, *, wait_id: str = "") -> dict:
    job = refresh_job(load_job(job_id), persist=False)
    if job["status"] in TERMINAL_STATUSES:
        raise ValueError("This job has already finished.")
    if job["status"] == "stalled":
        if action != "cancel":
            raise ValueError("This job is no longer active. Use jobs resume.")
        retire_stalled(job)
        job["status"] = "canceled"
        save_job(job)
        return job
    job_control.request(_own_queue_file(job), action, wait_id=wait_id)
    return refresh_job(job, persist=False)


def cancel_job(job: dict[str, Any]) -> dict[str, Any]:
    return control_job(job["id"], "cancel")


def previous_directories(job: dict) -> list[Path]:
    """Walk only the recorded parents of this job. Stop at a stale or cyclic link."""
    roots = []
    seen = set()
    while job.get("resume_from"):
        path = Path(job["resume_from"]).resolve()
        if path in seen:
            break
        seen.add(path)
        roots.append(path)
        parent_id = job.get("parent_job_id")
        if not parent_id:
            break
        try:
            job = load_job(parent_id)
        except FileNotFoundError:
            break
        if not job.get("output_dir") or Path(job["output_dir"]).resolve() != path:
            break
    return roots


def retry_records(job: dict[str, Any], *, transient_only: bool = False) -> list[dict[str, Any]]:
    records = list(job.get("records") or [])
    roots = [Path(job["output_dir"])] if job.get("output_dir") else []
    saved = history(roots + previous_directories(job), (r["doi"] for r in records))
    pending = []
    for record in records:
        location, item = saved.get(record["doi"].casefold(), (None, {}))
        if location and verified_artifact(
            location, record, item, supplementary_only=bool(job.get("supplementary_only")),
            include_supplementary=bool(job.get("include_supplementary")),
        ):
            continue
        if transient_only and failure_category(item.get("reason", ""), item.get("state", "")) != "transient":
            continue
        pending.append(record)
    return pending


def record_local_delivery(parent: dict, directory: Path, summary: dict) -> dict:
    """A recovered delivery with no browser worker must not inherit live controls."""
    job = {**parent, "id": new_job_id(), "parent_job_id": parent["id"], "created_at": now_iso(),
           "output_dir": str(directory.resolve()), "resume_from": parent["output_dir"],
           "broker_job_id": "", "queue_job_path": "", "done_path": "", "summary": summary,
           "status": "needs_attention" if summary.get("missing") or summary.get("unverified") else "completed",
           "summary_path": str((directory / "summary.json").resolve()), "command": "instsci jobs resume"}
    for key in ("progress", "partial_count", "partial_success", "partial_verified"):
        job.pop(key, None)
    save_job(job)
    return job


def broker_log_paths(publisher: str) -> list[Path]:
    root = broker_dir(publisher)
    return [root / "broker.out.log", root / "broker.err.log"]


def read_tail(path: Path, *, lines: int = 40) -> list[str]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return text.splitlines()[-max(1, lines):]
