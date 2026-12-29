"""Offline JSON adapter for EasyZot. All library decisions belong to EasyZot."""

from collections import Counter
from pathlib import Path
import re

from .artifacts import read_json, write_json
from .checkpoints import verified_artifact

_KEY = re.compile(r"[A-Z0-9]{8}")
_PREFIX = "easyzot:"


def paper_fields(row: dict) -> dict:
    """Accept EasyZot item.search, item.get and item.findByDois summaries."""
    key = row.get("zoteroItemKey")
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError("Invalid EasyZot zoteroItemKey.")
    item = row.get("item") or {}
    if not isinstance(item, dict):
        raise ValueError("Invalid EasyZot item details.")
    if item.get("key", key) != key or row.get("isRegularItem") is False or row.get("deleted"):
        raise ValueError("Use an EasyZot parent bibliography record with a matching key.")
    # Keep only bibliography fields. Never carry extra tags, notes or URLs.
    return {
        "source_id": _PREFIX + key, "doi": row.get("DOI") or row.get("doi") or item.get("DOI"),
        "title": row.get("title") or item.get("title"), "authors": row.get("firstCreator"),
        "published": row.get("year") or item.get("date"), "journal": item.get("publicationTitle"),
    }


def export_inputs(run: Path, output: Path | None = None) -> dict:
    """Build individual attachment.addFile inputs. Neither run nor authorize EasyZot."""
    run = run.resolve()
    complete = run / "complete"
    rows = read_json(complete / "manifest.json")
    if not isinstance(rows, list):
        raise ValueError("Expected a finished InstSci run with complete/manifest.json.")
    destination = output or complete / "easyzot"
    entries = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("doi"), str):
            raise ValueError("Invalid InstSci manifest row.")
        for source in row.get("source_ids") or []:
            if not isinstance(source, str) or not source.startswith(_PREFIX):
                continue
            key = source[len(_PREFIX):]
            if not _KEY.fullmatch(key) or key in entries:
                raise ValueError("Invalid or ambiguous EasyZot key. Check the source list.")
            entries[key] = row
    if not entries:
        raise ValueError("No EasyZot item keys in this batch. Use an EasyZot item list as input.")

    destination.mkdir(parents=True, exist_ok=False)
    receipts = []
    verified = {}
    for key, row in entries.items():
        doi = row["doi"]
        if doi not in verified:
            checked = None
            path = row.get("pdf_path") or ""
            # Refuse external paths, swapped files, title-only matches and non-final manuscripts.
            if (row.get("file_sha256") and isinstance(path, str) and not path.startswith(("//", "\\"))
                    and Path(path).parent == complete / "pdfs"):
                artifact = verified_artifact(run, row, row)
                if (artifact and Path(artifact["pdf_path"]).parent == complete / "pdfs"
                        and artifact["verification"] == "header_doi"
                        and artifact["version"] in {"published", "unknown"}):
                    checked = artifact
            verified[doi] = checked
        checked = verified[doi]
        receipt = {"zoteroItemKey": key, "doi": doi, "status": "review", "reason": row.get("reason", "")}
        if checked:
            filename = key + ".json"
            write_json(destination / filename, {"zoteroItemKey": key, "filePath": checked["pdf_path"]})
            receipt.update(status="preview", input=filename, sha256=checked["file_sha256"],
                           verification=checked["verification"], version=checked["version"])
        elif not receipt["reason"]:
            receipt["reason"] = "check_file_or_version"
        receipts.append(receipt)
    result = {"counts": dict(Counter(r["status"] for r in receipts)), "items": receipts}
    write_json(destination / "index.json", result)
    return result
