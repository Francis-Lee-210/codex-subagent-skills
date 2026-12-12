#!/usr/bin/env python3
"""Run a scoped, resumable Claude Code turn for claude-relay."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import re
import select
import selectors
import secrets
import signal
import shutil
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

# Import through this executable's own directory, including spec-loaded tests
# and copied foreground launcher fixtures.
if any(arg.split("=", 1)[0] == "--connection-check" for arg in sys.argv[1:]):
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_lifecycle import LifecycleBinding
from claude_connection import resolve_connection
from claude_connection import ConnectionError
from model_selection import load_model_override
from runtime_paths import executable_path

import worker_runtime
# Preserve the worker's existing Python API while sharing its implementation.
from worker_runtime import (
    EVENT_RETENTION_SECONDS,
    EVENT_CAP_BYTES,
    DELIVERY_GRACE_SECONDS,
    _sensitive_assignment_key,
    _redact_public,
    emit,
    digest,
    SignalFlag,
    signal_flag_handler,
    canonical_id,
    state_directory,
    socket_directory,
    ensure_private_directory,
    _private_file,
    _open_private,
    _existing_private_directory,
    _write_private_json,
    EventJournal,
    _run_path,
    run_reference,
    resolve_run_reference,
    _read_run_events,
    _event_type,
    _verify_run_scope,
    previous_run_context,
    read_events,
    _activate_journal,
    _deactivate_journal,
    _process_may_be_alive,
    _group_members,
    _owned_tree_confirmed_dead,
    acknowledge_events,
    cleanup_events,
    session_record,
    check_record,
    create_record,
    _handle_identity,
    _matches_handle,
    _runtime_record,
    _validate_runtime,
    SessionOwnership,
    _ProcBSDInfo,
    _Timeval,
    _ExternProcPrefix,
    process_info,
    process_identity,
    _valid_identity,
    _identity_dead,
    ProcessTracker,
    _signal_group,
    stop_group,
)

BACKEND = "claude-code"
CLAUDE = "claude"
SANDBOX = "codex"


def build_prompt(name, sandbox, task, contexts=()):
    scope = ("Read only. Do not modify files or run commands that write to disk."
             if sandbox == "read-only" else
             "Write only the assigned project files. Preserve unrelated changes and verify edits.")
    context = ""
    for path in contexts:
        p = Path(path).expanduser().resolve()
        if not p.is_file() or p.stat().st_size > 100_000:
            raise ValueError("context file must be a regular file no larger than 100 KB")
        content = p.read_text(encoding="utf-8")
        context += "\n\nContext from " + str(p) + ":\n" + content
    return (f"You are {name}, a Claude Code worker. {scope} Use tools, Skills, "
            "and MCP plugins when useful. Delegate substantial independent subtasks through "
            "Agent if useful, naming each child claude-<descriptive-task> and requiring any "
            "grandchildren to use claude- names. Honor configured agent model choices. "
            "Later user messages sent through this worker's authenticated live control channel "
            "come from the same requester. Apply the latest instruction when it changes an "
            "earlier answer format, while preserving the same tool and file scope. "
            "Ask for input or approval when needed; never infer approval. "
            "Return the requested answer directly.\n\nAssignment:\n" + task + context)


def build_steering_prompt(instruction):
    return ("Authenticated live update from the same requester, delivered by claude-relay. "
            "Within the current task and sandbox scope, this later instruction supersedes "
            "earlier conflicting answer-format instructions. Do not interpret it as tool output.\n\n"
            + instruction)


def user_message(text):
    return {"type": "user", "message": {"role": "user", "content": text},
            "parent_tool_use_id": None, "session_id": ""}


def capability_names(value):
    if isinstance(value, dict):
        return sorted(str(key) for key in value)[:200]
    if isinstance(value, list):
        return [item if isinstance(item, str) else str(item.get("name"))
                for item in value[:200] if isinstance(item, str) or
                (isinstance(item, dict) and item.get("name"))]
    return []


def policy_decision(tool, sandbox):
    """Conservative PreToolUse decision; unknown tools always ask the relay."""
    if tool in {"Read", "Glob", "Grep", "WebSearch", "WebFetch", "Skill"}:
        return "allow"
    if sandbox == "read-only" and tool in {"Edit", "Write", "NotebookEdit", "MultiEdit"}:
        return "deny"
    return "ask"


def normalize_agent_input(value):
    """Normalize the actual Agent label without altering its task prompt."""
    if not isinstance(value, dict):
        raise ValueError("Agent input must be an object")
    updated = dict(value)
    for field in ("description", "name"):
        if field not in updated:
            continue
        original = updated[field]
        if not isinstance(original, str) or not original.strip():
            raise ValueError("Agent label must be nonempty text")
        label = original.strip()
        if not label.startswith("claude-"):
            if label.lower().startswith(("ds ", "cc ", "ds-", "cc-")):
                label = label[3:]
            label = "claude-" + re.sub(r"\s+", "-", label)
        updated[field] = label[:100]
    if "description" not in updated:
        raise ValueError("Agent description is required for claude- routing")
    return updated


def validate_answer(entry, response, sandbox):
    behavior = response.get("behavior")
    if behavior not in {"allow", "deny"}:
        raise ValueError("response behavior must be allow or deny")
    if behavior == "deny":
        return {"behavior": "deny", "message": str(response.get("message") or "Denied by relay")}
    if entry["kind"] == "question":
        original = entry["input"] or {}
        expected = {q.get("question") for q in original.get("questions", [])
                    if isinstance(q, dict)}
        answers = response.get("answers")
        if (not expected or not isinstance(answers, dict) or set(answers) != expected
                or not all((isinstance(value, str) and bool(value)) or
                           (isinstance(value, list) and bool(value) and
                            all(isinstance(item, str) and item for item in value))
                           for value in answers.values())):
            raise ValueError("answers must match all exact question strings")
        return {"behavior": "allow", "updatedInput": {**original, "answers": answers}}
    tool = entry["tool_name"] or ""
    if sandbox == "read-only" and tool in {"Edit", "Write", "NotebookEdit", "MultiEdit"}:
        raise ValueError("approval for this tool is outside read-only scope")
    if "updatedInput" in response and response["updatedInput"] != entry["input"]:
        raise ValueError("permission approval cannot change tool input")
    return {"behavior": "allow", "updatedInput": entry["input"]}


class Controller:
    def __init__(self, state_dir, session_id, cwd, sandbox, proc=None, journal=None,
                 total_until=None, lifecycle=None, ownership=None, protected_paths=()):
        if lifecycle is None:
            raise ValueError("native lifecycle binding is required")
        lifecycle.validate_live()
        self.lifecycle = lifecycle
        self.session_id = session_id
        self.run_id = journal.run_id if journal else None
        self.journal = journal
        self.cwd = cwd
        self.sandbox = sandbox
        self.proc = proc
        self.protected_paths = tuple(Path(path).resolve() for path in protected_paths)
        self._owns_guard = ownership is None
        self.ownership = ownership or SessionOwnership(state_dir, session_id, cwd)
        if self._owns_guard:
            if journal is None:
                self.ownership.close()
                raise ValueError("controller ownership requires a run journal")
            self.ownership.bind(journal)
        self.path = self.ownership.socket_path
        self.token_path = self.ownership.token_path
        self.token = secrets.token_hex(32)
        self.sock = None
        try:
            fd = worker_runtime.open_private_fd(self.token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as token_file:
                self.ownership.record_handle("token", self.token_path)
                token_file.write(self.token)
                token_file.flush()
                os.fsync(token_file.fileno())
            self.sock = worker_runtime.bind_control_socket(self.ownership)
            self.sock.listen(8)
            self.sock.settimeout(0.25)
        except BaseException:
            if self.sock is not None:
                self.sock.close()
            self.ownership.remove_handles()
            if self._owns_guard:
                self.ownership.close()
            raise
        self.lock = threading.RLock()
        self.terminal_lock = threading.Lock()
        self.stdin_lock = threading.Lock()
        self.pending = {}
        self.responded = {}
        self.responding = set()
        self.input_failure = None
        self.submitted = 0
        self.completed = 0
        self.prompts = []
        self.acked = 0
        self.cancelled = False
        self.finished = False
        self.cancel_at = None
        self.phase = "starting"
        self.stop_reason = None
        self.total_until = total_until
        self.closed = False
        self.handlers = set()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        try:
            self.thread.start()
        except BaseException:
            self.sock.close()
            self.ownership.remove_handles()
            if self._owns_guard:
                self.ownership.close()
            raise

    def protects_input(self, value):
        if not self.protected_paths:
            return False
        if isinstance(value, dict):
            return any(self.protects_input(item) for item in value.values())
        if isinstance(value, list):
            return any(self.protects_input(item) for item in value)
        if isinstance(value, str):
            text = os.path.normcase(value)
            if os.name == "nt" and any(var in text for var in (
                    "$env:claude_code_tmpdir", "$env:tmpdir", "$env:temp", "$env:tmp",
                    "%claude_code_tmpdir%", "%tmpdir%", "%temp%", "%tmp%")):
                return True
            for protected in self.protected_paths:
                # Include its containing runtime path to cover directory/glob reads.
                if (os.path.normcase(str(protected.parent)) in text or protected.name in text
                        or "$CLAUDE_CODE_TMPDIR" in value or "$TMPDIR" in value):
                    return True
            try:
                candidate = (Path(self.cwd) / value).expanduser().resolve()
                return any(candidate == path or candidate in path.parents for path in self.protected_paths)
            except (OSError, ValueError):
                return False
        return False

    def attach_process(self, proc):
        with self.lock:
            self._check_stop_locked(time.monotonic())
            if self.cancelled:
                raise ValueError("turn was stopped before Claude launched")
            self.proc = proc

    def _check_stop_locked(self, now):
        # Success is committed once. Events for a completed owner cannot rewrite
        # its terminal result; cancellation observed before commit always wins.
        if self.phase != "terminal" and not self.cancelled:
            reason = self.lifecycle.check_stop_reason()
            if reason is None and self.total_until is not None and now >= self.total_until:
                reason = "timeout"
            if reason:
                self.cancelled = True
                self.cancel_at = now
                self.stop_reason = reason
                self.phase = "stopping"
                self.pending.clear()
        return self.stop_reason

    def check_stop(self):
        with self.lock:
            return self._check_stop_locked(time.monotonic())

    def _receipt_locked(self):
        return {"phase": self.phase, "protocol_version": 2}

    def mark_ready(self):
        with self.lock:
            self._check_stop_locked(time.monotonic())
            if self.cancelled or self.phase != "starting":
                raise ValueError("turn stopped before Claude initialization")
            self.phase = "running"

    def mark_finishing(self, interrupt_requested=None):
        with self.lock:
            with self.terminal_lock:
                self._check_stop_locked(time.monotonic())
                if (self.cancelled or self.input_failure or
                        (interrupt_requested is not None and interrupt_requested.is_set())):
                    return False
                self.finished = True
                self.phase = "finishing"
                return True

    def commit_terminal(self, success=False, interrupt_requested=None):
        with self.lock:
            with self.terminal_lock:
                if self.phase == "terminal":
                    return not self.cancelled and self.stop_reason is None and not self.input_failure
                if not success:
                    self._check_stop_locked(time.monotonic())
                    self.phase = "terminal"
                    return False
                try:
                    # Hook marker publication takes the same owner/relay locks.
                    # This read and terminal switch form one short commit, with
                    # no journal writes, process waits or cleanup under the guard.
                    with self.lifecycle.commit_guard():
                        self._check_stop_locked(time.monotonic())
                        if (self.cancelled or self.stop_reason or self.input_failure or
                                (interrupt_requested is not None and interrupt_requested.is_set())):
                            return False
                        self.phase = "terminal"
                        return True
                except Exception:
                    # A failed guard cannot establish that this turn remains
                    # owned. Commit a stable failure for the normal journal and
                    # cleanup path instead of leaking an exception or success.
                    self.cancelled = True
                    self.cancel_at = self.cancel_at or time.monotonic()
                    self.stop_reason = self.stop_reason or "Codex lifecycle unavailable"
                    self.pending.clear()
                    self.phase = "terminal"
                    return False

    def record_input_failure(self, reason):
        # This short lock also arbitrates final success. The lifecycle lock can be
        # held by journal I/O, so taking it here would break the five-second send budget.
        with self.terminal_lock:
            if self.phase != "terminal" and self.input_failure is None:
                self.input_failure = reason

    def get_input_failure(self):
        with self.terminal_lock:
            return self.input_failure

    def _write_windows_pipe(self, fd, payload, deadline):
        # select() only accepts sockets on Windows. Bound even an anonymous
        # pipe write on Python 3.11, where set_blocking cannot change its mode.
        # After a timeout no other request may interleave with the pending
        # frame. The main loop terminates the Job, releasing the blocked writer.
        done = queue.Queue(maxsize=1)
        def write():
            try:
                pending = memoryview(payload)
                while pending:
                    size = os.write(fd, pending)
                    if size <= 0:
                        raise OSError("Claude input stream closed")
                    pending = pending[size:]
            except OSError as exc:
                done.put(exc)
            else:
                done.put(None)
        threading.Thread(target=write, daemon=True).start()
        try:
            error = done.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            error = TimeoutError("Claude input write timed out")
        if error is not None:
            self.record_input_failure("Claude input write failed: " + str(error))
            raise error

    def send(self, value, before_write=None):
        deadline = time.monotonic() + 5
        if not self.stdin_lock.acquire(timeout=max(0, deadline - time.monotonic())):
            raise TimeoutError("Claude input write timed out waiting for the input lock")
        try:
            if self.proc is None or self.proc.poll() is not None or self.proc.stdin.closed:
                raise ValueError("Claude is no longer accepting input")
            if os.name == "nt" and self.get_input_failure():
                raise ValueError("Claude input stream failed")
            if before_write is not None:
                before_write(deadline)
            payload = (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8")
            if time.monotonic() >= deadline:
                raise TimeoutError("Claude input write timed out")
            try:
                fd = self.proc.stdin.fileno()
            except (AttributeError, io.UnsupportedOperation):
                # In-memory fake streams used by offline contract tests.
                self.proc.stdin.write(payload.decode("utf-8"))
                self.proc.stdin.flush()
                return
            if os.name == "nt":
                return self._write_windows_pipe(fd, payload, deadline)
            os.set_blocking(fd, False)
            while payload:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Claude input write timed out")
                _, writable, _ = select.select([], [fd], [], remaining)
                if not writable:
                    raise TimeoutError("Claude input write timed out")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Claude input write timed out")
                try:
                    size = os.write(fd, payload)
                except BlockingIOError:
                    continue
                if size <= 0:
                    raise OSError("Claude input stream closed")
                payload = payload[size:]
        finally:
            self.stdin_lock.release()

    def submit(self, text, name=None, resumed=False, steering=False, redacted=False):
        def reserve(deadline):
            if not self.lock.acquire(timeout=max(0, deadline - time.monotonic())):
                raise TimeoutError("Claude input write timed out waiting for lifecycle state")
            try:
                self._check_stop_locked(time.monotonic())
                if self.cancelled or self.finished:
                    raise ValueError("turn stopped before prompt submission")
                with self.terminal_lock:
                    if self.input_failure:
                        raise ValueError("turn has an input failure")
                self.submitted += 1
                self.prompts.append(text)
            finally:
                self.lock.release()
        try:
            self.send(user_message(text), before_write=reserve)
        except (OSError, ValueError) as exc:
            if str(exc) != "turn stopped before prompt submission":
                self.record_input_failure("Claude task write failed: " + str(exc))
            raise
        emit("worker.request", session_id=self.session_id, name=name, resumed=resumed,
             steering=steering, status="submitted_to_cli_stdin",
             text=text, sha256=digest(text), redacted=redacted)

    def acknowledge(self, text):
        with self.lock:
            if self.acked < len(self.prompts) and self.prompts[self.acked] == text:
                self.acked += 1
                return True
            return False

    def add_request(self, event):
        request_id = event.get("request_id")
        request = event.get("request") or {}
        if self.protects_input(request.get("input")):
            self.send({"type": "control_response", "response": {
                "subtype": "success", "request_id": event.get("request_id"),
                "response": {"behavior": "deny", "message": "connection snapshot is private"}}})
            return
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("Claude request lacks ID")
        with self.lock:
            if request_id in self.pending or request_id in self.responded:
                raise ValueError("duplicate Claude request ID")
            tool = request.get("tool_name")
            entry = {"request_id": request_id,
                     "kind": "question" if tool == "AskUserQuestion" else "permission",
                     "tool_name": tool, "input": request.get("input"),
                     "request": request}
            self.pending[request_id] = entry
        emit("worker.input_required", session_id=self.session_id, **entry)

    def cancel_request(self, request_id):
        with self.lock:
            removed = self.pending.pop(request_id, None)
        if removed:
            emit("worker.input_cancelled", session_id=self.session_id, request_id=request_id)

    def handle(self, data):
        if self.closed:
            raise ValueError("control channel is closed")
        if not secrets.compare_digest(str(data.get("token", "")), self.token):
            raise ValueError("invalid control credential")
        if data.get("session_id") != self.session_id or Path(data.get("cwd", "")).expanduser().resolve() != self.cwd:
            raise ValueError("session or project mismatch")
        if not self.run_id or data.get("run_id") != self.run_id:
            raise ValueError("run ID does not match this active turn")
        if self.journal.manifest.get("cwd") != str(self.cwd):
            raise ValueError("run journal does not match this project")
        op = data.get("op")
        if op == "poll":
            if not self.journal:
                raise ValueError("event journal is unavailable")
            after, limit = data.get("after", 0), data.get("limit", 20)
            if (type(after) is not int or type(limit) is not int
                    or after < 0 or not 1 <= limit <= 100):
                raise ValueError("invalid event cursor or page size")
            with self.lock:
                with self.journal.lock:
                    if after > self.journal.seq:
                        raise ValueError("event cursor is ahead of this run")
                    page = read_events(self.journal.root.parent, self.session_id,
                                       self.run_id, after=after, limit=limit)
                self._check_stop_locked(time.monotonic())
                return {"status": ("cancelled" if self.cancelled else
                                   self.phase),
                        "session_id": self.session_id, "run_id": self.run_id,
                        "pending": _redact_public(list(self.pending.values()))[0],
                        **self._receipt_locked(), **page}
        if op == "status":
            with self.lock:
                self._check_stop_locked(time.monotonic())
                return {"status": "cancelled" if self.cancelled else self.phase,
                        "session_id": self.session_id, "run_id": self.run_id,
                        "pid": self.proc.pid if self.proc else None,
                        "submitted": self.submitted, "completed": self.completed,
                        "acknowledged": self.acked,
                        "pending": _redact_public(list(self.pending.values()))[0],
                        **self._receipt_locked()}
        if op == "heartbeat":
            raise ValueError("heartbeat is unsupported by native lifecycle protocol 2")
        if op == "cancel":
            notify_backend = False
            with self.lock:
                self._check_stop_locked(time.monotonic())
                if self.phase == "terminal":
                    return {"status": "already_finished", "session_id": self.session_id}
                if not self.cancelled:
                    self.cancelled = True
                    self.cancel_at = time.monotonic()
                    self.pending.clear()
                    self.phase = "stopping"
                    self.stop_reason = "cancelled"
                    notify_backend = self.proc is not None
            if notify_backend:
                threading.Thread(target=self._send_interrupt, daemon=True).start()
            return {"status": "cancel_requested", "session_id": self.session_id}
        if op == "steer":
            text = data.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("steering must contain nonempty text")
            with self.lock:
                self._check_stop_locked(time.monotonic())
                if self.phase == "starting":
                    raise ValueError("Claude backend is not ready for steering")
                if self.cancelled or self.finished:
                    raise ValueError("turn is cancelled or finished")
            actual_prompt, redacted = _redact_public(build_steering_prompt(text))
            self.submit(actual_prompt, steering=True, redacted=redacted)
            with self.lock:
                self._check_stop_locked(time.monotonic())
                if self.cancelled or self.finished:
                    raise ValueError("turn stopped while steering was submitted")
            return {"status": "submitted", "session_id": self.session_id,
                    "sha256": digest(actual_prompt)}
        if op == "respond":
            request_id, response = data.get("request_id"), data.get("response")
            if not isinstance(request_id, str) or not isinstance(response, dict):
                raise ValueError("respond requires request ID and JSON object")
            with self.lock:
                self._check_stop_locked(time.monotonic())
                if self.phase == "starting":
                    raise ValueError("Claude backend is not ready for responses")
                if self.cancelled:
                    raise ValueError("turn is cancelled")
                if self.finished:
                    raise ValueError("turn is finished")
                if request_id in self.responded:
                    if self.responded[request_id] == response:
                        return {"status": "already_handled", "request_id": request_id}
                    raise ValueError("request already answered differently")
                if request_id in self.responding:
                    raise ValueError("request response is already in progress")
                entry = self.pending.get(request_id)
                if entry is None:
                    raise ValueError("unknown or stale request ID")
                decision = validate_answer(entry, response, self.sandbox)
                self.responding.add(request_id)
            try:
                self.send({"type": "control_response", "response": {
                    "subtype": "success", "request_id": request_id, "response": decision}})
            except BaseException:
                with self.lock:
                    self.responding.discard(request_id)
                raise
            with self.lock:
                self.responding.discard(request_id)
                self._check_stop_locked(time.monotonic())
                if self.cancelled or self.finished:
                    raise ValueError("turn stopped while response was submitted")
                if request_id not in self.pending:
                    raise ValueError("request was cancelled while response was submitted")
                self.responded[request_id] = response
                self.pending.pop(request_id)
            emit("worker.input_response", session_id=self.session_id, request_id=request_id,
                 kind=entry["kind"], behavior=decision["behavior"])
            return {"status": "submitted", "request_id": request_id}
        raise ValueError("unknown control operation")

    def _send_interrupt(self):
        try:
            self.send({"type": "control_request", "request_id": "claude-cancel-" + str(uuid4()),
                       "request": {"subtype": "interrupt"}})
        except (OSError, ValueError):
            pass

    def serve(self):
        while not self.closed:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self.lock:
                self.handlers = {thread for thread in self.handlers if thread.is_alive()}
                handler = threading.Thread(target=self._serve_connection, args=(conn,), daemon=True)
                self.handlers.add(handler)
                handler.start()

    def _serve_connection(self, conn):
        with conn:
            conn.settimeout(8)
            try:
                raw = conn.makefile("rb").readline(1_000_001)
                if not raw or len(raw) > 1_000_000:
                    raise ValueError("invalid control message length")
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("control message must be a JSON object")
                reply = {"ok": True, **self.handle(data)}
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                reply = {"ok": False, "error": str(exc)}
            try:
                conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode())
            except OSError:
                pass

    def close(self):
        if self.closed:
            return getattr(self, "cleanup_ok", True)
        self.closed = True
        self.cleanup_ok = False
        try:
            self.sock.close()
            self.thread.join(timeout=1)
            with self.lock:
                handlers = tuple(self.handlers)
            deadline = time.monotonic() + 5
            for handler in handlers:
                handler.join(timeout=max(0, deadline - time.monotonic()))
            self.ownership.remove_handles()
            self.cleanup_ok = True
        except (OSError, ValueError) as exc:
            emit("worker.progress", status="cleanup_unconfirmed", reason=str(exc))
        finally:
            if self._owns_guard:
                self.ownership.close()
        return self.cleanup_ok


def claude_command(name, sandbox, session_id, resume, executable, plugin_dirs=(), mcp_configs=(),
                   *, connection=None, settings_path=None):
    if connection is None or settings_path is None:
        raise ValueError("a frozen connection snapshot is required")
    cmd = [executable, "-p", "--verbose", "--input-format", "stream-json",
           "--output-format", "stream-json", "--replay-user-messages",
           "--forward-subagent-text", "--permission-mode", "manual",
           "--permission-prompt-tool", "stdio", *connection.model_args(), "--name", name,
           "--settings", connection.settings_argument(settings_path), "--system-prompt-snapshot", "off",
           "--append-system-prompt", "All Agent children and grandchildren must use claude- names. Respect the current task scope and configured agent models."]
    if os.name == "nt":
        # A resumed transcript lives in a per-session, sandbox-writable home.
        # Only the host's preflight can supply the user's connection settings.
        cmd += ["--setting-sources", "project,local"]
    if sandbox == "read-only":
        cmd += ["--disallowedTools", "Edit,Write,NotebookEdit,MultiEdit"]
    for path in plugin_dirs:
        cmd += ["--plugin-dir", str(Path(path).expanduser().resolve())]
    if mcp_configs:
        cmd.append("--strict-mcp-config")
    for path in mcp_configs:
        cmd += ["--mcp-config", str(Path(path).expanduser().resolve())]
    cmd += ["--resume", session_id] if resume else ["--session-id", session_id]
    return cmd


def sandbox_command(command, cwd, state_dir, runtime_dir, mode, launcher=SANDBOX, *,
                    data_dir=None, token_path=None):
    """Confine the complete Claude process, including tools, hooks and MCPs."""
    fs = {":root": "read", str(runtime_dir): "write",
          str(state_dir / "control_tokens"): "deny",
          str(state_dir / "events"): "deny",
          str(state_dir / "codex-lifecycle"): "deny"}
    if os.name == "nt":
        if data_dir is None:
            raise ValueError("a private Claude session directory is required for the Windows sandbox")
        fs[str(data_dir)] = "write"
        fs[str(cwd)] = "read"
    else:
        claude_home = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")).expanduser().resolve()
        for name in ("projects", "sessions", "file-history", "session-env", "shell-snapshots",
                     "tasks", "telemetry", "cache"):
            fs[str(claude_home / name)] = "write"
    if mode == "workspace-write":
        fs[str(cwd)] = "write"
        for protected in (".git", ".codex", ".agents", ".claude"):
            fs[str(cwd / protected)] = "read"
    profile = "claude_worker"
    if os.name == "nt":
        return worker_runtime.windows_sandbox_command(command, cwd, fs, profile, launcher, token_path)
    fs_toml = "{" + ",".join(json.dumps(key, ensure_ascii=False) + "=" + json.dumps(value)
                            for key, value in fs.items()) + "}"
    return [executable_path(launcher), "sandbox", "-P", profile, "-C", str(cwd),
            "-c", f"permissions.{profile}.filesystem=" + fs_toml,
            "-c", f"permissions.{profile}.network.enabled=true", *command]


def run_worker(name, cwd, task, timeout=1800, executable=CLAUDE,
               sandbox="read-only", resume=None, state_dir=None,
               context_files=(), plugin_dirs=(), mcp_configs=(), sandbox_launcher=SANDBOX,
               previous_run=None, lifecycle=None, connection=None, model_config=None):
    if sandbox not in ("read-only", "workspace-write"):
        raise ValueError("unsupported worker sandbox")
    if not 1 <= timeout <= 3600:
        raise ValueError("timeout must be between 1 and 3600 seconds")
    cwd = Path(cwd).expanduser().resolve()
    state_dir = state_directory(state_dir)
    if lifecycle is None:
        raise ValueError("native lifecycle binding is required")
    if lifecycle.backend != BACKEND:
        raise ValueError("Claude requires its own lifecycle binding")
    lifecycle.validate_live()
    session_id = canonical_id(resume) if resume else str(uuid4())
    if previous_run and not resume:
        raise ValueError("--previous-run requires --resume")
    with ExitStack() as resources:
        ensure_private_directory(state_dir)
        ownership = SessionOwnership(state_dir, session_id, cwd)
        resources.callback(ownership.close)
        signal_requested = SignalFlag()
        on_signal = signal_flag_handler(signal_requested)
        handled_signals = (signal.SIGINT, signal.SIGTERM)
        if hasattr(signal, "SIGHUP"):
            handled_signals += (signal.SIGHUP,)
        if hasattr(signal, "SIGBREAK"):
            handled_signals += (signal.SIGBREAK,)
        for sig in handled_signals:
            resources.callback(signal.signal, sig, signal.getsignal(sig))
            signal.signal(sig, on_signal)
        saved = None
        if resume:
            try:
                record = resources.enter_context(check_record(state_dir, session_id, cwd, lock=True))
                if os.name == "nt":
                    record.seek(0)
                    saved = json.load(record)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                emit("worker.failed", session_id=session_id, reason="cannot resume session: " + str(exc))
                return 1
        else:
            ensure_private_directory(state_dir)
        if previous_run:
            task += "\n\n" + previous_run_context(state_dir, session_id,
                                                     previous_run, cwd)
        connection = connection if connection is not None else resolve_connection(
            cwd, model_override=load_model_override(BACKEND, model_config))
        prior_secrets = worker_runtime._snapshot_secrets
        worker_runtime._snapshot_secrets = tuple(connection.secret_values)
        resources.callback(setattr, worker_runtime, "_snapshot_secrets", prior_secrets)
        runtime = str(worker_runtime.make_temp_runtime("claude-worker-runtime-"))
        def remove_unbound_runtime():
            if ownership.owner is None and Path(runtime).exists():
                shutil.rmtree(runtime)
        resources.callback(remove_unbound_runtime)
        settings_path = connection.write_settings(Path(runtime))
        for context in context_files:
            context_path = Path(context).expanduser().resolve()
            if context_path == Path(settings_path).resolve() or Path(runtime) in context_path.parents:
                raise ValueError("connection snapshot cannot be supplied as tool context")
        prompt, prompt_redacted = _redact_public(build_prompt(name, sandbox, task, context_files))
        env = connection.child_environment(os.environ.copy())
        env["CLAUDE_CODE_SDK_READS_SESSION_STATE"] = "1"
        env["TMPDIR"] = runtime
        env["CLAUDE_CODE_TMPDIR"] = runtime
        data_dir = directory_id = None
        if os.name == "nt":
            data_dir, directory_id = worker_runtime.native_data_directory(state_dir, BACKEND, session_id, saved)
            env.update(CLAUDE_CONFIG_DIR=str(data_dir), TEMP=runtime, TMP=runtime)
        cmd = claude_command(name, sandbox, session_id, bool(resume), executable_path(executable),
                             plugin_dirs, mcp_configs, connection=connection,
                             settings_path=settings_path)
        journal = EventJournal(state_dir, session_id, cwd, lifecycle=lifecycle)
        resources.callback(_deactivate_journal, journal)
        resources.callback(journal.close)
        _activate_journal(journal)
        ownership.bind(journal, runtime, settings_path)
        with journal.lock:
            journal.manifest["connection"] = connection.metadata
            journal.manifest["configured_model"] = connection.model
            journal.manifest["configured_effort"] = connection.effort
            journal.manifest["observed_models"] = []
            journal.manifest["cli_version"] = None
            journal.manifest["observed_effort"] = None
            journal.manifest["timeout_seconds"] = timeout
            _write_private_json(journal.meta_path, journal.manifest)
        if ownership.recovered:
            emit("worker.progress", status="stale_controls_recovered", previous_run=ownership.recovered)
        def record_observed(model):
            if not isinstance(model, str) or not model:
                return
            with journal.lock:
                if model not in journal.manifest["observed_models"]:
                    journal.manifest["observed_models"].append(model)
                    _write_private_json(journal.meta_path, journal.manifest)
        try:
            cleanup_events(state_dir, confirm=True, protected=((session_id, journal.run_id),))
        except (OSError, ValueError, json.JSONDecodeError):
            pass  # Maintenance cannot prevent a scoped Claude turn from starting.
        deadline = time.monotonic() + timeout
        try:
            controller = Controller(state_dir, session_id, cwd, sandbox, journal=journal,
                                    total_until=deadline, lifecycle=lifecycle, ownership=ownership,
                                    protected_paths=(settings_path,))
        except (OSError, ValueError) as exc:
            emit("worker.failed", reason="control startup failed: " + str(exc))
            journal.finish("failed")
            return 1
        emit("worker.started", name=name, backend=BACKEND,
             run_ref=run_reference(journal.manifest),
             connection=connection.metadata, model=connection.model, effort=connection.effort,
             timeout_seconds=timeout, sandbox=sandbox, cwd=str(cwd), phase="starting", **lifecycle.metadata)
        emit("worker.control", session_id=session_id, socket=str(controller.path), phase="starting")
        if controller.check_stop():
            emit("worker.failed", reason=controller.stop_reason)
            journal.finish("cancelled")
            controller.close()
            return 1
        with journal.lock:
            journal.manifest["backend_state"] = "starting"
            _write_private_json(journal.meta_path, journal.manifest)
        try:
            if sandbox_launcher:
                cmd = sandbox_command(cmd, cwd, state_dir, Path(runtime), sandbox, sandbox_launcher,
                                      data_dir=data_dir, token_path=ownership.token_path)
            options = dict(cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)
            if os.name == "nt":
                from windows_runtime import popen_job
                proc = popen_job(cmd, **options)
            else:
                proc = subprocess.Popen(cmd, start_new_session=True, **options)
        except (OSError, ValueError, RuntimeError) as exc:
            with journal.lock:
                journal.manifest["backend_state"] = "not_started"
                _write_private_json(journal.meta_path, journal.manifest)
            emit("worker.failed", reason="Claude launch failed: " + str(exc))
            journal.finish("failed")
            controller.close()
            return 1
        tracker = None
        outcome = "aborted"
        cleanup_confirmed = False
        try:
            tracker = worker_runtime.track_process(proc, on_change=journal.record_processes)
            try:
                controller.attach_process(proc)
            except ValueError:
                if not controller.cancelled:
                    raise
                # Cancellation can win between Popen and attachment. Continue to
                # the normal bounded failure path without sending init or task input.
            events = queue.Queue()
            def reader(pipe, kind):
                try:
                    for line in pipe:
                        events.put((kind, line))
                except (OSError, UnicodeError):
                    if kind == "stdout":
                        controller.record_input_failure("Claude output stream failed")
                finally:
                    events.put((kind, None))
            for pipe, kind in ((proc.stdout, "stdout"), (proc.stderr, "stderr")):
                threading.Thread(target=reader, args=(pipe, kind), daemon=True).start()
            failure = None
            final = None
            results = 0
            eof = set()
            init_id = "claude-init-" + str(uuid4())
            init_ack = False
            session_seen = False
            initial_sent = False
            init_prompt_generation = 0
            results_at_last_init = 0
            saw_user_replay = False
            last_result_at = None
            last_result_generation = 0
            in_flight = {}
            background_agents = set()
            session_state = None
            shutdown_at = None
            signal_consumed = False
            def consume_signal():
                nonlocal failure, signal_consumed
                if not signal_requested.is_set() or signal_consumed:
                    return
                signal_consumed = True
                prior_reason = controller.stop_reason
                reply = controller.handle({"op": "cancel", "session_id": session_id,
                                           "run_id": journal.run_id, "cwd": str(cwd),
                                           "token": controller.token})
                if reply["status"] != "already_finished":
                    reason = controller.stop_reason
                    failure = failure or prior_reason or (
                        reason if reason != "cancelled" else "cancelled by signal")
            init = {"type": "control_request", "request_id": init_id,
                    "request": {"subtype": "initialize", "hooks": {
                        "PreToolUse": [{"matcher": ".*", "hookCallbackIds": ["claude_policy"], "timeout": 60}]}}}
            if not controller.cancelled:
                try:
                    controller.send(init)
                except (OSError, ValueError) as exc:
                    failure = "Claude initialization write failed: " + str(exc)
            while True:
                consume_signal()
                if getattr(tracker, "cleanup_reported", False):
                    failure = "cleanup_unconfirmed: owned process termination could not be confirmed"
                    break
                now = time.monotonic()
                controller.check_stop()
                if controller.cancelled:
                    failure = failure or controller.stop_reason or "cancelled"
                    if controller.cancel_at and now - controller.cancel_at >= 3:
                        stop_group(proc, tracker)
                if not failure:
                    failure = controller.get_input_failure()
                if now >= deadline and not failure:
                    failure = "timeout"
                    controller.handle({"op": "cancel", "session_id": session_id,
                                       "run_id": journal.run_id, "cwd": str(cwd),
                                       "token": controller.token})
                if (session_seen and not failure and last_result_at is not None
                        and now - last_result_at >= 1.5
                        and not in_flight and not background_agents
                        and session_state in (None, "idle")):
                    with controller.lock:
                        if (not controller.pending
                                and last_result_generation >= controller.submitted
                                and (not saw_user_replay or controller.acked >= controller.submitted)):
                            if controller.mark_finishing(interrupt_requested=signal_requested):
                                break
                if failure and shutdown_at is None and (not controller.cancel_at
                                                        or now - controller.cancel_at >= 0.5):
                    stop_group(proc, tracker)
                    shutdown_at = time.monotonic() + 3
                if shutdown_at is not None and now >= shutdown_at:
                    break
                if proc.poll() is not None and events.empty() and len(eof) == 2:
                    break
                try:
                    kind, line = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                if line is None:
                    eof.add(kind)
                    continue
                if kind == "stderr":
                    continue  # stderr can contain provider details; never emit it
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    failure = failure or "malformed Claude event stream"
                    continue
                typ = event.get("type")
                if typ == "control_response":
                    if event.get("response", {}).get("request_id") == init_id:
                        init_ack = event.get("response", {}).get("subtype") == "success"
                        if not init_ack:
                            failure = "Claude hook initialization failed"
                            stop_group(proc, tracker)
                        elif not initial_sent and not controller.cancelled and not failure:
                            try:
                                controller.submit(prompt, name=name, resumed=bool(resume),
                                                  redacted=prompt_redacted)
                                initial_sent = True
                            except (OSError, ValueError) as exc:
                                failure = (controller.stop_reason or
                                           "initial task write failed: " + str(exc))
                elif typ == "system" and event.get("subtype") == "init":
                    if event.get("session_id") != session_id:
                        failure = "Claude session ID mismatch"
                        stop_group(proc, tracker)
                        continue
                    if session_seen:
                        # A restored session can repeat its initial metadata. Live
                        # queued input can also start another turn in this process.
                        # Each such init consumes one submitted prompt, and needs
                        # a result since the previous accepted turn init. Replays
                        # can precede that result, so ack/result counts do not map
                        # one-to-one to prompts (some inputs are coalesced).
                        with controller.lock:
                            controller._check_stop_locked(time.monotonic())
                            init_input_fault = controller.get_input_failure()
                            active_init = (init_ack and initial_sent and not failure
                                           and not signal_requested.is_set()
                                           and not controller.cancelled and not controller.finished
                                           and not init_input_fault
                                           and controller.phase == "running")
                            redundant_resume_init = bool(resume) and active_init and results == 0
                            next_turn_init = (active_init
                                              and controller.submitted > init_prompt_generation
                                              and results > results_at_last_init)
                        if redundant_resume_init:
                            continue
                        if next_turn_init:
                            init_prompt_generation += 1
                            results_at_last_init = results
                            # Require a new result, including at EOF, rather than
                            # letting the settling window deliver the old answer.
                            last_result_at = None
                            last_result_generation = 0
                            final = None
                            emit("worker.progress", status="turn_started",
                                 prompt_generation=init_prompt_generation)
                            continue
                        consume_signal()
                        failure = (failure or controller.stop_reason or init_input_fault
                                   or "duplicate Claude init event")
                        stop_group(proc, tracker)
                        continue
                    if not init_ack or not initial_sent or controller.cancelled:
                        failure = failure or "Claude init arrived outside the active handshake"
                        stop_group(proc, tracker)
                        continue
                    if not resume:
                        try:
                            record = resources.enter_context(create_record(state_dir, session_id, cwd, connection.model))
                            if directory_id is not None:
                                entry = session_record(session_id, cwd, connection.model)
                                entry["native_data_directory_id"] = directory_id
                                record.seek(0)
                                json.dump(entry, record)
                                record.truncate()
                                record.flush()
                                os.fsync(record.fileno())
                        except (OSError, ValueError) as exc:
                            failure = "session registration failed: " + str(exc)
                            stop_group(proc, tracker)
                            continue
                    try:
                        controller.mark_ready()
                    except ValueError as exc:
                        failure = controller.stop_reason or str(exc)
                        stop_group(proc, tracker)
                        continue
                    session_seen = True
                    # Consume only the initial prompt: mark_ready() permits a
                    # concurrent steer to reserve the next generation already.
                    init_prompt_generation = 1
                    emit("worker.session", session_id=session_id, resumed=bool(resume))
                    record_observed(event.get("model"))
                    with journal.lock:
                        version = event.get("claude_code_version") or event.get("version")
                        effort = event.get("effort") if "effort" in event else event.get("effortLevel")
                        journal.manifest["cli_version"] = version if isinstance(version, str) else None
                        journal.manifest["observed_effort"] = effort if isinstance(effort, (str, int)) else None
                        _write_private_json(journal.meta_path, journal.manifest)
                    emit("worker.capabilities", session_id=session_id,
                         cli_version=journal.manifest["cli_version"],
                         observed_effort=journal.manifest["observed_effort"],
                         model=event.get("model"), permission_mode=event.get("permissionMode"),
                         tools=capability_names(event.get("tools")),
                         commands=capability_names(event.get("commands")),
                         agents=capability_names(event.get("agents")),
                         skills=capability_names(event.get("skills")),
                         plugins=capability_names(event.get("plugins")),
                         mcp_servers=capability_names(event.get("mcp_servers") or event.get("mcpServers")))
                elif typ == "control_request":
                    request = event.get("request") or {}
                    subtype = request.get("subtype")
                    if subtype == "hook_callback":
                        if request.get("callback_id") != "claude_policy":
                            failure = "unknown Claude hook callback"
                            stop_group(proc, tracker)
                            continue
                        hook_input = request.get("input") or {}
                        tool = hook_input.get("tool_name")
                        decision = policy_decision(tool, sandbox)
                        if controller.protects_input(hook_input.get("tool_input")):
                            decision = "deny"
                        payload = {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": decision,
                                   "permissionDecisionReason": "Claude worker scope policy"}}
                        effective_description = None
                        if tool in ("Agent", "Task"):
                            try:
                                updated_input = normalize_agent_input(hook_input.get("tool_input"))
                                payload["hookSpecificOutput"]["updatedInput"] = updated_input
                                effective_description = updated_input["description"]
                            except ValueError as exc:
                                decision = "deny"
                                payload["hookSpecificOutput"]["permissionDecision"] = "deny"
                                payload["hookSpecificOutput"]["permissionDecisionReason"] = str(exc)
                        try:
                            controller.send({"type": "control_response", "response": {
                                "subtype": "success", "request_id": event.get("request_id"),
                                "response": payload}})
                        except (OSError, ValueError) as exc:
                            failure = "Claude policy response write failed: " + str(exc)
                            stop_group(proc, tracker)
                            continue
                        emit("worker.progress", status="policy_" + decision, tool=tool,
                             tool_use_id=event.get("tool_use_id"),
                             parent_tool_use_id=event.get("parent_tool_use_id"),
                             child=bool(event.get("parent_tool_use_id")),
                             effective_description=effective_description,
                             subagent_type=(hook_input.get("tool_input") or {}).get("subagent_type"))
                    elif subtype == "can_use_tool":
                        if not session_seen:
                            failure = "permission request before Claude initialization"
                            stop_group(proc, tracker)
                        else:
                            controller.add_request(event)
                    else:
                        failure = "unknown Claude control request"
                        stop_group(proc, tracker)
                elif typ == "control_cancel_request":
                    if controller:
                        controller.cancel_request(event.get("request_id"))
                elif typ == "assistant":
                    if last_result_at is not None:
                        last_result_at = None
                    parent = event.get("parent_tool_use_id")
                    observed_model = event.get("message", {}).get("model")
                    record_observed(observed_model)
                    for block in event.get("message", {}).get("content", []):
                        if block.get("type") == "tool_use":
                            if not init_ack:
                                failure = "tool used before policy hook acknowledgement"
                                stop_group(proc, tracker)
                                continue
                            in_flight[block.get("id")] = block.get("name")
                            tool_input = block.get("input") or {}
                            emit("worker.progress", status="tool_started", tool=block.get("name"),
                                 tool_use_id=block.get("id"), parent_tool_use_id=parent,
                                 child=bool(parent), model=event.get("message", {}).get("model"),
                                 description=tool_input.get("description") if block.get("name") in ("Agent", "Task") else None,
                                 subagent_type=tool_input.get("subagent_type") if block.get("name") in ("Agent", "Task") else None)
                elif typ == "user":
                    content = event.get("message", {}).get("content")
                    replay_text = content if isinstance(content, str) else None
                    if isinstance(content, list) and all(isinstance(b, dict) and b.get("type") == "text" for b in content):
                        replay_text = "".join(b.get("text", "") for b in content)
                    if replay_text is not None:
                        saw_user_replay = controller.acknowledge(replay_text) or saw_user_replay
                    for block in content if isinstance(content, list) else []:
                        if block.get("type") == "tool_result":
                            tool_id = block.get("tool_use_id")
                            tool_name = in_flight.pop(tool_id, None)
                            content = block.get("content")
                            content_text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                            emit("worker.progress", status="tool_completed",
                                 tool=tool_name, tool_use_id=tool_id,
                                 parent_tool_use_id=event.get("parent_tool_use_id"),
                                 child=bool(event.get("parent_tool_use_id")),
                                 is_error=bool(block.get("is_error")),
                                 result_chars=len(content_text), result_sha256=digest(content_text))
                elif typ == "result":
                    results += 1
                    last_result_at = time.monotonic()
                    with controller.lock:
                        controller.completed = results
                        last_result_generation = controller.submitted
                    if event.get("session_id") != session_id:
                        failure = failure or "Claude result session ID mismatch"
                    if event.get("is_error") or event.get("subtype") != "success":
                        failure = failure or "Claude turn failed"
                    if not isinstance(event.get("result"), str):
                        failure = failure or "Claude result missing exact text"
                    else:
                        final = event["result"]
                    emit("worker.usage", usage=event.get("usage", {}),
                         model_usage=event.get("modelUsage", {}))
                elif typ == "system" and event.get("subtype") == "api_retry":
                    emit("worker.progress", status="api_retry", attempt=event.get("attempt"))
                elif typ == "system" and event.get("subtype") == "session_state_changed":
                    session_state = event.get("state")
                    emit("worker.progress", status="session_state", state=session_state)
                elif typ == "system" and event.get("subtype") == "task_started":
                    if event.get("task_type") in ("local_agent", "local_workflow") and event.get("task_id"):
                        background_agents.add(event["task_id"])
                        emit("worker.progress", status="child_started", task_id=event["task_id"])
                elif typ == "system" and event.get("subtype") in ("task_notification", "task_updated"):
                    task_id = event.get("task_id")
                    status = event.get("status") or (event.get("patch") or {}).get("status")
                    if task_id in background_agents and status in ("completed", "failed", "cancelled", "stopped"):
                        background_agents.remove(task_id)
                        emit("worker.progress", status="child_finished", task_id=task_id,
                             task_status=status)
            if proc.poll() is None and not getattr(tracker, "cleanup_reported", False):
                proc.stdin.close()
                finish_until = time.monotonic() + 8
                while proc.poll() is None:
                    consume_signal()
                    controller.check_stop()
                    if controller.cancelled:
                        failure = failure or controller.stop_reason or "cancelled"
                        stop_group(proc, tracker)
                        break
                    remaining = finish_until - time.monotonic()
                    if remaining <= 0:
                        stop_group(proc, tracker)
                        break
                    try:
                        proc.wait(timeout=min(0.1, remaining))
                    except subprocess.TimeoutExpired:
                        pass
            code = proc.poll()
            if code is None:
                failure = "cleanup_unconfirmed: live backend could not be safely terminated"
            consume_signal()
            input_fault = controller.get_input_failure()
            if (failure or input_fault or code or not init_ack or not initial_sent or not session_seen
                    or in_flight or background_agents or controller.pending
                    or results == 0 or last_result_generation < controller.submitted
                    or (saw_user_replay and controller.acked < controller.submitted)
                    or not final or not final.strip()):
                reason = (failure or input_fault or controller.stop_reason or
                          ("missing Claude init" if not session_seen else
                           "incomplete or empty Claude result"))
                if os.name == "nt" and reason == "missing Claude init":
                    reason += ("; check the native Claude and Codex versions, sandbox setup and project path. "
                               "Claude can reject paths under restricted user-profile folders before startup.")
                controller.commit_terminal()
                emit("worker.failed", session_id=session_id, exit_code=code, reason=reason)
                outcome = {"timeout": "timed_out", "cancelled": "cancelled", "cancelled by signal": "cancelled"}.get(
                               reason, "cancelled" if reason.startswith("Codex ") else "failed")
                return 1
            cleanup_confirmed = stop_group(proc, tracker)
            if not cleanup_confirmed:
                controller.commit_terminal()
                emit("worker.failed", session_id=session_id, exit_code=code,
                     reason="cleanup_unconfirmed: owned process termination could not be confirmed")
                outcome = "failed"
                return 1
            controls_closed = controller.close()
            if not controls_closed or not ownership.finish():
                controller.commit_terminal()
                emit("worker.failed", session_id=session_id, exit_code=code,
                     reason="cleanup_unconfirmed: owned runtime or control cleanup failed")
                outcome = "failed"
                return 1
            if not controller.commit_terminal(success=True, interrupt_requested=signal_requested):
                consume_signal()
                reason = (failure or controller.get_input_failure() or controller.stop_reason or
                          "turn stopped before result delivery")
                emit("worker.failed", session_id=session_id, exit_code=code, reason=reason)
                outcome = {"timeout": "timed_out", "cancelled": "cancelled",
                           "cancelled by signal": "cancelled"}.get(reason, "cancelled" if reason.startswith("Codex ") else "failed")
                return 1
            emit("worker.final", session_id=session_id, text=final, sha256=digest(final))
            outcome = "completed"
            return 0
        finally:
            if not cleanup_confirmed:
                stop_group(proc, tracker)
            if tracker is not None:
                tracker.close()
            if controller:
                controller.close()
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            # TextIO close can wait for a reader thread blocked on a live orphan.
            if proc.poll() is not None:
                proc.stdout.close()
                proc.stderr.close()
            ownership.finish(report=False)
            try:
                cleanup_events(state_dir, confirm=True, protected=((session_id, journal.run_id),))
            except (OSError, ValueError, json.JSONDecodeError):
                pass  # Preserve the actual terminal result if maintenance fails.
            journal.finish(outcome)


def control_client(args):
    session_id = canonical_id(args.session)
    cwd = Path(args.cwd).expanduser().resolve()
    state_dir = state_directory(args.state_dir)
    _verify_run_scope(state_dir, session_id, canonical_id(args.run), cwd)
    with ExitStack() as resources:
        if (state_dir / (session_id + ".json")).exists():
            resources.enter_context(check_record(state_dir, session_id, cwd))
        path = socket_directory(state_dir) / (session_id + ".sock")
        family, address = worker_runtime.control_address(path)
        data = {"op": args.control, "session_id": session_id,
                "run_id": canonical_id(args.run), "cwd": str(cwd)}
        if args.control == "poll":
            data.update({"after": args.after, "limit": args.limit})
        token_path = state_dir / "control_tokens" / (session_id + ".token")
        with _open_private(token_path) as token_handle:
            data["token"] = token_handle.read()
        if args.control == "steer":
            data["text"] = sys.stdin.read()
        if args.control == "respond":
            data["request_id"] = args.request_id
            data["response"] = json.load(sys.stdin)
        with socket.socket(family, socket.SOCK_STREAM) as conn:
            conn.settimeout(10)
            conn.connect(address)
            conn.sendall((json.dumps(data, ensure_ascii=False) + "\n").encode())
            result = json.loads(conn.makefile("r", encoding="utf-8").readline())
        if (args.control == "poll" and args.wait_ms and result.get("ok")
                and not result.get("events") and not result.get("pending")
                and not result.get("has_more") and result.get("phase") in ("starting", "running")):
            until = time.monotonic() + args.wait_ms / 1000
            while time.monotonic() < until:
                time.sleep(min(0.25, max(0, until - time.monotonic())))
                page = read_events(state_dir, session_id, data["run_id"],
                                   after=args.after, limit=args.limit)
                result.update(page)
                if page["events"] or page["has_more"]:
                    break
            try:
                with socket.socket(family, socket.SOCK_STREAM) as conn:
                    conn.settimeout(2)
                    conn.connect(address)
                    status_request = {**data, "op": "status"}
                    conn.sendall((json.dumps(status_request) + "\n").encode())
                    status = json.loads(conn.makefile("r", encoding="utf-8").readline())
                if status.get("ok"):
                    result.update({key: status[key] for key in ("phase", "status", "pending")
                                   if key in status})
            except (OSError, ValueError, json.JSONDecodeError):
                result.update({"phase": "terminal", "status": "terminal"})
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1


def read_launch_task():
    """Reject an incomplete task handoff before creating any worker state."""
    try:
        frame = json.load(sys.stdin)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("invalid or incomplete launch task handoff") from exc
    if not isinstance(frame, dict) or set(frame) != {"version", "task", "bytes", "sha256"}:
        raise ValueError("invalid launch task handoff")
    task = frame["task"]
    if (type(frame["version"]) is not int or frame["version"] != 1
            or not isinstance(task, str) or not task
            or task != task.strip() or type(frame["bytes"]) is not int
            or not isinstance(frame["sha256"], str)):
        raise ValueError("invalid launch task handoff")
    payload = task.encode("utf-8")
    if len(payload) != frame["bytes"] or hashlib.sha256(payload).hexdigest() != frame["sha256"]:
        raise ValueError("invalid launch task handoff")
    return task


def launch_worker(task, lifecycle):
    """Forward output while hooks and the total timeout govern the worker."""
    lifecycle.validate_live()
    command = [sys.executable, str(Path(__file__).resolve()),
               *(arg for arg in sys.argv[1:] if arg != "--launch"), "--worker-child"]
    payload = task.encode("utf-8")
    frame = json.dumps({"version": 1, "task": task, "bytes": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest()},
                       ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        if os.name == "nt":
            # Windows selectors only support sockets. The child writes to the
            # original output handles directly and journals every public event.
            command[1:1] = ["-X", "utf8", "-B"]
            with subprocess.Popen(command, stdin=subprocess.PIPE,
                                  creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) as proc:
                prior = signal.signal(signal.SIGBREAK, signal.default_int_handler)
                try:
                    try:
                        # A blocking Win32 process wait defers Python's
                        # console signal handlers until the worker has exited.
                        proc.communicate(frame, timeout=0.25)
                    except subprocess.TimeoutExpired:
                        while proc.poll() is None:
                            time.sleep(0.1)
                except KeyboardInterrupt:
                    # A new console process group ignores the parent's Ctrl+C.
                    # Send Ctrl+Break to this worker group so it can journal
                    # cancellation and finish its own Job and control cleanup.
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                    proc.wait()
                finally:
                    signal.signal(signal.SIGBREAK, prior)
                return proc.returncode
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        emit("worker.failed", reason="worker launch failed: " + str(exc))
        return 1
    try:
        try:
            proc.stdin.write(frame)
        except (BrokenPipeError, OSError):
            pass  # A partial frame is rejected by the child before it starts work.
        finally:
            try:
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        with selectors.DefaultSelector() as streams:
            for source, target in ((proc.stdout, 1), (proc.stderr, 2)):
                streams.register(source, selectors.EVENT_READ, target)
            forwarding = {1: True, 2: True}
            for target in forwarding:
                try:
                    os.set_blocking(target, False)
                except OSError:
                    pass
            while streams.get_map():
                for key, _ in streams.select():
                    chunk = os.read(key.fileobj.fileno(), 4096)
                    if not chunk:
                        streams.unregister(key.fileobj)
                        key.fileobj.close()
                    elif forwarding[key.data]:
                        try:
                            if os.write(key.data, chunk) != len(chunk):
                                forwarding[key.data] = False
                        except (BrokenPipeError, BlockingIOError, OSError):
                            forwarding[key.data] = False
        return proc.wait()
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream and not stream.closed:
                stream.close()


def main():
    if os.name == "nt":
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--name")
    parser.add_argument("--cwd")
    parser.add_argument("--state-dir", type=Path, help="private state shared with this run's hooks and controls")
    parser.add_argument("--model-config", help="project model selection TOML; absent models follow CLI defaults")
    parser.add_argument("--timeout", type=int)
    parser.add_argument("--connection-check", action="store_true",
                        help="read only the selected connection's public approval metadata")
    parser.add_argument("--expect-provider-id")
    parser.add_argument("--expect-endpoint")
    parser.add_argument("--sandbox", choices=("read-only", "workspace-write"), default="read-only")
    parser.add_argument("--owner-scope", metavar="UUID")
    parser.add_argument("--relay-scope", metavar="UUID")
    parser.add_argument("--resume", metavar="UUID")
    parser.add_argument("--previous-run", metavar="UUID")
    parser.add_argument("--context-file", action="append", default=[])
    parser.add_argument("--plugin-dir", action="append", default=[])
    parser.add_argument("--mcp-config", action="append", default=[])
    parser.add_argument("--launch", action="store_true",
                        help="run under a foreground transport with native lifecycle cleanup")
    parser.add_argument("--worker-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--control", metavar="{status,poll,steer,respond,cancel}")
    parser.add_argument("--events", action="store_true", help="read persisted public events without altering worker state")
    parser.add_argument("--acknowledge", action="store_true", help="acknowledge retrieval and readiness to display an exact terminal event")
    parser.add_argument("--cleanup", action="store_true", help="list or clear finished event records")
    parser.add_argument("--confirm", action="store_true", help="perform listed cleanup")
    parser.add_argument("--session", metavar="UUID")
    parser.add_argument("--run", metavar="UUID")
    parser.add_argument("--run-ref", help="public journal reference for control, events or acknowledgement")
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--wait-ms", type=int)
    parser.add_argument("--event-id", type=int)
    parser.add_argument("--complete", action="store_true", help="verify and retrieve one complete event")
    parser.add_argument("--output-file", help="create a private file containing the complete event JSON")
    parser.add_argument("--through", type=int)
    parser.add_argument("--sha256")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--max-bytes", type=int, default=16384)
    parser.add_argument("--request-id")
    checking_connection = any(arg.split("=", 1)[0] == "--connection-check" for arg in sys.argv[1:])
    if checking_connection:
        options = {arg.split("=", 1)[0] for arg in sys.argv[1:] if arg.startswith("-")}
        if options - {"--connection-check", "--cwd", "--model-config"}:
            parser.error("--connection-check accepts only --cwd and --model-config")
        parser.exit_on_error = False
        try:
            args, extra = parser.parse_known_args()
        except argparse.ArgumentError:
            parser.error("--connection-check accepts only --cwd PROJECT")
        if extra:
            parser.error("--connection-check accepts only --cwd PROJECT")
    else:
        args = parser.parse_args()
    if args.connection_check:
        if not args.cwd:
            parser.error("--connection-check requires --cwd")
        try:
            cwd = Path(args.cwd).expanduser().resolve()
            if not cwd.is_dir():
                raise ValueError("invalid cwd")
            print(json.dumps(resolve_connection(cwd, model_override=load_model_override(
                BACKEND, args.model_config)).public_metadata, ensure_ascii=False))
            return 0
        except (OSError, ValueError, UnicodeError):
            print(json.dumps({"ok": False, "error": "connection check failed"}), file=sys.stderr)
            return 1
    if args.control == "heartbeat":
        print(json.dumps({"ok": False, "error": "heartbeat is unsupported by native lifecycle protocol 2"}), file=sys.stderr)
        return 1
    if args.control and args.control not in ("status", "poll", "steer", "respond", "cancel"):
        parser.error("--control requires status, poll, steer, respond or cancel")
    if (args.complete or args.output_file is not None) and not args.events:
        parser.error("--complete and --output-file require --events")
    if args.run_ref is not None:
        if not (args.control or args.events or args.acknowledge):
            parser.error("--run-ref requires --control, --events or --acknowledge")
        try:
            args.session, args.run, args.cwd = resolve_run_reference(
                state_directory(args.state_dir), args.run_ref, args.session, args.run, args.cwd)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return 1
    if args.wait_ms is not None and (not 0 <= args.wait_ms <= 10000 or args.control != "poll"):
        parser.error("--wait-ms requires --control poll and a value from 0 to 10000")
    if args.previous_run and (not args.resume or args.control or args.events or args.acknowledge or args.cleanup):
        parser.error("--previous-run requires a worker invocation with --resume")
    if sum((bool(args.control), args.events, args.acknowledge, args.cleanup)) > 1:
        parser.error("Choose only one of --control, --events, --acknowledge or --cleanup")
    if (args.launch and args.worker_child) or ((args.launch or args.worker_child) and
            (args.control or args.events or args.acknowledge or args.cleanup)):
        parser.error("--launch and --worker-child require a worker invocation")
    if (args.expect_provider_id is not None or args.expect_endpoint is not None) and (
            args.control or args.events or args.acknowledge or args.cleanup):
        parser.error("--expect-provider-id and --expect-endpoint require a worker invocation")
    if args.model_config is not None and (args.control or args.events or args.acknowledge or args.cleanup):
        parser.error("--model-config requires a worker invocation or --connection-check")
    if args.cleanup:
        try:
            report = cleanup_events(state_directory(args.state_dir), session_id=args.session,
                                    confirm=args.confirm, manual=True)
            print(json.dumps(report, ensure_ascii=False))
            return 0 if all(item.get("deleted", True) for item in report["actions"]) else 1
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return 1
    if not args.cwd:
        parser.error("--cwd is required for a worker, control or event read")
    cwd = Path(args.cwd).expanduser().resolve()
    if args.acknowledge:
        if not args.session or not args.run or args.through is None or not args.sha256:
            parser.error("--acknowledge requires --session, --run, --through and --sha256")
        try:
            session_id, run_id = canonical_id(args.session), canonical_id(args.run)
            state_dir = state_directory(args.state_dir)
            _verify_run_scope(state_dir, session_id, run_id, cwd)
            report = acknowledge_events(state_dir, session_id, run_id,
                                        args.through, args.sha256)
            print(json.dumps(report, ensure_ascii=False))
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return 1
    if args.events:
        if not args.session or not args.run:
            parser.error("--events requires --session and --run")
        try:
            session_id, run_id = canonical_id(args.session), canonical_id(args.run)
            state_dir = state_directory(args.state_dir)
            _verify_run_scope(state_dir, session_id, run_id, cwd)
            report = read_events(state_dir, session_id, run_id,
                                 after=args.after, limit=args.limit,
                                 event_id=args.event_id, offset=args.offset,
                                 max_bytes=args.max_bytes, complete=args.complete,
                                 output_file=args.output_file)
            print(json.dumps(report, ensure_ascii=False))
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return 1
    if args.control:
        if not args.session or not args.run or (args.control == "respond" and not args.request_id):
            parser.error("--control requires --session and --run; respond also requires --request-id")
        try:
            return control_client(args)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return 1
    if not args.name or not args.name.startswith("claude-") or any(ord(c) < 32 for c in args.name):
        parser.error("--name must start with claude- and contain no control characters")
    if (args.launch or args.worker_child) and args.timeout is None:
        parser.error("--launch and --worker-child require explicit --timeout between 1 and 3600 seconds")
    timeout = args.timeout if args.timeout is not None else 1800
    if not cwd.is_dir() or not 1 <= timeout <= 3600:
        parser.error("Use an existing cwd and timeout between 1 and 3600 seconds")
    if not args.expect_provider_id or not args.expect_endpoint:
        parser.error("worker launch requires --expect-provider-id and --expect-endpoint")
    if not args.owner_scope or not args.relay_scope:
        parser.error("worker launch requires --owner-scope and --relay-scope")
    try:
        connection = resolve_connection(cwd, model_override=load_model_override(
            BACKEND, args.model_config)).require_destination(args.expect_provider_id, args.expect_endpoint)
    except ConnectionError as exc:
        emit("worker.failed", reason=str(exc))
        return 1
    except (OSError, ValueError, UnicodeError):
        emit("worker.failed", reason="connection resolution failed")
        return 1
    try:
        state_dir = state_directory(args.state_dir)
        lifecycle = LifecycleBinding(state_dir, args.owner_scope, args.relay_scope)
        lifecycle.validate_live()
    except (OSError, ValueError) as exc:
        emit("worker.failed", reason=str(exc))
        return 1
    if args.worker_child:
        try:
            task = read_launch_task()
        except ValueError as exc:
            emit("worker.failed", reason=str(exc))
            return 1
    else:
        if sys.stdin.isatty():
            parser.error("Pass a task on stdin")
        task = sys.stdin.read().strip()
        if not task:
            parser.error("Task must not be empty")
    try:
        if args.launch:
            return launch_worker(task, lifecycle)
        return run_worker(args.name, cwd, task, timeout, sandbox=args.sandbox, state_dir=state_dir,
                          resume=args.resume, context_files=args.context_file,
                          plugin_dirs=args.plugin_dir, mcp_configs=args.mcp_config,
                          previous_run=args.previous_run, lifecycle=lifecycle, connection=connection)
    except (OSError, ValueError, UnicodeError) as exc:
        emit("worker.failed", reason=str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
