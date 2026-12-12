"""Locate the worker state and host executables independently of the task cwd."""
import os
from pathlib import Path
import platform
import shutil
import sys


def state_directory(override=None):
    if override is not None:
        return Path(override).expanduser().absolute()
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser() / "external-subagent-state"


def absolute_search_directories(search_path):
    """Ignore task-relative PATH entries and accept quoted Windows directories."""
    for entry in search_path.split(os.pathsep):
        if sys.platform == "win32" and entry.startswith('"') and entry.endswith('"'):
            entry = entry[1:-1]
        if os.path.isabs(entry):
            yield entry


def executable_path(command, environ=None):
    """Resolve before entering the CLI's sandbox or replacing its environment."""
    command = os.fspath(command)
    if command not in ("claude", "opencode", "agy", "codex"):
        return command  # An executable supplied by a Python caller.
    env = os.environ if environ is None else environ
    key = f"EXTERNAL_SUBAGENT_{command.upper()}_BIN"
    windows = sys.platform == "win32"
    if key in env:
        target = Path(env[key]).expanduser()
        if (not target.is_absolute() or not target.is_file() or not os.access(target, os.X_OK)
                or (windows and target.suffix.lower() != ".exe")):
            suffix = " (.exe on Windows)" if windows else ""
            raise ValueError(f"{key} must point to an absolute executable file{suffix}")
        return str(target)
    entries = absolute_search_directories(env.get("PATH", os.defpath))
    if windows:
        machine = platform.machine().lower()
        # The npm Codex shim delegates to this native platform package. The native
        # executable is also required for launching the Codex Windows sandbox.
        npm_arch, target = ("arm64", "aarch64") if machine in ("arm64", "aarch64") else ("x64", "x86_64")
        for entry in map(Path, entries):
            executable = entry / (command + ".exe")
            if executable.is_file():
                return str(executable)
            if command == "codex" and (entry / "codex.cmd").is_file():
                modules = entry / "node_modules"
                for base in (modules, modules / "@openai/codex/node_modules"):
                    vendor = base / f"@openai/codex-win32-{npm_arch}/vendor/{target}-pc-windows-msvc"
                    for directory in ("bin", "codex"):
                        executable = vendor / directory / "codex.exe"
                        if executable.is_file():
                            return str(executable)
        raise ValueError(f"cannot find native {command}.exe on PATH; set {key} to its absolute path")
    search = os.pathsep.join(entries)
    found = shutil.which(command, path=search) if search else None
    if found is None:
        raise ValueError(f"cannot find {command} on PATH; set {key} to its absolute path")
    return found
