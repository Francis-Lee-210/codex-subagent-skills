---
name: configure-subagents
description: Configure Codex subagent roles, reasoning effort, presets and handoffs. 调整内部角色、Computer Use、Codex 侧 Relay 与动态升级规则，切换省额度、均衡或能力优先预设。
---

# 配置 Codex subagent

处理 Codex 原生角色分工，包括 `claude-relay`、`opencode-relay` 等 Relay 自己的模型和思考强度。外部 CLI 使用的供应商、API、执行模型及接入由 `manage-external-subagents` 处理。首次整套配置由 `setup-subagents` 引导，可直接交给本 Skill 应用已经选定的角色方案。

## 确定范围

- **查看或建议时**，读取当前生效的角色与来源，解释谁做什么、使用哪个模型和思考档，列出与建议的差异。
- **只指定本次任务时**，使用本次调用支持的模型或选一个已加载的适用角色。遇到固定了模型和思考强度的角色，核对实际派遣参数及结果。只对本次派遣应用选择。
- **调整一个角色时**，根据用户指定的角色和字段修改。职责变化时同时检查已有任务分配规则是否需要在本次范围内同步。
- **创建角色或切换整套预设时**，使用已有的用户选择。用户只说套餐时，按套餐和任务需求提出方案，待用户选定再应用。切换预设按现有职责对应角色，并注明新增角色与保留的自定义例外。

## 推荐时解释模型为什么适合任务

需要选模型或预设时，读 [模型特点与预设](references/model-profiles.md)。先看任务需要什么能力与工具，再看不确定性、错误代价、执行频率和额度偏好。一项典型建议应说明任务、角色、模型、思考强度和选择理由。用户的明确选择优先。

For an English-language setup, use the [English model and preset guide](references/model-profiles.en.md) to explain the proposed roles in the user's language.

## 把分工写到主 Agent 和执行角色两端

初始化整套分工或更新分级时，把[动态分派规则](references/routing.md)合入生效的主 Agent 指令，按已安装角色名称和授权范围调整。同时让执行角色知道何时停止、如何回交进度和证据。常规 Computer Use 和简单任务共用 Luna Max，点击或输入前核对实际工具。默认三角色，只有用户选择视觉专员时才新增 Terra。保留已有的自定义角色。

初次派发只决定起点。遇到停滞、范围扩大或结果无法验证时，主 Agent 核对已发生的操作，指导原执行者、接手或只改派未完成部分。可直接跳到适合的角色。能力升级不能绕过权限、改变用户点名的选择或扩大外部数据授权。切换预设不自动改变主模型和运行模式。

## 找到实际配置，再应用和验证

根据[本机配置与验证](references/local-configuration.md)找到实际使用的角色和主 Agent 指令，运行随附脚本预览选定方案。区分源模板、文件值和当前会话已加载的值。

仅应用用户已授权的角色、字段和作用范围。用最小差异修改对应 TOML 和已有任务分配规则，保留无关字段、自定义角色及原有 CLI 连接设置。套用文件后先核对解析和差异，再检查新会话实际加载的角色。报告已经验证的配置、运行验证结果及仍待确认的工具能力。
