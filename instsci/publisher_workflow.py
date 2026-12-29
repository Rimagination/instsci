"""Execute one publisher or a mixed reading list in the same visible session."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .artifacts import atomic_write, read_json, write_json, write_manifest
from .job_control import JobControl
from .job_store import previous_directories
from .publisher_batch import PaperRecord, PublisherBatchDownloader, safe_name
from .publisher_profiles import PUBLISHER_PROFILES
from .retry_policy import failure_category
from .routing import partition, plan_routes


def _missing(record: PaperRecord, key: str, reason: str) -> dict:
    return {
        **record.payload(), "publisher": PUBLISHER_PROFILES[key].name if key in PUBLISHER_PROFILES else "",
        "status": "missing", "reason": reason, "verified_match": False, "pdf_path": "",
        "verification": "", "version": "unknown", "file_sha256": "",
        "supplementary_count": 0, "supplementary_paths": [],
    }


def _collect(row: dict, complete: Path) -> dict:
    """Make the parent's delivery directory usable without its working files."""
    row = dict(row)
    stem = safe_name(row["doi"])
    if row.get("pdf_path"):
        subdir = "pdfs" if row.get("verified_match") else "review"
        destination = complete / subdir / (stem + ".pdf")
        atomic_write(destination, Path(row["pdf_path"]).read_bytes())
        row["pdf_path"] = str(destination.resolve())
    paths = []
    for path in row.get("supplementary_paths", []):
        destination = complete / "supplementary" / stem / Path(path).name
        atomic_write(destination, Path(path).read_bytes())
        paths.append(str(destination.resolve()))
    row["supplementary_paths"] = paths
    return row


def execute_job(cfg, job: dict, context: Any, *, default_publisher: str = "auto",
                control: JobControl | None = None) -> dict:
    """Dispatch groups in first-seen order. Only trusted profile keys select routes."""
    root = Path(job["output_dir"])
    records = [PaperRecord(**row) for row in job.get("all_records") or job["records"]]
    publisher = job.get("publisher") or default_publisher
    routes = job.get("routes") if publisher == "auto" else None
    routes = routes or plan_routes(records, publisher)
    groups = partition(records, routes)
    mixed = len(groups) > 1 or "unknown" in groups
    if mixed:
        write_json(root / "records.json", [r.payload() for r in records])
        atomic_write(root / "dois.txt", "".join(r.doi + "\n" for r in records).encode())
        write_json(root / "routes.json", routes)

    previous = previous_directories(job)
    rows = {}
    summaries = {}
    stop = ""
    for key, batch in groups.items():
        if key == "unknown" or stop:
            for record in batch:
                rows[record.doi.casefold()] = _missing(
                    record, key, "unknown_publisher" if key == "unknown" else stop,
                )
            continue
        profile = PUBLISHER_PROFILES[key]
        if control:
            control.stage("reconciling", publisher=key, doi="")
        supplementary_only = bool(job.get("supplementary_only"))
        preauth = bool(job.get("carsi_portal_preauth")) and not (key == "science" and supplementary_only)
        downloader = PublisherBatchDownloader(
            cfg, profile=profile, control=control, institution_query=str(job.get("institution") or ""),
            institution_aliases=tuple(job.get("institution_aliases") or ()),
            login_timeout_sec=int(job.get("login_timeout") or 900),
            pdf_timeout_sec=int(job.get("pdf_timeout") or 90),
            post_login_hold_sec=int(job.get("post_login_hold") or 0),
            post_run_hold_sec=int(job.get("post_run_hold") or 0),
            carsi_portal_preauth=preauth, include_supplementary=bool(job.get("include_supplementary")),
            supplementary_only=supplementary_only, supplementary_fast=bool(job.get("supplementary_fast")),
        )
        directory = root / "publishers" / key if mixed else root
        options = {}
        if previous:
            options["resume_from"] = previous
            options["selected_dois"] = {row["doi"].casefold() for row in job["records"]}
        summary = downloader.run_records_with_context(
            context, batch, directory, retry_failed=bool(job.get("retry_failed", True)),
            target_verified=int(job.get("target_verified") or 0) or None,
            attempt_cache=str(job.get("attempt_cache") or "") or None,
            skip_attempted=bool(job.get("skip_attempted")), **options,
        )
        summaries[key] = {field: summary.get(field, 0) for field in (
            "count", "success", "missing", "unverified", "verified_match", "recovered",
            "retry_attempted", "retry_success", "challenge_reload_loop", "cooldown_seconds",
        )}
        summaries[key]["new_verified"] = summary.get("new_verified", summary.get("verified_match", 0))
        if not mixed:
            summary["groups"] = summaries
            return summary
        manifest = read_json(directory / "complete" / "manifest.json")
        if not isinstance(manifest, list):
            raise RuntimeError(f"Missing publisher manifest for {key}")
        for row in manifest:
            rows[row["doi"].casefold()] = _collect(row, root / "complete")
            if row.get("reason") == "browser_disconnected":
                stop = "skipped_browser_disconnected"
        if summary.get("canceled"):
            stop = "canceled"

    ordered = [rows[r.doi.casefold()] for r in records]
    summary = write_manifest(root / "complete", ordered, supplementary_only=bool(job.get("supplementary_only")))
    summary.update({
        "publisher": "auto", "groups": summaries,
        "supplementary_only": bool(job.get("supplementary_only")),
        "unknown_publisher": len(groups.get("unknown", [])),
        "challenge_reload_loop": any(s["challenge_reload_loop"] for s in summaries.values()),
        "failure_categories": dict(Counter(failure_category(row.get("reason", "")) for row in ordered
                                           if row["status"] != "success")),
        "canceled": stop == "canceled",
    })
    for field in ("new_verified", "recovered", "retry_attempted", "retry_success"):
        summary[field] = sum(s[field] for s in summaries.values())
    write_json(root / "summary.json", summary)
    return summary
