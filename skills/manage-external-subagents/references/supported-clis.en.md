# Connect an external CLI to local Codex

**English** · [简体中文](supported-clis.md)

Native Windows and macOS support OpenCode V2, Claude Code, and Antigravity CLI (AGY). Install the native Codex CLI, Python 3.11 or later, and the CLI you want to use. External Relays do not yet support WSL.

The manager uses the current `CODEX_HOME`, which defaults to `~/.codex`. If you use a different Codex home, pass `--codex-home /absolute/path` and open Codex with that same home when you verify the setup.

## Install on Windows

Use native Windows Python and PowerShell. From this Skill's folder, run `py -3 --version` and check for Python 3.11 or later. The installer needs `codex.exe` and the actual `.exe` for your CLI. It also looks for `codex.exe` inside the npm platform package. If you only find a `.cmd` or `.ps1` launcher, set the absolute path to the native executable in the same PowerShell window, for example `$env:EXTERNAL_SUBAGENT_CLAUDE_BIN = 'C:\Tools\claude.exe'`. Replace the example path with the actual location. The variables for other CLIs are listed below.

Prepare your connection as described below, then pick one command to preview the changes. The preview lists the affected files and leaves the installation unchanged.

| CLI and connection | PowerShell preview command |
| --- | --- |
| `opencode.exe` with your existing API | `py -3 -X utf8 -B .\scripts\manage_relays.py install opencode --connection configured` |
| `opencode.exe` with the built-in free model | `py -3 -X utf8 -B .\scripts\manage_relays.py install opencode --connection free` |
| `claude.exe` with a direct API connection | `py -3 -X utf8 -B .\scripts\manage_relays.py install claude --connection direct` |
| `claude.exe` with CC Switch | `py -3 -X utf8 -B .\scripts\manage_relays.py install claude --connection cc-switch` |
| `agy.exe` with `GEMINI_API_KEY` | `py -3 -X utf8 -B .\scripts\manage_relays.py install agy --connection configured` |

New Relays follow the Codex host's sandbox setting. Each Relay can opt into `--windows-sandbox elevated` independently. Other tasks keep their own settings. Codex may request administrator approval during initial setup. Updates keep the Relay's previous choice if you omit the option. Use `--windows-sandbox host` to follow the host again.

After reviewing the preview, repeat that command with `--apply` and run `doctor` for the selected role. For example, these commands apply and check the direct Claude connection.

```powershell
py -3 -X utf8 -B .\scripts\manage_relays.py install claude --connection direct --apply
py -3 -X utf8 -B .\scripts\manage_relays.py doctor claude
```

If OpenCode 2.4.2 reports `EPERM` while entering the project under MXC on Windows 11, try adding `--windows-sandbox elevated` to both the preview and apply commands. After the offline checks, open a new chat with the same Codex home to verify hooks and dispatch as described below.

## Prepare the CLI connection

### Claude Code with DeepSeek or your own API

