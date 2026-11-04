"""Unified browser backend for InstSci.

The institutional workflow needs a visible Playwright-compatible browser. This
module keeps the rest of InstSci independent of which engine provides it:

- ``patchright`` (default): Apache-2.0 Playwright fork with a patched driver;
  drives the local Chrome or its bundled Chromium.
- ``cloakbrowser``: optional stealth Chromium backend (``[cloakbrowser]`` extra).
- ``camoufox``: optional anti-detect Firefox backend (``[camoufox]`` extra).
- ``ego-lite``: attach to a running Citro Labs ego lite desktop browser over
  Chromium's remote debugging port. ego lite has no Python package; this
  backend only connects over CDP and never owns/kills the user's browser.

All backends expose the same sync API surface used by InstSci:
``launch()`` returns a Playwright ``Browser`` and
``launch_persistent_context()`` returns a ``BrowserContext``.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import time
from importlib.metadata import version as _dist_version
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BACKEND_PATCHRIGHT = "patchright"
BACKEND_CLOAKBROWSER = "cloakbrowser"
BACKEND_CAMOUFOX = "camoufox"
BACKEND_EGO_LITE = "ego-lite"
BACKENDS = (
    BACKEND_PATCHRIGHT,
    BACKEND_CLOAKBROWSER,
    BACKEND_CAMOUFOX,
    BACKEND_EGO_LITE,
)
DEFAULT_BACKEND = BACKEND_PATCHRIGHT

CLOAKBROWSER_REQUIRED_MIN = (0, 5, 9)
EGO_LITE_DEFAULT_PORTS = (9351, 9222)

_DESKTOP_UA_TEMPLATE = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
)


class BrowserBackendUnavailable(RuntimeError):
    """The requested backend is not installed/configured on this machine."""


class BrowserLaunchError(RuntimeError):
    """The backend was available but failed to launch/connect."""


# ---------------------------------------------------------------------------
# Config helpers (accept Config dataclass or plain dict)
# ---------------------------------------------------------------------------

def _get(config: Any, key: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _backend_name(config: Any) -> str:
    return str(_get(config, "browser_backend", DEFAULT_BACKEND) or DEFAULT_BACKEND).strip().lower()


def _headless(config: Any, headless: bool | None) -> bool:
    if headless is not None:
        return bool(headless)
    return bool(_get(config, "browser_headless", False))


# ---------------------------------------------------------------------------
# Availability / resolution
# ---------------------------------------------------------------------------

def _package_available(module: str) -> bool:
    try:
        __import__(module)
        return True
    except ImportError:
        return False


def ego_lite_cdp_url(config: Any = None) -> str:
    """Return the configured or auto-probed ego lite CDP URL, or ""."""
    configured = str(_get(config, "ego_lite_cdp_url", "") or "").strip()
    if configured:
        if not configured.startswith(("http://", "https://")):
            configured = "http://" + configured
        return configured.rstrip("/")

    for port in EGO_LITE_DEFAULT_PORTS:
        url = f"http://127.0.0.1:{port}"
        if _probe_cdp(url):
            return url
    return ""


def _probe_cdp(url: str, timeout: float = 1.5) -> bool:
    try:
        import requests

        session = requests.Session()
        session.trust_env = False  # localhost CDP must not go through ALL_PROXY
        response = session.get(f"{url}/json/version", timeout=timeout)
        return response.status_code == 200
    except Exception:
        return False


def _ego_lite_executable(config: Any = None) -> str:
    configured = str(_get(config, "ego_lite_executable", "") or "").strip()
    if configured:
        return configured
    for name in ("ego-browser", "ego", "ego lite", "ego-lite"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def is_available(name: str | None = None, config: Any = None) -> bool:
    """Whether a backend can be used on this machine."""
    name = (name or _backend_name(config)).strip().lower()
    if name == BACKEND_PATCHRIGHT:
        return _package_available("patchright")
    if name == BACKEND_CLOAKBROWSER:
        return _package_available("cloakbrowser")
    if name == BACKEND_CAMOUFOX:
        return _package_available("camoufox")
    if name == BACKEND_EGO_LITE:
        if platform.system() == "Linux":
            return False
        configured = str(_get(config, "ego_lite_cdp_url", "") or "").strip()
        if configured:
            if not configured.startswith(("http://", "https://")):
                configured = "http://" + configured
            return _probe_cdp(configured.rstrip("/"))
        if ego_lite_cdp_url(config):
            return True
        exe = _ego_lite_executable(config)
        return bool(exe and (Path(exe).exists() or shutil.which(exe)))
    return False


def resolve_backend(config: Any = None) -> str:
    """Resolve the effective backend.

    ego-lite is explicit-only: if selected and unavailable, fail at launch with
    setup instructions instead of silently driving a different engine. The
    other backends keep the patchright -> cloakbrowser -> camoufox fallback.
    """
    requested = _backend_name(config)
    if requested not in BACKENDS:
        logger.warning("browser_backend: unknown backend %r, using %s", requested, DEFAULT_BACKEND)
        requested = DEFAULT_BACKEND
    if requested == BACKEND_EGO_LITE:
        return BACKEND_EGO_LITE
    if requested == BACKEND_PATCHRIGHT and not is_available(BACKEND_PATCHRIGHT):
        logger.warning(
            "browser_backend: patchright not installed, falling back to cloakbrowser. "
            "Run: pip install patchright"
        )
        requested = BACKEND_CLOAKBROWSER
    if requested == BACKEND_CLOAKBROWSER and not is_available(BACKEND_CLOAKBROWSER):
        logger.warning(
            "browser_backend: cloakbrowser not installed, falling back to camoufox. "
            "Run: pip install 'instsci[cloakbrowser]'"
        )
        requested = BACKEND_CAMOUFOX
    if requested == BACKEND_CAMOUFOX and not is_available(BACKEND_CAMOUFOX):
        logger.warning(
            "browser_backend: camoufox not installed, falling back to patchright. "
            "Run: pip install 'instsci[camoufox]'"
        )
        requested = (
            BACKEND_CLOAKBROWSER
            if is_available(BACKEND_CLOAKBROWSER)
            else BACKEND_PATCHRIGHT
        )
    return requested


# ---------------------------------------------------------------------------
# patchright
# ---------------------------------------------------------------------------

def _patchright_browser_kwargs(config: Any = None) -> dict[str, Any]:
    executable = str(_get(config, "browser_executable", "") or "").strip()
    if executable:
        return {"executable_path": executable}
    return {"channel": "chrome"}


def _clean_patchright_ua(browser: Any, headless: bool) -> str | None:
    if not headless:
        return None
    try:
        major = str(browser.version).split(".")[0]
        if not major.isdigit():
            return None
        return _DESKTOP_UA_TEMPLATE.format(major=major)
    except Exception:
        return None


def _launch_patchright(
    config: Any,
    headless: bool,
    proxy: Any,
    args: list[str] | None,
    **kwargs: Any,
) -> Any:
    from patchright.sync_api import sync_playwright

    browser_kwargs = _patchright_browser_kwargs(config)
    pw = sync_playwright().start()
    last_error: Exception | None = None
    for attempt in (browser_kwargs, {}):
        try:
            browser = pw.chromium.launch(
                headless=headless,
                args=args or [],
                proxy=proxy,
                **attempt,
                **kwargs,
            )
            break
        except Exception as exc:  # noqa: BLE001 - try the bundled binary
            last_error = exc
    else:
        pw.stop()
        raise BrowserLaunchError(
            f"patchright could not launch a browser: {last_error}. "
            "Install Google Chrome or run: patchright install chromium"
        ) from last_error

    clean_ua = _clean_patchright_ua(browser, headless)
    if clean_ua:
        original_new_context = browser.new_context

        def _new_context_with_clean_ua(*a: Any, **kw: Any) -> Any:
            kw.setdefault("user_agent", clean_ua)
            return original_new_context(*a, **kw)

        browser.new_context = _new_context_with_clean_ua  # type: ignore[method-assign]

    original_close = browser.close

    def _close_with_cleanup() -> None:
        try:
            original_close()
        finally:
            try:
                pw.stop()
            except Exception:
                pass

    browser.close = _close_with_cleanup  # type: ignore[method-assign]
    return browser


def _launch_patchright_persistent(
    config: Any,
    user_data_dir: str,
    headless: bool,
    proxy: Any,
    args: list[str] | None,
    **kwargs: Any,
) -> Any:
    from patchright.sync_api import sync_playwright

    browser_kwargs = _patchright_browser_kwargs(config)
    pw = sync_playwright().start()
    last_error: Exception | None = None
    for attempt in (browser_kwargs, {}):
        try:
            context = pw.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=headless,
                args=args or [],
                proxy=proxy,
                **attempt,
                **kwargs,
            )
            break
        except Exception as exc:  # noqa: BLE001 - try the bundled binary
            last_error = exc
    else:
        pw.stop()
        raise BrowserLaunchError(
            f"patchright could not launch a persistent context: {last_error}. "
            "Install Google Chrome or run: patchright install chromium"
        ) from last_error

    original_close = context.close

    def _close_with_cleanup() -> None:
        try:
            original_close()
        finally:
            try:
                pw.stop()
            except Exception:
                pass

    context.close = _close_with_cleanup  # type: ignore[method-assign]
    return context


# ---------------------------------------------------------------------------
# CloakBrowser
# ---------------------------------------------------------------------------

def _cloakbrowser_dist_version() -> tuple[int, ...] | None:
    try:
        raw = _dist_version("cloakbrowser")
    except Exception:
        return None
    parts: list[int] = []
    for token in raw.split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _enforce_cloakbrowser_floor() -> None:
    if os.environ.get("INSTSCI_ALLOW_OLD_CLOAKBROWSER"):
        return
    version = _cloakbrowser_dist_version()
    if version is None or version >= CLOAKBROWSER_REQUIRED_MIN:
        return
    required = ".".join(str(x) for x in CLOAKBROWSER_REQUIRED_MIN)
    raise BrowserBackendUnavailable(
        f"cloakbrowser {'.'.join(str(x) for x in version)} is below the required "
        f"minimum {required}. Run: pip install -U 'instsci[cloakbrowser]' "
        "(escape hatch: INSTSCI_ALLOW_OLD_CLOAKBROWSER=1)"
    )


def _prepare_cloakbrowser() -> None:
    from .cloakbrowser_compat import ensure_browser_python_supported, prepare_cloakbrowser_runtime

    prepare_cloakbrowser_runtime()
    ensure_browser_python_supported()


def _launch_cloakbrowser(
    headless: bool,
    proxy: Any,
    args: list[str] | None,
    humanize: bool,
    **kwargs: Any,
) -> Any:
    _prepare_cloakbrowser()
    _enforce_cloakbrowser_floor()
    from cloakbrowser import launch

    return launch(headless=headless, humanize=humanize, args=args, proxy=proxy, **kwargs)


def _launch_cloakbrowser_persistent(
    user_data_dir: str,
    headless: bool,
    proxy: Any,
    args: list[str] | None,
    humanize: bool,
    **kwargs: Any,
) -> Any:
    _prepare_cloakbrowser()
    _enforce_cloakbrowser_floor()
    from cloakbrowser import launch_persistent_context

    return launch_persistent_context(
        user_data_dir=user_data_dir,
        headless=headless,
        humanize=humanize,
        args=args,
        proxy=proxy,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Camoufox
# ---------------------------------------------------------------------------

def _launch_camoufox(
    headless: bool,
    proxy: Any,
    args: list[str] | None,
    humanize: bool,
    **kwargs: Any,
) -> Any:
    if args:
        logger.debug("browser_backend: camoufox ignores %d Chromium arg(s)", len(args))
    from camoufox import DefaultAddons, NewBrowser
    from playwright.sync_api import sync_playwright

    opts = dict(kwargs)
    opts.setdefault("exclude_addons", [DefaultAddons.UBO])
    pw = sync_playwright().start()
    try:
        browser = NewBrowser(
            pw,
            headless=headless,
            humanize=humanize,
            args=[],
            proxy=proxy,
            **opts,
        )
    except Exception:
        pw.stop()
        raise

    original_close = browser.close

    def _close_with_cleanup() -> None:
        try:
            original_close()
        finally:
            try:
                pw.stop()
            except Exception:
                pass

    browser.close = _close_with_cleanup  # type: ignore[method-assign]
    return browser


def _launch_camoufox_persistent(
    user_data_dir: str,
    headless: bool,
    proxy: Any,
    args: list[str] | None,
    humanize: bool,
    **kwargs: Any,
) -> Any:
    if args:
        logger.debug("browser_backend: camoufox ignores %d Chromium arg(s)", len(args))
    from camoufox import DefaultAddons, NewBrowser
    from playwright.sync_api import sync_playwright

    opts = dict(kwargs)
    opts.setdefault("exclude_addons", [DefaultAddons.UBO])
    pw = sync_playwright().start()
    try:
        context = NewBrowser(
            pw,
            persistent_context=True,
            user_data_dir=user_data_dir,
            headless=headless,
            humanize=humanize,
            args=[],
            proxy=proxy,
            **opts,
        )
    except Exception:
        pw.stop()
        raise

    original_close = context.close

    def _close_with_cleanup() -> None:
        try:
            original_close()
        finally:
            try:
                pw.stop()
            except Exception:
                pass

    context.close = _close_with_cleanup  # type: ignore[method-assign]
    return context


# ---------------------------------------------------------------------------
# ego lite (CDP attach)
# ---------------------------------------------------------------------------

def _ego_lite_start(
    config: Any,
    *,
    headless: bool,
    launch_if_needed: bool,
) -> tuple[Any, Any, subprocess.Popen[Any] | None, str]:
    """Connect to ego lite over CDP.

    Returns (playwright_driver, browser, launched_process_or_None, url). The
    driver/browser belong to this call; the caller must stop the driver on
    release. ``launched_process`` is non-None only when InstSci started the
    app and therefore owns its lifetime.
    """
    if platform.system() == "Linux":
        raise BrowserBackendUnavailable(
            "ego-lite does not ship a Linux build. Use patchright or connect to "
            "a remote ego-lite instance from macOS/Windows."
        )

    url = ego_lite_cdp_url(config)
    process: subprocess.Popen[Any] | None = None

    if not url and launch_if_needed:
        executable = _ego_lite_executable(config)
        if not executable:
            raise BrowserBackendUnavailable(
                "ego-lite is not running and no executable is configured. "
                "Start ego lite with --remote-debugging-port=9351 (or enable the "
                "CDP port in its settings), or set ego_lite_executable."
            )
        port = EGO_LITE_DEFAULT_PORTS[0]
        configured = str(_get(config, "ego_lite_cdp_url", "") or "").strip()
        if configured.rstrip("/").rsplit("/", 1)[-1].isdigit():
            port = int(configured.rstrip("/").rsplit("/", 1)[-1])
        profile = str(
            _get(config, "ego_lite_user_data_dir", "")
            or (Path.home() / ".instsci" / "ego-lite-profile")
        )
        Path(profile).mkdir(parents=True, exist_ok=True)
        command = [executable, f"--remote-debugging-port={port}", f"--user-data-dir={profile}"]
        if headless:
            command.append("--headless=new")
        logger.info("browser_backend: starting ego lite: %s", " ".join(command))
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        deadline = time.time() + float(_get(config, "ego_lite_launch_timeout", 20.0) or 20.0)
        while time.time() < deadline:
            if _probe_cdp(f"http://127.0.0.1:{port}"):
                url = f"http://127.0.0.1:{port}"
                break
            if process.poll() is not None:
                raise BrowserLaunchError(
                    f"ego lite exited during startup (code {process.returncode})."
                )
            time.sleep(0.5)

    if not url:
        raise BrowserBackendUnavailable(
            "ego-lite is not reachable over CDP. Start ego lite with "
            "--remote-debugging-port=9351 (or enable the CDP port in Settings), "
            "then set ego_lite_cdp_url / --ego-lite-cdp-url."
        )

    try:
        try:
            from patchright.sync_api import sync_playwright
        except ImportError:
            from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(url)
    except Exception as exc:
        if process is not None:
            process.terminate()
        raise BrowserLaunchError(f"could not connect to ego lite at {url}: {exc}") from exc
    return pw, browser, process, url


def _release_ego_lite(pw: Any, process: subprocess.Popen[Any] | None) -> None:
    """Stop the Playwright client without closing the user's ego lite app."""
    try:
        pw.stop()
    except Exception:
        pass
    if process is not None:
        try:
            process.terminate()
        except Exception:
            pass


