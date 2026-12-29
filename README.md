<p align="center">
  <img src="assets/brand/instsci-logo-ai.png" alt="InstSci" width="720">
</p>

<div align="center">

# InstSci

**简体中文** · [English](./README.en.md)

<a id="中文"></a>

**用学校或图书馆的订阅权限获取论文 PDF。** InstSci 可以先查找开放版本，也可以把跨出版社的文献清单交给可见浏览器批量处理。

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.3.0-blue.svg" alt="Version 0.3.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-%3E%3D3.10-blue.svg" alt="Python >=3.10"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/MCP-compatible-blue.svg" alt="MCP compatible">
</p>

[快速开始](#快速开始) · [浏览器](#浏览器后端) · [文献清单](#文献清单与离线队列) · [学校配置](#添加或更新学校入口) · [访问与合规](#访问与合规)

</div>

## 快速开始

准备 Python 3.10 或更高版本、Git 和 `pipx` 或 `uv`。任选一行从 GitHub 安装。

```bash
pipx install git+https://github.com/Rimagination/instsci.git
# 或者
uv tool install git+https://github.com/Rimagination/instsci.git
```

**首次使用**请先运行 `setup`。Windows 和 macOS 推荐安装 [EGO Lite](https://lite.ego.app/)，未安装时可以按提示打开官网，也可以直接使用 Chrome。准备好浏览器后，用 `browser-doctor` 查看 InstSci 将使用哪个浏览器。

```bash
instsci setup
instsci browser-doctor
```

已有 DOI 可直接跳到[单篇与批量下载](#单篇与批量下载)。只有主题时，先检索候选论文。这个命令只查询元数据。

```bash
instsci search "perovskite solar cells" --limit 10
```

**核对结果**时，检查候选论文的题名和 DOI。检索命中不能证明有全文访问权限。需要订阅时，请使用自己的学校或机构账号，并在可见浏览器中完成认证。

## 单篇与批量下载

用 `fetch` 查找单篇论文。

```bash
instsci fetch "10.1038/s41586-020-2649-2"
```

使用校园网或单位订阅时，把有权访问的 DOI 每行一条写入 `dois.txt`，例如下面这两行。即使只有一篇也可以用 `papers`。在校园网内可以先不填学校。

```text
10.1108/BPMJ-04-2024-0286
10.1080/2159676X.2019.1628806
```

在保存清单的目录运行以下命令。第一条提交后台任务，第二条打开本机面板，可查看进度、定位等待登录的窗口或暂停任务。

```bash
instsci papers dois.txt --publisher auto --output ./runs/reading --detach
instsci dashboard
```

按 `Ctrl+C` 关闭面板，后台任务继续运行。核验通过的正文在 `./runs/reading/complete/pdfs/`。也可在另一个终端查看任务，把 `JOB_ID` 换成实际编号。

```bash
instsci jobs status
instsci jobs tail JOB_ID
```

### 浏览器后端

自动模式在 Windows 和 macOS 优先使用 EGO Lite，缺少或启动失败时使用 Chrome（Patchright）。Linux 默认使用 Chrome。缺少 EGO Lite 时可运行 `instsci setup --open-ego-download` 打开下载页。

用 `--browser-backend chrome` 临时指定浏览器，用 `instsci setup --browser-backend chrome` 保存偏好，用 `instsci setup --browser-backend auto` 恢复默认。已保存的选择仍然有效。登录和验证期间不会自动换浏览器。

InstSci 复用专用浏览器目录和兼容的在线会话。需要连接已有窗口时才指定 `--ego-lite-cdp-url`。其他可选后端和安装方法见[浏览器指南](docs/browser-backends.md)。

### 校园网和单位内网

`instsci papers dois.txt --publisher auto` 可先不填学校。程序优先复用兼容的授权会话，新启动的专用 Chrome 和 EGO Lite 默认直连，先打开论文页检查全文权限。只有需要机构登录时才用 `--institution` 指定学校或单位。真人验证和机构登录是两个独立步骤。

`--network direct` 明确要求专用浏览器直连，`--network system` 沿用系统网络。已打开的 EGO Lite 保持原有网络设置。直连不改变系统代理，也无法移除系统 VPN、TUN 或网关转发。详见[浏览器网络设置](docs/browser-backends.md#publisher-network)。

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

`papers --publisher auto` 会按 DOI 去重，在同一浏览器会话里依次处理各家出版社，最后按输入顺序汇总。例如 Emerald（`10.1108/`）和 Taylor & Francis（`10.1080/`）可以放在同一份清单。单独指定时使用 `--publisher emerald` 或 `--publisher tandfonline`。路由识别不代表拥有全文权限。

- 支持 TXT、CSV、TSV、RIS、JSON、ScanSci `.queue` 和 EasyZot 题录。XLSX 和 BibTeX 需要可选依赖，源码安装用 `pip install -e ".[lists]"`。
- CSV 或 TSV 可用 `doi,title,published,authors,journal,url,source_id`。同一个 DOI 对应多个来源条目时只下载一次，逐条回执保存在 `complete/handoff.tsv`。
- `complete/pdfs/` 保存核验通过的正文，`complete/review/` 保留待复核文件。`complete/missing.queue` 可以交回 ScanSci PDF。`instsci export-easyzot ./runs/reading` 为带有 EasyZot 条目键的结果生成离线预览输入。选条目、查缺件、授权和入库均由 EasyZot 负责。

想在下载前核对分组，可以先离线生成队列。

```bash
instsci queue dois.txt --output ./runs/reading-queue
```

输出目录须为新目录。`queue.json` 记录输入数、重复数、未识别行及各组命令参数 `argv`，每组 CSV 可直接交给 `papers`。未识别行保留原字段和行号；未知出版社 DOI 存入 `unknown.csv`，需补充选择出版社。直接下载遇到未识别行会先停止，便于纠正输入。

出版社分组来自 DOI 前缀预测。`papers --no-resolve` 可关闭 DOI 跳转预查。ScanSci 的 `channel` 和 `oa_url` 字段不会覆盖 InstSci 的访问路径。

例如，清单中有 Emerald 论文且出版社要求机构登录时，可以单独处理这一组。

```bash
instsci papers ./runs/reading-queue/emerald.csv --publisher emerald --institution "你的学校或机构"
```

详见[批量下载、人工接手和工具衔接](docs/reading-lists.md)与[ScanSci PDF 借鉴记录](docs/scansci-adoption.md)。

## 访问与合规

InstSci 不接收你的密码。需要 SSO、2FA、验证码或出版社验证时，请在弹出的浏览器中手动完成。HTTP 诊断工具只能作为预检查。最终能否拿到出版社 PDF，应以可见浏览器工作流的结果为准。

登录状态保存在本机。InstSci 复用浏览器配置与长驻会话，可保留 Cookie、站点存储和缓存，并在本地记住最近设置的机构名称及中英文别名。导出的 Cookie 不能完整复现登录状态。密码不由 InstSci 保存。请将配置、浏览器资料、队列及下载结果保留在本机。

## 进阶指南

### 主要能力

- 开放获取优先：Unpaywall、arXiv、OpenAIRE 候选来源；支持 Semantic Scholar 检索与出版社元数据。
- 机构访问辅助：支持 Shibboleth、OpenAthens、CARSI、WebVPN、EZproxy 等常见路径。
- 出版社工作流：覆盖 ACM、ACS、AIP、IEEE、IOP、Nature、Oxford、RSC、ScienceDirect、Springer、Wiley 等。
- 批量下载时复用可见浏览器会话，减少重复登录。
- Agent 友好：提供 `instsci-mcp`，可接入支持 MCP 的 AI 工具。

### 失败恢复与 OA 回退

常见临时故障等待 30 秒后单线程重试一次，两篇之间间隔 5 秒。`--no-retry` 可关闭自动重试。遇到限流会单独记录该出版社的冷却时间。登录、验证码和权限问题需要人工处理。

```bash
instsci jobs resume JOB_ID
instsci jobs resume JOB_ID --transient-only
instsci jobs resume JOB_ID --institution "你的学校或机构"
```

续跑会核对检查点和文件内容，复用完整且身份匹配的论文。`--transient-only` 只重试临时故障。新任务保留原清单和复用文件，旧目录由用户保留。

`fetch`、`batch` 和 MCP `fetch_paper` 在 Unpaywall 未取得足够正文后查询 OpenAIRE Graph API v3。候选必须匹配目标 DOI，并在实例级别标注开放访问。最多尝试 5 个，复用 OA 下载和字节验证，检查新增候选的 DOI/标题匹配。无需新增 key 或依赖。出版社专用 `papers` 命令继续走现有浏览器流程。

### Elsevier 配置

Elsevier API key 是项目级全局配置，配置一次后会用于后续所有 ScienceDirect DOI；`--validate` 只用样例 DOI 做下载验证。Inst Token 不是必需的，只有图书馆明确提供 Elsevier institutional token 时才需要配置。Elsevier 下载优先走 `view=FULL XML -> object/eid -> PDF`，并先用 direct route 让 `api.elsevier.com` 走校园网、学校 VPN、规则 VPN 或图书馆出口。

用实际密钥替换占位符。请在安全的本地终端配置，避免在聊天或共享日志中暴露凭据。

```bash
instsci elsevier-setup --api-key YOUR_ELSEVIER_KEY --validate
```

<details>
<summary>核对 Elsevier 配置与登录状态的英文术语</summary>

The Elsevier API key is a project-wide global setting. Inst Token is optional.

Login persistence is local. InstSci reuses the persistent browser profile directory and the long-lived publisher broker so cookies, localStorage, IndexedDB, cache, and live browser state can survive normal batch work. It also remembers the latest configured subscription institution name and optional Chinese/English aliases in local config so later closed-access runs do not ask again.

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

可选的 CloakBrowser 浏览器缓存在 `instsci/_browsers/cloakbrowser`。Git 会忽略该目录。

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
