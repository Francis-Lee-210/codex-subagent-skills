# Codex 子代理 Skills

[English](README.md) · **简体中文**

查一个配置、操作浏览器、排查难复现的 bug，可以交给不同的 Codex 子代理。给每个角色定好模型和推理强度，之后就能让 Codex 按任务分派。在 macOS 上，还能把任务交给 Claude Code、OpenCode 或 Antigravity，在 Codex 里看进度和结果。

```text
$setup-subagents 帮当前项目按省额度方案配置。浏览器操作交给有 Computer Use 权限的角色。先给我看角色分工，再改配置。
```

## 快速开始

可以把这句话直接发给 Codex：

```text
$skill-installer 请从 https://github.com/Francis-Lee-210/codex-subagent-skills/tree/main/skills/setup-subagents 安装 setup-subagents
```

安装后新开一个聊天，试试上面的 `$setup-subagents` 指令。也可以手动安装。

1. 下载并解压[最新版 Skill 包](https://github.com/Francis-Lee-210/codex-subagent-skills/releases/latest/download/codex-subagent-skills.zip)，也可以在 GitHub 点击 **Code → Download ZIP**。
2. 把完整的 `skills/setup-subagents/` 文件夹复制到项目的 `.agents/skills/`。如果想在所有项目里用，放到 `~/.agents/skills/`，Windows 原生环境则放到 `%USERPROFILE%\.agents\skills\`。
3. 在该项目里打开 Codex 并输入 `$setup-subagents`。可以先听建议，也可以直接配置原生角色，或在 macOS 上接入外部 CLI。缺少配套 Skill 时，主 Skill 会在你同意后从随附的离线包安装。

想立即使用全部入口，也可以一次复制 `skills/` 下的三个文件夹。如果 Skill 菜单尚未更新，开一个新的 Codex 聊天。[Windows PowerShell 安装示例](docs/installation.zh-CN.md)

## 三个 Skill 各管什么

| Skill | 能做什么 |
| --- | --- |
| [`$setup-subagents`](skills/setup-subagents/SKILL.md) | 根据任务、可用模型、工具权限和额度偏好推荐分工。可选择只配置当前项目，或写入个人配置。 |
| [`$configure-subagents`](skills/configure-subagents/SKILL.md) | 调整角色、模型、推理强度和任务分派。可从省额度或能力优先预设起步，再单独调整某个角色。 |
| [`$manage-external-subagents`](skills/manage-external-subagents/SKILL.md) | 在 macOS 上接入外部 CLI，核查将使用的供应商和模型，或更新现有 Relay。 |

可用的模型和推理档位取决于你的 Codex 账号和工作区。要实际操作浏览器或桌面，角色还需要有 Computer Use 权限。[角色预设](skills/configure-subagents/references/model-profiles.md)

## 可以直接这样问

```text
$configure-subagents 保留现有角色。帮我看看怎么降低日常检查的推理强度，同时让故障排查角色继续用高档。
$manage-external-subagents 接入我已经配置好的 OpenCode，用一个小的只读任务确认实际使用的供应商和模型。
```

## 支持的平台和外部供应商

| 功能 | 平台 |
| --- | --- |
| 配置 Codex 原生角色 | macOS 和 Windows 原生环境。已提供 Windows 配置路径，仍待 Windows 实机验证。 |
| 运行随包提供的外部 Relay | macOS，需要本机 Codex CLI、Python 3.11 或更高版本，以及选定的外部 CLI。 |

Relay 会调用你选定的外部 CLI 和供应商。可用方式包括 Claude Code 接 DeepSeek 等兼容 API、OpenCode 沿用受支持的 API 配置或选用当前可用的内置免费 DeepSeek 模型，以及 Antigravity 接 Gemini API。在本机配置凭据，外部 API 的用量按选定供应商的规则计算。[外部 CLI 接入指南](skills/manage-external-subagents/references/supported-clis.md)
