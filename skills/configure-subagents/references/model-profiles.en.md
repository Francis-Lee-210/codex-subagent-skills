# Models and role presets

**English** · [简体中文](model-profiles.md)

## Pick a starting point and adapt to evidence

- **GPT-6 Luna** handles focused, verifiable work at `max` in every preset. Start routine Computer Use here, even when checking the same field across many pages. Confirm the operator has the tools to act and verify the outcome. Reading a screenshot and controlling an app require different capabilities.
- **GPT-6.2 Sol** handles engineering, multi-step implementation and cross-file analysis. For example, trace a reproducible form bug to its source, fix it and run the tests.
- **GPT-6.3 Astra** suits difficult debugging, architecture and high-cost decisions. Start here for known high-risk work. An Astra parent can keep sequential reasoning and delegate parallel investigations or independent review.
- **GPT-6.1 Terra** is an optional visual specialist for frequent work with dense charts or ambiguous screens. A capable parent or another available role can help when Terra is absent.

The [handoff rules](routing.md) apply across presets. If Luna cannot confirm that a setting was saved, it reports the action, screen state and evidence. The parent can suggest a read-only check or hand off the unresolved question. Check actual state when a Sol fix reveals a wider conflict or an external CLI times out after partial edits. Preserve permissions and explicit user choices throughout.

## Three starting presets

| Responsibility | Economy `economy` | Balanced `balanced` | Capability `capability` |
| --- | --- | --- | --- |
| Main model suggestion, chosen separately | 6.2 Sol · high | 6.3 Astra · high | 6.3 Astra · ultra |
| `luna-worker` focused work and routine Computer Use | 6 Luna · max | 6 Luna · max | 6 Luna · max |
| `sol-worker` general engineering | 6.2 Sol · medium | 6.2 Sol · high | 6.2 Sol · xhigh |
| `astra-specialist` hard problems and review | 6.2 Sol · high | 6.3 Astra · high | 6.3 Astra · max |
| Optional `computer-use-worker` visual specialist | 6.1 Terra · medium | 6.1 Terra · high | 6.1 Terra · high |
| Codex-side Relay for an existing connection | 6 Luna · medium | 6 Luna · medium | 6 Luna · medium |

Only the three core roles are created by default. Names identify responsibilities, so the specialist runs Sol in Economy. Reuse existing role names and customizations. The CLI selects its execution model independently of its Relay. [Preset values](../assets/profiles.toml)

Try Balanced on Plus, Capability on Pro, or Economy when quota is tight. Honor existing preferences. Check available models, reasoning levels and workspace limits. For API and credit billing, use actual rates rather than subscription message estimates. If a requested model is unavailable, explain the limitation and offer a supported option.

Choose the main model separately. For long, iterative tasks with clear acceptance criteria, suggest Persistent mode if available and explain that it may increase usage. Keep current settings unless the user requests a change.

[OpenAI model selection](https://learn.chatgpt.com/docs/model-selection) · [Persistent mode](https://learn.chatgpt.com/docs/long-running-work) · [Pricing](https://learn.chatgpt.com/docs/pricing) · [Account usage](https://chatgpt.com/codex/settings/usage)
