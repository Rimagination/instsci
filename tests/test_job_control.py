from unittest.mock import MagicMock, patch

import pytest

from instsci import job_control, job_store
from instsci.artifacts import write_json
from instsci.config import Config
from instsci.publisher_batch import DownloadResult, PublisherBatchDownloader


@pytest.fixture
def queued(tmp_path, monkeypatch):
    monkeypatch.setattr(job_store, "JOBS_ROOT", tmp_path / "jobs")
    monkeypatch.setattr(job_store, "broker_is_running", lambda _: True)
    queue = tmp_path / "queue/job123.json"
    write_json(queue, {"started_at": "now", "id": "job123"})
    job = {"id": "test", "queue_job_path": str(queue), "broker_job_id": "job123",
           "broker_publisher": "acs", "status": "running", "output_dir": str(tmp_path / "out")}
    job_store.save_job(job)
    control = job_control.JobControl(queue, backend="ego-lite", network="direct")
    control.stage("article", publisher="acs", doi="10.1021/test")
    return queue, control


def test_focus_and_skip_apply_to_only_one_interactive_wait(queued):
    queue, control = queued
    page = MagicMock(url="https://files.example.test/a.pdf?token=secret")
    control.poll(page, "file_challenge")
    job = job_store.refresh_job(job_store.load_job("test"))
    assert job["status"] == "waiting" and job["progress"]["host"] == "files.example.test"
    assert "secret" not in str(job)
    job_store.control_job("test", "focus")
    assert control.poll(page, "file_challenge")[0] == ""
    page.bring_to_front.assert_called_once()
    job_store.control_job("test", "skip")
    control.stage("article", publisher="wiley", doi="10.1111/next")
    assert control.poll(page, "article_challenge")[0] == ""
    with pytest.raises(ValueError, match="changed"):
        job_store.control_job("test", "skip", wait_id=job["progress"]["wait_id"])
    job_store.control_job("test", "skip")
    assert control.poll(page, "article_challenge")[0] == "user_skipped"
    assert not page.goto.called and not page.reload.called and not page.click.called


def test_pause_preserves_window_and_extends_wait(queued):
    queue, control = queued
    page = MagicMock(url="https://idp.example.test/login")
    control.poll(page, "institution_login")
    assert job_store.control_job("test", "pause")["status"] == "pausing"

    def resume(ms):
        assert job_store.refresh_job(job_store.load_job("test"))["status"] == "paused"
        job_store.control_job("test", "continue")

    page.wait_for_timeout.side_effect = resume
    with patch("instsci.job_control.time.monotonic", side_effect=[20.0, 30.0]):
        reason, extension = control.poll(page, "institution_login")
    assert not reason and extension == 10
    assert not page.close.called and not page.reload.called
    job_store.control_job("test", "cancel")
    assert control.poll()[0] == "canceled"
    assert queue.exists()  # The broker owns the queue entry.


def test_skip_interrupts_file_wait_without_touching_verification_ui(queued):
    _, control = queued
    control.stage("file")
    runner = PublisherBatchDownloader(Config(), control=control, login_timeout_sec=90)
    page = MagicMock(url="https://files.example.com/download")
    page.is_closed.return_value = False
    page.wait_for_timeout.side_effect = lambda _: job_store.control_job("test", "skip")
    result = DownloadResult(doi="10.1021/test", status="failed")
    with patch.object(runner, "_is_challenge_page", return_value=True), \
         patch.object(runner, "_notify_manual_challenge"):
        assert not runner._wait_for_challenge(page, result)
    assert result.waiting_stage == "file_challenge" and result.reason == "user_skipped"
    assert not page.click.called and not page.reload.called


def test_dead_broker_can_be_retired_before_restart(queued, monkeypatch):
    queue, control = queued
    monkeypatch.setattr(job_store, "broker_is_running", lambda _: False)
    job = job_store.refresh_job(job_store.load_job("test"))
    assert job["status"] == "stalled"
    job_store.retire_stalled(job)
    assert queue.is_file() and control.canceled

def test_new_page_at_same_host_cannot_inherit_skip_or_wait_clock(queued):
    queue, control = queued
    old = MagicMock(url="https://idp.example/login")
    new = MagicMock(url=old.url)
    with patch("instsci.job_control.time.time", return_value=100):
        control.poll(old, "institution_login")
        job_store.control_job("test", "skip")
        first = job_control.progress(queue)
    with patch("instsci.job_control.time.time", return_value=110):
        assert control.poll(new, "institution_login")[0] == ""
        control.poll(new, "institution_login")
    after = job_control.progress(queue)
    assert after["wait_id"] != first["wait_id"]
    assert (first["wait_started_at"], after["wait_started_at"], after["manual_waits"]) == (100, 110, 2)
    control.stage("file")
    assert not job_control.progress(queue)["wait_started_at"]

def test_sync_client_does_not_timeout_while_broker_job_is_paused(queued):
    from instsci import session_broker

    queue, _ = queued
    done = queue.with_name(queue.stem + ".done.json")
    job_control.request(queue, "pause")
    ticks = []

    def tick(_):
        ticks.append(True)
        if len(ticks) == 2:
            job_control.request(queue, "continue")
        elif len(ticks) == 3:
            write_json(done, {"success": 1})

    with patch.object(session_broker, "broker_is_running", return_value=True), \
         patch.object(session_broker.time, "sleep", side_effect=tick), \
         patch.object(session_broker.time, "monotonic", side_effect=[0, 31, 62, 63]):
        assert session_broker.wait_for_broker_job(
            publisher="acs", job_id="job123", done_path=done, timeout_seconds=1,
        ) == {"success": 1}
