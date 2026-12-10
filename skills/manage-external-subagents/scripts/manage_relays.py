#!/usr/bin/env python3
"""Inspect, preview or apply Relay bindings in a local Codex home."""
import argparse
from base64 import b64decode
from binascii import Error as InvalidBase64
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shlex
import sys
import tempfile
import tomllib


BACKENDS = {"claude": "direct", "opencode": "configured", "agy": "configured"}
NATIVE_FIELDS = ("model", "model_provider", "model_reasoning_effort")
SHARED_WORKER_MODULES = ("runtime_paths", "codex_lifecycle", "model_selection", "worker_runtime")
RUNTIME_MODULES = (
    "render_dev_config", *SHARED_WORKER_MODULES,
    "claude_connection", "claude_worker", "opencode_connection", "opencode_worker", "agy_connection", "agy_worker",
)
LIFECYCLE_EVENTS = ("UserPromptSubmit", "SubagentStart", "Interrupt", "Stop", "SubagentStop")
MODEL_DEFAULTS = b'[claude-code]\n\n[opencode]\n\n[agy]\nmodel = "gemini-4-hydrogen"\n'
POWERSHELL_LITERAL = r"'((?:[^'‘’‚‛]|''|‘‘|’’|‚‚|‛‛)*)'"
WINDOWS_HOOK = re.compile(f"& {POWERSHELL_LITERAL} -X utf8 -B {POWERSHELL_LITERAL}"
                          f" --hook --state-dir {POWERSHELL_LITERAL}\nexit \\$LASTEXITCODE")
WINDOWS_MODULES = ("windows_runtime", "windows_opencode_entry")
WINDOWS_SANDBOX_MODES = ("host", "elevated")


def unescape_powershell(value):
    for quote in "'‘’‚‛":
        value = value.replace(quote * 2, quote)
    return value


def read_file(path):
    if path.is_symlink():
        raise ValueError(f"Review symbolic link before changing {path}")
    return path.read_bytes() if path.exists() else None


