"""Isolated OpenCode V2 connection with a per-run CLI model snapshot."""
from __future__ import annotations

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from runtime_paths import executable_path

OPENCODE = "opencode"
VERSION = "2.2.5"  # Last verified version, not an exact patch-version requirement.
PROVIDER_ID = "opencode"
MODEL_ID = "deepseek-v4.1-flash-free"
MODEL = PROVIDER_ID + "/" + MODEL_ID
FREE_MODEL = MODEL  # Explicit free-only setups and isolated validation.
ENDPOINT = "https://opencode.ai/inference/openai/v1"
AGENTS = ("build", "general", "explore", "compaction", "title", "summary", "plan")


def model_reference(value):
    """Decode the native provider/model[#variant] syntax at the boundary."""
    if not isinstance(value, str) or not re.fullmatch(r"[^\s/#]+/[^\s#]+(?:#[^\s#]+)?", value):
        raise ValueError("OpenCode model must be provider/model or provider/model#variant")
    provider, model = value.split("/", 1)
    name, separator, variant = model.partition("#")
    return {"providerID": provider, "id": name, **({"variant": variant} if separator else {})}


def _same_model(actual, expected):
    return (isinstance(actual, dict) and actual.get("providerID") == expected["providerID"]
            and actual.get("id") == expected["id"]
            and actual.get("variant", "default") == expected.get("variant", "default"))


def _merge(left, right):
    for key, value in right.items():
        if isinstance(value, dict) and isinstance(left.get(key), dict):
            _merge(left[key], value)
        else:
            left[key] = deepcopy(value)
    return left


