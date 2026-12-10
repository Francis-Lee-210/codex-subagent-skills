#!/usr/bin/env python3
"""Verify the installed OpenCode Relay with real CLIs and a local response stub."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4


MODEL = 'fixture-chat'
MARKER = 'CLOUD_OPENCODE_RELAY_OK'


class LocalProvider(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path != '/v1/chat/completions' or request.get('model') != MODEL:
            self.send_error(404)
            return
        self.server.request_started.set()
        if self.server.pause.is_set():
            self.server.release.wait(40)
        chunks = [
            {'delta': {'role': 'assistant', 'content': MARKER}, 'finish_reason': None},
            {'delta': {}, 'finish_reason': 'stop'},
        ]
        data = ''.join('data: ' + json.dumps({
            'id': 'chatcmpl-fixture', 'object': 'chat.completion.chunk', 'created': 1,
            'model': MODEL, 'choices': [{'index': 0, **chunk}],
        }) + '\n\n' for chunk in chunks) + 'data: [DONE]\n\n'
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data.encode())
        except (BrokenPipeError, ConnectionResetError):
            pass


def windows_opencode_processes():
    """Return native PID and birth time even for a server started by the sandbox broker."""
    powershell = (Path(os.environ["SYSTEMROOT"]) /
                  "System32/WindowsPowerShell/v1.0/powershell.exe")
    query = """
$ErrorActionPreference = 'Stop'
$processes = @(Get-CimInstance Win32_Process -Filter "Name = 'opencode.exe'" -Property ProcessId,CreationDate |
    ForEach-Object {
        @{pid = [int]$_.ProcessId; birth = $_.CreationDate.ToUniversalTime().ToFileTimeUtc()}
    })
