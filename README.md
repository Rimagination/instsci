<p align="center">
  <img src="assets/brand/instsci-logo-ai.png" alt="InstSci" width="720">
</p>

<div align="center">

# InstSci

**简体中文** · [English](./README.en.md)

<a id="中文"></a>

**需要用学校或图书馆权限下载论文 PDF 时**，InstSci 会先查找开放版本。若需要登录，由你在可见浏览器中完成机构认证。

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.1.0-blue.svg" alt="Version 0.1.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-%3E%3D3.10-blue.svg" alt="Python >=3.10"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/MCP-compatible-blue.svg" alt="MCP compatible">
</p>

[快速开始](#快速开始) · [离线队列](#文献清单与离线队列) · [访问与合规](#访问与合规)

</div>

## 快速开始

准备 Python 3.10 或更高版本，以及 `pipx` 或 `uv`。任选一行从 GitHub 安装。

```bash
pipx install git+https://github.com/Rimagination/instsci.git
# 或者
uv tool install git+https://github.com/Rimagination/instsci.git
```

先检索一个主题。这个例子只查询元数据，不下载全文。

```bash
instsci search "perovskite solar cells" --limit 10
```

**核对结果**时，检查候选论文的题名和 DOI。检索命中不能证明有全文访问权限。需要订阅时，请使用自己的学校或机构账号，并在可见浏览器中完成认证。

## 单篇与批量下载

在本机配置机构。替换示例学校名和 DOI，先选一篇已获授权的论文。

```bash
instsci setup --school "你的学校或机构"
instsci fetch "10.1038/s41586-020-2649-2"
```

已核对过的 DOI 清单可以交给 `papers`。下方前两行分别为前台和后台运行，任选一行。查询后台任务时把 `JOB_ID` 换成实际编号。

```bash
instsci papers dois.txt --publisher auto --output ./runs/papers
instsci papers dois.txt --publisher auto --output ./runs/papers --detach
instsci jobs status
instsci jobs tail JOB_ID
instsci jobs resume JOB_ID
```

## 添加或更新学校入口

先用 `instsci schools SISU` 这样的命令搜索内置入口。上海外国语大学也可用英文全名或 `SISU` 选择。找不到学校或学校更换入口时，在用户目录创建 `~/.instsci/schools.json`（Windows 为 `%USERPROFILE%\.instsci\schools.json`）。升级 InstSci 会保留该文件。

```json
{
  "自定义": {
    "示例大学": {"host": "vpn.example.edu", "type": "atrust", "gateway": "connect.example.edu"},
    "示例图书馆": {"host": "https://proxy.example.edu/login?url=", "type": "ezproxy"}
  }
}
```

把示例替换为学校公布的入口，再运行 `instsci schools 示例大学` 检查，并用 `instsci config-cmd --school "示例大学"` 选用。修改已选学校的地址后，请重新选用以更新已保存的配置。EasyConnect 和 aTrust 仍需先登录本地客户端。

按地区分组，学校同名时整条本地记录优先。删除本地记录即可恢复内置条目。`type` 可选 `webvpn`（默认）、`easyconnect`、`atrust`、`ezproxy`。可用 `aliases` 字符串数组填写别名。仅在学校提供专用参数时填写 `crypto_key` 和 `crypto_iv`，请勿提交本地配置或在其中保存登录密码。

## 文献清单与离线队列

`papers --publisher auto` 可识别 Emerald（`10.1108/`）和 Taylor & Francis（`10.1080/`）。也可分别指定 `--publisher emerald` 或 `--publisher tandfonline`。同一出版社的别名和自动识别共用会话。若清单同时包含两家，请先运行 `instsci queue` 分组。实际全文权限和下载结果仍需在可见浏览器中确认。

`batch`、`papers` 和 `publisher-batch` 共用 TXT/CSV/TSV 输入解析：支持 DOI、doi.org 链接和含一个 DOI 的引文行，按 DOI 去重。CSV/TSV 可用 `doi,title,published,url` 表头；`identifier`、`year`、`标题`、`题名`、`年份` 也可识别。表格中的标题会传递给浏览器下载流程。

混合出版社清单可先离线拆分，全程无需登录或发起下载：

```bash
instsci queue references.csv --output ./runs/reading-queue
```

输出目录须为新目录。`queue.json` 记录输入数、重复数、未识别行及各组命令参数 `argv`，每组 CSV 可直接交给 `papers`。未识别行保留原字段和行号；未知出版社 DOI 存入 `unknown.csv`，需补充选择出版社。直接下载遇到未识别行会先停止，便于纠正输入。

出版社分组来自 DOI 前缀预测，权限与 PDF 获取结果仍由浏览器流程确认。当前支持 UTF-8 TXT/CSV/TSV；XLSX、BibTeX、RIS 请先导出 DOI 表格。ScanSci 队列中的 `channel`、`oa_url` 列不会改变 InstSci 的访问路线。

核对分组后，若输出中有 `acs.csv` 且有访问权限，可再运行下面的命令。

```bash
instsci papers ./runs/reading-queue/acs.csv --publisher acs --institution "你的学校或机构"
```

与 ScanSci PDF 的对照及后续优先级见 [借鉴报告](docs/scansci-adoption.md)。

## 访问与合规

InstSci 不接收你的密码。需要 SSO、2FA、验证码或出版社验证时，请在弹出的 CloakBrowser 中手动完成。HTTP 诊断工具只能作为预检查；最终能否拿到出版社 PDF，应以可见浏览器工作流的结果为准。

登录状态保存在本机。InstSci 复用浏览器配置与长驻会话，可保留 Cookie、站点存储和缓存，并在本地记住最近设置的机构名称及中英文别名。导出的 Cookie 不能完整复现登录状态。密码不由 InstSci 保存。请将配置、浏览器资料、队列及下载结果保留在本机。

## 进阶指南

### 主要能力

- 开放获取优先：Unpaywall、arXiv、OpenAIRE 候选来源；支持 Semantic Scholar 检索与出版社元数据。
- 机构访问辅助：支持 Shibboleth、OpenAthens、CARSI、WebVPN、EZproxy 等常见路径。
- 出版社工作流：覆盖 ACM、ACS、AIP、IEEE、IOP、Nature、Oxford、RSC、ScienceDirect、Springer、Wiley 等。
- 批量下载：可保持可见 CloakBrowser 会话，减少重复登录。
- Agent 友好：提供 `instsci-mcp`，可接入支持 MCP 的 AI 工具。

### 失败恢复与 OA 回退

已知临时失败会等待 30 秒后以单线程重试一轮，重试条目之间间隔 5 秒；`--no-retry` 可关闭。登录、验证码、权限和未知失败需按报告处理。broker 重试复用同一个可见浏览器上下文。

```bash
instsci jobs resume JOB_ID --transient-only
```

普通 `jobs resume` 保留所有未完成记录；`--transient-only` 只选择已识别的临时失败。HTTP 元数据请求会遵守 `Retry-After`；等待超出上限时返回错误供上层处理。

`fetch`、`batch` 和 MCP `fetch_paper` 在 Unpaywall 未取得足够正文后查询 OpenAIRE Graph API v3。候选必须匹配目标 DOI，并在实例级别标注开放访问；最多尝试 5 个，复用 OA 下载和字节验证，检查新增候选的 DOI/标题匹配。无需新增 key 或依赖。出版社专用 `papers` 命令继续走现有浏览器流程。

### Elsevier 配置

Elsevier API key 是项目级全局配置，配置一次后会用于后续所有 ScienceDirect DOI；`--validate` 只用样例 DOI 做下载验证。Inst Token 不是必需的，只有图书馆明确提供 Elsevier institutional token 时才需要配置。Elsevier 下载优先走 `view=FULL XML -> object/eid -> PDF`，并先用 direct route 让 `api.elsevier.com` 走校园网、学校 VPN、规则 VPN 或图书馆出口。

用实际密钥替换占位符。请在安全的本地终端配置，避免在聊天或共享日志中暴露凭据。

```bash
instsci elsevier-setup --api-key YOUR_ELSEVIER_KEY --validate
```

<details>
<summary>核对 Elsevier 配置与登录状态的英文术语</summary>

The Elsevier API key is a project-wide global setting. Inst Token is optional.

Login persistence is local. InstSci reuses the persistent CloakBrowser profile directory and the long-lived publisher broker so cookies, localStorage, IndexedDB, cache, and live browser state can survive normal batch work. It also remembers the latest configured subscription institution name and optional Chinese/English aliases in local config so later closed-access runs do not ask again.

InstSci does not store your institution password, and exported cookie files are not treated as a complete login state. Runtime state such as `config.json`, `cookies.json`, `chrome-profile/`, `carsi_cookies/`, broker queues, and `runs/` output should remain local and is ignored by Git.

</details>

### 安装

如需从源码开发，可使用可编辑安装。

```bash
git clone https://github.com/Rimagination/instsci.git
cd instsci
pip install -e .
```

当前命令和包名都是 `instsci`。

一句话安装 MCP 和 skill：

```text
帮我安装这个 mcp 和 skill：https://github.com/Rimagination/instsci
```

CloakBrowser 浏览器由 InstSci 缓存在项目内的 `instsci/_browsers/cloakbrowser`，该目录不会提交到 Git。

MCP：

```bash
instsci-mcp
```

## 许可证

[MIT](LICENSE)

<a id="english"></a>

[Read in English →](./README.en.md)

## 作者名片

<p align="center">
  <a href="https://raw.githubusercontent.com/Rimagination/easygee/main/assets/readme/author-card.webp"><img src="https://raw.githubusercontent.com/Rimagination/easygee/main/assets/readme/author-card.webp" width="800" alt="川柏同学的名片，含 GitHub 账号 Rimagination 和微信二维码。点击查看原图。"></a>
</p>

## Star History

<p align="center">
  <a href="https://www.star-history.com/?repos=Rimagination%2Finstsci&amp;type=date&amp;legend=top-left">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=Rimagination%2Finstsci&amp;type=date&amp;legend=top-left&amp;theme=dark">
      <img src="https://api.star-history.com/svg?repos=Rimagination%2Finstsci&amp;type=date&amp;legend=top-left&amp;theme=light" width="720" alt="GitHub Star 变化曲线 · Rimagination/instsci">
    </picture>
  </a>
</p>

[查看交互版 Star History](https://www.star-history.com/?repos=Rimagination%2Finstsci&type=date&legend=top-left)
