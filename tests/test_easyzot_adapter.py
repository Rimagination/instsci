"""Offline EasyZot JSON interoperability. No library, network or write command."""

import hashlib
import json
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from instsci.artifacts import read_json, write_manifest
from instsci.cli import app
from instsci.easyzot_adapter import export_inputs
from instsci.paper_input import read_paper_input
from tests.sample_documents import article_bytes

DOI = "10.1016/j.example.2000.001"
PARENT = {"zoteroItemKey": "AAAA2222", "itemType": "journalArticle", "title": "Test title",
          "year": "2026", "firstCreator": "Example Author", "DOI": DOI, "tags": ["private"]}


def save(root, body, **kwargs):
    path = root / "complete" / "pdfs" / "article.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(body)
    row = dict(doi=DOI, source_ids=["easyzot:AAAA2222"], status="success", verified_match=True,
               file_sha256=hashlib.sha256(body).hexdigest(), pdf_path=str(path))
    write_manifest(root / "complete", [dict(row, **kwargs)])
    return path


def test_easyzot_search_to_attachment_inputs_for_two_parents(tmp_path):
    source = tmp_path / "easyzot.json"
    source.write_text(json.dumps({"limit": 10, "items": [PARENT, dict(PARENT, zoteroItemKey="BBBB3333")]}))
    parsed = read_paper_input(source)
    row, = parsed.records
    assert (row.authors, row.published, row.source_ids) == (
        "Example Author", "2026", ["easyzot:AAAA2222", "easyzot:BBBB3333"])
    assert "private" not in str(row)
    pdf = save(tmp_path, article_bytes(DOI), source_ids=row.source_ids)
    with patch("requests.sessions.Session.request", side_effect=AssertionError), \
         patch("subprocess.Popen", side_effect=AssertionError):
        result = CliRunner().invoke(app, ["export-easyzot", str(tmp_path)])
    assert result.exit_code == 0, result.output
    output = tmp_path / "complete" / "easyzot"
    assert read_json(output / "index.json")["counts"] == {"preview": 2}
    for key in ("AAAA2222", "BBBB3333"):
        assert read_json(output / (key + ".json")) == {"zoteroItemKey": key, "filePath": str(pdf)}
    with pytest.raises(FileExistsError):
        export_inputs(tmp_path)


@pytest.mark.parametrize("container", [None, "matchedItems"])
def test_easyzot_get_and_find_by_dois_do_not_ingest_notes_or_attachment_paths(tmp_path, container):
    source = tmp_path / "detail.json"
    data = dict(PARENT, item={"key": "AAAA2222", "publicationTitle": "Journal", "url": "file:///private"},
                attachmentKeys=["ZZZZ7777"], noteKeys=["NNNN6666"])
    source.write_text(json.dumps({container: [data]} if container else data))
    item, = read_paper_input(source).records
    assert item.journal == "Journal" and not item.url
    assert "ZZZZ" not in str(item) and "NNNN" not in str(item)


@pytest.mark.parametrize("issue", ["wrong", "preprint", "tampered", "outside", "unverified", "no_hash", "title_only"])
def test_never_expose_uncertain_pdf_as_import_input(tmp_path, issue):
    body = article_bytes(DOI)
    kwargs = {}
    if issue == "wrong":
        body = article_bytes("10.5555/wrong")
    if issue == "preprint":
        body = article_bytes(DOI, "This preprint")
    if issue == "title_only":
        body = article_bytes("", "Study of rare volcanic glass")
        kwargs["title"] = "Study of rare volcanic glass"
    if issue == "unverified":
        kwargs["verified_match"] = False
    if issue == "no_hash":
        kwargs["file_sha256"] = ""
    if issue == "outside":
        outside = tmp_path / "outside.pdf"
        outside.write_bytes(body)
        kwargs["pdf_path"] = str(outside)
    path = save(tmp_path, body, **kwargs)
    if issue == "tampered":
        path.write_bytes(article_bytes(DOI, "Another title"))
    result = export_inputs(tmp_path)
    assert result["counts"] == {"review": 1}
    assert "pdf_path" not in str(result) and "filePath" not in str(result)
    assert not (tmp_path / "complete/easyzot/AAAA2222.json").exists()


def test_plain_csl_id_is_never_assumed_to_be_an_easyzot_key(tmp_path):
    save(tmp_path, article_bytes(DOI), source_ids=["AAAA2222"])
    with pytest.raises(ValueError, match="No EasyZot"):
        export_inputs(tmp_path)
    assert not (tmp_path / "complete/easyzot").exists()


def test_invalid_and_duplicate_keys_are_rejected(tmp_path):
    source = tmp_path / "papers.json"
    source.write_text(json.dumps([dict(PARENT, zoteroItemKey="../other")]))
    with pytest.raises(ValueError, match="zoteroItemKey"):
        read_paper_input(source)
    save(tmp_path, article_bytes(DOI), source_ids=["easyzot:AAAA2222", "easyzot:AAAA2222"])
    with pytest.raises(ValueError, match="ambiguous"):
        export_inputs(tmp_path)
