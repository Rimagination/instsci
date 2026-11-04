"""Browser backend selection/config tests (no real browser launch)."""

from __future__ import annotations

from pathlib import Path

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


def test_default_backend_is_patchright(tmp_path):
    cfg = _config(tmp_path)

    assert cfg.browser_backend == browser_backend.BACKEND_PATCHRIGHT
    assert browser_backend.resolve_backend(cfg) == browser_backend.BACKEND_PATCHRIGHT


def test_unknown_backend_uses_default(tmp_path):
    cfg = _config(tmp_path, browser_backend="not-a-browser")

    assert browser_backend.resolve_backend(cfg) == browser_backend.DEFAULT_BACKEND


def test_ego_lite_is_explicit_only(tmp_path, monkeypatch):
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

    assert info["backend"] == browser_backend.DEFAULT_BACKEND
    assert "available" in info
    assert "platform" in info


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
