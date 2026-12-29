"""Long-lived publisher browser session broker.

The broker keeps one browser context alive per compatible profile and
accepts DOI batch jobs through a small file queue. It intentionally stores no
cookie values in the broker state.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable
from uuid import uuid4

from .artifacts import write_json
from .config import DEFAULT_BASE_DIR
from .publisher_profiles import publisher_profile_key


BROKER_ROOT = DEFAULT_BASE_DIR / "brokers"


@dataclass
class BrokerState:
    publisher: str
    profile_dir: str
    pid: int
    queue_dir: str
    started_at: str
    ttl_seconds: int
    heartbeat_at: str = ""
    backend: str = ""
    scope: str = ""
    verified_publishers: list[str] = field(default_factory=list)
    network: str = ""
    protocol: int = 2


def session_scope(config: Any, institution: str, backend: str) -> str:
    """Match browser settings and institution without recording credentials or CDP URLs."""
    settings = [
        backend, os.path.normcase(str(Path(config.chrome_profile_dir).expanduser().resolve())),
        institution.casefold().strip(),
        getattr(config, "publisher_network", "auto"),
        config.browser_executable if backend == "patchright" else "",
    ]
    if backend == "ego-lite":
        from .browser_backend import ego_profile
        settings.extend([config.ego_lite_cdp_url.rstrip("/"), str(ego_profile(config)), config.ego_lite_executable])
    return hashlib.sha256(json.dumps(settings).encode()).hexdigest()


def select_broker(publisher: str, config: Any, institution: str) -> str:
    """Reuse an authorized session only within the selected browser."""
    from .browser_backend import profile_for_backend, resolve_backend

    preferred = resolve_backend(config)
    profile = profile_for_backend(config, preferred)
    conflict = ""
    candidates = []
    occupied = set()
    for path in BROKER_ROOT.glob("*/state.json"):
        owner = path.parent.name
        state = load_broker_state(owner)
        if not state or not _broker_alive(state):
            continue
        occupied.add(owner)
        backend = state.get("backend") or "patchright"
        if backend != preferred:
            continue
        stored = state.get("profile_dir") or ""
        # Older EGO brokers recorded the Chrome profile base instead.
        same_profile = stored and any(
            Path(stored).expanduser().resolve() == Path(path).expanduser().resolve()
            for path in (profile, config.chrome_profile_dir) if path
        )
        # Older brokers did not record the identity. A matching PID or directory
        # alone cannot establish which institution authorized that browser.
        if broker_stop_path(owner).exists() or state.get("scope") != session_scope(config, institution, backend):
            if same_profile or (backend == "ego-lite" and not profile):
                conflict = owner
            continue
        verified = publisher in state.get("verified_publishers", [])
        candidates.append((0 if verified else 1, owner))
    if candidates:
        return min(candidates)[1]
    if conflict:
        raise ValueError(
            f"Browser session '{conflict}' uses this profile with a different or unknown identity or settings. "
            "Choose a separate profile or stop that session first."
        )
    if publisher not in occupied:
        return publisher
    return f"{publisher}--{preferred}-{session_scope(config, institution, preferred)[:12]}"


def broker_key(publisher: str) -> str:
    try:
        return publisher_profile_key(publisher)
    except ValueError:
        # Keep standalone broker names usable outside the publisher registry.
        return "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in publisher.strip().lower())


def broker_dir(publisher: str) -> Path:
    return BROKER_ROOT / broker_key(publisher)


def broker_state_path(publisher: str) -> Path:
    return broker_dir(publisher) / "state.json"


def broker_stop_path(publisher: str) -> Path:
    return broker_dir(publisher) / "stop"


def load_broker_state(publisher: str) -> dict[str, Any] | None:
    path = broker_state_path(publisher)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_broker_state(state: BrokerState) -> None:
    path = broker_state_path(state.publisher)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, asdict(state))


def pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _pid_is_running_windows(pid)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _pid_is_running_windows(pid: int) -> bool:
    """Probe a Windows process without sending a signal."""
    try:
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, ValueError):
        return False


def _broker_alive(state: dict[str, Any]) -> bool:
    # The OS can recycle a PID after the browser worker has exited.
    try:
        started = datetime.fromisoformat(state["started_at"])
        age = (datetime.now(started.tzinfo) - started).total_seconds()
        return 0 <= age < int(state["ttl_seconds"]) and pid_is_running(int(state["pid"]))
    except (KeyError, TypeError, ValueError):
        return False


def broker_is_running(publisher: str) -> bool:
    state = load_broker_state(publisher)
    if not state:
        return False
    return not broker_stop_path(publisher).exists() and _broker_alive(state)


def start_broker_process(
    *,
    publisher: str,
    browser_profile: str,
    institution: str,
    ttl_seconds: int,
    cwd: str | Path,
    browser_backend: str = "",
    publisher_network: str = "auto",
    browser_headless: bool = False,
    ego_lite_cdp_url: str = "",
    ego_lite_executable: str = "",
) -> subprocess.Popen[Any]:
    root = broker_dir(publisher)
    root.mkdir(parents=True, exist_ok=True)
    broker_stop_path(publisher).unlink(missing_ok=True)
    stdout = root / "broker.out.log"
    stderr = root / "broker.err.log"
    args = [
        sys.executable,
        "-m",
        "instsci.cli",
        "session-broker-run",
        "--publisher",
        publisher,
        "--browser-profile",
        browser_profile,
        "--institution",
        institution,
        "--ttl",
        str(ttl_seconds),
    ]
    if browser_backend:
        args += ["--browser-backend", browser_backend]
    args += ["--network", publisher_network]
    if browser_headless:
        args.append("--browser-headless")
    if ego_lite_cdp_url:
        args += ["--ego-lite-cdp-url", ego_lite_cdp_url]
    if ego_lite_executable:
        args += ["--ego-lite-executable", ego_lite_executable]
    return subprocess.Popen(
        args,
        cwd=str(cwd),
        stdout=stdout.open("a", encoding="utf-8"),
        stderr=stderr.open("a", encoding="utf-8"),
        stdin=subprocess.DEVNULL,
    )


def submit_broker_job(
    *,
    publisher: str,
    records: list[dict[str, Any]],
    output_dir: str,
    institution: str,
    login_timeout: int,
    pdf_timeout: int,
    post_login_hold: int,
    post_run_hold: int,
    carsi_portal_preauth: bool,
    timeout_seconds: int,
    institution_aliases: list[str] | None = None,
    include_supplementary: bool = False,
    supplementary_only: bool = False,
    supplementary_fast: bool = False,
    retry_failed: bool = True,
    target_verified: int | None = None,
    attempt_cache: str = "",
    skip_attempted: bool = False,
    target_publisher: str = "",
    routes: dict[str, str] | None = None,
    tracking: dict | None = None,
    on_submitted: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    queued = enqueue_broker_job(
        target_publisher=target_publisher, routes=routes, tracking=tracking,
        publisher=publisher,
        records=records,
        output_dir=output_dir,
        institution=institution,
        institution_aliases=institution_aliases or [],
        login_timeout=login_timeout,
        pdf_timeout=pdf_timeout,
        post_login_hold=post_login_hold,
        post_run_hold=post_run_hold,
        carsi_portal_preauth=carsi_portal_preauth,
        include_supplementary=include_supplementary,
        supplementary_only=supplementary_only,
        supplementary_fast=supplementary_fast,
        retry_failed=retry_failed,
        target_verified=target_verified,
        attempt_cache=attempt_cache,
        skip_attempted=skip_attempted,
    )
    if on_submitted and queued.get("job"):
        on_submitted(queued["job"])
    return wait_for_broker_job(
        publisher=publisher,
        job_id=str(queued["id"]),
        done_path=Path(str(queued["done_path"])),
        timeout_seconds=timeout_seconds,
    )


def enqueue_broker_job(
    *,
    publisher: str,
    records: list[dict[str, Any]],
    output_dir: str,
    institution: str,
    login_timeout: int,
    pdf_timeout: int,
    post_login_hold: int,
    post_run_hold: int,
    carsi_portal_preauth: bool = False,
    institution_aliases: list[str] | None = None,
    include_supplementary: bool = False,
    supplementary_only: bool = False,
    supplementary_fast: bool = False,
    retry_failed: bool = True,
    target_verified: int | None = None,
    attempt_cache: str = "",
    skip_attempted: bool = False,
    target_publisher: str = "",
    job_id: str | None = None,
    routes: dict[str, str] | None = None,
    all_records: list[dict] | None = None,
    resume_from: str = "",
    tracking: dict | None = None,
) -> dict[str, Any]:
    """Write a broker queue job without waiting for completion."""
    state = load_broker_state(publisher)
    if not state:
        raise RuntimeError(f"No broker state for {publisher}")
    if (target_publisher == "auto" or resume_from) and state.get("protocol", 1) < 2:
        raise RuntimeError(f"Broker {publisher} predates mixed and resumed jobs. Restart it after active work finishes.")
    queue_dir = Path(str(state["queue_dir"]))
    queue_dir.mkdir(parents=True, exist_ok=True)
    job_id = job_id or uuid4().hex
    job_path = queue_dir / f"{job_id}.json"
    done_path = queue_dir / f"{job_id}.done.json"
    job = {
        "id": job_id,
        "publisher": target_publisher or publisher,
        "scope": state.get("scope", ""),
        "routes": routes or {},
        "all_records": all_records or [],
        "resume_from": str(Path(resume_from).resolve()) if resume_from else "",
        "records": records,
        "output_dir": str(Path(output_dir).resolve()),
        "institution": institution,
        "institution_aliases": list(institution_aliases or []),
        "login_timeout": login_timeout,
        "pdf_timeout": pdf_timeout,
        "post_login_hold": post_login_hold,
        "post_run_hold": post_run_hold,
        "carsi_portal_preauth": bool(carsi_portal_preauth),
        "include_supplementary": bool(include_supplementary),
        "supplementary_only": bool(supplementary_only),
        "supplementary_fast": bool(supplementary_fast),
        "retry_failed": bool(retry_failed),
        "target_verified": int(target_verified or 0),
        "attempt_cache": str(Path(attempt_cache).resolve()) if attempt_cache else "",
        "skip_attempted": bool(skip_attempted),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    queued = {
        "id": job_id,
        "publisher": publisher,
        "job_path": str(job_path),
        "done_path": str(done_path),
        "queue_dir": str(queue_dir),
        "created_at": job["created_at"],
    }
    if tracking is not None:
        from .job_store import create_job
        metadata = {k: value for k, value in job.items()
                    if k not in {"id", "created_at", "all_records", "scope"}}
        metadata["records"] = all_records or records
        queued["job"] = create_job(
            **metadata, **tracking, broker_publisher=publisher, broker_job=queued,
            browser_backend=state.get("backend") or "patchright",
        )
        job["parent_job_id"] = tracking.get("parent_job_id", "")
    write_json(job_path, job)
    return queued


def wait_for_broker_job(
    *,
    publisher: str,
    job_id: str,
    done_path: Path,
    timeout_seconds: int,
) -> dict[str, Any]:
    """Wait for a queued broker job to finish and return its summary."""
    from .job_control import control_dir

    pause = control_dir(done_path.with_name(job_id + ".json")) / "pause"
    remaining = float(max(1, timeout_seconds))
    while True:
        if done_path.is_file():
            return json.loads(done_path.read_text(encoding="utf-8"))
        if not broker_is_running(publisher):
            # A broker can atomically publish a final receipt just before exit.
            if done_path.is_file():
                continue
            raise RuntimeError(f"Broker for {publisher} stopped before job completed")
        if remaining <= 0:
            break
        paused = pause.is_file()
        started = time.monotonic()
        time.sleep(min(2.0, remaining))
        if not paused:
            remaining -= time.monotonic() - started
    raise TimeoutError(f"Broker job timed out after {timeout_seconds}s: {job_id}")
