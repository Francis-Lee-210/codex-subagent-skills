#!/usr/bin/env python3
"""Run Claude Code under the real Codex sandbox with a loopback Messages API.

Only synthetic tasks, settings, credentials, lifecycle bindings and workspaces
are used. This checks the CLI transport and authenticated cancel, not desktop Stop.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

KEY = "synthetic-claude-loopback-key"
MODEL = "claude-sonnet-4-6"
FIRST = "FIRST fixture request 测试"
SECOND = "SECOND fixture request"
CANCEL = "CANCEL fixture request"
ANSWER = "CLAUDE_NATIVE_OK ✓"
UPDATE = "CLAUDE_NATIVE_RESUMED"
FILE_TEXT = "fixture write 验收\n"


class MessagesFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        path = urlsplit(self.path).path
        self.server.routes.append(path)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("x-api-key") != KEY:
            self.send_error(403)
            return
        if path == "/v1/messages/count_tokens":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"input_tokens":9}')
            return
        if path != "/v1/messages":
            self.send_error(404)
            return
        messages = json.dumps(body["messages"], ensure_ascii=False)
        main = body["model"] == MODEL and any(s in messages for s in (FIRST, SECOND, CANCEL))
        if main and CANCEL in messages:
            self.server.waiting.set()
            self.server.finished.wait(self.server.timeout_seconds + 15)
            return
        if main and SECOND in messages:
            self.server.resumed = FIRST in messages and ANSWER in messages
            block = {"type": "text", "text": UPDATE}
        elif main and FIRST in messages:
            result = next((item for message in reversed(body["messages"])
                           for item in message.get("content", []) if isinstance(item, dict) and
                           item.get("type") == "tool_result" and item.get("tool_use_id") == "toolu_native_fixture"), None)
            if result:
                if result.get("is_error"):
                    self.server.tool_error = str(result.get("content", ""))[:600].replace(KEY, "[redacted]")
                self.server.saw_result = True
                block = {"type": "text", "text": ANSWER}
            else:
                block = {"type": "tool_use", "id": "toolu_native_fixture", "name": "Write",
                         "input": self.server.write_input}
        else:
            # Local CLI metadata requests (for example, a title) get no tools.
            block = {"type": "text", "text": "Synthetic fixture"}
        tool = block["type"] == "tool_use"
        stop = "tool_use" if tool else "end_turn"
        message = {"id": "msg_" + uuid4().hex, "type": "message", "role": "assistant",
                   "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None,
                   "usage": {"input_tokens": 9, "output_tokens": 1}}
        self.send_response(200)
        if body.get("stream"):
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            start = {**block, "input": {}} if tool else {"type": "text", "text": ""}
            delta = ({"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                     if tool else {"type": "text_delta", "text": block["text"]})
            for event in ({"type": "message_start", "message": message},
                          {"type": "content_block_start", "index": 0, "content_block": start},
                          {"type": "content_block_delta", "index": 0, "delta": delta},
                          {"type": "content_block_stop", "index": 0},
                          {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                           "usage": {"output_tokens": 4}},
                          {"type": "message_stop"}):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        else:
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({**message, "content": [block], "stop_reason": stop}).encode())


def diagnose_startup(root, cwd, state, env):
    """Reproduce startup only, without changing the worker's stderr privacy rules."""
    import claude_worker as worker
    import worker_runtime as runtime
    import windows_runtime

    # Use only the test's allow-listed environment and synthetic loopback key.
    assert env["ANTHROPIC_API_KEY"] == KEY and urlsplit(env["ANTHROPIC_BASE_URL"]).hostname == "127.0.0.1"
    session = str(uuid4())
    temp = root / "startup-probe"
    runtime.ensure_private_directory(temp)
    token = state / "control_tokens" / (session + ".probe")
    runtime._write_private_json(token, {"probe": True})
    with patch.dict(os.environ, env, clear=True):
        snapshot = worker.resolve_connection(cwd, model_override=MODEL)
        settings = snapshot.write_settings(temp)
        data, _ = runtime.native_data_directory(state, worker.BACKEND, session, None)
        child = snapshot.child_environment(env)
        child.update(CLAUDE_CONFIG_DIR=str(data), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
                     CLAUDE_CODE_TMPDIR=str(temp), CLAUDE_CODE_SDK_READS_SESSION_STATE="1")
        argv = worker.claude_command("claude-native-test", "workspace-write", session, False,
                                     env["EXTERNAL_SUBAGENT_CLAUDE_BIN"],
                                     connection=snapshot, settings_path=settings)
        # Inspect only expected inputs inside the same elevated sandbox. Never
        # log the environment, control token, settings contents or model input.
        probe = r"""
import json,os,shutil,sys,subprocess
from pathlib import Path
info={"git":shutil.which("git.exe"),"bash":shutil.which("bash.exe"),"pwsh":shutil.which("pwsh.exe"),
      "git_bash":os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"),
      "has_key":bool(os.environ.get("ANTHROPIC_API_KEY")),
      "cwd":os.getcwd(), "stdin":os.fstat(0).st_mode}
for key, path in (("cli",sys.argv[1]), ("settings",sys.argv[sys.argv.index("--settings")+1])):
    if key == "settings" and path.startswith("{"):
        info[key] = "inline JSON" if isinstance(json.loads(path), dict) else "invalid"
        continue
    try:
        with open(path,"rb") as file:
            file.read(1)
        info[key]="readable"
    except OSError as e:
        info[key]=str(e)
for name in ("CLAUDE_CONFIG_DIR","TEMP","TMP","CLAUDE_CODE_TMPDIR"):
    try:
        path=Path(os.environ[name]) / "startup-access-check"
        with path.open("xb"):
            pass
        path.unlink()
        info[name]=str(path.parent)
    except (OSError,KeyError) as e:
        info[name]=str(e)
print(json.dumps(info),file=sys.stderr,flush=True)
sys.exit(subprocess.run(sys.argv[1:]).returncode)
"""
        command = worker.sandbox_command([sys.executable, "-I", "-B", "-c", probe, *argv], cwd, state,
                                         temp, "workspace-write", env["EXTERNAL_SUBAGENT_CODEX_BIN"],
                                         data_dir=data, token_path=token)
        proc = windows_runtime.popen_job(command, cwd=cwd, env=child, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        handshake = {"type": "control_request", "request_id": "probe",
                     "request": {"subtype": "initialize", "hooks": {"PreToolUse": [
                         {"matcher": ".*", "hookCallbackIds": ["claude_policy"], "timeout": 60}]}}}
        try:
            try:
                out, err = proc.communicate((json.dumps(handshake) + "\n").encode(), timeout=30)
            except subprocess.TimeoutExpired:
                runtime.stop_group(proc)
                out, err = proc.communicate(timeout=5)
            print(json.dumps({"startup_probe_exit": proc.returncode,
                              "sandbox_stderr": err.decode("utf-8", "replace")[-4000:].replace(KEY, "[redacted]"),
                              "stdout_prefix": out.decode("utf-8", "replace")[:300].replace(KEY, "[redacted]")}),
                  flush=True)
        finally:
            runtime.stop_group(proc)
            token.unlink(missing_ok=True)


def verify(root, server, args):
    sys.path.insert(0, str(args.bin_dir))
    import worker_runtime as runtime
    from codex_lifecycle import ScopeRegistry
    from runtime_paths import executable_path

    state, cwd, home = root / "state", root / "workspace 验收", root / "claude"
    for directory in (cwd, home, root / "codex", root / "data"):
        directory.mkdir()
    for name in ("projects", "sessions", "file-history", "session-env", "shell-snapshots",
                 "tasks", "telemetry", "cache"):
        (home / name).mkdir()
    runtime.ensure_private_directory(state)
    registry = ScopeRegistry(state, create=True)
    server.write_input = {"file_path": str(cwd / "allowed.txt"), "content": FILE_TEXT}
    endpoint = f"http://127.0.0.1:{server.server_port}"
    config = root / "models.toml"
    config.write_text(f'[claude-code]\nmodel = "{MODEL}"\n', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "HOME", "USER", "USERPROFILE", "USERNAME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP",
        "SYSTEMROOT", "COMSPEC", "PATHEXT", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
        "WINDIR", "SYSTEMDRIVE", "PROCESSOR_ARCHITECTURE", "APPDATA", "PSMODULEPATH",
        "CLAUDE_CODE_GIT_BASH_PATH"}}
    env.update(EXTERNAL_SUBAGENT_CLAUDE_CONNECTION="direct", ANTHROPIC_BASE_URL=endpoint,
               ANTHROPIC_API_KEY=KEY, CLAUDE_CONFIG_DIR=str(home), CODEX_HOME=str(root / "codex"),
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1",
               EXTERNAL_SUBAGENT_WINDOWS_SANDBOX=args.windows_sandbox, LOCALAPPDATA=str(root / "data"),
               EXTERNAL_SUBAGENT_CLAUDE_BIN=str(args.claude or executable_path("claude")),
               EXTERNAL_SUBAGENT_CODEX_BIN=str(args.codex or executable_path("codex")))
    worker = [sys.executable, "-X", "utf8", "-B", str(args.bin_dir / "claude_worker.py")]
    shared = ["--state-dir", str(state)]
    project = ["--cwd", str(cwd), "--model-config", str(config)]

    def call(*params, data=None):
        result = subprocess.run([*worker, *params], input=data, capture_output=True,
                                cwd=cwd, env=env, encoding="utf-8", timeout=20)
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr)[-1000:].replace(KEY, "[redacted]"))
        return json.loads(result.stdout)

    def run(task, resume=None):
        owner_id, turn, relay_turn, agent = (str(uuid4()) for _ in range(4))
        owner = registry.register("owner", owner_id, turn, str(cwd))
        relay = registry.register("relay", owner_id, relay_turn, str(cwd), agent, "claude-relay", owner_scope=owner)
        env["CODEX_THREAD_ID"] = agent
        check = call("--connection-check", *project)
        assert check["provider_id"] == "direct-api" and check["endpoint"] == endpoint
        assert KEY not in json.dumps(check)
        command = [*worker, *shared, *project, "--launch", "--name", "claude-native-test",
                   "--expect-provider-id", "direct-api", "--expect-endpoint", endpoint,
                   "--sandbox", "workspace-write" if task == FIRST else "read-only",
                   "--owner-scope", owner, "--relay-scope", relay, "--timeout", str(args.timeout)]
        if resume:
            command.extend(["--resume", resume])
        output = root / (agent + ".log")
        approved = cancelled = False
        started = time.monotonic()
        with output.open("wb") as sink, subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=sink, stderr=sink, env=env, cwd=cwd) as proc:
            proc.stdin.write(task.encode("utf-8"))
            proc.stdin.close()
            try:
                while proc.poll() is None:
                    if time.monotonic() > started + args.timeout + 15:
                        raise TimeoutError("Claude worker exceeded shutdown allowance")
                    lines = output.read_bytes().split(b"\n")[:-1]
                    for line in lines:
                        event = json.loads(line)
                        if event["type"] == "worker.started":
                            ref = event["run_ref"]
                        if event["type"] == "worker.input_required" and not approved:
                            if (task != FIRST or event["tool_name"] != "Write" or
                                    event["input"] != server.write_input):
                                raise ValueError("Unexpected tool or edit outside the authorized fixture")
                            reply = call(*shared, "--run-ref", ref, "--control", "respond",
                                         "--request-id", event["request_id"], data='{"behavior":"allow"}')
                            assert reply["status"] == "submitted"
                            approved = True
                        if event["type"] == "worker.session" and task == CANCEL and not cancelled and server.waiting.is_set():
                            assert call(*shared, "--run-ref", ref, "--control", "poll")["phase"] == "running"
                            assert call(*shared, "--run-ref", ref, "--control", "cancel")["status"] == "cancel_requested"
                            cancelled = True
                    time.sleep(0.1)
            finally:
                if proc.poll() is None:
                    registry.end("owner", owner_id, turn, "Interrupt")
                    proc.wait(timeout=20)
        text = output.read_text(encoding="utf-8")
        assert KEY not in text, "synthetic API credential exposed"
        events = [json.loads(line) for line in text.splitlines()]
        terminal = events[-1]
        if terminal["type"] != ("worker.failed" if task == CANCEL else "worker.final"):
            print(json.dumps({"events": [{k: e[k] for k in ("type", "seq", "status", "exit_code", "reason")
                                         if k in e} for e in events[-20:]], "api_paths": server.routes}), flush=True)
            if os.name == "nt" and terminal.get("reason") == "missing Claude init":
                diagnose_startup(root, cwd, state, env)
            raise RuntimeError(f"Unexpected terminal event: {terminal}")
        ref = next(item["run_ref"] for item in events if item["type"] == "worker.started")
        session, run_id, _ = runtime.resolve_run_reference(state, ref)
        manifest_path = runtime._run_path(state, session, run_id) / "manifest.json"
        with runtime._open_private(manifest_path) as handle:
            manifest = json.load(handle)
        assert manifest["status"] == ("cancelled" if task == CANCEL else "completed")
        assert manifest["cleanup_confirmed"] and runtime._owned_tree_confirmed_dead(manifest)
        assert not Path(manifest["owned_runtime"]["path"]).exists()
        assert not (runtime.socket_directory(state) / (session + ".sock")).exists()
        assert not (state / "control_tokens" / (session + ".token")).exists()
        assert not (state / "control_tokens" / (session + ".owner.json")).exists()
        packet = call(*shared, "--run-ref", ref, "--events", "--event-id", str(terminal["seq"]), "--complete")
        assert packet["verified"] and packet["event"] == terminal
        if task == CANCEL:
            assert cancelled and proc.returncode == 1 and terminal["reason"] == "cancelled", terminal
        else:
            assert proc.returncode == 0 and terminal["text"] == (ANSWER if task == FIRST else UPDATE), terminal
            if task == FIRST:
                if not approved or not server.saw_result or server.tool_error:
                    raise AssertionError({"approved": approved, "saw_result": server.saw_result,
                                          "tool_error": server.tool_error,
                                          "file_created": (cwd / "allowed.txt").is_file(),
                                          "progress": [(e["type"], e.get("status"), e.get("tool"))
                                                       for e in events if e["type"] in (
                                                           "worker.progress", "worker.input_required")]})
                assert (cwd / "allowed.txt").read_text(encoding="utf-8") == FILE_TEXT
            else:
                assert resume == session and server.resumed, "Claude did not restore native history"
            receipt = call(*shared, "--run-ref", ref, "--acknowledge", "--through", str(terminal["seq"]),
                           "--sha256", terminal["event_sha256"])
            assert receipt["delivered_through"] == terminal["seq"]
        print(json.dumps({"case": task.split()[0], "passed": True, "cli": manifest.get("cli_version"),
                          "sandbox": args.windows_sandbox if os.name == "nt" else "macOS",
                          "verified": True, "ack": task != CANCEL, "cleanup": True}), flush=True)
        return session

    session = run(FIRST)
    run(SECOND, resume=session)
    run(CANCEL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, default=Path(__file__).resolve().parents[1] / "bin")
    parser.add_argument("--claude", type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--codex", type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--windows-sandbox", choices=("host", "elevated"), default="elevated")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    args.bin_dir = args.bin_dir.resolve(strict=True)
    # On hosted Windows runners, place the test project on the checkout
    # volume. Claude checks each workspace ancestor before authorizing Write,
    # and the native sandbox restricts the original user's AppData tree.
    temp_parent = os.environ.get("RUNNER_TEMP") if os.name == "nt" else None
    with tempfile.TemporaryDirectory(prefix="claude-native-", dir=temp_parent) as tmp, ThreadingHTTPServer(
            ("127.0.0.1", 0), MessagesFixture) as server:
        server.waiting, server.finished = threading.Event(), threading.Event()
        server.timeout_seconds = args.timeout
        server.routes = []
        server.tool_error = None
        server.resumed = server.saw_result = False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            verify(Path(tmp).resolve(), server, args)
        finally:
            server.finished.set()
            server.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    main()
