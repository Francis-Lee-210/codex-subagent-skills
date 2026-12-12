# 本地 Codex 接入外部 CLI

**简体中文** · [English](supported-clis.en.md)

原生 Windows 和 macOS 均支持 OpenCode V2、Claude Code 和 Antigravity CLI（AGY）。准备本机 Codex CLI、Python 3.11+ 和想接入的 CLI 即可。WSL 的外部 Relay 尚待适配。

安装脚本解析当前 `CODEX_HOME`，默认使用 `~/.codex`。指定其他安装时加 `--codex-home /absolute/path`，并在验收时打开使用同一配置位置的 Codex。

## 在 Windows 上安装

使用 Windows 原生 Python 和 PowerShell。从本 Skill 目录运行 `py -3 --version`，确认版本至少为 3.11。安装器需要实际的 `codex.exe` 和所选 CLI 的 `.exe` 文件，也会尝试在 npm 的 Codex 平台包中查找 `codex.exe`。若只找到 `.cmd` 或 `.ps1` 启动脚本，请先在同一 PowerShell 窗口指定原生程序的绝对路径，例如 `$env:EXTERNAL_SUBAGENT_CLAUDE_BIN = 'C:\Tools\claude.exe'`。将示例路径替换为实际位置。其他 CLI 对应的变量见下文。

先按下文准备连接，再选一条命令预览。预览会列出目标文件，保留现有安装。

| 选用的 CLI | PowerShell 预览命令 |
| --- | --- |
| `opencode.exe`，沿用已有 API | `py -3 -X utf8 -B .\scripts\manage_relays.py install opencode --connection configured` |
| `opencode.exe`，内置免费模型 | `py -3 -X utf8 -B .\scripts\manage_relays.py install opencode --connection free` |
| `claude.exe`，直连 API | `py -3 -X utf8 -B .\scripts\manage_relays.py install claude --connection direct` |
| `claude.exe`，沿用 CC Switch | `py -3 -X utf8 -B .\scripts\manage_relays.py install claude --connection cc-switch` |
| `agy.exe`，继承 `GEMINI_API_KEY` | `py -3 -X utf8 -B .\scripts\manage_relays.py install agy --connection configured` |

新 Relay 默认沿用 Codex 的沙箱。三种 Relay 都可以单独选用 `--windows-sandbox elevated`，其他任务继续使用原设置。初次设置可能需要管理员批准。更新时省略这个选项会保留该 Relay 的选择，传入 `--windows-sandbox host` 可恢复跟随宿主。

确认预览后，给同一条命令追加 `--apply`，再用 `doctor` 检查该角色。例如，选用 Claude 直连时执行以下两步。

```powershell
py -3 -X utf8 -B .\scripts\manage_relays.py install claude --connection direct --apply
py -3 -X utf8 -B .\scripts\manage_relays.py doctor claude
```

若 Windows 11 上的 OpenCode 2.4.2 在 MXC 中进入项目时报 `EPERM`，可在预览和应用时都加上 `--windows-sandbox elevated`。完成离线诊断后，在同一 Codex home 的新聊天中按下文检查 hooks 和实际派发。

## 在 CLI 里准备连接

### Claude Code + DeepSeek 或自带 API

