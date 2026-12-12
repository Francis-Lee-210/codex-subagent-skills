# 模型特点与预设

[English](model-profiles.en.md) · **简体中文**

## 决定起点，按实际进展调整

- **GPT-6 Luna** 负责范围明确、容易验证的任务。三套预设都用 `max`，包括常规 Computer Use。例子是从多页订单中核对同一字段。点击或输入前确认工具可用，操作后核对界面。只看截图和控制桌面需要的能力不同。
- **GPT-6.2 Sol** 负责普通工程、多步骤实现和跨文件分析。例如把复现出来的表单错误定位到代码、修复并跑测试。
- **GPT-6.3 Astra** 适合疑难故障、架构和高代价判断。已知的高风险任务可以直接从这里开始。主模型已是 Astra 时，让它保留连续推理，按需分出独立排查或复核任务。
- **GPT-6.1 Terra** 是可选的视觉专员，适合经常需要解释密集图表或歧义界面的用户。没有 Terra 时，交由有相应能力的主 Agent 或其他角色处理。

[分派与交接规则](routing.md)适用于所有预设。Luna 无法判断一项设置是否保存时，先交回已点击的控件、当前页面和证据。主 Agent 可以指导它只读核对，也可以只交接未解决的问题。Sol 的修复遇到跨模块冲突、外部 CLI 超时留下部分修改时，也要先检查现状，避免重复操作。禁止通过换模型或换 CLI 绕过权限和用户的明确选择。

## 三套起始预设

| 职责 | 省额度 `economy` | 均衡 `balanced` | 能力优先 `capability` |
| --- | --- | --- | --- |
| 主模型建议（单独选择） | 6.2 Sol · high | 6.3 Astra · high | 6.3 Astra · ultra |
| `luna-worker` 简单任务和常规 Computer Use | 6 Luna · max | 6 Luna · max | 6 Luna · max |
| `sol-worker` 常规工程 | 6.2 Sol · medium | 6.2 Sol · high | 6.2 Sol · xhigh |
| `astra-specialist` 难题与复核 | 6.2 Sol · high | 6.3 Astra · high | 6.3 Astra · max |
| 可选 `computer-use-worker` 视觉专员 | 6.1 Terra · medium | 6.1 Terra · high | 6.1 Terra · high |
| 已接入的 Codex 侧 Relay | 6 Luna · medium | 6 Luna · medium | 6 Luna · medium |

默认只创建三个核心角色。角色名标明职责，省额度版的专家使用 Sol。保留现有同职责角色的名称和自定义设置。Relay 只负责转交和回传，外部执行模型另选。[预设数据](../assets/profiles.toml)

Plus 可从均衡开始，Pro 可选能力优先。额度紧时可选省额度，已有明确偏好时直接沿用。结合目标账号可用模型、思考档和工作区限制推荐。按 API 或点数付费时，核对实际费率，避免用订阅消息数推算成本。若目标模型不可用，说明限制并提出可行选择。

主模型建议独立于角色配置。对需要反复验证且有明确完成条件的长任务，可建议支持的客户端使用 Persistent 模式，并提示额外用量。保留用户现有选择，除非用户要求修改。

[OpenAI 模型选择指南](https://learn.chatgpt.com/docs/model-selection) · [Persistent 模式](https://learn.chatgpt.com/docs/long-running-work) · [额度与价格](https://learn.chatgpt.com/docs/pricing) · [账号用量](https://chatgpt.com/codex/settings/usage)
