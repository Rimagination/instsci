"""Unified browser backend for InstSci.

The institutional workflow needs a visible Playwright-compatible browser. This
module keeps the rest of InstSci independent of which engine provides it:

- ``auto`` (default): start EGO Lite if installed, otherwise use Chrome.
- ``patchright``: Apache-2.0 Playwright fork with a patched driver;
  drives the local Chrome or its bundled Chromium.
- ``cloakbrowser``: optional stealth Chromium backend (``[cloakbrowser]`` extra).
- ``camoufox``: optional anti-detect Firefox backend (``[camoufox]`` extra).
- ``ego-lite``: use an isolated EGO Lite process or a user-specified CDP
  endpoint. Never close an attached browser.

All backends expose the same sync API surface used by InstSci:
``launch()`` returns a Playwright ``Browser`` and
``launch_persistent_context()`` returns a ``BrowserContext``.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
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
DEFAULT_BACKEND = "auto"
EGO_DOWNLOAD_URL = "https://lite.ego.app/"

CLOAKBROWSER_REQUIRED_MIN = (0, 5, 9)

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
    name = str(_get(config, "browser_backend", DEFAULT_BACKEND) or DEFAULT_BACKEND).strip().lower()
    return BACKEND_PATCHRIGHT if name == "chrome" else name


def publisher_network(config: Any) -> str:
    value = str(_get(config, "publisher_network", "auto") or "auto").lower().strip()
    if value not in {"auto", "direct", "system"}:
        raise ValueError("Publisher network must be auto, direct or system.")
    return value


def publisher_launch_args(config: Any) -> list[str]:
    """Keep campus routing local to a browser started for publisher work."""
    mode = publisher_network(config)
    if mode == "system":
        return []
    if resolve_backend(config) == BACKEND_CAMOUFOX:
        if mode == "direct":
            raise BrowserBackendUnavailable("Direct publisher networking requires a managed Chromium browser.")
        return []
    return ["--no-proxy-server"]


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
    """Return only explicitly configured endpoints, never unrelated browsers."""
    configured = str(_get(config, "ego_lite_cdp_url", "") or "").strip()
    if configured and not configured.startswith(("http://", "https://")):
        configured = "http://" + configured
    return configured.rstrip("/")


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
    candidates = []
    if platform.system() == "Windows":
        for var in ("ProgramFiles", "LOCALAPPDATA", "ProgramFiles(x86)"):
            if os.getenv(var):
                candidates.append(Path(os.environ[var]) / "Citro Labs/ego lite/Application/ego.exe")
    elif platform.system() == "Darwin":
        import plistlib

        for base in (Path("/Applications"), Path.home() / "Applications"):
            bundle = base / "ego lite.app/Contents"
            try:
                with (bundle / "Info.plist").open("rb") as f:
                    binary = plistlib.load(f).get("CFBundleExecutable")
                if isinstance(binary, str) and binary and Path(binary).name == binary:
                    candidates.append(bundle / "MacOS" / binary)
            except (OSError, plistlib.InvalidFileException):
                pass
            candidates.append(bundle / "MacOS/ego lite")
    for path in candidates:
        if path.is_file():
            return str(path)
    # The ego-browser CLI is not the desktop Chromium executable.
    for name in ("ego-lite", "ego lite"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def managed_ego(config: Any) -> bool:
    return not str(_get(config, "ego_lite_cdp_url", "") or "").strip()


def ego_profile(config: Any, profile_dir: str | None = None) -> Path:
    configured = _get(config, "ego_lite_user_data_dir", "")
    if configured:
        return Path(configured).expanduser().resolve()
    base = Path(profile_dir or _get(config, "chrome_profile_dir", "") or
                (Path.home() / ".instsci/chrome-profile")).expanduser().resolve()
    if base == (Path.home() / ".instsci/chrome-profile").resolve():
        # Keep the original InstSci EGO profile across upgrades and restarts.
        return base.with_name("ego-lite-profile")
    return base.with_name(base.name + "-ego-lite")


def profile_for_backend(config: Any, backend: str) -> str:
    """Show the directory actually owned by this backend, if known."""
    if backend == BACKEND_EGO_LITE:
        return str(ego_profile(config)) if managed_ego(config) else ""
    return str(_get(config, "chrome_profile_dir", ""))


def is_available(name: str | None = None, config: Any = None) -> bool:
    """Whether a backend can be used on this machine."""
    name = (name or _backend_name(config)).strip().lower()
    if name == "auto":
        return is_available(resolve_backend(config), config)
    if name == "chrome":
        name = BACKEND_PATCHRIGHT
    if name == BACKEND_PATCHRIGHT:
        return _package_available("patchright")
    if name == BACKEND_CLOAKBROWSER:
        return _package_available("cloakbrowser")
    if name == BACKEND_CAMOUFOX:
        return _package_available("camoufox")
    if name == BACKEND_EGO_LITE:
        if platform.system() not in ("Windows", "Darwin"):
            return False
        configured = str(_get(config, "ego_lite_cdp_url", "") or "").strip()
        if configured:
            if _backend_name(config) == "auto" and publisher_network(config) == "direct":
                return False
            if not configured.startswith(("http://", "https://")):
                configured = "http://" + configured
            return _probe_cdp(configured.rstrip("/"))
        exe = _ego_lite_executable(config)
        return bool(exe and (Path(exe).is_file() or shutil.which(exe)))
    return False


def resolve_backend(config: Any = None) -> str:
    """Honor a pinned browser. Automatic mode prefers EGO Lite, then Chrome."""
    requested = _backend_name(config)
    if requested in BACKENDS:
        return requested
    if requested != DEFAULT_BACKEND:
        logger.warning("browser_backend: unknown backend %r, using %s", requested, DEFAULT_BACKEND)
    for backend in (BACKEND_EGO_LITE, BACKEND_PATCHRIGHT, BACKEND_CLOAKBROWSER, BACKEND_CAMOUFOX):
        if is_available(backend, config):
            return backend
    return BACKEND_PATCHRIGHT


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
# EGO Lite
# ---------------------------------------------------------------------------

def _prepare_ego_profile(profile: Path, *, managed: bool) -> None:
    """Initialize only InstSci's dedicated browser, without replacing user settings."""
    profile.mkdir(parents=True, exist_ok=True)
    if not managed:
        return
    # EGO Lite has a separate desktop onboarding flow. --no-first-run alone
    # only controls the Chromium first-run UI. Existing files always win.
    for name, initial in (
        ("ego_config.json", '{"not_first_run":true}'),
        ("Local State", '{"ego":{"welcome_page_shown":true}}'),
    ):
        try:
            with (profile / name).open("x", encoding="utf-8") as f:
                f.write(initial)
        except FileExistsError:
            pass


