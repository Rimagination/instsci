from datetime import datetime
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from instsci import cooldowns, job_store, session_broker as broker
from instsci.artifacts import read_json
from instsci.cli import app
from instsci.config import Config
from instsci.publisher_batch import DownloadResult, PaperRecord, PublisherBatchDownloader
from instsci.publisher_workflow import execute_job
from instsci.routing import plan_routes
from tests.test_checkpoints import capture


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    config = Config(chrome_profile_dir=str(tmp_path / "profile"), cache_dir=str(tmp_path / "cache"),
                    browser_backend="chrome")
    monkeypatch.setattr(Config, "load", lambda: config)
    monkeypatch.setattr(broker, "BROKER_ROOT", tmp_path / "brokers")
    monkeypatch.setattr(job_store, "JOBS_ROOT", tmp_path / "jobs")
    monkeypatch.setattr(broker, "pid_is_running", lambda _: True)
    return config


def register(cfg, owner="acs"):
    state = broker.BrokerState(
        owner, cfg.chrome_profile_dir, 123, str(broker.broker_dir(owner) / "queue"),
        datetime.now().isoformat(), 600, backend="patchright",
        scope=broker.session_scope(cfg, "", "patchright"),
    )
    broker.write_broker_state(state)
    return state


def test_mixed_detached_cli_through_real_queue(cfg, tmp_path):
    register(cfg)
    target = tmp_path / "batch"
    source = tmp_path / "queue.csv"
    source.write_text("doi,source_id\n10.1021/a,one\n10.1111/b,two\n10.1021/c,three\n"
                      "10.1021/A,four\n10.9876/d,five\n", encoding="utf-8")
    with patch("instsci.routing.requests.get", side_effect=AssertionError):
        result = CliRunner().invoke(app, ["papers", str(source), "--no-resolve", "--detach", "-o", str(target)])
    assert result.exit_code == 0, result.output
    job, = job_store.list_jobs()
    assert job["publisher"] == "auto" and job["record_count"] == 4
    assert read_json(Path(job["queue_job_path"]))["publisher"] == "auto"
    context = MagicMock()
    calls = []

    def save(runner, ctx, record, directory):
        assert ctx is context
        calls.append((runner.profile.name, record.doi))
        broker.broker_stop_path("acs").touch()
        return capture(ctx, record, directory)

    with patch.object(PublisherBatchDownloader, "fetch_one", save), \
         patch.object(PublisherBatchDownloader, "_launch_context", return_value=context) as browser, \
         patch("instsci.cli.time.sleep"):
        result = CliRunner().invoke(app, ["session-broker-run", "-p", "acs", "--ttl", "2",
                                            "--browser-backend", "chrome"])
    assert result.exit_code == 0, result.output
    assert browser.call_count == 1
    assert calls == [("ACS", "10.1021/a"), ("ACS", "10.1021/c"), ("Wiley", "10.1111/b")]
    assert broker.load_broker_state("acs")["verified_publishers"] == ["acs", "wiley"]
    job = job_store.refresh_job(job)
    assert job["status"] == "needs_attention"
    assert job["summary"]["verified_match"] == 3
    rows = read_json(target / "complete/manifest.json")
    assert [r["doi"] for r in rows] == ["10.1021/a", "10.1111/b", "10.1021/c", "10.9876/d"]
    assert rows[0]["source_ids"] == ["one", "four"]
    assert rows[-1]["reason"] == "unknown_publisher"
    assert len(list((target / "complete/pdfs").glob("*.pdf"))) == 3
    assert job_store.retry_records(job) == [job["records"][-1]]


def test_partial_group_throttle_and_cumulative_resume(cfg, tmp_path, monkeypatch):
    clock = [1000.]
    monkeypatch.setattr(cooldowns.time, "time", lambda: clock[0])
    records = [{"doi": "10.1021/a"}, {"doi": "10.1111/b"}, {"doi": "10.1021/c"}]
    job = {"records": records, "publisher": "auto", "output_dir": str(tmp_path / "original")}

    def run(ctx, record, directory):
        if record.doi == "10.1021/a":
            return DownloadResult(doi=record.doi, status="failed", reason="rate_limited", retry_after=60)
        return capture(ctx, record, directory)

    with patch.object(PublisherBatchDownloader, "fetch_one", side_effect=run) as fetch:
        summary = execute_job(cfg, job, object())
    assert fetch.call_count == 2
    assert summary["verified_match"] == 1 and summary["groups"]["acs"]["cooldown_seconds"] == 60
    assert job_store.retry_records(job, transient_only=True) == [records[0], records[-1]]
    resume = dict(job, records=[records[0], records[-1]], all_records=records,
                  output_dir=str(tmp_path / "new"), resume_from=job["output_dir"])
    with patch.object(PublisherBatchDownloader, "fetch_one", side_effect=AssertionError):
        summary = execute_job(cfg, resume, object())
    assert summary["recovered"] == 1 and summary["missing"] == 2
    clock[0] += 61
    with patch.object(PublisherBatchDownloader, "fetch_one", side_effect=capture) as fetch:
        summary = execute_job(cfg, resume, object())
    assert fetch.call_count == 2
    assert summary["verified_match"] == 3 and summary["recovered"] == 1
    assert summary["new_verified"] == 2


