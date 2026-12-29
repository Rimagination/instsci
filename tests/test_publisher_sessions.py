"""Regression coverage for the visible publisher workflow. No network or real login."""
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from instsci import browser_backend, session_broker as broker
from instsci.cli import _apply_browser_flags, _broker_key_for_profile, app
from instsci.config import Config
from instsci.publisher_batch import DownloadResult, MIN_PDF_BYTES, PaperRecord, PublisherBatchDownloader
from instsci.publisher_pdf_router import belongs_to_current_article
from instsci.publisher_profiles import ACS_PROFILE, ELSEVIER_PROFILE, IEEE_PROFILE, SCIENCE_PROFILE, WILEY_PROFILE


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(broker, "BROKER_ROOT", tmp_path / "sessions")
    monkeypatch.setattr(broker, "pid_is_running", lambda pid: True)
    return Config(chrome_profile_dir=str(tmp_path / "profile"), cache_dir=str(tmp_path / "cache"),
                  browser_backend="chrome")


def register(cfg, owner, engine, verified=()):
    state = broker.BrokerState(
        owner, cfg.chrome_profile_dir, 123, str(broker.broker_dir(owner) / "queue"),
        datetime.now().isoformat(), 1800, backend=engine,
        scope=broker.session_scope(cfg, "Example University", engine),
        verified_publishers=list(verified),
    )
    broker.write_broker_state(state)
    return state


def test_default_stays_on_ego_even_if_chrome_previously_succeeded(cfg, monkeypatch):
    monkeypatch.setattr(browser_backend, "is_available", lambda *a: True)
    cfg.browser_backend = "auto"
    school = "Example University"
    register(cfg, "acs", "ego-lite", ["wiley"])
    register(cfg, "science", "patchright", ["wiley", "elsevier"])
    assert broker.select_broker("wiley", cfg, school) == "acs"
    assert broker.select_broker("elsevier", cfg, school) == "acs"
    cfg.browser_backend = "chrome"
    assert broker.select_broker("elsevier", cfg, school) == "science"
    assert broker.select_broker("wiley", cfg, school.lower()) == "science"
    with pytest.raises(ValueError, match="identity"):
        broker.select_broker("wiley", cfg, "Other University")
    cfg.chrome_profile_dir += "-separate"
    assert broker.select_broker("wiley", cfg, school) == "wiley"


def test_ego_session_matches_real_profile_across_jobs(cfg):
    cfg.browser_backend = "ego-lite"
    state = register(cfg, "elsevier", "ego-lite")
    state.profile_dir = str(browser_backend.ego_profile(cfg))
    broker.write_broker_state(state)
    cfg.output_dir = "another-run"
    assert broker.select_broker("wiley", cfg, "Example University") == "elsevier"
    cfg.publisher_network = "system"
    with pytest.raises(ValueError, match="identity"):
        broker.select_broker("wiley", cfg, "Example University")


def test_expired_pid_and_unknown_identity_do_not_count_as_login(cfg):
    state = register(cfg, "science", "patchright", ["science"])
    state.scope = ""
    broker.write_broker_state(state)
    with pytest.raises(ValueError, match="identity"):
        broker.select_broker("science", cfg, "Example University")
    state.started_at = "2000-01-01T00:00:00"
    broker.write_broker_state(state)
    assert not broker.broker_is_running("science")
    assert broker.select_broker("science", cfg, "Example University") == "science"


def test_cli_alias_and_per_job_publisher(cfg):
    _apply_browser_flags(cfg, browser_backend="chrome")
    assert browser_backend.resolve_backend(cfg) == "patchright"
    _apply_browser_flags(cfg, ego_lite_cdp_url="http://localhost:9351")
    assert browser_backend.resolve_backend(cfg) == "ego-lite"
    register(cfg, "elsevier", "ego-lite")
    queued = broker.enqueue_broker_job(
        publisher="elsevier", target_publisher=_broker_key_for_profile(SCIENCE_PROFILE),
        records=[], output_dir="relative", institution="Example University", login_timeout=2,
        pdf_timeout=2, post_login_hold=0, post_run_hold=0,
    )
    job = json.loads(Path(queued["job_path"]).read_text(encoding="utf8"))
    assert job["publisher"] == "science"
    assert Path(job["output_dir"]).is_absolute()
    assert not list(Path(queued["queue_dir"]).glob("*.tmp"))


