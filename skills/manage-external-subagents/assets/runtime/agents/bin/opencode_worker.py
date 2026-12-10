#!/usr/bin/env python3
"""Run an isolated OpenCode V2 turn; development state must be explicit."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import stat
import sys
import threading
import time
from uuid import uuid4

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import worker_runtime as runtime
from codex_lifecycle import LifecycleBinding
from model_selection import load_model_override
from opencode_connection import MODEL, OpenCodeConnection
from runtime_paths import executable_path

BACKEND = "opencode"
SANDBOX = "codex"


def sandbox_command(command, cwd, state_dir, runtime_dir, data_dir, mode, launcher=SANDBOX, *, token_path=None):
    """Confine the server and all its tools while keeping development state private."""
    fs = {":root": "read", str(runtime_dir): "write", str(data_dir): "write",
          str(state_dir / "control_tokens"): "deny", str(state_dir / "events"): "deny",
          str(state_dir / "codex-lifecycle"): "deny"}
    if os.name == "nt":
        # The native Windows backend maps explicit project paths into its
        # filesystem policy. A readable root alone need not grant directory traversal.
        fs.setdefault(str(cwd), "read")
    if mode == "workspace-write":
        fs[str(cwd)] = "write"
        for name in (".git", ".codex", ".agents", ".opencode"):
            fs[str(cwd / name)] = "read"
    values = "{" + ",".join(json.dumps(k, ensure_ascii=False) + "=" + json.dumps(v) for k, v in fs.items()) + "}"
    args = [executable_path(launcher), "sandbox", "-P", "opencode_worker", "-C", str(cwd),
            "-c", "permissions.opencode_worker.filesystem=" + values,
            "-c", "permissions.opencode_worker.network.enabled=true"]
    if os.name == "nt":
        if Path(args[0]).suffix.lower() != ".exe":
            raise ValueError("Select a native codex.exe using EXTERNAL_SUBAGENT_CODEX_BIN")
        if token_path is None or not token_path.is_file():
            raise ValueError("A live private control token is required for the Windows sandbox check")
        sandbox_backend = os.environ.get("EXTERNAL_SUBAGENT_WINDOWS_SANDBOX", "host")
        if sandbox_backend not in ("host", "elevated"):
            raise ValueError("EXTERNAL_SUBAGENT_WINDOWS_SANDBOX must be host or elevated")
        if sandbox_backend == "elevated":
            args += ["-c", 'windows.sandbox="elevated"']
        # The elevated sandbox cannot read scripts in the user's Codex home.
        # Pass only this installed, credential-free launcher source to Python.
        entry = Path(__file__).with_name("windows_opencode_entry.py").read_text(encoding="utf-8")
        args += ["--include-managed-config", "-c", "permissions.opencode_worker.network.allow_local_binding=true",
                 "--", sys.executable, "-I", "-B", "-c", entry, str(token_path), str(runtime_dir / "tmp")]
    return [*args, *command]


class Controller:
    """Local transport for OpenCode permissions, forms, steering and cancellation."""

    def __init__(self, ownership, journal, lifecycle, client, cwd, deadline, interrupted):
        self.ownership, self.journal, self.lifecycle, self.client = ownership, journal, lifecycle, client
        self.cwd, self.deadline, self.interrupted = cwd, deadline, interrupted
        self.session_id, self.run_id = journal.session_id, journal.run_id
        self.native_id = None
        self.last_input = None
        self.pending = {}
        self.responded = {}
        self.phase = "starting"
        self.stop_reason = None
        self.input_failure = None
        self.closed = False
        self.lock = threading.RLock()
        self.handlers = []
        self.token = secrets.token_hex(32)
        fd = runtime.open_private_fd(ownership.token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(self.token)
        ownership.record_handle("token", ownership.token_path)
        self.sock = socket.socket(socket.AF_INET if os.name == "nt" else socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                self.sock.bind(("127.0.0.1", 0))
                endpoint = runtime.open_private_fd(ownership.socket_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(endpoint, "w", encoding="utf-8") as handle:
                    json.dump(self.sock.getsockname()[1], handle)
            else:
                self.sock.bind(str(ownership.socket_path))
                ownership.socket_path.chmod(0o600)
            ownership.record_handle("socket", ownership.socket_path, "socket")
            self.sock.listen(8)
            self.sock.settimeout(0.25)
        except BaseException:
            self.sock.close()
            ownership.remove_handles()
            raise
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def check_stop(self):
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
            self.pending.clear()
        return self.stop_reason

    def submit(self, text, *, steering=False, name=None, resumed=False):
        with self.lock:
            if self.check_stop() or self.phase not in ("starting", "running"):
                raise ValueError("turn is stopped or finishing")
            text, redacted = runtime._redact_public(text)
            try:
                receipt = self.client.prompt(self.native_id, text, delivery="steer")
                self.last_input = receipt["id"]
            except Exception:
                self.input_failure = "OpenCode prompt submission failed; receipt is unconfirmed"
                raise
            self.phase = "running"
            runtime.emit("worker.request", name=name, steering=steering, resumed=resumed,
                         status="accepted_by_opencode", native_input_id=self.last_input,
                         text=text, sha256=runtime.digest(text), redacted=redacted)

    def update_pending(self, entries):
        with self.lock:
            if self.check_stop() or self.phase != "running":
                return
            pending = {entry["request_id"]: entry for entry in entries}
            for key, entry in pending.items():
                if key not in self.pending and key not in self.responded:
                    runtime.emit("worker.input_required", native_session_id=entry.get("session_id"),
                                 **{name: value for name, value in entry.items() if name != "session_id"})
            for key in self.pending.keys() - pending.keys():
                if key not in self.responded:
                    runtime.emit("worker.input_cancelled", request_id=key)
            self.pending = pending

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
                          "run_id": self.run_id, "pending": list(self.pending.values()),
                          "stop_reason": self.stop_reason}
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
                self.pending.clear()
                return {"status": "cancel_requested"}
            if self.phase != "running" or self.stop_reason:
                raise ValueError("OpenCode is not accepting input in this phase")
            if op == "steer":
                text = data.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("steering must contain nonempty text")
                self.submit(text, steering=True)
                return {"status": "submitted", "native_input_id": self.last_input}
            if op != "respond":
                raise ValueError("unknown control operation")
            request_id, response = data.get("request_id"), data.get("response")
            if not isinstance(request_id, str) or not isinstance(response, dict):
                raise ValueError("respond requires request ID and JSON object")
            if request_id in self.responded:
                if self.responded[request_id] != response:
                    raise ValueError("request already answered differently")
                return {"status": "already_handled"}
            entry = self.pending.get(request_id)
            if entry is None:
                raise ValueError("unknown or stale request ID")
            if entry["kind"] == "permission":
                behavior = response.get("behavior")
                if behavior not in ("allow", "deny") or set(response) - {"behavior", "message"}:
                    raise ValueError("permission answer requires behavior allow or deny")
                self.client.permission_reply(entry.get("session_id", self.native_id), request_id,
                                             "once" if behavior == "allow" else "reject",
                                             response.get("message"))
            else:
                if set(response) != {"answer"} or not isinstance(response["answer"], dict):
                    raise ValueError("question answer requires the native form answer field")
                self.client.form_reply(entry.get("session_id", self.native_id), request_id, response["answer"])
            if self.check_stop():
                raise ValueError("turn stopped while response was submitted")
            self.responded[request_id] = response
            self.pending.pop(request_id, None)
            runtime.emit("worker.input_response", request_id=request_id, kind=entry["kind"])
            return {"status": "submitted"}

    def serve(self):
        while not self.closed:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            handler = threading.Thread(target=self.serve_connection, args=(conn,), daemon=True)
            self.handlers = [thread for thread in self.handlers if thread.is_alive()]
            self.handlers.append(handler)
            handler.start()

    def serve_connection(self, conn):
        with conn:
            conn.settimeout(10)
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
        self.thread.join(timeout=1)
        for handler in self.handlers:
            handler.join(timeout=6)
        self.ownership.remove_handles()
        return not any(handler.is_alive() for handler in self.handlers)


def run_worker(name, cwd, task, *, state_dir, lifecycle, timeout=1800, sandbox="read-only",
               resume=None, client_factory=OpenCodeConnection, sandbox_launcher=SANDBOX,
               model_config=None, require_free=False):
    from opencode_connection import parse_session_state

    cwd, state_dir = Path(cwd).expanduser().resolve(), Path(state_dir).expanduser().resolve()
    if not cwd.is_dir() or sandbox not in ("read-only", "workspace-write") or not 1 <= timeout <= 3600:
        raise ValueError("existing cwd, supported sandbox and timeout between 1 and 3600 required")
    if not task.strip() or not name.startswith("opencode-") or any(ord(c) < 32 for c in name):
        raise ValueError("nonempty task and opencode- name required")
    if lifecycle.backend != BACKEND:
        raise ValueError("OpenCode requires its own lifecycle binding")
    lifecycle.validate_live()
    installed_free = os.environ.get("EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE") == "1"
    model_override = None if installed_free and model_config is None else load_model_override(BACKEND, model_config)
    if installed_free:
        if model_override not in (None, MODEL):
            raise ValueError("Installed OpenCode free-only mode conflicts with the selected model override")
        model_override, require_free = MODEL, True
    deadline = time.monotonic() + timeout
    session_id = runtime.canonical_id(resume) if resume else str(uuid4())
    runtime.ensure_private_directory(state_dir)
    ownership = runtime.SessionOwnership(state_dir, session_id, cwd, backend=BACKEND)
    journal = client = tracker = controller = record = runtime_dir = None
    handlers = {}
    failure, final_text, cleanup_ok = None, None, False
    interrupted = runtime.SignalFlag()
    previous_secrets = runtime._snapshot_secrets
    try:
        if resume:
            record = runtime.check_record(state_dir, session_id, cwd, lock=True, backend=BACKEND)
            record.seek(0)
            saved = json.load(record)
            if not isinstance(saved.get("native_session_id"), str):
                raise ValueError("OpenCode session has no compatible native session mapping")
        else:
            saved = None
            record = runtime.create_record(state_dir, session_id, cwd, "pending", backend=BACKEND)
        if os.name == "nt":
            # Codex protects its own home even from explicit writable-root
            # requests. Keep native session data under the current Windows
            # account, separated by Relay installation and session.
            import windows_runtime
            user_data = os.environ.get("LOCALAPPDATA")
            if not user_data or not Path(user_data).is_absolute():
                raise ValueError("A native Windows LOCALAPPDATA directory is required for OpenCode sessions")
            base = Path(user_data) / "CodexExternalSubagent"
            runtime.ensure_private_directory(base)
            persistent = base / "opencode"
            runtime.ensure_private_directory(persistent)
            persistent /= runtime.digest(os.path.normcase(str(state_dir)))[:32]
        else:
            persistent = state_dir / "opencode"
        runtime.ensure_private_directory(persistent)
        data_dir = persistent / session_id
        if os.name == "nt" and resume:
            data_info = windows_runtime.owned_path(data_dir, after_sandbox=True)
            if (not stat.S_ISDIR(data_info.st_mode)
                    or saved.get("native_data_directory_id") != [data_info.st_dev, data_info.st_ino]):
                raise ValueError("Windows OpenCode session data does not match its saved directory")
        elif resume:
            runtime._existing_private_directory(data_dir)
        else:
            runtime.ensure_private_directory(data_dir)
            if os.name == "nt":
                data_info = windows_runtime.owned_path(data_dir)
        runtime_dir = runtime.make_temp_runtime("opencode-worker-runtime-")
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
        client = client_factory(runtime_dir, data_dir, deadline=deadline, cwd=cwd,
                                model_override=model_override, require_free=require_free)
        runtime._snapshot_secrets = tuple(client.secret_values)
        controller = Controller(ownership, journal, lifecycle, client, cwd, deadline, interrupted)
        journal.manifest.update(timeout_seconds=timeout, configured_model=client.model,
                                model_selection=client.model_selection, model_source=client.model_source)
        runtime._write_private_json(journal.meta_path, journal.manifest)
        runtime.emit("worker.started", name=name, backend=BACKEND, model=client.model,
                     model_selection=client.model_selection, model_source=client.model_source,
                     run_ref=runtime.run_reference(journal.manifest), timeout_seconds=timeout,
                     sandbox=sandbox, **lifecycle.metadata)

        def on_spawn(proc):
            nonlocal tracker
            tracker = runtime.track_process(proc, on_change=journal.record_processes)

        def wrap_command(command):
            return sandbox_command(command, cwd, state_dir, runtime_dir, data_dir, sandbox,
                                   sandbox_launcher, token_path=ownership.token_path)

        wrapper = wrap_command if sandbox_launcher else None
        client.start(command_wrapper=wrapper, on_spawn=on_spawn, stop_requested=controller.check_stop)
        if controller.check_stop():
            raise ValueError(controller.stop_reason)
        runtime.emit("worker.progress", status="connection_verified", **client.public_metadata)
        journal.manifest.update(connection=client.public_metadata, configured_model=client.model,
                                model_selection=client.model_selection, model_source=client.model_source)
        runtime._write_private_json(journal.meta_path, journal.manifest)
        if saved:
            session = client.restore_session(saved["native_session_id"], str(cwd))
        else:
            session = client.create_session(str(cwd), name, permissions=[
                {"action": "*", "resource": "*", "effect": "ask"}])
        controller.native_id = session["id"]
        journal.manifest["native_session_id"] = session["id"]
        runtime._write_private_json(journal.meta_path, journal.manifest)
        value = saved or runtime.session_record(session_id, cwd, client.model, backend=BACKEND)
        value.update(model=client.model, native_session_id=session["id"])
        if os.name == "nt":
            value["native_data_directory_id"] = [data_info.st_dev, data_info.st_ino]
        # check_record intentionally returns a read-only locked handle. Keep that
        # lock while updating the same private record through a writable handle.
        with runtime._open_private(state_dir / (session_id + ".json"), "r+") as writable:
            writable.seek(0)
            writable.truncate()
            json.dump(value, writable)
            writable.flush()
            os.fsync(writable.fileno())
        controller.submit(task.strip(), name=name, resumed=bool(resume))
        seen_progress = set()
        while True:
            with controller.lock:
                if controller.check_stop():
                    failure = controller.stop_reason
                    break
                if controller.input_failure:
                    failure = controller.input_failure
                    break
                since = controller.last_input
            snapshot = client.snapshot(controller.native_id)
            state = parse_session_state(snapshot, since_message_id=since, expected_model=client.model_ref)
            with controller.lock:
                if controller.last_input != since:
                    continue
                controller.update_pending(state["pending"])
                for event in state["tool_progress"]:
                    key = json.dumps(event, sort_keys=True)
                    if key not in seen_progress:
                        seen_progress.add(key)
                        runtime.emit("worker.progress", native_session_id=event.get("session_id"),
                                     **{name: value for name, value in event.items() if name != "session_id"})
                if state["error"]:
                    failure = state["error"]
                    break
                if state["terminal"] and not controller.pending:
                    if controller.check_stop():
                        failure = controller.stop_reason
                    else:
                        final_text = state["final_text"]
                        if not isinstance(final_text, str):
                            failure = "OpenCode finished without a verified final answer"
                        controller.phase = "finishing"
                    break
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    except Exception as exc:
        failure = str(exc) or type(exc).__name__
    finally:
        # Each resource gets its cleanup attempt even when another one fails.
        # Keep a failed cleanup visible in the terminal event and retain the
        # ownership record when OS process death cannot be established.
        try:
            cleanup_ok = True
            actions = []
            if client is not None and client.proc is not None:
                try:
                    if controller is not None and controller.native_id:
                        client.interrupt(controller.native_id)
                except Exception:
                    pass  # Confirmed OS tree termination remains authoritative.
                if os.name == "nt":
                    actions.append(("OpenCode stdio server", client.close_stdio_server))
                actions.append(("process tree", lambda: runtime.stop_group(client.proc, tracker)))
            if tracker is not None:
                actions.append(("process tracker", tracker.close))
            if client is not None:
                actions.append(("connection handles", client.close))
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
                except FileNotFoundError:
                    pass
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
                if failure is None and final_text is not None:
                    runtime.emit("worker.final", text=final_text, sha256=runtime.digest(final_text),
                                 backend=BACKEND, cleanup_confirmed=True)
                    journal.finish("completed")
                else:
                    failure = failure or "OpenCode did not produce a final answer"
                    status = "timed_out" if failure == "timeout" else (
                        "cancelled" if "cancel" in failure.lower() or failure.startswith("Codex ") else "failed")
                    runtime.emit("worker.failed", reason=failure, cleanup_confirmed=cleanup_ok)
                    journal.finish(status)
            elif failure:
                runtime.emit("worker.failed", reason=failure)
        finally:
            try:
                if journal is not None:
                    journal.close()
            finally:
                if journal is not None:
                    runtime._deactivate_journal(journal)
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)
                runtime._snapshot_secrets = previous_secrets
    return 0 if failure is None and final_text is not None and cleanup_ok else 1


def control_client(args):
    path = runtime.socket_directory(args.state_dir) / (args.session + ".sock")
    if os.name == "nt":
        with runtime._open_private(path) as handle:
            port = json.load(handle)
        if type(port) is not int or not 0 < port <= 65535:
            raise ValueError("Invalid OpenCode control port")
        family, address = socket.AF_INET, ("127.0.0.1", port)
    else:
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("control socket must be owner-only")
        family, address = socket.AF_UNIX, str(path)
    with runtime._open_private(args.state_dir / "control_tokens" / (args.session + ".token")) as handle:
        token = handle.read()
    data = {"op": args.control, "session_id": args.session, "run_id": args.run,
            "cwd": args.cwd, "token": token, "after": args.after, "limit": args.limit}
    if args.control == "steer":
        data["text"] = sys.stdin.read()
    elif args.control == "respond":
        data.update(request_id=args.request_id, response=json.load(sys.stdin))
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
    parser.add_argument("--model-config", help="Unified models.toml override (default: project config/models.toml)")
    parser.add_argument("--require-free", action="store_true", help="Require the verified anonymous free test route")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--control", choices=("status", "poll", "steer", "respond", "cancel"))
    group.add_argument("--events", action="store_true")
    group.add_argument("--acknowledge", action="store_true")
    parser.add_argument("--run-ref")
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--event-id", type=int)
    parser.add_argument("--complete", action="store_true")
    parser.add_argument("--output-file")
    parser.add_argument("--request-id")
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
                          lifecycle=lifecycle, timeout=args.timeout, sandbox=args.sandbox, resume=args.resume,
                          model_config=args.model_config, require_free=args.require_free)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
