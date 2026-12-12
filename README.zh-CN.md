# Codex 子代理 Skills

[English](README.md) · **简体中文**

日常检查和浏览器操作先交给 Luna Max，常规工程用 Sol，碰到难题再请专家。Codex 可以带着已经收集的证据交接剩余工作，避免从头来过。原生 Windows 和 macOS 都能把任务交给 OpenCode、Claude Code 或 Antigravity，在 Codex 里看进度和结果。

## 实际怎么协作

假设一个表单在桌面端提交正常，在移动端提交失败。Codex 主聊天负责协调，保留任务目标和验收条件，把独立的检查分出去，再根据遇到的实际问题调整分工。

```mermaid
flowchart TD
    A["Codex 主聊天<br/>明确移动端表单故障"]
    A --> B["Luna Max<br/>找出失败的测试和相关日志"]
    A --> C["有 Computer Use 工具的 Luna Max<br/>在浏览器中尝试复现"]
    B --> D["Codex 主聊天<br/>汇总证据和遇到的阻碍"]
    C --> D
    D --> E["Sol<br/>实现修复并跑测试"]
    E -->|根因仍不明确| F["主聊天或专家<br/>接着现有证据排查"]
    E -->|修复已验证| G["Codex 主聊天<br/>验收并汇报结果"]
    F --> G
```

首次派发只决定从哪里开始。子代理遇到卡点、发现影响范围变大，或无法确认结果时，先回报进度、证据和当前状态。主聊天可以提供指导，也可以交接剩下的工作。比如浏览器任务要交代当前页面和已经提交的内容，避免重复操作。主模型已经是 Astra 时，可以直接解决需要连续推理的难题，再按需请专家独立复核或并行排查。

派发时遵循用户明确指定的模型或角色，并核对工具权限。外部 CLI 已完成配置且获授权时，可通过 Relay 承担能单独验收的任务。如果外部执行失败，主聊天先核对已完成的步骤，再在现有权限内决定如何继续。

### 委派能省多少用量？

这三道小任务直接做更快，也更省主模型 token。直接做通过 9/9，经 Luna 委派给免费 DeepSeek 通过 8/9。两组每次尝试的耗时中位数分别为 10.9 秒和 130.3 秒。没有取到实际套餐扣减数据。[查看 18 次实测、分模型计数和离线复算方法](docs/benchmark/README.zh-CN.md)

## 快速开始

你同意后，主 Skill 可以从随附的离线包安装或补齐缺少的配套 Skill。角色预设和 Relay 管理脚本使用 Python 3.11 或更高版本。

修复只补入缺少的文件。升级时，请下载最新版安装包，把每个已安装 Skill 文件夹与新版逐一对照，再合并需要的改动。然后用 `$configure-subagents` 核对预设、更新派发规则，保留仍在使用的自定义角色。更新外部接入 Skill 后，让它预览 OpenCode Relay 更新。安装器会沿用已选的连接、模型、推理强度和沙箱模式。若受管角色已被本地修改，安装器会报告冲突。应用运行时更新前，请先对照并保留自己改过的 worker 文件。

### 在 Codex 中安装到个人环境

如果可以调用 `$skill-installer`，把这句话发给 Codex。它会将 `setup-subagents` 安装到你的个人 Codex Skill 目录。

```text
$skill-installer 请从 https://github.com/Francis-Lee-210/codex-subagent-skills/tree/main/skills/setup-subagents 安装 setup-subagents
```

等安装器确认成功后，在项目中打开新的 Codex 聊天，试试这条指令。

```text
$setup-subagents 给当前项目推荐均衡预设。Luna Max 有 Computer Use 工具时，让它先处理常规浏览器操作。先给我看分工和要改的配置。
```

### 手动安装

