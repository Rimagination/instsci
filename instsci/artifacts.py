"""Crash-safe local artifacts used by downloads, jobs and the browser broker."""

from __future__ import annotations

import csv
import io
import json
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4


def atomic_write(path: Path, data: bytes) -> None:
    """Keep the previous snapshot readable until its replacement is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".instsci-{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows can briefly lock a file while a dashboard reader or
                # virus scanner has it open. Never unlink a valid snapshot first.
                if os.name != "nt" or attempt == 4:
                    raise
                time.sleep(0.025 * (2 ** attempt))
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path: Path, data: Any) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def spreadsheet_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def _write_table(path: Path, fields: list[str], rows: list[dict], delimiter: str) -> None:
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, delimiter=delimiter)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: spreadsheet_value(v) for k, v in row.items()})
    atomic_write(path, out.getvalue().encode("utf-8-sig"))


def _handoff(directory: Path, rows: list[dict], supplementary_only: bool) -> None:
    """One receipt per source item. Only a verified main PDF can travel back."""
    fields = ["source_id", "doi", "publisher", "status", "reason", "access_signal", "network",
              "attachment_type", "version", "verification", "pdf_path", "file_sha256"]
    receipts = []
    missing = ["# identifier\tchannel\toa_url"]
    for row in rows:
        deliver = (not supplementary_only and row["status"] == "success"
                   and row.get("verified_match") and row.get("pdf_path") and row.get("file_sha256"))
        item = {key: row.get(key, "") for key in fields}
        item["attachment_type"] = "supplementary" if supplementary_only else "article"
        if not deliver:
            item["pdf_path"] = item["file_sha256"] = ""
            if not supplementary_only and row["status"] != "success":
                missing.append(f"{row['doi']}\tauto")
        for source in row.get("source_ids") or [""]:
            receipts.append(dict(item, source_id=source))
    _write_table(directory / "handoff.tsv", fields, receipts, "\t")
    atomic_write(directory / "missing.queue", ("\n".join(missing) + "\n").encode("utf-8"))


def write_manifest(complete_dir: Path, rows: list[dict], *, supplementary_only: bool = False) -> dict[str, Any]:
    """Publish JSON last. It is the authoritative completion checkpoint."""
    pdf_dir = complete_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for row in rows for k in row))
    _write_table(complete_dir / "manifest.csv", fields, rows, ",")
    _handoff(complete_dir, rows, supplementary_only)
    write_json(complete_dir / "manifest.json", rows)
    return {
        "count": len(rows),
        "institution_required": sum(r.get("reason") == "institution_required" for r in rows),
        "success": sum(r["status"] == "success" for r in rows),
        "missing": sum(r["status"] == "missing" for r in rows),
        "unverified": sum(r["status"] == "unverified" for r in rows),
        "verified_match": sum(bool(r.get("verified_match")) for r in rows),
        "supplementary_count": sum(int(r.get("supplementary_count") or 0) for r in rows),
        "handoff": str((complete_dir / "handoff.tsv").resolve()),
        "missing_queue": str((complete_dir / "missing.queue").resolve()),
        "pdf_dir": str(pdf_dir.resolve()),
        "manifest": str((complete_dir / "manifest.csv").resolve()),
    }