@pytest.mark.parametrize("reason", [
    "rate_limited", "challenge_or_viewer_timeout", "browser_disconnected", "sso_redirect_stalled",
])
def test_batch_stops_without_retry_and_distinguishes_unattempted(cfg, tmp_path, reason):
    d = PublisherBatchDownloader(cfg)
    records = [PaperRecord("10.1021/test1"), PaperRecord("10.1021/test2")]
    first = DownloadResult(records[0].doi, "failed", reason=reason)
    with patch.object(d, "fetch_one", return_value=first) as fetch:
        summary = d.run_records_with_context(object(), records, tmp_path)
    assert fetch.call_count == 1
    assert summary["skipped"] == 1 and summary["retry_attempted"] == 0
    items = json.loads((tmp_path / "complete" / "manifest.json").read_text(encoding="utf8"))
    assert [item["reason"] for item in items] == [reason, f"skipped_{reason}"]


def page_at(url, text=""):
    page = MagicMock(url=url)
    page.is_closed.return_value = False
    page.title.return_value = ""
    page.locator.return_value.inner_text.return_value = text
    return page


def test_acs_denied_selection_and_server_error(cfg):
    d = PublisherBatchDownloader(cfg, profile=ACS_PROFILE)
    page = page_at("https://pubs.acs.org/action/ssostart")
    result = DownloadResult("10.1021/example", "failed")

    def rejected(*_args):
        page.on.call_args.args[1](SimpleNamespace(url=page.url, status=403))
        return True

    with patch.object(d, "_choose_institution", side_effect=rejected) as choose:
        assert not d._select_institution(page, result)
        assert not d._select_institution(page, result)
    assert result.reason == "access_denied" and choose.call_count == 1
    page.remove_listener.assert_called_once()
    assert d._publisher_error(page_at(page.url, "HTTP 503 Service Unavailable")) == "publisher_temporarily_unavailable"
    assert d._publisher_error(page_at(page.url, "429 Too Many Requests")) == "rate_limited"
    assert not d._publisher_error(page_at(page.url, "Study of 429 Too Many Requests"))


def test_science_uses_formal_institution_and_not_similar_name(cfg):
    d = PublisherBatchDownloader(cfg, profile=SCIENCE_PROFILE, institution_query="Example University")
    page = page_at("https://www.science.org/doi/10.1126/test", "Check access")
    result = DownloadResult("10.1126/test", "failed")
    assert d._looks_logged_out(page)
    assert d._click_sso_entry(page, result)
    assert result.events[-1]["state"] == "science_institution_login"
    assert d._select_science_institution(page, result)
    pattern = page.get_by_text.call_args.args[0]
    assert pattern.fullmatch("Example University (OpenAthens)")
    assert not pattern.fullmatch("Other Example University")
    page.locator.return_value.inner_text.return_value = "Brought to you by Example University"
    assert not d._looks_logged_out(page)


def test_wiley_link_must_be_exact_and_reader_must_allow_download(cfg):
    doi = "10.1111/ele.1234"
    base = "https://onlinelibrary.wiley.com/doi/epdf/"
    assert belongs_to_current_article(WILEY_PROFILE, base + doi + "?x=1", doi=doi)
    assert not belongs_to_current_article(WILEY_PROFILE, base + doi + "5", doi=doi)
    assert not belongs_to_current_article(WILEY_PROFILE, base + "other?doi=" + doi, doi=doi)
    assert not belongs_to_current_article(WILEY_PROFILE, "https://notwiley.com/doi/pdf/" + doi, doi=doi)
    d = PublisherBatchDownloader(cfg, profile=WILEY_PROFILE)
    page = page_at(base + doi, "Free to read. Downloading and printing are disabled")
    assert d._looks_logged_out(page)
    result = DownloadResult(doi, "failed")
    assert d._download_wiley_reader(page, result) == (None, "")
    assert result.reason == "sso_required"
    page.get_by_role.assert_not_called()