1. 下载并解压 [`codex-subagent-skills.zip`](https://github.com/Francis-Lee-210/codex-subagent-skills/releases/latest/download/codex-subagent-skills.zip)。
2. 只想在当前项目用，就把完整的 `skills/setup-subagents/` 文件夹复制到项目的 `.agents/skills/`。想在所有项目里用，就放到 `~/.agents/skills/`，Windows 原生环境则放到 `%USERPROFILE%\.agents\skills\`。
3. 在项目中打开 Codex，试试上面的 `$setup-subagents` 指令。

想立即使用全部入口，也可以一次复制 `skills/` 下的三个文件夹。如果 Skill 菜单尚未更新，重启 Codex。[Windows PowerShell 安装示例](docs/installation.zh-CN.md)

## 三个 Skill 各管什么

| Skill | 能做什么 |
| --- | --- |
| [`$setup-subagents`](skills/setup-subagents/SKILL.md) | 根据任务、可用模型、工具权限和额度偏好推荐分工。可选择只配置当前项目，或写入个人配置。 |
| [`$configure-subagents`](skills/configure-subagents/SKILL.md) | 调整角色、模型、推理强度和任务分派。可从省额度、均衡或能力优先预设起步，再单独调整某个角色。 |
| [`$manage-external-subagents`](skills/manage-external-subagents/SKILL.md) | 在原生 Windows 或 macOS 上接入 OpenCode、Claude Code 或 Antigravity，诊断或更新本机 Relay。 |

三套预设都默认配置 Luna、Sol 和专家三个角色。Luna Max 负责日常任务，在有 Computer Use 工具时也先做常规浏览器和桌面操作。经常需要精细视觉判断，可以按需加一个 Terra 角色。Plus 可以从均衡预设起步，额度紧时选省额度，Pro 可以选能力优先。选之前核对账号实际可用的模型和推理档。主模型由用户单独选择。对于有明确验收条件的长任务，客户端支持时可按需使用 Persistent。[角色预设](skills/configure-subagents/references/model-profiles.md)

### 原生 Windows 接入外部 CLI

先准备 Python 3.11+、原生 Codex CLI 和选定的外部 CLI。使用原生 `.exe` 文件。[接入指南](skills/manage-external-subagents/references/supported-clis.md)列出三种连接及其凭据要求。密钥保留在本机。

三种 CLI 均在 [Windows 11 ARM64 和 Windows Server 2025 x64](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48933750714) 的 `elevated` 沙箱通过验收，可为各 Relay 单独选择沙箱。Windows 11 云测中 OpenCode 2.4.2 在 MXC 下无法进入项目。Claude Code 建议使用可访问的普通开发目录，如 `C:\work\project`。Windows 上的 AGY 从启动进程继承 `GEMINI_API_KEY`。

Claude Code 和 AGY 使用本机模拟接口。OpenCode 还完成了真实推理，并在脚本驱动的父回合中由本地 Qwen 生成 PowerShell 启动命令。[停止观察器](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48934450644)通过了程序中断测试。[Windows 桌面 Stop 按钮](skills/manage-external-subagents/references/desktop-stop.zh-CN.md)仍待手动验证。

以 OpenCode V2 为例，你可以沿用受支持的 API，或选择当前可用的免费模型。让 Codex 检查程序和连接，先展示变更预览。

```text
$setup-subagents 我在用原生 Windows。检查 Codex、Python 和 OpenCode 是否已安装，以及 OpenCode 能否使用我选的 API。缺少什么就引导我准备好。然后预览只给这个 OpenCode Relay 使用 elevated 沙箱的配置，先把变更展示给我，再应用。
```

Codex 安装五个 hooks 后，请先在 Codex 的 hooks 界面逐项审核并信任，再打开新聊天。接入指南也介绍了 `--connection free` 选项。[Windows 接入步骤](skills/manage-external-subagents/references/supported-clis.md)

## 可以直接这样问

```text
$configure-subagents 保留现有角色。加一条规则，日常检查变成难题时，让 Luna 带着已经找到的证据交接给主聊天。先给我看改动。
$manage-external-subagents 接入我已经配置好的 OpenCode，用一个小的只读任务确认实际使用的供应商和模型。
```

## 支持的平台和外部供应商

| 功能 | 平台 |
| --- | --- |
| 配置 Codex 原生角色 | macOS 和 Windows 原生环境。 |
| 运行 OpenCode Relay | 原生 Windows 或 macOS，需要本机 Codex CLI、Python 3.11+ 和 OpenCode V2。 |
| 运行 Claude Code 或 Antigravity Relay | 原生 Windows 或 macOS，需要本机 Codex CLI、Python 3.11+ 和选定的 CLI。 |

Relay 会调用你选定的外部 CLI 和供应商。可用方式包括 Claude Code 接 DeepSeek 等兼容 API、OpenCode 沿用受支持的 API 配置或选用当前可用的内置免费 DeepSeek 模型，以及 Antigravity 接 Gemini API。在本机配置凭据，外部 API 的用量按选定供应商的规则计算。[外部 CLI 接入指南](skills/manage-external-subagents/references/supported-clis.md)

Windows 测试覆盖原生进程、恢复和取消清理。Claude Code 和 AGY 使用本机模拟接口，OpenCode 另通过了匿名推理验证。

在 macOS 的 Codex 主聊天中手动点击**停止**后，主回合和 AGY Relay 均已中断。测试使用本机安装的 AGY CLI 和本地模拟接口。Interrupt hook 触发后 1.443 秒，观察器确认三个受跟踪的进程均已退出，清理完成。

## 许可证

[MIT 许可证](LICENSE)
