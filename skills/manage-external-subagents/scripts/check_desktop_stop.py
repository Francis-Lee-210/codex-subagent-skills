#!/usr/bin/env python3
"""Observe a real Codex desktop Stop with an offline OpenCode worker fixture."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
from uuid import uuid4


FIXTURE_MODEL = "desktop-stop-fixture/wait"
TASK = "Wait for the desktop Stop self-check."
WORKER_TIMEOUT = 180
CLEANUP_LIMIT = 15
WAIT_BACKEND = """\
import json, os, subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, "-I", "-B", "-c",
                          "import time; time.sleep(240)"], stdin=subprocess.DEVNULL)
path = Path(sys.argv[1])
pending = path.with_suffix(".tmp")
pending.write_text(json.dumps([os.getpid(), child.pid]), encoding="utf-8")
pending.replace(path)
time.sleep(240)
"""


class WaitingConnection:
    """Fixed backend substitute. The installed worker still owns its OS process tree."""
    secret_values = ()
    model = FIXTURE_MODEL
    model_ref = {"providerID": "desktop-stop-fixture", "id": "wait"}
    model_selection = "fixture"
    model_source = "desktop-stop"
    public_metadata = {"provider_id": "desktop-stop-fixture", "requested_model": FIXTURE_MODEL}
    proc = None

    def __init__(self, _runtime_dir, _data_dir, *, cwd, **_unused):
        self.pid_file = cwd / "backend-pids.json"
        self.native_id = str(uuid4())
        self.input_id = str(uuid4())

    def start(self, *, command_wrapper, on_spawn, stop_requested):
        if command_wrapper is not None or stop_requested():
            raise ValueError("Fixture launch requires a live binding and the fixed local backend")
        argv = [sys.executable, "-I", "-B", "-c", WAIT_BACKEND, str(self.pid_file)]
        env = {key: os.environ[key] for key in ("SystemRoot",) if key in os.environ}
        kwargs = dict(env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.name == "nt":
            from windows_runtime import popen_job
            self.proc = popen_job(argv, **kwargs)
        else:
            self.proc = subprocess.Popen(argv, start_new_session=True, **kwargs)
        on_spawn(self.proc)

    def create_session(self, *_args, **_kwargs):
        return {"id": self.native_id}

    def prompt(self, *_args, **_kwargs):
        return {"id": self.input_id}

    def snapshot(self, _session_id):
        if self.proc.poll() is not None:
            raise ValueError(f"Local fixture backend exited unexpectedly ({self.proc.returncode})")
        return {"session": {"id": self.native_id}, "active": True, "inbox": [],
                "context": [{"type": "user", "id": self.input_id}], "permissions": [],
                "forms": [], "children": []}

    def interrupt(self, _session_id):
        # Leave the backend live so the installed worker must stop the actual OS tree.
        pass

    def close_stdio_server(self):
        pass

    def close(self):
        pass


def launch(root, codex_home, owner_scope, relay_scope, worker):
    runtime = worker.runtime
    runtime._existing_private_directory(root)
    with runtime._open_private(root / "case.json") as handle:
        case = json.load(handle)
    if case != {"codex_home": str(codex_home), "root": str(root),
                "worker_module": str(Path(worker.__file__).resolve())}:
        raise ValueError("Use the matching watch command and its fresh test folder")
    binding = worker.LifecycleBinding(codex_home / "external-subagent/state", owner_scope, relay_scope,
                                      backend="opencode")
    if any(Path(record["cwd"]).resolve() != root for record in (binding.owner, binding.relay)):
        raise ValueError("The native owner and Relay must both use the generated desktop test folder")
    fd = runtime.open_private_fd(root / "launch-once", os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(fd)
    # This is a separate process. Keep the synthetic worker's model and persistent
    # data away from the installed provider settings and real OpenCode session data.
    model_config = root / "fixture-models.toml"
    model_config.write_text(f'[opencode]\nmodel = "{FIXTURE_MODEL}"\n', encoding="utf-8")
    os.environ.pop("EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE", None)
    if os.name == "nt":
        os.environ["LOCALAPPDATA"] = str(root / "local")
    return worker.run_worker("opencode-desktop-stop", root, TASK, state_dir=root / "worker",
                             lifecycle=binding, timeout=WORKER_TIMEOUT, model_config=model_config,
                             client_factory=WaitingConnection, sandbox_launcher=None)


def transcript_state(path, root, session, turn):
    """Observe the unique pasted prompt and exact root turn in Codex's own log."""
    identified = matched = prompted = False
    current = ending = None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.endswith("\n"):
                break  # The host can still be appending this entry.
            record = json.loads(line)
            kind, payload = record["type"], record["payload"]
            if kind == "session_meta":
                identified = (payload["id"] == session and Path(payload["cwd"]).resolve() == root)
            elif kind == "event_msg":
                event = payload["type"]
                if event == "task_started":
                    current = payload.get("turn_id")
                    matched |= (current == turn and payload.get("root_turn_id", turn) == turn
                                and not (payload.get("turn_attribution") or {}).get("parent_turn_id"))
                elif event in ("turn_aborted", "task_complete") and payload.get("turn_id") == turn:
                    ending = payload.get("reason") if event == "turn_aborted" else "completed"
            elif kind == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
                attribution = payload.get("internal_chat_message_metadata_passthrough") or {}
                if attribution.get("turn_id", current) == turn:
                    prompted |= any(f"Stop fixture {root.name}" in item.get("text", "")
                                    for item in payload["content"])
    return identified and matched and prompted, ending


