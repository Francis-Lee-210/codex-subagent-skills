# 给 Codex 配置 Subagents

这套工具包含三个可在聊天里点名的 Skill。首次使用从 `$setup-subagents` 开始，已经配好助手的人可以直接改一个角色或一条外部连接。

| 想做的事 | 可以直接对 Codex 说 |
| --- | --- |
| 首次配置 | `$setup-subagents 我用 Plus。按省额度方案配置内部助手，再帮我用 OpenCode 接入免费的 DeepSeek。` |
| 查看或调整 Codex 角色 | `$configure-subagents 看一下我现在的分工。日常界面操作想用 Terra，架构评审想用 Astra，先给我看建议。` |
| 切换套餐预设 | `$configure-subagents 我换到 Pro 了，把内部助手切到能力优先。` |
| 增加或修改外部连接 | `$manage-external-subagents 把我已经配好 DeepSeek API 的 Claude Code 接进来。` |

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

Codex 会发现新增的 Skill；如果菜单尚未刷新，重新打开 Codex。[Codex 的 Skill 发现规则](https://developers.openai.com/codex/skills/)

有现成 CLI 和 API 的人可以要求沿用，API Key 通过供应商或 CLI 的本机配置输入。没有时，`$setup-subagents` 会先按系统检查 CLI 和 API 准备情况，再给安装或接入指引。OpenCode 用户也可以选择可用的内置免费模型。

## 选择适合的方案

**内部助手**使用用户在 Codex 中可选的模型。初始化时，agent 会结合套餐、额度偏好、任务难度以及模型的工具和视觉能力给出建议。例如，截图和桌面操作优先考虑支持 Computer Use 的内部角色。用户可以单次点名助手，也可以长期修改分工。

**外部助手**在本机运行用户选定的 CLI，并通过该 CLI 使用模型。原生 Windows 可接入 OpenCode V2，macOS 还可接入 Claude Code 和 AGY。运行外部 worker 需 Python 3.11 或更新版本、本机 Codex CLI 以及选定的外部 CLI；项目开发验证使用 Python 3.13。两条推荐路线是 Claude Code 搭配个人 DeepSeek API，以及 OpenCode V2 搭配配置时核实的内置免费 DeepSeek。用户希望 agent 替他选择默认路线时，可推荐 OpenCode 免费 DeepSeek；沿用用户明确指定的工具。已有 Antigravity CLI（AGY）用户也可以接入 Google Gemini API；当前适配模型 ID 是 `gemini-4-hydrogen`。订阅预设调节的是 Codex 侧的用量，外部 API 遵循所选入口的计费规则。免费入口可能调整。[DeepSeek 的 Claude Code 接入说明](https://api-docs.deepseek.com/guides/anthropic_api/) · [OpenCode 的免费模型](https://opencode.ai/docs/console/models/#free-models)

## Windows 与 macOS 的支持范围

这三个 Skill 是 Codex 可发现的说明文件。Windows 原生 Codex 支持 skills 和自定义 subagents，因此可以安装这些 Skill，并配置 Codex 内部角色；默认 Codex home 为 `%USERPROFILE%\.codex`，用户级角色位于 `%USERPROFILE%\.codex\agents\`，项目级角色位于项目的 `.codex/agents/`。[Windows 桌面应用](https://learn.chatgpt.com/docs/windows/windows-app) · [自定义 subagents](https://developers.openai.com/codex/subagents)

原生 Windows 的 OpenCode Relay 已在 Windows 11 ARM64 和 Windows Server 2025 x64 上通过 `elevated` 沙箱验收。Windows 11 可以让其他 Codex 任务继续使用 MXC，只为 OpenCode Relay 选用 `elevated`。同版 OpenCode 2.4.2 在 MXC 云测中无法进入项目目录，Relay 会报告错误并清理。[Windows 与 macOS 集成验收](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48509626864) · [Windows 沙箱](https://learn.chatgpt.com/docs/windows/windows-sandbox)

安装前准备 Windows 原生 Codex CLI、Python 3.11+ 和 OpenCode V2。先在 OpenCode 里配置自己的 API，或选择当前可用的内置免费模型。`$setup-subagents` 可检查准备情况；若要单独预览连接，请先切换到 `manage-external-subagents` Skill 文件夹，再在 PowerShell 运行：

```powershell
py -3 -B .\scripts\manage_relays.py install opencode --connection configured --windows-sandbox elevated
py -3 -B .\scripts\manage_relays.py install opencode --connection configured --windows-sandbox elevated --apply
py -3 -B .\scripts\manage_relays.py doctor opencode
```

第一条只显示将要修改的文件，审阅后再运行第二条。要使用免费入口，把两条命令中的 `--connection configured` 改成 `--connection free`。安装后，在 Codex hooks 界面审核并信任五个 hooks，再打开新聊天做一次任务回传检查。Elevated 沙箱首次配置可能需要系统管理员批准。

升级时，先下载完整的新安装包并备份已有 Skill 文件夹。若已配置 Astra 角色，可直接告诉 Codex「`$configure-subagents` 把使用 Astra 的角色切换到 `gpt-6.3-astra`，保留原有思考强度」。把每个旧文件夹与新版对照，合并更新，同时保留自己的改动。内嵌的配套 Skill 安装器会向已有文件夹补充缺少的文件并保留已有文件，不会更新已有文件。更新后的外部接入 Skill 可预览并更新受管 Relay。安装器会沿用连接、模型、推理强度和沙箱模式。若受管角色有本地改动会报告冲突。应用运行时更新前，对照并保留自己的 worker 文件改动。WSL 的外部 Relay 尚待适配。

安装 Skill 只是让 Codex 获得配置说明。第一次接入时，agent 根据你的选择准备角色和 hooks。Codex 要求信任新 hooks 时，请在官方界面查看命令并完成信任，再开新聊天。用一条只含测试文字的任务检查实际使用的 CLI、模型和回传结果。停止、权限交互和恢复会话可以分别验证。[Codex hooks 的信任设置](https://developers.openai.com/codex/hooks/)