def test_wiley_menu_download_from_new_tab(cfg, tmp_path):
    d = PublisherBatchDownloader(cfg, profile=WILEY_PROFILE)
    result = DownloadResult("10.1111/ele.1234", "failed")
    page = page_at("https://onlinelibrary.wiley.com/doi/epdf/" + result.doi)
    tab = page_at("https://onlinelibrary.wiley.com/doi/pdf/" + result.doi)
    saved = tmp_path / "paper.pdf"
    saved.write_bytes(b"%PDF-1.7" + b"x" * MIN_PDF_BYTES)
    pdf, epub = MagicMock(), MagicMock()
    pdf.inner_text.return_value = " PDF\n2 MB"
    epub.inner_text.return_value = "EPUB"
    page.locator.return_value.all.return_value = [epub, pdf]

    def open_pdf(**_kwargs):
        dict(call.args for call in page.on.call_args_list)["popup"](tab)
        tab.on.call_args.args[1](SimpleNamespace(path=lambda: saved))

    pdf.click.side_effect = open_pdf
    assert d._download_wiley_reader(page, result)[0] == saved.read_bytes()
    epub.click.assert_not_called()
    assert page.remove_listener.call_count == 2
    tab.remove_listener.assert_called_once()


def test_elsevier_challenge_waits_on_file_tab_without_followup_requests(cfg):
    d = PublisherBatchDownloader(cfg, profile=ELSEVIER_PROFILE)
    page = page_at("https://www.sciencedirect.com/science/article/pii/TEST")
    tab = page_at("https://example.sciencedirectassets.com/article.pdf", "Are you a robot?")
    result = DownloadResult("10.1016/test", "failed")

    def click():
        dict(call.args for call in page.on.call_args_list)["popup"](tab)
        return True

    with patch.object(d, "_wait_for_challenge", return_value=False) as wait, \
         patch.object(d, "_fetch_page_state_pdf") as fetch:
        assert d._capture_pdf_click(page, result, click) == (True, None, "")
    wait.assert_called_once_with(tab, result)
    tab.bring_to_front.assert_called_once()
    fetch.assert_not_called()
    assert result.reason == "challenge_or_viewer_timeout"


def test_real_broker_loop_dispatches_target_from_shared_queue(cfg, tmp_path):
    register(cfg, "science", "patchright")
    queued = broker.enqueue_broker_job(
        publisher="science", target_publisher="wiley", records=[{"doi": "10.1111/example"}],
        output_dir=str(tmp_path), institution="Example University", login_timeout=2,
        pdf_timeout=2, post_login_hold=0, post_run_hold=0,
    )
    context = MagicMock()
    called = []

    def capture(downloader, active, records, output, **kwargs):
        called.append((downloader.profile.name, active, records[0].doi))
        broker.broker_stop_path("science").touch()
        return {"verified_match": 1}

    with patch("instsci.cli.Config.load", return_value=cfg), \
         patch.object(cfg, "save") as save, \
         patch.object(PublisherBatchDownloader, "_launch_context", return_value=context) as launch, \
         patch.object(PublisherBatchDownloader, "run_records_with_context", capture), \
         patch("instsci.cli.time.sleep"):
        result = CliRunner().invoke(app, [
            "session-broker-run", "-p", "science", "--institution", "Example University",
            "--ttl", "2", "--browser-backend", "chrome",
        ])
    assert result.exit_code == 0, result.output
    assert called == [("Wiley", context, "10.1111/example")]
    launch.assert_called_once_with(require_interactive_browser=True)
    save.assert_not_called()
    assert broker.load_broker_state("science")["verified_publishers"] == ["wiley"]
    assert json.loads(Path(queued["done_path"]).read_text())["browser_backend"] == "patchright"


