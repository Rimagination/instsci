from pathlib import Path

import pytest

from instsci.artifacts import read_json
from instsci.config import Config
from instsci.document_identity import identify_document
from instsci.fetcher import PaperFetcher
from instsci.models import Paper
from instsci.publisher_batch import DownloadResult, PaperRecord, PublisherBatchDownloader
from tests.sample_documents import article_bytes

DOI = "10.5555/demo.123"
TITLE = "Regional trends in freshwater nutrient transport"


@pytest.mark.parametrize("text, expected", [
    ("Article DOI https://doi.org/10.5555/DEMO.123.", True),
    ("DOI: 10.5555/demo.1234", False),
    ("DOI: 10.5555/demo.123.v2", False),
    ("Other paper\nReferences\n[2] " + DOI, False),
    ("Other paper\nBibliography\n" + TITLE, False),
    ("Different article\nIn our analysis we follow " + DOI, False),
    ("Different article\nSee also https://doi.org/" + DOI, False),
    ("Different article\nData available at https://doi.org/" + DOI, False),
    ("Different article\nIntroduction\nDOI: " + DOI, False),
    ("Different article\nReferences and notes\nDOI: " + DOI, False),
    ("Different article\n[14] A. Author, 2024. DOI: " + DOI, False),
    ("Different article\nMethods\n" + TITLE, False),
    ("Different article\n参考文献 [1] DOI: " + DOI, False),
    ("Other paper\nRegional trends in freshwater availability", False),
    ("Other paper\nIn our work we addressed " + TITLE + " issues", False),
    ("Other paper\n" + "Body " * 1500 + DOI, False),
    (TITLE + "\nDOI: 10.5555/different\n" + DOI, False),
    ("Electronic supporting information\n" + TITLE + "\n" + DOI, False),
    ("Supplementary Materials\nDOI: " + DOI, False),
    ("Regional trends in freshwater\nnutrient transport\nA. Author", True),
    ("", False),
])
def test_oa_and_publisher_agree_on_identity(text, expected):
    assert PublisherBatchDownloader._text_matches_record(text, PaperRecord(DOI, TITLE)) == expected
    assert PaperFetcher._oa_text_matches(text, Paper(doi=DOI, title=TITLE)) == expected


def test_version_metadata_and_non_latin_title():
    check = identify_document("Accepted manuscript\n淡水水体中营养盐通量变化\n王明\n水环境学报 2025",
                              DOI, "淡水水体中营养盐通量变化", authors="王明", journal="水环境学报",
                              published="2025-02-02")
    assert check.verified and check.reason == "header_title"
    assert check.version == "accepted_manuscript"
    assert set(check.corroboration) == {"year", "author", "journal"}
    assert identify_document("This preprint\n" + TITLE, DOI, TITLE).version == "preprint"
    assert identify_document("", DOI).reason == "no_text"


def test_doi_keeps_balanced_parentheses():
    assert identify_document("DOI: (10.5555/a(b)).", "10.5555/a(b)").verified
    assert not identify_document("DOI: 10.5555/a(b)extra", "10.5555/a(b)").verified


def test_wrong_file_is_kept_separately_and_not_counted(tmp_path):
    downloader = PublisherBatchDownloader(Config())
    path = tmp_path / "wrong.pdf"
    data = article_bytes("10.5555/other", TITLE)
    path.write_bytes(data)
    result = DownloadResult(DOI, "success", pdf_path=str(path), verified_match=True)
    summary = downloader._write_complete_artifacts([PaperRecord(DOI, TITLE)], [result], tmp_path)
    assert summary["success"] == 0 and summary["unverified"] == 1
    item = read_json(tmp_path / "complete" / "manifest.json")[0]
    assert item["verification"] == item["reason"] == "conflicting_doi"
    assert Path(item["pdf_path"]).parent.name == "review"
    assert Path(item["pdf_path"]).read_bytes() == data
    assert not list(Path(summary["pdf_dir"]).glob("*.pdf"))

def test_doi_at_window_boundary_cannot_downgrade_to_title_match():
    intro = (TITLE + "\n").ljust(5000 - len(DOI))
    assert not identify_document(intro + DOI + "4", DOI, TITLE).verified


@pytest.mark.parametrize("problem,reason", [("partial", "incomplete_pdf"), ("edited", "file_changed")])
def test_truncated_or_changed_files_are_for_review_only(tmp_path, problem, reason):
    import hashlib

    downloader = PublisherBatchDownloader(Config())
    path = tmp_path / "article.pdf"
    body = article_bytes(DOI)
    data = body[:-20] if problem == "partial" else article_bytes(DOI, "Other contents")
    path.write_bytes(data)
    result = DownloadResult(DOI, "success", pdf_path=str(path), verified_match=True,
                            file_sha256=hashlib.sha256(data if problem == "partial" else body).hexdigest())
    summary = downloader._write_complete_artifacts([PaperRecord(DOI, TITLE)], [result], tmp_path)
    assert summary["unverified"] == 1 and summary["success"] == 0
    item = read_json(tmp_path / "complete/manifest.json")[0]
    assert item["reason"] == reason
    assert Path(item["pdf_path"]).parent.name == "review"
