"""Locate the worker state and host executables independently of the task cwd."""
import os
from pathlib import Path
import shutil


def state_directory(override=None):
    if override is not None:
        return Path(override).expanduser().absolute()
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser() / "external-subagent-state"


def executable_path(command, environ=None):
    """Resolve before entering the CLI's sandbox or replacing its environment."""
    command = os.fspath(command)
    if command not in ("claude", "opencode", "agy", "codex"):
        return command  # An executable supplied by a Python caller.
    env = os.environ if environ is None else environ
    key = f"EXTERNAL_SUBAGENT_{command.upper()}_BIN"
    if key in env:
        target = Path(env[key]).expanduser()
        if not target.is_absolute() or not target.is_file() or not os.access(target, os.X_OK):
            raise ValueError(f"{key} must point to an absolute executable file")
        return str(target)
    # A hook can be invoked from any task directory. Ignore cwd-relative PATH entries.
    entries = env.get("PATH", os.defpath).split(os.pathsep)
    search = os.pathsep.join(entry for entry in entries if os.path.isabs(entry))
    found = shutil.which(command, path=search) if search else None
    if found is None:
        raise ValueError(f"cannot find {command} on PATH; set {key} to its absolute path")
    return found
