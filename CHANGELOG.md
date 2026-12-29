# Changelog

## Unreleased

- Recognize Emerald and Taylor & Francis in DOI lists, offline queues, publisher sessions and MCP. This covers routing, with institutional downloads still awaiting browser verification. (#17)
- Add Shanghai International Studies University and load user overrides from `~/.instsci/schools.json` across upgrades. (#18, #19)
- Prefer EGO Lite on Windows and macOS. Keep explicit browser choices, compatible live sessions and managed direct connections for campus access.
- Run mixed publisher lists in one visible session. Track individual DOI checkpoints and verify files again when resuming.
- Share article identity checks across browser and OA paths. Separate uncertain documents from verified PDFs.
- Add a local dashboard, manual handoff controls, network diagnostics and read-only MCP progress.
- Import RIS, JSON and ScanSci queues. Add optional XLSX and BibTeX readers. Exchange item lists and attachment preview inputs with EasyZot offline.

## 0.3.0

- Added a unified browser backend layer (`instsci/browser_backend.py`):
  `patchright` (default), `cloakbrowser`, `camoufox`, and `ego-lite` over CDP.
- `cloakbrowser` is now an optional extra (`instsci[cloakbrowser]`);
  `camoufox` is available as `instsci[camoufox]`. The base install uses the
  open-source `patchright` backend.
- Added `ego-lite` support: attach to a running Citro Labs ego lite browser via
  its remote debugging port. InstSci reuses the user's context and never kills
  the app or closes existing windows.
- Added `instsci browser-doctor` and per-command browser options:
  `--browser-backend`, `--browser-headless`, `--ego-lite-cdp-url`,
  `--ego-lite-executable`.
- Refactored `publisher_batch`, `auth`, `carsi`, and `session_broker` to use
  the backend layer instead of importing CloakBrowser directly.
- Renamed the institutional policy verdict identifier from
  `visible_cloakbrowser` to `visible_browser`, and updated the publisher matrix
  wording to be backend-agnostic. The MCP plan payload now uses
  `workflow=visible_browser` and `requires_visible_browser`; update clients
  that matched the old keys.
- Added GitHub Actions CI for Ubuntu/Windows/macOS and Python 3.10–3.13.
- Kept InstSci grey-source-free: no Sci-Hub, LibGen, SciBban, or Tor code was
  ported from scansci-pdf.
