# Claude worker operations

Use the `claude-relay` role, hooks and worker from the same installation. Use temporary fixtures for development checks.

Use `claude_worker.py` through a fresh native `claude-relay`. This manual is the command protocol source of truth. Read it once at the start of a run; consult the relevant section when a branch is needed. The Relay transports; Claude Code performs the assigned work. Codex provides the outer OS sandbox. Every `--launch` must explicitly supply a total timeout of 1–3600 seconds. Preserve the parent's requested value exactly; when none is specified, explicitly use `--timeout 1800`. The worker deadline includes backend startup and permission waits. Relay retrieval, ACK and page presentation after worker exit are separate. There is no heartbeat or renewable lease.

Copy the shell assignments from the rendered Relay instructions into each shell invocation below. They identify the Python interpreter, the worker script in this copy and the shared hook state. A fresh shell needs the same assignments.

## Native Windows

Use the rendered PowerShell assignments, Python 3.11 or newer, and native `claude.exe` and `codex.exe`. When PATH cannot locate them, set `EXTERNAL_SUBAGENT_CLAUDE_BIN` and `EXTERNAL_SUBAGENT_CODEX_BIN` to their absolute executable paths before rendering. Install [Git for Windows if you need Bash or Monitor](https://code.claude.com/docs/en/setup). The default Windows sandbox follows the host. Choose `EXTERNAL_SUBAGENT_WINDOWS_SANDBOX=elevated` when the host requires that backend. Codex manages sandbox provisioning. Before launching Claude, a sandboxed probe must confirm that it cannot open the current Relay control token.

The worker checks the host account's selected direct API or CC Switch configuration before each run. It also examines [managed settings](https://code.claude.com/docs/en/managed-settings), including both Windows registry policy locations. An unreadable or unsupported policy, an ambiguous variable name or a conflicting route blocks launch. The API credential travels in the child environment. The worker passes a credential-free JSON overlay to `--settings`. Claude can then apply it without inspecting the parent directories of the private runtime file.

Keep Windows projects in a regular development folder such as `C:\work\project`. In the elevated sandbox Claude Code 2.1.332 can reject a tool target under a restricted user-profile folder such as `%LOCALAPPDATA%\Temp` before asking for approval. A readable file alone is insufficient when Claude cannot inspect an ancestor. If this occurs, use a fresh project copy in a folder the sandbox can inspect and start a fresh session there. Keep the original ACLs and Relay state protections in place. Check the actual tool result and output file before reporting a successful edit.

If startup ends before `worker.session`, check the selected native executables and versions, the project path and the Windows sandbox setup. A missing initialization event alone does not identify the failed component. Retain the sanitized failure and exit code. Never publish raw provider diagnostics.

Windows Claude transcripts and session data live under `%LOCALAPPDATA%\CodexExternalSubagent\claude-code\<installation>\<session>`. The worker checks the saved directory identity before resume. Keep the same Windows account, state directory and project path. A separate per-session Claude home preserves the user's original files. Project and local settings remain in scope. Personal OAuth sessions, global plugins, hooks, skills, MCP configuration and existing standalone transcripts are not copied into this home. Use the reported runtime capabilities to check available integrations.

## Prepare the run

Read both `RELAY_LIFECYCLE_RELAY_SCOPE` and `RELAY_LIFECYCLE_OWNER_SCOPE` from the same developer message injected at your current SubagentStart. Supply those two UUIDs to the worker. A tool-woken parent can dispatch you without receiving a separate owner message. The hook verifies the direct parent's exact turn, and the worker checks the registered pair and your native `CODEX_THREAD_ID`. A missing, ended or conflicting binding blocks launch. Each new run, including explicit session resume, requires a fresh Relay.

The parent provides the task, actual project cwd, owned files, constraints, acceptance criteria, timeout in seconds and this authorization handoff:

- **Human authorization:** quote the applicable user-approved standing rule verbatim with its instruction-file line or chat source. An original task request may also provide consent; retain the verifiable human source. A parent spawn message is parent delegation even when its wrapper says user.
- **Assignment:** accurately summarize the delegated subset, cwd, file ownership and verification criteria. Keep this distinct from the human grant.
- **External processing:** identify the necessary materials, purpose and recipient from the connection check. Apply the recipient, data scope and exceptions actually covered by this user’s request or standing authorization.

Keep authorization evidence in native review context; send only necessary authorized task material to the backend. Read-only limits writes, not transmission. Lifecycle identity establishes ownership, not disclosure consent. Apply normal execution review to launch and each control call. On rejection, report the exact operation and stated reason. New verifiable evidence or a materially safer action may justify retry through the same Relay; caller/route changes must not bypass refusal.

## Connection check, approval and launch

The project [config/models.toml](../config/models.toml) controls the external model. `[claude-code]` without a `model` follows the effective Claude model; an explicit `model` overrides it for this worker run while preserving the selected provider, credentials and personal CLI settings. Relay TOML `model` remains the native Codex transport model. Use the same optional `--model-config /absolute/file.toml` for connection checks and launches when the parent supplies an isolated configuration. Model selection is resolved again for each new run or resume, then frozen for that run.

Before every new run or resume, run this local check in the actual project directory and retain its successful output in native review context:

```sh
"$worker_python" -B "$worker_script" --connection-check --cwd /absolute/project
```

With EXTERNAL_SUBAGENT_CLAUDE_CONNECTION=direct, the check resolves the endpoint and direct API credential from the process environment and Claude user settings, and checks the effective project settings for conflicts. The default cc-switch mode also verifies the current CC Switch provider. It handles authentication internally and returns only public connection metadata. It sends no task, starts no backend, and creates no session, lock or connection snapshot file. Use its provider ID and canonical endpoint for the launch expectations. Inspecting CC Switch screens, browser sessions or credential stores is outside this transport step.

Before requesting execution approval, provide the full operation: the check's current recipient and endpoint; the applicable human authorization verbatim with its source; the necessary materials and purpose; the exact writable scope; and the explicit timeout. Include both external processing and local runtime-file creation in the approval explanation. Describe the scope of any applicable standing grant using its actual terms. A successful connection check supplies recipient evidence, not new disclosure consent.

Every launch supplies `--expect-provider-id` and `--expect-endpoint` from that check. The launcher and worker recheck the current selection; a different recipient fails before backend submission. Refresh the check after a selection change and submit the new evidence through normal review. Model, effort and internal child models follow current CLI configuration; aliases remain CLI-owned. Each run fixes its verified connection and authentication together. Changes to the selected connection take effect on a new run. Mismatched configuration, proxy takeover/failover or unsupported authentication is a configuration blocker.

```sh
"$worker_python" -B "$worker_script" --state-dir "$worker_state" --launch \
  --name claude-log-analysis --cwd /absolute/project --sandbox read-only \
  --timeout 1800 --expect-provider-id PROVIDER_ID \
  --expect-endpoint https://selected-provider.example \
  --owner-scope OWNER_UUID --relay-scope RELAY_UUID \
  --context-file /absolute/project/AGENTS.md <<'TASK'
Read the assigned synthetic log and return errors with line references.
TASK
```

In PowerShell, perform the connection check first. Confirm the recipient and scope before running the second block. Copy the rendered assignments into each new shell and repeat the UTF-8 setup and argument assignments there.

```powershell
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$workerArgs = @('-X', 'utf8', '-B', $worker_script, '--state-dir', $worker_state)
$projectArgs = @('--cwd', 'C:\work\project')
$check = & $worker_python -X utf8 -B $worker_script --connection-check @projectArgs
if ($LASTEXITCODE -ne 0) { throw 'Claude connection check failed' }
$check
```

```powershell
$task = @'
Read the assigned synthetic log and return errors with line references.
'@
$task | & $worker_python @workerArgs @projectArgs --launch --name claude-log-analysis --sandbox read-only --timeout 1800 --expect-provider-id PROVIDER_ID --expect-endpoint https://selected-provider.example --owner-scope OWNER_UUID --relay-scope RELAY_UUID
```

For a custom model file, include `'--model-config', 'C:\work\models.toml'` in `$projectArgs` for both commands.

The Relay starts and keeps its own native tool execution handle, separate from the worker's control socket and run_ref; the parent never launches on its behalf or passes terminal IDs. Obtain the process exit code from that launch tool's completed result. If its handle is unavailable, retrieve the same command's completion record from the native chat or ask the parent for that record. Initial tool yield is at most one second. Execute parent-supplied acceptance commands with their timeout and recipient arguments intact. Missing timeout or recipient expectations fail before task processing. Compare `worker.started.timeout_seconds` and the journal's value with the assignment; a different value is an acceptance failure. Choose read-only for research/review or workspace-write for bounded edits; assigned file ownership remains a task constraint. Preserve unrelated edits. Selected UTF-8 context files may each be at most 100 KB. Supply relevant project instructions, not broad memory exports. Never include credential files or the private connection snapshot as context. Redaction is best-effort; worker.request is the sanitized exact payload actually submitted.

## Observe and interact

Retain `run_ref` from worker.started, the event cursor and the explicit Claude session ID for a later resume. The public reference is `worker:v1:SESSION_UUID:RUN_UUID`; it resolves the project from the existing private journal and carries no control credential. Use it unchanged for control, events and ACK. Missing or conflicting records are errors, not a reason to select a different run.

Immediately display the complete worker.request.text field verbatim under “发送给 Claude Code：”, preserving its actual newlines in plain text or a text code fence. Keep event metadata separate. Use the complete-event reader below to recover truncation and verify original text before display. Show useful worker.progress, including external children, without hidden reasoning. Configuration metadata identifies requested and reported values separately; missing reported model/effort remains unknown.

poll/status and offline --events only observe; they do not extend the deadline. During starting, only poll/status/cancel are available. steer/respond require running. Prefer poll while the worker is active. Once the launch has completed or its socket is gone, use offline --events for delivery; an unavailable socket or journal status does not establish the process exit code.

```sh
"$worker_python" -B "$worker_script" --state-dir "$worker_state" \
  --control poll --run-ref RUN_REF \
  --after 0 --limit 20 --wait-ms 10000

"$worker_python" -B "$worker_script" --state-dir "$worker_state" \
  --events --run-ref RUN_REF \
  --after 0 --limit 20
```

De-duplicate events by run and sequence. Lost stdout/handles are recovered from `$worker_state/events/<session>/<run>/`; do not repeat the assignment. For an original request or terminal event, read its sequence with:

```sh
"$worker_python" -B "$worker_script" --state-dir "$worker_state" \
  --events --run-ref RUN_REF --event-id SEQ --complete
```

The reader verifies the event hash and original-text SHA-256 in code. The inline event limit is `--max-bytes` (default 16,384; maximum 65,536 bytes). For a larger event, add `--output-file /absolute/temporary/event.json`; the reader creates a new private file (mode `0600` on macOS, restricted ACL on Windows) and returns its path and verification metadata. Read that complete JSON file before presenting its text, then remove the temporary copy when no longer needed; the journal remains the replay source. An existing destination is refused. A truncated tool response is not complete delivery. ACK remains a separate operation. The older bounded base64 chunk mode and explicit `--session/--run/--cwd` arguments remain available for compatibility; conflicting explicit values with `--run-ref` are refused. Never expose control tokens, credentials or hidden reasoning.

Send active updates with --control steer and literal text on stdin; display the resulting worker.request. For worker.input_required retain the exact request ID. Use --control respond --request-id ID with JSON stdin. A precise authorized tool action uses {"behavior":"allow"}; denial uses {"behavior":"deny","message":"Reason"}. Questions require {"behavior":"allow","answers":{"Exact question":"Answer"}} using exact keys/options. Use answers already supplied; obtain missing task information from the parent and missing human decisions through the input tool. Silence and elapsed time grant nothing. Approval cannot expand the sandbox. Background TaskOutput access is limited to the authorized exact task ID.

In PowerShell, use the same `$workerArgs` and actual run reference for each operation. Only answer a request with the matching ID and authorization. Retrieve the complete event and verify its hash before acknowledging it.

```powershell
& $worker_python @workerArgs --control poll --run-ref RUN_REF --after 0 --limit 20 --wait-ms 10000
'{"behavior":"allow"}' | & $worker_python @workerArgs --control respond --run-ref RUN_REF --request-id REQUEST_ID
& $worker_python @workerArgs --events --run-ref RUN_REF --event-id SEQ --complete
& $worker_python @workerArgs --acknowledge --run-ref RUN_REF --through SEQ --sha256 EVENT_SHA256
```

## Cancel, deliver and resume

Main desktop Stop emits Interrupt. Root Stop and Relay SubagentStop also end their exact scope. Hooks publish immutable ending markers; the worker observes them and cancels/cleans processes independently of model scheduling. Old/duplicate events cannot end newer scopes. Signals and explicit --control cancel remain separate cancellation evidence.

Check terminal cause, tracked process identities and removal of socket/token/private connection files. Windows uses an authenticated loopback endpoint and a Job Object that owns the sandbox process tree. Ctrl+C at the foreground launcher forwards Ctrl+Break to its worker group. On macOS, descendants are sampled every 250 ms; a detached child escaping entirely between samples remains outside the tracking guarantee. Unknown identity is reported as cleanup unconfirmed. Desktop acceptance requires an actual Stop click and cleanup within 15 seconds of its lifecycle marker; normal completion, total timeout or manual cancel is different evidence.

Before returning, drain journal pages and retrieve the terminal event through `--events --run-ref RUN_REF --event-id SEQ --complete`. Require successful verification, worker exit 0 and worker.final. After obtaining the whole text and immediately before presenting it, run `--acknowledge --run-ref RUN_REF --through SEQ --sha256 EVENT_SHA256`. ACK records that the Relay obtained the event and is ready to present it; UI display is verified separately when acceptance requires it. A hash failure remains unacknowledged. Return worker.final.text exactly as final Markdown without added status, translation, preface or enclosing fence. For worker.failed/nonzero exit, report the real failure rather than answering the assignment yourself.

For pause, cancel and confirm cleanup. Resume the explicit same Claude session with a fresh claude-relay, current scopes and the same cwd. Add --resume SESSION_UUID and, when available, --previous-run RUN_UUID to the launch. The parent supplies current code version, review findings and latest scope. Old permission requests expire. A missing previous-run journal can be omitted after reporting it; missing/incompatible session identity cannot justify silent restart. On macOS, old v2 Claude records remain resumable; their model field is historical and each run uses current configuration. Old Codex-backend records are not Claude sessions.

A stable session lock prevents parallel runs. After abrupt death, only proven-dead owned worker/tree/group permits automatic stale-control/private-runtime recovery. Live or unknown ownership, damaged metadata and unsafe paths block recovery while preserving evidence. Do not manually remove another run's token to force resume.

## Retention and compatibility

Event journals retain 30 days with a soft 200 MB cleanup threshold. Active or uncertain process trees stay protected. Unacknowledged terminal results are protected from capacity pruning until the 30-day expiry; expiry can remove their event records. --cleanup previews eligible finished records and --confirm applies, optionally scoped by --session. Claude transcripts and session registry remain available. Lifecycle records store identity/end metadata without chat text.

New runs use the project script names, claude-relay, claude- labels, RELAY_LIFECYCLE_* context fields, worker.* events and worker:v1 references. The reader accepts legacy ccrun:v1 references and original ds.* journal events, verifies their original hashes and preserves their original type/text/hash for retrieval and ACK. During legacy replay, ds.request/ds.final/ds.failed have the same delivery meaning as their worker.* counterparts; use the original record's hash for ACK. Old event files are not rewritten. Verified cleanup can recognize old ds-claude-runtime- records. New starts require claude-relay; CC-Relay and DS-Relay are accepted only for ending registered old scopes. Cached old roles cannot create new bindings.

Launches and controls use the rendered role's explicit `--state-dir`. Existing callers that omit it use `external-subagent-state` under `CODEX_HOME` (default `~/.codex`). External children remain inside Claude Code and follow its configured model selection. Available Claude skills, plugins and MCP tools remain subject to scope; Codex-only capabilities require selected parent-supplied context.
