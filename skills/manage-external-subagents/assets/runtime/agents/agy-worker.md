# Antigravity worker operations

Dispatch through a fresh `agy-relay` for each run, including a resume. Read the owner and relay UUIDs from that role's current SubagentStart message. Use the shell assignments in the rendered role and the same private state directory for launch, controls, events and acknowledgement.

## Connection and scope

The external recipient is Google's Gemini Developer API. Select an AI Studio Free Tier project and provide its key to the worker through the process environment variable `GEMINI_API_KEY`. The worker pins `gemini-4-hydrogen`; the same model on a paid project has paid pricing. Billing tier must be checked in AI Studio. The native transport model and effort come from the installed Codex role. Keep credentials out of commands, messages, the checkout and task payloads. [Hydrogen pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-hydrogen) · [API key authentication](https://antigravity.google/docs/install/#using-a-gemini-api-key)

Install the official macOS Antigravity CLI or set `EXTERNAL_SUBAGENT_AGY_BIN` to its absolute executable path. Supply the task, Google recipient authorization, working directory, write scope and timeout. Use a project-specific key and send only the materials authorized for Google. [CLI setup](https://antigravity.google/docs/getting-started/?tab=cli)

### Using macOS Keychain

To store the key, choose a service name in your own Terminal. The examples use `my-agy-gemini`. For an existing installation, use the service named in the installed role. With `-w` last, macOS prompts for the secret using hidden input.

```sh
security add-generic-password -a "$USER" -s my-agy-gemini -U -w
```

When the user chooses this entry, the launching shell can load it for one worker command. Prefix the launch command below with the following assignment on the same command line. Keep shell tracing off. The worker reads the variable only when launching a task.

```sh
GEMINI_API_KEY="$(/usr/bin/security find-generic-password -a "$USER" -s my-agy-gemini -w)" "$worker_python" -B "$worker_script" ...
```

## Launch and resume

Run the worker in the foreground and retain its execution handle. Use the actual owner and relay UUIDs and the actual task directory.

```sh
"$worker_python" -B "$worker_script" --state-dir "$worker_state" \
  --name agy-task --cwd /absolute/project --sandbox read-only --timeout 180 \
  --owner-scope OWNER_UUID --relay-scope RELAY_UUID <<'TASK'
The scoped task for Gemini goes here.
TASK
```

Use `workspace-write` for an explicitly authorized editing task. To continue, launch with `--resume SESSION_UUID` and a fresh relay binding for the same project. Use the worker's session UUID. It maps to the native Antigravity conversation. Each run accepts one task. The CLI runs in request-review mode with a session-specific home. Workspace-local Antigravity customizations may apply in the selected project. Headless mode automatically denies operations that need an interactive approval. The worker reports an empty reply after a denial as a failure and preserves any substantive reply alongside the tool error in progress events. [Headless protocol](https://antigravity.google/docs/cli/headless/)

## Stop and delivery

Display the complete `worker.request.text` and retain the run reference. To stop a running task, use `--control cancel --run-ref RUN_REF` with the same state directory. Codex lifecycle end markers also trigger cleanup. Require the successful worker exit, verified final event and confirmed cleanup before delivering the answer.

```sh
"$worker_python" -B "$worker_script" --state-dir "$worker_state" --events --run-ref RUN_REF
"$worker_python" -B "$worker_script" --state-dir "$worker_state" --events --run-ref RUN_REF --event-id SEQ --complete
"$worker_python" -B "$worker_script" --state-dir "$worker_state" --acknowledge --run-ref RUN_REF --through SEQ --sha256 EVENT_HASH
```

Read the terminal sequence and hash from the verified journal. Preserve the final response exactly, including line breaks. On failure report its recorded status. A quota error ends that run.
