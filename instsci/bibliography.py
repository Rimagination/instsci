"""Offline bibliographic input adapters. No URLs or channel hints are executed."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import re
from typing import Iterator
from zipfile import BadZipFile

COLUMNS = ["doi", "title", "authors", "journal", "published", "url", "source_id", "source_ids"]
Rows = Iterator[tuple[int, list[str]]]


def _value(field) -> str:
    if isinstance(field, list):
        return "; ".join(_value(v) for v in field)
    if isinstance(field, dict):
        if "date-parts" in field:
            return _value(field["date-parts"])
        return " ".join(str(field.get(k) or "") for k in ("given", "family", "literal", "name")).strip()
    return "" if field is None else str(field).strip()


def _entry(row: dict) -> list[str]:
    if "zoteroItemKey" in row:
        from .easyzot_adapter import paper_fields

        row = paper_fields(row)
    row = {key.casefold(): val for key, val in row.items()}
    fields = [
        row.get("doi") or row.get("identifier"), row.get("title"), row.get("authors") or row.get("author"),
        row.get("journal") or row.get("container-title") or row.get("publicationtitle"),
        row.get("published") or row.get("year") or row.get("issued") or row.get("date"),
        row.get("url"), next((row[k] for k in ("source_id", "item_key", "id", "key")
                               if row.get(k) not in (None, "")), ""),
    ]
    return [_value(f) for f in fields] + [json.dumps(row.get("source_ids", []), ensure_ascii=False)]


def _json_rows(path: Path) -> Rows:
    values = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(values, dict):
        keys = ("entries", "records", "items", "matchedItems", "candidates", "results", "papers")
        if "zoteroItemKey" in values or "doi" in values or "DOI" in values:
            values = [values]
        else:
            values = next((values[k] for k in keys if isinstance(values.get(k), list)), None)
    if not isinstance(values, list):
        raise ValueError("Expected a JSON list of papers or an entries, items, records or candidates list.")
    yield 0, COLUMNS
    for index, value in enumerate(values, 1):
        if isinstance(value, str):
            value = {"identifier": value}
        if not isinstance(value, dict):
            raise ValueError(f"Invalid paper at index {index}.")
        yield index, _entry(value)


def _ris_rows(path: Path) -> Rows:
    yield 0, COLUMNS
    fields = {}
    start, tag = 0, ""
    names = {"DO": "doi", "TI": "title", "T1": "title", "AU": "authors", "A1": "authors",
             "JO": "journal", "JF": "journal", "T2": "journal", "PY": "year", "Y1": "year",
             "ID": "id", "UR": "url"}
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            entry = re.match(r"^([A-Z0-9]{2})\s+-\s*(.*)", line)
            if not entry:
                if tag and line.startswith(" ") and line.strip():
                    fields[tag] += " " + line.strip()
                continue
            code, value = entry.groups()
            if code == "TY":
                if start:
                    raise ValueError(f"RIS record at line {start} is missing ER.")
                start, fields = number, {}
            elif code == "ER" and start:
                yield start, _entry(fields)
                start = 0
            tag = names.get(code)
            if tag == "authors":
                fields[tag] = "; ".join(filter(None, [fields.get(tag), value]))
            elif tag:
                fields.setdefault(tag, value)
    if start:
        raise ValueError(f"RIS record at line {start} is missing ER.")


def _bib_rows(path: Path) -> Rows:
    try:
        import bibtexparser
        from bibtexparser.bparser import BibTexParser
    except ImportError as exc:
        raise ValueError("Install instsci[lists] to read BibTeX or export to CSV.") from exc
    content = path.read_text(encoding="utf-8-sig")
    parser = BibTexParser(common_strings=True)
    parser.ignore_nonstandard_types = False
    try:
        entries = bibtexparser.loads(content, parser=parser).entries
    except Exception as exc:
        raise ValueError("Cannot parse BibTeX. Check braces or export to CSV.") from exc
    expected = len(re.findall(r"(?im)^\s*@(?!comment\b|string\b|preamble\b)\w+\s*[({]", content))
    if expected > len(entries):
        raise ValueError("Some BibTeX entries could not be read. Check braces or export to CSV.")
    yield 0, COLUMNS
    for n, entry in enumerate(entries, 1):
        yield n, _entry(entry)


def _excel_rows(path: Path) -> Rows:
    try:
        from defusedxml.common import DefusedXmlException
        from xml.etree.ElementTree import ParseError

        import openpyxl
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:
        raise ValueError("Install instsci[lists] to read XLSX or export to CSV.") from exc
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            sheet = book.active
            if not sheet or not hasattr(sheet, "iter_rows"):
                raise ValueError("Select the paper worksheet before saving.")
            for n, row in enumerate(sheet.iter_rows(values_only=True), 1):
                yield n, ["" if v is None else str(v) for v in row]
        finally:
            book.close()
    except (BadZipFile, InvalidFileException, DefusedXmlException, ParseError, KeyError, OSError, SyntaxError) as exc:
        raise ValueError("Cannot read XLSX. Check the workbook or export the active worksheet to CSV.") from exc


def input_rows(path: Path) -> Rows:
    suffix = path.suffix.lower()
    formats = {".json": _json_rows, ".ris": _ris_rows, ".bib": _bib_rows,
               ".bibtex": _bib_rows, ".xlsx": _excel_rows}
    if suffix in formats:
        yield from formats[suffix](path)
        return
    if suffix not in {"", ".txt", ".csv", ".tsv", ".tab", ".queue"}:
        raise ValueError("Use TXT, CSV, TSV, XLSX, RIS, BibTeX, JSON or a ScanSci .queue file.")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if suffix in {".csv", ".tsv", ".tab"}:
            reader = csv.reader(stream, delimiter="," if suffix == ".csv" else "\t", strict=True)
            for row in reader:
                yield reader.line_num, row
        elif suffix == ".queue":
            yield 0, ["identifier", "source_id"]
            for n, line in enumerate(stream, 1):
                line = line.strip()
                if line.startswith("# unresolved:"):
                    yield n, ["", line.split("\t", 1)[0]]
                elif line and not line.startswith("#"):
                    # A queue may name an untrusted channel or a signed file URL.
                    yield n, [line.split("\t", 1)[0], f"scansci:{n}"]
        else:
            for n, line in enumerate(stream, 1):
                yield n, [line.strip()]
