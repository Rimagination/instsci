import asyncio
from http.client import HTTPConnection
import json
from pathlib import Path
import re
from threading import Thread

import pytest
from typer.testing import CliRunner

from instsci import job_store, progress, session_broker
from instsci.artifacts import write_json
from instsci.cli import app
from instsci.config import Config
from instsci.dashboard import dashboard_server
from instsci.job_control import JobControl


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    obj = Config(chrome_profile_dir=str(tmp_path / "private-profile"), cache_dir=str(tmp_path / "cache"),
                 browser_backend="chrome", school="Private School", library_resolver="https://library.example/link",
                 elsevier_api_key="private-api-key", proxy_url="socks5://username:secret@localhost")
    monkeypatch.setattr(job_store, "JOBS_ROOT", tmp_path / "jobs")
    monkeypatch.setattr(session_broker, "BROKER_ROOT", tmp_path / "brokers")
    monkeypatch.setattr(job_store, "broker_is_running", lambda _: True)
    monkeypatch.setattr(Config, "load", lambda: obj)
    monkeypatch.setattr(progress, "_system_proxy", lambda: True)
    monkeypatch.setenv("HTTPS_PROXY", "http://localhost:1234/secret")
    queue = tmp_path / "queue/001.json"
    write_json(queue, {"started_at": "now"})
    control = JobControl(queue, backend="ego-lite", network="direct")
    control.stage("article", publisher="acs", doi="10.1021/a")
    control.poll(type("Page", (), {"url": "https://idp.example/sso?token=secret"}), "institution_login")
    records = [{"doi": "10.1021/a", "url": "https://example.org/?token=secret"}, {"doi": "10.1021/b"}]
    job_store.save_job({"id": "demo", "status": "queued", "records": records, "record_count": 2,
                        "queue_job_path": str(queue), "broker_job_id": "001", "output_dir": str(tmp_path),
                        "publisher": "acs", "command": "--cdp-url secret", "institution": obj.school})
    write_json(tmp_path / "primary/summary_partial.json", {"results": [
        {"doi": records[1]["doi"], "status": "failed", "reason": "TimeoutError: secret", "events": ["secret"]},
    ]})
    return obj


def test_doctor_cli_and_mcp_share_redacted_evidence(cfg):
    from instsci.mcp_server import get_download_progress

    result = CliRunner().invoke(app, ["doctor", "--job", "demo", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["planned_route"] == "direct" and report["campus_access"] == "not_measured"
    assert report["system_proxy"] and report["environment_proxy"]
    activity = report["activity"]
    assert activity["counts"] == {"active": 1, "missing": 1}
    assert "info%3Adoi%2F10.1021%2Fb" in activity["papers"][1]["library"]
    mcp = asyncio.run(get_download_progress("demo"))
    assert json.loads(mcp)["papers"] == activity["papers"]
    for secret in ("secret", "private-profile", "private-api-key", "Private School", "username"):
        assert secret not in mcp and secret not in result.output


@pytest.mark.parametrize("url", ["http://example.org", "https://u:p@example.org", "javascript:alert(1)",
                                  "https://example.org/?token=secret", "https://example.org/#params"])
def test_library_link_rejects_inappropriate_bases(url):
    assert not progress.library_url(url, "10.1021/abc")


def test_loopback_server_rejects_cross_origin_and_invalid_controls(cfg):
    with dashboard_server(cfg) as server:
        assert server.server_address[0] == "127.0.0.1"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def fetch(path, headers=None, payload=None):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            conn.request("GET" if payload is None else "POST", path,
                         body=json.dumps(payload) if payload else None, headers=headers or {})
            response = conn.getresponse()
            data = response.read().decode()
            assert response.getheader("Cache-Control") == "no-store"
            conn.close()
            return response.status, data

        try:
            status, html = fetch("/")
            assert status == 200 and "secret" not in html
            token = re.search(r'name="instsci" content="([^"]+)"', html)[1]
            good = {"X-InstSci": token, "Content-Type": "application/json"}
            assert fetch("/", {"Host": "evil.test"})[0] == 403
            assert fetch("/api/progress")[0] == 403
            status, data = fetch("/api/progress", good)
            assert status == 200 and "secret" not in data
            live = json.loads(data)["jobs"][0]["progress"]
            assert live["host"] == "idp.example" and live["stage"] == "institution_login"
            payload = {"job": "demo", "action": "focus", "wait_id": live["wait_id"]}
            assert fetch("/api/control", {**good, "Origin": "https://evil.test"}, payload)[0] == 403
            assert fetch("/api/control", good, dict(payload, job="../job"))[0] == 409
            assert fetch("/api/control", good, dict(payload, wait_id="stale"))[0] == 409
            assert fetch("/api/control", good, dict(payload, action="open"))[0] == 400
            assert fetch("/api/control", good, payload)[0] == 200
            assert fetch("/../config.json")[0] == 404
        finally:
            server.shutdown()
            thread.join(timeout=2)
