"""Isolated Antigravity CLI connection using the Google Gemini API."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
import uuid

from runtime_paths import executable_path


AGY = "agy"
MODEL = "gemini-4-hydrogen"
ENDPOINT = "https://generativelanguage.googleapis.com"


class AgyConnection:
    """One CLI session directory and one run's explicit API configuration.

    The worker owns subprocess creation, deadlines, and process cleanup. Only
    the child's HOME is isolated. The calling process environment is unchanged.
    """

    def __init__(self, runtime_dir, data_dir, deadline, cwd,
                 model_override=None, environ=None):
        source_env = os.environ if environ is None else environ
        key = source_env.get("GEMINI_API_KEY", "")
        if (not isinstance(key, str) or not key or key != key.strip()
                or any(ord(char) < 33 or ord(char) == 127 for char in key)):
            raise ValueError("GEMINI_API_KEY must contain a Gemini API key")
        if model_override is not None and model_override != MODEL:
            raise ValueError("agy adapter supports only gemini-4-hydrogen")

        self.executable = executable_path(AGY, source_env)
        self.model = MODEL
        self.model_selection = "subagent" if model_override is not None else "adapter-default"
        self.model_source = "subagent-config" if model_override is not None else "adapter-default"
        self.secret_values = (key,)
        self.deadline = deadline
        self.cwd = Path(cwd).resolve()
        if not self.cwd.is_dir():
            raise ValueError("agy working directory must exist")
        self.runtime_dir = Path(runtime_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.home = self.data_dir / "home"
        for directory in (self.runtime_dir, self.data_dir, self.home,
                          self.home / ".gemini", self.runtime_dir / "tmp"):
            directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            directory.chmod(0o700)

        self.settings = {
            "modelProvider": "gemini",
            "model": MODEL,
            "toolPermission": "request-review",
            "disableSlashCommands": True,
            "trustedWorkspaces": [str(self.cwd)],
        }
        self.settings_path = self.runtime_dir / "settings.json"
        with self.settings_path.open("x", encoding="utf-8") as handle:
            json.dump(self.settings, handle)
        self.settings_path.chmod(0o600)

        self.env = {name: source_env[name] for name in (
            "USER", "LOGNAME", "LANG", "LC_ALL", "SYSTEMROOT"
        ) if name in source_env}
        self.env.update({
            "HOME": str(self.home),
            "PATH": os.pathsep.join((str(Path(self.executable).parent),
                                     "/usr/bin", "/bin", "/usr/sbin", "/sbin")),
            "TMPDIR": str(self.runtime_dir / "tmp"),
            "GEMINI_API_KEY": key,
            "GOOGLE_GEMINI_BASE_URL": ENDPOINT,
        })
        self.public_metadata = {
            "backend": "agy",
            "provider": "google",
            "endpoint": ENDPOINT,
            "authentication": "gemini-api-key",
            "requested_model": MODEL,
            "model": MODEL,
            "model_selection": self.model_selection,
            "model_source": self.model_source,
            "executable": self.executable,
        }

    def command(self, task, native_id=None):
        """Build stream-json argv. The worker sends task over stdin once."""
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("agy deadline reached before startup")
        command = [
            self.executable,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--model", self.model,
            "--settings", str(self.settings_path),
            "--disable-slash-commands",
            "--print-timeout", f"{remaining:.3f}s",
            "--log-file", str(self.runtime_dir / "agy.log"),
        ]
        if native_id is not None:
            uuid.UUID(native_id)
            command.extend(("--conversation", native_id))
        return command
