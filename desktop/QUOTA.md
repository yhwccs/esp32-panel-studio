# AI 额度与账号接入

桌面端负责读取额度，再将选中的指标显示到屏幕。百分比表示当前窗口的**剩余量**。不同账号的窗口长度可能不同，相应窗口由额度来源提供。

## Codex

使用 ChatGPT 账号登录电脑上的 Codex。桌面端通过本机 Codex CLI 的 `app-server` 调用 `account/rateLimits/read`。账号卡会展示返回的套餐名、主额度组的可用窗口和其他具名额度组。周期取自每个窗口报告的分钟数。若只返回七天窗口，页面只显示周额度；若同时返回五小时和七天窗口，两条进度都保留。窗口用尽时显示 0%。在编辑器也可以单独选择一个额度指标。

Windows 上支持 PATH 中的 `codex.exe`、常见 npm 安装和商店版 Codex 附带的程序。如果装在自定义位置，可以在启动桌面端前，将环境变量 `DESKPANEL_CODEX` 设为官方 `codex.exe` 的绝对路径。Codex 会使用它自己的登录状态。仅在浏览器登录 ChatGPT 或只配置 API Key 的账号可能无法提供订阅窗口。

官方 Codex 项目使用 Apache-2.0。CodexBar 使用 MIT，本项目参考了其通过 CLI RPC 读取窗口的方案，独立实现 Python 客户端。[OpenAI Codex](https://github.com/openai/codex) · [App Server 协议](https://developers.openai.com/codex/app-server#6-rate-limits-chatgpt) · [CodexBar 的 Codex 数据源](https://github.com/steipete/CodexBar/blob/main/docs/codex.md#codex-cli-rpc-automatic-cli-source)

## Claude Code（CC）

Claude Code 可在订阅账号的状态栏输入里附带五小时和七天额度。完成一次正常的 AI 回复后，状态栏才能收到相应窗口。使用第三方模型网关或只设置 API Key 时，Claude Code 可能没有这两个字段。[Anthropic 状态栏文档](https://code.claude.com/docs/en/statusline#available-data)

**首次配置状态栏。** 在工作台的“AI 额度配置”中复制 Claude Code 状态栏命令，将它填入自己的 `statusLine.command`。也可以用下述命令生成完整的配置片段。如果使用独立 EXE，在其目录打开 PowerShell。

```powershell
.\PanelStudio.exe --claude-settings | Out-String
```

从源码运行时，在项目根目录使用以下命令。

```powershell
.\.venv\Scripts\python.exe desktop\ai_quota.py claude-settings
```

将输出中的 `statusLine` 字段合并进 `~/.claude/settings.json`，保留其他设置。也可以放入 Claude Code 当前项目的 `.claude/settings.local.json`，只对该项目生效。此方法适用于原先未设置 `statusLine` 的情况。移动程序后重新生成配置。

**已有状态栏。** 保留原设置和原输出，只在现有脚本中，将它已经读到的 JSON 额外传给采集程序一次。如果现有状态栏是 PowerShell，可把下例放在读取标准输入后，将 `$rawJson` 改为脚本中保存原始 JSON 文本的变量。若手里是解析后的对象，先使用 `ConvertTo-Json -Depth 16 -Compress`。

```powershell
$rawJson | & 'D:/你的目录/PanelStudio.exe' --claude-statusline | Out-Null
```

Bash 状态栏可在原脚本已经保存 JSON 的位置增加以下一行。

```bash
printf '%s' "$input" | '/d/你的目录/PanelStudio.exe' --claude-statusline >/dev/null
```

源码方式把上面两行中的程序和参数换为实际的 Python 解释器、`desktop/ai_quota.py` 的绝对路径以及 `claude-statusline`。采集程序还有一个 `claude-tap` 模式，可以接收状态栏 JSON，更新缓存，并原样输出输入字节，适用于自己维护的管道脚本。

Windows 下缓存位于 `%LOCALAPPDATA%\DeskPanel\claude-quota.json`，只写入窗口的百分比、重置时间和采样时间。当样本超过五分钟，或某窗口已到重置时间，软件会等待新样本。多个 Claude 会话同时启用时，使用最近一次状态栏更新。查看终端中的状态栏是否出现 `5h` 或 `7d` 可以判断数据是否已经就绪。取消配置时移除添加的字段或脚本行即可。

## Google Antigravity

在当前电脑的官方 Antigravity 桌面应用、IDE 或 CLI 登录 Google 账号。控制台调用 `agy -p /usage --output-format json`，读取 Gemini 组与 Claude/GPT 组各自的五小时和七天余额。账号可能只提供部分窗口。这里的 Claude/GPT 指 Antigravity 订阅内可用的模型组，与 Anthropic 的 Claude Code 订阅各自计量。[Google 账号共享说明](https://antigravity.google/docs/install) · [Google CLI 无界面模式](https://antigravity.google/docs/cli/headless/) · [CodexBar 额度报告协议测试](https://github.com/steipete/CodexBar/blob/main/Tests/CodexBarTests/AntigravityCLIUsageReportTests.swift)

请在 Windows 上安装并登录 Google 官方 Antigravity CLI。工作台会查找标准安装目录 `%LOCALAPPDATA%\agy\bin`、PATH 和程序旁的 `tools/antigravity/agy.exe`。运行额度查询时关闭 CLI 后台自动更新。

复核或补装本次版本时，可从 [Google 固定版本下载地址](https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.18-6386224290725888/windows-x64/cli_windows_x64.exe) 下载到 `tools/antigravity/agy.exe`。下载后运行以下两条命令；SHA-512 应与下方值相同，文件签名的发布者是 Google LLC，验证状态为 Valid。最新版本信息由官方安装器的 Windows x64 发布清单提供。[Google CLI 安装页](https://antigravity.google/docs/getting-started?tab=cli) · [Google 更新清单](https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/windows_amd64.json)

```powershell
Get-FileHash .\tools\antigravity\agy.exe -Algorithm SHA512
Get-AuthenticodeSignature .\tools\antigravity\agy.exe | Select-Object Status,SignerCertificate
```

```text
53605db7013dfed51e8c416d51e0c17a3b5ad0750c13da5669954ba4a281318746be0cf8cde2b256cfdb4bfbdade4badad1a0503931f8458416184549afa06b6
```

## DeepSeek

登录 DeepSeek 开放平台并创建 API Key，在工作台的“AI 额度配置”中选择“配置 DeepSeek”，粘贴密钥并验证保存。随后可在“屏幕布局”添加 DeepSeek 账号卡，选要显示的余额、调整顺序。也可以先为工作台进程设置 `DEEPSEEK_API_KEY`。工作台优先使用手动保存的密钥，它由当前 Windows 用户的 DPAPI 加密。移除后会重新检查环境变量。[DeepSeek API 密钥管理](https://platform.deepseek.com/api_keys)

工作台查询开放平台的可用总余额、未过期赠金和充值余额，并显示 API 调用可用状态。金额保留官方返回的币种和有效小数位。若有人民币和美元，会按币种分别显示。读取余额只调用官方 HTTPS 余额接口。[DeepSeek 官方余额接口](https://api-docs.deepseek.com/zh-cn/api/get-user-balance/)

## MiniMax Token Plan

**直接在工作台连接。** 在“AI 额度配置”中找到 MiniMax，选购买订阅时使用的中国站或国际站，打开对应的官方套餐页，登录后复制 **M Plan / Token Plan 的套餐密钥**，粘贴到本机工作台，点击“测试并保存”。验证成功后额度立即更新。当前 Windows 用户通过 DPAPI 加密保存密钥，开发板只接收额度画面。需要更换或移除密钥时回到同一入口。[国内套餐控制台](https://platform.minimax.cn/console/plan) · [国际套餐控制台](https://platform.minimax.io/console/plan)

电脑已配置 MiniMax 官方 CLI 时，桌面端会运行 `mmx quota show --non-interactive --output json`。需要使用可查询套餐的登录方式。在 PowerShell 中运行 `mmx quota show --output json` 可核对套餐是否返回了 `model_remains`。[MiniMax CLI](https://github.com/MiniMax-AI/cli) · [额度命令实现](https://github.com/MiniMax-AI/cli/blob/main/src/commands/quota/show.ts)

也可在工作台的“设备连接”页退出已经运行的电脑端，在项目根目录打开 PowerShell，提供订阅专用密钥后从同一窗口重新启动。使用 PowerShell 7 的 `-MaskInput` 隐藏输入。国内套餐选 `cn`，国际套餐选 `global`。密钥只在电脑端使用，并发送到所选地区的官方 HTTPS 额度查询接口。[国内套餐文档](https://platform.minimax.cn/subscribe/token-plan) · [国际套餐文档](https://platform.minimax.io/subscribe/token-plan)

```powershell
$env:MINIMAX_TOKEN_PLAN_KEY = Read-Host -Prompt 'MiniMax 订阅 Key' -MaskInput
$env:MINIMAX_TOKEN_PLAN_REGION = 'cn'
.\启动小屏工作台.cmd
```

电脑读取套餐返回的模型组、当前窗口和周窗口。有起止时间时按实际周期命名。窗口返回明确的 `remaining_percent` 时显示剩余百分比，返回不限量时会标明。服务端提供周额度加成时，按官方 CLI 的周倍率显示，可能超过 100%。[MiniMax 额度字段](https://github.com/MiniMax-AI/cli/blob/main/src/types/api.ts) · [官方百分比和周倍率处理](https://github.com/MiniMax-AI/cli/blob/main/src/output/quota-table.ts)
