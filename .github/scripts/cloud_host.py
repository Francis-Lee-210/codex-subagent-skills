"""Verify what an isolated Codex app-server discovers in a cloud acceptance run."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import signal
from threading import Thread
import tomllib


PUBLISHED_SKILLS = {"setup-subagents", "configure-subagents", "manage-external-subagents"}
PUBLISHED_HOOKS = {"userPromptSubmit", "subagentStart", "subagentStop", "stop", "interrupt"}


class LocalResponse(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.put(request)
        if self.path.split("?")[0] != "/v1/responses":
            self.send_error(404)
            return
        response = {
            "id": "resp_local_acceptance",
            "object": "response",
            "created_at": 0,
            "model": request["model"],
            "status": "completed",
            "output": [],
            "usage": {"input_tokens": 1, "output_tokens": 0, "total_tokens": 1},
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for status in ("created", "completed"):
            event = "response." + status
            data = json.dumps({"type": event, "response": response})
            self.wfile.write(f"event: {event}\ndata: {data}\n\n".encode("utf-8"))
        self.wfile.write(b"data: [DONE]\n\n")


def verify(binary, codex_home, project, stage):
    binary = Path(binary).resolve(strict=True)
    codex_home = Path(codex_home).resolve(strict=True)
    project = Path(project).resolve(strict=True)
    if codex_home == Path.home() / ".codex" or (codex_home / "auth.json").exists():
        raise ValueError("A fresh credential-free Codex home is required for the probe")
    fixture_home = codex_home.parent
    # Pass only OS launch essentials and fixture paths, with no provider credentials.
    os_vars = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TMP", "TEMP", "TMPDIR"}
    env = {key: value for key, value in os.environ.items() if key.upper() in os_vars}
    env.update(
        HOME=str(fixture_home),
        USERPROFILE=str(fixture_home),
        CODEX_HOME=str(codex_home),
        XDG_CONFIG_HOME=str(fixture_home / "xdg-config"),
        XDG_CACHE_HOME=str(fixture_home / "xdg-cache"),
        XDG_DATA_HOME=str(fixture_home / "xdg-data"),
        APPDATA=str(fixture_home / "AppData" / "Roaming"),
        LOCALAPPDATA=str(fixture_home / "AppData" / "Local"),
        NO_PROXY="127.0.0.1",
    )
    for name in ("APPDATA", "LOCALAPPDATA"):
        Path(env[name]).mkdir(parents=True, exist_ok=True)

    with ThreadingHTTPServer(("127.0.0.1", 0), LocalResponse) as endpoint:
        endpoint.requests = Queue()
        worker = Thread(target=endpoint.serve_forever, daemon=True)
        worker.start()
        remote = f"http://127.0.0.1:{endpoint.server_address[1]}/v1"
        argv = [str(binary), "-c", 'model_provider="acceptance_local"',
                "-c", "model_providers.acceptance_local=" +
                '{name="Local test fixture", wire_api="responses", requires_openai_auth=false, base_url=' +
                json.dumps(remote) + "}", "-c", 'web_search="disabled"', "-c", "analytics.enabled=false",
                "-c", "features.multi_agent_v2=true",
                "app-server"]
        with (fixture_home / f"codex-{stage}-stderr.log").open("w+", encoding="utf-8") as log:
            server = subprocess.Popen(argv, cwd=project, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=log, text=True, encoding="utf-8", bufsize=1, start_new_session=os.name != "nt")
            output = Queue()

            def read_stdout():
                for line in server.stdout:
                    output.put(json.loads(line))
                output.put(None)

            reader = Thread(target=read_stdout, daemon=True)
            reader.start()
            next_id = 0

            def message(method, params=None, request=True):
                nonlocal next_id
                payload = {"method": method}
                if params is not None:
                    payload["params"] = params
                if request:
                    next_id += 1
                    payload["id"] = next_id
                server.stdin.write(json.dumps(payload) + "\n")
                server.stdin.flush()
                if request:
                    while True:
                        try:
                            result = output.get(timeout=25)
                        except Empty as error:
                            raise RuntimeError(f"Codex timed out waiting for {method}") from error
                        if result is None:
                            raise RuntimeError(f"Codex exited before completing {method}")
                        if result.get("id") == next_id:
                            if "error" in result:
                                raise RuntimeError(f"{method}: {result['error']}")
                            return result["result"]

            try:
                info = message("initialize", {"clientInfo": {"name": "skill-cloud-acceptance", "version": "0.1"},
                                              "capabilities": {"experimentalApi": True}})
                message("initialized", request=False)
                print("Codex app-server:", info.get("userAgent"), flush=True)
                listing = message("skills/list", {"cwds": [str(project)], "forceReload": True})["data"][0]
                skills = {skill["name"] for skill in listing["skills"] if skill["enabled"]}
                expected = {"setup-subagents"} if stage == "setup" else PUBLISHED_SKILLS
                if getattr(LocalResponse, "initial_text", None):
                    expected = set()  # The watch command creates a new folder outside the Skills project.
                assert skills & PUBLISHED_SKILLS == expected, {"actual": sorted(skills), "expected": sorted(expected),
                                                                "errors": listing.get("errors", [])}
                print("Codex discovered Skills:", ", ".join(sorted(expected)), flush=True)
                if stage in {"native", "relay"}:
                    roles = {
                        role.stem for folder in (codex_home / "agents", project / ".codex" / "agents")
                        for role in folder.glob("*.toml")
                        if tomllib.loads(role.read_text(encoding="utf-8")).get("name") == role.stem
                    }
                    if not roles:
                        raise RuntimeError("Expected rendered native agent definitions in Codex home or project")
                    thread = message("thread/start", {"cwd": str(project), "ephemeral": not getattr(LocalResponse,"require_real_scopes",False), "model": "gpt-5.4",
                                                     "approvalPolicy": "never", "sandbox": "read-only"})
                    turn = message("turn/start", {"threadId": thread["thread"]["id"],
                                           "input": [{"type": "text", "text": getattr(LocalResponse, "initial_text", "Synthetic host configuration check.")}]})
                    if after_turn_started := getattr(endpoint, "after_turn_started", None):
                        after_turn_started(message, thread["thread"]["id"], turn["turn"]["id"])
                    try:
                        outgoing = endpoint.requests.get(timeout=getattr(LocalResponse, "role_timeout", 25))
                    except Empty as error:
                        raise RuntimeError("The Codex thread did not reach its local test endpoint") from error
                    if isinstance(outgoing, BaseException):
                        raise outgoing
                    tools = outgoing.get("tools", [])
                    available = [tool for entry in tools for tool in entry.get("tools", [entry])]
                    spawn = [tool for tool in available if tool.get("name") in {"spawn_agent", "spawn"}]
                    assert spawn, f"No spawn tool. Offered tools: {[tool.get('name') for tool in available]}"
                    spawn_schema = json.dumps(spawn)
                    assert all(role in spawn_schema for role in roles), (roles, spawn_schema)
                    print("Codex advertised custom spawn roles:", ", ".join(sorted(roles)), flush=True)
                if stage == "relay":
                    hooks_listing = message("hooks/list", {"cwds": [str(project)]})["data"][0]
                    hooks = {
                        hook["eventName"]: hook["trustStatus"]
                        for hook in hooks_listing["hooks"] if Path(hook["sourcePath"]) == codex_home / "hooks.json"
                    }
                    assert PUBLISHED_HOOKS <= hooks.keys(), hooks_listing
                    print("Codex discovered Relay hooks and their trust state:", json.dumps(hooks), flush=True)
                    # Only the five exact hook definitions installed in this disposable runner home.
                    # This is a fixture approval for a subsequent host; the installer only writes definitions.
                    items = [h for h in hooks_listing["hooks"] if Path(h["sourcePath"]) == codex_home / "hooks.json"]
                    assert len(items) == len(PUBLISHED_HOOKS) and all(h["trustStatus"] == "untrusted" for h in items)
                    assert not (codex_home/"auth.json").exists()
                    with (codex_home/"config.toml").open("a", encoding="utf-8") as config:
                        for item in items:
                            config.write("\n[hooks.state." + json.dumps(item["key"]) + "]\ntrusted_hash = " +
                                         json.dumps(item["currentHash"]) + "\n")
            except (AssertionError, RuntimeError, OSError):
                log.seek(0)
                print("Codex probe stderr:", log.read()[-3500:], flush=True)
                raise
            finally:
                # One reader owns stdout. Closing stdin lets the CLI and its app-server exit together.
                server.stdin.close()
                try:
                    server.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(server.pid), "/T", "/F"], capture_output=True)
                    else:
                        os.killpg(server.pid, signal.SIGTERM)
                    server.wait(timeout=8)
                endpoint.shutdown()
                worker.join(timeout=5)
                reader.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("codex_home", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("stage", choices=("setup", "companions", "native", "relay"))
    args = parser.parse_args()
    verify(args.binary, args.codex_home, args.project, args.stage)
