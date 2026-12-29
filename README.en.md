<p align="center">
  <img src="assets/brand/instsci-logo-ai.png" alt="InstSci" width="720">
</p>

<div align="center">

# InstSci

[简体中文](./README.md) · **English**

**Academic paper retrieval with institutional access.** InstSci checks for open copies first. If a subscription is required, sign in through your own library in a visible browser. Use the CLI or connect the MCP server to an agent.

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.1.0-blue.svg" alt="Version 0.1.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-%3E%3D3.10-blue.svg" alt="Python >=3.10"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/MCP-compatible-blue.svg" alt="MCP compatible">
</p>

[Quick start](#quick-start) · [Offline queues](#lists-and-offline-queues) · [Access and compliance](#access-and-compliance)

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

Configure your institution locally. Replace the example name and DOI with your own institution and a paper you have access to.

```bash
instsci setup --school "Your Institution"
instsci fetch "10.1038/s41586-020-2649-2"
```

Use `papers` with a checked DOI list. Choose either the foreground or the detached command. Replace `JOB_ID` with the actual identifier when inspecting a background job.

```bash
instsci papers dois.txt --publisher auto --output ./runs/papers
instsci papers dois.txt --publisher auto --output ./runs/papers --detach
instsci jobs status
instsci jobs tail JOB_ID
instsci jobs resume JOB_ID
```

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

`papers --publisher auto` recognizes Emerald (`10.1108/`) and Taylor & Francis (`10.1080/`). You can also pass `--publisher emerald` or `--publisher tandfonline`. Aliases and automatic selection use the same publisher session. Split mixed lists with `instsci queue` first. Confirm access and PDF capture in the visible browser.

`batch`, `papers`, and `publisher-batch` accept UTF-8 TXT/CSV/TSV inputs, normalize DOI links, and deduplicate DOIs. Tables support `doi,title,published,url` columns, with `identifier` and `year` aliases. Titles are passed to the browser workflow.

```bash
instsci queue references.csv --output ./runs/reading-queue
```

Use a new output directory. The offline planner writes publisher CSVs and `queue.json` with counts, unresolved rows, and command argument arrays. Unknown publisher DOIs go to `unknown.csv` for explicit publisher selection. Prefix predictions are routing hints; access evidence comes from the visible browser workflow. Export XLSX/BibTeX/RIS to a DOI table first. ScanSci `channel` and `oa_url` columns do not change InstSci access routes. Download commands stop on unresolved rows so they can be corrected before a run.

After reviewing the queue, run the following only if it produced `acs.csv` and you have access to these papers.

```bash
instsci papers ./runs/reading-queue/acs.csv --publisher acs --institution "Your Institution"
```

See the [ScanSci PDF comparison](docs/scansci-adoption.md) for workflow differences.

## Access And Compliance

InstSci never asks for your password. When SSO, 2FA, CAPTCHA, or publisher verification appears, complete it manually in the visible CloakBrowser window. HTTP diagnostics are preflight checks only; final publisher PDF availability should come from a visible browser-backed workflow.

Login persistence is local. InstSci reuses the persistent CloakBrowser profile directory and the long-lived publisher broker so cookies, localStorage, IndexedDB, cache, and live browser state can survive normal batch work. It also remembers the latest configured subscription institution name and optional Chinese/English aliases in local config so later closed-access runs do not ask again.

InstSci does not store your institution password, and exported cookie files are not treated as a complete login state. Runtime state such as `config.json`, `cookies.json`, `chrome-profile/`, `carsi_cookies/`, broker queues, and `runs/` output should remain local and is ignored by Git.

## Advanced Usage

### Highlights

- Open Access first: Unpaywall, arXiv, and OpenAIRE candidates; Semantic Scholar search and publisher metadata.
- Institutional access support: Shibboleth, OpenAthens, CARSI, WebVPN, EZproxy, and similar routes.
- Publisher workflows: ACM, ACS, AIP, IEEE, IOP, Nature, Oxford, RSC, ScienceDirect, Springer, Wiley, and more.
- Batch downloads with a visible CloakBrowser session to reduce repeated sign-ins.
- Agent-ready MCP server via `instsci-mcp`.

### Recovery and Open Access Fallback

Known transient publisher failures receive one sequential retry pass after a 30-second cooldown, with 5 seconds between records. `--no-retry` disables it. Broker retries retain the same visible browser context. Use `instsci jobs resume JOB_ID --transient-only` to select temporary failures; ordinary resume keeps all unfinished records. Login, CAPTCHA, entitlement and unknown failures require attention.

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

InstSci caches the CloakBrowser binary inside `instsci/_browsers/cloakbrowser`; that directory is not committed to Git.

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
