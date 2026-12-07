#!/usr/bin/env python3
"""Bind external worker runs to explicit Codex hook scopes; store metadata only."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time
from uuid import UUID, uuid4

from runtime_paths import state_directory as default_state_directory

PROTOCOL_VERSION = 2
RELAY_ROLE = "claude-relay"
BACKEND_ROLES = {"claude-code": RELAY_ROLE, "opencode": "opencode-relay", "agy": "agy-relay"}
LEGACY_RELAY_ROLES = {"CC-Relay", "DS-Relay"}
MAX_RECORD_BYTES = 16384


def _identifier(value, field):
    if (not isinstance(value, str) or not value or len(value) > 512
            or any(ord(c) < 32 for c in value)):
        raise ValueError("invalid lifecycle " + field)
    return value


def _scope(value):
    try:
        canonical = str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("lifecycle scope must be an explicit UUID") from exc
    if canonical != value:
        raise ValueError("lifecycle scope must be an explicit UUID")
    return canonical


def _parent_turn(event):
    """Use identity fields from the hook's own rollout, including in a fork with history."""
    path = event.get("transcript_path")
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError("missing native Relay transcript path")
    with open(path, "rb") as stream:
        header = json.loads(stream.readline())
        meta = header.get("payload", {})
        if (header.get("type") != "session_meta" or meta.get("id") != event["agent_id"]
                or meta.get("session_id") != event["session_id"]):
            raise ValueError("native Relay transcript identity mismatch")
        source = meta.get("source")
        spawn = source.get("subagent", {}).get("thread_spawn", {}) if isinstance(source, dict) else {}
        if (spawn.get("depth") != 1 or spawn.get("parent_thread_id") != event["session_id"]
                or spawn.get("agent_role") != event["agent_type"]):
            raise ValueError("Relay must be freshly spawned by its direct root owner")
        for line in stream:
            if b'"task_started"' not in line:
                continue
            record = json.loads(line)
            payload = record.get("payload", {})
            if (record.get("type") == "event_msg" and payload.get("type") == "task_started"
                    and payload.get("turn_id") == event["turn_id"]):
                attribution = payload.get("turn_attribution") or {}
                if attribution.get("turn_id") == event["turn_id"]:
                    return _identifier(attribution.get("parent_turn_id"), "parent_turn_id")
                break
    raise ValueError("native parent turn attribution unavailable for this Relay start")


def _directory(path, create=False):
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError("lifecycle directory must be owner-only and not a symlink")


def _read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > MAX_RECORD_BYTES):
            raise ValueError("invalid private lifecycle record")
        value = json.loads(handle.read(MAX_RECORD_BYTES + 1))
    if not isinstance(value, dict):
        raise ValueError("lifecycle record must be an object")
    return value


