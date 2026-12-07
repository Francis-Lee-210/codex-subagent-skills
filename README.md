# Codex Subagent Skills

**English** · [简体中文](README.zh-CN.md)

Give quick checks, browser work, and difficult debugging their own Codex subagents. Choose a model and reasoning level for each role, then let Codex route work by task. On macOS, you can also delegate to Claude Code, OpenCode, or Antigravity and follow the work from Codex.

```text
$setup-subagents Set up this project with the economy preset. Use a Computer Use role for browser work. Show me the proposed roles before changing anything.
```

## Quick start

Paste this into Codex to install the setup skill:

```text
$skill-installer Install setup-subagents from https://github.com/Francis-Lee-210/codex-subagent-skills/tree/main/skills/setup-subagents
```

Open a new chat and try the `$setup-subagents` prompt above. To install by hand:

1. Download and extract the [latest skill bundle](https://github.com/Francis-Lee-210/codex-subagent-skills/releases/latest/download/codex-subagent-skills.zip), or select **Code → Download ZIP**.
2. Copy the entire `skills/setup-subagents/` folder into your project's `.agents/skills/` directory. For a personal installation, put it in `~/.agents/skills/` or, on native Windows, `%USERPROFILE%\.agents\skills\`.
3. Open Codex in that project and type `$setup-subagents`. Ask for recommendations, configure native roles, or add an external CLI on macOS. The setup skill offers to install missing companion skills from its bundled archive after you approve.

Copy all three folders under `skills/` if you want every entry point available immediately. Start a new Codex chat if the skills menu needs to refresh.

## Three skills

| Skill | What it does |
| --- | --- |
| [`$setup-subagents`](skills/setup-subagents/SKILL.md) | Recommends a split by task, available models, tool access, and how you want to use your quota. Configure at project or personal scope. |
| [`$configure-subagents`](skills/configure-subagents/SKILL.md) | Change roles, models, reasoning levels, or routing rules. Start with the economy or capability preset and adjust individual roles. |
| [`$manage-external-subagents`](skills/manage-external-subagents/SKILL.md) | On macOS, connect an external CLI, inspect which provider and model it will use, or update an existing relay. |

Model availability and reasoning levels depend on your Codex account and workspace. Browser and desktop actions also require a role with Computer Use access. [Role presets](skills/configure-subagents/references/model-profiles.md)

## Example prompts

```text
$configure-subagents Keep my existing roles. Show me how to lower the reasoning level for routine checks while keeping the debugging role on a higher level.
$manage-external-subagents Connect my existing OpenCode configuration and verify the provider and model with a small read-only test.
```

## Platforms and external providers

| Workflow | Platform |
| --- | --- |
| Configure native Codex roles | macOS and native Windows. The Windows setup path is documented, with testing on a Windows machine still pending. |
| Run the bundled external relays | macOS. Requires local Codex CLI, Python 3.11+, and the selected external CLI. |

The relay uses the external CLI and the provider you select. Supported paths include Claude Code with a compatible API such as DeepSeek, OpenCode with a supported API configuration or an available built-in free DeepSeek model, and Antigravity with the Gemini API. Configure the provider credentials locally. External API usage follows the selected provider's terms. [External CLI setup](skills/manage-external-subagents/references/supported-clis.md)
