# 从文献清单到已核验正文

## 提交与接手

一行一个 DOI 即可。下例也适用于同一份清单里既有 ScienceDirect 又有 Wiley 的情况。如果在源码目录运行且已安装依赖，可以把命令开头的 `instsci` 换成 `python -m instsci.cli`。

```bash
instsci doctor
instsci papers references.csv -p auto -o ./runs/reading --detach
instsci dashboard
```

`doctor` 只检查本机配置、可复用的浏览器会话和已记录的限流时间。专用浏览器默认尝试直连。系统级 VPN、TUN、网关仍会影响流量。实际权限需在可见浏览器内检查论文页和文件。若机构要求系统代理，提交任务时指定 `--network system`。已有外部窗口沿用原网络。

Windows 和 macOS 默认优先 EGO Lite，找不到或启动失败时才自动尝试 Chrome。可用 `--browser-backend chrome` 明确指定。保持同一浏览器配置、网络与机构，便于复用会话。一个站点的真人验证不会代替另一文件站点的独立验证。

`dashboard` 仅监听 `127.0.0.1`，默认在系统浏览器中打开面板。`--no-open` 只打印访问地址。面板展示最近任务、逐篇核验依据和进入人工等待的时长。可在原窗口手动完成登录、2FA 或真人验证。面板里的“定位标签页”请求浏览器切回当前页，系统可能拒绝前台切换。已过期的定位和跳过请求不会作用于下一个等待页。

| 操作 | 命令 |
| --- | --- |
| 查看当前步骤 | `instsci jobs status JOB_ID` |
| 定位正在等待的标签 | `instsci jobs focus JOB_ID` |
| 跳过此篇 | `instsci jobs skip JOB_ID` |
| 在安全步骤暂停 | `instsci jobs pause JOB_ID` |
| 继续原任务 | `instsci jobs continue JOB_ID` |
| 停止后续工作，保留已取得的文件 | `instsci jobs cancel JOB_ID` |
| 查看精简诊断 | `instsci doctor --job JOB_ID --json` |

这些控制适用于默认会话服务管理的任务。关闭面板服务不会取消下载。MCP 的 `get_download_progress` 提供同一份只读状态。诊断省略登录凭据、浏览器配置路径和签名文件地址，仍包含题名、DOI、站点名等信息。分享前请检查范围。

## 读入清单

- TXT 支持 DOI、doi.org 链接或仅含一个 DOI 的引文行。CSV 和 TSV 支持 `doi,title,published,authors,journal,source_id`，其中只要求 DOI 列。可以使用 `identifier`、`year`、`题名`、`作者`、`年份`、`期刊`。
- RIS 读取 `DO` 字段与常用题录字段。JSON 支持条目数组、常用清单对象和单篇题录。BibTeX 和 XLSX 使用可选的 `lists` 依赖。源码安装用 `pip install -e ".[lists]"`。XLSX 只读活动工作表中已保存的值。
- `instsci queue references.csv -o ./runs/plan` 完全离线，须使用新目录。`queue.json` 保留未解析行和输入统计。`papers` 遇到无 DOI 或含多个 DOI 的行会先停下，避免静默丢行。可先用 `queue` 拆出可用条目。
- `papers -p auto` 按 DOI 前缀分组。默认只对未知或线索冲突的 DOI 读取 doi.org 的跳转信息。`--no-resolve` 可关闭这一步。仍未识别的 DOI 保留在汇总清单中。若整批均无法识别，直接生成结果并以状态码 2 结束。
- 每个 DOI 只处理一次，保留首次出现的顺序。多条题录共享一个 DOI 时，保留全部不同的来源键。混合任务的工作文件按出版社存放在 `publishers/`，交付以顶层 `complete/` 为准。

## 查看交付结果