def _create(path, value):
    """Publish a complete, immutable record once; concurrent publishers agree."""
    temporary = path.with_name("." + path.name + "." + str(uuid4()) + ".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path, follow_symlinks=False)
            return True
        except FileExistsError:
            _read(path)
            return False
    finally:
        temporary.unlink(missing_ok=True)


class ScopeRegistry:
    def __init__(self, state_dir, create=False):
        self.state_dir = Path(state_dir).expanduser()
        _directory(self.state_dir, create)
        self.root = self.state_dir / "codex-lifecycle"
        for name in ("", "scopes", "indexes", "ended", "locks"):
            _directory(self.root / name, create)

    @staticmethod
    def key(kind, session_id, turn_id, agent_id=None):
        identity = [kind, _identifier(session_id, "session_id"),
                    _identifier(turn_id, "turn_id"), agent_id]
        if kind == "relay":
            _identifier(agent_id, "agent_id")
        return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()

    def find(self, kind, session_id, turn_id, agent_id=None):
        key = self.key(kind, session_id, turn_id, agent_id)
        path = self.root / "indexes" / (key + ".json")
        try:
            index = _read(path)
        except FileNotFoundError:
            return None
        scope = _scope(index.get("scope"))
        record = self.read_scope(scope)
        if (record["kind"] != kind or record["session_id"] != session_id
                or record["turn_id"] != turn_id
                or record.get("agent_id") != agent_id):
            raise ValueError("lifecycle index identity mismatch")
        return scope

    def register(self, kind, session_id, turn_id, cwd, agent_id=None, agent_type=None, *, owner_scope=None):
        key = self.key(kind, session_id, turn_id, agent_id)
        with self._lock_keys(key):
            if (self.root / "ended" / (key + ".json")).exists():
                raise ValueError("Codex lifecycle turn already ended")
            current = self.find(kind, session_id, turn_id, agent_id)
            if current:
                existing = self.read_scope(current)
                if kind == "relay" and existing.get("agent_type") != agent_type:
                    raise ValueError("lifecycle role mismatch")
                if existing.get("owner_scope") != owner_scope:
                    raise ValueError("lifecycle owner mismatch")
                if self.ending(current):
                    raise ValueError("Codex lifecycle scope already ended")
                return current
            scope = str(uuid4())
            record = {"protocol_version": PROTOCOL_VERSION, "scope": scope,
                      "kind": kind, "session_id": session_id, "turn_id": turn_id,
                      "cwd": str(Path(_identifier(cwd, "cwd")).expanduser().resolve()),
                      "created_at": time.time()}
            if kind == "relay":
                record["agent_id"] = agent_id
                if agent_type is not None:
                    record["agent_type"] = agent_type
                if agent_type in BACKEND_ROLES.values():
                    record["owner_scope"] = _scope(owner_scope)
            _create(self.root / "scopes" / (scope + ".json"), record)
            _create(self.root / "indexes" / (key + ".json"), {"scope": scope})
            return scope

    def read_scope(self, scope):
        scope = _scope(scope)
        record = _read(self.root / "scopes" / (scope + ".json"))
        if (record.get("protocol_version") != PROTOCOL_VERSION
                or record.get("scope") != scope or record.get("kind") not in ("owner", "relay")):
            raise ValueError("unsupported lifecycle scope record")
        _identifier(record.get("session_id"), "session_id")
        _identifier(record.get("turn_id"), "turn_id")
        if record["kind"] == "relay":
            _identifier(record.get("agent_id"), "agent_id")
        return record

    def lock_scopes(self, *scopes, timeout=1):
        """Serialize end publication and final commit, never backend work or I/O."""
        return self._lock_keys(*(_scope(value) for value in scopes), timeout=timeout)

    @contextmanager
    def _lock_keys(self, *keys, timeout=1):
        deadline = time.monotonic() + timeout
        _directory(self.root / "locks")
        with ExitStack() as handles:
            for key in sorted(set(keys)):
                path = self.root / "locks" / (key + ".lock")
                fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
                handles.callback(os.close, fd)
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077):
                    raise ValueError("invalid private lifecycle lock")
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise ValueError("lifecycle arbitration timed out")
                        time.sleep(0.005)
                handles.callback(fcntl.flock, fd, fcntl.LOCK_UN)
            yield

    def end(self, kind, session_id, turn_id, event_name, agent_id=None):
        key = self.key(kind, session_id, turn_id, agent_id)
        with self._lock_keys(key, timeout=2):
            scope = self.find(kind, session_id, turn_id, agent_id)
            if scope is None:
                # A tool-woken parent may stop before its Relay's SubagentStart.
                _create(self.root / "ended" / (key + ".json"), {"hook_event_name": event_name})
                return None
            with self.lock_scopes(scope, timeout=2):
                _create(self.root / "ended" / (scope + ".json"),
                        {"scope": scope, "hook_event_name": event_name, "ended_at": time.time()})
            return scope

    def ending(self, scope):
        try:
            value = _read(self.root / "ended" / (_scope(scope) + ".json"))
        except FileNotFoundError:
            return None
        if value.get("scope") != scope:
            raise ValueError("lifecycle end identity mismatch")
        return value


