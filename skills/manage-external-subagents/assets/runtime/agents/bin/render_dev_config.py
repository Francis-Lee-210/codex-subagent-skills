#!/usr/bin/env python3
"""Render this checkout's Codex roles and hooks with literal development paths."""
import argparse
import json
import os
from pathlib import Path
import shlex
import sys

from runtime_paths import executable_path


def render_configuration(root, target, state, *, roles=None, environ=None, inherit_model=False):
    """Bind templates to an installation without writing or loading user configuration."""
    environment = os.environ if environ is None else environ
    rendered = {}
    for source in sorted((root / "agents").glob("*.toml")):
        if roles is not None and source.stem not in roles:
            continue
        template = source.read_text(encoding="utf-8")
        if inherit_model:
            template = "\n".join(line for line in template.splitlines()
                                  if not line.startswith("model = ")) + "\n"
        if source.stem in ("claude-relay", "opencode-relay", "agy-relay"):
            cli = source.stem.removesuffix("-relay")
            worker = target / "agents" / "bin" / (cli + "_worker.py")
            manual = target / "agents" / (cli + "-worker.md")
            shell = [f"worker_python={shlex.quote(sys.executable)}",
                     f"worker_script={shlex.quote(str(worker))}",
                     f"worker_state={shlex.quote(str(state))}"]
            for command in (cli, "codex"):
                key = f"EXTERNAL_SUBAGENT_{command.upper()}_BIN"
                if key in environment:
                    shell.append(f"export {key}={shlex.quote(executable_path(command, environment))}")
            if cli == "claude" and "EXTERNAL_SUBAGENT_CLAUDE_CONNECTION" in environment:
                selection = environment["EXTERNAL_SUBAGENT_CLAUDE_CONNECTION"]
                if selection not in ("direct", "cc-switch"):
                    raise ValueError("Claude connection must be direct or cc-switch")
                shell.append(f"export EXTERNAL_SUBAGENT_CLAUDE_CONNECTION={selection}")
            if cli == "opencode" and "EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE" in environment:
                selection = environment["EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE"]
                if selection not in ("0", "1"):
                    raise ValueError("OpenCode free-only setting must be 0 or 1")
                shell.append(f"export EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE={selection}")
            # Both markers occur inside a TOML multiline basic string. Escape
            # their contents before insertion, including quotes in directory names.
            template = template.replace("@WORKER_SHELL@", json.dumps("\n".join(shell), ensure_ascii=False)[1:-1])
            template = template.replace("@WORKER_MANUAL@", json.dumps(str(manual), ensure_ascii=False)[1:-1])
        rendered[Path("agents") / source.name] = template

    command = shlex.join([sys.executable, "-B", str(target / "agents/bin/codex_lifecycle.py"),
                          "--hook", "--state-dir", str(state)])
    hooks = json.loads((root / "config/hooks.json").read_text(encoding="utf-8"))
    for entries in hooks["hooks"].values():
        for entry in entries:
            if roles is not None and "matcher" in entry:
                entry["matcher"] = "^(" + "|".join(sorted(roles)) + ")$"
            for hook in entry["hooks"]:
                if hook.get("type") == "command":
                    hook["command"] = hook["command"].replace("@LIFECYCLE_COMMAND@", command)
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
