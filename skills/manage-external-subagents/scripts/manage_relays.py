#!/usr/bin/env python3
"""Preview or apply known Relay bindings in a local Codex home."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import tomllib


BACKENDS = {"claude": "direct", "opencode": "configured", "agy": "configured"}
NATIVE_FIELDS = ("model", "model_provider", "model_reasoning_effort")
RUNTIME_MODULES = (
    "render_dev_config", "runtime_paths", "codex_lifecycle", "model_selection", "worker_runtime",
    "claude_connection", "claude_worker", "opencode_connection", "opencode_worker", "agy_connection", "agy_worker",
)
MODEL_DEFAULTS = b'[claude-code]\n\n[opencode]\n\n[agy]\nmodel = "gemini-4-hydrogen"\n'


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
                    command = hook.get("command")
                    if isinstance(command, str) and any(name in command for name in ("codex_lifecycle.py", "ds_lifecycle.py")):
                        return True
    return False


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
    if args.action == "install" and sys.platform != "darwin":
        raise ValueError("Bundled Relay installation requires macOS. Use configure-subagents for native Codex roles.")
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
            or manifest["roles"].keys() - BACKENDS.keys()):
        raise ValueError(f"Unrecognized Relay ownership record in {manifest_path}")
    roles = manifest["roles"]
    paths = {cli: home / "agents" / f"{cli}-relay.toml" for cli in BACKENDS}
    if args.action == "status":
        managed = {}
        for cli, entry in roles.items():
            managed[cli] = {"connection": entry["connection"], "role_present": paths[cli].is_file()}
            if "keychain_service" in entry:
                managed[cli]["keychain_service"] = entry["keychain_service"]
        return {**reported, "managed": managed,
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
        artifacts = [Path("agents/bin") / f"{module}.py" for module in RUNTIME_MODULES]
        artifacts += [Path("agents") / f"{backend}-worker.md" for backend in BACKENDS]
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
    return {**reported, "cli": cli, "connection": roles.get(cli, {}).get("connection"),
            "applied": bool(args.apply and changes), "changed": [str(item) for item in changes]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "install", "remove"))
    parser.add_argument("cli", nargs="?", choices=BACKENDS)
    parser.add_argument("--codex-home", type=Path, default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
    parser.add_argument("--connection", choices=("direct", "cc-switch", "configured", "free", "keychain"))
    parser.add_argument("--agy-keychain-service", help="Read AGY's API key from this macOS Keychain service at launch")
    parser.add_argument("--relay-model", help="Codex transport model ID")
    parser.add_argument("--relay-effort", choices=("none", "low", "medium", "high", "xhigh", "max", "ultra"))
    parser.add_argument("--apply", action="store_true", help="Write changes. Omit to preview")
    args = parser.parse_args()
    if (args.action == "status") == bool(args.cli):
        parser.error("Provide a CLI name only for install or remove")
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
        print(json.dumps(manage(args), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
