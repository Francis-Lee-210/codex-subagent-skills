# 本机角色配置与验证

## 找到有效定义

1. 确认请求适用于一个项目、用户级配置还是本次任务。查当前客户端使用的 `CODEX_HOME`，默认是 macOS/Linux 的 `~/.codex`，Windows 原生 Codex 的 `%USERPROFILE%\.codex`。个人角色定义通常位于 `<CODEX_HOME>/agents/`，项目角色定义通常位于受信任项目的 `.codex/agents/`。检查当前工作目录相关的项目层、客户端加载的配置方案及显式角色引用。不同层出现同名角色时，用客户端显示或新会话确认生效来源，再决定编辑哪一层。[Codex 自定义角色](https://developers.openai.com/codex/subagents) · [Windows Codex home](https://learn.chatgpt.com/docs/windows/windows-app)
2. 核对角色的 `name`、`description`、`developer_instructions`、`model`、`model_reasoning_effort` 和 `model_provider`。模型或思考档省略时核对继承来源。读取相关 `AGENTS.md` 或 `AGENTS.override.md` 中决定任务分配的段落。查看配置只需输出这些相关信息和来源路径，凭据及其他个人设置留在本机。
3. 用户报告文件已改但聊天仍用旧角色时，比较实际加载配置、活动会话和开发源文件。用户级和项目级的来源分别确认。自定义模型供应商需确认对应模型 ID 和思考档由该连接支持。

## 应用已选方案

在 Skill 目录用 Python 3.11 或更高版本预览方案。脚本只输出 JSON，不写入配置。选择 `economy`、`balanced` 或 `capability`，仅在用户选择 Terra 时加 `--include-terra`。

```sh
python3 -B scripts/render_roles.py --profile balanced
python3 -B scripts/render_roles.py --profile capability --include-terra
```

Windows PowerShell 可用 `py -3 .\scripts\render_roles.py --profile balanced`。原生 Windows 的用户角色目录是 `%USERPROFILE%\.codex\agents\`，项目角色目录是 `.codex\agents\`。

- `native_roles` 是各角色的 TOML。默认三个核心角色，未选择可选角色时不删除已安装的 Terra。
- `routing` 是主 Agent 的[分派与交接规则](routing.md)。用实际角色名替换模板里的默认名称。配置整套分工时，合并到相应作用范围内生效的 `AGENTS.md`、`AGENTS.override.md` 或它已引用的分工文件。更新原分工段落，避免保留相互矛盾的旧规则或重复追加。用户只改模型时保留现有分工。
- `main_suggestion` 仅供推荐。仅在用户明确要求更换主模型或思考档时调整对应设置。
- `relay_defaults` 只适用于用户选中的 Codex 侧 Relay。

- **创建角色时**，将用户选定的 TOML 写入对应作用范围的 `agents/` 目录，并按实际可用模型调整。已有同职责角色时复用。当前配置禁用了原生子代理时，仅在用户选择启用子代理且对应设置层允许时修改开关。[Codex 自定义角色](https://developers.openai.com/codex/subagents)
- **修改一个角色或切换预设时**，在现有角色的有效文件做局部补丁。纯模型切换只改 `model` 和 `model_reasoning_effort` 中需要变动的字段。保留描述、指令、工具权限、MCP、供应商、未知字段和注释。写入前按解析后的 TOML 比较差异，避免整表重新序列化。若发现显式自定义设置与选中的预设冲突，先说清将改哪项，再用已有授权处理或向用户确认这一项。
- **升级已有分工时**，将执行角色模板中的交接要求合入原有指令，保留用户额外限制和自定义职责。核对主 Agent 的接手条件及原有默认 CLI，遇到工具或权限问题不得通过改派绕过。用户只请求调整路由时保留原模型和思考强度。
- **修改 Relay 自身的模型和思考强度时**，保留角色名、运行命令、手册和生命周期指令。已安装且在所选范围内的 Relay 才应用 `relay_defaults`。由 `manage-external-subagents` 维护外部执行模型、API、CLI 路径、hooks 和运行状态。

如果同时修改几份文件，先解析并检查全部候选内容。保留这次局部编辑可恢复所需的原值，并按目标作用范围写入。若发生部分写入，核对已写入的内容，只恢复本次具体改动或明确报告剩余变动。遇到平台写入限制时按当前环境审批机制处理。

## 验证结果

解析并重读变更文件，确认角色字段与任务分配表一致，所选范围以外的字段和角色没有变化。重复应用同一套预设应得到空差异。然后检查一个新聊天中可见的角色和模型元数据。用户授权实际运行时，可委派一个小任务，同时确认是谁执行、显示的模型和思考档是否符合选择。Computer Use 用一个有明确目标、易核对的只读操作验证工具可用性。当前客户端需要新聊天或重载时，在新会话观察后再报告生效。若仅完成文件检查，明确标示运行尚待验证。
