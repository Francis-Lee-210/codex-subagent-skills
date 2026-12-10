# 本地 Codex 接入外部 CLI

原生 Windows 可接入 OpenCode V2，macOS 支持 OpenCode、Claude Code 和 AGY。需要本机 Codex CLI、Python 3.11+ 和选定的 CLI。

安装脚本解析当前 `CODEX_HOME`，默认使用 `~/.codex`。指定其他安装时加 `--codex-home /absolute/path`，并在验收时打开使用同一配置位置的 Codex。

在原生 Windows PowerShell 中，从本 Skill 目录运行以下命令。先确认 OpenCode 自己能使用选定的供应商。

```powershell
py -3 -B .\scripts\manage_relays.py install opencode --connection configured
py -3 -B .\scripts\manage_relays.py install opencode --connection configured --apply
py -3 -B .\scripts\manage_relays.py doctor opencode
```

Windows 11 ARM64 和 Windows Server 2025 x64 均用 `elevated` 沙箱完成了 OpenCode 2.4.2 的实际派发。Windows 11 的 MXC 云机在同版 OpenCode 进入项目目录时返回 `EPERM`。安装器沿用现有沙箱设置。第二条命令在用户确认预览后运行。如果 OpenCode 在 MXC 下启动时报告工作区访问错误，可以向用户提供仅为 OpenCode 启用 `elevated` 沙箱的选项。在上述两条 `install` 命令中追加 `--windows-sandbox elevated`。Codex 可能需要管理员批准完成该沙箱的初次设置。以后用 `--windows-sandbox host` 恢复跟随宿主。同一个 Codex home 的新聊天中，审核已安装的 hooks，再验证一次实际派发。

## 在 CLI 里准备连接

### Claude Code + DeepSeek 或自带 API

在 Claude Code 里使用 Anthropic 兼容 API 时，连接和模型由 Claude 用户配置的 `env` 提供。让用户在本机直接填 Key。标准 macOS 用户配置文件是 `~/.claude/settings.json`，已有 `CLAUDE_CONFIG_DIR` 时用相应的 `settings.json`。将需要的键合并到 `env`。以下是 DeepSeek 当前提供的主要字段示例，模型和其他支持字段以供应商说明为准。[DeepSeek 官方接入说明](https://api-docs.deepseek.com/quick_start/agent_integrations/claude_code/) · [Claude Code 设置](https://code.claude.com/docs/en/settings)

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "<在本机填自己的 Key>",
    "ANTHROPIC_MODEL": "deepseek-flash[1m]"
  }
}
```

确认密钥只留在用户主目录的私有 CLI 配置，文件权限可以设为 `0600`。如果已有 Anthropic 直连，通过其支持的 `ANTHROPIC_API_KEY` 配置方式继续用原连接。使用环境变量时，确认它们同样存在于启动 Relay 的 Codex 进程。终端里临时导出的值只对子进程可见。直连模式会核对相关项目配置，以免实际地址或凭据与用户连接冲突。依赖 CC Switch 的用户保留现有选择，安装时使用 `--connection cc-switch`，随后用 worker 的 `--connection-check` 核对当前接收方。Claude Code 的订阅登录、OAuth 和自动切换代理需要专用适配。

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

用 `agy --version` 核对 CLI，本套适配已在 1.5.25 验收。`agy-relay` 通过 Google Gemini Developer API 使用固定模型 `gemini-4-hydrogen`。从用户自己的 Google AI Studio 项目获取 API key，并核对该项目的实际计费档。可沿用已有的 `GEMINI_API_KEY` 环境变量，确保执行 Relay 的 shell 能收到它。终端临时设置的变量只对子进程可见。[Antigravity CLI 和 API Key](https://antigravity.google/docs/install/) · [Gemini 模型价格](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-hydrogen)

用户选择 macOS 钥匙串时，可沿用其选定的条目，或让用户在自己的终端用隐藏输入创建。以下用 `my-agy-gemini` 作为示例服务名，两条命令应使用同一个名称。

```sh
security add-generic-password -a "$USER" -s my-agy-gemini -U -w
python3.13 -B "$relay_manager" install agy --agy-keychain-service my-agy-gemini
```

确认预览后为第二条命令追加 `--apply`。配置只记录服务名。Relay 在每次启动或恢复时读取条目，为该次 worker 命令设置环境变量。用 `install agy --connection configured --apply` 可切回继承 `GEMINI_API_KEY`。

每次执行或恢复由新建的 `agy-relay` 启动对应 worker，并保留此次执行的句柄。恢复时传同一项目的显式 session UUID。当前 headless 模式遇到需要互动批准的工具操作会拒绝该操作。[Antigravity headless 协议](https://antigravity.google/docs/cli/headless/)

## 安装、修改或移除 Relay

将 `relay_manager` 赋值为本 Skill 中 `scripts/manage_relays.py` 的绝对路径。在新 shell 中重复使用同一个路径。用正在使用的 Python 3.11+ 运行以下命令。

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
3. 核对外部 worker 返回的 `run_ref`、实际连接、`worker.final` 和 Codex 聊天显示的原文。按 worker 手册读取完整事件并核验哈希，在回传前执行 ACK。对 AGY，Relay 的最终消息只显示 `worker.final.text` 原文，进度、run reference 和校验结果放在过程消息。需要验证停止时，让测试运行保持活动，再观察 Codex Stop 或等价的宿主中断有没有取消正确任务并清理其进程。将检查结果逐项报告，桌面按钮、运行中控制、后台权限和恢复各自以实际测试为准。
