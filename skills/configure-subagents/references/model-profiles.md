# 模型特点与预设

## 按任务选择

| 模型 | 适合的工作 | 思考强度建议 |
| --- | --- | --- |
| GPT-6 Luna | 高频、范围窄、结果容易核对的工作，例如取字段、做一处修改、转达 Relay 指令 | 日常可从 `medium` 开始。任务范围明确但判断步骤较多时再提高。 |
| GPT-6.1 Terra | 视觉判断与 Computer Use，例如定位界面控件、操作桌面或浏览器、核对截图 | 常规操作从 `medium` 开始。遇到多个页面、状态变化或较多视觉歧义时可升到 `high`。 |
| GPT-6.2 Sol | 通用工程与多步骤任务，例如实现功能、跨文件修复、验证测试、复杂界面流程 | 常规用 `medium`。依赖较多、难度一时不清楚时可用 `high` 或 `xhigh`。 |
| GPT-6.3 Astra | 难定位的故障、跨模块架构、长推理链和错误代价高的决策 | 按真正的难度提高思考档。能力优先预设用 `max` 给专家角色，日常任务仍可分给更合适的角色。 |

复杂 Computer Use 可以由 Sol 或 Astra 规划，实际操作交给有相应工具的内部角色。若当前 Codex 子代理不具备该工具，由有能力的主聊天完成操作并提供结果。模型能理解截图和客户端能操作界面是两项独立条件。模型特点参考 [OpenAI 模型选择指南](https://developers.openai.com/api/docs/guides/model-selection)。

## 两套起始预设

| 职责 | 省额度 `economy` · Plus 推荐 | 能力优先 `capability` · Pro 推荐 |
| --- | --- | --- |
| 简单、容易验收的任务 | GPT-6 Luna · `medium` | GPT-6.2 Sol · `max` |
| Computer Use、截图理解 | GPT-6.1 Terra · `medium` | GPT-6.1 Terra · `high`，复杂操作可按工具权限选 GPT-6.2 Sol · `high` |
| 常规工程实现 | GPT-6.2 Sol · `medium` | GPT-6.2 Sol · `xhigh` |
| 难题与高代价判断 | GPT-6.2 Sol · `high`，可为本次任务选 Astra | GPT-6.3 Astra · `max` |
| 已接入的外部 CLI 的 Codex 侧 Relay | GPT-6 Luna · `medium` | GPT-6.2 Sol · `medium` |

预设的模型和思考档可在 [预设数据](../assets/profiles.toml) 查到。角色名是稳定标识，例如 `luna-worker` 在能力优先方案可以使用 Sol。已经有同职责自定义角色时，沿用现有名称和分工。

Plus 可以选能力优先或只给一个难题选 Astra。Pro 可以长期用省额度预设。Business、Enterprise 和 Edu 按用户偏好、工作区实际可用的模型和管理员设置选起点。信息不足时展示两套预设，让用户按任务需求选择。使用 API Key 登录 Codex 时，按该 API 连接的模型目录和费率推荐。

模型可见性、支持的思考强度、速度和用量随账号、客户端与工作区变化。应用前通过目标账号的模型选择器，或客户端确实可用的模型目录能力，核对模型和思考档。模型有能力但账号暂不可用时，提出满足同一任务要求的可用选择。额度紧时也可降低非关键任务的思考强度并保持 Standard 速度。单次任务的实际用量取决于上下文、工具和推理过程。费率与可用性以当前官方资料及账号显示为准。[Codex 价格和用量](https://developers.openai.com/codex/pricing) · [账号额度](https://chatgpt.com/codex/settings/usage)
