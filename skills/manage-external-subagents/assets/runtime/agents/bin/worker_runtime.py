#!/usr/bin/env python3
"""Shared private journals, session ownership and process cleanup for CLI workers.

The default backend preserves the imported Claude API. New executors must pass
an explicit backend; old records without backend metadata belong only to Claude.
CLI messages, permissions, prompts and launch arguments remain in each worker.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import tempfile
import time
from uuid import UUID, uuid4

from runtime_paths import executable_path, state_directory

if os.name == "nt":
    import windows_runtime
    from windows_runtime import lock_fd, open_private_fd
else:
    import fcntl

    def lock_fd(fd, unlock=False):
        fcntl.flock(fd, fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB)

    def open_private_fd(path, flags, mode=0o600):
        return os.open(path, flags | os.O_NOFOLLOW, mode)

_emit_lock = threading.Lock()
_active_journal = None
_stdout_available = True
_snapshot_secrets = ()
EVENT_RETENTION_SECONDS = 30 * 24 * 60 * 60
EVENT_CAP_BYTES = 200 * 1024 * 1024
DELIVERY_GRACE_SECONDS = 10 * 60
_SECRET_FIELD = re.compile(r"^(?:authorization|proxy-authorization|x-api-key|api[_-]?key|"
                           r"token|access[_-]?token|auth[_-]?token|bearer[_-]?token|password|"
                           r"client[_-]?secret|secret|credential|credentials|"
                           r"private[_-]?key|secret[_-]?key)$", re.IGNORECASE)
_SECRET_VALUE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{8,}|\bsk-[A-Za-z0-9_-]{16,}")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?P<key>[A-Za-z0-9_-]+)"
    r"(?P<quote>[\"']?)"
    r"(?P<space>\s*)(?P<separator>[:=])(?P<after>\s*)"
    r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s,;]+)")


def _sensitive_assignment_key(key):
    parts = tuple(part for part in re.split(r"[_-]+", key.lower()) if part)
    if not parts:
        return False
    if parts[-1] in {"authorization", "token", "secret", "credential", "credentials", "password"}:
        return True
    return (parts[-1:] in (("apikey",),) or
            parts[-2:] in (("api", "key"), ("access", "token"), ("auth", "token"),
                           ("bearer", "token"), ("client", "secret"),
                           ("private", "key"), ("secret", "key")) or
            parts[-3:] == ("secret", "access", "key"))


def _redact_public(value):
    """Keep known credentials out of user-visible records and stdout."""
    if isinstance(value, dict):
        result, changed = {}, False
        for key, item in value.items():
            if _SECRET_FIELD.fullmatch(str(key)):
                result[key] = "[REDACTED]"
                changed = True
            else:
                result[key], item_changed = _redact_public(item)
                changed |= item_changed
        return result, changed
    if isinstance(value, list):
        items = [_redact_public(item) for item in value]
        return [item for item, _ in items], any(changed for _, changed in items)
    if isinstance(value, str):
        result = value
        for key, secret in os.environ.items():
            if re.search(r"(?:TOKEN|KEY|SECRET|PASSWORD|CREDENTIAL)", key, re.IGNORECASE) and len(secret) >= 12:
                result = result.replace(secret, "[REDACTED]")
        for secret in _snapshot_secrets:
            if secret:
                result = result.replace(secret, "[REDACTED]")
        result = _SECRET_VALUE.sub("[REDACTED]", result)
        def redact_assignment(match):
            if not _sensitive_assignment_key(match.group("key")):
                return match.group(0)
            value = match.group("value")
            quote = value[0] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else ""
            return (match.group("key") + match.group("quote") + match.group("space") +
                    match.group("separator") + match.group("after") + quote +
                    "[REDACTED]" + quote)

        result = _SECRET_ASSIGNMENT.sub(redact_assignment, result)
        return result, result != value
    return value, False


def emit(event_type, **fields):
    global _stdout_available
    with _emit_lock:
        event, redacted = _redact_public({"type": event_type, **fields})
        if redacted:
            event["redacted"] = True
            if isinstance(event.get("text"), str) and "sha256" in event:
                event["sha256"] = digest(event["text"])
        if _active_journal is not None:
            event = _active_journal.append(event)
        if not _stdout_available:
            return
        line = json.dumps(event, ensure_ascii=False) + "\n"
        try:
            # CLI stdout is a pipe. Never let a stopped Relay hold the worker
            # indefinitely while it is responsible for stopping the CLI.
            if sys.stdout is sys.__stdout__ and not (os.name == "nt" and sys.stdout.isatty()):
                fd = sys.stdout.fileno()
                if os.name == "nt":
                    windows_runtime.prepare_output(fd)
                else:
                    os.set_blocking(fd, False)
                data = line.encode("utf-8")
                written = os.write(fd, data)
                if written != len(data):
                    _stdout_available = False
            else:
                sys.stdout.write(line)
                sys.stdout.flush()
        except (BrokenPipeError, BlockingIOError, OSError):
            _stdout_available = False


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SignalFlag:
    def __init__(self):
        self.requested = False

    def set(self):
        self.requested = True

    def is_set(self):
        return self.requested


def signal_flag_handler(interrupted):
    def on_signal(signum, frame):
        interrupted.set()
    return on_signal


def canonical_id(value):
    try:
        identifier = str(UUID(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("session ID must be an explicit canonical UUID") from exc
    if identifier != value:
        raise ValueError("session ID must be an explicit canonical UUID")
    return identifier


def socket_directory(state_dir):
    if os.name == "nt":
        return state_dir / "control_tokens"
    # macOS AF_UNIX paths are short; state directories can be deeply nested.
    prefix = hashlib.sha256(str(state_dir.resolve()).encode()).hexdigest()[:16]
    return Path("/private/tmp") / ("worker-control-" + prefix)


def bind_control_socket(ownership):
    """Bind a private endpoint before accepting authenticated control requests."""
    sock = socket.socket(socket.AF_INET if os.name == "nt" else socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", 0))
            endpoint = open_private_fd(ownership.socket_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(endpoint, "w", encoding="utf-8") as handle:
                json.dump(sock.getsockname()[1], handle)
        else:
            sock.bind(str(ownership.socket_path))
            ownership.socket_path.chmod(0o600)
        ownership.record_handle("socket", ownership.socket_path, "socket")
        return sock
    except BaseException:
        sock.close()
        ownership.remove_handles()
        raise


def control_address(path):
    if os.name == "nt":
        with _open_private(path) as handle:
            port = json.load(handle)
        if type(port) is not int or not 0 < port <= 65535:
            raise ValueError("Invalid Relay control port")
        return socket.AF_INET, ("127.0.0.1", port)
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("control socket must be owner-only")
    return socket.AF_UNIX, str(path)


def native_data_directory(state_dir, backend, session_id, saved):
    """Keep sandbox-writable CLI data separate from protected Windows Codex homes."""
    if os.name == "nt":
        user_data = os.environ.get("LOCALAPPDATA")
        if not user_data or not Path(user_data).is_absolute():
            raise ValueError("A native Windows LOCALAPPDATA directory is required for Relay sessions")
        base = Path(user_data) / "CodexExternalSubagent"
        ensure_private_directory(base)
        ensure_private_directory(base / backend)
        persistent = base / backend / digest(os.path.normcase(str(state_dir)))[:32]
    else:
        persistent = state_dir / backend
    ensure_private_directory(persistent)
    data_dir = persistent / session_id
    if saved is None:
        ensure_private_directory(data_dir)
    elif os.name != "nt":
        _existing_private_directory(data_dir)
    if os.name != "nt":
        return data_dir, None
    info = windows_runtime.owned_path(data_dir, after_sandbox=saved is not None)
    directory_id = [info.st_dev, info.st_ino]
    if not stat.S_ISDIR(info.st_mode) or (saved is not None and saved.get("native_data_directory_id") != directory_id):
        raise ValueError(f"Windows {backend} session data does not match its saved directory")
    return data_dir, directory_id


def windows_sandbox_command(command, cwd, fs, profile, launcher, token_path, *, local_binding=False):
    executable = executable_path(launcher)
    if Path(executable).suffix.lower() != ".exe":
        raise ValueError("Select a native codex.exe using EXTERNAL_SUBAGENT_CODEX_BIN")
    if token_path is None or not token_path.is_file():
        raise ValueError("A live private control token is required for the Windows sandbox check")
    sandbox_backend = os.environ.get("EXTERNAL_SUBAGENT_WINDOWS_SANDBOX", "host")
    if sandbox_backend not in ("host", "elevated"):
        raise ValueError("EXTERNAL_SUBAGENT_WINDOWS_SANDBOX must be host or elevated")
    # The native backend needs an explicit project path even for read-only work.
    fs.setdefault(str(cwd), "read")
    values = "{" + ",".join(json.dumps(k, ensure_ascii=False) + "=" + json.dumps(v) for k, v in fs.items()) + "}"
    args = [executable, "sandbox", "-P", profile, "-C", str(cwd),
            "-c", f"permissions.{profile}.filesystem=" + values,
            "-c", f"permissions.{profile}.network.enabled=true"]
    if sandbox_backend == "elevated":
        args += ["-c", 'windows.sandbox="elevated"']
    if local_binding:
        args += ["-c", f"permissions.{profile}.network.allow_local_binding=true"]
    # The elevated sandbox cannot open scripts in the Codex home. Only pass
    # the installed, credential-free entry code to the isolated interpreter.
    entry = Path(__file__).with_name("windows_opencode_entry.py").read_text(encoding="utf-8")
    return [*args, "--include-managed-config", "--", sys.executable, "-I", "-B", "-c",
            entry, str(token_path), *command]


def runtime_parent():
    return Path(tempfile.gettempdir()).resolve() if os.name == "nt" else Path("/private/tmp")


def make_temp_runtime(prefix):
    if os.name == "nt":
        path = runtime_parent() / (prefix + str(uuid4()))
        windows_runtime.directory(path, create=True)
        return path
    return Path(tempfile.mkdtemp(prefix=prefix, dir=runtime_parent()))


def ensure_private_directory(path):
    if os.name == "nt":
        return windows_runtime.directory(path, create=True)
    if path.is_symlink():
        raise ValueError("private directory is a symlink")
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("private directory must be owner-only")


def _private_file(path):
    if os.name == "nt":
        fd = open_private_fd(path, os.O_RDONLY)
        try:
            return private_file_stat(fd)
        finally:
            os.close(fd)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise ValueError("event record must be an owner-only regular file")
    return info


def private_file_stat(fd, *, single_link=True):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or (single_link and info.st_nlink != 1)
            or (os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
        raise ValueError("record must be an owner-only regular file")
    return info


def _open_private(path, mode="r"):
    flags = os.O_RDONLY if mode == "r" else os.O_RDWR
    fd = open_private_fd(path, flags)
    try:
        private_file_stat(fd)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, mode, encoding="utf-8")


def _existing_private_directory(path):
    if os.name == "nt":
        return windows_runtime.directory(path)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("event directory must be owner-only and not a symlink")


def _write_private_json(path, value):
    temporary = path.with_name(path.name + "." + str(uuid4()) + ".tmp")
    fd = open_private_fd(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class EventJournal:
    """Owner-only append journal for one worker invocation, separate from v2 sessions."""
    def __init__(self, state_dir, session_id, cwd=None, lifecycle=None, *, backend="claude-code"):
        if backend not in {"claude-code", "opencode", "agy"}:
            raise ValueError("unsupported worker backend")
        self.session_id = session_id
        self.run_id = str(uuid4())
        self.root = state_dir / "events"
        self.session_path = self.root / session_id
        self.path = self.session_path / self.run_id
        for directory in (self.root, self.session_path):
            ensure_private_directory(directory)
        self.path.mkdir(mode=0o700)
        _existing_private_directory(self.path)
        self.lock_path = self.path / "run.lock"
        self.event_path = self.path / "events.jsonl"
        self.meta_path = self.path / "manifest.json"
        self.lock_handle = self.event_handle = None
        try:
            fd = open_private_fd(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            self.lock_handle = os.fdopen(fd, "w+")
            lock_fd(self.lock_handle.fileno())
            fd = open_private_fd(self.event_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            self.event_handle = os.fdopen(fd, "w", encoding="utf-8")
            self.manifest = {"version": 2, "backend": backend,
                             "session_id": session_id, "run_id": self.run_id,
                             "cwd": str(Path(cwd).resolve()) if cwd is not None else None,
                             "pid": os.getpid(), "worker_started": process_identity(os.getpid()),
                             "backend_state": "not_started",
                             "status": "active", "started_at": time.time(),
                             "ended_at": None, "delivered_at": None, "delivered_through": 0,
                             "process_group_id": None, "tree_tracking_complete": False,
                             "owned_processes": [],
                             **(lifecycle.metadata if lifecycle is not None else {})}
            _write_private_json(self.meta_path, self.manifest)
        except BaseException:
            for handle in (self.event_handle, self.lock_handle):
                if handle is not None:
                    handle.close()
            for path in (self.meta_path, self.event_path, self.lock_path):
                path.unlink(missing_ok=True)
            self.path.rmdir()
            try:
                self.session_path.rmdir()
            except OSError:
                pass
            raise
        self.seq = 0
        self.lock = threading.RLock()
        self.closed = False

    def append(self, event):
        with self.lock:
            self.seq += 1
            record = {**event, "session_id": self.session_id, "run_id": self.run_id,
                      "seq": self.seq, "timestamp": time.time()}
            payload = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            record["event_sha256"] = digest(payload)
            self.event_handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            self.event_handle.flush()
            os.fsync(self.event_handle.fileno())
            return record

    def finish(self, status):
        with self.lock:
            if self.manifest["status"] == "active":
                self.manifest["status"] = status
                self.manifest["ended_at"] = time.time()
                _write_private_json(self.meta_path, self.manifest)

    def record_processes(self, process_group_id, known):
        with self.lock:
            self.manifest["backend_state"] = "started"
            self.manifest["process_group_id"] = process_group_id
            self.manifest["tree_tracking_complete"] = known is not None
            if known is not None:
                self.manifest["owned_processes"] = [
                    {"pid": pid, "started": started} for pid, started in sorted(known.items())]
            _write_private_json(self.meta_path, self.manifest)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.finish("aborted")
            self.closed = True
            self.event_handle.close()
            self.lock_handle.close()


def _run_path(state_dir, session_id, run_id):
    session_id, run_id = canonical_id(session_id), canonical_id(run_id)
    root = state_dir / "events"
    session_path = root / session_id
    path = session_path / run_id
    for directory in (root, session_path, path):
        _existing_private_directory(directory)
    return path


def run_reference(manifest):
    return f"worker:v1:{manifest['session_id']}:{manifest['run_id']}"


def resolve_run_reference(state_dir, reference, session_id=None, run_id=None, cwd=None,
                          *, backend="claude-code"):
    parts = reference.split(":")
    if len(parts) != 4 or parts[0] not in ("worker", "ccrun") or parts[1] != "v1":
        raise ValueError("invalid run reference")
    session, run = canonical_id(parts[2]), canonical_id(parts[3])
    path = _run_path(state_dir, session, run)
    with _open_private(path / "manifest.json") as handle:
        manifest = json.load(handle)
    if (not isinstance(manifest, dict) or manifest.get("session_id") != session
            or manifest.get("run_id") != run or not isinstance(manifest.get("cwd"), str)):
        raise ValueError("invalid run reference manifest")
    project = Path(manifest["cwd"])
    if not project.is_absolute() or str(project.resolve()) != str(project):
        raise ValueError("run reference does not match its journal")
    if ((session_id is not None and canonical_id(session_id) != session)
            or (run_id is not None and canonical_id(run_id) != run)
            or (cwd is not None and Path(cwd).expanduser().resolve() != project)):
        raise ValueError("run reference conflicts with explicit session, run or cwd")
    _verify_run_scope(state_dir, session, run, project, backend=backend)
    return session, run, str(project)


def _read_run_events(path, warnings=None):
    event_path = path / "events.jsonl"
    with _open_private(event_path) as handle:
        for line in handle:
            if not line.endswith("\n"):
                if warnings is not None:
                    warnings.append("incomplete_tail")
                break
            event = json.loads(line)
            if not isinstance(event, dict) or not isinstance(event.get("seq"), int):
                raise ValueError("invalid event journal entry")
            checksum = event.get("event_sha256")
            body = {key: value for key, value in event.items() if key != "event_sha256"}
            canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            if checksum != digest(canonical):
                raise ValueError("event journal checksum mismatch")
            if event.get("session_id") != path.parent.name or event.get("run_id") != path.name:
                raise ValueError("event journal contains an event from another run")
            if isinstance(event.get("text"), str) and "sha256" in event and event["sha256"] != digest(event["text"]):
                raise ValueError("event text checksum mismatch")
            yield event


def _event_type(event):
    """Classify verified legacy events without altering their bytes or hashes."""
    name = event.get("type")
    return "worker." + name[3:] if isinstance(name, str) and name.startswith("ds.") else name


def _verify_run_scope(state_dir, session_id, run_id, cwd, *, backend="claude-code"):
    """Allow early failed turns to replay even before v2 registration exists."""
    record_path = state_dir / (session_id + ".json")
    if record_path.exists() or record_path.is_symlink():
        with check_record(state_dir, session_id, cwd, backend=backend):
            pass
    path = _run_path(state_dir, session_id, run_id)
    with _open_private(path / "manifest.json") as handle:
        manifest = json.load(handle)
    if manifest.get("backend", "claude-code") != backend:
        raise ValueError("backend mismatch: run belongs to another executor")
    if (manifest.get("session_id") != session_id or manifest.get("run_id") != run_id
            or manifest.get("cwd") != str(cwd)):
        raise ValueError("event journal does not match this project")


def previous_run_context(state_dir, session_id, run_id, cwd, *, backend="claude-code"):
    """Describe a verified previous turn without treating runtime failure as user refusal."""
    run_id = canonical_id(run_id)
    label = {"claude-code": "Claude", "opencode": "OpenCode", "agy": "Antigravity"}[backend]
    path = state_dir / "events" / session_id / run_id
    if not path.exists() and not path.is_symlink():
        return (f"Previous {label} run {run_id}: public record unavailable, possibly cleaned. "
                "Its termination reason is unknown; retain the existing session.")
    path = _run_path(state_dir, session_id, run_id)
    with _open_private(path / "manifest.json") as handle:
        manifest = json.load(handle)
    if manifest.get("backend", "claude-code") != backend:
        raise ValueError("backend mismatch: previous run belongs to another executor")
    if (manifest.get("session_id") != session_id or manifest.get("run_id") != run_id
            or manifest.get("cwd") != str(cwd)):
        raise ValueError("previous run does not match this session and project")
    status = manifest.get("status")
    if status not in ("completed", "failed", "cancelled", "timed_out",
                      "lease_expired", "aborted", "abandoned"):
        raise ValueError("previous run has not ended")
    reason = None
    found_final = False
    for event in _read_run_events(path):
        if event.get("session_id") != session_id or event.get("run_id") != run_id:
            raise ValueError("previous run contains an event from another turn")
        if _event_type(event) == "worker.failed":
            reason = event.get("reason")
        elif _event_type(event) == "worker.final":
            found_final = True
    if status == "completed" and not found_final:
        raise ValueError("completed previous run has no recorded final answer")
    detail = f" Worker reason: {reason}." if isinstance(reason, str) and reason else ""
    return (f"Previous {label} run {run_id} ended with worker status {status}.{detail} "
            "This describes runtime state, not a user refusal or new authorization. "
            "Discard pending requests from that run and use this turn's current task scope.")


def read_events(state_dir, session_id, run_id, after=0, limit=20,
                event_id=None, offset=0, max_bytes=16384, complete=False, output_file=None,
                *, backend="claude-code"):
    if after < 0 or not 1 <= limit <= 100 or offset < 0 or not 256 <= max_bytes <= 65536:
        raise ValueError("invalid event cursor, page size or chunk size")
    if (complete and (event_id is None or offset != 0 or after != 0)) or (output_file is not None and not complete):
        raise ValueError("--complete requires --event-id without --offset/--after; --output-file requires --complete")
    path = _run_path(state_dir, session_id, run_id)
    with _open_private(path / "manifest.json") as handle:
        if json.load(handle).get("backend", "claude-code") != backend:
            raise ValueError("backend mismatch: event journal belongs to another executor")
    warnings = []
    if event_id is not None:
        if event_id < 1:
            raise ValueError("event ID must be positive")
        for event in _read_run_events(path, warnings):
            if event["seq"] == event_id:
                content = json.dumps(event, ensure_ascii=False).encode("utf-8")
                if complete:
                    if isinstance(event.get("text"), str) and event.get("sha256") != digest(event["text"]):
                        raise ValueError("event text checksum is missing or invalid")
                    terminal = _event_type(event) in ("worker.final", "worker.failed")
                    report = {"session_id": session_id, "run_id": run_id, "event_id": event_id,
                              "event_type": event.get("type"), "complete": True,
                              "event_sha256": event["event_sha256"],
                              "text_sha256": event.get("sha256"), "verified": True,
                              "event_bytes": len(content),
                              "acknowledgement": {"available": terminal, "performed": False,
                                                  "meaning": "retrieved_and_ready_to_display"}}
                    if terminal:
                        report["acknowledgement"].update(through=event_id, sha256=event["event_sha256"])
                    if output_file is not None:
                        destination = Path(output_file).expanduser()
                        if not destination.is_absolute():
                            raise ValueError("--output-file requires an absolute path")
                        fd = open_private_fd(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                        with os.fdopen(fd, "wb") as handle:
                            handle.write(content)
                            handle.flush()
                            os.fsync(handle.fileno())
                        report["event_file"] = str(destination)
                    elif len(content) > max_bytes:
                        raise ValueError("complete event exceeds --max-bytes; use --output-file or existing chunks")
                    else:
                        report["event"] = event
                    return report
                if offset > len(content):
                    raise ValueError("event offset exceeds event length")
                chunk = content[offset:offset + max_bytes]
                return {"session_id": session_id, "run_id": run_id, "event_id": event_id,
                        "offset": offset, "next_offset": offset + len(chunk),
                        "total_bytes": len(content), "done": offset + len(chunk) == len(content),
                        "sha256": hashlib.sha256(content).hexdigest(), "encoding": "base64",
                        "chunk_base64": base64.b64encode(chunk).decode("ascii")}
        raise ValueError("event ID is unavailable: incomplete journal tail" if warnings
                         else "event ID does not exist")
    entries = []
    page_bytes = 0
    cursor = after
    more = False
    for event in _read_run_events(path, warnings):
        if event["seq"] <= after:
            continue
        if len(entries) >= limit:
            more = True
            break
        rendered = json.dumps(event, ensure_ascii=False).encode("utf-8")
        if len(rendered) > max_bytes:
            event = {key: value for key, value in event.items()
                     if key in ("type", "session_id", "run_id", "seq", "timestamp",
                                "event_sha256", "status", "request_id", "sha256")}
            event["oversize"] = True
            event["event_bytes"] = len(rendered)
            rendered = json.dumps(event, ensure_ascii=False).encode("utf-8")
        if entries and page_bytes + len(rendered) > 131072:
            more = True
            break
        entries.append(event)
        page_bytes += len(rendered)
        cursor = event["seq"]
    return {"session_id": session_id, "run_id": run_id, "events": entries,
            "cursor": cursor, "has_more": more,
            "incomplete_tail": bool(warnings)}


def _activate_journal(journal):
    global _active_journal, _stdout_available
    _active_journal = journal
    _stdout_available = True


def _deactivate_journal(journal):
    global _active_journal
    if _active_journal is journal:
        _active_journal = None


def _process_may_be_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return True
    if os.name == "nt":
        return windows_runtime.process_status(pid)[1]
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _group_members(pgid):
    if not isinstance(pgid, int) or pgid <= 0:
        return None
    try:
        output = subprocess.run(["/bin/ps", "-axo", "pid=,pgid=,stat="],
                                capture_output=True, text=True, timeout=2,
                                check=True).stdout
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    if not output.strip():
        return None
    members = []
    for line in output.splitlines():
        try:
            pid_text, group_text, status = line.split(None, 2)
            if int(group_text) == pgid and not status.startswith("Z"):
                members.append(int(pid_text))
        except ValueError:
            return None
    return members


def _owned_tree_confirmed_dead(manifest):
    if manifest.get("backend_state") == "not_started":
        return manifest.get("process_group_id") is None and manifest.get("owned_processes") == []
    if not manifest.get("tree_tracking_complete"):
        return False
    known = manifest.get("owned_processes")
    if not isinstance(known, list) or not known:
        return False
    if os.name == "nt":
        # The job contains the launcher and all descendants, including short-lived intermediaries.
        root = known[0]
        return (len(known) == 1 and isinstance(root, dict)
                and type(root.get("pid")) is int and root["pid"] > 0
                and manifest.get("process_group_id") == root["pid"]
                and _valid_identity(root.get("started")) and root["started"].startswith("win:")
                and windows_runtime.tree_gone(root["pid"], root["started"]))
    snapshot = ProcessTracker.snapshot()
    if not snapshot:
        return False
    for entry in known:
        if not isinstance(entry, dict) or not _identity_dead(entry.get("pid"), entry.get("started"), snapshot):
            return False
    return _group_members(manifest.get("process_group_id")) == []


def acknowledge_events(state_dir, session_id, run_id, through, checksum, *, backend="claude-code"):
    """Record retrieval and readiness to display; ACK does not prove UI presentation."""
    if not isinstance(through, int) or through < 1 or not re.fullmatch(r"[0-9a-f]{64}", checksum or ""):
        raise ValueError("acknowledgement requires terminal sequence and SHA-256")
    path = _run_path(state_dir, session_id, run_id)
    lock_path = path / "run.lock"
    _private_file(lock_path)
    deadline = time.monotonic() + 5
    with _open_private(lock_path, "r+") as handle:
        while True:
            try:
                lock_fd(handle.fileno())
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ValueError("run is still finishing; retry acknowledgement")
                time.sleep(0.1)
        meta_path = path / "manifest.json"
        _private_file(meta_path)
        with _open_private(meta_path) as meta_handle:
            manifest = json.load(meta_handle)
        if manifest.get("backend", "claude-code") != backend:
            raise ValueError("backend mismatch: acknowledgement belongs to another executor")
        if (manifest.get("session_id") != session_id or manifest.get("run_id") != run_id
                or manifest.get("status") not in (
                    "completed", "failed", "cancelled", "timed_out",
                    "lease_expired", "aborted", "abandoned")):
            raise ValueError("run is not a finished matching turn")
        terminal = next((event for event in _read_run_events(path) if event["seq"] == through), None)
        if (not terminal or _event_type(terminal) not in ("worker.final", "worker.failed")
                or terminal.get("event_sha256") != checksum):
            raise ValueError("acknowledgement does not match the terminal event")
        manifest["delivered_at"] = time.time()
        manifest["delivered_through"] = through
        _write_private_json(meta_path, manifest)
    return {"session_id": session_id, "run_id": run_id, "delivered_through": through,
            "delivered_at": manifest["delivered_at"],
            "acknowledgement": "retrieved_and_ready_to_display"}


def cleanup_events(state_dir, *, session_id=None, confirm=False, manual=False,
                   now=None, cap_bytes=EVENT_CAP_BYTES, retention=EVENT_RETENTION_SECONDS,
                   protected=()):
    """List or remove only complete private journal runs; fail closed on uncertainty."""
    now = time.time() if now is None else now
    root = state_dir / "events"
    if not root.exists() and not root.is_symlink():
        return {"actions": [], "skipped": [], "total_bytes": 0, "confirmed": confirm}
    _existing_private_directory(root)
    selected = canonical_id(session_id) if session_id else None
    candidates, skipped = [], []
    total = 0
    for session_path in root.iterdir():
        if selected and session_path.name != selected:
            continue
        try:
            canonical_id(session_path.name)
            _existing_private_directory(session_path)
        except (ValueError, OSError):
            skipped.append({"path": str(session_path), "reason": "invalid session directory"})
            continue
        for run_path in session_path.iterdir():
            try:
                canonical_id(run_path.name)
                _existing_private_directory(run_path)
                expected = {"run.lock", "events.jsonl", "manifest.json"}
                present = {item.name for item in run_path.iterdir()}
                if present not in (expected, expected | {"renewals.jsonl"}):
                    raise ValueError("unexpected files")
                size = sum(_private_file(run_path / name).st_size for name in present)
                total += size
                lock_handle = _open_private(run_path / "run.lock", "r+")
                try:
                    try:
                        lock_fd(lock_handle.fileno())
                    except BlockingIOError:
                        skipped.append({"path": str(run_path), "reason": "active lock"})
                        continue
                    with _open_private(run_path / "manifest.json") as meta_handle:
                        manifest = json.load(meta_handle)
                    if (manifest.get("session_id") != session_path.name
                            or manifest.get("run_id") != run_path.name):
                        raise ValueError("manifest identity mismatch")
                    if manifest.get("status") == "active":
                        if _process_may_be_alive(manifest.get("pid")):
                            skipped.append({"path": str(run_path), "reason": "process may be alive"})
                            continue
                        if not _owned_tree_confirmed_dead(manifest):
                            skipped.append({"path": str(run_path), "reason": "owned process tree may be alive"})
                            continue
                        # A dead owner is confirmed, but its end time was unknown.
                        # Start retention now rather than guessing from file mtime.
                        manifest["status"] = "abandoned"
                        manifest["ended_at"] = now
                        if confirm:
                            _write_private_json(run_path / "manifest.json", manifest)
                        skipped.append({"path": str(run_path), "reason": "abandoned run newly observed"})
                        continue
                    if manifest.get("status") not in (
                            "completed", "failed", "cancelled", "timed_out",
                            "lease_expired", "aborted", "abandoned"):
                        raise ValueError("invalid terminal status")
                    if manifest.get("cleanup_confirmed") is False:
                        skipped.append({"path": str(run_path), "reason": "owned cleanup unconfirmed"})
                        continue
                    ended_at = manifest.get("ended_at")
                    delivered_at = manifest.get("delivered_at")
                    if (not isinstance(ended_at, (int, float)) or not math.isfinite(ended_at)
                            or ended_at > now or (delivered_at is not None and
                            (not isinstance(delivered_at, (int, float)) or not math.isfinite(delivered_at)))):
                        raise ValueError("invalid end time")
                    expired = now - ended_at >= retention
                    if ((session_path.name, run_path.name) in protected
                            or (not manifest.get("delivered_at") and not expired)
                            or (manifest.get("delivered_at") and
                                now - manifest["delivered_at"] < DELIVERY_GRACE_SECONDS)):
                        skipped.append({"path": str(run_path), "reason": "result delivery protected"})
                        continue
                    candidates.append({"path": run_path, "session_id": session_path.name,
                                       "run_id": run_path.name, "ended_at": ended_at,
                                       "bytes": size, "expired": expired})
                finally:
                    lock_handle.close()
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                skipped.append({"path": str(run_path), "reason": str(exc)})
    candidates.sort(key=lambda item: (item["ended_at"], item["run_id"]))
    selected_runs = [item for item in candidates if manual or item["expired"]]
    projected = total - sum(item["bytes"] for item in selected_runs)
    if not manual:
        for item in candidates:
            if item in selected_runs:
                continue
            if projected <= cap_bytes:
                break
            selected_runs.append(item)
            projected -= item["bytes"]
    actions = []
    for item in selected_runs:
        action = {"session_id": item["session_id"], "run_id": item["run_id"],
                  "bytes": item["bytes"],
                  "reason": "manual" if manual else ("expired" if item["expired"] else "capacity")}
        if confirm:
            try:
                path = item["path"]
                _existing_private_directory(path)
                with _open_private(path / "run.lock", "r+") as lock_handle:
                    lock_fd(lock_handle.fileno())
                    _private_file(path / "manifest.json")
                    with _open_private(path / "manifest.json") as meta_handle:
                        manifest = json.load(meta_handle)
                    if (manifest.get("session_id") != item["session_id"]
                            or manifest.get("run_id") != item["run_id"]
                            or manifest.get("status") not in (
                                "completed", "failed", "cancelled", "timed_out",
                                "lease_expired", "aborted", "abandoned")):
                        raise ValueError("run became active")
                    if manifest.get("cleanup_confirmed") is False:
                        raise ValueError("owned cleanup remains unconfirmed")
                    ended_at = manifest.get("ended_at")
                    delivered_at = manifest.get("delivered_at")
                    if (not isinstance(ended_at, (int, float)) or not math.isfinite(ended_at)
                            or (delivered_at is not None and
                                (not isinstance(delivered_at, (int, float)) or not math.isfinite(delivered_at)))
                            or ((item["session_id"], item["run_id"]) in protected)
                            or (not manifest.get("delivered_at") and now - ended_at < retention)
                            or (manifest.get("delivered_at") and
                                now - manifest["delivered_at"] < DELIVERY_GRACE_SECONDS)):
                        raise ValueError("result delivery became protected")
                    names = ("events.jsonl", "manifest.json", "run.lock")
                    if (path / "renewals.jsonl").exists() or (path / "renewals.jsonl").is_symlink():
                        names += ("renewals.jsonl",)
                    for name in names:
                        _private_file(path / name)
                    for name in names:
                        if name == "run.lock":
                            continue
                        (path / name).unlink()
                    (path / "run.lock").unlink()
                path.rmdir()
                try:
                    path.parent.rmdir()
                except OSError:
                    pass
                action["deleted"] = True
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                action["deleted"] = False
                action["error"] = str(exc)
        actions.append(action)
    return {"actions": actions, "skipped": skipped, "total_bytes": total,
            "projected_bytes": projected, "confirmed": confirm}


def session_record(session_id, cwd, model="default", *, backend="claude-code"):
    return {"version": 2, "backend": backend, "session_id": session_id,
            "cwd": str(cwd), "model": model}


def check_record(state_dir, session_id, cwd, lock=False, *, backend="claude-code"):
    path = state_dir / (session_id + ".json")
    handle = _open_private(path)
    try:
        if lock:
            lock_fd(handle.fileno())
        record = json.load(handle)
        if not isinstance(record, dict):
            raise ValueError("session metadata must be an object")
        if record.get("backend") != backend:
            raise ValueError("backend mismatch: another executor's session cannot resume here; start a new session")
        if (not isinstance(record, dict) or record.get("version") != 2
                or record.get("session_id") != session_id or record.get("cwd") != str(cwd)
                or not isinstance(record.get("model"), str)):
            raise ValueError("session metadata does not match this worker and project")
        return handle
    except BaseException:
        handle.close()
        raise


def create_record(state_dir, session_id, cwd, model="default", *, backend="claude-code"):
    ensure_private_directory(state_dir)
    path = state_dir / (session_id + ".json")
    fd = open_private_fd(path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
    handle = os.fdopen(fd, "w+", encoding="utf-8")
    try:
        lock_fd(handle.fileno())
        json.dump(session_record(session_id, cwd, model, backend=backend), handle)
        handle.flush()
        os.fsync(handle.fileno())
        return handle
    except BaseException:
        handle.close()
        path.unlink(missing_ok=True)
        raise


def _handle_identity(path, kind="file"):
    info = path.lstat()
    if os.name == "nt":
        # The Windows controller publishes a private endpoint file, not a filesystem socket.
        info = _private_file(path)
        return {"device": info.st_dev, "inode": info.st_ino}
    valid_type = stat.S_ISSOCK(info.st_mode) if kind == "socket" else stat.S_ISREG(info.st_mode)
    if not valid_type or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("control handle must be owner-only and not a symlink")
    return {"device": info.st_dev, "inode": info.st_ino}


def _matches_handle(path, identity, kind="file"):
    if not path.exists() and not path.is_symlink():
        return False
    if not isinstance(identity, dict) or _handle_identity(path, kind) != identity:
        raise ValueError("control handle belongs to another run or has been damaged")
    return True


def _runtime_record(runtime, snapshot, *, allow_legacy=False, after_sandbox=False, backend="claude-code"):
    if runtime is None:
        return None
    runtime, snapshot = Path(runtime), Path(snapshot)
    prefixes = {"claude-code": ("claude-worker-runtime-",),
                "opencode": ("opencode-worker-runtime-",),
                "agy": ("agy-worker-runtime-",)}[backend]
    if allow_legacy and backend == "claude-code":
        prefixes += ("ds-claude-runtime-",)
    if (runtime.parent != runtime_parent() or not runtime.name.startswith(prefixes)
            or snapshot.parent != runtime):
        raise ValueError("invalid owned runtime snapshot path")
    if os.name == "nt" and after_sandbox:
        info = windows_runtime.owned_path(runtime, after_sandbox=True)
        marker = windows_runtime.owned_path(snapshot, after_sandbox=True)
        if not stat.S_ISDIR(info.st_mode) or not stat.S_ISREG(marker.st_mode) or marker.st_nlink != 1:
            raise ValueError("invalid sandbox temporary runtime or ownership marker")
        snapshot_identity = {"device": marker.st_dev, "inode": marker.st_ino}
    else:
        _existing_private_directory(runtime)
        info = runtime.lstat()
        snapshot_identity = _handle_identity(snapshot)
    return {"path": str(runtime), "device": info.st_dev, "inode": info.st_ino,
            "snapshot": str(snapshot), "snapshot_identity": snapshot_identity}


def _validate_runtime(record, *, backend="claude-code"):
    if record is None:
        return None
    if not isinstance(record, dict):
        raise ValueError("invalid runtime ownership record")
    runtime, snapshot = Path(record.get("path", "")), Path(record.get("snapshot", ""))
    if _runtime_record(runtime, snapshot, allow_legacy=True, after_sandbox=True, backend=backend) != record:
        raise ValueError("runtime snapshot belongs to another run or has been damaged")
    for directory, dirs, files in os.walk(runtime, followlinks=False):
        for name in dirs + files:
            info = (Path(directory) / name).lstat()
            if (stat.S_ISLNK(info.st_mode) or (os.name == "nt" and
                    info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) or
                    (os.name != "nt" and info.st_uid != os.getuid())):
                raise ValueError("runtime contains an unsafe entry")
    return runtime


def _remove_runtime(path, record):
    if os.name == "nt":
        windows_runtime.remove_runtime(path, Path(record["snapshot"]))
    else:
        shutil.rmtree(path)


class SessionOwnership:
    """Stable flock serializes starts and recovery; its inode is never unlinked."""
    def __init__(self, state_dir, session_id, cwd, *, backend="claude-code"):
        if backend not in {"claude-code", "opencode", "agy"}:
            raise ValueError("unsupported worker backend")
        self.backend = backend
        self.state_dir, self.session_id, self.cwd = state_dir, session_id, str(cwd)
        self.directory = state_dir / "control_tokens"
        ensure_private_directory(self.directory)
        self.path = self.directory / (session_id + ".lock")
        self.owner_path = self.directory / (session_id + ".owner.json")
        self.token_path = self.directory / (session_id + ".token")
        self.socket_path = socket_directory(state_dir) / (session_id + ".sock")
        ensure_private_directory(self.socket_path.parent)
        fd = open_private_fd(self.path, os.O_CREAT | os.O_RDWR)
        self.handle = os.fdopen(fd, "r+")
        self.journal, self.owner, self.recovered = None, None, None
        self.closed = False
        self.cleaned = False
        try:
            info, opened = _private_file(self.path), os.fstat(self.handle.fileno())
            if (info.st_dev, info.st_ino) != (opened.st_dev, opened.st_ino):
                raise ValueError("session lock inode changed while opening")
            lock_fd(self.handle.fileno())
            self._recover()
        except BaseException:
            self.handle.close()
            raise

    def _recover(self):
        if not self.owner_path.exists() and not self.owner_path.is_symlink():
            if any(path.exists() or path.is_symlink() for path in (self.token_path, self.socket_path)):
                raise ValueError("stale controls lack a verified ownership record")
            return
        owner_identity = _handle_identity(self.owner_path)
        with _open_private(self.owner_path) as handle:
            owner = json.load(handle)
        if (not isinstance(owner, dict) or owner.get("version") != 1
                or owner.get("backend", "claude-code") != self.backend
                or owner.get("session_id") != self.session_id or owner.get("cwd") != self.cwd
                or not _valid_identity(owner.get("worker_started"))):
            raise ValueError("invalid stale control ownership record")
        run_id = canonical_id(owner.get("run_id"))
        path = _run_path(self.state_dir, self.session_id, run_id)
        with _open_private(path / "run.lock", "r+") as run_lock:
            try:
                lock_fd(run_lock.fileno())
            except BlockingIOError as exc:
                raise ValueError("previous run is still locked") from exc
            with _open_private(path / "manifest.json") as handle:
                manifest = json.load(handle)
            if (manifest.get("backend", "claude-code") != self.backend
                    or manifest.get("session_id") != self.session_id or manifest.get("run_id") != run_id
                    or manifest.get("cwd") != self.cwd or manifest.get("pid") != owner.get("pid")
                    or manifest.get("worker_started") != owner.get("worker_started")
                    or manifest.get("owned_runtime") != owner.get("runtime")):
                raise ValueError("stale owner and run journal disagree")
            snapshot = None if os.name == "nt" else ProcessTracker.snapshot()
            if not _identity_dead(owner.get("pid"), owner.get("worker_started"), snapshot):
                raise ValueError("previous worker is live or its identity is unknown")
            if not _owned_tree_confirmed_dead(manifest):
                raise ValueError("previous owned process tree is live or its identity is unknown")
            handles = owner.get("handles")
            if not isinstance(handles, dict) or set(handles) - {"token", "socket"}:
                raise ValueError("invalid stale control handles")
            remove = []
            for name, target, kind in (("token", self.token_path, "file"),
                                       ("socket", self.socket_path, "socket")):
                if _matches_handle(target, handles.get(name), kind):
                    remove.append((target, handles[name], kind))
            runtime = _validate_runtime(owner.get("runtime"), backend=self.backend)
            # All private records, identities, and both locks were checked before mutation.
            for target, identity, kind in remove:
                if _matches_handle(target, identity, kind):
                    target.unlink()
            if runtime is not None:
                _remove_runtime(runtime, owner["runtime"])
            if manifest.get("status") == "active":
                manifest.update(status="abandoned", ended_at=time.time())
            if _matches_handle(self.owner_path, owner_identity):
                self.owner_path.unlink()
            manifest["cleanup_confirmed"] = True
            _write_private_json(path / "manifest.json", manifest)
            self.recovered = run_id

    def bind(self, journal, runtime=None, snapshot=None):
        if journal.manifest.get("backend", "claude-code") != self.backend:
            raise ValueError("backend mismatch: session owner and journal disagree")
        started = process_identity(os.getpid())
        if started is None:
            raise ValueError("worker birth identity could not be established")
        self.journal = journal
        self.owner = {"version": 1, "backend": self.backend,
                      "session_id": self.session_id, "run_id": journal.run_id,
                      "cwd": self.cwd, "pid": os.getpid(), "worker_started": started,
                      "runtime": _runtime_record(runtime, snapshot, backend=self.backend), "handles": {}}
        with journal.lock:
            journal.manifest["cleanup_confirmed"] = False
            journal.manifest["owned_runtime"] = self.owner["runtime"]
            _write_private_json(journal.meta_path, journal.manifest)
        _write_private_json(self.owner_path, self.owner)

    def record_handle(self, name, path, kind="file"):
        identity = _handle_identity(path, kind)
        self.owner["handles"][name] = identity
        _write_private_json(self.owner_path, self.owner)
        return identity

    def remove_handles(self):
        if self.owner is None:
            return
        for name, path, kind in (("socket", self.socket_path, "socket"),
                                  ("token", self.token_path, "file")):
            identity = self.owner["handles"].get(name)
            if identity is not None and _matches_handle(path, identity, kind):
                path.unlink()

    def finish(self, *, report=True):
        if self.cleaned or self.owner is None:
            return True
        try:
            if self.journal is None or not _owned_tree_confirmed_dead(self.journal.manifest):
                raise ValueError("owned process tree termination is unconfirmed")
            runtime = _validate_runtime(self.owner.get("runtime"), backend=self.backend)
            with _open_private(self.owner_path) as handle:
                current = json.load(handle)
            if current != self.owner:
                raise ValueError("control owner changed during close")
            self.remove_handles()
            if runtime is not None:
                _remove_runtime(runtime, self.owner["runtime"])
            self.owner_path.unlink()
            with self.journal.lock:
                self.journal.manifest["cleanup_confirmed"] = True
                _write_private_json(self.journal.meta_path, self.journal.manifest)
            self.cleaned = True
            return True
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            if report:
                emit("worker.progress", status="cleanup_unconfirmed", reason=str(exc))
            return False

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.finish(report=False)
        finally:
            self.handle.close()


class _ProcBSDInfo(ctypes.Structure):
    _fields_ = ([(name, ctypes.c_uint32) for name in (
        "flags", "status", "xstatus", "pid", "ppid", "uid", "gid", "ruid", "rgid",
        "svuid", "svgid", "reserved")] + [("comm", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32)] + [(name, ctypes.c_uint32) for name in (
        "nfiles", "pgid", "pjobc", "tdev", "tpgid", "nice")] +
        [("started_sec", ctypes.c_uint64), ("started_usec", ctypes.c_uint64)])


try:
    _libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True) if sys.platform == "darwin" else None
    if _libproc is not None:
        _libproc.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                        ctypes.c_void_p, ctypes.c_int]
        _libproc.proc_pidinfo.restype = ctypes.c_int
except OSError:
    _libproc = None


class _Timeval(ctypes.Structure):
    _fields_ = [("sec", ctypes.c_long), ("usec", ctypes.c_int)]


class _ExternProcPrefix(ctypes.Structure):
    _fields_ = [("started", _Timeval), ("vmspace", ctypes.c_void_p),
                ("sigacts", ctypes.c_void_p), ("flags", ctypes.c_int),
                ("status", ctypes.c_ubyte), ("pid", ctypes.c_int)]


def process_info(pid):
    """Read birth, parent and group in the same kernel record, or leave them unknown."""
    if type(pid) is not int or pid <= 0:
        return None
    if os.name == "nt":
        started, alive = windows_runtime.process_status(pid)
        return (None, started, "S" if alive else "Z", None) if started else None
    if sys.platform == "darwin":
        if _libproc is not None:
            info = _ProcBSDInfo()
            size = ctypes.sizeof(info)
            if (_libproc.proc_pidinfo(pid, 3, 0, ctypes.byref(info), size) == size
                    and info.pid == pid and info.started_sec and info.started_usec < 1000000):
                identity = f"darwin:{info.started_sec}:{info.started_usec:06d}"
                return info.ppid, identity, "Z" if info.status == 5 else "S", info.pgid
        # libproc omits zombies. The public KERN_PROC_PID extern_proc prefix
        # retains birth and status together; unavailable relations stay unknown.
        libc = ctypes.CDLL(None, use_errno=True)
        mib = (ctypes.c_int * 4)(1, 14, 1, pid)
        size = ctypes.c_size_t()
        minimum = ctypes.sizeof(_ExternProcPrefix)
        if libc.sysctl(mib, 4, None, ctypes.byref(size), None, 0) != 0 or size.value < minimum:
            return None
        data = ctypes.create_string_buffer(size.value)
        if libc.sysctl(mib, 4, data, ctypes.byref(size), None, 0) != 0 or size.value < minimum:
            return None
        info = _ExternProcPrefix.from_buffer_copy(data.raw[:minimum])
        if info.pid != pid or info.started.sec <= 0 or not 0 <= info.started.usec < 1000000:
            return None
        identity = f"darwin:{info.started.sec}:{info.started.usec:06d}"
        return None, identity, "Z" if info.status == 5 else "S", None
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            return int(fields[1]), f"linux:{boot}:{int(fields[19])}", fields[0], int(fields[2])
        except (OSError, ValueError, IndexError):
            return None
    return None


def process_identity(pid):
    """Kernel birth identity; never fall back to ps's second-resolution lstart."""
    info = process_info(pid)
    return info[1] if info is not None else None


