"""Cooperative commands for the owner of a visible browser job.

Only the broker touches the browser. A focus/skip request identifies one specific
wait, so late commands cannot act on the next paper or a new login window.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .artifacts import read_json, write_json


def control_dir(queue_file: Path) -> Path:
    return queue_file.parent / "controls" / queue_file.stem


def progress(queue_file: Path) -> dict:
    value = read_json(control_dir(queue_file) / "progress.json")
    return value if isinstance(value, dict) else {}


def request(queue_file: Path, action: str, *, wait_id: str = "") -> None:
    directory = control_dir(queue_file)
    if not queue_file.is_file():
        raise ValueError("The job is no longer active.")
    if action in {"pause", "cancel"}:
        write_json(directory / action, True)
    elif action == "continue":
        (directory / "pause").unlink(missing_ok=True)
    elif action in {"focus", "skip"}:
        current = progress(queue_file)
        if current.get("status") not in {"waiting", "paused"} or not current.get("wait_id"):
            raise ValueError("This job is not waiting for a browser interaction.")
        if wait_id and wait_id != current["wait_id"]:
            raise ValueError("The waiting tab changed. Refresh before acting.")
        if action == "skip" and not current.get("doi"):
            raise ValueError("No article is active.")
        write_json(directory / action, {"wait_id": current["wait_id"], "expires": time.time() + 30})
    else:
        raise ValueError("Unknown job action.")


class JobControl:
    def __init__(self, queue_file: Path, *, backend: str, network: str):
        self.directory = control_dir(queue_file)
        self._waiting_page = None
        self.data = {"browser": backend, "network": network, "publisher": "", "doi": "",
                     "status": "running", "stage": "starting", "wait_id": "", "host": "",
                     "wait_started_at": 0, "manual_waits": 0}

    def _update(self, **changes):
        if any(self.data.get(k) != value for k, value in changes.items()):
            self.data.update(changes, updated_at=datetime.now().isoformat(timespec="seconds"))
            write_json(self.directory / "progress.json", self.data)

    @property
    def canceled(self) -> bool:
        return (self.directory / "cancel").exists()

    def stage(self, stage: str, *, publisher: str = "", doi: str | None = None):
        self._waiting_page = None
        self._update(status="running", stage=stage, wait_id="", wait_started_at=0, host="", focus="",
                     publisher=publisher or self.data["publisher"], doi=self.data["doi"] if doi is None else doi)

    def _consume(self, action: str) -> bool:
        marker = self.directory / action
        if not marker.is_file():
            return False
        msg = read_json(marker, {})
        marker.unlink(missing_ok=True)
        return bool(isinstance(msg, dict) and msg.get("wait_id") and msg["wait_id"] == self.data["wait_id"]
                    and msg.get("expires", 0) > time.time())

    def poll(self, page=None, stage: str = "") -> tuple[str, float]:
        """Pause at a safe boundary, keeping browser events and the login timer alive."""
        wait = page is not None
        if wait:
            try:
                host = urlsplit(str(page.url)).hostname or ""
            except (AttributeError, ValueError):
                host = ""
            # A new tab on the same host must not inherit a queued skip.
            same = (self._waiting_page is page and self.data["stage"] == stage
                    and self.data["host"] == host and self.data["wait_id"])
            if not same:
                self._waiting_page = page
                self._update(stage=stage, host=host, wait_id=uuid4().hex, focus="",
                             wait_started_at=int(time.time()), manual_waits=self.data["manual_waits"] + 1)
        elif self._waiting_page is not None:
            self.stage(self.data["stage"])
        paused_at = None
        while True:
            if self.canceled:
                return "canceled", 0.0
            paused = (self.directory / "pause").exists()
            self._update(status="paused" if paused else "waiting" if wait else "running")
            if wait and self._consume("focus"):
                try:
                    page.bring_to_front()
                    self._update(focus="requested")
                except Exception:
                    self._update(focus="unavailable")
            if wait and self._consume("skip"):
                return "user_skipped", 0.0
            if not paused:
                return "", time.monotonic() - paused_at if paused_at is not None else 0.0
            if paused_at is None:
                paused_at = time.monotonic()
            if wait:
                page.wait_for_timeout(500)
            else:
                time.sleep(0.5)