class LifecycleBinding:
    def __init__(self, state_dir, owner_scope, relay_scope, agent_id=None, *, backend="claude-code"):
        if backend not in BACKEND_ROLES:
            raise ValueError("unsupported lifecycle backend")
        self.backend = backend
        self.registry = ScopeRegistry(state_dir)
        self.owner_scope, self.relay_scope = _scope(owner_scope), _scope(relay_scope)
        self.owner = self.registry.read_scope(self.owner_scope)
        self.relay = self.registry.read_scope(self.relay_scope)
        actual_agent = agent_id if agent_id is not None else os.environ.get("CODEX_THREAD_ID")
        _identifier(actual_agent, "CODEX_THREAD_ID")
        if (self.owner["kind"] != "owner" or self.relay["kind"] != "relay"
                or self.owner["session_id"] != self.relay["session_id"]
                or self.relay["agent_id"] != actual_agent):
            raise ValueError("owner/relay lifecycle identity mismatch")
        if self.relay.get("agent_type") != BACKEND_ROLES[backend]:
            raise ValueError("new worker runs require a fresh " + BACKEND_ROLES[backend] + " binding")
        if self.relay.get("owner_scope") != self.owner_scope:
            raise ValueError("owner/relay lifecycle identity mismatch: exact parent turn required")
        self.metadata = {"protocol_version": PROTOCOL_VERSION,
                         "owner_scope": self.owner_scope, "relay_scope": self.relay_scope,
                         "owner_session_id": self.owner["session_id"],
                         "owner_turn_id": self.owner["turn_id"],
                         "relay_agent_id": self.relay["agent_id"],
                         "relay_turn_id": self.relay["turn_id"]}
        self.validate_live()

    def check_stop_reason(self):
        try:
            # A missing/corrupt registry is a failure, never permission to run unbound.
            for part in (self.registry.state_dir, self.registry.root,
                         self.registry.root / "scopes", self.registry.root / "ended",
                         self.registry.root / "locks"):
                _directory(part)
            if (self.registry.read_scope(self.owner_scope) != self.owner
                    or self.registry.read_scope(self.relay_scope) != self.relay):
                return "Codex lifecycle unavailable"
            owner = self.registry.ending(self.owner_scope)
            if owner:
                if owner.get("hook_event_name") == "Interrupt":
                    return "Codex owner interrupted"
                if owner.get("hook_event_name") == "Stop":
                    return "Codex owner ended"
                return "Codex lifecycle unavailable"
            relay = self.registry.ending(self.relay_scope)
            if relay:
                if relay.get("hook_event_name") == "SubagentStop":
                    return "Codex relay ended"
                return "Codex lifecycle unavailable"
            return None
        except (OSError, ValueError, TypeError):
            return "Codex lifecycle unavailable"

    def validate_live(self):
        reason = self.check_stop_reason()
        if reason:
            raise ValueError(reason)

    def commit_guard(self):
        return self.registry.lock_scopes(self.owner_scope, self.relay_scope)


def handle_hook(event, state_dir=None):
    """Return small scope metadata for callers; CLI emits only valid hook output."""
    if not isinstance(event, dict):
        raise ValueError("hook input must be an object")
    name = event.get("hook_event_name")
    if name not in {"UserPromptSubmit", "SubagentStart", "Interrupt", "Stop", "SubagentStop"}:
        return {}
    child = "agent_id" in event
    if child:
        role = event.get("agent_type")
        if role not in BACKEND_ROLES.values() and not (name == "SubagentStop" and role in LEGACY_RELAY_ROLES):
            return {}
    if name in ("UserPromptSubmit", "Interrupt", "Stop") and child:
        return {}
    if name in ("SubagentStart", "SubagentStop") and not child:
        raise ValueError("subagent hook is missing its identity")
    session_id = _identifier(event.get("session_id"), "session_id")
    turn_id = _identifier(event.get("turn_id"), "turn_id")
    registry = ScopeRegistry(state_dir or default_state_directory(), create=True)
    if name == "UserPromptSubmit":
        scope = registry.register("owner", session_id, turn_id, event.get("cwd"))
        return {"owner_scope": scope}
    if name == "SubagentStart":
        agent_id = _identifier(event.get("agent_id"), "agent_id")
        parent_turn = _parent_turn(event)
        owner = registry.register("owner", session_id, parent_turn, event.get("cwd"))
        scope = registry.register("relay", session_id, turn_id, event.get("cwd"),
                                  agent_id, agent_type=role, owner_scope=owner)
        return {"relay_scope": scope, "owner_scope": owner}
    kind = "relay" if name == "SubagentStop" else "owner"
    scope = registry.end(kind, session_id, turn_id, name,
                         event.get("agent_id") if kind == "relay" else None)
    return {"ended_scope": scope} if scope else {}


def hook_output(event, result):
    if "relay_scope" in result:
        context = ("RELAY_LIFECYCLE_RELAY_SCOPE=" + result["relay_scope"] +
                   "\nRELAY_LIFECYCLE_OWNER_SCOPE=" + result["owner_scope"] +
                   "\nUse this native pair for this worker run.")
    elif event.get("hook_event_name") == "UserPromptSubmit" and "owner_scope" in result:
        context = ("RELAY_LIFECYCLE_OWNER_SCOPE=" + result["owner_scope"] +
                   ". Spawn a fresh external Relay for each run, including session resume.")
    else:
        return {}
    return {"hookSpecificOutput": {"hookEventName": event["hook_event_name"],
                                   "additionalContext": context}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hook", action="store_true", required=True)
    parser.add_argument("--state-dir", type=Path)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("hook input exceeds 4 MiB")
        event = json.loads(raw)
        result = handle_hook(event, args.state_dir)
        print(json.dumps(hook_output(event, result), ensure_ascii=False, separators=(",", ":")))
        return 0
    except (OSError, ValueError, TypeError) as exc:
        # Exception messages above contain only validation failures, never input text.
        print("Codex lifecycle hook failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
