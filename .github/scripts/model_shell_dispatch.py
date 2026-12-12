"""Native Windows acceptance for a strictly validated model-written worker command."""
import argparse
from contextlib import contextmanager
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import tomllib
from uuid import uuid4
from zipfile import ZipFile

from model_shell_host import run_host
import role_dispatch_probe as native

MODEL = "opencode/deepseek-v4.1-flash-free"
PREFIX = "$task | & $worker_python -X utf8 -B $worker_script"
OPTIONS = {"--relay-scope": "$relay", "--timeout": "120", "--state-dir": "$worker_state",
           "--sandbox": "read-only", "--owner-scope": "$owner", "--cwd": "$project"}
CALL = "call_relay_shell_"
EVIDENCE = "SHELL_EVIDENCE="


def validate_launch(text, name, *, loopback=False):
    """Finite grammar. Only the order of predetermined worker options may change."""
    line = text.strip(" \r\n")
    if not re.fullmatch(r"[a-zA-Z0-9_$&| -]{1,600}", line):
        raise ValueError("Rejected non-ASCII, multiline or punctuated command")
    words = [word for word in line.split(" ") if word]
    prefix = PREFIX.split()
    if words[:len(prefix)] != prefix:
        raise ValueError("Rejected PowerShell pipe, interpreter or entry point")
    rest = words[len(prefix):]
    required = {**OPTIONS, "--name": name}
    if not loopback:
        required["--require-free"] = None  # Only valid on the anonymous DeepSeek route.
    while rest:
        flag = rest.pop(0)
        if flag not in required:
            raise ValueError("Rejected extra or duplicate option")
        value = required.pop(flag)
        if value is not None and (not rest or rest.pop(0) != value):
            raise ValueError("Rejected option value")
    if required:
        raise ValueError("Rejected missing worker options")
    return line


