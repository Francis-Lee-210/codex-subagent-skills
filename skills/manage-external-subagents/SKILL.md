---
name: manage-external-subagents
description: Connect, inspect, update, troubleshoot, or remove external CLI subagents for local Codex. Use for Claude Code, OpenCode, Antigravity, other CLI feasibility checks, or changing an external provider, API connection, or execution model. 管理外部 CLI、API、外部模型、Relay 安装与验证。
---

# 管理外部 Subagent

外部 CLI 运行任务，Codex 的 Relay 负责委派、处理交互和回传。修改 Relay 自身使用的 Codex 模型或思考强度时，使用 `configure-subagents` 的角色配置流程。修改外部执行模型时，沿用当前连接并调整 CLI 或外部模型覆盖文件。

macOS 和原生 Windows 均支持 OpenCode V2、Claude Code 和 Antigravity CLI（AGY）。在 Windows 上使用原生 Python 3.11+、`codex.exe` 和选定的 `opencode.exe`、`claude.exe` 或 `agy.exe`。WSL 尚未适配。其他组合按下文的 CLI 可行性流程处理。

1. 核对用户指定的 CLI、本机可执行文件、Codex 配置范围和有效外部连接。已指定供应商或 CLI 时直接检查该组合。只有 API Key 的用户先在相应 CLI 支持的本机位置完成凭据配置。需要展示错误时，只返回必要的脱敏信息。
2. 用 [`scripts/manage_relays.py`](scripts/manage_relays.py) 查看状态、运行离线诊断或预览变更。安装前选定 CLI、连接方式和目标 Codex home。排查已有接入时，用 `doctor <cli>` 检查角色、绑定的可执行文件、运行文件和本机生命周期 hooks。根据 `issues` 报告缺项。使用对应 CLI 的官方安装说明。[已支持的 CLI](references/supported-clis.md) · [English CLI guide](references/supported-clis.en.md)
3. 在新 Codex 聊天中核对角色与 hooks。使用用户同意的连接发送合成短任务，确认外部 worker 的记录、实际供应商、模型和 Codex 收到的结果。OpenCode 需要确认所选模型完成实际推理，AGY 的成功回复由 Relay 原样交付。停止、权限问答和恢复均按实际完成的检查报告。已运行的任务保留它启动时选择的连接。

用户要求把 OpenCode 设为默认外部助手时，按接入参考更新所选作用域现有的任务分配规则。已点名的角色、任务需要的工具和用户授权优先。[默认外部助手设置](references/supported-clis.md#将-opencode-设为默认外部助手)

## Windows 安装与排障

- 新 Relay 默认沿用宿主沙箱。若 OpenCode 在 MXC 中进入项目时报 `EPERM`，可预览 `install opencode --windows-sandbox elevated`。三种 Relay 都能单独选择 `elevated`，首次设置可能需要管理员批准。更新时保留原选择，用 `--windows-sandbox host` 恢复跟随宿主。
- Claude 项目放在 `C:\work\project` 等普通开发目录。若项目在 `%LOCALAPPDATA%\Temp` 下，Claude 可能在请求工具批准前就因无法检查上级目录而失败。AGY 使用 `--connection configured`，确认启动 Relay 的进程继承了 `GEMINI_API_KEY`，不要输出密钥。钥匙串仅适用于 macOS。
- 区分 Codex app-server 的 `turn/interrupt` 和手动点击桌面 Stop。随附检查使用已安装的 OpenCode Relay 和本机测试进程。[Windows 桌面 Stop 验收](references/desktop-stop.zh-CN.md) · [English Stop guide](references/desktop-stop.en.md)

## 与主 Agent 交接

设置外部分派时，将交接规则同步到同一作用域的主 Agent 指令。只委派已获授权、范围明确且可独立验收的工作。交代可改文件、验收条件和遇阻时要回报的进度、证据与剩余问题。需要 Codex 原生工具的操作由具有该工具的内部角色或主 Agent 完成。

遇到停滞、失败、超时或部分完成时，保留 Relay 的原始结果或错误和运行引用。主 Agent 先核实执行是否结束、工作区变化和外部副作用，避免并发写入或重复提交。再按实际情况指导原执行者、接手或仅改派剩余部分。遵循各 Relay 的恢复、原文交付与清理要求。不得通过更换 CLI、供应商或模型绕过用户选择、权限拒绝或授权范围。

如果用户只问「能不能接这个 CLI」，先读 CLI 的当前帮助和官方文档。确认它能否非交互接收任务、识别失败并回传完整结果，再检查取消、权限交互和恢复能力。三个基础条件满足时，可以按用户选择做一次范围明确的基础委派。可直接用 Codex 原生子代理启动该 CLI 并回传结果。将这些表现与已有 Relay 的能力分别说明，然后再决定是否需要正式适配器。

使用用户选定的接收方和授权范围。CLI 自己读取密钥。向用户说明外部验证请求会发送的合成内容及预计费用，并使用已有的适用授权。离线结果仅反映已安装的本机文件。按步骤 3 分别验证 Codex 的 hooks 信任、供应商连接和实际推理。
