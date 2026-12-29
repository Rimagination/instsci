<p align="center">
  <img src="assets/brand/instsci-logo-ai.png" alt="InstSci" width="720">
</p>

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.3.0-blue.svg" alt="Version 0.3.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-%3E%3D3.10-blue.svg" alt="Python >=3.10"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/MCP-compatible-blue.svg" alt="MCP compatible">
</p>

[中文](#中文) | [English](#english)

## 中文

InstSci 是一个面向科研用户和 AI Agent 的论文获取工具。它优先查找开放获取全文；遇到需要订阅权限的论文时，会通过可见浏览器复用你自己的学校、图书馆或机构访问权限。

### 主要能力

- 开放获取优先：Unpaywall、arXiv、OpenAIRE 候选来源；支持 Semantic Scholar 检索与出版社元数据。
- 机构访问辅助：支持 Shibboleth、OpenAthens、CARSI、WebVPN、EZproxy 等常见路径。
- 出版社工作流：覆盖 ACM、ACS、AIP、IEEE、IOP、Nature、Oxford、RSC、ScienceDirect、Springer、Wiley 等。
- 批量下载：可保持可见浏览器会话，减少重复登录。
- Agent 友好：提供 `instsci-mcp`，可接入支持 MCP 的 AI 工具。

### 安装

推荐用户安装（发布到 PyPI 前请从 GitHub 安装）：

```bash
pipx install git+https://github.com/Rimagination/instsci.git
# or
uv tool install git+https://github.com/Rimagination/instsci.git
```

开发者安装：

```bash
git clone https://github.com/Rimagination/instsci.git
cd instsci
pip install -e .
instsci setup
```

当前命令和包名都是 `instsci`。

一句话安装 MCP 和 skill：

```text
帮我安装这个 mcp 和 skill：https://github.com/Rimagination/instsci
```

选择 `cloakbrowser` 后端时，内核会缓存在项目内的 `instsci/_browsers/cloakbrowser`，该目录不会提交到 Git。

### 浏览器后端

Windows 和 macOS 默认优先使用 [EGO Lite](https://lite.ego.app/)。安装后运行 `instsci setup`，缺少 EGO Lite 时会提示官网下载地址。也可以运行 `instsci setup --open-ego-download` 打开下载页。没有安装或启动失败时，自动模式会改用 Chrome（Patchright）。Linux 默认使用 Chrome。

用 `--browser-backend chrome` 临时指定浏览器，用 `instsci setup --browser-backend chrome` 保存偏好，用 `instsci setup --browser-backend auto` 恢复默认。已保存的选择仍然有效。登录和验证期间不会自动换浏览器。

```bash
instsci browser-doctor
instsci papers dois.txt --publisher auto
instsci papers dois.txt --publisher auto --browser-backend chrome
```

安装可选后端：

```bash
pipx inject instsci cloakbrowser   # or: pip install -e ".[cloakbrowser]"
pipx inject instsci camoufox       # or: pip install -e ".[camoufox]"
```

InstSci 会复用专用浏览器目录和兼容的在线会话。默认无需手动开调试端口。仅在需要连接已有窗口时指定 `--ego-lite-cdp-url`。详见[浏览器后端](docs/browser-backends.md)。

> InstSci 只走开放获取、出版商 API 和你本人的机构订阅渠道，不包含任何灰色源。

### 快速开始

Elsevier API key 是项目级全局配置，配置一次后会用于后续所有 ScienceDirect DOI；`--validate` 只用样例 DOI 做下载验证。Inst Token 不是必需的，只有图书馆明确提供 Elsevier institutional token 时才需要配置。Elsevier 下载优先走 `view=FULL XML -> object/eid -> PDF`，并先用 direct route 让 `api.elsevier.com` 走校园网、学校 VPN、规则 VPN 或图书馆出口。

```bash
instsci setup --school "你的学校或机构"
instsci elsevier-setup --api-key YOUR_ELSEVIER_KEY --validate
instsci search "perovskite solar cells" --limit 10
instsci fetch "10.1038/s41586-020-2649-2"
instsci papers dois.txt --publisher auto --output ./runs/papers --detach
instsci jobs status
instsci jobs tail <job-id>
instsci jobs resume <job-id>
```

MCP：

```bash
instsci-mcp
```

### 一份清单，多家出版社

用 `papers` 一次提交混合清单。InstSci 按 DOI 去重，在同一个可见浏览器会话里依次处理各家出版社，再按输入顺序汇总。用 `dashboard` 查看进度，定位等待登录或验证的标签页，暂停或继续任务。

```bash
instsci doctor
instsci papers references.csv --publisher auto --output ./runs/reading --detach
instsci dashboard
```

- 支持 TXT、CSV、TSV、RIS、JSON、ScanSci `.queue` 和 EasyZot 题录。XLSX 和 BibTeX 需要可选依赖，源码安装用 `pip install -e ".[lists]"`。
- CSV 或 TSV 可用 `doi,title,published,authors,journal,source_id`。同一个 DOI 对应多个来源条目时只下载一次，逐条回执保存在 `complete/handoff.tsv`。
- 只做离线整理时，用 `instsci queue references.csv -o ./runs/reading-queue`。输出到新目录，`queue.json` 记录重复数和未解析行。未知出版社保留在 `unknown.csv`。`papers --no-resolve` 可关闭 DOI 跳转预查。
- `complete/pdfs/` 保存核验通过的正文，`complete/review/` 保留待复核文件。`complete/missing.queue` 可以交回 ScanSci PDF。`instsci export-easyzot ./runs/reading` 为带有 EasyZot 条目键的结果生成离线预览输入。选条目、查缺件、授权和入库均由 EasyZot 负责。

详见[批量下载、人工接手和工具衔接](docs/reading-lists.md)与[ScanSci PDF 借鉴记录](docs/scansci-adoption.md)。

### 校园网和单位内网

`instsci papers dois.txt --publisher auto` 可先不填学校。程序优先复用兼容的授权会话，新启动的专用 Chrome 和 EGO Lite 默认直连，先打开论文页检查全文权限。只有需要机构登录时才用 `--institution` 指定学校或单位。真人验证和机构登录是两个独立步骤。

`--network direct` 明确要求专用浏览器直连，`--network system` 沿用系统网络。已打开的 EGO Lite 保持原有网络设置。直连不改变系统代理，也无法移除系统 VPN、TUN 或网关转发。详见[浏览器网络设置](docs/browser-backends.md#publisher-network)。

### 失败恢复与 OA 回退

常见临时故障等待 30 秒后单线程重试一次，两篇之间间隔 5 秒。`--no-retry` 可关闭自动重试。遇到限流会单独记录该出版社的冷却时间。登录、验证码和权限问题需要人工处理。

```bash
instsci jobs resume JOB_ID
instsci jobs resume JOB_ID --transient-only
instsci jobs resume JOB_ID --institution "你的学校或机构"
```

续跑会核对检查点和文件内容，复用完整且身份匹配的论文。`--transient-only` 只重试临时故障。新任务保留原清单和复用文件，旧目录由用户保留。

`fetch`、`batch` 和 MCP `fetch_paper` 在 Unpaywall 未取得足够正文后查询 OpenAIRE Graph API v3。候选必须匹配目标 DOI，并在实例级别标注开放访问；最多尝试 5 个，复用 OA 下载和字节验证，检查新增候选的 DOI/标题匹配。无需新增 key 或依赖。出版社专用 `papers` 命令继续走现有浏览器流程。

### 访问与合规

InstSci 不接收你的密码。需要 SSO、2FA、验证码或出版社验证时，请在弹出的浏览器中手动完成。HTTP 诊断工具只能作为预检查；最终能否拿到出版社 PDF，应以可见浏览器工作流的结果为准。

### 许可证

[MIT](LICENSE)

<a id="english"></a>

## English

InstSci is a paper retrieval toolkit for researchers and AI agents. It looks for Open Access full text first; when a paper requires subscription access, it helps reuse your own university, library, or institutional entitlement through a visible browser session.

### Highlights

- Open Access first: Unpaywall, arXiv, and OpenAIRE candidates; Semantic Scholar search and publisher metadata.
- Institutional access support: Shibboleth, OpenAthens, CARSI, WebVPN, EZproxy, and similar routes.
- Publisher workflows: ACM, ACS, AIP, IEEE, IOP, Nature, Oxford, RSC, ScienceDirect, Springer, Wiley, and more.
- Batch downloads with a visible browser session to reduce repeated sign-ins.
- Agent-ready MCP server via `instsci-mcp`.

### Install

Recommended user install (until the PyPI package is published):

```bash
pipx install git+https://github.com/Rimagination/instsci.git
# or
uv tool install git+https://github.com/Rimagination/instsci.git
```

Development install:

```bash
git clone https://github.com/Rimagination/instsci.git
cd instsci
pip install -e .
instsci setup
```

The command and package name are both `instsci`.

One-line MCP and skill install:

```text
Install this MCP and skill: https://github.com/Rimagination/instsci
```

InstSci caches the optional CloakBrowser binary inside `instsci/_browsers/cloakbrowser`; that directory is not committed to Git.

### Browser Backends

InstSci defaults to [EGO Lite](https://lite.ego.app/) on Windows and macOS. Run `instsci setup` after installation for download guidance or `instsci setup --open-ego-download` to open the official site. Auto mode uses Chrome through Patchright on Linux or when EGO Lite is missing or cannot start.

Use `--browser-backend chrome` for one command, `instsci setup --browser-backend chrome` to save a preference, or `instsci setup --browser-backend auto` to restore the default. Existing preferences are respected. InstSci keeps the same browser during sign-in and verification.

```bash
instsci browser-doctor
instsci papers dois.txt --publisher auto
instsci papers dois.txt --publisher auto --browser-backend chrome
```

Install optional backends:

```bash
pipx inject instsci cloakbrowser   # or: pip install -e ".[cloakbrowser]"
pipx inject instsci camoufox       # or: pip install -e ".[camoufox]"
```

InstSci reuses a dedicated profile and compatible live sessions. Only supply `--ego-lite-cdp-url` to attach to an existing window. See [Browser backends](docs/browser-backends.md).

> InstSci only uses Open Access, publisher APIs, and your own institutional entitlement. It contains no grey sources.

### Quick Start

The Elsevier API key is a project-wide global setting. Configure it once for later ScienceDirect DOI retrieval; `--validate` only uses a sample DOI as a download smoke test. Inst Token is optional and should be set only when your library explicitly provides an Elsevier institutional token. Elsevier downloads prefer `view=FULL XML -> object/eid -> PDF`, using the direct route first so `api.elsevier.com` can use your campus, school VPN, rule VPN, or library exit.

```bash
instsci setup --school "Your Institution"
instsci elsevier-setup --api-key YOUR_ELSEVIER_KEY --validate
instsci search "perovskite solar cells" --limit 10
instsci fetch "10.1038/s41586-020-2649-2"
instsci papers dois.txt --publisher auto --output ./runs/papers --detach
instsci jobs status
instsci jobs tail <job-id>
instsci jobs resume <job-id>
```

MCP:

```bash
instsci-mcp
```

### Mixed reading lists and handoff

```bash
instsci doctor
instsci papers references.csv --publisher auto --output ./runs/reading --detach
instsci dashboard
```

A single visible session handles multiple publishers. Follow manual steps in the original browser tab. Use `instsci jobs resume JOB_ID` to recheck saved PDFs before retrying unfinished records. The new output keeps the original order and includes previously verified files.

Use TXT, CSV, TSV, RIS, JSON, a ScanSci `.queue` or an EasyZot item list. Install `pip install -e ".[lists]"` for XLSX and BibTeX. Use `instsci queue references.csv -o ./runs/reading-queue` for an offline plan. The plan preserves unresolved rows in `queue.json`. With `papers`, use `--no-resolve` to disable redirect checks for conflicting or unknown publishers.

Find verified articles in `complete/pdfs/`, uncertain files in `complete/review/`, per-source receipts in `complete/handoff.tsv` and a ScanSci retry list in `complete/missing.queue`. For EasyZot items, `instsci export-easyzot ./runs/reading` prepares local attachment inputs. EasyZot handles library selection, attachment checks, authorization and any library changes.

### Access And Compliance

On a campus or institutional network, try `instsci papers dois.txt --publisher auto` first. A new managed Chromium browser uses a direct connection. Add `--institution` if the publisher requires sign-in. Use `--network system` for a required system proxy. See [publisher networking](docs/browser-backends.md#publisher-network).

Known transient publisher failures receive one sequential retry pass after a 30-second cooldown, with 5 seconds between records. `--no-retry` disables it. Broker retries retain the same visible browser context. Use `instsci jobs resume JOB_ID --transient-only` to select temporary failures; ordinary resume keeps all unfinished records. Login, CAPTCHA, entitlement and unknown failures require attention.

Generic fetching falls back to OpenAIRE Graph API v3 when Unpaywall does not yield sufficient text. Candidates must match the DOI and carry instance-level Open Access rights. Up to five candidates pass through the existing OA pipeline, byte validation and DOI/title matching. HTTP metadata requests respect bounded `Retry-After` waits. Publisher-specific `papers` runs keep their browser route.

InstSci never asks for your password. When SSO, 2FA, CAPTCHA, or publisher verification appears, complete it manually in the visible browser window. HTTP diagnostics are preflight checks only; final publisher PDF availability should come from a visible browser-backed workflow.

Login persistence is local. InstSci reuses the persistent browser profile directory and the long-lived publisher broker so cookies, localStorage, IndexedDB, cache, and live browser state can survive normal batch work. It also remembers the latest configured subscription institution name and optional Chinese/English aliases in local config so later closed-access runs do not ask again.

InstSci does not store your institution password, and exported cookie files are not treated as a complete login state. Runtime state such as `config.json`, `cookies.json`, `chrome-profile/`, `carsi_cookies/`, broker queues, and `runs/` output should remain local and is ignored by Git.

### License

[MIT](LICENSE)
