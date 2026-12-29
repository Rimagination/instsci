"""Browser backend selection/config tests (no real browser launch)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from instsci import browser_backend
from instsci.config import Config
from tests.project_guards import find_project_reference_offenders


def _config(tmp_path: Path, **kwargs) -> Config:
    return Config(
        output_dir=str(tmp_path / "out"),
        cache_dir=str(tmp_path / "cache"),
        cookie_path=str(tmp_path / "cookies.json"),
        chrome_profile_dir=str(tmp_path / "profile"),
        carsi_cookie_dir=str(tmp_path / "carsi"),
        **kwargs,
    )


def test_default_is_ego_when_installed_and_chrome_when_missing(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    assert cfg.browser_backend == "auto"
    monkeypatch.setattr(browser_backend.platform, "system", lambda: "Windows")
    monkeypatch.setattr(browser_backend, "_ego_lite_executable", lambda cfg: __file__)
    monkeypatch.setattr(browser_backend, "_package_available", lambda name: True)
    with patch.object(browser_backend, "_probe_cdp", side_effect=AssertionError("unrelated CDP probe")):
        assert browser_backend.resolve_backend(cfg) == "ego-lite"
    monkeypatch.setattr(browser_backend, "_ego_lite_executable", lambda cfg: "")
    assert browser_backend.resolve_backend(cfg) == browser_backend.BACKEND_PATCHRIGHT


def test_unknown_backend_uses_default(tmp_path, monkeypatch):
    cfg = _config(tmp_path, browser_backend="not-a-browser")
    monkeypatch.setattr(browser_backend, "is_available", lambda name, config=None: name == "patchright")
    assert browser_backend.resolve_backend(cfg) == "patchright"


def test_pinned_ego_is_not_replaced(tmp_path, monkeypatch):
    cfg = _config(tmp_path, browser_backend="ego-lite", ego_lite_cdp_url="http://127.0.0.1:1")
    monkeypatch.setattr(browser_backend, "_probe_cdp", lambda *args, **kwargs: False)

    # Explicit selection is not silently replaced by another engine.
    assert browser_backend.resolve_backend(cfg) == browser_backend.BACKEND_EGO_LITE


def test_patchright_falls_back_to_cloakbrowser_then_camoufox(tmp_path, monkeypatch):
    cfg = _config(tmp_path)

    monkeypatch.setattr(
        browser_backend, "is_available",
        lambda name, config=None: name == browser_backend.BACKEND_CLOAKBROWSER,
    )
    assert browser_backend.resolve_backend(cfg) == browser_backend.BACKEND_CLOAKBROWSER

    monkeypatch.setattr(
        browser_backend, "is_available",
        lambda name, config=None: name == browser_backend.BACKEND_CAMOUFOX,
    )
    assert browser_backend.resolve_backend(cfg) == browser_backend.BACKEND_CAMOUFOX


def test_ego_lite_cdp_url_normalizes_scheme(tmp_path):
    cfg = _config(tmp_path, ego_lite_cdp_url="127.0.0.1:9351")

    assert browser_backend.ego_lite_cdp_url(cfg) == "http://127.0.0.1:9351"


def test_ego_lite_is_unavailable_on_linux(tmp_path, monkeypatch):
    cfg = _config(tmp_path, browser_backend="ego-lite")
    monkeypatch.setattr(browser_backend.platform, "system", lambda: "Linux")

    assert browser_backend.is_available("ego-lite", cfg) is False


def test_browser_info_reports_backend(tmp_path):
    info = browser_backend.browser_info(_config(tmp_path))

    assert info["backend"] == browser_backend.resolve_backend(_config(tmp_path))
    assert "available" in info
    assert "platform" in info


@pytest.mark.parametrize("persistent", [True, False])
def test_auto_launch_failure_falls_back_only_before_navigation(tmp_path, persistent):
    cfg = _config(tmp_path)
    ego = "_launch_ego_lite" + ("_persistent" if persistent else "")
    chrome = "_launch_patchright" + ("_persistent" if persistent else "")
    def start():
        if persistent:
            return browser_backend.launch_persistent_context(cfg.chrome_profile_dir, config=cfg)
        return browser_backend.launch(config=cfg)
    with patch.object(browser_backend, "is_available", return_value=True), \
         patch.object(browser_backend, ego, side_effect=browser_backend.BrowserLaunchError("failed")), \
         patch.object(browser_backend, chrome) as fallback:
        assert start() is fallback.return_value
        cfg.browser_backend = "ego-lite"
        with pytest.raises(browser_backend.BrowserLaunchError):
            start()
        fallback.assert_called_once()


def test_default_ego_launch_uses_new_local_port_and_own_profile(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    monkeypatch.setattr(browser_backend.platform, "system", lambda: "Windows")
    monkeypatch.setattr(browser_backend, "_ego_lite_executable", lambda cfg: "ego.exe")
    process = MagicMock()
    process.poll.return_value = 1
    with patch.object(browser_backend, "ego_lite_cdp_url", side_effect=AssertionError("scanned ports")), \
         patch.object(browser_backend.subprocess, "Popen", return_value=process) as launch, \
         pytest.raises(browser_backend.BrowserLaunchError):
        browser_backend._ego_lite_start(cfg, headless=False, launch_if_needed=False, direct=True)
    args = launch.call_args.args[0]
    assert f"--user-data-dir={tmp_path / 'profile-ego-lite'}" in args
    assert "--no-proxy-server" in args
    assert int(args[1].split("=")[1]) > 0
    assert "--headless=new" not in args
    assert "--no-first-run" in args
    assert "about:blank" in args


def test_ego_onboarding_is_one_time_and_never_replaces_user_settings(tmp_path):
    cfg = _config(tmp_path)
    profile = browser_backend.ego_profile(cfg)
    browser_backend._prepare_ego_profile(profile, managed=True)
    assert json.loads((profile / "ego_config.json").read_text()) == {"not_first_run": True}
    assert json.loads((profile / "Local State").read_text()) == {"ego": {"welcome_page_shown": True}}
    (profile / "ego_config.json").write_text('{"custom":true}')
    (profile / "Local State").write_text('{"existing":true}')
    cfg.output_dir = str(tmp_path / "other-batch")
    browser_backend._prepare_ego_profile(browser_backend.ego_profile(cfg), managed=True)
    assert (profile / "ego_config.json").read_text() == '{"custom":true}'
    assert (profile / "Local State").read_text() == '{"existing":true}'
    user = tmp_path / "user-managed"
    browser_backend._prepare_ego_profile(user, managed=False)
    assert not list(user.iterdir())


def test_default_uses_original_ego_profile_and_respects_explicit_dir(tmp_path):
    cfg = Config()
    assert browser_backend.ego_profile(cfg) == Path.home() / ".instsci" / "ego-lite-profile"
    cfg.ego_lite_user_data_dir = str(tmp_path)
    assert browser_backend.ego_profile(cfg) == tmp_path.resolve()
    cfg.ego_lite_cdp_url = "http://localhost:9351"
    assert browser_backend.profile_for_backend(cfg, "ego-lite") == ""


def test_ego_shutdown_only_closes_managed_browser():
    pw, proc, browser = MagicMock(), MagicMock(), MagicMock()
    proc.poll.return_value = None
    browser_backend._release_ego_lite(pw, None, browser)
    browser.new_browser_cdp_session.assert_not_called()
    pw.stop.assert_called_once()
    browser_backend._release_ego_lite(pw, proc, browser)
    browser.new_browser_cdp_session.return_value.send.assert_called_once_with("Browser.close")
    proc.wait.assert_called_once()
    proc.terminate.assert_not_called()


@pytest.mark.parametrize("backend", ["chrome", "camoufox", "cloakbrowser"])
def test_manual_browser_does_not_fall_back_when_unavailable(tmp_path, backend):
    cfg = _config(tmp_path, browser_backend=backend)
    with patch.object(browser_backend, "is_available", return_value=False):
        assert browser_backend.resolve_backend(cfg) == ("patchright" if backend == "chrome" else backend)
        with pytest.raises(browser_backend.BrowserBackendUnavailable):
            browser_backend.launch(config=cfg)


def test_setup_guidance_is_optional_and_does_not_install(tmp_path):
    from instsci.cli import app
    cfg = _config(tmp_path)
    with patch("instsci.cli.Config.load", return_value=cfg), \
         patch.object(browser_backend.platform, "system", return_value="Windows"), \
         patch.object(browser_backend, "is_available", side_effect=lambda name, config=None: name == "patchright"), \
         patch("webbrowser.open") as website, patch.object(cfg, "save") as save:
        result = CliRunner().invoke(app, ["setup"])
        assert result.exit_code == 0, result.output
        assert "EGO Lite" in result.output and browser_backend.EGO_DOWNLOAD_URL in result.output
        website.assert_not_called()
        save.assert_not_called()
        result = CliRunner().invoke(app, ["setup", "--open-ego-download"])
        assert result.exit_code == 0, result.output
        website.assert_called_once_with(browser_backend.EGO_DOWNLOAD_URL)


def test_setup_save_browser_and_restore_auto_preserves_identity(tmp_path):
    from instsci.cli import app
    path = tmp_path / "config.json"
    cfg = _config(tmp_path, school="", carsi_enabled=False, carsi_idp_name="Example")
    save = cfg.save
    with patch("instsci.cli.Config.load", return_value=cfg), \
         patch.object(cfg, "save", side_effect=lambda: save(path)), \
         patch.object(browser_backend, "is_available", return_value=True), \
         patch("webbrowser.open") as website:
        runner = CliRunner()
        for name in ("chrome", "auto"):
            result = runner.invoke(app, ["setup", "--browser-backend", name])
            assert result.exit_code == 0, result.output
            loaded = json.loads(path.read_text(encoding="utf-8"))
            assert loaded["browser_backend"] == name
            assert not loaded["carsi_enabled"]
        result = runner.invoke(app, ["setup", "--check", "--browser-backend", "chrome", "--open-ego-download"])
        assert result.exit_code == 0
        assert json.loads(path.read_text(encoding="utf-8"))["browser_backend"] == "auto"
        website.assert_not_called()


def test_package_has_no_grey_source_references():
    root = Path(__file__).resolve().parents[1] / "instsci"
    names = ("sci" + "-hub", "sci" + "hub", "lib" + "gen", "scib" + "ban")
    offenders = find_project_reference_offenders(root, names)

    assert offenders == []


def test_broker_process_passes_backend_args(tmp_path, monkeypatch):
    from instsci import session_broker

    monkeypatch.setattr(session_broker, "BROKER_ROOT", tmp_path / "brokers")
    captured = {}

    class FakePopen:
        def __init__(self, args, **kwargs):
            captured["args"] = args

    monkeypatch.setattr(session_broker.subprocess, "Popen", FakePopen)

    session_broker.start_broker_process(
        publisher="elsevier",
        browser_profile=str(tmp_path / "profile"),
        institution="Example University",
        ttl_seconds=10,
        cwd=tmp_path,
        browser_backend="ego-lite",
        browser_headless=True,
        ego_lite_cdp_url="http://127.0.0.1:9351",
    )

    args = captured["args"]
    assert args[args.index("--browser-backend") + 1] == "ego-lite"
    assert "--browser-headless" in args
    assert args[args.index("--ego-lite-cdp-url") + 1] == "http://127.0.0.1:9351"
