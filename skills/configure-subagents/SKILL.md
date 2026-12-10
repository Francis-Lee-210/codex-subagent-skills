---
name: configure-subagents
description: Configure Codex subagent roles, models, reasoning effort and task routing. 查看或调整内部角色、Computer Use 和 Codex 侧 Relay，切换省额度或能力优先预设。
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

把 Computer Use 作为工具需求单列。处理界面、浏览器或截图的角色须实际能使用所需 Codex 工具。只需看截图时可用支持视觉的角色，实际点击、输入或滚动时检查工具权限。把较轻量的推理设置用于熟悉、易核对的步骤，复杂任务再提高。套餐提示用于推荐起点，用户可自由切换预设或单独调整任一角色。

## 找到实际配置，再应用和验证

根据本机配置与验证说明，找到当前客户端、项目和配置方案实际使用的角色定义。源模板、文件中的值和会话加载的值分别记录。创建省额度或能力优先起始角色时，运行随附的脚本生成候选内容。[本机配置与验证](references/local-configuration.md)

仅应用用户已授权的角色、字段和作用范围。用最小差异修改对应 TOML 和已有任务分配规则，保留无关字段、自定义角色及原有 CLI 连接设置。套用文件后先核对解析和差异，再检查新会话实际加载的角色。报告已经验证的配置、运行验证结果及仍待确认的工具能力。
