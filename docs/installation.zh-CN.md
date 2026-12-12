# 给 Codex 配置 Subagents

这套工具包含三个可在聊天里点名的 Skill。首次使用从 `$setup-subagents` 开始，已经配好助手的人可以直接改一个角色或一条外部连接。

| 想做的事 | 可以直接对 Codex 说 |
| --- | --- |
| 首次配置 | `$setup-subagents 我用 Plus。给我看均衡方案和动态派发规则，再帮我检查 OpenCode 能否接入免费的 DeepSeek。` |
| 查看或调整 Codex 角色 | `$configure-subagents 让 Luna 先做日常界面操作，遇到无法判断的截图就回报现状。先给我看改动。` |
| 切换套餐预设 | `$configure-subagents 我换到 Pro 了，把内部助手切到能力优先。` |
| 增加或修改外部连接 | `$manage-external-subagents 把我已经配好 DeepSeek API 的 Claude Code 接进来。` |
| 检查 Windows 上的 AGY | `$manage-external-subagents 检查我的 agy.exe 和 Gemini 环境变量。只预览安装，不显示密钥。` |

## 安装 Skill

解压 `codex-subagent-skills.zip`，只复制里面的 **整个 `skills/setup-subagents/` 文件夹**，即可从聊天开始。把它放在个人 Skill 目录，macOS/Linux 通常是 `~/.agents/skills/`，Windows 原生 Codex 是 `%USERPROFILE%\.agents\skills\`。也可以放在项目的 `.agents/skills/` 供该项目使用。

输入 `$setup-subagents` 并说明你想配什么。主 Skill 会检查已有的配套 Skill，告诉你本次缺哪些，征得同意后从自带的离线包安装。你可以只选一个、两个都装，或先跳过。想一次装齐，也可以直接复制分发包 `skills/` 下的三个完整文件夹。已有同名版本时，先查看来源和本地修改。

Windows PowerShell 首次安装主 Skill 的示例，假设 ZIP 在 Downloads。

```powershell
$zip = Join-Path $HOME 'Downloads\codex-subagent-skills.zip'
$stage = Join-Path $env:TEMP 'codex-subagent-skills'
$destination = Join-Path $env:USERPROFILE '.agents\skills'
Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
$source = Join-Path $stage 'codex-subagent-skills\skills\setup-subagents'
if (Test-Path (Join-Path $destination 'setup-subagents')) { throw 'Review the existing setup-subagents folder first.' }
New-Item -ItemType Directory -Force $destination | Out-Null
Copy-Item -LiteralPath $source -Destination $destination -Recurse
```

Codex 会发现新增的 Skill。如果菜单尚未刷新，重新打开 Codex。[Codex 的 Skill 发现规则](https://developers.openai.com/codex/skills/)

有现成 CLI 和 API 的人可以要求沿用，API Key 通过供应商或 CLI 的本机配置输入。没有时，`$setup-subagents` 会先按系统检查 CLI 和 API 准备情况，再给安装或接入指引。OpenCode 用户也可以选择可用的内置免费模型。

## 选择适合的方案

**内部助手**使用 Codex 账号和工作区实际提供的模型。Plus 可以从均衡预设起步，额度紧时选省额度，Pro 可以选能力优先。三个方案也可以按用途选择后再调整。

| 配置项 | 省额度 `economy` | 均衡 `balanced` | 能力优先 `capability` |
| --- | --- | --- | --- |
| 主模型建议 | GPT-6.2 Sol · `high` | GPT-6.3 Astra · `high` | GPT-6.3 Astra · `ultra` |
| 简单任务及常规 Computer Use | GPT-6 Luna · `max` | GPT-6 Luna · `max` | GPT-6 Luna · `max` |
| 常规工程 | GPT-6.2 Sol · `medium` | GPT-6.2 Sol · `high` | GPT-6.2 Sol · `xhigh` |
| 难题与独立复核 | GPT-6.2 Sol · `high` | GPT-6.3 Astra · `high` | GPT-6.3 Astra · `max` |
| 可选视觉角色 | GPT-6.1 Terra · `medium` | GPT-6.1 Terra · `high` | GPT-6.1 Terra · `high` |
| Codex 侧 Relay | GPT-6 Luna · `medium` | GPT-6 Luna · `medium` | GPT-6 Luna · `medium` |

默认生成 `luna-worker`、`sol-worker` 和 `astra-specialist`。经常需要精细视觉判断时，可以让 Skill 额外配置 Terra。手动使用角色生成脚本时，加上 `--include-terra`。主模型需要用户单独选择。对于有明确验收条件的长任务，客户端支持时可按需选 Persistent。

### 从合适的角色开始，遇到瓶颈再升级

- **首次派发**遵循用户点名的模型或角色，检查实际工具和授权。短任务和常规 Computer Use 先由 Luna Max 处理。界面任务无需预判页面数量或视觉难度，执行角色须有相应工具。常规工程从 Sol 开始，已知的高难度或高代价任务可以直接交给有能力的主模型或专家。
- **遇到瓶颈**就回报已完成的步骤、当前状态、关键证据和剩余工作。比如 Luna 无法确认设置是否保存时，交代当前页面和已经点击的按钮，由主聊天判断该继续检查、给出指导还是交给其他角色。升级时只接手剩余工作，避免重复提交或再次修改已经完成的部分。
- **交接和验收**由主聊天负责。权限、缺失工具和用户指定的模型属于独立约束，换模型也要满足这些条件。主模型已是 Astra 时，可直接处理需要连续推理的难题，用专家做独立复核或能并行的攻关。

### 选择外部助手

**外部助手**在本机运行你选定的 CLI，并通过它使用模型。原生 Windows 和 macOS 都支持以下三种 CLI。准备 Python 3.11 或更新版本、本机 Codex CLI 和你要用的外部 CLI 即可。安装包不含这些程序或 API Key。

| 已有的工具或需求 | 可以选择的连接 |
| --- | --- |
| 已有 OpenCode V2，或想先免费试用 | 沿用已有 API，或选择 OpenCode 的[内置免费 DeepSeek](https://opencode.ai/docs/console/models/#free-models)。免费模型和价格可能调整，配置时需核实。 |
| 已有 Claude Code 或个人 DeepSeek Key | 使用 [Claude Code 搭配 DeepSeek API](https://api-docs.deepseek.com/guides/anthropic_api/)、其他受支持的直连 API，或沿用 CC Switch。 |
| 已有 Antigravity CLI（AGY）和 Google AI Studio 项目 | 通过 Google Gemini API 使用 `gemini-4-hydrogen`。先确认所选项目的计费档。 |

你可以让 Codex 推荐默认路线，例如 OpenCode 免费 DeepSeek。套餐预设只调节 Codex 侧的用量，外部 API 按所选入口计费。各连接的准备方法和完整安装命令见[外部 CLI 接入指南](../skills/manage-external-subagents/references/supported-clis.md)。

外部连接配好、获授权且任务能单独验收时，再通过 Relay 派发。遇到 CLI 失败或无法验收，主聊天先确认已经执行的步骤和留下的改动，然后在当前授权范围内决定怎样继续。换供应商或切换外部模型时仍按用户授权办理。

## 在原生 Windows 上接入外部助手

原生 Windows 默认使用 `%USERPROFILE%\.codex` 作为 Codex home。用户级角色在 `%USERPROFILE%\.codex\agents\`，项目级角色在项目的 `.codex/agents/`。WSL 的外部 Relay 尚待适配。只配置内部角色时可跳过下面的外部接入步骤。[Windows 桌面应用](https://learn.chatgpt.com/docs/windows/windows-app) · [自定义 subagents](https://developers.openai.com/codex/subagents)

### 准备程序和连接

让 `$setup-subagents` 检查 Windows 原生 Python 3.11+、`codex.exe` 和所选的 `opencode.exe`、`claude.exe` 或 `agy.exe`。只找到 `.cmd` 或 `.ps1` 启动脚本时，需要定位它调用的原生程序。安装器可识别 npm 的 Codex 平台包，也可以按[接入指南](../skills/manage-external-subagents/references/supported-clis.md)手动指定 `.exe` 的绝对路径。

- **OpenCode** 可沿用已配置的 API，也可以选用内置免费模型。
- **Claude Code** 建议在 `C:\work\project` 这类普通开发目录中工作。在 `%LOCALAPPDATA%\Temp` 等受限目录下，Claude 可能无法检查上级路径，导致工具在请求批准前就失败。
- **AGY** 需要启动 Relay 的进程继承 `GEMINI_API_KEY`。只在某个终端中临时设置变量，已经打开的 Codex 桌面应用无法收到它。钥匙串选项仅适用于 macOS。

### 预览、安装与检查

从 `manage-external-subagents` Skill 文件夹打开 PowerShell。下面以 OpenCode 沿用已有 API 为例。先运行第一条预览，确认目标和连接后再运行第二条写入，最后用第三条做本机检查。

```powershell
py -3 -X utf8 -B .\scripts\manage_relays.py install opencode --connection configured
py -3 -X utf8 -B .\scripts\manage_relays.py install opencode --connection configured --apply
py -3 -X utf8 -B .\scripts\manage_relays.py doctor opencode
```

要使用 OpenCode 免费入口，把两条 `install` 命令中的 `--connection configured` 改为 `--connection free`。Claude 直连使用 `install claude --connection direct`，AGY 使用 `install agy --connection configured`，并将 `doctor` 后的名称换成 `claude` 或 `agy`。

新 Relay 默认跟随 Codex 的沙箱设置。比如 OpenCode 2.4.2 在 Windows 11 的 MXC 沙箱里进入项目时报 `EPERM`，可以只给这个 Relay 的预览和安装命令加上 `--windows-sandbox elevated`。三个 Relay 都能单独选择该模式，其他任务的设置保持不变。首次设置可能需要管理员批准。以后用 `--windows-sandbox host` 可恢复跟随宿主。[Windows 沙箱](https://learn.chatgpt.com/docs/windows/windows-sandbox)

`doctor` 只检查本机文件。安装后，在 Codex CLI 的 `/hooks` 或桌面 **Settings → Hooks** 审核五个生命周期 hooks，确认来源后授予信任。使用同一 Codex home 开新聊天，向已授权的接收方派发只读测试，例如「用 `opencode-relay` 原样返回 `relay-ok-731`」。核对所选 CLI、模型和返回的原文。[Codex hooks 的信任设置](https://developers.openai.com/codex/hooks/)

### 已验证的范围

Windows 11 ARM64 和 Windows Server 2025 x64 均通过了[三种原生 CLI 的 `elevated` 沙箱验收](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48933750714)。测试覆盖各自支持的权限处理、会话恢复和取消清理。Claude Code 2.1.332 和 AGY 1.5.29 使用本机模拟接口，未使用真实付费账号。OpenCode 2.4.2 还通过了[两个平台的匿名推理步骤](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48928569471)。该链接指向较早的测试，其中 Claude 的问题已在后续验收中修复。

在独立测试中，本地 Qwen 在两种架构上均判断了启动时机，生成由 Codex 实际执行的 PowerShell 命令，并通过 OpenCode 回答算术题。父回合和 API 消息封装由脚本驱动。[随包分发的停止观察器](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48934450644)在两台云机上均核对了被中断的回合并确认清理。

Codex app-server 的 `turn/interrupt` 已验证。Windows 桌面 Stop 按钮仍待手动验证。已安装 OpenCode Relay 的用户可以按[桌面 Stop 指南](../skills/manage-external-subagents/references/desktop-stop.zh-CN.md)检查点击后是否停止并清理进程。

## 升级现有安装

先下载完整的新安装包并备份已有 Skill 文件夹。把每个旧文件夹与新版对照，合并更新，同时保留自己的改动。内嵌安装器只补充缺少的文件。然后通过 `$configure-subagents` 核对预设，更新任务派发规则，保留仍在使用的自定义角色。

让运行中的任务先结束，再用新版 `$manage-external-subagents` 预览各个受管 Relay 的更新。省略对应选项时，安装器会沿用连接、模型、推理强度和沙箱模式。若受管角色有本地改动，安装器会报告冲突。应用更新前，对照并保留自己的 worker 文件改动。若要恢复 Windows 会话，还需保留 Codex home 中的 Relay 状态和 `%LOCALAPPDATA%\CodexExternalSubagent\` 下的会话数据。