def cli_model_config(cwd, environ, model_override=None):
    """Read model/provider documents only; never execute plugins or import auth DBs.

    Native priority is global, explicit file, ancestor direct files, ancestor
    .opencode directories, inline content. JSON precedes JSONC within a directory.
    Managed/integration-supplied config requires a separate adapter and is rejected.
    """
    cwd = Path(cwd).resolve()
    if environ.get("OPENCODE_DISABLE_FREE_MODELS", "").lower() in ("1", "true"):
        raise ValueError("OpenCode provider restrictions need native policy support in this adapter")
    home = Path(environ.get("USERPROFILE" if os.name == "nt" else "HOME") or Path.home())
    global_dir = Path(environ.get("OPENCODE_CONFIG_DIR") or
                      str(Path(environ.get("XDG_CONFIG_HOME", str(home / ".config"))) / "opencode"))
    names = ("opencode.json", "opencode.jsonc")
    if os.name == "nt":
        managed = Path(environ.get("PROGRAMDATA", r"C:\ProgramData")) / "opencode"
        managed_entries = [managed / name for name in (*names, "agents", "commands", "skills", "plugins")]
    else:
        managed = Path("/Library/Application Support/opencode")
        preferences = Path("/Library/Managed Preferences")
        managed_entries = [*(managed / name for name in names), preferences / "ai.opencode.managed.plist",
                           preferences / environ.get("USER", "user") / "ai.opencode.managed.plist"]
    if any(path.is_file() or (path.is_dir() and any(path.iterdir())) for path in managed_entries):
        raise ValueError("Managed OpenCode configuration is not supported by this isolated adapter")
    files = [global_dir / name for name in names]
    if environ.get("OPENCODE_CONFIG"):
        files.append((cwd / environ["OPENCODE_CONFIG"]).resolve())
    if environ.get("OPENCODE_CONFIG_PROJECT_DISABLE", "").lower() not in ("1", "true"):
        ancestors = list(reversed((cwd, *cwd.parents)))
        files += [directory / name for directory in ancestors for name in names
                  if (directory / name).resolve() not in {p.resolve() for p in files}]
        files += [directory / ".opencode" / name for directory in ancestors for name in names
                  if (directory / ".opencode").resolve() != global_dir.resolve()]
    sources = [(str(path), path.parent, path.read_text(encoding="utf-8-sig")) for path in files if path.is_file()]
    if "OPENCODE_CONFIG_CONTENT" in environ:
        sources.append(("OPENCODE_CONFIG_CONTENT", cwd, environ["OPENCODE_CONFIG_CONTENT"]))
    merged, model_source = {}, None
    for source, directory, original in sources:
        # Keep quoted strings intact while removing JSONC comments/trailing commas.
        def decode(text):
            text = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/',
                          lambda m: m[0] if m[0].startswith('"') else " ", text)
            text = re.sub(r'"(?:\\.|[^"\\])*"|,\s*(?=[}\]])',
                          lambda m: m[0] if m[0].startswith('"') else "", text)
            return json.loads(text)

        def substitute(escaped):
            text = re.sub(r"\{env:([^}]+)\}", lambda m: (
                json.dumps(environ.get(m[1], ""))[1:-1] if escaped else environ.get(m[1], "")), original)
            def file_value(match):
                path = match[1]
                path = home / path[2:] if path.startswith("~/") else directory / path
                try:
                    return json.dumps(path.read_text(encoding="utf-8-sig").strip())[1:-1]
                except OSError:
                    return ""
            return re.sub(r"\{file:([^}]+)\}", file_value, text)

        try:
            try:
                document = decode(substitute(False))
            except json.JSONDecodeError:
                document = decode(substitute(True))
        except (ValueError, UnicodeError):
            raise ValueError("Invalid OpenCode JSON/JSONC in " + source) from None
        if not isinstance(document, dict):
            raise ValueError("OpenCode config must be an object: " + source)
        policies = document.get("policies", [])
        if not isinstance(policies, list) or any(not isinstance(policy, dict) for policy in policies):
            raise ValueError("Invalid OpenCode policies in " + source)
        if ("enabled_providers" in document or "disabled_providers" in document
                or any(policy.get("action") == "provider.use" for policy in policies)):
            raise ValueError("OpenCode provider restrictions are not supported by this isolated adapter")
        for key in ("provider", "providers"):
            if key in document and (not isinstance(document[key], dict)
                    or any(not isinstance(value, dict) for value in document[key].values())):
                raise ValueError("Invalid OpenCode provider map in " + source)
        projection = {key: document[key] for key in ("model", "provider", "providers") if key in document}
        _merge(merged, projection)
        if "model" in document:
            model_source = source
    selected = model_override if model_override is not None else merged.get("model")
    reference = model_reference(selected) if selected is not None else None
    builtin_env = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
                   "deepseek": "DEEPSEEK_API_KEY", "google": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
    providers = ({reference["providerID"]} if reference else
                 set(merged.get("provider", {})) | set(merged.get("providers", {})) | {"opencode"}
                 | {provider for provider, name in builtin_env.items() if environ.get(name)})
    # Keep CC Switch's legacy provider fragments intact for the CLI's own decoder.
    projection = {key: {provider: merged[key][provider] for provider in providers if provider in merged[key]}
                  for key in ("provider", "providers") if key in merged}
    if set(projection.get("provider", {})) & set(projection.get("providers", {})):
        raise ValueError("OpenCode provider mixes legacy and native configuration; use one schema for that provider")
    secret_values, expected_by_provider = set(), {}
    for provider in providers:
        expected, env_names = {}, []
        for key in ("provider", "providers"):
            config = projection.get(key, {}).get(provider, {})
            declared_env = config.get("env", [])
            if not isinstance(declared_env, list) or any(not isinstance(name, str) for name in declared_env):
                raise ValueError("OpenCode provider env must be a list of variable names")
            env_names += declared_env
            settings_key = "options" if key == "provider" else "settings"
            model = config.get("models", {}).get(reference["id"], {}) if reference else {}
            for owner in (config, model):
                options = owner.get(settings_key, {})
                if not isinstance(options, dict):
                    raise ValueError("OpenCode provider/model settings must be an object")
                _merge(expected, {name: options[name] for name in ("baseURL", "apiKey") if name in options})
                for headers in (owner.get("headers", {}), options.get("headers", {})):
                    if not isinstance(headers, dict):
                        raise ValueError("OpenCode provider headers must be an object")
                    secret_values.update(value for value in headers.values() if isinstance(value, str) and value)
                if isinstance(options.get("apiKey"), str) and options["apiKey"]:
                    secret_values.add(options["apiKey"])
        if provider in builtin_env:
            env_names.append(builtin_env[provider])
        if "apiKey" not in expected:
            api_key = next((environ[name] for name in env_names if environ.get(name)), None)
            if api_key:
                legacy = provider in projection.get("provider", {})
                schema, settings = ("provider", "options") if legacy else ("providers", "settings")
                projection.setdefault(schema, {}).setdefault(provider, {}).setdefault(settings, {})["apiKey"] = api_key
                expected["apiKey"] = api_key
                secret_values.add(api_key)
        expected_by_provider[provider] = expected
    if selected and any(value in selected for value in secret_values):
        raise ValueError("OpenCode model reference contains credential material")
    return {"model": selected, "reference": reference, "config": projection,
            "expected": expected_by_provider, "providers": sorted(providers),
            "secrets": tuple(sorted(secret_values, key=len, reverse=True)),
            "selection": "subagent" if model_override is not None else "cli",
            "source": "subagent-config" if model_override is not None else model_source or "cli-default"}