def test_ieee_saved_choice_is_not_access_and_sso_returns_to_original_doi(cfg):
    d = PublisherBatchDownloader(cfg, profile=IEEE_PROFILE, institution_query="Example University")
    page = page_at("https://ieeexplore.ieee.org/document/123/", "Access through Example University")
    result = DownloadResult("10.1109/test", "failed", article_url="https://doi.org/10.1109/test")
    assert not d._has_publisher_institution_session(page)
    assert d._click_sso_entry(page, result)
    assert page.get_by_text.call_args.args[0].fullmatch("Access Through Example University")
    page.url = "https://ieeexplore.ieee.org/Xplore/home.jsp"
    page.locator.return_value.inner_text.return_value = "Access provided by Example University"
    with patch("instsci.publisher_batch.time.sleep"), patch.object(d, "_dismiss_cookie_banners"):
        assert d._return_to_record_article_if_needed(page, result, result.doi)
    assert page.goto.call_args.args[0] == result.article_url


def test_wiley_publisher_picker_precedes_generic_login(cfg):
    d = PublisherBatchDownloader(cfg, profile=WILEY_PROFILE, institution_query="Example University")
    page = page_at("https://onlinelibrary.wiley.com/action/ssostart", "Institutional Login")
    result = DownloadResult("10.1111/example", "failed")
    selector = page.get_by_placeholder.return_value.first
    selector.is_visible.return_value = True
    assert not d._click_openathens_entry(page, result)
    assert d._select_institution(page, result)
    selector.fill.assert_called_once_with("Example University", timeout=5_000)
    option = page.get_by_text.call_args.args[0]
    assert option.fullmatch("Example University (OpenAthens)")
    assert not option.fullmatch("Example University Medical Center")
    page.get_by_text.return_value.first.click.assert_called_once()


def test_wiley_empty_idp_restarts_from_article_once_without_resubmitting(cfg):
    d = PublisherBatchDownloader(cfg, profile=WILEY_PROFILE)
    page = page_at("https://idp.example.edu/idp/Authn?private=omitted")
    result = DownloadResult("10.1111/example", "failed")
    page.evaluate.return_value = True  # empty text/plain IdP response persists after one restart
    assert not d._complete_login_from_current_page(page, result)
    page.goto.assert_called_once_with(WILEY_PROFILE.article_url(result.doi),
                                      wait_until="domcontentloaded", timeout=60_000)
    assert result.reason == "sso_redirect_stalled"
    assert all("private" not in entry["detail"] for entry in result.events)
    page.reload.assert_not_called()
    page.evaluate.return_value = False
    assert not d._empty_wiley_login_response(page)


def test_wiley_403_access_wall_can_offer_institutional_login(cfg):
    d = PublisherBatchDownloader(cfg, profile=WILEY_PROFILE)
    result = DownloadResult("10.1111/example", "failed", article_url="https://onlinelibrary.wiley.com/doi/10.1111/example")
    page = page_at(result.article_url, "Get access to the full version. Institutional Login")
    page.goto.return_value.status = 403
    with patch.object(d, "_complete_login_from_current_page", return_value=True) as login:
        assert d._ensure_login(page, result)
        login.assert_called_once()
    page.locator.return_value.inner_text.return_value = "403 Forbidden"
    assert not d._ensure_login(page, result)
    assert result.reason == "access_denied"


