"""Connect a real Codex Relay turn and lifecycle hooks to the installed OpenCode worker."""
import argparse
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Event, Thread
import tomllib

import cloud_host
from cloud_relay import LocalProvider, MARKER, MODEL
import role_dispatch_probe as native


SCOPES = r"RELAY_LIFECYCLE_{}_SCOPE=([a-f0-9-]{{36}})"


def exercise(codex, opencode, codex_home, project, mode):
    codex_home = codex_home.resolve(strict=True)
    project = project.resolve(strict=True)
    target = codex_home / "external-subagent"
    state = target / "state"
    worker = target / "agents" / "bin" / "opencode_worker.py"
    config = tomllib.loads((codex_home / "config.toml").read_text(encoding="utf-8"))
    assert len(config["hooks"]["state"]) == len(cloud_host.PUBLISHED_HOOKS)
    assert not (codex_home / "auth.json").exists()
    native.RETURN_MARKER = MARKER
    windows_launch_vars = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TMP", "TEMP", "TMPDIR"}
    env = {key: value for key, value in os.environ.items() if key.upper() in windows_launch_vars}
    root = codex_home.parent
    config_dir = root / "opencode-fixture"
    config_dir.mkdir(exist_ok=True)
    env.update(HOME=str(root), USERPROFILE=str(root), CODEX_HOME=str(codex_home), PYTHONUTF8="1",
               APPDATA=str(root / "AppData" / "Roaming"), LOCALAPPDATA=str(root / "AppData" / "Local"),
               OPENCODE_CONFIG_DIR=str(config_dir), XDG_CONFIG_HOME=str(root / "xdg-config"),
               EXTERNAL_SUBAGENT_OPENCODE_BIN=str(opencode.resolve(strict=True)),
               EXTERNAL_SUBAGENT_CODEX_BIN=str(codex.resolve(strict=True)),
               EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE="0")
    if os.name == 'nt':
        import tomllib
        role = tomllib.loads((codex_home/"agents/opencode-relay.toml").read_text(encoding="utf-8"))["developer_instructions"]
        sandbox_selection = re.search(r"\$env:EXTERNAL_SUBAGENT_WINDOWS_SANDBOX = '(host|elevated)'",role)[1]
        assert sandbox_selection == (os.environ.get("TEST_RELAY_MODE") or "host")
        env["EXTERNAL_SUBAGENT_WINDOWS_SANDBOX"] = sandbox_selection
    command = [sys.executable, "-B", str(worker), "--state-dir", str(state)]
    completed = Event()
    worker_failure = []

    with ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider) as provider:
        provider.request_started = Event()
        provider.pause = Event()
        provider.release = Event()
        if mode == "interrupt":
            provider.pause.set()
        threading = Thread(target=provider.serve_forever, daemon=True)
        threading.start()
        (config_dir / "opencode.json").write_text(json.dumps({
            "model": "fixture/" + MODEL,
            "providers": {"fixture": {
                "name": "Local acceptance provider",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{provider.server_port}/v1", "apiKey": "fixture-only"},
                "models": {MODEL: {"name": "Local fixture chat"}},
            }},
        }), encoding="utf-8")

        class RelayResponse(native.DispatchResponse):
            require_real_scopes = True
            probe_role = "opencode-relay"
            role_timeout = 155
            wait_ms = 60000

            def complete_child(self, request, model):
                try:
                    context = json.dumps(request["input"])
                    owner_scope = re.search(SCOPES.format("OWNER"), context)[1]
                    relay_scope = re.search(SCOPES.format("RELAY"), context)[1]
                    scopes = state / "codex-lifecycle" / "scopes"
                    child = json.loads((scopes / (relay_scope + ".json")).read_bytes())
                    assert child["owner_scope"] == owner_scope and child["agent_type"] == "opencode-relay"
                    args = ["--cwd", str(project), "--name", "opencode-cloud-real-host-" + mode,
                            "--timeout", "120", "--sandbox", "read-only",
                            "--owner-scope", owner_scope, "--relay-scope", relay_scope]
                    run_env = {**env, "CODEX_THREAD_ID": child["agent_id"]}
                    result = subprocess.run(command + args, cwd=project, env=run_env, capture_output=True,
                                            input="Return the local synthetic result.\n", text=True,
                                            encoding="utf-8", timeout=130)
                    events = [json.loads(line) for line in result.stdout.splitlines()]
                    if not events:
                        raise RuntimeError(f"Worker did not report a run: {result.stderr}")
                    first, final = events[0], events[-1]
                    assert first["owner_scope"] == owner_scope and first["relay_scope"] == relay_scope
                    if not (provider.request_started.is_set() and final.get("cleanup_confirmed")):
                        raise RuntimeError(f"Worker did not reach terminal cleanup: {events}")
                    if mode == "interrupt":
                        ending = state / "codex-lifecycle" / "ended" / (owner_scope + ".json")
                        assert json.loads(ending.read_bytes())["hook_event_name"] == "Interrupt"
                        assert final["type"] == "worker.failed" and final["reason"] == "Codex owner interrupted", final
                        assert result.returncode == 1
                    else:
                        assert result.returncode == 0 and final["type"] == "worker.final" and final["text"] == MARKER, final
                        prefix = command + ["--run-ref", first["run_ref"]]
                        saved = root / "native-relay-exact-result.json"
                        subprocess.run(prefix + ["--events", "--event-id", str(final["seq"]), "--complete",
                                       "--output-file", str(saved)], check=True, capture_output=True,
                                       cwd=project, env=run_env, timeout=20)
                        assert json.loads(saved.read_bytes())["text"] == MARKER
                        ack = subprocess.check_output(prefix + ["--acknowledge", "--through", str(final["seq"]),
                                                       "--sha256", final["event_sha256"]],
                                                      cwd=project, env=run_env, timeout=20)
                        assert json.loads(ack)["delivered_through"] == final["seq"]
                        self.respond(model, native.finish(final["text"]))
                except (AssertionError, KeyError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
                    worker_failure.append(error)
                    self.server.requests.put(error)
                    self.send_error(500)
                finally:
                    completed.set()

        class RelayServer(native.DispatchServer):
            def after_turn_started(self, message, thread, turn):
                if mode != "interrupt":
                    return
                if not provider.request_started.wait(108):
                    raise RuntimeError(f"Actual host Relay did not reach the local provider: {worker_failure}")
                message("turn/interrupt", {"threadId": thread, "turnId": turn})
                if not completed.wait(30) or worker_failure:
                    raise RuntimeError(f"Interrupted Relay did not complete cleanup: {worker_failure}")
                self.match = True
                self.requests.put(self.parent)
                print("Actual Codex turn/interrupt ended the owner scope and the real OpenCode worker cleaned up.", flush=True)

            def __exit__(self, *args):
                if mode == "interrupt":
                    self.server_close()
                    if args[0] is None:
                        assert self.match
                else:
                    super().__exit__(*args)

        role = tomllib.loads((codex_home / "agents" / "opencode-relay.toml").read_text(encoding="utf-8"))
        RelayResponse.expected = role["model"], role["model_reasoning_effort"]
        original_handler, original_server = cloud_host.LocalResponse, cloud_host.ThreadingHTTPServer
        cloud_host.LocalResponse, cloud_host.ThreadingHTTPServer = RelayResponse, RelayServer
        try:
            cloud_host.verify(codex, codex_home, project, "native")
        finally:
            cloud_host.LocalResponse, cloud_host.ThreadingHTTPServer = original_handler, original_server
            provider.release.set()
            provider.shutdown()
            threading.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("codex", "opencode", "codex_home", "project"):
        parser.add_argument(name, type=Path)
    parser.add_argument("mode", choices=("reply", "interrupt"))
    args = parser.parse_args()
    exercise(args.codex, args.opencode, args.codex_home, args.project, args.mode)