def _launch_ego_lite(
    config: Any,
    *,
    headless: bool,
    launch_if_needed: bool,
    **kwargs: Any,
) -> Any:
    pw, browser, process, url = _ego_lite_start(
        config, headless=headless, launch_if_needed=launch_if_needed
    )

    def _close_with_cleanup() -> None:
        # Do not call browser.close(): over CDP that can close the user's app.
        _release_ego_lite(pw, process)

    existing = list(getattr(browser, "contexts", []) or [])
    if existing:
        # The caller usually follows with browser.new_context(); reuse the
        # user's logged-in context instead of creating an empty incognito one.
        browser.new_context = lambda *a, **k: existing[0]  # type: ignore[method-assign]

    browser.close = _close_with_cleanup  # type: ignore[method-assign]
    browser._instsci_ego_lite = {"url": url, "process": process}  # type: ignore[attr-defined]
    return browser


def _launch_ego_lite_persistent(
    config: Any,
    *,
    headless: bool,
    launch_if_needed: bool,
    **kwargs: Any,
) -> Any:
    pw, browser, process, url = _ego_lite_start(
        config, headless=headless, launch_if_needed=launch_if_needed
    )
    existing = list(getattr(browser, "contexts", []) or [])
    if existing:
        context = existing[0]
        owned = False
    else:
        context = browser.new_context()
        owned = True

    original_close = context.close

    def _close_with_cleanup() -> None:
        if owned:
            try:
                original_close()
            except Exception:
                pass
        # Reused contexts belong to the user; only disconnect the client.
        _release_ego_lite(pw, process)

    context.close = _close_with_cleanup  # type: ignore[method-assign]
    context._instsci_ego_lite = {  # type: ignore[attr-defined]
        "url": url,
        "process": process,
        "owned": owned,
    }
    return context


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def launch(
    *,
    headless: bool | None = None,
    proxy: Any = None,
    args: list[str] | None = None,
    humanize: bool = True,
    config: Any = None,
    launch_if_needed: bool = False,
    **kwargs: Any,
) -> Any:
    """Launch the resolved backend (Playwright sync Browser)."""
    backend = resolve_backend(config)
    headless = _headless(config, headless)
    if backend != BACKEND_EGO_LITE and not is_available(backend, config):
        raise BrowserBackendUnavailable(
            f"browser backend '{backend}' is not installed. "
            "Install patchright, or an optional extra: "
            "pip install 'instsci[cloakbrowser]' / 'instsci[camoufox]'."
        )
    if backend == BACKEND_EGO_LITE:
        return _launch_ego_lite(
            config, headless=headless, launch_if_needed=launch_if_needed, **kwargs
        )
    if backend == BACKEND_PATCHRIGHT:
        if humanize:
            logger.debug("browser_backend: humanize is CloakBrowser-only; ignored")
        return _launch_patchright(config, headless, proxy, args, **kwargs)
    if backend == BACKEND_CAMOUFOX:
        return _launch_camoufox(headless, proxy, args, humanize, **kwargs)
    return _launch_cloakbrowser(headless, proxy, args, humanize, **kwargs)