def test_only_unknown_is_reported_without_browser(cfg, tmp_path):
    source = tmp_path / "in.txt"
    source.write_text("10.99999/inconclusive")
    with patch("instsci.cli._ensure_session_broker", side_effect=AssertionError):
        result = CliRunner().invoke(app, ["papers", str(source), "--no-resolve", "-o", str(tmp_path)])
    assert result.exit_code == 2
    assert read_json(tmp_path / "summary.json")["unknown_publisher"] == 1


def test_landing_hints_never_trigger_arbitrary_navigation():
    records = [PaperRecord("10.9999/u", url="http://localhost/link.springer.com"),
               PaperRecord("10.1021/p", url="https://onlinelibrary.wiley.com/doi/10.1021/p"),
               PaperRecord("10.1111/x")]
    with patch("instsci.routing.requests.get") as get:
        response = get.return_value.__enter__.return_value
        response.is_redirect = True
        response.headers = {"Location": "https://onlinelibrary.wiley.com/doi/10.9999/u"}
        assert plan_routes(records) == {"10.9999/u": "unknown", "10.1021/p": "acs", "10.1111/x": "wiley"}
        assert set(plan_routes(records, "springer", resolve=True).values()) == {"springer"}
        get.assert_not_called()
        assert set(plan_routes(records, resolve=True).values()) == {"wiley"}
        assert get.call_count == 2
        for call in get.call_args_list:
            assert call.args[0].startswith("https://doi.org/") and not call.kwargs["allow_redirects"]
        response.headers = {"Location": "https://example.com/?link.springer.com"}
        assert plan_routes(records[:1], resolve=True)["10.9999/u"] == "unknown"


def test_synchronous_cli_registers_a_job_before_wait(cfg, tmp_path):
    register(cfg)
    source = tmp_path / "in.txt"
    source.write_text("10.1021/a\n10.1111/b")
    with patch.object(broker, "wait_for_broker_job", return_value={"missing": 0, "success": 2}):
        result = CliRunner().invoke(app, ["papers", str(source), "-o", str(tmp_path / "sync")])
    assert result.exit_code == 0, result.output
    job, = job_store.list_jobs()
    assert job["id"] in result.output
    assert job["routes"] == {"10.1021/a": "acs", "10.1111/b": "wiley"}

def test_resume_unresolved_only_needs_route_and_new_institution_is_explicit(cfg, tmp_path):
    doi = "10.9999/unknown"
    record = {"doi": doi}
    prior = {"id": "old", "output_dir": str(tmp_path / "prev"), "status": "needs_attention",
             "publisher": "auto", "broker_publisher": "acs--ego-lite-abcd1234abcd", "records": [record],
             "institution_aliases": ["Old Institution"], "routes": {doi: "unknown"}}
    job_store.save_job(prior)
    with patch("instsci.cli._ensure_session_broker", side_effect=AssertionError):
        result = CliRunner().invoke(app, ["jobs", "resume", "old"])
    assert result.exit_code == 2 and "--unknown-publisher" in result.output
    with patch("instsci.cli._ensure_session_broker", return_value=True), \
         patch("instsci.cli._enqueue_papers_job", return_value={"id": "new", "output_dir": "out"}) as enqueue:
        result = CliRunner().invoke(app, ["jobs", "resume", "old", "--unknown-publisher", "wiley",
                                           "--institution", "New University"])
    assert result.exit_code == 0, result.output
    options = enqueue.call_args.kwargs
    assert options["institution_aliases"] == ("New University",)
    assert options["routes"] == {doi: "wiley"}
    assert options["profile"].name == "Wiley"

def test_last_checkpoint_after_two_crashes_rebuilds_without_browser(cfg, tmp_path):
    from instsci.checkpoints import checkpoint
    from tests.sample_documents import article_bytes

    records = [{"doi": "10.1021/one"}, {"doi": "10.1111/two"}, {"doi": "10.1021/three"}]
    roots = [tmp_path / name for name in ("first", "second", "third")]
    for i, root in enumerate(roots):
        root.mkdir()
        pdf = root / "saved.pdf"
        pdf.write_bytes(article_bytes(records[i]["doi"]))
        checkpoint(root, dict(records[i], status="success", verified_match=True, pdf_path=str(pdf)))
        job_store.save_job({"id": root.name, "output_dir": str(root), "publisher": "auto",
                            "routes": {"10.1021/one": "acs", "10.1111/two": "wiley", "10.1021/three": "acs"},
                            "record_count": 3, "records": records, "status": "stalled", "broker_publisher": "acs",
                            "parent_job_id": roots[i-1].name if i else "",
                            "resume_from": str(roots[i-1]) if i else ""})
        assert job_store.retry_records(job_store.load_job(root.name)) == records[i+1:]
    with patch("instsci.cli._ensure_session_broker", side_effect=AssertionError), \
         patch.object(PublisherBatchDownloader, "_launch_context", side_effect=AssertionError), \
         patch.object(PublisherBatchDownloader, "fetch_one", side_effect=AssertionError):
        result = CliRunner().invoke(app, ["jobs", "resume", "third", "-o", str(tmp_path / "delivery")])
    assert result.exit_code == 0, result.output
    saved = read_json(tmp_path / "delivery/complete/manifest.json")
    assert [row["doi"] for row in saved] == [r["doi"] for r in records]
    assert all(row["verified_match"] and row["recovered"] for row in saved)
    job, = [j for j in job_store.list_jobs() if j.get("parent_job_id") == "third"]
    assert job_store.refresh_job(job)["status"] == "completed"