def _valid_identity(value):
    return isinstance(value, str) and bool(re.fullmatch(
        r"darwin:[1-9][0-9]*:[0-9]{6}|linux:[0-9a-f-]{36}:[0-9]+|win:[1-9][0-9]*", value))


def _identity_dead(pid, started, snapshot):
    if type(pid) is not int or pid <= 0 or not _valid_identity(started):
        return False
    if os.name == "nt":
        current, alive = windows_runtime.process_status(pid)
        return (not alive or (current is not None and current != started)) if started.startswith("win:") else False
    if not snapshot:
        return False
    current = snapshot.get(pid)
    if current is None:
        return not _process_may_be_alive(pid)
    return bool(current[1] and (current[1] != started or current[2].startswith("Z")))


class ProcessTracker:
    """Only discover from fixed, matching kernel birth identities."""
    def __init__(self, root_pid, on_change=None):
        self.root_pid = root_pid
        self.root_identity = process_identity(root_pid)
        self.on_change = on_change
        self.known = {root_pid: self.root_identity} if self.root_identity else {}
        self.tracking_complete = self.root_identity is not None
        self.cleanup_reported = False
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.sample()
        self.thread = threading.Thread(target=self.monitor, daemon=True)
        self.thread.start()

    @staticmethod
    def snapshot():
        try:
            output = subprocess.run(["/bin/ps", "-axo", "pid="], capture_output=True,
                                    text=True, timeout=2, check=True).stdout
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return {}
        processes = {}
        for line in output.splitlines():
            try:
                pid = int(line.strip())
            except ValueError:
                return {}
            # A PID may be recycled after enumeration. Its relations and birth
            # must come from one record so the new process is never adopted.
            processes[pid] = process_info(pid) or (None, None, "?", None)
        return processes

    def sample(self):
        current = self.snapshot()
        changed_entries = False
        with self.lock:
            if not current:
                self.tracking_complete = False
            else:
                roots = {pid for pid, started in self.known.items()
                         if current.get(pid, (None, None))[1] == started and started}
                # A matching new-session launcher proves ownership of its group,
                # including descendants reparented before the launcher is reaped.
                root_matches = self.root_pid in roots
                if any(current[pid][0] is None and not current[pid][2].startswith("Z") for pid in roots):
                    self.tracking_complete = False
                changed = True
                while changed:
                    changed = False
                    for pid, entry in current.items():
                        ppid, started = entry[:2]
                        in_owned_group = root_matches and len(entry) > 3 and entry[3] == self.root_pid
                        if pid not in roots and (ppid in roots or in_owned_group):
                            if not started:
                                self.tracking_complete = False
                                continue
                            if pid in self.known and self.known[pid] != started:
                                self.tracking_complete = False
                                continue  # Reused descendants cannot become discovery roots.
                            # Records are atomic per PID, not across the table. Recheck
                            # the owning parent after reading this candidate's record.
                            parent = ppid if ppid in roots else self.root_pid
                            parent_birth = process_identity(parent)
                            if parent_birth is None:
                                self.tracking_complete = False
                                continue
                            if parent_birth != self.known.get(parent):
                                self.tracking_complete = False
                                continue
                            roots.add(pid)
                            self.known[pid] = started
                            changed = True
                for pid in roots:
                    if not current[pid][1]:
                        self.tracking_complete = False
            value = dict(self.known) if self.tracking_complete else None
            if not hasattr(self, "_last_persisted") or self._last_persisted != value:
                self._last_persisted = value
                changed_entries = True
        if changed_entries and self.on_change:
            self.on_change(self.root_pid, value)

    def alive(self):
        current = self.snapshot()
        with self.lock:
            if not current:
                self.tracking_complete = False
            return [pid for pid, started in self.known.items()
                    if pid in current and current[pid][1] == started
                    and not current[pid][2].startswith("Z")]

    def signal_processes(self, sig):
        with self.lock:
            known = dict(self.known)
        for pid in self.alive():
            # The kernel can still recycle an identity after this check and before
            # kill; macOS has no pidfd equivalent. Keep this race window minimal.
            identity = process_identity(pid)
            if identity is None:
                self.tracking_complete = False
                continue
            if identity != known.get(pid):
                continue
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                self.tracking_complete = False

    def group_owner(self):
        with self.lock:
            known = tuple(self.known.items())
        for pid, started in known:
            current = process_identity(pid)
            if current is None:
                if _process_may_be_alive(pid):
                    self.tracking_complete = False
                continue
            if current != started:
                continue
            try:
                if os.getpgid(pid) == self.root_pid and process_identity(pid) == started:
                    return True
            except ProcessLookupError:
                pass
            except PermissionError:
                self.tracking_complete = False
        return False

    def confirmed_dead(self):
        snapshot = self.snapshot()
        with self.lock:
            if not self.tracking_complete or not snapshot:
                return False
            if any(not _identity_dead(pid, started, snapshot) for pid, started in self.known.items()):
                return False
        return _group_members(self.root_pid) == []

    def monitor(self):
        while not self.stop_event.wait(0.25):
            self.sample()

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=2)