| 文件或目录 | 用途 |
| --- | --- |
| `complete/manifest.json` | 每个 DOI 的状态、原因、文件摘要、版本线索和核验依据 |
| `complete/manifest.csv` | 适合表格查看的清单，可能触发公式的文本会加引号保护 |
| `complete/pdfs/` | 正文身份核验通过的 PDF |
| `complete/review/` | 需要人工判断的文件，包含无可读文字、正文身份有冲突或文件不完整的情况 |
| `complete/handoff.tsv` | 每个来源条目的回执。仅已核验的正文有可交付路径 |
| `complete/missing.queue` | 本次未取得已核验正文的 DOI，可供 ScanSci PDF 读取 |
| `complete/supplementary/` | 用户明确选择补充材料时单独保存的附件 |

核验优先检查文首 DOI。没有可靠 DOI 时尝试匹配完整题名。作者、年份和期刊仅作为佐证。同题不同 DOI、只有引用提到目标的文件或疑似附件需要复核。`version=unknown` 表示原件没有清晰版本标记。核验正文身份不能证明特定机构始终有权限。

## 恢复中断任务

程序逐篇记录检查点。续跑时会结合各出版社和总清单中每篇最新的记录，检查文件、已有摘要和正文身份。只补取未通过核验的条目，把已核验文件一起交付到新目录。如果最后一篇保存后总清单还没写完，普通续跑可以从各次任务的检查点重建交付目录，无需重新登录。切勿把 `runs/`、浏览器配置目录或原始诊断打包公开。

```bash
instsci jobs resume JOB_ID
instsci jobs resume JOB_ID --transient-only
instsci jobs resume JOB_ID --institution "你的订阅机构"
instsci jobs resume JOB_ID --resolve
```

这些是不同的续跑选择。`--transient-only` 只选已归类的临时故障。`--resolve` 重新判断未知出版社。如果已核对所有待识别 DOI 都来自同一家，可用 `--unknown-publisher wiley` 指定。切换机构时若旧窗口仍占用原目录，可以用 `--browser-profile` 指定独立目录。

若出版商返回限流信号，优先遵守 `Retry-After`。未提供有效时长时先等待 15 分钟。限流按出版社单独记录，其余出版社可以继续。人工验证、登录和权限问题不会自动重试。

可用 `instsci config-cmd --library-resolver https://library.example.org/openurl` 配置图书馆 OpenURL 入口。替换成机构提供的真实 HTTPS 地址，不能附带密钥、查询参数或片段。只有点击面板里的查询链接才会向该入口发送 DOI。用 `--library-resolver off` 清除。

## ScanSci PDF 和 EasyZot

ScanSci PDF 的 `.queue` 可以直接交给 `papers` 或 `queue`。解析第一列的 DOI，保留原行号。忽略指定渠道和下载地址。没有 DOI 的行和 `# unresolved:` 项由离线队列保留，供用户补全。导出的 `missing.queue` 仅包含 DOI 和自动渠道标记。

EasyZot 负责确定集合范围、判断哪些条目需要附件、检查现有文件和管理入库。只把用户选定的题录交给 InstSci。可以使用 EasyZot 的 `item.search`、`item.get` 或 `item.findByDois` 的 JSON 输出。未筛选的检索结果会作为整份下载清单处理。

```bash
instsci papers selected-items.json -o ./runs/reading
instsci export-easyzot ./runs/reading
```

导出只读本地文件，不连接 Zotero，不启动 EasyZot。默认写入新目录 `complete/easyzot/`，可用 `-o` 指定其他新目录。`index.json` 给出每个来源条目的 `preview` 或 `review` 状态。仅接受显式的 `zoteroItemKey`，普通 CSL `id` 不推断为文库条目键。相同键对应多个目标时停止导出。

每个预览文件只含 `zoteroItemKey` 和 `filePath`，可作为 EasyZot `attachment.addFile` 的单条 JSON 输入。导出时再次核对 PDF 所在目录、SHA-256 和文首 DOI。仅题名匹配、已识别的预印本、作者接受稿、疑似补件和文件变更均留待复核。没有明确版本标记时会在索引保留 `unknown`。实际处理前由 EasyZot 核对库实例、父条目、版本与重复附件，并按用户授权决定如何入库。
