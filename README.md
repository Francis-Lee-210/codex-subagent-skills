# Codex Subagent Skills

**English** · [简体中文](README.zh-CN.md)

Start routine checks and browser work with Luna Max, assign engineering work to Sol, and bring in a specialist when the evidence calls for one. Codex can hand off unfinished work along with what it has learned. On native Windows and macOS, delegate to OpenCode, Claude Code or Antigravity and follow progress in Codex.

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

### What does delegation cost?

For three small tasks, doing the work in the main chat was faster and used fewer main-model tokens. Direct execution passed 9 of 9 attempts. Delegation through Luna to free DeepSeek passed 8 of 9. The median time per attempt was 10.9 seconds directly and 130.3 seconds with delegation. Actual plan credits were unavailable. See the [18 attempts, token counts and offline reproduction steps](docs/benchmark/README.md).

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
| [`$manage-external-subagents`](skills/manage-external-subagents/SKILL.md) | Connect OpenCode, Claude Code or Antigravity on native Windows or macOS. Diagnose and update an existing installation. |

All three presets create Luna, Sol, and specialist roles. Luna Max covers routine tasks, including browser and desktop work when the tools are available. A Terra role is optional for work that regularly needs visual judgment. Start with balanced on Plus, economy when quota is tight, or capability on Pro when you want more reasoning on engineering and specialist work. Check which models and reasoning levels your account actually offers. Each preset suggests a main model, which you can choose separately. Consider Persistent mode for a long task with clear acceptance criteria if your client supports it. [Role presets](skills/configure-subagents/references/model-profiles.en.md)

### Set up a Relay on native Windows

Start with Python 3.11+, the native Codex CLI and the CLI you want to connect. Use the native `.exe` files. The [setup guide](skills/manage-external-subagents/references/supported-clis.en.md) covers the three connections and their credentials. Keep credentials on your machine.

All three CLIs passed the [Windows 11 ARM64 and Windows Server 2025 x64 tests](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48933750714) in the `elevated` sandbox. You can select this sandbox per Relay. On Windows 11, OpenCode 2.4.2 could not enter the test project under MXC. For Claude Code, use an accessible development folder such as `C:\work\project`. Windows AGY uses `GEMINI_API_KEY` from the launching process.

Claude Code and AGY used local test APIs. OpenCode also ran real inference. A local Qwen model generated the PowerShell launch command with a scripted parent. [The Stop observer passed](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48934450644) with a programmatic interrupt. The [Windows desktop Stop button](skills/manage-external-subagents/references/desktop-stop.en.md) still needs a manual test.

For example, configure a supported API in OpenCode V2 or select its available free model. Ask Codex to check the connection and show the proposed changes before applying them.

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
| Run Claude Code or Antigravity Relay | Native Windows or macOS with local Codex CLI, Python 3.11+, and the selected CLI. |

The relay uses the external CLI and the provider you select. Supported paths include Claude Code with a compatible API such as DeepSeek, OpenCode with a supported API configuration or an available built-in free DeepSeek model, and Antigravity with the Gemini API. Configure the provider credentials locally. External API usage follows the selected provider's terms. [External CLI setup](skills/manage-external-subagents/references/supported-clis.en.md)

The Windows tests covered native processes, recovery and cancellation. Claude Code and AGY used local test APIs. OpenCode also passed a separate anonymous inference check.

On macOS, manually clicking **Stop** in the main Codex chat interrupted both the main turn and the AGY Relay. The test used the installed AGY CLI with a local mock API. The observer confirmed that all three tracked processes had exited and cleanup was complete 1.443 seconds after the Interrupt hook fired.

## License

[MIT License](LICENSE)
