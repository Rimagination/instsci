"""ego-lite CDP attach tests (mocked; no real browser required)."""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from instsci import browser_backend
from instsci.config import Config


class _FakePage:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _FakeContext:
    def __init__(self):
        self.closed = False
        self.pages = []

    def new_page(self):
        page = _FakePage()
        self.pages.append(page)
        return page

    def close(self):
        self.closed = True


class _FakeChromium:
    def __init__(self, browser):
        self.browser = browser
        self.url = ""

    def connect_over_cdp(self, url, *, timeout):
        assert 0 < timeout <= 30_000
        self.url = url
        return self.browser


class _FakePW:
    def __init__(self, browser):
        self.browser = browser
        self.chromium = _FakeChromium(browser)
        self.stopped = False

    def start(self):
        return self

    def stop(self):
        self.stopped = True


class _FakeBrowser:
    def __init__(self, contexts=None):
        self.contexts = list(contexts or [])
        self.closed = False
        self.new_context_calls = 0

    def new_context(self, *args, **kwargs):
        self.new_context_calls += 1
        context = _FakeContext()
        self.contexts.append(context)
        return context

    def close(self):
        self.closed = True


class _FakeProcess:
    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return None

    def wait(self, timeout):
        if not self.terminated:
            raise subprocess.TimeoutExpired("ego", timeout)
        return 0

    def terminate(self):
        self.terminated = True


def _config(tmp_path: Path, **kwargs) -> Config:
    data = dict(
        output_dir=str(tmp_path / "out"),
        cache_dir=str(tmp_path / "cache"),
        cookie_path=str(tmp_path / "cookies.json"),
        chrome_profile_dir=str(tmp_path / "profile"),
        carsi_cookie_dir=str(tmp_path / "carsi"),
        browser_backend="ego-lite",
    )
    data.update(kwargs)
    return Config(**data)


def _patch_start(monkeypatch, browser):
    pw = _FakePW(browser)
    monkeypatch.setattr(
        browser_backend,
        "_ego_lite_start",
        lambda *args, **kwargs: (pw, browser, None, "http://127.0.0.1:9351"),
    )
    return pw


def test_launch_reuses_existing_context_and_does_not_close_browser(tmp_path, monkeypatch):
    existing = _FakeContext()
    browser = _FakeBrowser([existing])
    pw = _patch_start(monkeypatch, browser)

    launched = browser_backend.launch(config=_config(tmp_path), headless=False)

    assert launched.new_context() is existing
    launched.close()
    assert pw.stopped is True
    assert browser.closed is False  # never send Browser.close over CDP


def test_persistent_context_reuses_user_context_without_closing_it(tmp_path, monkeypatch):
    existing = _FakeContext()
    browser = _FakeBrowser([existing])
    pw = _patch_start(monkeypatch, browser)

    context = browser_backend.launch_persistent_context(
        str(tmp_path / "ignored"), config=_config(tmp_path), headless=False
    )

    assert context is existing
    page = context.new_page()
    context.close()
    assert pw.stopped is True
    assert existing.closed is False
    assert page.closed is False


def test_persistent_context_closes_only_a_context_instsci_created(tmp_path, monkeypatch):
    browser = _FakeBrowser([])
    pw = _patch_start(monkeypatch, browser)

    context = browser_backend.launch_persistent_context(
        str(tmp_path / "ignored"), config=_config(tmp_path), headless=False
    )

    assert context is browser.contexts[0]
    context.close()
    assert context.closed is True
    assert pw.stopped is True


def test_missing_ego_lite_gives_actionable_error(tmp_path, monkeypatch):
    cfg = _config(tmp_path, ego_lite_cdp_url="")
    monkeypatch.setattr(browser_backend.platform, "system", lambda: "Windows")
    monkeypatch.setattr(browser_backend, "_ego_lite_executable", lambda config=None: "")
    monkeypatch.setattr(browser_backend, "_probe_cdp", lambda *args, **kwargs: False)

    with pytest.raises(browser_backend.BrowserBackendUnavailable, match="Install EGO Lite"):
        browser_backend.launch(config=cfg)


def test_auto_launch_starts_ego_lite_and_connects(tmp_path, monkeypatch):
    cfg = _config(
        tmp_path,
        ego_lite_cdp_url="",
        ego_lite_executable="ego.exe",
        ego_lite_auto_launch=True,
        ego_lite_user_data_dir=str(tmp_path / "ego-profile"),
    )
    monkeypatch.setattr(browser_backend.platform, "system", lambda: "Windows")
    monkeypatch.setattr(browser_backend, "_ego_lite_executable", lambda config=None: "ego.exe")

    probes = []

    def probe(url, timeout=1.5):
        probes.append(url)
        return True

    monkeypatch.setattr(browser_backend, "_probe_cdp", probe)

    process = _FakeProcess()
    commands = []

    def fake_popen(command, **kwargs):
        commands.append(command)
        return process

    monkeypatch.setattr(browser_backend.subprocess, "Popen", fake_popen)

    browser = _FakeBrowser([])
    pw = _FakePW(browser)
    import patchright.sync_api as patchright_api

    monkeypatch.setattr(patchright_api, "sync_playwright", lambda: pw)

    driver, connected, launched, url = browser_backend._ego_lite_start(
        cfg, headless=False, launch_if_needed=True
    )

    assert driver is pw
    assert connected is browser
    assert launched is process
    assert probes == [url] == [pw.chromium.url]
    assert url.startswith("http://127.0.0.1:")
    port = int(url.rsplit(":", 1)[1])
    assert port > 0 and f"--remote-debugging-port={port}" in commands[0]
    assert not list((tmp_path / "ego-profile").iterdir())
    assert f"--user-data-dir={tmp_path / 'ego-profile'}" in commands[0]

    browser_backend._release_ego_lite(driver, launched)
    assert pw.stopped is True
    assert process.terminated is True
