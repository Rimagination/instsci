"""Local crash and integrity tests. Never contact a publisher."""

import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest

from instsci import job_store
from instsci.artifacts import read_json, write_json
from instsci.checkpoints import checkpoint, outcomes
from instsci.config import Config
from instsci.publisher_batch import DownloadResult, PaperRecord, PublisherBatchDownloader, safe_name
from tests.sample_documents import article_bytes


def capture(context, record, run_dir):
    pdf = run_dir / (safe_name(record.doi) + ".pdf")
    pdf.write_bytes(article_bytes(record.doi))
    return DownloadResult(doi=record.doi, status="success", verified_match=True, pdf_path=str(pdf),
                          file_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest())


def test_restart_after_checkpoint_without_manifest(tmp_path):
    records = [PaperRecord("10.1021/done"), PaperRecord("10.1021/todo")]
    runner = PublisherBatchDownloader(Config(cache_dir=str(tmp_path / "cache")))
    with patch.object(runner, "fetch_one", side_effect=capture), \
         patch.object(runner, "_write_results", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        runner.run_records_with_context(object(), records, tmp_path)
    assert not (tmp_path / "complete" / "manifest.json").exists()
    assert set(outcomes(tmp_path)) == {"10.1021/done"}
    payload = {"records": [r.payload() for r in records], "output_dir": str(tmp_path)}
    assert job_store.retry_records(payload) == [records[1].payload()]
    with patch.object(runner, "fetch_one", side_effect=capture) as fetch:
        summary = runner.run_records_with_context(object(), records, tmp_path)
    assert [args.args[1].doi for args in fetch.call_args_list] == ["10.1021/todo"]
    assert (summary["verified_match"], summary["recovered"]) == (2, 1)
    with patch.object(runner, "_launch_context", side_effect=AssertionError):
        assert runner.run_records(records, tmp_path)["recovered"] == 2
    assert job_store.retry_records(payload) == []


@pytest.mark.parametrize("shape", ["array", "object", "manifest"])
@pytest.mark.parametrize("issue", ["none", "wrong", "hash", "missing", "empty", "no_path", "truncated"])
def test_verify_legacy_artifacts(tmp_path, shape, issue):
    doi = "10.1021/done"
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(article_bytes("10.1021/other" if issue == "wrong" else doi))
    row = dict(status="success", doi=doi, verified_match=True, pdf_path=str(pdf))
    if issue == "hash":
        row["file_sha256"] = "0" * 64
    if issue == "missing":
        pdf.unlink()
    if issue == "no_path":
        del row["pdf_path"]
    if issue == "empty":
        pdf.write_bytes(b"")
    if issue == "truncated":
        pdf.write_bytes(pdf.read_bytes()[:-40])
    path = tmp_path / ("complete/manifest.json" if shape == "manifest" else "primary/summary_partial.json")
    write_json(path, {"results": [row]} if shape == "object" else [row])
    job = dict(output_dir=str(tmp_path), records=[{"doi": doi}, {"doi": "10.1021/todo"}])
    assert job_store.retry_records(job) == job["records"][1 if issue == "none" else 0:]


def test_cumulative_resume_with_filters_and_repeated_jobs(tmp_path):
    records = [PaperRecord(f"10.1021/{k}") for k in ("original", "network", "login")]
    old = tmp_path / "previous"
    old.mkdir()
    pdf = old / "original.pdf"
    pdf.write_bytes(article_bytes(records[0].doi))
    checkpoint(old, dict(doi=records[0].doi, status="success", verified_match=True, pdf_path=str(pdf)))
    checkpoint(old, dict(doi=records[1].doi, status="failed", reason="navigation_error"))
    checkpoint(old, dict(doi=records[2].doi, status="failed", reason="sso_required"))
    runner = PublisherBatchDownloader(Config(cache_dir=str(tmp_path / "cache")))
    with patch.object(runner, "fetch_one", side_effect=capture) as fetch:
        for i, rec in enumerate(records[1:], 1):
            root = tmp_path / f"resume{i}"
            summary = runner.run_records_with_context(object(), records, root, resume_from=old,
                                                       selected_dois={rec.doi})
            assert fetch.call_count == i
            assert (summary["recovered"], summary["verified_match"]) == (i, i + 1)
            rows = read_json(root / "complete/manifest.json")
            assert [r["doi"] for r in rows] == [r.doi for r in records]
            assert all(root in Path(r["pdf_path"]).parents for r in rows if r["verified_match"])
            if i == 1:
                assert rows[-1]["reason"] == "sso_required"
            old = root


def test_job_path_does_not_escape_registry():
    with pytest.raises(FileNotFoundError):
        job_store.job_path("../other")


def test_safe_name_is_unambiguous():
    assert safe_name("10.1021/a/b") != safe_name("10.1021/a_b")
    assert len(safe_name("10.1021/" + "a" * 500)) < 140

def test_newer_mixed_group_checkpoint_overrules_old_parent_per_doi(tmp_path):
    import os
    doi = "10.1021/new"
    parent = tmp_path / "complete" / "manifest.json"
    write_json(parent, [{"doi": doi, "status": "missing"}, {"doi": "10.1002/other", "status": "missing"}])
    os.utime(parent, (1, 1))
    group = tmp_path / "publishers" / "acs"
    group.mkdir(parents=True)
    pdf = group / "paper.pdf"
    pdf.write_bytes(article_bytes(doi))
    checkpoint(group, dict(doi=doi, status="success", verified_match=True, pdf_path=str(pdf)))
    assert len(outcomes(tmp_path)) == 2
    assert list(outcomes(tmp_path, dois=[doi])) == [doi]
    assert not job_store.retry_records(dict(output_dir=str(tmp_path), records=[{"doi": doi}]))


def test_foreign_files_cannot_satisfy_recovery(tmp_path):
    doi = "10.1021/test"
    root = tmp_path / "run"
    pdf = tmp_path / "outside.pdf"
    pdf.write_bytes(article_bytes(doi))
    checkpoint(root, dict(doi=doi, status="success", verified_match=True, pdf_path=str(pdf)))
    assert job_store.retry_records(dict(output_dir=str(root), records=[{"doi": doi}])) == [{"doi": doi}]

def test_transient_only_resume_preserves_unchanged_review_file(tmp_path):
    previous = tmp_path / "previous"
    previous.mkdir()
    record = PaperRecord("10.1021/review")
    path = previous / "wrong.pdf"
    path.write_bytes(article_bytes("10.1021/other"))
    checkpoint(previous, dict(doi=record.doi, status="unverified", reason="conflicting_doi",
                              pdf_path=str(path), file_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    root = tmp_path / "resumed"
    runner = PublisherBatchDownloader(Config(cache_dir=str(tmp_path / "cache")))
    with patch.object(runner, "fetch_one", side_effect=capture) as fetch:
        summary = runner.run_records_with_context(object(), [record, PaperRecord("10.1021/other")], root,
                                                   resume_from=previous, selected_dois={"10.1021/other"})
    assert fetch.call_count == 1
    assert (summary["verified_match"], summary["unverified"], summary["missing"]) == (1, 1, 0)
    reviewed = read_json(root / "complete/manifest.json")[0]
    assert reviewed["reason"] == "conflicting_doi" and not reviewed["verified_match"]
    assert Path(reviewed["pdf_path"]).parent == root / "complete/review"