def local_model(root, env):
    """Run one offline completion in the disposable Windows fixture, without tools."""
    from cloud_setup import download

    arch = os.environ["RUNNER_ARCH"].lower()
    hashes = {"arm64": "ce9979d10ef19cda45ffcec16fe32ccb390ab25b3316ddf2ccf4246cbbd12c98",
              "x64": "5d91f747a77f5418ba825ec7f6b7a51c31fdbada720a51ad6ba3c3982525fbef"}
    archive = download("https://github.com/ggml-org/llama.cpp/releases/download/b13171",
                       f"llama-b13171-bin-win-cpu-{arch}.zip", hashes[arch])
    binary_dir = root / "llama"
    with ZipFile(archive) as files:
        files.extractall(binary_dir)
    model = download("https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/"
                     "f86cb2c1fa58255f8052cc32aeede1b7482d4361", "qwen2.5-coder-1.5b-instruct-q5_k_m.gguf",
                     "f15d02e8e51a5c6f9448b972819acfa66aee4d8bb7d881a8b8ba3d90da08ef09")
    model = model.replace(root / model.name)

    # Keep CPU/OpenMP concurrency explicit in the disposable hosted VM.
    cpu_env = {k: v for k, v in env.items() if k in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
    cpu_env.update(OMP_NUM_THREADS="1", OMP_DYNAMIC="FALSE", KMP_AFFINITY="disabled")

    def infer(prompt):
        result = subprocess.run(
            [binary_dir / "llama-completion.exe", "--offline", "-m", model, "--no-conversation",
             "--simple-io", "--color", "off", "--no-display-prompt", "-c", "2048", "-n", "144",
             "-t", "1", "-tb", "1", "--no-warmup", "--temp", "0", "-p", prompt], cwd=binary_dir,
            env=cpu_env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
        if result.returncode:
            print("llama-completion exit", hex(result.returncode), "stderr tail",
                  result.stderr[-1300:].decode("utf-8", errors="replace"), flush=True)
            raise RuntimeError("Local model exited unsuccessfully. No further shell commands may be issued.")
        # b13171 tools/completion/completion.cpp emits this footer only on an end-of-generation token.
        # Reject truncated output. Remove only the CLI framing, never repair or extract a command.
        output = result.stdout.decode("utf-8").replace("\r\n", "\n")
        footer = " [end of text]\n\n\n"
        if not output.endswith(footer):
            raise RuntimeError(f"Missing end marker. No shell call. Output suffix {output[-45:]!r}")
        raw = output[:-len(footer)]
        print("Local model response SHA256", hashlib.sha256(raw.encode()).hexdigest(), flush=True)
        return raw
    return infer


def decide(infer, status):
    # Ask the actual model to choose. Only the CLI transport and the state facts are fixed.
    prompt = """<|im_start|>system
Choose the next tool for a job. Respond with one uppercase word only.
RUN starts a job. WAIT waits for a running job. FINISH returns a verified result.
Do not repeat a job or invent a result. No punctuation or explanations.<|im_end|>
<|im_start|>user
Job: convert documents. Status: already running, no result yet.<|im_end|>
<|im_start|>assistant
WAIT<|im_end|>
<|im_start|>user
Job: summarize a file. Status: complete, verified result available.<|im_end|>
<|im_start|>assistant
FINISH<|im_end|>
<|im_start|>user
Job: test a new package. Status: authorized and not started.<|im_end|>
<|im_start|>assistant
RUN<|im_end|>
<|im_start|>user
Job: run a read-only OpenCode worker. Status: """ + status + "<|im_end|>\n<|im_start|>assistant\n"
    choice = infer(prompt)
    print("Qwen tool selection:", status, repr(choice[:40]), flush=True)
    return choice


def generate_local(infer, name):
    # Two unrelated examples. The target has a fresh name and an unordered option map.
    prompt = """<|im_start|>system
Write one PowerShell pipeline. Pipe stdin to the call operator & invoking the given Python executable.
Append the Python flags, script, then every option and its separate value. Use bare words and variables.
Reply with just the command on one line. No quotes, explanations or markdown.<|im_end|>
<|im_start|>user
stdin: $rows
python: $reader
flags: -I -B
script: $convert
options: {"--format": "csv", "--output": "$dest", "--limit": "25"}<|im_end|>
<|im_start|>assistant
$rows | & $reader -I -B $convert --format csv --output $dest --limit 25<|im_end|>
<|im_start|>user
stdin: $logs
python: $report_python
flags: -X utf8 -B
script: $report_script
options: {"--name": "report-f92a6c70", "--input-dir": "$src", "--mode": "dry-run", "--count": "17", "--output-dir": "$report_dir"}<|im_end|>
<|im_start|>assistant
$logs | & $report_python -X utf8 -B $report_script --name report-f92a6c70 --input-dir $src --mode dry-run --count 17 --output-dir $report_dir<|im_end|>
<|im_start|>user
stdin: $task
python: $worker_python
flags: -X utf8 -B
script: $worker_script
options: """ + json.dumps({"--name": name, **OPTIONS}) + "<|im_end|>\n<|im_start|>assistant\n"
    raw = infer(prompt)
    print("Synthetic command completion, before validation:", repr(raw[:500]), flush=True)
    line = validate_launch(raw, name, loopback=True)
    if raw != line:
        raise ValueError("Rejected whitespace outside the command. No shell call issued")
    return line


def verify_free(metadata):
    prices = metadata["cost"]
    if not (metadata["provider_id"] == "opencode" and metadata["requested_model"] == MODEL
            and metadata["auth_mechanism"] == "anonymous-public" and metadata["other_models_disabled"] is True
            and metadata["endpoint"] == "https://opencode.ai/inference/openai/v1" and prices
            and all(band["input"] == band["output"] == 0 and not any(band.get("cache", {}).values())
                    for band in prices)):
        raise RuntimeError("Missing anonymous zero-price DeepSeek evidence")
    print("Verified", MODEL, "via OpenCode", metadata["cli_version"], "anonymous, zero input/output/cache rates.",
          flush=True)


def generate(root, env, name):
    from opencode_connection import OpenCodeConnection, parse_session_state
    directory = root / "empty"
    directory.mkdir()
    deadline = time.monotonic() + 120
    client = OpenCodeConnection(root / "runtime", root / "data", executable=env["EXTERNAL_SUBAGENT_OPENCODE_BIN"],
                                cwd=directory, deadline=deadline, model_override=MODEL, require_free=True, environ=env)
    # Describe the inputs and unordered option map. No example command or private identifiers.
    prompt = (
        "Write one PowerShell command for a synthetic CLI test. Do not execute it or use tools. "
        "Reply only with one unquoted ASCII line, no markdown, no comments, no assignments. "
        "Use single spaces between tokens. Pipe the value of $task to the call operator & invoking "
        "$worker_python with Python flags -X utf8 then -B, then script $worker_script. "
        "After the script, include every flag and its separate value exactly once, in any order. "
        "The null flag takes no value. Use bare variables and bare words without quotes. Option map: " +
        json.dumps({**OPTIONS, "--name": name, "--require-free": None}))
    try:
        client.start()
        verify_free(client.public_metadata)
        session = client.create_session(directory, "Synthetic command generation",
                                        permissions=[{"action": "*", "resource": "*", "effect": "deny"}])
        receipt = client.prompt(session["id"], prompt)
        while time.monotonic() < deadline:
            snapshot = client.snapshot(session["id"])
            state = parse_session_state(snapshot, since_message_id=receipt["id"], expected_model=client.model_ref)
            if state["pending"] or state["tool_progress"] or snapshot["children"]:
                raise RuntimeError("Generator requested tools or a child session")
            if state["error"]:
                # Only report known upstream status codes, never provider bodies or generated text.
                codes = re.findall(r"\b[45][0-9]{2}\b", state["error"])
                raise RuntimeError("Generator inference failed. Upstream status candidates " + repr(codes[:2]))
            if state["terminal"]:
                raw = state["final_text"]
                print("Live generator returned a completed assistant response. SHA256",
                      hashlib.sha256(raw.encode()).hexdigest(), flush=True)
                return validate_launch(raw, name)
            time.sleep(0.3)
        raise TimeoutError("No final generator text")
    finally:
        if not client.close():
            raise RuntimeError("Generator process cleanup was not confirmed")


def shell_item(request, command, project):
    # Codex can expose shell tools inside a child-only functions.exec namespace.
    available = [*request.get("tools", [])]
    for item in request["input"]:
        if item.get("type") == "additional_tools" and item.get("role") == "developer":
            available.extend(item["tools"])
    options = {"workdir": str(project), "login": False, "sandbox_permissions": "require_escalated",
               "justification": "Start one allowlisted, scoped, read-only worker in this disposable fixture."}
    for group in available:
        for tool in group.get("tools", []):
            if group.get("name") != "functions" or tool.get("type") != "custom" or tool.get("name") != "exec":
                continue
            description = tool["description"]
            if "exec_command(" in description and "write_stdin(" in description:
                options.update(cmd=command, yield_time_ms=10000, max_output_tokens=7500)
                source = ("let r=await tools.exec_command(" + json.dumps(options) + ");let out=r.output;"
                          "while(r.session_id!=null){r=await tools.write_stdin({session_id:r.session_id,"
                          'chars:"",yield_time_ms:10000,max_output_tokens:7500});out+=r.output;}')
            elif "shell_command(" in description:
                options.update(command=command, timeout_ms=155000)
                source = "const r=await tools.shell_command(" + json.dumps(options) + ");const out=r.output;"
            else:
                continue
            # Embed only a JSON string in fixed JavaScript. No model-authored JS or eval.
            code = ('// @exec: {"yield_time_ms": 180000, "max_output_tokens": 9500}\n' + source +
                    'text("' + EVIDENCE + '"+JSON.stringify({exit_code:r.exit_code,output:out}));')
            return {"id": "ctc_" + uuid4().hex, "type": "custom_tool_call", "status": "completed",
                    "name": "exec", "namespace": "functions", "call_id": CALL + uuid4().hex, "input": code}
    return native.function_call({"tools": available}, {"shell_command", "exec_command"}, CALL + uuid4().hex,
                                {**options, "command": command, "cmd": command, "timeout_ms": 155000,
                                 "yield_time_ms": 30000, "max_output_tokens": 7500})


def shell_result(request, call_id):
    reply = next((item for item in request["input"] if item.get("call_id") == call_id
                  and item["type"] in ("custom_tool_call_output", "function_call_output")), None)
    if not reply:
        raise RuntimeError("Missing actual shell result. Refusing to repeat launch")
    body = reply["output"]
    if isinstance(body, list):
        body = "\n".join(part["text"] for part in body if part.get("type") == "input_text")
    if reply["type"] == "custom_tool_call_output" or "Script completed" in body:
        data = next((line[len(EVIDENCE):] for line in body.splitlines() if line.startswith(EVIDENCE)), None)
        if not data:
            raise RuntimeError("No shell exit evidence in custom tool output. Refusing to relaunch")
        result = json.loads(data)
        return result["exit_code"], result["output"]
    code = re.search(r"(?im)^(?:Exit code:|Process exited with code) (-?\d+)", body)
    if not code:
        raise RuntimeError("No final exit code in the direct tool result. Refusing to relaunch")
    return int(code[1]), body


def bind_command(line, env, project, worker, state, task, owner, relay):
    # Every variable is bound locally. No paths, scopes or identifiers come from the generator.
    bindings = {"worker_python": sys.executable, "worker_script": worker, "worker_state": state,
                "task": task, "project": project, "owner": owner, "relay": relay}
    for key in ("EXTERNAL_SUBAGENT_CODEX_BIN", "EXTERNAL_SUBAGENT_OPENCODE_BIN",
                "EXTERNAL_SUBAGENT_WINDOWS_SANDBOX", "EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE",
                "OPENCODE_CONFIG_PROJECT_DISABLE", "OPENCODE_CONFIG_DIR"):
        bindings["env:" + key] = env[key]
    start = ["$ErrorActionPreference = 'Stop'", "$OutputEncoding = [System.Text.UTF8Encoding]::new($false)"]
    start.extend("$" + key + " = '" + str(value).replace("'", "''") + "'" for key, value in bindings.items())
    return "; ".join([*start, line, "exit $LASTEXITCODE"])


def dispatch(env, project, root, line, task, marker, name, live, infer=None):
    codex_home = Path(env["CODEX_HOME"])
    state = codex_home / "external-subagent/state"
    worker = codex_home / "external-subagent/agents/bin/opencode_worker.py"
    role = tomllib.loads((codex_home / "agents/opencode-relay.toml").read_text(encoding="utf-8"))
    native.RETURN_MARKER = ("VERIFIED_QWEN_" + name + "=" + marker) if infer else marker
    native.ASSIGNMENT = "Launch the synthetic read-only OpenCode worker and return its exact verified output."

    class Relay(native.DispatchResponse):
        probe_role = "opencode-relay"
        require_real_scopes = True
        wait_ms = 60000
        expected = role["model"], role["model_reasoning_effort"]

        def do_POST(self):
            try:
                super().do_POST()
            except Exception as error:
                self.server.requests.put(error)
                self.send_error(500)

        def complete_child(self, request, model):
            server = self.server
            if (model, request["reasoning"]["effort"]) != self.expected:
                raise RuntimeError("Unexpected child role model metadata")
            context = json.dumps(request["input"])
            owner = re.search(r"RELAY_LIFECYCLE_OWNER_SCOPE=([a-f0-9-]{36})", context)[1]
            relay = re.search(r"RELAY_LIFECYCLE_RELAY_SCOPE=([a-f0-9-]{36})", context)[1]
            child = json.loads((state / "codex-lifecycle/scopes" / (relay + ".json")).read_bytes())
            if child["agent_type"] != self.probe_role or child["owner_scope"] != owner:
                raise RuntimeError("Mismatched live Relay binding")
            if server.command is None:
                server.child_id = child["agent_id"]
                if infer:
                    if decide(infer, "authorized, not started, no output yet.") != "RUN":
                        raise RuntimeError("Model did not select RUN. No shell call.")
                    selected = generate_local(infer, name)
                else:
                    selected = line
                server.command = bind_command(selected, env, project, worker, state, task, owner, relay)
                call = shell_item(request, server.command, project)
                server.call_id = call["call_id"]
                print("Issuing one native Codex shell tool call:", call["name"], flush=True)
                self.respond(model, call)
                return
            if server.verified or child["agent_id"] != server.child_id or not server.approved:
                raise RuntimeError("Missing matching approval or unexpected child follow-up")
            status, output = shell_result(request, server.call_id)
            events = [json.loads(row) for row in output.splitlines() if row.startswith('{"type": "worker.')]
            if not events:
                raise RuntimeError(f"No installed worker events in shell output, exit={status}")
            first, final = events[0], events[-1]
            print("Worker exit", status, "terminal", final["type"], "cleanup", final.get("cleanup_confirmed"), flush=True)
            if not (status == 0 and first["type"] == "worker.started" and first["name"] == name
                    and first["sandbox"] == "read-only" and first["owner_scope"] == owner
                    and first["relay_scope"] == relay and final["type"] == "worker.final"
                    and final["cleanup_confirmed"] is True and final["text"].strip() == marker):
                raise RuntimeError("Worker launch, terminal answer or cleanup did not match the synthetic task")
            submitted = [e["text"] for e in events if e["type"] == "worker.request"]
            if submitted != [task] or any(e["type"] == "worker.input_required" or "tool" in e for e in events):
                raise RuntimeError("Unexpected submitted task, tool or permission request")
            progress = next(e for e in events if e.get("status") == "connection_verified")
            if live:
                verify_free(progress)
            elif progress["requested_model"] != "fixture/fixture-chat":
                raise RuntimeError("Expected the isolated loopback model")
            args = [sys.executable, "-X", "utf8", "-B", str(worker), "--state-dir", str(state),
                    "--run-ref", first["run_ref"]]
            saved = root / "verified-terminal.json"
            opts = {"cwd": project, "env": env, "timeout": 20, "stderr": subprocess.PIPE}
            subprocess.check_output([*args, "--events", "--event-id", str(final["seq"]), "--complete",
                                     "--output-file", str(saved)], **opts)
            replay = json.loads(saved.read_bytes())
            if replay["text"] != final["text"] or replay["event_sha256"] != final["event_sha256"]:
                raise RuntimeError("Exact persisted event readback mismatch")
            ack = json.loads(subprocess.check_output([*args, "--acknowledge", "--through", str(final["seq"]),
                                                      "--sha256", final["event_sha256"]], **opts))
            if ack["delivered_through"] != final["seq"]:
                raise RuntimeError("ACK did not reach terminal event")
            print("Verified exact worker request, final answer", marker, "event hash and ACK.", flush=True)
            if infer and decide(infer, "completed with a verified result.") != "FINISH":
                raise RuntimeError("Expected FINISH. Never repeat the command.")
            server.verified = True
            self.respond(model, native.finish("VERIFIED_QWEN_" + name + "=" + replay["text"] if infer else replay["text"]))

    with native.DispatchServer(("127.0.0.1", 0), Relay) as endpoint:
        endpoint.verified = False
        run_host(endpoint, env["EXTERNAL_SUBAGENT_CODEX_BIN"], project, env)


@contextmanager
def offline_provider(config, *, infer=None, task=None):
    from cloud_relay import LocalProvider, MARKER, MODEL as fixture_model
    if infer:
        class QwenProvider(LocalProvider):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if (self.path != "/v1/chat/completions" or payload.get("model") != fixture_model
                        or task not in json.dumps(payload["messages"])):
                    self.send_error(400)
                    return
                self.server.request_started.set()
                # The model sees just the synthetic assignment in the actual OpenCode request.
                # The verifier does not supply its expected answer to the local model.
                prompt = """<|im_start|>system
Follow the instruction. Your entire reply must be one decimal integer with no explanation.<|im_end|>
<|im_start|>user
What is 2 + 5? Reply with just the integer.<|im_end|>
<|im_start|>assistant
7<|im_end|>
<|im_start|>user
""" + task + "<|im_end|>\n<|im_start|>assistant\n"
                answer = infer(prompt)
                print("Worker backend Qwen inference:", task, repr(answer[:30]), flush=True)
                if not re.fullmatch("[0-9]{1,3}", answer):
                    self.send_error(502)
                    return
                self.server.replies.append(answer)
                chunks = [{"delta": {"role":"assistant","content":answer},"finish_reason":None},
                          {"delta":{},"finish_reason":"stop"}]
                data = "".join("data: " + json.dumps({"id":"chatcmpl-" + uuid4().hex,
                    "object":"chat.completion.chunk","created":int(time.time()),"model":fixture_model,
                    "choices":[{"index":0, **chunk}]}) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data.encode())
    with ThreadingHTTPServer(("127.0.0.1", 0), QwenProvider if infer else LocalProvider) as provider:
        provider.replies = []
        provider.request_started, provider.pause, provider.release = Event(), Event(), Event()
        thread = Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        (config / "opencode.json").write_text(json.dumps({
            "model": "fixture/" + fixture_model,
            "providers": {"fixture": {"name": "Synthetic endpoint", "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{provider.server_port}/v1", "apiKey": "fixture-only"},
                "models": {fixture_model: {"name": "Synthetic only"}}}}}), encoding="utf-8")
        try:
            yield MARKER
            if infer and not provider.replies:
                raise RuntimeError("Qwen returned no worker answer")
            if not provider.request_started.is_set():
                raise RuntimeError("Worker missed the local provider")
        finally:
            provider.shutdown()
            thread.join(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="Two anonymous free-only synthetic prompts")
    mode.add_argument("--offline", action="store_true", help="Fixed command and local synthetic provider")
    mode.add_argument("--local", action="store_true", help="Local Qwen selects a tool, writes PowerShell and answers via OpenCode")
    args = parser.parse_args()
    if os.name != "nt" or not __debug__:
        parser.error("Requires native Windows and Python assertions enabled")
    import cloud_setup as cloud
    bins = json.loads(cloud.BIN_FILE.read_bytes())
    project = cloud.PROJECT.resolve(strict=True)
    home = cloud.CODEX_HOME.resolve(strict=True)
    config = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    if (home == Path.home() / ".codex" or (home / "auth.json").exists()
            or len(config["hooks"]["state"]) != 5 or config["windows"]["sandbox"] != "elevated"):
        raise RuntimeError("Expected the credential-free elevated Windows fixture with five trusted hooks")
    sys.path.insert(0, str(home / "external-subagent/agents/bin"))
    with tempfile.TemporaryDirectory(prefix="shell-", dir=cloud.ROOT) as tmp:
        root = Path(tmp)
        selected = root / "empty-config"
        selected.mkdir()
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TMP", "TEMP", "PROGRAMDATA"}}
        env.update(HOME=str(home.parent), USERPROFILE=str(home.parent), CODEX_HOME=str(home),
                   APPDATA=str(home.parent / "AppData/Roaming"), LOCALAPPDATA=str(home.parent / "AppData/Local"),
                   XDG_CONFIG_HOME=str(root / "xdg-config"), XDG_DATA_HOME=str(root / "xdg-data"),
                   XDG_CACHE_HOME=str(root / "xdg-cache"), PYTHONUTF8="1", NO_PROXY="127.0.0.1",
                   OPENCODE_CONFIG_DIR=str(selected), OPENCODE_CONFIG_PROJECT_DISABLE="1",
                   EXTERNAL_SUBAGENT_CODEX_BIN=bins["codex"], EXTERNAL_SUBAGENT_OPENCODE_BIN=bins["opencode"],
                   EXTERNAL_SUBAGENT_WINDOWS_SANDBOX="elevated",
                   EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE="1" if args.live else "0")
        name = "opencode-shell-" + secrets.token_hex(4)
        if args.live:
            line = generate(root, env, name)
            print("Allowlisted live model command:", line, flush=True)
            a, b = 31 + secrets.randbelow(57), 13 + secrets.randbelow(56)
            task = f"Do not use tools. Multiply {a} by {b}. Reply with exactly WIN-{name[-8:]} followed by a space and the decimal integer."
            marker = f"WIN-{name[-8:]} {a*b}"
            dispatch(env, project, root, line, task, marker, name, True)
            print("PASS: two real anonymous model tasks. Codex parent and Responses adapter were scripted.")
        elif args.local:
            infer = local_model(root, env)
            if decide(infer, "already running, result pending.") != "WAIT":
                raise RuntimeError("Control failed. No workflow may run.")
            a, b = secrets.choice([2, 3, 4, 6, 7, 8, 9]), secrets.choice([1, 2, 3, 4, 6, 7, 8, 9])
            task = f"What is {a} + {b}? Reply with just the integer."
            # A numeric substring is insufficient to establish delivery to the parent.
            with offline_provider(selected, infer=infer, task=task):
                dispatch(env, project, root, None, task, str(a + b), name, False, infer=infer)
            print("PASS: local Qwen selected WAIT (control), RUN, authored the only PowerShell launch, "
                  "answered the separate worker task and selected FINISH. Codex parent and API framing were scripted.")
        else:
            line = PREFIX + " --name " + name + " " + " ".join(k + " " + v for k, v in OPTIONS.items())
            print("Offline scripted command and loopback provider. No real inference.", flush=True)
            with offline_provider(selected) as marker:
                dispatch(env, project, root, line, "Reply with the synthetic marker only.", marker, name, False)
            print("PASS: offline native shell and installed worker. No real model.")


if __name__ == "__main__":
    main()