ConvertTo-Json -InputObject $processes -Compress
"""
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", query],
                            check=True, capture_output=True, text=True, encoding="utf-8", timeout=15)
    processes = json.loads(result.stdout)
    return {(row["pid"], row["birth"]) for row in processes}


def verify(codex_home, project, opencode, codex):
    target = codex_home / 'external-subagent'
    state = target / 'state'
    worker = target / 'agents/bin/opencode_worker.py'
    hooks = json.loads((codex_home / 'hooks.json').read_text(encoding='utf-8'))['hooks']
    role = 'opencode-relay'
    base = [sys.executable, '-B', str(worker), '--state-dir', str(state)]
    with tempfile.TemporaryDirectory(prefix='relay-cloud-', dir=None if os.name == 'nt' else '/private/tmp') as directory, \
         ThreadingHTTPServer(('127.0.0.1', 0), LocalProvider) as provider:
        root = Path(directory).resolve()
        env = {key: os.environ[key] for key in ('PATH', 'USER', 'LOGNAME', 'LANG', 'SYSTEMROOT', 'WINDIR', 'PATHEXT', 'COMSPEC', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA', 'ProgramData', 'USERNAME', 'SystemDrive') if key in os.environ}
        env.update(HOME=str(root), USERPROFILE=str(root), CODEX_HOME=str(codex_home), PYTHONUTF8='1',
                   EXTERNAL_SUBAGENT_OPENCODE_BIN=str(opencode), EXTERNAL_SUBAGENT_CODEX_BIN=str(codex),
                   OPENCODE_CONFIG_DIR=str(root))
        if os.name == 'nt':
            import tomllib
            bindings = tomllib.loads((codex_home/"agents/opencode-relay.toml").read_text(encoding="utf-8"))["developer_instructions"]
            sandbox_selection = re.search(r"\$env:EXTERNAL_SUBAGENT_WINDOWS_SANDBOX = '(host|elevated)'",bindings)[1]
            assert sandbox_selection == (os.environ.get("TEST_RELAY_MODE") or "host")
            env["EXTERNAL_SUBAGENT_WINDOWS_SANDBOX"] = sandbox_selection
        (root / 'opencode.json').write_text(json.dumps({
            'model': 'fixture/' + MODEL,
            'providers': {'fixture': {
                'name': 'Local test provider', 'package': '@opencode/ai/providers/openai-compatible',
                'settings': {'baseURL': f'http://127.0.0.1:{provider.server_port}/v1', 'apiKey': 'fixture-only'},
                'models': {MODEL: {'name': 'Local fixture chat'}},
            }},
        }))
        provider.request_started = threading.Event()
        provider.pause = threading.Event()
        provider.release = threading.Event()
        server_thread = threading.Thread(target=provider.serve_forever, daemon=True)
        server_thread.start()

        def run_hook(name, session, turn, **more):
            groups = [group for group in hooks[name] if ('matcher' not in group
                      or re.search(group['matcher'], more.get('agent_type', '')))]
            field = "commandWindows" if os.name == "nt" else "command"
            commands = [hook[field] for group in groups for hook in group['hooks'] if hook.get('type') == 'command']
            assert len(commands) == 1, f'Expected one installed Relay command for {name}'
            argv = (commands[0]
                    if os.name == "nt" else shlex.split(commands[0]))
            result = subprocess.run(argv, env=env, cwd=project,
                                    input=json.dumps({'hook_event_name': name, 'session_id': session,
                                                      'turn_id': turn, 'cwd': str(project), **more}),
                                    capture_output=True, text=True, timeout=12)
            if result.returncode:
                raise RuntimeError(f'Installed {name} command failed: {result.stderr}')
            return json.loads(result.stdout)

        def new_scopes():
            session, parent_turn, child_turn, child = (str(uuid4()) for _ in range(4))
            transcript = root / (child + '.jsonl')
            records = [
                {'type': 'session_meta', 'payload': {'id': child, 'session_id': session, 'source': {
                    'subagent': {'thread_spawn': {'depth': 1, 'parent_thread_id': session,
                                                 'agent_role': role}}}}},
                {'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': child_turn,
                                                'turn_attribution': {'turn_id': child_turn,
                                                                     'parent_turn_id': parent_turn}}},
            ]
            transcript.write_text(''.join(json.dumps(record) + '\n' for record in records))
            parent = run_hook('UserPromptSubmit', session, parent_turn)
            start = run_hook('SubagentStart', session, child_turn, agent_id=child, agent_type=role,
                             transcript_path=str(transcript))
            context = start['hookSpecificOutput']['additionalContext']
            owner = re.search(r'RELAY_LIFECYCLE_OWNER_SCOPE=([\da-f-]{36})', context)[1]
            relay = re.search(r'RELAY_LIFECYCLE_RELAY_SCOPE=([\da-f-]{36})', context)[1]
            assert owner in parent['hookSpecificOutput']['additionalContext']
            return session, parent_turn, child_turn, child, owner, relay

        try:
            saved_session = None
            for mode in ('reply', 'resume', 'interrupt'):
                session, parent_turn, child_turn, child, owner, relay = new_scopes()
                provider.request_started.clear()
                observe_windows = mode == 'interrupt' and os.name == 'nt'
                if mode == 'interrupt':
                    provider.pause.set()
                baseline = windows_opencode_processes() if observe_windows else set()
                running = set()
                command = base + ['--cwd', str(project), '--name', 'opencode-cloud-verify-' + mode,
                                  '--timeout', '120', '--sandbox', 'read-only',
                                  '--owner-scope', owner, '--relay-scope', relay]
                if mode == 'resume':
                    command += ['--resume', saved_session]
                with subprocess.Popen(command, env={**env, 'CODEX_THREAD_ID': child}, cwd=project,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True) as proc:
                    proc.stdin.write('Reply to this synthetic configuration check without using tools.\n')
                    proc.stdin.close()
                    proc.stdin = None
                    try:
                        if mode == 'interrupt':
                            until = time.monotonic() + 95
                            while proc.poll() is None and time.monotonic() < until:
                                if provider.request_started.wait(0.1):
                                    if observe_windows:
                                        running = windows_opencode_processes() - baseline
                                        print(f'New OpenCode processes while the test provider is paused: {len(running)}.',
                                              flush=True)
                                        assert running, 'No new OpenCode process observed during the paused request'
                                    manifests = (json.loads(f.read_bytes()) for f in (state/"events").glob("*/*/manifest.json"))
                                    active = next(x for x in manifests if x.get("relay_scope")==relay)
                                    ref = 'worker:v1:'+active['session_id']+':'+active['run_id']
                                    response = subprocess.check_output(base+["--run-ref",ref,"--control","status","--cwd",str(project)],env=env,cwd=project,timeout=15)
                                    assert json.loads(response)["run_id"]==active["run_id"]
                                    print("Authenticated control request reached the active worker.",flush=True)
                                    run_hook('Interrupt', session, parent_turn)
                                    break
                        output, err = proc.communicate(timeout=138)
                    except BaseException:
                        proc.terminate()
                        proc.communicate(timeout=20)
                        raise
                events = [json.loads(line) for line in output.splitlines()]
                progress = next((event for event in events if event.get('status') == 'connection_verified'), {})
                if not progress or not provider.request_started.is_set():
                    if sys.platform == "win32":
                        capture = Path(os.environ["RUNNER_TEMP"]) / "cloud-skill-acceptance/synthetic-server.log"
                        if capture.exists():
                            for line in capture.read_text(errors="replace").splitlines()[-100:]:
                                line = re.sub(r"[A-Za-z0-9_-]{32,}", "[filtered]", line)
                                print("OpenCode synthetic investigation", line[:2200], flush=True)
                        dirs = [*Path(tempfile.gettempdir()).glob("opencode-worker-runtime-*"), state / "opencode"]
                        import hashlib
                        namespace = hashlib.sha256(os.path.normcase(str(state.resolve())).encode()).hexdigest()[:32]
                        dirs.append(Path(env["LOCALAPPDATA"]) / "CodexExternalSubagent/opencode" / namespace)
                        for folder in dirs:
                            if folder.exists():
                                for log in folder.rglob("*.log"):
                                    for line in log.read_text(errors="replace").splitlines()[-60:]:
                                        if re.search(r"error|denied|unsupported|fail|unavailable|cannot|not found", line, re.I):
                                            line = re.sub(r"[A-Za-z0-9_-]{32,}", "[filtered]", line)
                                            print("Synthetic OpenCode diagnostic", log.name, line[:2000], flush=True)
                    raise RuntimeError(f'OpenCode did not reach the local fixture: {output} {err}')
                assert progress.get('provider_id') == 'fixture' and progress.get('requested_model') == 'fixture/' + MODEL
                final = events[-1]
                assert final.get('cleanup_confirmed') is True, (final, err)
                print(f'Real OpenCode {progress["cli_version"]} used the loopback fixture under Codex sandbox.', flush=True)
                if mode in ('reply', 'resume'):
                    assert proc.returncode == 0 and final['type'] == 'worker.final' and final['text'] == MARKER, (events, err)
                    ref = next(event['run_ref'] for event in events if event['type'] == 'worker.started')
                    start = next(event for event in events if event['type'] == 'worker.started')
                    if mode == 'resume':
                        assert start['session_id'] == saved_session
                        print('Resumed same OpenCode session with new lifecycle scopes and run ID.', flush=True)
                    saved_session = start['session_id']
                    complete_file = root / (mode + '-result.txt')
                    replay_args = base + ['--run-ref', ref, '--events', '--event-id', str(final['seq']),
                                          '--complete', '--output-file', str(complete_file)]
                    subprocess.run(replay_args, env=env, cwd=project, check=True, capture_output=True, timeout=15)
                    assert json.loads(complete_file.read_text())["text"] == MARKER
                    ack_args = base + ['--run-ref', ref, '--acknowledge', '--through', str(final['seq']),
                                       '--sha256', final['event_sha256']]
                    ack = json.loads(subprocess.check_output(ack_args, env=env, cwd=project, timeout=15))
                    assert ack['delivered_through'] == final['seq'], ack
                    print('Relay returned the exact result, verified event readback, and acknowledged delivery.', flush=True)
                else:
                    assert proc.returncode == 1 and final['type'] == 'worker.failed' and \
                        final['reason'] == 'Codex owner interrupted', (events, err)
                    if observe_windows:
                        remaining = windows_opencode_processes() - baseline
                        print(f'New OpenCode processes after interrupt completed: {len(remaining)}.', flush=True)
                        assert running and not remaining, 'OpenCode process cleanup failed or could not be observed'
                    print('Installed Interrupt hook handling stopped the active worker and confirmed cleanup.', flush=True)
                run_hook('SubagentStop', session, child_turn, agent_id=child, agent_type=role)
                run_hook('Stop', session, parent_turn)
        finally:
            provider.release.set()
            provider.shutdown()
            server_thread.join(timeout=5)
    print('Published hooks received synthetic event and transcript input. No Desktop UI or live provider was used.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('codex-home', 'project', 'opencode', 'codex'):
        parser.add_argument('--' + option, type=lambda value: Path(value).absolute(), required=True)
    args = parser.parse_args()
    verify(args.codex_home.resolve(), args.project.resolve(), args.opencode, args.codex)
