# Models and role presets

**English** · [简体中文](model-profiles.md)

## Match the model to the task

| Model | Suitable work | Reasoning effort |
| --- | --- | --- |
| GPT-6 Luna | Frequent, narrow tasks with easily checked results, such as extracting fields, making a focused edit, or relaying instructions | Start at `medium` for routine work. Raise the effort when a bounded task requires more judgment. |
| GPT-6.1 Terra | Visual judgment and Computer Use, such as finding interface elements, operating a desktop or browser, and checking screenshots | Start at `medium`. Try `high` when the task spans several pages or involves ambiguous visual states. |
| GPT-6.2 Sol | General engineering and multi-step work, such as implementing a feature, fixing a problem across files, verifying tests, or planning a complex interface workflow | Start at `medium`. Try `high` or `xhigh` for more dependencies or unclear difficulty. |
| GPT-6.2 Astra | Hard-to-locate faults, cross-module architecture, long chains of reasoning, and decisions with a high cost of error | Match the effort to the difficulty. The capability preset assigns `max` to the specialist role. |

Sol or Astra can plan complex Computer Use tasks. Interface actions require a role with access to the relevant tool, and the main chat can perform those actions when it has access. Screenshot understanding and interface control have separate requirements. [OpenAI model selection guide](https://developers.openai.com/api/docs/guides/model-selection)

## Two starting presets

| Role | Economy `economy` · suggested for Plus | Capability `capability` · suggested for Pro |
| --- | --- | --- |
| Simple work with easily checked results | GPT-6 Luna · `medium` | GPT-6.2 Sol · `max` |
| Computer Use and screenshot understanding | GPT-6.1 Terra · `medium` | GPT-6.1 Terra · `high`. For complex work, GPT-6.2 Sol · `high` is an option if the role has tool access. |
| General engineering | GPT-6.2 Sol · `medium` | GPT-6.2 Sol · `xhigh` |
| Difficult work and high-cost decisions | GPT-6.2 Sol · `high`. Astra is an option for a specific task. | GPT-6.2 Astra · `max` |
| Codex-side Relay for a connected external CLI | GPT-6 Luna · `medium` | GPT-6.2 Sol · `medium` |

Role names stay stable when you change presets. For example, `luna-worker` uses Sol in the capability preset. If you already have a custom role with the same responsibilities, keep its name and routing. [Preset values](../assets/profiles.toml)

Choose either preset on Plus or Pro, or adjust individual roles. For Business, Enterprise, or Edu, check the workspace's models and administrator settings alongside your preferences. If you sign into Codex with an API key, use the model catalog and rates for that API connection.

Model availability, reasoning levels, speed, and usage can vary by account, client, and workspace. Check the model picker or an available model catalog before applying a preset. If a model or effort level is unavailable, choose a supported setting that fits the task. To conserve quota, lower the reasoning effort for noncritical work and use Standard speed. Actual usage depends on the context, tools, and reasoning in each run. [Codex pricing and usage](https://developers.openai.com/codex/pricing) · [Account usage](https://chatgpt.com/codex/settings/usage)
