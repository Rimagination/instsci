import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from typer.testing import CliRunner

from instsci.cli import app
from instsci.config import Config
from instsci.schools import get_school, list_schools, search_schools


class SchoolTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        directory = patch("instsci.config.DEFAULT_BASE_DIR", base)
        directory.start()
        self.addCleanup(directory.stop)
        self.path = base / "schools.json"

    def write_entries(self, entries):
        self.path.write_text(json.dumps({"Local": entries}), encoding="utf-8-sig")

    def test_shisu_aliases_select_one_canonical_school(self):
        school = get_school("上海外国语大学")
        self.assertEqual(school.host, "https://webvpn.shisu.edu.cn")
        self.assertEqual(school.school_type, "webvpn")
        self.assertEqual(get_school("Shanghai International Studies University"), school)
        self.assertEqual(get_school(" sisu "), school)
        self.assertEqual(search_schools("International Studies University"), [school])
        with self.assertRaises(ValueError):
            get_school("  ")

    def test_override_replaces_whole_record_and_reloads_after_edit_and_removal(self):
        original = get_school("上海外国语大学")
        size = len(list_schools())
        self.write_entries({original.name: {"host": "portal.example", "type": "atrust"}})
        self.assertEqual(get_school(original.name).school_type, "atrust")
        self.assertEqual(len(list_schools()), size)
        self.assertEqual(search_schools("webvpn.shisu.edu.cn"), [])
        self.write_entries({original.name: {"host": "changed.example"}})
        self.assertEqual(get_school(original.name).host, "https://changed.example")
        self.assertEqual(get_school(original.name).school_type, "webvpn")
        self.path.unlink()
        self.assertEqual(get_school(original.name), original)

    def test_invalid_records_do_not_hide_valid_entries_or_log_secrets(self):
        self.write_entries({
            "Valid": {"host": "valid.example", "crypto_key": "k" * 16, "crypto_iv": "i" * 16},
            "Broken": {"host": "invalid.example", "crypto_key": "bad-secret"},
            "Unsafe": {"host": "https://user:private@example.edu"},
            "Invalid": {"host": "file:///invalid"},
            "Bad type": {"host": "example.edu", "type": "unknown"},
            "Bad host": {"host": 123},
            "Missing": None,
        })
        with self.assertLogs("instsci.schools", "WARNING") as logs:
            local = search_schools("Local")
        self.assertEqual([s.name for s in local], ["Valid"])
        self.assertEqual((local[0].key, local[0].iv), (b"k" * 16, b"i" * 16))
        self.assertNotIn("bad-secret", str(logs.output))
        self.assertNotIn("private", str(logs.output))
        for invalid in ("{", "[]"):
            self.path.write_text(invalid, encoding="utf-8")
            with self.assertLogs("instsci.schools", "WARNING"):
                self.assertEqual(get_school("SISU").province, "上海")

    def test_cli_and_mcp_share_custom_entries_and_clear_previous_access_url(self):
        from instsci.mcp_server import configure_school

        self.write_entries({
            "College": {"type": "atrust", "host": "vpn.example", "gateway": "connect.example"},
            "Campus": {"type": "easyconnect", "host": "campus.example"},
            "Library": {"type": "ezproxy", "host": "https://library.example/login?url="},
        })
        runner = CliRunner()
        result = runner.invoke(app, ["schools", "College"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("College", result.output)
        result = runner.invoke(app, ["config-cmd", "--school", "College"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("connect.example", result.output)
        self.assertEqual(Config.load().webvpn_base_url, "https://vpn.example")
        with patch("instsci.mcp_server._reset_fetcher"):
            asyncio.run(configure_school("Library"))
        cfg = Config.load()
        self.assertEqual(cfg.ezproxy_base_url, "https://library.example/login?url=")
        self.assertEqual(cfg.webvpn_base_url, "")
        result = runner.invoke(app, ["setup", "--school", "Campus"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(Config.load().webvpn_base_url, "https://campus.example")
        self.assertEqual(Config.load().ezproxy_base_url, "")