For an Anthropic-compatible API, choose `--connection direct` and add the applicable keys to the `env` block in your Claude Code user settings. The default file is `%USERPROFILE%\.claude\settings.json` on Windows and `~/.claude/settings.json` on macOS. If you set `CLAUDE_CONFIG_DIR`, use the `settings.json` in that directory. The example shows the DeepSeek connection fields. Choose a model and values supported by your provider. [DeepSeek's Claude Code guide](https://api-docs.deepseek.com/quick_start/agent_integrations/claude_code/) · [Claude Code settings](https://code.claude.com/docs/en/settings)

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "<your key in your local settings>",
    "ANTHROPIC_MODEL": "deepseek-flash[1m]"
  }
}
```

Enter the key in your local CLI settings and keep that file private with Windows file permissions or macOS mode `0600`. To use Anthropic directly, keep your existing `ANTHROPIC_API_KEY` configuration. If you use environment variables, the Codex process that launches the Relay must receive them.

Direct mode checks relevant project settings for endpoint and credential conflicts. If you already use CC Switch, choose `--connection cc-switch`, then run the worker's `--connection-check` to confirm the recipient. Subscription sign-in, OAuth, and automatic proxy switching require separate support.

On Windows, use a regular development folder such as `C:\work\project`. In the `elevated` sandbox, Claude Code 2.1.332 may fail before asking for tool approval if it cannot inspect an ancestor of a path under `%LOCALAPPDATA%\Temp`. If that happens, make a project copy in an accessible development folder, start a fresh session there, and check the actual output file. Keep the original folder permissions intact. Install [Git for Windows](https://code.claude.com/docs/en/setup) if you need Bash or Monitor.

### OpenCode with the built-in free DeepSeek model

Check your version with `opencode --version`. This adapter uses the V2 API and was tested with OpenCode 2.4.2. For OpenCode 2.4 and later, it waits for the bundled plugin before reading the model list and checks the selected model again after reloading the configuration. A completed inference request is the final check for model availability. [OpenCode V2 API](https://opencode.ai/docs/api)

Choose `--connection free` to select `opencode/deepseek-v4.1-flash-free` through OpenCode's built-in anonymous gateway. This mode checks the model, gateway, and advertised zero price before each task. Check the provider's current model catalog during setup. If the service declines a request or the model is unavailable, choose whether to switch models or connections. [OpenCode free models](https://opencode.ai/docs/console/models/#free-models)

### OpenCode with your own API

Choose `--connection configured` to use an existing supported API connection. For an OpenAI-compatible endpoint, add the provider to `~/.config/opencode/opencode.jsonc` or to the configuration under `OPENCODE_CONFIG_DIR`. Replace `actual-provider-model` with the model ID supplied by your provider. Store the key in a private local file using Windows file permissions or macOS mode `0600`, or reuse OpenCode's supported `{env:VARIABLE}` syntax. [OpenCode providers](https://opencode.ai/docs/providers/) · [Configuration variables](https://opencode.ai/docs/config/#variables)

```jsonc
{
  "model": "personal/my-model",
  "providers": {
    "personal": {
      "name": "Personal API",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": {
        "baseURL": "https://api.example.com/v1",
        "apiKey": "{file:~/.config/opencode/keys/personal}"
      },
      "models": {
        "my-model": {"modelID": "actual-provider-model"}
      }
    }
  }
}
```

Check which configuration applies in your working directory. Project settings can change the effective provider, endpoint, and model. The isolated server integration reads supported API key and model settings. OAuth, personal plugins, external MCP servers, and enterprise-managed settings require separate support. Use either the legacy `provider` format or the newer `providers` format for a given provider.

### Antigravity CLI

Check the CLI with `agy --version`. The adapter uses `gemini-4-hydrogen` through the Google Gemini Developer API. Get your key from your own Google AI Studio project and check that project's billing tier. On Windows, choose `--connection configured` and make `GEMINI_API_KEY` available to the process that launches the Relay. A temporary variable set in a terminal will not reach an already running Codex desktop app. In the Relay's PowerShell session, `[bool]$env:GEMINI_API_KEY` checks for a value without displaying it. [Antigravity installation and API keys](https://antigravity.google/docs/install/) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-hydrogen)

On macOS you can also inherit the environment variable. To use the macOS-only Keychain option, choose a service name and set `relay_manager` to the absolute path to `scripts/manage_relays.py` in this Skill. The first command prompts for the key with hidden input.

```sh
security add-generic-password -a "$USER" -s my-agy-gemini -U -w
python3 -B "$relay_manager" install agy --agy-keychain-service my-agy-gemini
```

Review the preview and add `--apply` to the second command when ready. The Relay stores the service name and loads the key for its worker command when it starts or resumes. Use `install agy --connection configured --apply` to switch back to the inherited environment variable.

For each run or resume, use a fresh `agy-relay`. Resume with the explicit session UUID from the same project. The CLI's headless mode rejects tool actions that require interactive approval. [Antigravity headless mode](https://antigravity.google/docs/cli/headless/)

## Install, update, diagnose, or remove a Relay

For these macOS examples, set `relay_manager` to the absolute path to `scripts/manage_relays.py` in this Skill. Run the relevant command with Python 3.11 or later. On Windows, replace `python3 -B "$relay_manager"` with `py -3 -X utf8 -B .\scripts\manage_relays.py`.

```sh
python3 -B "$relay_manager" status
python3 -B "$relay_manager" doctor opencode
python3 -B "$relay_manager" install claude --connection direct
python3 -B "$relay_manager" install opencode --connection free
python3 -B "$relay_manager" install agy
python3 -B "$relay_manager" remove opencode
```

`status` lists managed and unmanaged roles and shows the managed roles' health. Run `doctor` with `claude`, `opencode`, or `agy` to check one role, or omit the name to check all managed roles. It checks the installed role, worker files, executable paths, and on-disk lifecycle hook registrations without launching a worker or contacting providers. It exits with status 1 when a selected role has issues or there is no managed Relay to check. Check effective hook trust in Codex and verify inference separately.

`install` and `remove` preview changes by default. Add `--apply` once you've reviewed the changes. Use `install` again to update a connection. Repeat installs keep the current Codex-side Relay model and reasoning level unless you pass `--relay-model MODEL_ID` or `--relay-effort LEVEL`. The script discovers binaries on `PATH`. You can override them with absolute paths in `EXTERNAL_SUBAGENT_CLAUDE_BIN`, `EXTERNAL_SUBAGENT_OPENCODE_BIN`, `EXTERNAL_SUBAGENT_AGY_BIN`, or `EXTERNAL_SUBAGENT_CODEX_BIN`.

The manager creates `$CODEX_HOME/agents/<cli>-relay.toml`, merges `$CODEX_HOME/hooks.json`, and places runtime files and state in `$CODEX_HOME/external-subagent/`. Let active tasks finish before updating or removing a connection. If a manual installation, older lifecycle hook, or edited role instruction conflicts, review the indicated files and decide whether to keep the existing installation or migrate it. Removing a managed role unregisters its hooks while preserving its sessions and records.

To override an external model, set `model` under `[claude-code]` or `[opencode]` in the installed `external-subagent/config/models.toml`. Remove the entry to use the CLI's model. OpenCode accepts `provider/model` and `provider/model#variant`. Free mode uses its fixed model and accepts an explicit override only for that same model. Switching to `install opencode --connection configured --apply` restores the stored override. For a one-off test with an override file, follow the worker's `--model-config` instructions.

