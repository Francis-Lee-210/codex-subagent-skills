"""Credential-free app-server harness. The Responses endpoint is a local script."""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shlex
import shutil
import subprocess
from threading import Thread
import time


def approved_invocation(display, command, shells):
    """Codex displays the shell argv with POSIX escaping, even for PowerShell."""
    if display == command:
        return True
    if not display:
        return False
    try:
        argv = shlex.split(display)
    except ValueError:
        return False
    if len(argv) < 3 or Path(argv[0]) not in shells:
        return False
    if os.name != "nt":
        return argv[1:] == ["-c", command]
    flags = [flag.lower() for flag in argv[1:-1]]
    return (flags in (["-noprofile", "-command"], ["-command"], ["-noprofile", "-noninteractive", "-command"])
            and argv[-1] in (command, "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;\n" + command))


def run_host(endpoint, codex, project, env):
    endpoint.requests = Queue()
    endpoint.approved = False
    endpoint.command = None
    endpoint.child_id = None
    server_thread = Thread(target=endpoint.serve_forever, daemon=True)
    server_thread.start()
    base = f"http://127.0.0.1:{endpoint.server_port}/v1"
    args = [str(codex), "-c", 'model_provider="acceptance_local"', "-c",
            'model_providers.acceptance_local={name="Scripted local adapter", wire_api="responses", '
            'requires_openai_auth=false, request_max_retries=0, stream_max_retries=0, base_url=' +
            json.dumps(base) + "}", "-c", 'web_search="disabled"', "-c", "analytics.enabled=false",
            "-c", "features.multi_agent_v2=true", "-c", "features.subagent_thread_environments=true",
            "app-server"]
    proc = subprocess.Popen(args, cwd=project, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
    incoming = Queue()
    shells = {Path(p) for file in ("pwsh.exe", "powershell.exe") if (p := shutil.which(file, path=env["PATH"]))}
    if os.name != "nt":
        shells = {Path("/bin/zsh"), Path("/bin/bash")}

    def read():
        for line in proc.stdout:
            incoming.put(json.loads(line))
        incoming.put(None)

    def send(payload):
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()

    def message(index, method, params):
        send({"id": index, "method": method, "params": params})
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            reply = incoming.get(timeout=35)
            if reply is None:
                raise RuntimeError("app-server exited during " + method)
            if reply.get("id") == index and "method" not in reply:
                if "error" in reply:
                    raise RuntimeError("app-server rejected " + method + ": " + str(reply["error"].get("code")))
                return reply["result"]
            if "method" in reply and "id" in reply:
                raise RuntimeError("Unexpected callback during app-server initialization")
        raise TimeoutError(method)

    reader = Thread(target=read, daemon=True)
    reader.start()
    try:
        info = message(1, "initialize", {"clientInfo": {"name": "model-shell-acceptance", "version": "1"},
                                         "capabilities": {"experimentalApi": True}})
        print("Real Codex app-server, scripted Responses:", info.get("userAgent"), flush=True)
        send({"method": "initialized"})
        start = message(2, "thread/start", {"cwd": str(project), "model": "gpt-5.4", "ephemeral": False,
                                             "approvalPolicy": "on-request", "sandbox": "read-only"})
        parent_id = start["thread"]["id"]
        message(3, "turn/start", {"threadId": parent_id, "input": [{"type": "text", "text": "Synthetic dispatch."}]})
        deadline = time.monotonic() + 215
        while time.monotonic() < deadline:
            try:
                result = endpoint.requests.get_nowait()
            except Empty:
                result = None
            if isinstance(result, BaseException):
                raise result
            if result is not None:
                if result is not endpoint.parent or not endpoint.approved or not endpoint.verified:
                    raise RuntimeError("Parent result arrived without a verified shell execution")
                return
            try:
                payload = incoming.get(timeout=0.2)
            except Empty:
                continue
            if payload is None:
                raise RuntimeError("app-server exited before confirmed parent delivery")
            if "id" not in payload or "method" not in payload:
                continue
            params = payload.get("params", {})
            valid = (payload["method"] == "item/commandExecution/requestApproval"
                     and params.get("kind", "command") == "command" and not endpoint.approved
                     and endpoint.command is not None and params.get("threadId") == endpoint.child_id
                     and Path(params.get("cwd") or ".") == project
                     and approved_invocation(params.get("command"), endpoint.command, shells))
            send({"id": payload["id"], "result": {"decision": "accept" if valid else "decline"}})
            if not valid:
                raise RuntimeError("Declined nonmatching approval. " + json.dumps({
                    "method": payload["method"], "child": params.get("threadId") == endpoint.child_id,
                    "cwd": Path(params.get("cwd") or ".") == project,
                    "exact_argv": bool(endpoint.command and approved_invocation(params.get("command"),
                                                                                endpoint.command, shells))}))
            endpoint.approved = True
            print("Approved one exact command in the registered child and synthetic workspace.", flush=True)
        raise TimeoutError("Missing verified shell and parent result")
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
            else:
                proc.terminate()
            proc.wait(timeout=10)
        endpoint.shutdown()
        server_thread.join(timeout=5)
        reader.join(timeout=5)
