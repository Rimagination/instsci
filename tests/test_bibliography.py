import csv
import json

import pytest

from instsci.artifacts import write_manifest
from instsci.paper_input import read_paper_input, write_publisher_queue


def test_scansci_queue_keeps_provenance_ignores_download_routes(tmp_path):
    source = tmp_path / "papers.queue"
    source.write_text("# identifier\tchannel\toa_url\n10.1002/P\toa\thttps://example.org/?key=queue-fixture-secret\n"
                      "10.1002/p\tother\n# unresolved: book title\narXiv:2601.12211\tauto\n", encoding="utf8")
    parsed = read_paper_input(source)
    assert (parsed.total, parsed.duplicates, len(parsed.unresolved)) == (4, 1, 2)
    assert not parsed.records[0].url
    assert parsed.records[0].source_ids == ["scansci:2", "scansci:3"]
    plan = write_publisher_queue(parsed, tmp_path / "out")
    group = tmp_path / "out" / "wiley.csv"
    assert "queue-fixture-secret" not in group.read_text(encoding="utf8") + json.dumps(plan)
    assert read_paper_input(group).records == parsed.records


def test_json_csl_and_multiple_source_references(tmp_path):
    source = tmp_path / "csl.json"
    source.write_text(json.dumps([
        {"id": 0, "DOI": "10.1016/A", "title": "T", "issued": {"date-parts": [[2026]]},
         "container-title": "Journal", "author": [{"family": "Zhang", "given": "Long"}]},
        {"identifier": "10.1016/a", "source_ids": ["1", "2", "2"]},
    ]))
    record, = read_paper_input(source).records
    assert record.source_ids == ["0", "1", "2"]
    assert (record.authors, record.journal, record.published) == ("Long Zhang", "Journal", "2026")
    source.write_text('[{"doi":"10.1016/test","source_ids":"invalid"}]')
    with pytest.raises(ValueError, match="source_ids"):
        read_paper_input(source)


def test_ris_retains_unresolved_and_multiline(tmp_path):
    source = tmp_path / "x.ris"
    source.write_text("TY  - JOUR\nID  - k\nDO  - 10.1021/a\nTI  - Alpha\n     beta\n"
                      "AU  - A\nAU  - B\nPY  - 2026\nER  -\nTY  - BOOK\nTI  - missing\nER  -\n")
    result = read_paper_input(source)
    item, = result.records
    assert (item.title, item.authors, item.source_ids) == ("Alpha beta", "A; B", ["k"])
    assert result.unresolved[0]["line"] == 10
    source.write_text("TY  - JOUR\nDO  - 10.1002/b")
    with pytest.raises(ValueError, match="missing ER"):
        read_paper_input(source)


def test_bibtex_handles_nested_fields_and_keys(tmp_path):
    pytest.importorskip("bibtexparser")
    source = tmp_path / "x.bib"
    source.write_text("@article{a1,\n title={A {nested} title}, doi={10.1002/a}, year={2026}}\n")
    entry, = read_paper_input(source).records
    assert (entry.source_ids, entry.published, entry.doi) == (["a1"], "2026", "10.1002/a")
    source.write_text("@article{bad, doi={10.1002/abc\n")
    with pytest.raises(ValueError):
        read_paper_input(source)


def test_active_excel_sheet_only_no_formula_execution(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    pytest.importorskip("defusedxml")
    src = tmp_path / "x.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["10.1002/hidden"])
    sheet = book.create_sheet("papers")
    book.active = sheet
    sheet.append(["doi", "title", "year"])
    sheet.append(["10.1002/a", "=1+2", 2026])
    book.save(src)
    row, = read_paper_input(src).records
    assert (row.doi, row.title, row.published) == ("10.1002/a", "", "2026")


def test_handoff_one_receipt_per_source_with_verified_paths_only(tmp_path):
    rows = [{"doi": "10.1002/a", "verified_match": True, "source_ids": ["a1", "a2"], "title": "=1+2",
             "status": "success", "pdf_path": "good.pdf", "file_sha256": "a" * 64},
            {"doi": "10.1002/b", "source_ids": ["@test"], "status": "unverified", "pdf_path": "wrong.pdf"},
            {"doi": "10.1002/c", "reason": "institution_required", "status": "missing"}]
    write_manifest(tmp_path, rows)
    with (tmp_path / "handoff.tsv").open(encoding="utf-8-sig", newline="") as f:
        receipts = list(csv.DictReader(f, delimiter="\t"))
    assert [i["source_id"] for i in receipts] == ["a1", "a2", "'@test", ""]
    assert [i["pdf_path"] for i in receipts] == ["good.pdf", "good.pdf", "", ""]
    assert "'=1+2" in (tmp_path / "manifest.csv").read_text(encoding="utf-8-sig")
    assert json.loads((tmp_path / "manifest.json").read_text(encoding="utf8")) == rows
    assert [r.doi for r in read_paper_input(tmp_path / "missing.queue").records] == ["10.1002/b", "10.1002/c"]
    write_manifest(tmp_path, rows, supplementary_only=True)
    assert not read_paper_input(tmp_path / "missing.queue").records
    assert "good.pdf" not in (tmp_path / "handoff.tsv").read_text(encoding="utf8")
