"""Configuration management for InstSci."""

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_BASE_DIR = Path.home() / ".instsci"


@dataclass
class Config:
    """InstSci configuration."""

    school: str = ""  # School name (use 'instsci schools' to list, or configure via MCP)
    webvpn_base_url: str = ""  # Legacy storage name for the campus access URL
    library_resolver: str = ""  # Optional HTTPS OpenURL base URL
    ezproxy_base_url: str = ""  # EZproxy URL prefix (e.g. http://eproxy.lib.hku.hk/login?url=)
    proxy_url: str = ""  # Legacy storage name for local SOCKS5 connector URL.
    email: str = ""  # Set via 'instsci config-cmd --email your@email.com'
    elsevier_api_key: str = ""  # Elsevier Developer Portal API key
    elsevier_inst_token: str = ""  # Optional Elsevier institutional token
    output_dir: str = ""
    cache_dir: str = ""
    cookie_path: str = ""
    chrome_profile_dir: str = ""
    browser_backend: str = "auto"  # automatic selection, or a pinned browser backend
    publisher_network: str = "auto"  # auto / direct / system, only for publisher downloads
    browser_headless: bool = False  # institutional SSO needs a visible window
    browser_humanize: bool = True  # CloakBrowser-only; ignored by the other backends
    browser_executable: str = ""  # optional Chrome/Chromium path for patchright
    ego_lite_cdp_url: str = ""  # e.g. http://127.0.0.1:9351
    ego_lite_executable: str = ""  # optional EGO Lite desktop executable
    ego_lite_auto_launch: bool = False
    ego_lite_user_data_dir: str = ""
    ego_lite_launch_timeout: float = 20.0
    carsi_enabled: bool = False  # Enable CARSI/Shibboleth federated auth
    carsi_idp_name: str = ""  # University name for CARSI WAYF (e.g. "中国海洋大学")
    institution_name_zh: str = ""  # User's subscription institution name in Chinese/local form
    institution_name_en: str = ""  # User's subscription institution name in English form
    carsi_cookie_dir: str = ""  # Per-publisher CARSI cookies
    request_delay_min: float = 2.0
    request_delay_max: float = 5.0

    def __post_init__(self):
        base = DEFAULT_BASE_DIR
        if not self.output_dir:
            self.output_dir = str(base / "papers")
        if not self.cache_dir:
            self.cache_dir = str(base / "cache")
        if not self.cookie_path:
            self.cookie_path = str(base / "cookies.json")
        if not self.chrome_profile_dir:
            self.chrome_profile_dir = str(base / "chrome-profile")
        if not self.carsi_cookie_dir:
            self.carsi_cookie_dir = str(base / "carsi_cookies")
        # Auto-resolve campus/library access URL from school if not set.
        if self.school and not self.webvpn_base_url and not self.ezproxy_base_url:
            try:
                from .schools import get_school
                entry = get_school(self.school)
                if entry.school_type == "ezproxy":
                    self.ezproxy_base_url = entry.host
                else:
                    self.webvpn_base_url = entry.host
            except ValueError:
                pass  # School not found; user must set manually

    def ensure_dirs(self):
        """Create all necessary directories."""
        for d in [self.output_dir, self.cache_dir, self.chrome_profile_dir, self.carsi_cookie_dir]:
            Path(d).mkdir(parents=True, exist_ok=True)
        Path(self.cookie_path).parent.mkdir(parents=True, exist_ok=True)

    def save(self, path: Path | None = None):
        """Save config to JSON file."""
        path = path or (DEFAULT_BASE_DIR / "config.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        """Load config from JSON file, falling back to defaults."""
        if path is None:
            path = DEFAULT_BASE_DIR / "config.json"
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
            except (json.JSONDecodeError, TypeError) as e:
                logger.warning("Failed to load config from %s: %s. Using defaults.", path, e)
        return cls()