def parse(contents, path):
    try:
        return (tomllib.loads if path.suffix == ".toml" else json.loads)(contents.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise ValueError(f"Invalid configuration format in {path}") from None


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def role_fingerprint(role):
    owned = {key: value for key, value in role.items() if key not in NATIVE_FIELDS}
    return hashlib.sha256(json_bytes(owned)).hexdigest()


def has_lifecycle_command(events):
    for groups in events.values():
        if not isinstance(groups, list):
            continue  # Hook trust and similar metadata are not command definitions.
        for group in groups:
            for hook in group.get("hooks", ()) if isinstance(group, dict) else ():
                if isinstance(hook, dict) and hook.get("type") == "command":
                    for key in ("command", "commandWindows", "command_windows"):
                        command = hook.get(key)
                        if isinstance(command, str):
                            if windows_command := decode_windows_hook(command):
                                command = windows_command
                            if any(name in command for name in ("codex_lifecycle.py", "ds_lifecycle.py")):
                                return True
    return False


def decode_windows_hook(source):
    prefix, separator, payload = source.partition(" -NoProfile -NonInteractive -EncodedCommand ")
    if separator and PureWindowsPath(prefix).name.lower() == "powershell.exe":
        try:
            return b64decode(payload, validate=True).decode("utf-16-le")
        except (InvalidBase64, UnicodeError):
            return None
    return None


def lifecycle_registered(groups, cli, expected_command, expected_python=None):
    windows = sys.platform == "win32"
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            continue
        matcher = group.get("matcher")
        if cli is not None:
            if (not isinstance(matcher, str) or not matcher.startswith("^(")
                    or not matcher.endswith(")$") or f"{cli}-relay" not in matcher[2:-2].split("|")):
                continue
        elif matcher is not None:
            continue
        for hook in group["hooks"]:
            if not isinstance(hook, dict) or hook.get("type") != "command":
                continue
            source = hook.get("commandWindows" if windows else "command")
            if not isinstance(source, str):
                continue
            if windows:
                match = WINDOWS_HOOK.fullmatch(decode_windows_hook(source) or "")
                if match is None:
                    continue
                python, script, state = map(unescape_powershell, match.groups())
                command = [python, "-B", script, "--hook", "--state-dir", state]
            else:
                try:
                    command = shlex.split(source)
                except ValueError:
                    continue
            if command[1:] == expected_command:
                python = Path(command[0])
                if (python.is_absolute() and python.is_file() and os.access(python, os.X_OK)
                        and (expected_python is None or python == expected_python)):
                    return True
    return False


def inspect_relay(cli, entry, role_path, target, state, hooks_path, hooks, hooks_issue):
    windows = sys.platform == "win32"
    issues = []
    worker_python = None
    role_present = role_path.is_file()
    try:
        contents = read_file(role_path)
        role = parse(contents, role_path) if contents is not None else None
    except (OSError, ValueError) as error:
        issues.append(str(error))
    else:
        if role is None:
            issues.append(f"Missing Relay role: {role_path}")
        else:
            instructions = role.get("developer_instructions")
            if not isinstance(instructions, str) or role.get("name") != f"{cli}-relay":
                issues.append(f"Invalid rendered Relay role: {role_path}")
            else:
                if role_fingerprint(role) != entry["fingerprint"]:
                    issues.append(f"Managed Relay role has local edits: {role_path}")
                bindings = {
                    "worker_python": "worker Python",
                    "worker_script": "worker script",
                    "worker_state": "worker state directory",
                }
                prefix = "$env:" if windows else "export "
                bindings.update({
                    f"{prefix}EXTERNAL_SUBAGENT_CODEX_BIN": "Codex CLI",
                    f"{prefix}EXTERNAL_SUBAGENT_{cli.upper()}_BIN": f"{cli} CLI",
                })
                assignments = {}
                for line in instructions.splitlines():
                    key, separator, value = line.partition("=")
                    if windows and not key.startswith("$env:"):
                        key = key.removeprefix("$")
                    if separator and key.strip() in bindings:
                        assignments[key.strip()] = value.strip()
                for key, label in bindings.items():
                    assignment = assignments.get(key, "")
                    if windows:
                        match = re.fullmatch(POWERSHELL_LITERAL, assignment)
                        words = [unescape_powershell(match[1])] if match else []
                    else:
                        try:
                            words = shlex.split(assignment)
                        except ValueError:
                            words = []
                    if len(words) != 1 or not Path(words[0]).is_absolute():
                        issues.append(f"Missing or invalid {label} binding in {role_path}")
                        continue
                    bound = Path(words[0])
                    if key == "worker_script":
                        if bound != target / "agents/bin" / f"{cli}_worker.py":
                            issues.append(f"Worker script binding points outside this installation: {role_path}")
                    elif key == "worker_state":
                        if bound != state:
                            issues.append(f"Worker state binding does not match {state}: {role_path}")
                    elif not bound.is_file() or not os.access(bound, os.X_OK):
                        issues.append(f"{label} is missing or not executable: {bound}")
                    elif windows and key == "worker_python":
                        worker_python = bound

    required_files = [target / "agents" / f"{cli}-worker.md"]
    modules = [*SHARED_WORKER_MODULES, f"{cli}_worker", f"{cli}_connection"]
    if windows:
        modules.extend(WINDOWS_MODULES)
    required_files.extend(target / "agents/bin" / f"{module}.py" for module in modules)
    for path in required_files:
        if not path.is_file() or not os.access(path, os.R_OK):
            issues.append(f"Missing or unreadable Relay file: {path}")

    if hooks_issue is not None:
        issues.append(hooks_issue)
    else:
        lifecycle = target / "agents/bin/codex_lifecycle.py"
        command = ["-B", str(lifecycle), "--hook", "--state-dir", str(state)]
        for event in LIFECYCLE_EVENTS:
            role = cli if event in ("SubagentStart", "SubagentStop") else None
            if not lifecycle_registered(hooks.get(event, []), role, command, worker_python):
                issues.append(f"{event} lacks a matching executable lifecycle hook in {hooks_path}")
    result = {"connection": entry["connection"], "role_present": role_present,
              "healthy": not issues, "issues": issues}
    if "keychain_service" in entry:
        result["keychain_service"] = entry["keychain_service"]
    if windows and cli == "opencode":
        result["windows_sandbox"] = entry.get("windows_sandbox", "host")
    return result


def write_file(path, contents):
    if contents is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".relay-", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(contents)
    try:
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def manage(args):
    windows = sys.platform == "win32"
    windows_sandbox = getattr(args, "windows_sandbox", None)
    if windows_sandbox is not None and not (windows and args.action == "install" and args.cli == "opencode"):
        raise ValueError("--windows-sandbox applies only to installing OpenCode Relay on native Windows")
    if args.action == "install" and sys.platform != "darwin" and not (windows and args.cli == "opencode"):
        raise ValueError("OpenCode Relay supports macOS and native Windows. Claude Code and AGY Relay require macOS.")
    home = args.codex_home.expanduser().resolve()
    target = home / "external-subagent"
    state = target / "state"
    manifest_path = target / "managed-relays.json"
    models_path = target / "config/models.toml"
    hooks_path = home / "hooks.json"
    reported = {"codex_home": str(home), "models_file": str(models_path), "state_dir": str(state)}
    for path in (target, home / "agents"):
        if path.is_symlink():
            raise ValueError(f"Review symbolic link before managing {path}")
    manifest_raw = read_file(manifest_path)
    manifest = parse(manifest_raw, manifest_path) if manifest_raw is not None else {"roles": {}, "hooks": {}}
    if (not isinstance(manifest, dict) or set(manifest) != {"roles", "hooks"}
            or not isinstance(manifest["roles"], dict) or not isinstance(manifest["hooks"], dict)
            or manifest["roles"].keys() - BACKENDS.keys()
            or any(not isinstance(groups, list) for groups in manifest["hooks"].values())):
        raise ValueError(f"Unrecognized Relay ownership record in {manifest_path}")
    roles = manifest["roles"]
    for entry in roles.values():
        if (not isinstance(entry, dict) or not isinstance(entry.get("connection"), str)
                or not isinstance(entry.get("fingerprint"), str)
                or ("keychain_service" in entry and not isinstance(entry["keychain_service"], str))
                or entry.get("windows_sandbox", "host") not in WINDOWS_SANDBOX_MODES):
            raise ValueError(f"Invalid role entry in {manifest_path}")
    paths = {cli: home / "agents" / f"{cli}-relay.toml" for cli in BACKENDS}
    if args.action in ("status", "doctor"):
        selected = args.cli if args.action == "doctor" else None
        selected_roles = {cli: entry for cli, entry in roles.items() if selected is None or selected == cli}
        issues = []
        if args.action == "doctor" and not selected_roles:
            if selected:
                issues.append(f"Relay is not managed by this installation: {selected}")
            else:
                issues.append(f"No managed Relays under {home}. Run status to see unmanaged roles or preview install <cli>.")
        hooks, hooks_issue = {}, None
        if selected_roles:
            try:
                contents = read_file(hooks_path)
                if contents is None:
                    hooks_issue = f"Missing lifecycle hook configuration: {hooks_path}"
                else:
                    document = parse(contents, hooks_path)
                    hooks = document.get("hooks") if isinstance(document, dict) else None
                    if not isinstance(hooks, dict) or any(not isinstance(groups, list) for groups in hooks.values()):
                        hooks_issue = f"Invalid lifecycle hook configuration: {hooks_path}"
            except (OSError, ValueError) as error:
                hooks_issue = str(error)
        managed = {cli: inspect_relay(cli, entry, paths[cli], target, state, hooks_path, hooks, hooks_issue)
                   for cli, entry in selected_roles.items()}
        return {**reported, "managed": managed, "issues": issues,
                "healthy": not issues and all(entry["healthy"] for entry in managed.values()),
                "unmanaged": [cli for cli, path in paths.items() if cli not in roles and path.exists()]}

    cli, action = args.cli, args.action
    path = paths[cli]
    role_raw = read_file(path)
    old = parse(role_raw, path) if role_raw is not None else None
    if role_raw is not None and cli not in roles:
        raise ValueError(f"Existing role is outside this installation. Review {path}")
    if role_raw is not None and role_fingerprint(old) != roles[cli]["fingerprint"]:
        raise ValueError(f"Review changes to the managed role before proceeding with {path}")
    if action == "remove" and cli not in roles:
        return {**reported, "changed": [], "applied": False}

    skill = Path(__file__).resolve().parents[1]
    source = skill / "assets/runtime"
    if not source.is_dir():
        source = skill.parents[1]
    if not (source / "agents/bin/render_dev_config.py").is_file():
        raise ValueError("Relay runtime is missing. Use the complete Skill bundle or source checkout")
    sys.path.insert(0, str(source / "agents/bin"))
    from render_dev_config import render_configuration
    from runtime_paths import executable_path

    originals = {path: role_raw, manifest_path: manifest_raw, hooks_path: read_file(hooks_path)}
    changes = {}
    if action == "install":
        previous = roles.get(cli, {})
        connection = args.connection or previous.get("connection", BACKENDS[cli])
        if args.agy_keychain_service is not None:
            connection = "keychain"
        valid = {"claude": {"direct", "cc-switch"}, "opencode": {"configured", "free"},
                 "agy": {"configured", "keychain"}}
        if connection not in valid[cli]:
            raise ValueError(f"Connection mode for {cli} must be one of {', '.join(sorted(valid[cli]))}")
        keychain_service = None
        if connection == "keychain":
            keychain_service = args.agy_keychain_service or previous.get("keychain_service")
            if not keychain_service:
                raise ValueError("AGY Keychain mode requires --agy-keychain-service")
        environment = {f"EXTERNAL_SUBAGENT_{program.upper()}_BIN": executable_path(program)
                       for program in (cli, "codex")}
        if cli == "claude":
            environment["EXTERNAL_SUBAGENT_CLAUDE_CONNECTION"] = connection
        if cli == "opencode":
            environment["EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE"] = "1" if connection == "free" else "0"
            if windows:
                windows_sandbox = windows_sandbox or previous.get("windows_sandbox", "host")
                environment["EXTERNAL_SUBAGENT_WINDOWS_SANDBOX"] = windows_sandbox
        role_name = f"{cli}-relay"
        rendered = render_configuration(source, target, state, roles={role_name}, environ=environment)
        role = rendered[Path("agents") / path.name]
        default = parse(role.encode(), path)
        native = {key: old[key] for key in NATIVE_FIELDS if old is not None and key in old}
        if old is None:
            native = {key: default[key] for key in NATIVE_FIELDS if key in default}
        if args.relay_model is not None:
            native["model"] = args.relay_model
        if args.relay_effort is not None:
            native["model_reasoning_effort"] = args.relay_effort
        header, instructions = role.split("developer_instructions = ", 1)
        header = "\n".join(line for line in header.splitlines() if line.split(" = ", 1)[0] not in NATIVE_FIELDS)
        generated = header + "\n" + "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in native.items())
        if keychain_service:
            lookup = f'/usr/bin/security find-generic-password -a "$USER" -s {shlex.quote(keychain_service)} -w'
            instructions = json.dumps(
                default["developer_instructions"]
                + "\nFor each launch or resume, keep shell tracing off and prefix the worker command with "
                + f'\nGEMINI_API_KEY="$({lookup})"\n'
                + "on the same shell command line. If the lookup fails, report that failure and keep "
                + "credential output in the command substitution.",
                ensure_ascii=False,
            ) + "\n"
        generated += "developer_instructions = " + instructions
        new_role = parse(generated.encode(), path)
        changes[path] = role_raw if old == new_role else generated.encode()
        roles[cli] = {"connection": connection, "fingerprint": role_fingerprint(new_role)}
        if keychain_service:
            roles[cli]["keychain_service"] = keychain_service
        if windows:
            roles[cli]["windows_sandbox"] = windows_sandbox
        if windows:
            modules = ("render_dev_config", *SHARED_WORKER_MODULES, *WINDOWS_MODULES,
                       "opencode_worker", "opencode_connection")
            manuals = ("opencode",)
        else:
            modules, manuals = RUNTIME_MODULES, BACKENDS
        artifacts = [Path("agents/bin") / f"{module}.py" for module in modules]
        artifacts += [Path("agents") / f"{backend}-worker.md" for backend in manuals]
        changes.update({target / relative: (source / relative).read_bytes() for relative in artifacts})
        if read_file(models_path) is None:
            changes[models_path] = MODEL_DEFAULTS
    else:
        changes[path] = None
        roles.pop(cli)

    original_hooks = originals[hooks_path]
    hooks_doc = parse(original_hooks, hooks_path) if original_hooks is not None else {"hooks": {}}
    if not isinstance(hooks_doc, dict) or not isinstance(hooks_doc.get("hooks", {}), dict):
        raise ValueError(f"Hook configuration must be an object in {hooks_path}")
    hooks = hooks_doc.setdefault("hooks", {})
    if any(not isinstance(groups, list) for groups in hooks.values()):
        raise ValueError(f"Hook event groups must be arrays in {hooks_path}")
    for event, owned_groups in manifest["hooks"].items():
        for group in owned_groups:
            matching = hooks.get(event, [])
            if matching.count(group) > 1:
                raise ValueError(f"Duplicate Relay hook for {event} in {hooks_path}")
            if group in matching:
                matching.remove(group)
                if not matching:
                    hooks.pop(event)
    config_path = home / "config.toml"
    config_raw = read_file(config_path)
    config = parse(config_raw, config_path) if config_raw is not None else {}
    if any(has_lifecycle_command(source_hooks) for source_hooks in (hooks, config.get("hooks", {}))):
        raise ValueError("An existing Relay lifecycle hook is outside this installation. Review it before continuing")
    if cli in roles and f"{cli}-relay" in config.get("agents", {}):
        raise ValueError(f"An inline role already declares {cli}-relay in {config_path}")
    new_groups = {}
    if roles:
        rendered = render_configuration(source, target, state, roles={f"{name}-relay" for name in roles}, environ={})
        new_groups = json.loads(rendered[Path("hooks.json")])["hooks"]
        for event, groups in new_groups.items():
            hooks.setdefault(event, []).extend(groups)
    manifest["hooks"] = new_groups
    changes[hooks_path] = json_bytes(hooks_doc)
    if original_hooks is not None and hooks_doc == parse(original_hooks, hooks_path):
        changes[hooks_path] = original_hooks
    changes[manifest_path] = json_bytes(manifest)

    for destination in changes:
        if not destination.resolve().is_relative_to(home):
            raise ValueError(f"Destination is outside the selected Codex home: {destination}")
        if destination not in originals:
            originals[destination] = read_file(destination)
        if (action == "install" and manifest_raw is None and destination.is_relative_to(target)
                and originals[destination] is not None and originals[destination] != changes[destination]):
            raise ValueError(f"Existing runtime file is outside this installation. Review {destination}")
    changes = {destination: contents for destination, contents in changes.items()
               if originals[destination] != contents}
    if args.apply and changes:
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        with ExitStack() as rollback:
            for destination, contents in changes.items():
                write_file(destination, contents)
                rollback.callback(write_file, destination, originals[destination])
            rollback.pop_all()
    result = {**reported, "cli": cli, "connection": roles.get(cli, {}).get("connection"),
              "applied": bool(args.apply and changes), "changed": [str(item) for item in changes]}
    if windows_sandbox is not None:
        result["windows_sandbox"] = windows_sandbox
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "doctor", "install", "remove"))
    parser.add_argument("cli", nargs="?", choices=BACKENDS)
    parser.add_argument("--codex-home", type=Path, default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
    parser.add_argument("--connection", choices=("direct", "cc-switch", "configured", "free", "keychain"))
    parser.add_argument("--agy-keychain-service", help="Read AGY's API key from this macOS Keychain service at launch")
    parser.add_argument("--windows-sandbox", choices=WINDOWS_SANDBOX_MODES,
                        help="Use the host sandbox or explicitly select elevated for this Windows OpenCode Relay")
    parser.add_argument("--relay-model", help="Codex transport model ID")
    parser.add_argument("--relay-effort", choices=("none", "low", "medium", "high", "xhigh", "max", "ultra"))
    parser.add_argument("--apply", action="store_true", help="Write changes. Omit to preview")
    args = parser.parse_args()
    if args.action == "status" and args.cli:
        parser.error("Use doctor to inspect a single CLI")
    if args.action in ("install", "remove") and not args.cli:
        parser.error("Provide a CLI name for install or remove")
    if args.action != "install" and any((args.connection, args.relay_model, args.relay_effort)):
        parser.error("Connection and transport model options apply only when installing")
    if args.agy_keychain_service is not None:
        if args.action != "install" or args.cli != "agy" or args.connection not in (None, "keychain"):
            parser.error("--agy-keychain-service applies only to an AGY Keychain installation")
        if not args.agy_keychain_service.strip() or any(ord(char) < 32 or ord(char) == 127 for char in args.agy_keychain_service):
            parser.error("Keychain service must be nonempty and contain no control characters")
    if args.relay_model is not None and (not args.relay_model.strip() or any(ord(char) < 32 for char in args.relay_model)):
        parser.error("Relay model ID must be nonempty and contain no control characters")
    try:
        result = manage(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.action == "doctor" and not result["healthy"]:
            raise SystemExit(1)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
