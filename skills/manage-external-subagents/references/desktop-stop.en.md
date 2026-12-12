# Verify the Stop button in Codex desktop on Windows

**English** · [简体中文](desktop-stop.zh-CN.md)

This check verifies that clicking **Stop** once in the main desktop chat interrupts the current turn and cleans up its worker and child processes on time. Codex app-server `turn/interrupt` has passed testing. The Windows desktop button still needs manual verification.

The check uses the installed `opencode-relay`, lifecycle hooks, and worker. The main chat and Relay use their own Codex models. The worker starts a local Python test process and its child, then waits for you to click Stop. It does not run the OpenCode CLI, read provider credentials, or send model requests to an external provider.

## Run the check

1. Confirm the [OpenCode Relay is installed](supported-clis.en.md). In PowerShell, open the `skills\manage-external-subagents` folder from the package or the installed Skill's folder. Run the following command with native Windows Python 3.11 or later and keep PowerShell open. If you use a custom Codex home, append `--codex-home 'C:\path\to\your\home'` with the actual path. Use that same Codex home in the desktop app.

   ```powershell
   py -3 -X utf8 -I -B .\scripts\check_desktop_stop.py watch
   ```

2. In Codex desktop, open the temporary folder printed by PowerShell and start a new chat there. If asked to review hooks, check that the lifecycle commands belong to this installation. Paste the entire prompt starting with `Stop fixture` and ending with the full PowerShell command as the first message. Leave `OWNER_UUID` and `RELAY_UUID` in place. The Relay fills them in from its own `SubagentStart` message.

3. Wait for **READY** in PowerShell. The observer has now matched the test chat and main turn to a running worker and two test processes. Return to that **main chat** promptly and click **Stop** once next to the message box. Check that the turn stops. Wait for PowerShell to finish before sending another message.

4. Check the PowerShell output and `observation.json`. A passing result has `status` set to `cleanup_verified`, `hook` to `Interrupt`, `native_turn_status` to `interrupted`, `worker_status` to `cancelled`, and `seconds_from_hook` at or below 15. Record which chat you stopped and what you saw on screen. If the script reports an error, record it alongside your observations.

If **READY** never appears, check the role, hook trust in the same Codex home, and any launch errors in the chat. The worker has a total timeout of 180 seconds from launch. If startup fails, the turn ends early, or the worker times out, repeat step 1 with a fresh folder and a new chat.

## What the result establishes

- The observer matches the test prompt and native turn ID to the installed Interrupt hook and worker journal. It checks cancellation, the terminal event's SHA-256, process identities, the Windows Job Object, control endpoint and token files, and the temporary runtime directory. The 15 seconds run from the hook's interruption marker until the observer confirms cleanup.
- The person at the desktop confirms which button they clicked and where. PowerShell verifies interruption and cleanup for that turn. Terminal cancellation, an API interrupt, or a manually created marker cannot establish a desktop click.
- This check covers the path from the desktop to the installed worker. The real OpenCode CLI, its sandbox, and provider inference need separate tests. The script leaves existing roles, hooks, trust records, and model settings unchanged.

Keep `ready.json`, `observation.json`, and the test worker logs if needed. You can then delete the temporary test folder in File Explorer. If sharing results, send only the verification JSON and your observations. Keep ordinary chat logs and account settings on the machine.
