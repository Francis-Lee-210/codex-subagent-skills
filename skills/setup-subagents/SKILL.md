---
name: setup-subagents
description: >-
  Set up Codex subagents, choose model and effort presets, connect an optional external CLI,
  or install and repair companion skills with approval.
  初始化 Codex 子代理，按任务和额度选择模型与思考强度，按需接入外部 CLI，或在用户同意后安装和修复配套 Skill。
---

# 初始化 Codex Subagents

按用户选定的范围完成首次配置。已点名的 CLI、模型、作用范围和套餐偏好直接沿用。已有部分配置时，查看生效的角色和连接，仅补齐用户需要的部分。

开始前识别 Codex 当前运行在 macOS、原生 Windows 还是 WSL。macOS 和原生 Windows 都可接入 OpenCode V2、Claude Code 和 Antigravity CLI（AGY）。WSL 的外部 Relay 尚待适配。只配置内部角色时可跳过外部 CLI 检查。

## 1. 简短介绍与选择

用两三句话介绍 Codex 如何用不同的内部模型处理简单任务、工程开发、界面操作和难题，以及如何把任务交给本机的外部 CLI，在 Codex 里跟进和接收结果。用户可以选择整套推荐、仅内部分工、仅外部接入，或先了解建议。先回应已经表达的选择，避免让用户重复回答。

需要展示效果时，用用户熟悉的任务举例，说明主 Codex 如何分配可独立并行的工作、让合适的角色执行并汇总验证。说明节省推理用量或时间取决于任务，委派本身也消耗上下文和时间。

### 配套 Skill 检查与安装

查看当前 Codex 可用的 Skill 和实际路径，包括当前项目与个人范围。`configure-subagents` 负责内部角色和套餐预设，`manage-external-subagents` 负责外部 CLI 接入。沿用当前已启用的版本及其资源路径。对于本分发包的配套 Skill，即使 `SKILL.md` 已存在，也要预览本次需要的 Skill 所缺文件。直接检查实际使用的目录，保留禁用设置和自定义文件。

需要配置且有缺项时，告诉用户缺哪些 Skill 或文件、各做什么，以及准备写入的目录。让用户选择安装或修复指定项，也可以跳过。只问建议时直接说明分工。**等用户明确同意安装或修复后才写入。** “按推荐配置”只确定配置方案。如果用户已明确授权所列缺项和作用范围，直接沿用该许可。用户拒绝或暂时跳过时，继续能完成的部分。

使用当前主 Skill 自带的 `assets/companions.zip`。全新安装默认使用主 Skill 所在的个人或项目 Skill 目录，修复则使用现有配套 Skill 的父目录。如果主 Skill 来自只读插件或临时位置，与用户确定目标作用域。在主 Skill 目录运行 `python3 scripts/install_companions.py --dest "<目标 Skill 目录>" configure-subagents` 预览。Windows 可用 `py -3`。得到许可后，只对获准的名称追加 `--apply`，可一次传入两个名称。脚本只补缺少的文件，遇到符号链接或文件类型冲突会给出路径。如果没有 Python，可以在临时目录解压内附 ZIP，再将获准且目标尚不存在的文件复制到对应路径。[安装脚本](scripts/install_companions.py)

安装后回读目标的 `SKILL.md`，按实际路径继续本次配置。若菜单尚未发现新入口，提醒用户刷新或新开聊天。若拿到的主 Skill 缺少内附 ZIP，从本项目正式分发包取用对应的完整文件夹。来源未知时请用户提供原包。

## 2. 推荐任务分级并应用用户的选择

需要分级建议时，参考 `configure-subagents` 中的 `references/model-profiles.md` 和 `references/routing.md`。仅咨询且尚未安装时，可直接从内附 ZIP 读取。用短表介绍三个核心角色的任务、模型、思考强度和理由。简单工作和常规 Computer Use 从 Luna Max 开始，实际操作先核对工具。常规工程从 Sol 开始，已知难题可直接由主模型或专家处理。Terra 只在用户需要独立视觉专员时添加。

用一个例子说明所有任务都能中途调整分工。比如 Luna 点击保存后看不到结果，应回报当前页面、已做操作和疑点，主 Agent 先核实保存状态，再指导或交接剩余工作，避免重复提交。用户指定的模型、授权范围和外部接收方始终有效。

结合可用模型和额度偏好推荐。Plus 可从均衡开始，额度紧时选省额度，Pro 可选能力优先。主模型和 Persistent 模式单独建议，保留用户当前设置，除非用户指定变更。只问建议时直接给出建议。应用整套分工时按配套 Skill 的说明同步角色和主 Agent 的动态分派规则。旧版配套 Skill 若缺少新预设或脚本选项，先说明版本差异并按用户许可合并更新，补缺脚本不会替换旧文件。

内部角色先就位。在本次初始化将要启用的 Relay，记下所选预设的 Codex 模型和思考强度，在安装该 Relay 时一并传入。只配置内部助手的请求到这里完成。

## 3. 准备外部 CLI 并选择路线

先说明外部助手需要一个本机可用的 CLI，以及它能使用的模型连接。自带 API 的用户在本机设置中输入 Key，已有可用连接则沿用。外部请求按所选供应商或内置入口计费。根据用户情况介绍以下选择。

- **Claude Code + 自己的 DeepSeek API**，适合已有 DeepSeek Key 或习惯 Claude Code 的用户。[DeepSeek 接入说明](https://api-docs.deepseek.com/guides/anthropic_api/)
- **OpenCode + 内置免费 DeepSeek**，适合先体验委派的用户，省去准备个人 DeepSeek Key 的步骤。免费模型和价格在配置时核实。用户明确让 agent 选择默认路线时，可以推荐此项。[OpenCode 免费模型](https://opencode.ai/docs/console/models/#free-models)
- **已有或自选的 CLI/API**，先识别用户选定的工具、有效模型和支持的能力。AGY 通过 Google Gemini API 使用 `gemini-4-hydrogen`。

在原生 Windows 上，检查 Windows Python 3.11+、`codex.exe` 和用户选定的 `opencode.exe`、`claude.exe` 或 `agy.exe`。新 Relay 默认沿用宿主沙箱，用户可为单个 Relay 选择已验证的 `--windows-sandbox elevated`。说明首次设置可能需要管理员批准。Claude 项目建议放在 `C:\work\project` 等普通开发目录，避开 `%LOCALAPPDATA%\Temp`。AGY 需要启动 Relay 的进程继承 `GEMINI_API_KEY`，钥匙串选项仅适用于 macOS。

在当前聊天中读取已找到的 `manage-external-subagents/SKILL.md`，仅应用选定的连接和对应的 Relay 字段。若用户只要求外部接入，直接完成这一段。保持角色、hooks 和私有状态使用同一安装。用户能从预览中看到会修改的文件和使用的外部接收方。

## 验收与交付

区分“已写配置”“Codex 已加载”“已实际委派”。新角色与 hooks 加载后，在用户授权的接收方和费用范围内，从新的 Codex 聊天派发一条无敏感内容的合成任务。已有授权足够时直接使用，缺少决定时说明请求内容及接收方。对照 worker 记录和聊天中的结果。停止、恢复或权限交互按各自实际观察到的结果报告。Windows 桌面 Stop 的手动验收步骤见配套 Skill `manage-external-subagents` 的 `references/desktop-stop.zh-CN.md`。交付所选分工、外部连接和一句下次可以直接使用的委派示例。