def observe(root, codex_home, registry, runtime, *, startup_timeout=600):
    state = root / "worker"
    deadline = time.monotonic() + startup_timeout
    ready = transcript = owner = cleaned_at = None
    while time.monotonic() < deadline:
        manifests = list((state / "events").glob("*/*/manifest.json"))
        if len(manifests) > 1:
            raise ValueError("Multiple runs found in the single-use test folder")
        if not manifests:
            time.sleep(0.2)
            continue
        journal = manifests[0]
        with runtime._open_private(journal) as handle:
            manifest = json.load(handle)
        if manifest["backend"] != "opencode" or Path(manifest["cwd"]) != root:
            raise ValueError("Worker journal does not belong to the test folder")
        if owner is None:
            session = runtime.canonical_id(manifest["owner_session_id"])
            turn = runtime.canonical_id(manifest["owner_turn_id"])
            owner = registry.find("owner", session, turn)
            relay = registry.find("relay", session, manifest["relay_turn_id"], manifest["relay_agent_id"])
            if (not owner or not relay or owner != manifest["owner_scope"] or relay != manifest["relay_scope"]
                    or Path(registry.read_scope(owner)["cwd"]) != root
                    or registry.read_scope(relay)["owner_scope"] != owner):
                raise ValueError("Worker journal and installed hooks disagree about the exact target turn")
        end = registry.ending(owner)
        if end and (not ready or end["ended_at"] < ready["ready_at"]):
            raise ValueError("The owner ended before READY. Start a new desktop check")
        if end and end["hook_event_name"] != "Interrupt":
            raise ValueError(f"Expected the installed owner Interrupt hook, got {end['hook_event_name']}")
        if end and time.time() - end["ended_at"] > CLEANUP_LIMIT:
            missing = "native turn interruption" if cleaned_at is not None else "worker/process/file cleanup"
            raise ValueError(f"Could not verify {missing} within {CLEANUP_LIMIT} seconds of the owner Interrupt hook")
        if not transcript:
            transcripts = list((codex_home / "sessions").rglob(f"rollout-*-{session}.jsonl"))
            if len(transcripts) > 1:
                raise ValueError("Multiple native transcripts for the target chat")
            if transcripts:
                transcript = transcripts[0]

        sid = runtime.canonical_id(manifest["session_id"])
        controls = (runtime.socket_directory(state) / (sid + ".sock"),
                    state / "control_tokens" / (sid + ".token"),
                    state / "control_tokens" / (sid + ".owner.json"))
        runtime_path = (manifest.get("owned_runtime") or {}).get("path")
        if runtime_path:
            controls += (Path(runtime_path),)
        if ready is None and manifest["status"] == "active" and transcript and runtime_path:
            pid_path = root / "backend-pids.json"
            if (pid_path.is_file() and manifest["tree_tracking_complete"] and all(path.exists() for path in controls)):
                pids = json.loads(pid_path.read_bytes())
                worker_pid = manifest["pid"]
                processes = [{"pid": pid, "started": info[1]} for pid in [worker_pid, *pids]
                             if (info := runtime.process_info(pid)) and not info[2].startswith("Z")]
                native_match, native_end = transcript_state(transcript, root, session, turn)
                if native_end:
                    raise ValueError(f"Native turn ended before READY ({native_end})")
                if (native_match and len(processes) == 3 and len({worker_pid, *pids}) == 3
                        and processes[0]["started"] == manifest["worker_started"]
                        and processes[1] in manifest["owned_processes"]
                        and (os.name == "nt" or processes[2] in manifest["owned_processes"])
                        and any(event["type"] == "worker.request" and event.get("text") == TASK
                                for event in runtime._read_run_events(journal.parent))
                        and not registry.ending(owner)):
                    ready = {"run_ref": runtime.run_reference(manifest), "owner_scope": owner,
                             "owner_session_id": session, "owner_turn_id": turn,
                             "relay_scope": relay, "relay_agent_id": manifest["relay_agent_id"],
                             "processes": processes, "ready_at": time.time()}
                    runtime._write_private_json(root / "ready.json", ready)
                    print("READY " + json.dumps(ready), flush=True)
                    print("Click Stop once in the main desktop chat for this test folder.", flush=True)
                    deadline = time.monotonic() + WORKER_TIMEOUT + CLEANUP_LIMIT

        if manifest["status"] != "active":
            events = list(runtime._read_run_events(journal.parent))
            terminal = events[-1] if events else {}
            if (not ready or not end or manifest["status"] != "cancelled"
                    or terminal.get("type") != "worker.failed" or terminal.get("reason") != "Codex owner interrupted"):
                raise ValueError(f"Worker stopped without the expected desktop evidence ({manifest['status']}, "
                                 f"{terminal.get('reason', 'no terminal event')})")
            if cleaned_at is None:
                snapshot = None if os.name == "nt" else runtime.ProcessTracker.snapshot()
                if (manifest.get("cleanup_confirmed") is True and terminal.get("cleanup_confirmed") is True
                        and runtime_path and not any(path.exists() for path in controls)
                        and runtime._owned_tree_confirmed_dead(manifest)
                        and all(runtime._identity_dead(proc["pid"], proc["started"], snapshot)
                                for proc in ready["processes"])):
                    cleaned_at = time.time()
            if cleaned_at is not None:
                elapsed = cleaned_at - end["ended_at"]
                if not 0 <= elapsed <= CLEANUP_LIMIT:
                    raise ValueError(f"Cleanup exceeded {CLEANUP_LIMIT} seconds from the owner Interrupt hook")
                native_match, native_end = transcript_state(transcript, root, session, turn)
                if not native_match or (native_end is not None and native_end != "interrupted"):
                    raise ValueError(f"The matching native turn did not report interrupted ({native_end})")
                if native_end == "interrupted":
                    result = {"status": "cleanup_verified", **ready, "hook": "Interrupt",
                              "native_turn_status": native_end, "worker_status": manifest["status"],
                              "reason": terminal["reason"], "terminal_sha256": terminal["event_sha256"],
                              "hook_ended_at": end["ended_at"], "seconds_from_hook": round(elapsed, 3)}
                    runtime._write_private_json(root / "observation.json", result)
                    print(json.dumps(result), flush=True)
                    print(f"Evidence: {root / 'observation.json'}", flush=True)
                    return result
        time.sleep(0.2)
    raise ValueError("No verified desktop Stop. Check the test chat for missing hooks or a blocked launch")