def test_challenge_wait_pumps_browser_and_notifies_each_host_once(cfg):
    cfg.browser_backend = "ego-lite"
    d = PublisherBatchDownloader(cfg, profile=ELSEVIER_PROFILE, login_timeout_sec=15)
    article = page_at("https://www.sciencedirect.com/science/article/pii/test", "Are you a robot?")
    asset = page_at("https://pdf.sciencedirectassets.com/main.pdf?private=omitted", "Are you a robot?")
    result = DownloadResult("10.1016/example", "failed")
    with patch("instsci.publisher_batch.show_desktop_alert", return_value=True) as alert, \
         patch("instsci.publisher_batch.time.sleep", side_effect=AssertionError("blocked event loop")):
        for page in (article, asset, asset):
            assert not d._wait_for_challenge(page, result)
    assert alert.call_count == 2 and "PDF 文件页" in alert.call_args.args[1]
    assert "EGO Lite" in alert.call_args.args[1] and "pdf.sciencedirectassets.com" in alert.call_args.args[1]
    assert "private" not in alert.call_args.args[1]
    assert asset.wait_for_timeout.call_count == 2
    asset.reload.assert_not_called()
    asset.goto.assert_not_called()


def test_sciencedirect_view_pdf_uses_current_browser_and_file_tab(cfg):
    d = PublisherBatchDownloader(cfg, profile=ELSEVIER_PROFILE)
    article = page_at("https://www.sciencedirect.com/science/article/pii/EXAMPLE", "Full text access View PDF")
    tab = page_at("https://pdf.sciencedirectassets.com/main.pdf", "Are you a robot?")
    result = DownloadResult("10.1016/example", "failed")
    payload = b"%PDF-" + b"X" * MIN_PDF_BYTES

    def clicked(page, *_args, **_kwargs):
        dict(call.args for call in page.on.call_args_list)["popup"](tab)
        return True

    def verified(page, *_args, **_kwargs):
        assert page is tab
        page.locator.return_value.inner_text.return_value = ""
        page.evaluate.return_value = True
        return True

    with patch.object(d, "_click_pdf_entry", side_effect=clicked), \
         patch.object(d, "_wait_for_challenge", side_effect=verified), \
         patch.object(d, "_capture_pdf_viewer_download", return_value=(payload, tab.url)) as download, \
         patch.object(d, "_fetch_pdf_url", side_effect=AssertionError("replayed signed request")):
        assert d._capture_pdf(article, result.doi, result) == (payload, tab.url)
    download.assert_called_once_with(tab, result)
    article.goto.assert_not_called()
    tab.close.assert_called_once()


@pytest.mark.parametrize("mode,flag", [("auto", True), ("direct", True), ("system", False)])
def test_network_is_local_to_managed_publisher_browser(cfg, mode, flag):
    cfg.publisher_network = mode
    with patch.object(browser_backend, "resolve_backend", return_value="patchright"), \
         patch.object(browser_backend, "launch_persistent_context", return_value=SimpleNamespace()) as launch:
        ctx = PublisherBatchDownloader(cfg)._launch_context()
    assert ("--no-proxy-server" in launch.call_args.kwargs["args"]) is flag
    assert ctx._instsci_publisher_network == ("direct" if flag else "system")
    with patch("instsci.publisher_batch.requests.Session") as sessions, \
         patch("instsci.publisher_batch.requests.get") as system_get:
        PublisherBatchDownloader._publisher_get("https://publisher.example/file", SimpleNamespace(context=ctx))
    if flag:
        session = sessions.return_value.__enter__.return_value
        assert session.trust_env is False
        session.get.assert_called_once()
        system_get.assert_not_called()
    else:
        system_get.assert_called_once()


def test_ego_attached_cannot_claim_direct(cfg):
    cfg.browser_backend = "ego-lite"
    cfg.ego_lite_cdp_url = "http://127.0.0.1:19437"
    cfg.publisher_network = "direct"
    with patch.object(browser_backend.platform, "system", return_value="Windows"), \
         patch.object(browser_backend, "_probe_cdp", return_value=True), \
         pytest.raises(browser_backend.BrowserBackendUnavailable, match="existing EGO"):
        browser_backend._ego_lite_start(cfg, headless=False, launch_if_needed=True, direct=True)


