# Codex 子代理 Skills

[English](README.md) · **简体中文**

查一个配置、操作浏览器、排查难复现的 bug，可以交给不同的 Codex 子代理。给每个角色定好模型和推理强度，之后就能让 Codex 按任务分派。在原生 Windows 或 macOS 上，还可以把任务交给 OpenCode，在 Codex 里看进度和结果。macOS 也支持 Claude Code 和 Antigravity。

## 实际怎么协作

假设一个表单在桌面端提交正常，在移动端提交失败。Codex 主聊天负责协调，保留任务目标和验收条件，把能独立完成的检查分给合适的角色，再根据收集到的证据确定修复范围。

```mermaid
flowchart TD
    A["Codex 主聊天<br/>明确移动端表单故障"]
    A --> B["Luna<br/>找出失败的测试和相关日志"]
    A --> C["Terra 与 Computer Use<br/>在浏览器中复现"]
    B --> D["Codex 主聊天<br/>对照检查结果"]
    C --> D
    D --> E["Sol<br/>实现修复并跑测试"]
    E --> F["Codex 主聊天<br/>验收修复并汇报结果"]
```

最终报告会汇总复现步骤、代码改动和运行过的测试。如果问题横跨多个模块，主聊天可以再请专家角色排查。也可以把范围明确的检查交给已安装的 Relay，通过你授权的供应商执行，结果回到主聊天统一核对。

日常检查使用轻量模型或较低的推理档，有机会节省 Codex 额度。比如 Luna 可以只回传失败的断言、文件名和行号，后续主聊天只需带上相关证据。能独立开展的检查可以并行，缩短等待时间。每次交接仍需要额外的上下文和协调工作，实际 token 用量、费用和耗时取决于如何分工。[Codex 子代理指南](https://developers.openai.com/codex/subagents)

## 快速开始

你同意后，主 Skill 可以从随附的离线包安装或补齐缺少的配套 Skill。角色预设和 Relay 管理脚本使用 Python 3.11 或更高版本。

修复会向已存在的配套 Skill 文件夹补入缺少的文件，并保留已经存在的文件，不会更新后者。升级时，请下载最新版安装包，把每个已安装 Skill 文件夹与新版逐一对照，再合并需要的改动。已有 Astra 角色的用户，可以让 `$configure-subagents` 把该角色切换到 `gpt-6.3-astra`，保留原有思考强度。更新外部接入 Skill 后，让它预览 OpenCode Relay 更新。安装器会沿用已选的连接、模型、推理强度和沙箱模式。若受管角色已被本地修改，安装器会报告冲突。应用运行时更新前，请先对照并保留自己改过的 worker 文件。

### 在 Codex 中安装到个人环境

如果可以调用 `$skill-installer`，把这句话发给 Codex。它会将 `setup-subagents` 安装到你的个人 Codex Skill 目录。

```text
$skill-installer 请从 https://github.com/Francis-Lee-210/codex-subagent-skills/tree/main/skills/setup-subagents 安装 setup-subagents
```

等安装器确认成功后，在项目中打开新的 Codex 聊天，试试这条指令。

```text
$setup-subagents 帮当前项目按省额度方案配置。浏览器操作交给有 Computer Use 权限的角色。先给我看角色分工，再改配置。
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
| [`$configure-subagents`](skills/configure-subagents/SKILL.md) | 调整角色、模型、推理强度和任务分派。可从省额度或能力优先预设起步，再单独调整某个角色。 |
| [`$manage-external-subagents`](skills/manage-external-subagents/SKILL.md) | 在原生 Windows 或 macOS 上接入 OpenCode，管理其他受支持的 macOS CLI，诊断或更新本机 Relay。 |

可用的模型和推理档位取决于你的 Codex 账号和工作区。要实际操作浏览器或桌面，角色还需要有 Computer Use 权限。[角色预设](skills/configure-subagents/references/model-profiles.md)

### 原生 Windows 接入 OpenCode

Windows Relay 已在 Windows 11 ARM64 和 Windows Server 2025 x64 上通过 Codex `elevated` 沙箱验收。Windows 11 可以让日常 Codex 任务继续使用 MXC，只为这个 Relay 选择 `elevated`。云测中的 OpenCode 2.4.2 在 MXC 下无法进入项目目录，Relay 会报告问题并清理进程。[Windows 与 macOS 验收记录](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48509626864)

先安装 Windows 原生 Codex CLI、Python 3.11+ 和 OpenCode V2。在 OpenCode 里接好受支持的 API，或选择它当前提供的免费模型。然后让 Codex 检查程序和连接，并先展示 Relay 的变更预览：

```text
$setup-subagents 我在用原生 Windows。检查 Codex、Python 和 OpenCode 是否已安装，以及 OpenCode 能否使用我选的 API。缺少什么就引导我准备好。然后预览只给这个 OpenCode Relay 使用 elevated 沙箱的配置，先把变更展示给我，再应用。
```

Codex 安装五个 hooks 后，请先在 Codex 的 hooks 界面逐项审核并信任，再打开新聊天。接入指南也介绍了 `--connection free` 选项。[Windows 接入步骤](skills/manage-external-subagents/references/supported-clis.md)

## 可以直接这样问

```text
$configure-subagents 保留现有角色。帮我看看怎么降低日常检查的推理强度，同时让故障排查角色继续用高档。
$manage-external-subagents 接入我已经配置好的 OpenCode，用一个小的只读任务确认实际使用的供应商和模型。
```

## 支持的平台和外部供应商

| 功能 | 平台 |
| --- | --- |
| 配置 Codex 原生角色 | macOS 和 Windows 原生环境。 |
| 运行 OpenCode Relay | 原生 Windows 或 macOS，需要本机 Codex CLI、Python 3.11+ 和 OpenCode V2。 |
| 运行 Claude Code 或 Antigravity Relay | macOS，需要本机 Codex CLI、Python 3.11+ 和选定的 CLI。 |

Relay 会调用你选定的外部 CLI 和供应商。可用方式包括 Claude Code 接 DeepSeek 等兼容 API、OpenCode 沿用受支持的 API 配置或选用当前可用的内置免费 DeepSeek 模型，以及 Antigravity 接 Gemini API。在本机配置凭据，外部 API 的用量按选定供应商的规则计算。[外部 CLI 接入指南](skills/manage-external-subagents/references/supported-clis.md)

## 许可证

[MIT 许可证](LICENSE)