def _ego_lite_start(
    config: Any,
    *,
    headless: bool,
    launch_if_needed: bool,
    direct: bool = False,
    profile_dir: str | None = None,
) -> tuple[Any, Any, subprocess.Popen[Any] | None, str]:
    """Connect to ego lite over CDP.

    Returns (playwright_driver, browser, launched_process_or_None, url). The
    driver/browser belong to this call; the caller must stop the driver on
    release. ``launched_process`` is non-None only when InstSci started the
    app and therefore owns its lifetime.
    """
    if platform.system() == "Linux":
        raise BrowserBackendUnavailable(
            "EGO Lite requires Windows or macOS. Use --browser-backend chrome on Linux."
        )

    managed = managed_ego(config)
    url = "" if managed else ego_lite_cdp_url(config)
    process: subprocess.Popen[Any] | None = None
    port = 0

    # An explicit loopback endpoint can also designate the port of a new
    # dedicated instance. Never replace or relaunch a remote CDP browser.
    if url and launch_if_needed and _get(config, "ego_lite_cdp_url", ""):
        from urllib.parse import urlparse

        endpoint = urlparse(url)
        if (endpoint.scheme == "http" and endpoint.hostname in {"localhost", "127.0.0.1"}
                and endpoint.port and not endpoint.path and not _probe_cdp(url)):
            port = endpoint.port
            url = ""
    if url and direct and publisher_network(config) == "direct":
        raise BrowserBackendUnavailable(
            "Cannot change the network of an existing EGO Lite session. Use a dedicated "
            "auto-launch profile and unused loopback port, or choose --network system."
        )

    if not url and (launch_if_needed or managed):
        executable = _ego_lite_executable(config)
        if not executable:
            raise BrowserBackendUnavailable(
                f"Install EGO Lite from {EGO_DOWNLOAD_URL} or set ego_lite_executable."
            )
        if managed:
            # Do not attach to another program listening on a common CDP port.
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
        profile = ego_profile(config, profile_dir)
        dedicated = managed and not _get(config, "ego_lite_user_data_dir", "")
        _prepare_ego_profile(profile, managed=dedicated)
        command = [
            executable, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check",
        ]
        if direct:
            command.append("--no-proxy-server")
        if headless:
            command.append("--headless=new")
        if dedicated:
            command.extend(["--disable-metrics", "about:blank"])
        logger.info("browser_backend: starting ego lite on an isolated local endpoint")
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        deadline = time.time() + float(_get(config, "ego_lite_launch_timeout", 20.0) or 20.0)
        while time.time() < deadline:
            if process.poll() is not None:
                raise BrowserLaunchError(
                    f"ego lite exited during startup (code {process.returncode})."
                )
            if _probe_cdp(f"http://127.0.0.1:{port}", timeout=0.5):
                url = f"http://127.0.0.1:{port}"
                break
            time.sleep(0.5)

    if not url:
        if process is not None:
            process.terminate()
        raise BrowserBackendUnavailable(
            "ego-lite is not reachable over CDP. Start ego lite with "
            "--remote-debugging-port=9351 (or enable the CDP port in Settings), "
            "then set ego_lite_cdp_url / --ego-lite-cdp-url."
        )

    pw = None
    try:
        try:
            from patchright.sync_api import sync_playwright
        except ImportError:
            from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(url, timeout=15_000)
    except Exception as exc:
        _release_ego_lite(pw, process)
        raise BrowserLaunchError("Could not connect to the EGO Lite browser endpoint.") from exc
    return pw, browser, process, url