def launch_persistent_context(
    user_data_dir: str,
    *,
    headless: bool | None = None,
    proxy: Any = None,
    args: list[str] | None = None,
    humanize: bool = True,
    config: Any = None,
    launch_if_needed: bool = False,
    **kwargs: Any,
) -> Any:
    """Launch the resolved backend with a persistent profile (BrowserContext)."""
    backend = resolve_backend(config)
    headless = _headless(config, headless)
    if backend != BACKEND_EGO_LITE and not is_available(backend, config):
        raise BrowserBackendUnavailable(
            f"browser backend '{backend}' is not installed. "
            "Install patchright, or an optional extra: "
            "pip install 'instsci[cloakbrowser]' / 'instsci[camoufox]'."
        )
    if backend == BACKEND_EGO_LITE:
        return _launch_ego_lite_persistent(
            config, headless=headless, launch_if_needed=launch_if_needed, **kwargs
        )
    if backend == BACKEND_PATCHRIGHT:
        if humanize:
            logger.debug("browser_backend: humanize is CloakBrowser-only; ignored")
        return _launch_patchright_persistent(
            config, user_data_dir, headless, proxy, args, **kwargs
        )
    if backend == BACKEND_CAMOUFOX:
        return _launch_camoufox_persistent(
            user_data_dir, headless, proxy, args, humanize, **kwargs
        )
    return _launch_cloakbrowser_persistent(
        user_data_dir, headless, proxy, args, humanize, **kwargs
    )


def browser_info(config: Any = None) -> dict[str, Any]:
    """Diagnostic summary for CLI/MCP ``doctor`` output."""
    backend = resolve_backend(config)
    info: dict[str, Any] = {
        "backend": backend,
        "available": is_available(backend, config),
        "platform": platform.system(),
    }
    if backend == BACKEND_EGO_LITE:
        info["cdp_url"] = ego_lite_cdp_url(config)
        info["executable"] = _ego_lite_executable(config)
        info["note"] = (
            "ego-lite is a closed-source desktop browser; enable its remote "
            "debugging port (default probe: 9351, 9222) before use"
        )
    elif backend == BACKEND_CLOAKBROWSER:
        info["version"] = _cloakbrowser_dist_version()
    return info
