"""Local, per-paper recovery. Recheck the bytes even after a clean shutdown."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable

from .artifacts import read_json
from .document_identity import identify_document
from .extractors import pdf_extractor
from .pdf_bytes import has_pdf_envelope


DATABASE = "checkpoints.sqlite3"
# Browser events, request URLs and tokens have no place in a resume index.
_FIELDS = (
    "doi", "status", "reason", "state", "verified_match", "verification", "version",
    "publisher", "pdf_path", "file_sha256", "size_bytes", "text_length",
    "supplementary_paths", "article_title", "access_signal", "network", "sso_attempted", "waiting_stage",
)


def checkpoint(root: Path, row: dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    data = {k: row[k] for k in _FIELDS if k in row}
    if data.get("pdf_path"):
        data["pdf_path"] = str(Path(data["pdf_path"]).resolve())
    data["supplementary_paths"] = [str(Path(p).resolve()) for p in data.get("supplementary_paths") or []]
    with closing(sqlite3.connect(root / DATABASE)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS papers (doi TEXT PRIMARY KEY, outcome TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO papers VALUES (?, ?)",
                   (row["doi"].casefold(), json.dumps(data, ensure_ascii=False)))


def _database_rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            return [json.loads(data) for (data,) in db.execute("SELECT outcome FROM papers")]
    except (sqlite3.Error, ValueError):
        # Prior versions and interrupted migrations can still use the JSON files.
        return []


def _snapshots(root: Path) -> Iterable[Path]:
    yield from (root / phase / name for phase in ("primary", "retry")
                for name in ("summary_partial.json", "summary.json"))
    yield root / DATABASE
    yield root / "complete" / "manifest.json"


def outcomes(root: Path, *, dois: Iterable[str] | None = None) -> dict[str, dict]:
    """Reconcile parent and publisher snapshots by recency, one DOI at a time."""
    root = root.resolve()
    wanted = {doi.casefold() for doi in dois} if dois is not None else None
    if wanted == set():
        return {}
    groups = [d for d in sorted((root / "publishers").glob("*")) if d.is_dir() and not d.is_symlink()]
    paths = []
    for folder in [*groups, root]:
        for path in _snapshots(folder):
            try:
                paths.append((path.stat().st_mtime_ns, path))
            except FileNotFoundError:
                continue
    items = {}
    for _, path in reversed(sorted(paths, key=lambda pair: pair[0])):
        data = _database_rows(path) if path.name == DATABASE else read_json(path)
        if isinstance(data, dict):
            data = data.get("results")
        if not isinstance(data, list):
            continue
        for item in reversed(data):
            if not isinstance(item, dict) or not isinstance(item.get("doi"), str):
                continue
            key = item["doi"].casefold()
            if key in items or (wanted is not None and key not in wanted):
                continue
            if item.get("events") and not item.get("article_title"):
                item["article_title"] = item.get("title", "")
            items[key] = item
        if wanted is not None and len(items) == len(wanted):
            break
    return items


def history(roots: Iterable[Path], dois: Iterable[str]) -> dict[str, tuple[Path, dict]]:
    """Keep the newest outcome and its owning directory across interrupted resumes."""
    needed = {doi.casefold() for doi in dois}
    found = {}
    for root in roots:
        if not needed:
            break
        for key, row in outcomes(root, dois=needed).items():
            found[key] = (root, row)
            needed.discard(key)
    return found


def _file(root: Path, value: str) -> Path | None:
    if not value or not isinstance(value, str) or value.startswith(("\\\\", "//")):
        return None
    path = Path(value)
    base = root.resolve()
    for candidate in (path,) if path.is_absolute() else (base / path, path):
        candidate = candidate.resolve()
        if candidate.is_relative_to(base) and candidate.is_file() and candidate.stat().st_size:
            return candidate
    return None


def review_file(root: Path, item: dict) -> str:
    """Keep an existing review copy when a narrower retry skips that record."""
    if item.get("status") != "unverified" or not item.get("file_sha256"):
        return ""
    try:
        path = _file(root, item.get("pdf_path", ""))
        if path and path.suffix.lower() == ".pdf" and hashlib.sha256(path.read_bytes()).hexdigest() == item["file_sha256"]:
            return str(path)
    except (OSError, ValueError, RuntimeError):
        pass
    return ""


def verified_artifact(
    root: Path, record: dict, item: dict, *, supplementary_only: bool = False,
    include_supplementary: bool = False,
) -> dict | None:
    """Return only intact, independently verifiable files for this record."""
    if item.get("status") != "success" or item.get("doi", "").casefold() != record["doi"].casefold():
        return None
    data = {k: item[k] for k in _FIELDS if k in item}
    try:
        attachments = []
        if supplementary_only or include_supplementary:
            for raw in item.get("supplementary_paths") or []:
                path = _file(root, raw)
                if not path:
                    return None
                attachments.append(str(path))
        data["supplementary_paths"] = attachments
        if supplementary_only:
            return dict(data, verified_match=False, pdf_path="") if attachments else None
        path = _file(root, item.get("pdf_path", ""))
        if not path or path.suffix.lower() != ".pdf" or not item.get("verified_match"):
            return None
        body = path.read_bytes()
        if not has_pdf_envelope(body):
            return None
        digest = hashlib.sha256(body).hexdigest()
        if item.get("file_sha256") and digest != item["file_sha256"]:
            return None
        text = pdf_extractor.extract_from_bytes(body)
        identity = identify_document(
            text, record["doi"], record.get("title", ""), fallback_title=item.get("article_title", ""),
            authors=record.get("authors", ""), published=record.get("published", ""),
            journal=record.get("journal", ""),
        )
        if identity.verified:
            return dict(data, pdf_path=str(path), file_sha256=digest, verification=identity.reason,
                        version=identity.version, size_bytes=len(body), text_length=len(text))
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
        return None
    return None
