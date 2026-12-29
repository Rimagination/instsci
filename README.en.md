<p align="center">
  <img src="assets/brand/instsci-logo-ai.png" alt="InstSci" width="720">
</p>

<div align="center">

# InstSci

[简体中文](./README.md) · **English**

**Retrieve papers with your institutional subscriptions.** Search for open copies or process a mixed reading list in a single visible browser session.

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.3.0-blue.svg" alt="Version 0.3.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-%3E%3D3.10-blue.svg" alt="Python >=3.10"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/MCP-compatible-blue.svg" alt="MCP compatible">
</p>

[Quick start](#quick-start) · [Browsers](#browser-backends) · [Reading lists](#lists-and-offline-queues) · [School settings](#add-or-update-a-school) · [Access and compliance](#access-and-compliance)

</div>

## Quick Start

Use Python 3.10 or newer with `pipx` or `uv`. Choose one command to install from GitHub.

```bash
pipx install git+https://github.com/Rimagination/instsci.git
# or
uv tool install git+https://github.com/Rimagination/instsci.git
```

Start with a metadata search. This example does not download papers.

```bash
instsci search "perovskite solar cells" --limit 10
```

**What to check** Review titles and DOIs before selecting a paper. A match alone does not establish access. Use your own subscription and authenticate manually in the visible browser when prompted.

## Retrieve One Paper or a Batch

Use `fetch` for one paper. To use a campus subscription, put one DOI per line in `dois.txt` and run `papers`. Try it without an institution name first.

```bash
instsci fetch "10.1038/s41586-020-2649-2"
instsci papers dois.txt --publisher auto --output ./runs/papers
```

For a background job, add `--detach`. The local dashboard lets you track progress, switch to a tab that needs attention and pause a job. Replace `JOB_ID` with the returned ID.

```bash
instsci papers references.csv --publisher auto --output ./runs/reading --detach
instsci dashboard
instsci jobs status
instsci jobs tail JOB_ID
```

### Browser Backends

InstSci defaults to [EGO Lite](https://lite.ego.app/) on Windows and macOS. Run `instsci setup` after installation for download guidance or `instsci setup --open-ego-download` to open the official site. Auto mode uses Chrome through Patchright on Linux or when EGO Lite is missing or cannot start.

Use `--browser-backend chrome` for one command, `instsci setup --browser-backend chrome` to save a preference, or `instsci setup --browser-backend auto` to restore the default. Existing preferences are respected. InstSci keeps the same browser during sign-in and verification.

Run `instsci browser-doctor` to check your installation. InstSci reuses a dedicated profile and compatible live sessions. Only supply `--ego-lite-cdp-url` to attach to an existing window. See [Browser backends](docs/browser-backends.md).

## Add or update a school

Search the built-in list with `instsci schools SISU`. Shanghai International Studies University also accepts its English or Chinese name. For new or changed entries, create `~/.instsci/schools.json` (`%USERPROFILE%\.instsci\schools.json` on Windows). It survives package upgrades.

```json
{
  "Local": {
    "Example University": {"host": "vpn.example.edu", "type": "atrust", "gateway": "connect.example.edu"},
    "Example Library": {"host": "https://proxy.example.edu/login?url=", "type": "ezproxy"}
  }
}
```

Replace the examples with the official addresses. Check the result with `instsci schools "Example University"`, then run `instsci config-cmd --school "Example University"`. Repeat the selection after editing an active address to update your saved settings. EasyConnect and aTrust require a local client login.

Group entries by region. Each local record replaces the entire built-in entry of the same name. Removing it restores the built-in entry. Supported types are `webvpn` (default), `easyconnect`, `atrust` and `ezproxy`. Optional fields include an `aliases` array of names and school-provided `crypto_key` and `crypto_iv`. Keep this file private and leave out login passwords.

## Lists And Offline Queues

`papers --publisher auto` handles mixed lists, including Emerald (`10.1108/`) and Taylor & Francis (`10.1080/`). For a single publisher you can also specify `--publisher emerald` or `--publisher tandfonline`. Routing alone cannot establish access.

A single visible session handles multiple publishers. Follow manual steps in the original browser tab. Use `instsci jobs resume JOB_ID` to recheck saved PDFs before retrying unfinished records. The new output keeps the original order and includes previously verified files.

Import TXT, CSV, TSV, RIS, JSON, a ScanSci `.queue` or an EasyZot item list. For XLSX and BibTeX, install the extra with `pip install -e ".[lists]"` in a source checkout. Tables can include `doi,title,published,authors,journal,url,source_id`. Repeated DOIs share a single download.

Find verified articles in `complete/pdfs/`, uncertain files in `complete/review/`, per-source receipts in `complete/handoff.tsv` and a ScanSci retry list in `complete/missing.queue`. For EasyZot items, `instsci export-easyzot ./runs/reading` prepares local attachment inputs. EasyZot handles library selection, attachment checks, authorization and any library changes.

To check the groups offline, use the following command.

```bash
instsci queue references.csv --output ./runs/reading-queue
```

Use a new directory. Each group gets a CSV file. `queue.json` records counts, unresolved rows and command arguments. Unknown publishers go to `unknown.csv`. Use `papers --no-resolve` to disable DOI redirect checks. ScanSci `channel` and `oa_url` columns do not change the access route.

After reviewing the queue, run the following only if it produced `acs.csv` and you have access to these papers.

```bash
instsci papers ./runs/reading-queue/acs.csv --publisher acs --institution "Your Institution"
```

See the [reading list guide](docs/reading-lists.md) and [ScanSci PDF comparison](docs/scansci-adoption.md).

## Access And Compliance

On a campus or institutional network, try `instsci papers dois.txt --publisher auto` first. A new managed Chromium browser uses a direct connection. Add `--institution` if the publisher requires sign-in. Use `--network system` for a required system proxy. See [publisher networking](docs/browser-backends.md#publisher-network).

InstSci never asks for your password. When SSO, 2FA, CAPTCHA, or publisher verification appears, complete it manually in the visible browser window. HTTP diagnostics are preflight checks only. Final publisher PDF availability should come from a visible browser-backed workflow.

Login persistence is local. InstSci reuses the persistent browser profile directory and the long-lived publisher broker so cookies, localStorage, IndexedDB, cache, and live browser state can survive normal batch work. It also remembers the latest configured subscription institution name and optional Chinese/English aliases in local config so later closed-access runs do not ask again.

InstSci does not store your institution password, and exported cookie files are not treated as a complete login state. Runtime state such as `config.json`, `cookies.json`, `chrome-profile/`, `carsi_cookies/`, broker queues, and `runs/` output should remain local and is ignored by Git.

## Advanced Usage

### Highlights

- Open Access first: Unpaywall, arXiv, and OpenAIRE candidates; Semantic Scholar search and publisher metadata.
- Institutional access support: Shibboleth, OpenAthens, CARSI, WebVPN, EZproxy, and similar routes.
- Publisher workflows: ACM, ACS, AIP, IEEE, IOP, Nature, Oxford, RSC, ScienceDirect, Springer, Wiley, and more.
- Reuse a visible browser session during batch downloads to reduce repeated sign-ins.
- Agent-ready MCP server via `instsci-mcp`.

### Recovery and Open Access Fallback

Known transient publisher failures receive one sequential retry pass after a 30-second cooldown, with 5 seconds between records. `--no-retry` disables it. Broker retries retain the same visible browser context. Use `instsci jobs resume JOB_ID --transient-only` to select temporary failures. Ordinary resume keeps all unfinished records. Login, CAPTCHA, entitlement and unknown failures require attention.

Generic fetching falls back to OpenAIRE Graph API v3 when Unpaywall does not yield sufficient text. Candidates must match the DOI and carry instance-level Open Access rights. Up to five candidates pass through the existing OA pipeline, byte validation and DOI/title matching. HTTP metadata requests respect bounded `Retry-After` waits. Publisher-specific `papers` runs keep their browser route.

### Elsevier Configuration

The Elsevier API key is a project-wide global setting. Configure it once for later ScienceDirect DOI retrieval; `--validate` only uses a sample DOI as a download smoke test. Inst Token is optional and should be set only when your library explicitly provides an Elsevier institutional token. Elsevier downloads prefer `view=FULL XML -> object/eid -> PDF`, using the direct route first so `api.elsevier.com` can use your campus, school VPN, rule VPN, or library exit.

Replace the placeholder in a private local terminal. Keep credentials out of conversations and shared logs.

```bash
instsci elsevier-setup --api-key YOUR_ELSEVIER_KEY --validate
```

### Install

For development, install an editable checkout.

```bash
git clone https://github.com/Rimagination/instsci.git
cd instsci
pip install -e .
```

The command and package name are both `instsci`.

One-line MCP and skill install:

```text
Install this MCP and skill: https://github.com/Rimagination/instsci
```

The optional CloakBrowser binary is cached in `instsci/_browsers/cloakbrowser`. Git ignores this directory.

MCP:

```bash
instsci-mcp
```

## License

[MIT](LICENSE)

## About the author

<p align="center">
  <a href="https://raw.githubusercontent.com/Rimagination/easygee/main/assets/readme/author-card.webp"><img src="https://raw.githubusercontent.com/Rimagination/easygee/main/assets/readme/author-card.webp" width="800" alt="Contact card for 川柏同学 with GitHub handle Rimagination and a WeChat QR code. Open the full-size image."></a>
</p>

## Star History

<p align="center">
  <a href="https://www.star-history.com/?repos=Rimagination%2Finstsci&amp;type=date&amp;legend=top-left">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=Rimagination%2Finstsci&amp;type=date&amp;legend=top-left&amp;theme=dark">
      <img src="https://api.star-history.com/svg?repos=Rimagination%2Finstsci&amp;type=date&amp;legend=top-left&amp;theme=light" width="720" alt="GitHub star history for Rimagination/instsci">
    </picture>
  </a>
</p>

[Open the interactive Star History chart](https://www.star-history.com/?repos=Rimagination%2Finstsci&type=date&legend=top-left)
