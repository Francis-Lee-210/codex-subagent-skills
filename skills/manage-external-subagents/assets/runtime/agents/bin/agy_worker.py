#!/usr/bin/env python3
"""Run one Antigravity CLI API turn with explicit private state and lifecycle."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agy_connection import AgyConnection, MODEL
from codex_lifecycle import LifecycleBinding
from model_selection import load_model_override
from runtime_paths import executable_path
import worker_runtime as runtime

BACKEND = "agy"
SANDBOX = "codex"


def sandbox_command(command, cwd, state_dir, runtime_dir, data_dir, mode, launcher=SANDBOX, *, token_path=None):
    fs = {":root": "read", str(runtime_dir): "write", str(data_dir): "write",
          str(runtime_dir / "settings.json"): "read",
          str(state_dir / "control_tokens"): "deny", str(state_dir / "events"): "deny",
          str(state_dir / "codex-lifecycle"): "deny"}
    if os.name == "nt":
        fs[str(cwd)] = "read"
        # The host profile is replaced with AGY's private home. The Windows
        # sandbox must be able to read a CLI installed under the user's profile.
        fs[str(Path(command[0]).parent)] = "read"
    if mode == "workspace-write":
        fs[str(cwd)] = "write"
        for name in (".git", ".codex", ".agents", ".gemini"):
            fs[str(cwd / name)] = "read"
    if os.name == "nt":
        return runtime.windows_sandbox_command(command, cwd, fs, "agy_worker", launcher, token_path)
    values = "{" + ",".join(json.dumps(k, ensure_ascii=False) + "=" + json.dumps(v)
                              for k, v in fs.items()) + "}"
    return [executable_path(launcher), "sandbox", "-P", "agy_worker", "-C", str(cwd),
            "-c", "permissions.agy_worker.filesystem=" + values,
            "-c", "permissions.agy_worker.network.enabled=true", *command]


class Controller:
    """Local status, event polling and cancellation for a single headless turn."""

    def __init__(self, ownership, journal, lifecycle, cwd, deadline, interrupted):
        self.ownership, self.journal, self.lifecycle = ownership, journal, lifecycle
        self.cwd, self.deadline, self.interrupted = cwd, deadline, interrupted
        self.session_id, self.run_id = journal.session_id, journal.run_id
        self.phase, self.stop_reason, self.closed = "starting", None, False
        self.lock = threading.RLock()
        self.token = secrets.token_hex(32)
        fd = runtime.open_private_fd(ownership.token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w") as handle:
            handle.write(self.token)
        ownership.record_handle("token", ownership.token_path)
        self.sock = None
        try:
            self.sock = runtime.bind_control_socket(ownership)
            self.sock.listen(8)
            self.sock.settimeout(0.1)
        except BaseException:
            if self.sock is not None:
                self.sock.close()
            ownership.remove_handles()
            raise
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def check_stop(self):
        with self.lock:
            if self.phase == "terminal":
                return self.stop_reason
            reason = self.lifecycle.check_stop_reason()
            if reason is None and self.interrupted.is_set():
                reason = "cancelled by signal"
            if reason is None and time.monotonic() >= self.deadline:
                reason = "timeout"
            self.stop_reason = self.stop_reason or reason
            if self.stop_reason:
                self.phase = "stopping"
            return self.stop_reason

    def handle(self, data):
        if (not isinstance(data, dict) or not secrets.compare_digest(str(data.get("token", "")), self.token)
                or data.get("session_id") != self.session_id or data.get("run_id") != self.run_id
                or data.get("cwd") != str(self.cwd)):
            raise ValueError("control credential, session, run or project mismatch")
        with self.lock:
            if self.closed:
                raise ValueError("control channel is closed")
            self.check_stop()
            op = data.get("op")
            if op in ("status", "poll"):
                result = {"phase": self.phase, "status": self.phase, "session_id": self.session_id,
                          "run_id": self.run_id, "pending": [], "stop_reason": self.stop_reason}
                if op == "poll":
                    result.update(runtime.read_events(self.journal.root.parent, self.session_id, self.run_id,
                                                     after=data.get("after", 0), limit=data.get("limit", 20),
                                                     backend=BACKEND))
                return result
            if op == "cancel":
                if self.phase == "terminal":
                    return {"status": "already_finished"}
                self.stop_reason = self.stop_reason or "cancelled"
                self.phase = "stopping"
                return {"status": "cancel_requested"}
            raise ValueError("agy headless control supports status, poll and cancel only")

    def serve(self):
        while not self.closed:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1)
                try:
                    raw = conn.makefile("rb").readline(1_000_001)
                    if not raw or len(raw) > 1_000_000:
                        raise ValueError("invalid control message length")
                    reply = {"ok": True, **self.handle(json.loads(raw))}
                except (OSError, ValueError, TypeError) as exc:
                    reply = {"ok": False, "error": str(exc)}
                try:
                    conn.sendall((json.dumps(runtime._redact_public(reply)[0], ensure_ascii=False) + "\n").encode())
                except OSError:
                    pass

    def close(self):
        self.closed = True
        self.sock.close()
        self.thread.join(timeout=2)
        self.ownership.remove_handles()
        return not self.thread.is_alive()


def parse_event(line):
    """Validate the external NDJSON envelope before the worker consumes it."""
    value = json.loads(line)
    if not isinstance(value, dict) or value.get("event") not in ("init", "step_update", "result"):
        raise ValueError("unsupported agy stream-json event")
    kind = value["event"]
    payload = value.get(kind)
    if not isinstance(payload, dict):
        raise ValueError("agy event payload must be an object")
    native_id = value.get("conversation_id") if kind == "init" else payload.get("conversation_id")
    if kind == "init":
        if any(not isinstance(payload.get(key), str) for key in ("cwd", "model", "permission_mode")):
            raise ValueError("agy init requires cwd, model and permission mode")
    elif kind == "result":
        if (payload.get("status") not in ("SUCCESS", "ERROR", "CANCELED", "INTERRUPTED", "INVALID", "WAITING", "RUNNING")
                or not isinstance(payload.get("response"), str)):
            raise ValueError("agy result requires a terminal status and response text")
        if "error" in payload and not isinstance(payload["error"], str):
            raise ValueError("agy result error must be text")
        if "usage" in payload and not isinstance(payload["usage"], dict):
            raise ValueError("agy result usage must be an object")
        if "denied_actions" in payload and not isinstance(payload["denied_actions"], list):
            raise ValueError("agy result denied_actions must be a list")
    # Startup failures can precede creation of any native conversation.
    if kind != "result" or payload["status"] == "SUCCESS" or native_id not in (None, ""):
        runtime.canonical_id(native_id)
    return kind, native_id, payload


def run_worker(name, cwd, task, *, state_dir, lifecycle, timeout=1800, sandbox="read-only",
               resume=None, connection_factory=AgyConnection, sandbox_launcher=SANDBOX,
               model_config=None):
    cwd, state_dir = Path(cwd).expanduser().resolve(), Path(state_dir).expanduser().resolve()
    if not cwd.is_dir() or sandbox not in ("read-only", "workspace-write") or not 1 <= timeout <= 3600:
        raise ValueError("existing cwd, supported sandbox and timeout between 1 and 3600 required")
    if not task.strip() or not name.startswith("agy-") or any(ord(c) < 32 for c in name):
        raise ValueError("nonempty task and agy- name required")
    if lifecycle.backend != BACKEND:
        raise ValueError("agy requires its own lifecycle binding")
    lifecycle.validate_live()
    model_override = load_model_override(BACKEND, model_config)
    deadline = time.monotonic() + timeout
    session_id = runtime.canonical_id(resume) if resume else str(uuid4())
    runtime.ensure_private_directory(state_dir)
    ownership = runtime.SessionOwnership(state_dir, session_id, cwd, backend=BACKEND)
    journal = tracker = controller = record = runtime_dir = proc = None
    stream_stop = threading.Event()
    streams = []
    handlers = {}
    failure, final_text, cleanup_ok = None, None, False
    interrupted = runtime.SignalFlag()
    previous_secrets = runtime._snapshot_secrets
    try:
        if resume:
            record = runtime.check_record(state_dir, session_id, cwd, lock=True, backend=BACKEND)
            record.seek(0)
            saved = json.load(record)
            expected_native_id = runtime.canonical_id(saved.get("native_session_id"))
        else:
            record = runtime.create_record(state_dir, session_id, cwd, "pending", backend=BACKEND)
            saved, expected_native_id = None, None
        data_dir, data_id = runtime.native_data_directory(state_dir, BACKEND, session_id, saved)
        runtime_dir = runtime.make_temp_runtime("agy-worker-runtime-")
        marker = runtime_dir / "owner.json"
        runtime._write_private_json(marker, {"session_id": session_id, "backend": BACKEND})
        journal = runtime.EventJournal(state_dir, session_id, cwd, lifecycle=lifecycle, backend=BACKEND)
        runtime._activate_journal(journal)
        ownership.bind(journal, runtime_dir, marker)
        signals = (signal.SIGINT, signal.SIGTERM)
        if hasattr(signal, "SIGHUP"):
            signals += (signal.SIGHUP,)
        for sig in signals:
            handlers[sig] = signal.signal(sig, runtime.signal_flag_handler(interrupted))
        client = connection_factory(runtime_dir, data_dir, deadline=deadline, cwd=cwd,
                                    model_override=model_override)
        runtime._snapshot_secrets = tuple(client.secret_values)
        controller = Controller(ownership, journal, lifecycle, cwd, deadline, interrupted)
        journal.manifest.update(timeout_seconds=timeout, configured_model=client.model,
                                model_selection=client.model_selection, model_source=client.model_source,
                                connection=client.public_metadata)
        runtime._write_private_json(journal.meta_path, journal.manifest)
        runtime.emit("worker.started", name=name, backend=BACKEND, model=client.model,
                     model_selection=client.model_selection, model_source=client.model_source,
                     run_ref=runtime.run_reference(journal.manifest), timeout_seconds=timeout,
                     sandbox=sandbox, **lifecycle.metadata)
        task, redacted = runtime._redact_public(task)
        command = client.command(task, expected_native_id)
        if sandbox_launcher:
            command = sandbox_command(command, cwd, state_dir, runtime_dir, data_dir, sandbox,
                                      sandbox_launcher, token_path=ownership.token_path)
        if controller.check_stop():
            raise ValueError(controller.stop_reason)
        pipes = dict(cwd=cwd, env=client.env, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if os.name == "nt":
            from windows_runtime import popen_job
            proc = popen_job(command, **pipes)
        else:
            proc = subprocess.Popen(command, **pipes, start_new_session=True)
        tracker = runtime.track_process(proc, on_change=journal.record_processes)

        # Windows selectors cannot wait on subprocess pipes. Dedicated I/O
        # threads let the owner check its deadline and lifecycle throughout.
        updates = queue.Queue(maxsize=8)

        def enqueue(kind, data):
            while not stream_stop.is_set():
                try:
                    updates.put((kind, data), timeout=0.1)
                    return True
                except queue.Full:
                    continue
            return False

        def read_stream(kind, pipe):
            try:
                while (data := pipe.read1(65536)):
                    if not enqueue(kind, data):
                        return
            except OSError as exc:
                enqueue(kind, exc)
            else:
                enqueue(kind, None)

        input_bytes = (json.dumps({"event": "user", "message": {"content": task}},
                                  ensure_ascii=False) + "\n").encode()

        def send_task():
            try:
                with proc.stdin:
                    proc.stdin.write(input_bytes)
            except OSError as exc:
                enqueue("stdin", exc)
            else:
                enqueue("stdin", None)

        for target, args in ((send_task, ()), (read_stream, ("stdout", proc.stdout)),
                             (read_stream, ("stderr", proc.stderr))):
            thread = threading.Thread(target=target, args=args, daemon=True)
            thread.start()
            streams.append(thread)

        stdout_buffer = b""
        diagnostics = b""
        native_id, result = None, None
        input_error = None
        pending = {"stdin", "stdout", "stderr"}
        while pending or proc.poll() is None:
            if controller.check_stop():
                failure = controller.stop_reason
                break
            try:
                stream, data = updates.get(timeout=0.1)
            except queue.Empty:
                continue
            if stream == "stdin":
                pending.remove(stream)
                input_error = data
                if input_error is None:
                    with controller.lock:
                        if controller.phase == "starting":
                            controller.phase = "running"
                    runtime.emit("worker.request", name=name, resumed=bool(resume),
                                 status="submitted_to_agy", text=task,
                                 sha256=runtime.digest(task), redacted=redacted)
                continue
            if isinstance(data, OSError):
                raise data
            if data is None:
                pending.remove(stream)
            if stream == "stderr":
                diagnostics = (diagnostics + (data or b""))[-16384:]
                continue
            if data is None:
                lines = [stdout_buffer]
                stdout_buffer = b""
            else:
                lines = (stdout_buffer + data).split(b"\n")
                stdout_buffer = lines.pop()
            for line in lines:
                if not line.strip():
                    continue
                kind, event_native_id, payload = parse_event(line)
                if result is not None:
                    raise ValueError("agy emitted an event after its result")
                if kind == "init":
                    if native_id is not None:
                        raise ValueError("agy emitted duplicate init")
                    if expected_native_id and event_native_id != expected_native_id:
                        raise ValueError("agy resumed a different native conversation")
                    if (payload["model"] != client.model or Path(payload["cwd"]).resolve() != cwd
                            or payload["permission_mode"] != "request-review"):
                        raise ValueError("agy effective model, directory or permission mode differs from the requested connection")
                    native_id = event_native_id
                    journal.manifest["native_session_id"] = native_id
                    runtime._write_private_json(journal.meta_path, journal.manifest)
                    value = saved or runtime.session_record(session_id, cwd, client.model, backend=BACKEND)
                    value.update(model=client.model, native_session_id=native_id)
                    if data_id is not None:
                        value["native_data_directory_id"] = data_id
                    with runtime._open_private(state_dir / (session_id + ".json"), "r+") as writable:
                        writable.seek(0)
                        writable.truncate()
                        json.dump(value, writable)
                        writable.flush()
                        os.fsync(writable.fileno())
                    runtime.emit("worker.session", native_session_id=native_id, resumed=bool(resume))
                    runtime.emit("worker.progress", status="connection_verified", **client.public_metadata)
                else:
                    startup_failure = kind == "result" and payload["status"] != "SUCCESS" and native_id is None
                    if not startup_failure and (native_id is None or event_native_id != native_id):
                        raise ValueError("agy stream conversation does not match its init")
                    if kind == "step_update":
                        runtime.emit("worker.progress", native_session_id=native_id,
                                     **{key: payload[key] for key in ("step_index", "state", "step_type",
                                        "text_delta", "tool_name", "tool_info", "usage") if key in payload})
                    else:
                        result = payload
                        runtime.emit("worker.usage", usage=payload.get("usage", {}))
        if failure is None:
            if result is None:
                detail = diagnostics.decode("utf-8", errors="replace").strip()
                failure = "agy exited without a result" + (": " + detail if detail else "")
            elif result["status"] != "SUCCESS":
                failure = "agy " + result["status"] + ": " + result.get("error", "")
                if result["status"] in ("WAITING", "RUNNING"):
                    failure += " headless input or permission approval is required"
            elif input_error is not None:
                failure = "agy did not receive the full input: " + str(input_error)
            elif proc.returncode != 0:
                failure = f"agy exited with status {proc.returncode} after a SUCCESS result"
            elif not result["response"].strip():
                failure = "agy returned an empty final answer"
                if result.get("denied_actions"):
                    failure += "; headless tool permission was denied: " + json.dumps(result["denied_actions"], ensure_ascii=False)
            else:
                final_text = result["response"]
                controller.phase = "finishing"
    except Exception as exc:
        failure = str(exc) or type(exc).__name__
    finally:
        stream_stop.set()
        try:
            cleanup_ok = True
            actions = []
            if proc is not None:
                actions.append(("process tree", lambda: runtime.stop_group(proc, tracker)))
            if tracker is not None:
                actions.append(("process tracker", tracker.close))
            if proc is not None:
                def close_streams():
                    for thread in streams:
                        thread.join(timeout=1)
                    if any(thread.is_alive() for thread in streams):
                        return False
                    for pipe in (proc.stdin, proc.stdout, proc.stderr):
                        pipe.close()
                    return True
                actions.append(("CLI streams", close_streams))
            if controller is not None:
                actions.append(("control channel", controller.close))
            actions.append(("owned runtime", ownership.finish))
            actions.append(("session lock", ownership.close))
            if record is not None:
                actions.append(("session record", record.close))
            for label, close in actions:
                try:
                    if close() is False:
                        cleanup_ok = False
                        failure = failure or "cleanup_unconfirmed: " + label
                except Exception as exc:
                    cleanup_ok = False
                    failure = failure or "cleanup_unconfirmed: " + label + ": " + str(exc)
            if ownership.owner is None and runtime_dir is not None:
                try:
                    shutil.rmtree(runtime_dir)
                except OSError as exc:
                    cleanup_ok = False
                    failure = failure or "cleanup_unconfirmed: unbound runtime: " + str(exc)
            if controller is not None:
                try:
                    with controller.lock, lifecycle.commit_guard():
                        failure = controller.check_stop() or failure
                        controller.phase = "terminal"
                except (OSError, ValueError) as exc:
                    failure = failure or "Codex lifecycle commit unavailable: " + str(exc)
                    controller.phase = "terminal"
            if journal is not None:
                if failure is None and final_text is not None and cleanup_ok:
                    runtime.emit("worker.final", text=final_text, sha256=runtime.digest(final_text),
                                 backend=BACKEND, cleanup_confirmed=True)
                    journal.finish("completed")
                else:
                    failure = failure or "agy did not produce a verified final answer"
                    status = "timed_out" if failure == "timeout" else (
                        "cancelled" if "cancel" in failure.lower() or "INTERRUPTED" in failure
                        or failure.startswith("Codex ") else "failed")
                    runtime.emit("worker.failed", reason=failure, cleanup_confirmed=cleanup_ok)
                    journal.finish(status)
            elif failure:
                runtime.emit("worker.failed", reason=failure)
        finally:
            if journal is not None:
                journal.close()
                runtime._deactivate_journal(journal)
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
            runtime._snapshot_secrets = previous_secrets
    return 0 if failure is None and final_text is not None and cleanup_ok else 1


def control_client(args):
    path = runtime.socket_directory(args.state_dir) / (args.session + ".sock")
    family, address = runtime.control_address(path)
    with runtime._open_private(args.state_dir / "control_tokens" / (args.session + ".token")) as handle:
        token = handle.read()
    data = {"op": args.control, "session_id": args.session, "run_id": args.run,
            "cwd": args.cwd, "token": token, "after": args.after, "limit": args.limit}
    with socket.socket(family, socket.SOCK_STREAM) as conn:
        conn.settimeout(15)
        conn.connect(address)
        conn.sendall((json.dumps(data) + "\n").encode())
        reply = json.loads(conn.makefile("r", encoding="utf-8").readline())
    print(json.dumps(reply, ensure_ascii=False))
    return 0 if reply.get("ok") else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--state-dir", type=lambda p: Path(p).expanduser().resolve(), required=True)
    parser.add_argument("--name")
    parser.add_argument("--cwd")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--sandbox", choices=("read-only", "workspace-write"), default="read-only")
    parser.add_argument("--owner-scope")
    parser.add_argument("--relay-scope")
    parser.add_argument("--resume")
    parser.add_argument("--model-config")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--control", choices=("status", "poll", "cancel"))
    group.add_argument("--events", action="store_true")
    group.add_argument("--acknowledge", action="store_true")
    parser.add_argument("--run-ref")
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--event-id", type=int)
    parser.add_argument("--complete", action="store_true")
    parser.add_argument("--output-file")
    parser.add_argument("--through", type=int)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    try:
        if args.control or args.events or args.acknowledge:
            if not args.run_ref:
                parser.error("control, events and acknowledgement require --run-ref")
            args.session, args.run, args.cwd = runtime.resolve_run_reference(
                args.state_dir, args.run_ref, cwd=args.cwd, backend=BACKEND)
            if args.control:
                return control_client(args)
            if args.events:
                result = runtime.read_events(args.state_dir, args.session, args.run,
                                             after=args.after, limit=args.limit, event_id=args.event_id,
                                             complete=args.complete, output_file=args.output_file,
                                             backend=BACKEND)
            else:
                if args.through is None or not args.sha256:
                    parser.error("acknowledgement requires --through and --sha256")
                result = runtime.acknowledge_events(args.state_dir, args.session, args.run,
                                                   args.through, args.sha256, backend=BACKEND)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.run_ref or not all((args.name, args.cwd, args.owner_scope, args.relay_scope)):
            parser.error("worker requires --name, --cwd, --owner-scope and --relay-scope")
        lifecycle = LifecycleBinding(args.state_dir, args.owner_scope, args.relay_scope, backend=BACKEND)
        return run_worker(args.name, args.cwd, sys.stdin.read(), state_dir=args.state_dir,
                          lifecycle=lifecycle, timeout=args.timeout, sandbox=args.sandbox,
                          resume=args.resume, model_config=args.model_config)
    except (OSError, ValueError) as exc:
        print(json.dumps(runtime._redact_public({"ok": False, "error": str(exc)})[0]), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