## Use OpenCode as the default external Relay

If you want this routing rule, update the existing delegation section of the effective `AGENTS.md` or `AGENTS.override.md` for your chosen scope. For example, ask Codex to prefer `opencode-relay` for bounded external work within the provider authorization you gave it, honor your explicit role choices, and use internal roles for tasks that need native Codex tools. In a new chat, verify the default route and a command that explicitly picks a role.

## Verify from Codex

1. Open a new chat using the same Codex home and check that Codex loaded the selected role. Review new or changed lifecycle hooks in CLI `/hooks` or desktop **Settings → Hooks**, and grant trust where appropriate. [Codex hooks](https://developers.openai.com/codex/hooks/)
2. With the user's authorization for the chosen recipient, dispatch a small synthetic task in an empty directory, such as asking for the exact string `relay-ok-731`. Use read-only scope. For Claude, run `--connection-check` as described in its worker manual. For OpenCode, check `connection_verified`. Each new dispatch or resume needs its own Relay and matching `SubagentStart` scope.
3. Confirm the worker's `run_ref`, the connection and model, the exact `worker.final` text, and what Codex displayed. Follow the worker manual to verify and acknowledge the complete event. AGY returns the raw final text in its final response and reports status separately.

To resume on Windows, keep the same Windows account, Relay installation, workspace, and session UUID. Preserve the native CLI data under `%LOCALAPPDATA%\CodexExternalSubagent\` and the Relay state in your Codex home when updating.

## What was verified on Windows

Windows 11 ARM64 and Windows Server 2025 x64 passed the [three native CLI tests in the `elevated` sandbox](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48933750714). Claude Code 2.1.332 and AGY 1.5.29 used local test APIs without paid accounts. The tests covered the supported permission flows, session resume, and cleanup after cancellation. OpenCode 2.4.2 also completed [real anonymous inference on both platforms](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48928569471). That earlier run included a Claude failure that was fixed in the subsequent run.

In a separate run, local Qwen chose when to launch, wrote the PowerShell command that Codex executed, and answered an arithmetic prompt through OpenCode on each architecture. The parent and API framing were scripted. The [packaged Stop observer](https://github.com/Francis-Lee-210/codex-subagent-skills/actions/runs/48934450644) matched the interrupted turn and confirmed cleanup on both machines.

Codex app-server `turn/interrupt` passed. A manual click on the Windows desktop Stop button still needs verification. With the OpenCode Relay installed, follow the [desktop Stop guide](desktop-stop.en.md) to check the button and process cleanup.