def parse_session_state(snapshot, since_message_id=None, expected_model=None):
    """Project public V2 state into one turn result, excluding reasoning text.

    A final requires the exact submitted input in projected history, a later
    successful idle marker, a completed assistant, empty inbox and no active
    descendant. An idle marker from an earlier run is never a final.
    """
    if not isinstance(snapshot, dict):
        raise ValueError("OpenCode snapshot must be an object")
    required = ("context", "inbox", "permissions", "forms", "children")
    if (not isinstance(snapshot.get("session"), dict)
            or not isinstance(snapshot["session"].get("id"), str)) or any(
        not isinstance(snapshot.get(key), list) for key in required
    ) or not isinstance(snapshot.get("active"), bool):
        raise ValueError("OpenCode snapshot shape is invalid")
    if any(not isinstance(item, dict) for key in required for item in snapshot[key]):
        raise ValueError("OpenCode snapshot entries must be objects")
    result = {"terminal": False, "final_text": None, "error": None,
              "pending": [], "tool_progress": []}
    for permission in snapshot["permissions"]:
        if not isinstance(permission.get("id"), str):
            raise ValueError("OpenCode permission lacks an ID")
        result["pending"].append({
            "request_id": permission["id"], "kind": "permission",
            "tool_name": permission.get("action", "unknown"),
            "input": {"resources": permission.get("resources", []),
                      "metadata": permission.get("metadata", {})},
            "session_id": snapshot["session"]["id"], "native": permission,
        })
    for form in snapshot["forms"]:
        if form.get("state", {}).get("status", "pending") != "pending":
            continue
        if not isinstance(form.get("id"), str) or not isinstance(form.get("fields"), list):
            raise ValueError("OpenCode form shape is invalid")
        result["pending"].append({
            "request_id": form["id"], "kind": "question", "tool_name": "question",
            "input": {"title": form.get("title", ""), "fields": form["fields"]},
            "session_id": snapshot["session"]["id"], "native": form,
        })
    child_busy = False
    for child in snapshot["children"]:
        parsed = parse_session_state(child, expected_model=expected_model)
        result["pending"].extend(parsed["pending"])
        result["tool_progress"].extend(parsed["tool_progress"])
        child_busy = child_busy or parsed["busy"]

    context = snapshot["context"]
    anchor = next((i for i, message in enumerate(context)
                   if message.get("id") == since_message_id and message.get("type") == "user"), None)
    # With no anchor, inspect public tool state for descendants but never return
    # their assistant output as the root turn's final.
    messages = context[anchor + 1:] if anchor is not None else context
    unfinished_tools = False
    assistant = None
    idle = None
    assistant_index = idle_index = None
    for message_index, message in enumerate(messages):
        kind = message.get("type")
        if kind == "assistant":
            model = message.get("model", {})
            expected = expected_model or {"providerID": PROVIDER_ID, "id": MODEL_ID}
            if (anchor is not None or snapshot["active"] or snapshot["inbox"] or result["pending"]) and not _same_model(model, expected):
                raise ValueError("OpenCode assistant used an unauthorized model")
            content = message.get("content")
            if not isinstance(content, list) or any(not isinstance(part, dict) for part in content):
                raise ValueError("OpenCode assistant content shape is invalid")
            assistant = message
            assistant_index = message_index
            for part in content:
                if part.get("type") != "tool":
                    continue
                state = part.get("state")
                if not isinstance(state, dict) or state.get("status") not in (
                    "streaming", "running", "completed", "error"
                ):
                    raise ValueError("OpenCode tool state is invalid")
                unfinished_tools = unfinished_tools or state["status"] in ("streaming", "running")
                result["tool_progress"].append({
                    "request_id": part.get("id"), "tool": part.get("name"),
                    "status": state["status"], "is_error": state["status"] == "error",
                    "session_id": snapshot["session"]["id"],
                    "message_id": message.get("id"),
                })
        elif kind == "idle":
            idle = message
            idle_index = message_index
    busy = (snapshot["active"] or bool(snapshot["inbox"]) or bool(result["pending"])
            or child_busy or unfinished_tools)
    result["busy"] = busy
    if anchor is None or busy or idle is None:
        return result
    outcome = idle.get("outcome")
    if outcome not in ("succeeded", "failed", "interrupted"):
        result["error"] = "Unknown OpenCode terminal outcome"
        result["terminal"] = True
        return result
    result["terminal"] = True
    if outcome != "succeeded":
        result["error"] = json.dumps(idle.get("error") or {"message": "OpenCode " + outcome},
                                     ensure_ascii=False)
        return result
    if assistant is None or not assistant.get("time", {}).get("completed") or assistant.get("error"):
        result["error"] = "OpenCode idle without a completed successful assistant"
        return result
    if idle_index < assistant_index:
        result["terminal"] = False
        return result
    parts = [part["text"] for part in assistant["content"]
             if part.get("type") == "text" and isinstance(part.get("text"), str)]
    if not parts or not any(parts):
        result["error"] = "OpenCode final assistant has no exact text"
        return result
    result["final_text"] = "".join(parts)
    return result


