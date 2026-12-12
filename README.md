# Codex Subagent Skills

**English** · [简体中文](README.zh-CN.md)

Start routine checks and browser work with Luna Max, assign ordinary engineering to Sol, and bring in a specialist when the evidence calls for one. Codex can hand off the unfinished work without starting over. Delegate to OpenCode on native Windows or macOS and follow its progress in Codex. macOS also supports Claude Code and Antigravity.

## What it looks like

Say a form submits correctly on desktop and fails on mobile. The main Codex chat keeps the goal and acceptance criteria, sends out checks that can run independently, and adjusts the assignment as it learns more.

```mermaid
flowchart TD
    A["Main Codex chat<br/>Scope the mobile form bug"]
    A --> B["Luna Max<br/>Find the failing test and relevant logs"]
    A --> C["Luna Max with Computer Use access<br/>Try to reproduce in the browser"]
    B --> D["Main Codex chat<br/>Combine findings and any blockers"]
    C --> D
    D --> E["Sol<br/>Implement and test the fix"]
    E -->|Root cause still unclear| F["Main chat or specialist<br/>Investigate with the evidence collected"]
    E -->|Fix verified| G["Main Codex chat<br/>Report the result"]
    F --> G
```

The first assignment is a starting point. If a worker gets stuck, finds wider impact, or cannot verify its result, it reports its progress, evidence, and current state. The main chat can give more direction or hand over the remaining work. For a browser task, share the current page and what has already been submitted so the next worker avoids repeating an action. If the main model is Astra, it can handle difficult sequential work directly and call a specialist for independent review or work that can run in parallel.

Follow the user's explicit model or role choice and check tool access before assigning work. Use an external Relay for a self-contained task with a verifiable result once the CLI is configured and its use is authorized. If the Relay fails, the main chat reviews its progress and decides how to continue within the existing permissions.

Running routine checks on a lighter model or at lower reasoning effort can reduce quota consumption. Luna can return the failing assertion and its file and line, so later rounds in the main chat carry only the relevant evidence. Parallel checks can shorten elapsed time. Each handoff adds context and coordination work, so total token use, cost, and time depend on how the task is split. [Codex subagent guidance](https://developers.openai.com/codex/subagents)

## Quick start

The setup skill offers to install or complete any companion skills from its bundled archive after you approve. Role presets and Relay management scripts use Python 3.11 or later.

Repair adds missing files and preserves existing files. To upgrade, download the latest package, compare each installed Skill folder with its new counterpart, and merge the changes you want. Then use `$configure-subagents` to review your preset and apply the new routing rules. Keep any custom roles you still use. After updating the external-management Skill, use its preview to review an OpenCode Relay update. It retains the selected connection, model, reasoning effort, and sandbox mode. If the managed role was locally edited, the manager reports the conflict. Compare and preserve any local worker edits before applying the runtime update.

### Personal installation from Codex

If `$skill-installer` is available, paste the following into Codex. This installs `setup-subagents` in your personal Codex skills directory.

```text
$skill-installer Install setup-subagents from https://github.com/Francis-Lee-210/codex-subagent-skills/tree/main/skills/setup-subagents
```

Once the installer confirms success, open a new Codex chat in your project and try this prompt.

```text
$setup-subagents Show me the balanced preset for this project. Start routine browser work with Luna Max when it has Computer Use access. Show me the proposed changes before applying them.
```

### Manual installation

1. Download and extract [`codex-subagent-skills.zip`](https://github.com/Francis-Lee-210/codex-subagent-skills/releases/latest/download/codex-subagent-skills.zip).
2. Copy the entire `skills/setup-subagents/` folder into your project's `.agents/skills/` directory for project-only access. For personal access across projects, use `~/.agents/skills/` or `%USERPROFILE%\.agents\skills\` on native Windows.
3. Open Codex in your project and try the `$setup-subagents` prompt above.

Copy all three folders under `skills/` if you want every entry point available immediately. Restart Codex if the skills menu has yet to refresh. [Codex skill locations](https://developers.openai.com/codex/skills)

## Three skills

| Skill | What it does |
| --- | --- |
| [`$setup-subagents`](skills/setup-subagents/SKILL.md) | Recommends a split by task, available models, tool access, and how you want to use your quota. Configure at project or personal scope. |
| [`$configure-subagents`](skills/configure-subagents/SKILL.md) | Change roles, models, reasoning levels, or routing rules. Start with economy, balanced, or capability and adjust individual roles. |
| [`$manage-external-subagents`](skills/manage-external-subagents/SKILL.md) | Connect OpenCode on native Windows or macOS, manage other supported macOS CLIs, and diagnose or update an installation. |

All three presets create Luna, Sol, and specialist roles. Luna Max covers routine tasks, including browser and desktop work when the tools are available. A Terra role is optional for work that regularly needs visual judgment. Start with balanced on Plus, economy when quota is tight, or capability on Pro when you want more reasoning on engineering and specialist work. Check which models and reasoning levels your account actually offers. Each preset suggests a main model, which you can choose separately. Consider Persistent mode for a long task with clear acceptance criteria if your client supports it. [Role presets](skills/configure-subagents/references/model-profiles.en.md)

### Native Windows OpenCode setup

The Windows Relay was tested on Windows 11 ARM64 and Windows Server 2025 x64 with Codex's `elevated` sandbox. Windows 11 can keep MXC for regular Codex tasks and select `elevated` for this Relay alone. OpenCode 2.4.2 could not enter the project under MXC in our cloud test. The Relay reports the problem and cleans up. [Windows and macOS acceptance run](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48509626864)

Install the native Codex CLI, Python 3.11+, and OpenCode V2. Configure a supported API in OpenCode, or select its available built-in free model. Then ask Codex to inspect the CLI and connection and show the Relay changes before applying them:

```text
$setup-subagents I use native Windows. Check Codex, Python and OpenCode and whether OpenCode can use my selected API. If anything is missing, guide me through it. Then preview the OpenCode Relay with the elevated sandbox for this Relay only. Show me the changes before applying them.
```

When Codex installs the five hooks, review and trust them in the Codex hooks interface, then open a new chat. The installation guide also documents the `--connection free` option. [Windows Relay setup](skills/manage-external-subagents/references/supported-clis.en.md)

## Example prompts

```text
$configure-subagents Keep my existing roles. Add a rule for Luna to hand over its findings when a routine check turns into a harder investigation. Show me the change first.
$manage-external-subagents Connect my existing OpenCode configuration and verify the provider and model with a small read-only test.
```

## Platforms and external providers

| Workflow | Platform |
| --- | --- |
| Configure native Codex roles | macOS and native Windows. |
| Run OpenCode Relay | Native Windows or macOS with local Codex CLI, Python 3.11+, and OpenCode V2. |
| Run Claude Code or Antigravity Relay | macOS with local Codex CLI, Python 3.11+, and the selected CLI. |

The relay uses the external CLI and the provider you select. Supported paths include Claude Code with a compatible API such as DeepSeek, OpenCode with a supported API configuration or an available built-in free DeepSeek model, and Antigravity with the Gemini API. Configure the provider credentials locally. External API usage follows the selected provider's terms. [External CLI setup](skills/manage-external-subagents/references/supported-clis.en.md)

## License

[MIT License](LICENSE)
