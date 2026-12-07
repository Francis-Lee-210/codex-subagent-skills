---
name: manage-external-subagents
description: Connect, inspect, update, troubleshoot, or remove external CLI subagents for local Codex. Use for Claude Code, OpenCode, Antigravity, other CLI feasibility checks, or changing an external provider, API connection, or execution model. 管理外部 CLI、API、外部模型、Relay 安装与验证。
---

# 管理外部 Subagent

外部 CLI 运行任务，Codex 的 Relay 负责委派、处理交互和回传。修改 Relay 自身使用的 Codex 模型或思考强度时，使用 `configure-subagents` 的角色配置流程。修改外部执行模型时，沿用当前连接并调整 CLI 或外部模型覆盖文件。

随包的 Relay 安装和运行使用 macOS 的进程管理及沙箱。Windows 上可以用 `configure-subagents` 配置 Codex 内部角色，也可以调查 CLI 的基础委派能力。完整的 Relay 流程目前限 macOS。

1. 核对用户指定的 CLI、本机可执行文件、Codex 配置范围和有效外部连接。已指定供应商或 CLI 时直接检查该组合。只有 API Key 的用户先在相应 CLI 支持的本机位置完成凭据配置。需要展示错误时，只返回必要的脱敏信息。
2. 用 [`scripts/manage_relays.py`](scripts/manage_relays.py) 查看状态或预览变更。选定 CLI、连接方式和目标 Codex home 后，应用用户要求的范围。安装、切换或移除 Relay 的具体命令及连接示例见 [已支持的 CLI](references/supported-clis.md)。真实 CLI 的上手安装选用其官方说明。
3. 在新 Codex 聊天中核对角色与 hooks。使用用户同意的连接发送合成短任务，确认外部 worker 的记录、实际供应商、模型和 Codex 收到的结果。OpenCode 需要确认所选模型完成实际推理，AGY 的成功回复由 Relay 原样交付。停止、权限问答和恢复均按实际完成的检查报告。已运行的任务保留它启动时选择的连接。

用户要求把 OpenCode 设为默认外部助手时，按接入参考更新所选作用域现有的任务分配规则。已点名的角色、任务需要的工具和用户授权优先。[默认外部助手设置](references/supported-clis.md#将-opencode-设为默认外部助手)

如果用户只问「能不能接这个 CLI」，先读 CLI 的当前帮助和官方文档。确认它能否非交互接收任务、识别失败并回传完整结果，再检查取消、权限交互和恢复能力。三个基础条件满足时，可以按用户选择做一次范围明确的基础委派。可直接用 Codex 原生子代理启动该 CLI 并回传结果。将这些表现与已有 Relay 的能力分别说明，然后再决定是否需要正式适配器。

使用用户选定的接收方和授权范围。CLI 自己读取密钥。向用户说明外部验证请求会发送的合成内容及预计费用，并使用已有的适用授权。用户要求检查时，先完成本机检查。