def _release_ego_lite(pw: Any, process: subprocess.Popen[Any] | None, browser: Any = None) -> None:
    """Let our own browser flush its profile. Never close an attached browser."""
    if process is not None and process.poll() is None:
        try:
            if browser is not None:
                browser.new_browser_cdp_session().send("Browser.close")
        except Exception:
            # The connection can close before the command returns.
            pass
        try:
            process.wait(timeout=5 if browser is not None else 0)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
    if pw is not None:
        try:
            pw.stop()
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
        _release_ego_lite(pw, process, browser)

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
    direct: bool = False,
    profile_dir: str | None = None,
    **kwargs: Any,
) -> Any:
    pw, browser, process, url = _ego_lite_start(
        config, headless=headless, launch_if_needed=launch_if_needed, direct=direct, profile_dir=profile_dir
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
        _release_ego_lite(pw, process, browser)

    context.close = _close_with_cleanup  # type: ignore[method-assign]
    context._instsci_ego_lite = {  # type: ignore[attr-defined]
        "profile_dir": str(ego_profile(config, profile_dir)) if process is not None else "",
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
        try:
            return _launch_ego_lite(
                config, headless=headless, launch_if_needed=launch_if_needed, **kwargs
            )
        except (BrowserBackendUnavailable, BrowserLaunchError, OSError):
            if _backend_name(config) != "auto":
                raise
            logger.warning("EGO Lite could not start. Using Chrome.")
            backend = BACKEND_PATCHRIGHT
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
        try:
            return _launch_ego_lite_persistent(
                config, headless=headless, launch_if_needed=launch_if_needed,
                direct="--no-proxy-server" in (args or []), profile_dir=user_data_dir, **kwargs
            )
        except (BrowserBackendUnavailable, BrowserLaunchError, OSError):
            if _backend_name(config) != "auto":
                raise
            logger.warning("EGO Lite could not start. Using Chrome.")
            backend = BACKEND_PATCHRIGHT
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
        "preference": _backend_name(config),
        "backend": backend,
        "available": is_available(backend, config),
        "platform": platform.system(),
    }
    if backend == BACKEND_EGO_LITE:
        info["connection"] = "managed" if managed_ego(config) else "attach"
        if managed_ego(config):
            info["profile_dir"] = str(ego_profile(config))
        info["executable"] = _ego_lite_executable(config)
        info["note"] = (
            "Automatic mode launches an isolated profile. Explicit attachment uses a configured CDP endpoint."
        )
    elif backend == BACKEND_CLOAKBROWSER:
        info["version"] = _cloakbrowser_dist_version()
    return info