class OpenCodeConnection:
    """One isolated server; its worker owns process-tree termination and data."""

    def __init__(self, runtime_dir, data_dir, *, executable=OPENCODE, deadline,
                 cwd=None, model_override=None, require_free=False, environ=None):
        source_env = dict(os.environ if environ is None else environ)
        self.project_dir = Path(cwd or Path.cwd()).resolve()
        selection = cli_model_config(self.project_dir, source_env, model_override)
        self.model = selection["model"]
        self.model_ref = selection["reference"]
        self.model_selection, self.model_source = selection["selection"], selection["source"]
        self.secret_values = selection["secrets"]
        self.expected_by_provider = selection["expected"]
        self.require_free = require_free
        self.runtime_dir = Path(runtime_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.executable = executable_path(executable, source_env)
        if os.name == "nt" and Path(self.executable).suffix.lower() != ".exe":
            raise ValueError("Select a native opencode.exe using EXTERNAL_SUBAGENT_OPENCODE_BIN")
        self.deadline = deadline
        self.proc = None
        self.url = None
        self.public_metadata = {}
        self._stderr = None
        self._opener = build_opener(ProxyHandler({}))
        self._password = secrets.token_urlsafe(32)
        self._authorization = "Basic " + base64.b64encode(
            ("opencode:" + self._password).encode()).decode()
        self._verified = False
        self._stop_requested = None
        for path in (self.runtime_dir, self.data_dir, self.runtime_dir / "config",
                     self.runtime_dir / "tmp", self.data_dir / "cache", self.data_dir / "state"):
            # Python 3.13+ maps mode 0700 to an explicit Windows ACL. Let
            # descendants inherit their private root and its sandbox grants.
            path.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
        self.config = {
            **selection["config"],
            **({"model": self.model, "agents": {agent: {"model": self.model} for agent in AGENTS}} if self.model else {}),
            "update": "disable", "snapshots": False, "plugins": [],
            "policies": [
                {"action": "provider.use", "resource": "*", "effect": "deny"},
                *[{"action": "provider.use", "resource": provider, "effect": "allow"}
                  for provider in selection["providers"]],
                # 2.0.32 uses prefixed integration resources for these domains.
                {"action": "integration.use", "resource": "plugin:*", "effect": "deny"},
                {"action": "integration.use", "resource": "mcp:*", "effect": "deny"},
                {"action": "integration.use", "resource": "skill:*", "effect": "deny"},
            ],
        }
        self.config_path = self.runtime_dir / "config" / "opencode.json"
        with self.config_path.open("x", encoding="utf-8") as handle:
            json.dump(self.config, handle)
        self.config_path.chmod(0o600)
        # Preserve home identities, but never inherit provider credentials,
        # proxy variables, plugin paths or another OpenCode server registration.
        self.env = {key: source_env[key] for key in (
            "HOME", "CODEX_HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "SYSTEMROOT"
        ) if key in source_env}
        if os.name == "nt":
            self.env.update({key: source_env[key] for key in (
                "WINDIR", "SYSTEMDRIVE", "PROGRAMDATA", "USERPROFILE", "USERNAME", "APPDATA",
                "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH", "PATHEXT", "COMSPEC",
            ) if key in source_env})
            self.env.update(TEMP=str(self.runtime_dir / "tmp"), TMP=str(self.runtime_dir / "tmp"))
            system32 = Path(self.env["SYSTEMROOT"]) / "System32"
            system_dirs = [str(system32), str(system32 / "WindowsPowerShell/v1.0"), self.env["SYSTEMROOT"]]
            # OpenCode uses Git to open the project. Windows ships PowerShell in
            # System32, while Git and newer PowerShell normally live separately.
            search = os.pathsep.join(p for p in source_env.get("PATH", "").split(os.pathsep) if os.path.isabs(p))
            for tool in ("git.exe", "pwsh.exe"):
                executable = shutil.which(tool, path=search) if search else None
                if executable and Path(executable).is_absolute():
                    system_dirs.append(str(Path(executable).parent))
        else:
            system_dirs = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
        self.env.update({
            "PATH": os.pathsep.join([str(Path(self.executable).parent), *system_dirs]),
            "XDG_CONFIG_HOME": str(self.runtime_dir / "config"),
            "XDG_DATA_HOME": str(self.data_dir),
            "XDG_CACHE_HOME": str(self.data_dir / "cache"),
            "XDG_STATE_HOME": str(self.data_dir / "state"),
            "OPENCODE_CONFIG_DIR": str(self.runtime_dir / "config"),
            "TMPDIR": str(self.runtime_dir / "tmp"),
            "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_FILEWATCHER": "1", "OPENCODE_DISABLE_FFF": "1",
            "OTEL_SDK_DISABLED": "true", "DO_NOT_TRACK": "1",
            "OPENCODE_PASSWORD": self._password,
        })
        self.command = [self.executable, "serve", "--stdio", "--hostname", "127.0.0.1", "--port", "0"]

    def start(self, command_wrapper=None, on_spawn=None, stop_requested=None):
        if self.proc is not None:
            raise ValueError("OpenCode server already started")
        if time.monotonic() >= self.deadline:
            raise TimeoutError("OpenCode deadline reached before startup")
        self._stop_requested = stop_requested
        reason = self._stop_requested() if self._stop_requested else None
        if reason:
            raise ValueError(reason)
        self._stderr = (self.runtime_dir / "server.stderr.log").open("xb")
        command = command_wrapper(self.command) if command_wrapper else self.command
        pipes = dict(env=self.env, cwd=self.runtime_dir, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=self._stderr)
        if os.name == "nt":
            from windows_runtime import popen_job
            self.proc = popen_job(command, **pipes)
        else:
            self.proc = subprocess.Popen(command, **pipes, start_new_session=True)
        if on_spawn:
            on_spawn(self.proc)
        # Windows selectors only accept sockets. A single bounded pipe read lets
        # the owner keep polling lifecycle cancellation on either platform.
        readiness = queue.Queue(maxsize=1)

        def read_ready_line():
            try:
                readiness.put(self.proc.stdout.readline(65537))
            except (ValueError, OSError):
                readiness.put(b"")

        threading.Thread(target=read_ready_line, daemon=True).start()
        while time.monotonic() < self.deadline:
            reason = self._stop_requested() if self._stop_requested else None
            if reason:
                raise ValueError(reason)
            try:
                line = readiness.get(timeout=max(0, min(0.25, self.deadline - time.monotonic())))
            except queue.Empty:
                if self.proc.poll() is None:
                    continue
                line = b""
            if not line:
                if os.name == "nt":
                    raise RuntimeError("OpenCode exited before readiness. Check the native Codex Windows sandbox "
                                       "(MXC or elevated), its deny-read permissions and loopback access.")
                raise RuntimeError("OpenCode exited before readiness")
            if len(line) > 65536 or not line.endswith(b"\n"):
                raise ValueError("Invalid OpenCode readiness line")
            break
        else:
            raise TimeoutError("OpenCode deadline reached during startup")
        ready = json.loads(line)
        if not isinstance(ready, dict) or not isinstance(ready.get("url"), str):
            raise ValueError("Invalid OpenCode readiness response")
        address = urlsplit(ready["url"])
        if (address.scheme != "http" or address.hostname != "127.0.0.1"
                or address.port is None or address.username or address.password
                or address.query or address.fragment or address.path not in ("", "/")):
            raise ValueError("OpenCode server must listen on an isolated localhost port")
        self.url = ready["url"].rstrip("/")
        self.verify_model()
        return self

    def request(self, method, path, body=None, *, _cleanup=False):
        if _cleanup and (method != "POST" or not path.startswith("/api/session/")
                         or not path.endswith("/interrupt?resume=false")):
            raise ValueError("Only OpenCode interrupt may bypass a stopped turn")
        reason = self._stop_requested() if self._stop_requested and not _cleanup else None
        if reason:
            raise ValueError(reason)
        remaining = 1 if _cleanup else self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("OpenCode total deadline reached")
        if self.url is None:
            raise ValueError("OpenCode server is not ready")
        headers = {"Authorization": self._authorization, "Content-Type": "application/json"}
        if os.name == "nt":
            # V2 location middleware decodes this header. The server's process
            # cwd is scratch space; every location-scoped API must use the project.
            headers["X-OpenCode-Directory"] = quote(str(self.project_dir), safe="")
        request = Request(self.url + path, method=method,
                          data=None if body is None else json.dumps(body).encode(),
                          headers=headers)
        try:
            with self._opener.open(request, timeout=min(remaining, 5)) as response:
                raw = response.read()
        except HTTPError as exc:
            raw = exc.read()
            error = json.loads(raw) if raw else {}
            detail = str(error.get("_tag", "request failed")) + ": " + str(error.get("message", ""))
            if os.name == "nt" and path == "/api/plugin" and exc.code == 500 and error.get("_tag") == "UnknownError":
                detail += (" Check whether OpenCode can open this project in the selected Windows sandbox. "
                           "If MXC denies directory changes, configure this Relay with --windows-sandbox elevated.")
            raise ValueError(f"OpenCode API {method} {path.split('?', 1)[0]} returned {exc.code}: {detail}") from None
        if not raw:
            return None
        value = json.loads(raw)
        if os.name == "nt" and not self._verified and path in (
                "/api/plugin", "/api/model/default", "/api/model", "/api/agent"):
            location = value.get("location") if isinstance(value, dict) else None
            directory = location.get("directory") if isinstance(location, dict) else None
            if not isinstance(directory, str) or Path(directory) != self.project_dir:
                raise ValueError("OpenCode loaded model or configuration data for a different project")
        return value["data"] if isinstance(value, dict) and "data" in value else value

    def verify_model(self):
        info = self.request("GET", "/api/info")
        if not isinstance(info, dict) or not re.fullmatch(r"2\.\d+\.\d+", str(info.get("version", ""))):
            raise ValueError("OpenCode adapter requires the stable V2 API (verified on " + VERSION + ")")

        def read_snapshot(path, pending):
            until = min(self.deadline, time.monotonic() + 5)
            while True:
                snapshot = self.request("GET", path)
                if path == "/api/model" and (not isinstance(snapshot, list)
                        or any(not isinstance(model, dict) for model in snapshot)):
                    raise ValueError("OpenCode model catalog shape is invalid")
                remaining = until - time.monotonic()
                if not pending(snapshot) or remaining <= 0:
                    return snapshot
                time.sleep(min(0.1, remaining))

        def model_snapshot(path, pending):
            # Since 2.4, a cold or reloaded location can return a provisional default.
            # The native client waits for plugin activation before reading the catalog.
            if int(info["version"].split(".")[1]) >= 4:
                plugins = read_snapshot("/api/plugin", lambda value: value == [])
                if not isinstance(plugins, list) or not plugins:
                    raise ValueError("OpenCode plugin activation was not confirmed")
            return read_snapshot(path, pending)

        if self.model_ref is None:
            default = model_snapshot("/api/model/default", lambda value: value is None)
            if not isinstance(default, dict) or default.get("enabled") is not True:
                raise ValueError("OpenCode CLI has no available default model")
            self.model = str(default.get("providerID", "")) + "/" + str(default.get("id", ""))
            self.model_ref = model_reference(self.model)
            if self.model_ref["providerID"] not in self.expected_by_provider:
                raise ValueError("OpenCode default uses an unsupported integration provider")
            self.config["model"] = self.model
            self.config["agents"] = {agent: {"model": self.model} for agent in AGENTS}
            for key in ("provider", "providers"):
                if key in self.config:
                    self.config[key] = {provider: value for provider, value in self.config[key].items()
                                        if provider == self.model_ref["providerID"]}
            self.config["policies"] = [policy for policy in self.config["policies"]
                if policy["action"] != "provider.use" or policy["effect"] == "deny"
                or policy["resource"] == self.model_ref["providerID"]]
            self.config_path.write_text(json.dumps(self.config))
            self.request("POST", "/api/location/reload")

        def is_selected(model):
            return (model.get("providerID") == self.model_ref["providerID"]
                    and model.get("id") == self.model_ref["id"] and model.get("enabled") is True)

        models = model_snapshot("/api/model", lambda catalog: not any(map(is_selected, catalog)))
        selected = [model for model in models if is_selected(model)]
        if len(selected) != 1:
            raise ValueError("Selected OpenCode model is unavailable; no fallback is permitted")
        # Discover additions to built-in catalogs without fixing a CLI patch or a
        # stale list of alternatives. No inference has started at this point.
        others = [model for model in models if model not in selected and model.get("enabled") is True]
        if any(model.get("providerID") != self.model_ref["providerID"] for model in others):
            raise ValueError("OpenCode exposed an unselected provider")
        if others:
            provider_id = self.model_ref["providerID"]
            if provider_id in self.config.get("provider", {}):
                # A native providers entry shadows the same legacy provider.
                # Legacy whitelist/blacklist are ignored by V2. Reuse its own
                # normalized document instead of implementing a second migration.
                entries = self.request("GET", "/api/config")
                documents = [entry for entry in entries if isinstance(entry, dict)
                             and entry.get("type") == "document"
                             and isinstance(entry.get("path"), str)
                             and Path(entry["path"]) == self.config_path] if isinstance(entries, list) else []
                normalized = (documents[0].get("info", {}).get("providers", {}).get(provider_id)
                              if len(documents) == 1 else None)
                if not isinstance(normalized, dict):
                    raise ValueError("OpenCode did not expose the normalized private provider configuration")
                self.config["provider"].pop(provider_id)
                if not self.config["provider"]:
                    self.config.pop("provider")
                self.config.setdefault("providers", {})[provider_id] = deepcopy(normalized)
            provider = self.config.setdefault("providers", {}).setdefault(provider_id, {})
            disabled = provider.setdefault("models", {})
            for model in others:
                if not isinstance(model.get("id"), str):
                    raise ValueError("OpenCode model catalog lacks an ID")
                disabled.setdefault(model["id"], {})["disabled"] = True
            self.config_path.write_text(json.dumps(self.config))
            self.request("POST", "/api/location/reload")
            models = model_snapshot("/api/model", lambda catalog: catalog != selected)
            if models != selected:
                raise ValueError("OpenCode failed to isolate the selected model")
        model = selected[0]
        settings = model.get("settings", {})
        if not isinstance(settings, dict) or any(settings.get(key) != value
                                                for key, value in self.expected_by_provider.get(self.model_ref["providerID"], {}).items()):
            raise ValueError("OpenCode effective route differs from the CLI provider configuration")
        variant = self.model_ref.get("variant")
        if variant and variant != "default" and variant not in {item.get("id") for item in model.get("variants", [])}:
            raise ValueError("Selected OpenCode model variant is unavailable")
        anonymous = (self.model_ref["providerID"] == PROVIDER_ID and settings.get("baseURL") == ENDPOINT
                     and settings.get("apiKey") == "public")
        if not anonymous and not settings.get("apiKey") and not any(
            key.lower() in ("authorization", "x-api-key") and value
            for key, value in model.get("headers", {}).items()
        ):
            raise ValueError("Selected OpenCode provider needs direct API credentials; OAuth/plugin auth is unsupported")
        costs = model.get("cost")
        confirmed_free = isinstance(costs, list) and bool(costs) and not any(
            not isinstance(cost, dict) or cost.get("input") != 0 or cost.get("output") != 0
            or any(value != 0 for value in cost.get("cache", {}).values()) for cost in costs
        )
        if self.require_free and (not anonymous or not confirmed_free
                                  or self.model_ref["id"] != MODEL_ID):
            raise ValueError("OpenCode --require-free requires the confirmed anonymous zero-cost DeepSeek model")
        agents = self.request("GET", "/api/agent")
        if not isinstance(agents, list) or {agent.get("id") for agent in agents} != set(AGENTS) or any(
            not _same_model(agent.get("model"), self.model_ref) for agent in agents
        ):
            raise ValueError("OpenCode auxiliary agents do not all use the selected model")
        endpoint = urlsplit(str(settings.get("baseURL", "")))
        public_endpoint = endpoint._replace(netloc=endpoint.netloc.rsplit("@", 1)[-1],
                                             query="", fragment="").geturl()
        self.public_metadata = {
            "provider_id": self.model_ref["providerID"],
            "endpoint": public_endpoint, "requested_model": self.model,
            "requested_effort": variant or "default", "model_selection": self.model_selection,
            "model_source": self.model_source,
            "auth_mechanism": "anonymous-public" if anonymous else "direct-api",
            "cli_version": info["version"], "cost": costs, "other_models_disabled": True,
        }
        self._verified = True
        return dict(self.public_metadata)

    def create_session(self, cwd, name, permissions):
        if not self._verified:
            raise ValueError("OpenCode selected route has not been verified")
        directory = str(Path(cwd).resolve())
        session = self.request("POST", "/api/session", {
            "title": name, "location": {"directory": directory},
            "model": self.model_ref, "permissions": permissions,
        })
        return self._check_session(session, directory)

    def restore_session(self, session_id, cwd):
        if not self._verified:
            raise ValueError("OpenCode selected route has not been verified")
        path = "/api/session/" + quote(session_id, safe="")
        directory = str(Path(cwd).resolve())
        session = self._check_session(self.request("GET", path), directory, expected_id=session_id, check_model=False)
        if not _same_model(session.get("model"), self.model_ref):
            self.request("POST", path + "/model", {"model": self.model_ref})
            session = self.request("GET", path)
        return self._check_session(session, directory, expected_id=session_id)

    def _check_session(self, session, directory=None, expected_id=None, check_model=True):
        if (not isinstance(session, dict) or not isinstance(session.get("id"), str)
                or (expected_id is not None and session["id"] != expected_id)
                or (check_model and not _same_model(session.get("model"), self.model_ref))):
            raise ValueError("OpenCode session identity, project or selected model does not match")
        if directory is not None:
            location = session.get("location", {})
            actual = location.get("directory") if isinstance(location, dict) else None
            if not isinstance(actual, str) or Path(actual) != Path(directory):
                raise ValueError("OpenCode session identity, project or selected model does not match")
        return session

    def prompt(self, session_id, text, delivery="steer", resume=True):
        if not self._verified or delivery not in ("steer", "queue"):
            raise ValueError("Unverified OpenCode route or invalid delivery")
        self._check_session(self.request("GET", "/api/session/" + quote(session_id, safe="")),
                            expected_id=session_id)
        receipt = self.request("POST", "/api/session/" + quote(session_id, safe="") + "/prompt",
                               {"text": text, "delivery": delivery, "resume": resume})
        if (not isinstance(receipt, dict) or not isinstance(receipt.get("id"), str)
                or receipt.get("sessionID") != session_id or receipt.get("type") != "user"):
            raise ValueError("OpenCode prompt receipt is invalid")
        return receipt

    def snapshot(self, session_id):
        active = self.request("GET", "/api/session/active")
        if not isinstance(active, dict):
            raise ValueError("OpenCode active-session response is invalid")
        active_ids = set(active)
        snapshots = {}
        pending_ids = [session_id]
        while pending_ids:
            current = pending_ids.pop(0)
            base = "/api/session/" + quote(current, safe="")
            session = self._check_session(self.request("GET", base), expected_id=current,
                                          check_model=current == session_id or current in active_ids)
            item = {"session": session, "active": current in active_ids, "children": []}
            for key, suffix in (("context", "/context"), ("inbox", "/inbox"),
                                ("permissions", "/permission"), ("forms", "/form")):
                value = self.request("GET", base + suffix)
                if not isinstance(value, list):
                    raise ValueError("OpenCode " + key + " response must be an array")
                item[key] = value
            children = self.request("GET", "/api/session?" + urlencode({"parentID": current}))
            if not isinstance(children, list):
                raise ValueError("OpenCode child-session response must be an array")
            child_ids = [self._check_session(child, check_model=child.get("id") in active_ids)["id"]
                         for child in children]
            item["child_ids"] = child_ids
            snapshots[current] = item
            pending_ids.extend(child for child in child_ids if child not in snapshots)
        for item in snapshots.values():
            item["children"] = [snapshots[child] for child in item.pop("child_ids")]
        return snapshots[session_id]

    def permission_reply(self, session_id, request_id, decision, message=None):
        if decision not in ("once", "reject"):
            raise ValueError("Only a single authorized OpenCode permission decision is supported")
        return self.request("POST", "/api/session/" + quote(session_id, safe="") +
                            "/permission/" + quote(request_id, safe="") + "/reply",
                            {"decision": decision, **({"message": message} if message else {})})

    def form_reply(self, session_id, form_id, answer):
        if not isinstance(answer, dict):
            raise ValueError("OpenCode form answer must map native field keys to values")
        return self.request("POST", "/api/session/" + quote(session_id, safe="") +
                            "/form/" + quote(form_id, safe="") + "/reply", {"answer": answer})

    def interrupt(self, session_id):
        return self.request("POST", "/api/session/" + quote(session_id, safe="") +
                            "/interrupt?resume=false", {}, _cleanup=True)

    def close_stdio_server(self):
        # OpenCode's --stdio server shuts down on EOF. Let the native sandbox
        # broker observe that exit before the owning worker terminates its Job.
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass  # stop_group still terminates the Job and verifies cleanup.

    def close(self):
        """Release handles after the owning worker has confirmed tree cleanup."""
        stopped = True
        if self.proc is not None:
            if os.name == "nt" and self.proc.relay_job.handle:
                # A connection-only probe has no outer worker or tracker.
                from worker_runtime import stop_group
                try:
                    self.close_stdio_server()
                finally:
                    stopped = stop_group(self.proc)
            for handle in (self.proc.stdin, self.proc.stdout):
                if handle is not None:
                    handle.close()
        if self._stderr is not None:
            self._stderr.close()
        return stopped
