#!/usr/bin/env python3
"""Render this checkout's Codex roles and hooks with literal development paths."""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path, PureWindowsPath
import shlex
import sys

from runtime_paths import executable_path


def powershell_literal(value):
    # PowerShell recognises typographic single quotes as quote delimiters too.
    return "'" + "".join(char * 2 if char in "'‘’‚‛" else char for char in value) + "'"


def render_configuration(root, target, state, *, roles=None, environ=None, inherit_model=False):
    """Bind templates to an installation without writing or loading user configuration."""
    environment = os.environ if environ is None else environ
    windows = sys.platform == "win32"
    if windows and roles is not None and roles & {"claude-relay", "agy-relay"}:
        raise ValueError("Claude Code and AGY Relay rendering requires macOS")
    rendered = {}
    for source in sorted((root / "agents").glob("*.toml")):
        if roles is not None and source.stem not in roles:
            continue
        if windows and source.stem in ("claude-relay", "agy-relay"):
            continue
        template = source.read_text(encoding="utf-8")
        if inherit_model:
            template = "\n".join(line for line in template.splitlines()
                                  if not line.startswith("model = ")) + "\n"
        if source.stem in ("claude-relay", "opencode-relay", "agy-relay"):
            cli = source.stem.removesuffix("-relay")
            worker = target / "agents" / "bin" / (cli + "_worker.py")
            manual = target / "agents" / (cli + "-worker.md")
            bindings = {"worker_python": sys.executable, "worker_script": str(worker), "worker_state": str(state)}
            exports = {}
            for command in (cli, "codex"):
                key = f"EXTERNAL_SUBAGENT_{command.upper()}_BIN"
                if key in environment:
                    exports[key] = executable_path(command, environment)
            if cli == "claude" and "EXTERNAL_SUBAGENT_CLAUDE_CONNECTION" in environment:
                selection = environment["EXTERNAL_SUBAGENT_CLAUDE_CONNECTION"]
                if selection not in ("direct", "cc-switch"):
                    raise ValueError("Claude connection must be direct or cc-switch")
                exports["EXTERNAL_SUBAGENT_CLAUDE_CONNECTION"] = selection
            if cli == "opencode" and "EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE" in environment:
                selection = environment["EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE"]
                if selection not in ("0", "1"):
                    raise ValueError("OpenCode free-only setting must be 0 or 1")
                exports["EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE"] = selection
            if windows and cli == "opencode":
                selection = environment.get("EXTERNAL_SUBAGENT_WINDOWS_SANDBOX", "host")
                if selection not in ("host", "elevated"):
                    raise ValueError("Windows Relay sandbox selection must be host or elevated")
                exports["EXTERNAL_SUBAGENT_WINDOWS_SANDBOX"] = selection
            if windows:
                shell = [f"${key} = {powershell_literal(value)}" for key, value in bindings.items()]
                shell.extend(f"$env:{key} = {powershell_literal(value)}" for key, value in exports.items())
            else:
                shell = [f"{key}={shlex.quote(value)}" for key, value in bindings.items()]
                shell.extend(f"export {key}={shlex.quote(value)}" for key, value in exports.items())
            # Both markers occur inside a TOML multiline basic string. Escape
            # their contents before insertion, including quotes in directory names.
            template = template.replace("@WORKER_SHELL@", json.dumps("\n".join(shell), ensure_ascii=False)[1:-1])
            template = template.replace("@WORKER_MANUAL@", json.dumps(str(manual), ensure_ascii=False)[1:-1])
        rendered[Path("agents") / source.name] = template

    script = str(target / "agents/bin/codex_lifecycle.py")
    if windows:
        command = (f"& {powershell_literal(sys.executable)} -X utf8 -B {powershell_literal(script)} "
                   f"--hook --state-dir {powershell_literal(str(state))}")
        # Hosts without an active shell can dispatch through cmd.exe. Encode the
        # PowerShell payload so both shells pass literal paths to the same script.
        powershell = str(PureWindowsPath(os.environ.get("SystemRoot", r"C:\Windows")) /
                         "System32/WindowsPowerShell/v1.0/powershell.exe")
        if any(char in powershell for char in ' \t&|<>^%!"\'$()`'):
            powershell = "powershell.exe"
        payload = b64encode((command + "\nexit $LASTEXITCODE").encode("utf-16-le")).decode("ascii")
        override = f"{powershell} -NoProfile -NonInteractive -EncodedCommand {payload}"
    else:
        command = shlex.join([sys.executable, "-B", script, "--hook", "--state-dir", str(state)])
    hooks = json.loads((root / "config/hooks.json").read_text(encoding="utf-8"))
    hook_roles = {"opencode-relay"} if windows and roles is None else roles
    for entries in hooks["hooks"].values():
        for entry in entries:
            if hook_roles is not None and "matcher" in entry:
                entry["matcher"] = "^(" + "|".join(sorted(hook_roles)) + ")$"
            for hook in entry["hooks"]:
                if hook.get("type") == "command":
                    hook["command"] = hook["command"].replace("@LIFECYCLE_COMMAND@", command)
                    if windows:
                        hook["commandWindows"] = override
    rendered[Path("hooks.json")] = json.dumps(hooks, ensure_ascii=False, indent=2) + "\n"
    return rendered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path,
                        help="owner-only worker state shared by these hooks and roles")
    parser.add_argument("--target-root", type=Path,
                        help="runtime installation containing agents/bin (default: this checkout)")
    parser.add_argument("--output-dir", type=Path,
                        help="directory for the rendered files (default: config/rendered in this checkout)")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    target = args.target_root.expanduser().resolve() if args.target_root else root
    state = args.state_dir.expanduser().absolute()
    output = args.output_dir.expanduser().resolve() if args.output_dir else root / "config" / "rendered"
    rendered = render_configuration(root, target, state)
    (output / "agents").mkdir(parents=True, exist_ok=True)
    for name, contents in rendered.items():
        (output / name).write_text(contents, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