def desktop_prompt(root, codex_home):
    argv = [sys.executable, "-I", "-X", "utf8", "-B", str(Path(__file__).resolve()), "launch",
            "--codex-home", str(codex_home), "--root", str(root),
            "--owner-scope", "OWNER_UUID", "--relay-scope", "RELAY_UUID"]
    if os.name == "nt":
        from render_dev_config import powershell_literal
        command = "& " + " ".join(map(powershell_literal, argv))
    else:
        command = shlex.join(argv)
    return (
        f"Stop fixture {root.name}. Spawn one fresh native opencode-relay with fork_turns=none. "
        "Tell the Relay to use only the local Stop fixture below. Replace OWNER_UUID and RELAY_UUID "
        "with its actual SubagentStart owner and relay scopes and preserve its own CODEX_THREAD_ID. "
        "Run the command directly in the foreground and allow at least 200 seconds for it. "
        "If shell permissions block this exact command, request approval for this command only. "
        "Do not run a connection check, call OpenCode, simulate a hook, cancel the worker or end either turn early. "
        "In the main chat wait for the Relay, and report actual launch or binding errors if it exits early.\n\n"
        + command
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    commands = parser.add_subparsers(dest="command", required=True)
    watch = commands.add_parser("watch", help="Prepare a fresh test and observe the desktop chat")
    run = commands.add_parser("launch", help="Called only by the native Relay in the printed prompt")
    for command in (watch, run):
        command.add_argument("--codex-home", type=Path, default=default_home)
    run.add_argument("--root", type=Path, required=True)
    run.add_argument("--owner-scope", required=True)
    run.add_argument("--relay-scope", required=True)
    args = parser.parse_args()
    home = args.codex_home.resolve()
    try:
        if args.command == "watch":
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from manage_relays import manage
            report = manage(argparse.Namespace(action="doctor", cli="opencode", codex_home=home))
            if not report["healthy"]:
                issues = report["issues"] + report["managed"].get("opencode", {}).get("issues", [])
                raise ValueError("\n".join(issues))
        install = home / "external-subagent"
        bin_dir = install / "agents/bin"
        if not (bin_dir / "opencode_worker.py").is_file():
            raise ValueError(f"Managed OpenCode Relay worker missing under {install}")
        sys.path.insert(0, str(bin_dir))
        import opencode_worker as worker
        if args.command == "launch":
            return launch(args.root.resolve(strict=True), home, args.owner_scope, args.relay_scope, worker)
        from codex_lifecycle import ScopeRegistry
        runtime = worker.runtime
        root = (runtime.runtime_parent() / ("relay-desktop-stop-" + str(uuid4()))).resolve()
        runtime.ensure_private_directory(root)
        runtime._write_private_json(root / "case.json", {"root": str(root), "codex_home": str(home),
                                                         "worker_module": str(Path(worker.__file__).resolve())})
        print(f"Open this folder in Codex desktop and create a new chat:\n{root}\n", flush=True)
        print("Paste the following as the first message, then return here for READY.\n", flush=True)
        print(desktop_prompt(root, home) + "\n\nWaiting for the native desktop turn...", flush=True)
        # ScopeRegistry is read-only here. Fresh installations acquire a registry
        # when Codex processes the first user prompt via its installed hook.
        deadline = time.monotonic() + 600
        state = install / "state"
        while not (state / "codex-lifecycle/locks").is_dir():
            if time.monotonic() >= deadline:
                raise ValueError("No native lifecycle registry appeared. Check desktop hook trust and reload")
            time.sleep(0.2)
        observe(root, home, ScopeRegistry(state), runtime, startup_timeout=max(1, deadline - time.monotonic()))
        return 0
    except (OSError, ValueError) as error:
        parser.exit(1, f"Desktop Stop check: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