直连 Anthropic 兼容 API 时选择 `--connection direct`。将需要的键合并到 Claude 用户配置的 `env`，让用户在本机直接填 Key。Windows 默认配置文件是 `%USERPROFILE%\.claude\settings.json`，macOS 默认是 `~/.claude/settings.json`。已有 `CLAUDE_CONFIG_DIR` 时用相应的 `settings.json`。以下以 DeepSeek 为例，模型和其他支持字段以供应商说明为准。[DeepSeek 官方接入说明](https://api-docs.deepseek.com/quick_start/agent_integrations/claude_code/) · [Claude Code 设置](https://code.claude.com/docs/en/settings)

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "<在本机填自己的 Key>",
    "ANTHROPIC_MODEL": "deepseek-flash[1m]"
  }
}
```

用 Windows 文件权限或 macOS 的 `0600` 保护配置文件。已有 Anthropic 直连可沿用 `ANTHROPIC_API_KEY`。使用环境变量时，确认启动 Relay 的 Codex 进程能继承它们。直连模式会核对相关项目配置，以免地址或凭据与用户连接冲突。依赖 CC Switch 的用户保留现有选择，安装时使用 `--connection cc-switch`，随后用 worker 的 `--connection-check` 核对当前接收方。Claude Code 的订阅登录、OAuth 和自动切换代理需要专用适配。

在 Windows 上，建议把项目放在 `C:\work\project` 这类普通开发目录。Claude Code 2.1.332 在 `elevated` 沙箱下可能无法检查 `%LOCALAPPDATA%\Temp` 等目录的上级路径，导致工具在请求批准前就失败。遇到这种情况，请在可访问的开发目录里准备项目副本，开启新会话并核对实际文件结果。保留原目录的权限设置。使用 Bash 或 Monitor 时还需 [Git for Windows](https://code.claude.com/docs/en/setup)。

### OpenCode + 内置免费 DeepSeek

用 `opencode --version` 核对 CLI，适配器使用稳定版 V2 API，已在 2.4.2 上验收。OpenCode 2.4 起，worker 会等待内置插件激活后读取模型，并在重载配置后再次核对所选模型。模型目录核对通过后，仍需一条实际推理成功的合成任务才能确认该入口可用。[OpenCode V2 API](https://opencode.ai/docs/api)

在配置当时查看官方目录和 CLI 提供的模型。当前适配器核验 `opencode/deepseek-v4.1-flash-free`。这一入口通过 OpenCode 的内置匿名连接运行，省去了个人 DeepSeek Key。用户可用 `--connection free` 持久选择该入口，每次任务提交前检查固定模型、OpenCode 网关和零价格。默认的 `--connection configured` 沿用已有配置。收到上游 `Model is unavailable`、额度耗尽或其他拒绝时，报告实际原因，由用户决定是否换模型或入口。[OpenCode 官方免费模型](https://opencode.ai/docs/console/models/#free-models)

### OpenCode + 自有 API

已用 OpenCode 的用户可以沿用现有支持的 API 连接。对于 OpenAI 兼容端点，可在用户 `~/.config/opencode/opencode.jsonc` 或自己的 `OPENCODE_CONFIG_DIR` 配置供应商。模型 ID 在此示例里是 `personal/my-model`，按供应商真实模型名修改 `modelID`。让用户在本机的私有文件 `~/.config/opencode/keys/personal` 存入 Key。macOS 可使用 `0600`，Windows 可用当前用户的私有目录及 Windows 文件访问权限。Windows 的 `~` 指向 `%USERPROFILE%`。已有基于环境变量的接入可沿用 CLI 支持的 `{env:VARIABLE}`。保留其他现用配置。安装时选 `--connection configured`。[OpenCode 自定义供应商](https://opencode.ai/docs/providers/) · [OpenCode 配置变量](https://opencode.ai/docs/config/#variables)

```jsonc
{
  "model": "personal/my-model",
  "providers": {
    "personal": {
      "name": "Personal API",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": {
        "baseURL": "https://api.example.com/v1",
        "apiKey": "{file:~/.config/opencode/keys/personal}"
      },
      "models": {
        "my-model": {"modelID": "actual-provider-model"}
      }
    }
  }
}
```

检查实际工作目录中的配置优先级。有项目级配置时，核对最终选择的供应商、端点、模型和用户授权，再提交测试。当前的独立 server 接入读取支持的 API Key 和模型配置。OAuth、个人插件、外部 MCP 和企业托管配置需要相应扩展。旧版 `provider` 和新版 `providers` 为同一供应商选用其中一种配置格式。

### Antigravity CLI

用 `agy --version` 核对 CLI。`agy-relay` 通过 Google Gemini Developer API 使用固定模型 `gemini-4-hydrogen`。从用户自己的 Google AI Studio 项目获取 API Key，并核对该项目的实际计费档。在 Windows 上选 `--connection configured`，让启动 Relay 的进程继承 `GEMINI_API_KEY`。只在某个终端中临时设置变量时，已打开的 Codex 桌面应用无法收到它。可在 Relay 的 PowerShell 中用 `[bool]$env:GEMINI_API_KEY` 检查是否有值，避免显示密钥。[Antigravity CLI 和 API Key](https://antigravity.google/docs/install/) · [Gemini 模型价格](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-hydrogen)

macOS 也可以继承环境变量。仅限 macOS 的钥匙串选项可沿用已有条目，或在终端用隐藏输入创建。以下用 `my-agy-gemini` 作为示例服务名，两条命令应使用同一个名称。先将 `relay_manager` 设为本 Skill 中 `scripts/manage_relays.py` 的绝对路径。

```sh
security add-generic-password -a "$USER" -s my-agy-gemini -U -w
python3.13 -B "$relay_manager" install agy --agy-keychain-service my-agy-gemini
```

确认预览后为第二条命令追加 `--apply`。配置只记录服务名。Relay 在每次启动或恢复时读取条目，为该次 worker 命令设置环境变量。用 `install agy --connection configured --apply` 可切回继承 `GEMINI_API_KEY`。

每次执行或恢复由新建的 `agy-relay` 启动对应 worker，并保留此次执行的句柄。恢复时传同一项目的显式 session UUID。当前 headless 模式遇到需要互动批准的工具操作会拒绝该操作。[Antigravity headless 协议](https://antigravity.google/docs/cli/headless/)

## 安装、修改或移除 Relay

以下为 macOS 示例。将 `relay_manager` 赋值为本 Skill 中 `scripts/manage_relays.py` 的绝对路径，使用 Python 3.11+。在 Windows 上，将 `python3.13 -B "$relay_manager"` 换成 `py -3 -X utf8 -B .\scripts\manage_relays.py`。

```sh
python3.13 -B "$relay_manager" status
python3.13 -B "$relay_manager" doctor opencode
python3.13 -B "$relay_manager" install claude --connection direct
python3.13 -B "$relay_manager" install opencode --connection free
python3.13 -B "$relay_manager" install agy
python3.13 -B "$relay_manager" remove opencode
```

`status` 和 `doctor` 都提供 `healthy` 和 `issues`。可用 `doctor <cli>` 检查指定 Relay，或直接用 `doctor` 检查所有受管理的 Relay。角色、绑定的 Python 和 CLI 路径、运行文件及 `hooks.json` 都在本地检查。发现问题或没有可诊断的受管理 Relay 时，`doctor` 返回退出码 1。`status` 仍以退出码 0 返回可读取的清单，包括独立安装的 Relay。另按「从 Codex 验证」确认 hooks 信任、供应商连接及实际推理。

`install` 和 `remove` 默认预览，追加 `--apply` 会写入文件。用 `install` 更新已有连接。初始化时可用 `--relay-model MODEL_ID --relay-effort LEVEL` 应用已选的 Codex 分工。重复安装会沿用现有 Relay 模型与思考强度，除非这次显式修改这些字段。安装时使用当前 `PATH` 查找 CLI，也可以用 `EXTERNAL_SUBAGENT_CLAUDE_BIN`、`EXTERNAL_SUBAGENT_OPENCODE_BIN`、`EXTERNAL_SUBAGENT_AGY_BIN`、`EXTERNAL_SUBAGENT_CODEX_BIN` 指定绝对可执行路径。

安装脚本生成 `$CODEX_HOME/agents/<cli>-relay.toml`，合并 `$CODEX_HOME/hooks.json`，并将运行代码、所选描述和共享状态放在 `$CODEX_HOME/external-subagent/`。更新与移除前先让该接入的运行任务结束。碰到手工安装的旧角色、旧 lifecycle hooks 或改动过的专用角色指令时，先检查冲突的实际文件，再决定保留现有安装还是迁移。移除释放相应角色与 hook 注册，用户仍可读取原有会话和记录。

单独为外部 subagent 选择模型时，定点编辑已安装的 `external-subagent/config/models.toml` 对应的 `[claude-code]` 或 `[opencode]` 段。添加 `model = "..."` 覆盖选择，移除该字段可恢复沿用 CLI。OpenCode 使用 `provider/model`，变体可写成 `provider/model#variant`。OpenCode 免费模式使用固定的免费模型，原模型覆盖会在 `install opencode --connection configured --apply` 恢复生效。用独立覆盖文件完成一次性验证时，遵循对应 worker 手册的 `--model-config` 约定。免费模式只接受指向该免费模型的显式覆盖。