def _signal_group(proc, sig, tracker):
    proc.poll()
    if not tracker.group_owner():
        return _group_members(proc.pid) == []
    try:
        os.killpg(proc.pid, sig)
        return True
    except ProcessLookupError:
        return True
    except PermissionError:
        tracker.tracking_complete = False
        return False


def track_process(proc, on_change):
    if os.name == "nt":
        job = proc.relay_job
        on_change(proc.pid, {proc.pid: job.identity})
        return job
    return ProcessTracker(proc.pid, on_change=on_change)


def stop_group(proc, tracker=None):
    if os.name == "nt":
        job = proc.relay_job
        try:
            return job.stop()
        finally:
            job.close()
    owned_tracker = tracker is None
    if tracker is None and proc.returncode is not None:
        # A reaped Popen cannot prove that this numeric PID still names its child.
        confirmed = _group_members(proc.pid) == []
        if not confirmed:
            emit("worker.progress", status="cleanup_unconfirmed",
                 reason="reaped launcher has no retained birth identity")
        return confirmed
    tracker = tracker or ProcessTracker(proc.pid)
    try:
        tracker.sample()
        _signal_group(proc, signal.SIGTERM, tracker)
        tracker.signal_processes(signal.SIGTERM)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.2)
        tracker.sample()
        _signal_group(proc, signal.SIGKILL, tracker)
        tracker.signal_processes(signal.SIGKILL)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        confirmed = tracker.confirmed_dead()
        if not confirmed and not tracker.cleanup_reported:
            tracker.cleanup_reported = True
            emit("worker.progress", status="cleanup_unconfirmed",
                 reason="owned process identity or process-tree termination could not be confirmed")
        return confirmed
    finally:
        if owned_tracker:
            tracker.close()


