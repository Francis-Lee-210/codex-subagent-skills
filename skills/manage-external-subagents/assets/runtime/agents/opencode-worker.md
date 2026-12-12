# OpenCode worker operations

Use the `opencode-relay` role, hooks and worker from the same installation. Development checks use temporary state and synthetic lifecycle records. The desktop Stop check exercises a real Codex chat.

The adapter drives the installed OpenCode V2 server through its local HTTP API. It follows the OpenCode CLI's configured model unless `[opencode].model` in [config/models.toml](../config/models.toml) selects a separate sub-agent model. Use native `provider/model` syntax, optionally with `#variant`. This setting is independent of the Codex model selected in the Relay TOML and of the Claude/CC Switch connection.

Each run resolves the selected model and provider into a private connection snapshot. All main and auxiliary agents use that model; missing models or route mismatches fail without fallback. `--model-config /absolute/models.toml` selects an alternate override file for that run. Remove or comment out `model` to follow the CLI again; an empty string is invalid. A running task keeps its snapshot. A resumed task resolves the current selection and, if necessary, updates the model on the same native session before sending the next input.

Selecting free-only mode during Skill setup adds `EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE=1` to the role's shell assignments for every launch and resume. The worker then checks the anonymous gateway, selected DeepSeek model and advertised zero input, output and cache prices before submitting the task. A model name in `models.toml` pins the selection only. Use `--require-free` to request the price check on an individual run. If the free service declines the task, report the failure and let the user choose the next connection.

Copy the shell assignments from the rendered Relay instructions into each shell invocation below. They identify the Python interpreter, the worker script in this copy and the shared hook state. A fresh shell needs the same assignments.

On native Windows, use the PowerShell assignments. The role binds to standalone `opencode.exe` and `codex.exe`. Configure the selected provider in OpenCode on the same Windows host. Use a Codex Windows sandbox that enforces the Relay's private-file read restrictions. Review the five installed hooks in Codex before dispatching. If project access fails under MXC, the owner can select the Windows elevated sandbox for OpenCode through the Relay manager. Codex manages any required provisioning and enforces organization policy.

## Start and isolate

The parent creates one `opencode-relay` per run. The assigned Relay runs the worker directly using the explicit owner-only `--state-dir`. Read both `RELAY_LIFECYCLE_RELAY_SCOPE` and `RELAY_LIFECYCLE_OWNER_SCOPE` from the same developer message supplied at your current SubagentStart. This pair covers ordinary input and tool-woken parents. `LifecycleBinding(..., backend="opencode")` checks the exact registered pair, native `CODEX_THREAD_ID` and role. A missing, ended or conflicting binding blocks launch.

The parent supplies the task, actual cwd, file ownership, writable scope, timeout and the user's authorization for the selected recipient. Keep authorization evidence in native context and send only the assigned task materials to OpenCode. Check the recipient selected in OpenCode against the user’s authorization. Use a synthetic task when verifying a new installation.

Run the foreground worker and retain its tool execution handle:

```sh
"$worker_python" -B "$worker_script" \
  --state-dir "$worker_state" \
  --name opencode-task --cwd /absolute/project \
  --sandbox workspace-write --timeout 1800 \
  --owner-scope OWNER_UUID --relay-scope RELAY_UUID <<'TASK'
The exact scoped task goes here.
TASK
```

On Windows, use this PowerShell command after the rendered assignments. Set UTF-8 before piping the task to Python. Use the actual project path and current lifecycle scopes.

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$workerArgs = @('-X', 'utf8', '-B', $worker_script, '--state-dir', $worker_state)
$task = @'
The exact scoped task goes here.
'@
$task | & $worker_python @workerArgs --name opencode-task --cwd 'C:\work\project' --sandbox workspace-write --timeout 1800 --owner-scope OWNER_UUID --relay-scope RELAY_UUID
```

The total timeout is 1–3600 seconds and includes server startup and permission waits. Use 1800 when the parent has not chosen a value. The process observes precise lifecycle ending records. On macOS it also handles SIGINT, SIGTERM and SIGHUP. There is no heartbeat or renewable lease.

The worker launches a dedicated localhost server, not OpenCode's shared background service. It reads CLI model/provider settings, including JSONC and project precedence, then projects only the selected provider into a private configuration. With no configured model, it asks the native default-model API before narrowing the snapshot and submitting input. Direct configured API credentials and the selected provider's supported environment credentials may be included in that private snapshot; unrelated credentials, plugins, MCP integrations and skills are excluded. OAuth/plugin-based authentication and managed configuration are not currently supported. Keep credentials out of this project and model-selection file.

Provider allow/deny lists, custom `provider.use` policies, `OPENCODE_DISABLE_FREE_MODELS`, and a selected provider represented in both legacy `provider` and native `providers` schemas currently fail explicitly. They are not silently ignored. Adjust those CLI settings separately if the user wants a supported configuration.

Supported configuration and XDG overrides isolate configuration, cache and persistent data without changing HOME or CODEX_HOME. Automatic updates are disabled. The outer Codex OS sandbox permits writes only to the selected workspace and isolated runtime/data, and protects Relay control, journal and lifecycle state. `read-only` also prevents workspace writes. Tool permissions never expand that sandbox.

`worker.progress` with `status=connection_verified` reports the checked CLI version, model, selection source and provider route before the task is submitted. `worker.request.text` is the exact sanitized submitted text; display it in commentary under “发送给 OpenCode：”. Do not include raw server diagnostics, model reasoning or credentials in progress.

## Observe and answer

Keep the `worker:v1:SESSION_UUID:RUN_UUID` reference from `worker.started`. Every control and retrieval command supplies the same `--state-dir`. The public UUID is the adapter session; the OpenCode-native `ses_...` ID is stored privately and is not a substitute for it.

```sh
"$worker_python" -B "$worker_script" \
  --state-dir "$worker_state" --control poll --run-ref RUN_REF --after 0