## 将 OpenCode 设为默认外部助手

用户明确要求默认使用 OpenCode 时，在选定作用域的有效 `AGENTS.md` 或 `AGENTS.override.md` 中，更新现有分工段落。例如「在用户授权的范围内，适合由外部 CLI 独立处理的简单或中等任务默认交给 `opencode-relay`。用户点名其他角色时优先遵循其选择。需要 Codex 原生工具的任务交给具备该工具的内部角色。」在新聊天中分别检查默认分工和显式点名的效果。

## 从 Codex 验证

1. 从同一个 Codex home 开新聊天，确认已加载所选角色，并在 Codex CLI 的 `/hooks` 或桌面 **Settings → Hooks** 审查和信任新增或变动的 lifecycle hooks。若项目配置或管理员禁用了 hooks，使用 Codex 提供的配置入口处理当前工作环境。[Codex hooks](https://developers.openai.com/codex/hooks/)
2. 在空测试目录，明确实际接收方和测试内容，使用已有授权向所选 CLI 委派「原样返回 `relay-ok-731`」。建议用只读范围。Claude 先按已安装角色指向的手册运行 `--connection-check`，OpenCode 核对 `connection_verified`。每次派发或恢复使用新的 Relay 及匹配的 `SubagentStart` scope。
3. 核对外部 worker 返回的 `run_ref`、实际连接、`worker.final` 和 Codex 聊天显示的原文。按 worker 手册读取完整事件并核验哈希，在回传前执行 ACK。对 AGY，Relay 的最终消息只显示 `worker.final.text` 原文，进度、运行引用和校验结果放在过程消息。

在 Windows 上恢复会话时，保留同一 Windows 账号、Relay 安装、工作目录和会话 UUID。各 CLI 的原生会话数据保存在 `%LOCALAPPDATA%\CodexExternalSubagent\` 下。更新时请保留这个目录和 Codex home 中的 Relay 状态。

## Windows 验收范围

Windows 11 ARM64 和 Windows Server 2025 x64 均通过了[三种原生 CLI 的 `elevated` 沙箱测试](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48933750714)。Claude Code 2.1.332 和 AGY 1.5.29 连接本机模拟接口，未使用真实付费账号。测试覆盖各自支持的权限处理、会话恢复和取消清理。OpenCode 2.4.2 还通过了[两个平台的匿名推理步骤](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48928569471)。该链接指向较早的一轮测试，Claude 的问题随后已修复。

在独立测试中，本地 Qwen 在两种架构上均判断了启动时机，生成由 Codex 实际执行的 PowerShell 命令，并通过 OpenCode 回答算术题。父回合和 API 消息封装由脚本驱动。[随包分发的停止观察器](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48934450644)在两台云机上均核对了被中断的回合并确认清理。

Codex app-server 的 `turn/interrupt` 已通过验证。Windows 桌面 Stop 按钮仍待手动验证。若已安装 OpenCode Relay，可按[桌面 Stop 指南](desktop-stop.zh-CN.md)检查按钮和进程清理。