def test_ego_dedicated_start_honours_port_and_direct(cfg):
    cfg.browser_backend = "ego-lite"
    cfg.ego_lite_user_data_dir = cfg.chrome_profile_dir
    cfg.ego_lite_cdp_url = "http://127.0.0.1:19437"
    cfg.publisher_network = "direct"
    with patch.object(browser_backend.platform, "system", return_value="Windows"), \
         patch.object(browser_backend, "_ego_lite_executable", return_value="ego.exe"), \
         patch.object(browser_backend, "_probe_cdp", return_value=False), \
         patch.object(browser_backend.subprocess, "Popen", side_effect=OSError("stop before launch")) as start, \
         pytest.raises(OSError, match="stop before launch"):
        browser_backend._ego_lite_start(cfg, headless=False, launch_if_needed=True, direct=True)
    assert "--remote-debugging-port=19437" in start.call_args.args[0]
    assert "--no-proxy-server" in start.call_args.args[0]


def test_network_does_not_reuse_mismatched_broker(cfg):
    cfg.publisher_network = "system"
    register(cfg, "elsevier", "patchright", ("elsevier",))
    cfg.publisher_network = "direct"
    with pytest.raises(ValueError, match="different"):
        broker.select_broker("elsevier", cfg, "Example University")


def test_only_repeated_challenge_reloads_stop_the_batch(cfg):
    d = PublisherBatchDownloader(cfg, profile=ELSEVIER_PROFILE, login_timeout_sec=180)
    page = page_at("https://www.sciencedirect.com/science/article/pii/test", "Are you a robot?")
    page.evaluate.side_effect = [None, 1000, 1000, 2000]
    result = DownloadResult("10.1016/example", "failed")
    with patch.object(d, "_notify_manual_challenge"):
        assert not d._wait_for_challenge(page, result)
    assert result.events[-1]["state"] == "challenge_reload_loop"
    assert page.wait_for_timeout.call_count == 3
    page.reload.assert_not_called()


def test_campus_first_needs_no_identity_until_article_wall(cfg):
    d = PublisherBatchDownloader(cfg, profile=ELSEVIER_PROFILE)
    page = page_at("https://www.sciencedirect.com/science/article/pii/test", "Full text access View PDF")
    page.goto.return_value.status = 200
    with patch.object(d, "_click_sso_entry") as sign_in, patch.object(d, "_dismiss_cookie_banners"):
        result = DownloadResult("10.1016/example", "failed", article_url=page.url)
        assert d._ensure_login(page, result)
        assert result.events[-1]["state"] == "article_without_login"
        page.locator.return_value.inner_text.return_value = "Access through your organization"
        assert not d._ensure_login(page, result)
        assert result.reason == "institution_required"
        sign_in.assert_not_called()


@pytest.mark.parametrize("cmd", ["papers", "publisher-batch"])
def test_campus_cli_direct_without_institution(cfg, tmp_path, cmd):
    path = tmp_path / "doi.txt"
    path.write_text("10.1016/j.watres.2026.126310", encoding="utf8")
    with patch("instsci.cli.Config.load", return_value=cfg), patch.object(cfg, "save") as save, \
         patch.object(PublisherBatchDownloader, "run_records", return_value=dict(
             success=1, verified_match=1, count=1, missing=0, pdf_dir="", manifest="", attempt_cache="",
         )) as run:
        result = CliRunner().invoke(app, [cmd, str(path), "-p", "elsevier", "--network", "direct",
                                         "--no-broker", "--output", str(tmp_path / "output")])
    assert result.exit_code == 0, (result.output, result.exception)
    run.assert_called_once()
    assert cfg.publisher_network == "direct"
    assert not cfg.carsi_idp_name
    save.assert_not_called()

def test_html_error_at_pdf_url_does_not_trigger_toolbar_click(cfg):
    page = MagicMock()
    page.url = "https://www.sciencedirect.com/science/article/pii/example/pdfft"
    page.evaluate.return_value = False
    d = PublisherBatchDownloader(cfg, profile=ELSEVIER_PROFILE)
    result = DownloadResult(doi="10.1016/example", status="failed")
    assert d._capture_pdf_viewer_toolbar_download(page, result) == (None, "")
    page.mouse.click.assert_not_called()