```

`status` and `poll` observe without renewing the deadline. `steer` accepts literal text on stdin and queues it through OpenCode's `steer` delivery. The adapter waits for the latest accepted input before considering final delivery.

For `worker.input_required`, retain the exact request ID and session. A permission reply on stdin is `{"behavior":"allow"}` or `{"behavior":"deny","message":"Reason"}`. Allow maps to a one-operation grant, never a persistent policy change. For ordinary questions use `{"answer":{...}}`, with the field keys and values specified by the native form in the event. Questions and permission grants are separate operations. Use supplied answers and existing authorization; obtain genuinely missing decisions from the parent/user.

```sh
"$worker_python" -B "$worker_script" \
  --state-dir "$worker_state" --control respond --run-ref RUN_REF \
  --request-id REQUEST_ID <<'ANSWER'
{"behavior":"allow"}
ANSWER
```

In PowerShell, reuse the same `$workerArgs` and supply the control arguments directly.

```powershell
& $worker_python @workerArgs --control poll --run-ref RUN_REF --after 0
'{"behavior":"allow"}' | & $worker_python @workerArgs --control respond --run-ref RUN_REF --request-id REQUEST_ID
```

Duplicate identical replies are acknowledged without resubmitting; conflicting or expired replies fail. Do not retry an unconfirmed prompt submission automatically, because the server may already have accepted it.

## Stop, deliver and resume

`--control cancel --run-ref RUN_REF` requests cancellation. The worker interrupts OpenCode, terminates the process tree it owns, and reports whether cleanup was confirmed. The same cleanup runs for normal completion, timeout and lifecycle stop. Inability to confirm cleanup prevents a successful final event.

After the launch tool returns, obtain its actual exit code and read the persisted terminal event:

```sh
"$worker_python" -B "$worker_script" \
  --state-dir "$worker_state" --events --run-ref RUN_REF

"$worker_python" -B "$worker_script" \
  --state-dir "$worker_state" --events --run-ref RUN_REF \
  --event-id SEQ --complete
```

For a large event use `--output-file /absolute/temporary/event.json`, read the complete file and remove that retrieval copy afterwards. The reader verifies stored event and text hashes. A truncated tool result is not complete delivery.

Require exit 0, a verified `worker.final`, and confirmed cleanup. Immediately before returning the exact backend final text, acknowledge retrieval separately:

```sh
"$worker_python" -B "$worker_script" \
  --state-dir "$worker_state" --acknowledge --run-ref RUN_REF \
  --through SEQ --sha256 EVENT_SHA256
```

The equivalent PowerShell delivery commands use the same event sequence and checksum.

```powershell
& $worker_python @workerArgs --events --run-ref RUN_REF --event-id SEQ --complete
& $worker_python @workerArgs --acknowledge --run-ref RUN_REF --through SEQ --sha256 EVENT_SHA256
```

ACK establishes retrieval/readiness to display, not proof of UI display. Report genuine failures rather than answering the assignment yourself.

Resume with a fresh Relay/current scopes, the same state and cwd, and `--resume SESSION_UUID`. The worker restores the same native OpenCode session from its persistent isolated data. On Windows this data lives under `%LOCALAPPDATA%\CodexExternalSubagent\opencode\`, grouped by Relay installation and session. Keep that directory when resuming or updating. Missing/incompatible state is an error, not permission to start silently elsewhere. Claude sessions and bindings cannot be resumed as OpenCode. Temporary per-run files are removed after confirmed cleanup; the isolated session data remains for resume. Delete the whole development fixture only after verification no longer needs it.

## Verification boundary

`agents/tests/test_opencode_connection.py`, `test_opencode_worker.py` and `test_worker_runtime.py` in the development checkout cover protocol parsing, isolation, controls, persistence and shared delivery/cleanup.
