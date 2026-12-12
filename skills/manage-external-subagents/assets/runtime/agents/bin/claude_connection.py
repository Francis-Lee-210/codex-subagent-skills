"""Resolve and privately freeze an explicitly selected Claude API connection."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import stat
from urllib.parse import urlsplit, urlunsplit


class ConnectionError(ValueError):
    """Safe for journals: details never contain configuration values."""

    def __init__(self, code, reason):
        self.code, self.reason = code, reason
        super().__init__(code + ": " + reason)


AUTH_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
BACKENDS = ("BEDROCK", "VERTEX", "FOUNDRY", "ANTHROPIC_AWS", "ANTHROPIC_GOOGLE_CLOUD", "MANTLE", "GATEWAY")
UNSUPPORTED_ENV = (
    "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_UNIX_SOCKET",
    "_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL",
    "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_REFRESH_TOKEN",
    "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
    "CLAUDE_CODE_GATEWAY_TOKEN_FILE_DESCRIPTOR", "CLAUDE_CODE_WEBSOCKET_AUTH_FILE_DESCRIPTOR",
    "CLAUDE_CODE_HOST_AUTH_ENV_VAR", "CLAUDE_CODE_HOST_CREDS_FILE",
    "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST", "CLAUDE_CODE_CUSTOM_OAUTH_URL",
    "CLAUDE_CODE_HFI_BEARER_TOKEN", "CLAUDE_CODE_SDK_HAS_HOST_AUTH",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
    "CLAUDE_CODE_HTTP_PROXY", "CLAUDE_CODE_HTTPS_PROXY",
    "CLAUDE_CODE_CLIENT_CERT", "CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE",
    "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS",
) + tuple("CLAUDE_CODE_USE_" + name for name in BACKENDS) + tuple(
    "CLAUDE_CODE_SKIP_" + name + "_AUTH" for name in BACKENDS
) + ("ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL", "ANTHROPIC_FOUNDRY_BASE_URL",
     "ANTHROPIC_AWS_BASE_URL", "ANTHROPIC_GOOGLE_CLOUD_BASE_URL", "ANTHROPIC_BEDROCK_MANTLE_BASE_URL")
ROUTING_ENV = ("ANTHROPIC_BASE_URL",) + AUTH_ENV + UNSUPPORTED_ENV
HELPERS = ("apiKeyHelper", "proxyAuthHelper", "awsCredentialExport", "awsAuthRefresh", "gcpAuthRefresh")
MODEL_ENV = ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_MODEL", "ANTHROPIC_SMALL_FAST_MODEL",
             "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
             "CLAUDE_CODE_EFFORT_LEVEL") + tuple(
    "ANTHROPIC_DEFAULT_" + family + "_MODEL" + suffix
    for family in ("FABLE", "OPUS", "SONNET", "HAIKU")
    for suffix in ("", "_NAME", "_DESCRIPTION", "_SUPPORTED_CAPABILITIES")
)
MODEL_SETTINGS = ("model", "effortLevel")
PUBLIC_METADATA_FIELDS = ("provider_id", "provider_name", "endpoint", "requested_model",
                          "requested_effort", "model_source", "model_selection", "effort_source",
                          "auth_mechanism", "settings_sources")
WINDOWS = os.name == "nt"
SYSTEM_MANAGED_DIR = (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ClaudeCode"
                      if WINDOWS else Path("/Library/Application Support/ClaudeCode"))
MANAGED_PREFERENCES = Path("/Library/Managed Preferences")


def _fail(reason, code="unsupported_connection_config"):
    raise ConnectionError(code, reason)


def _json(path, label, *, required=False):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if required:
            _fail(label + " is missing")
        return {}
    except (OSError, UnicodeError, ValueError):
        _fail(label + " cannot be read as JSON")
    if not isinstance(value, dict):
        _fail(label + " must be an object")
    return value


def _env(config, label):
    value = config.get("env", {})
    if not isinstance(value, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in value.items()):
        _fail(label + " env must contain string values")
    if WINDOWS:
        # Windows folds variable names. Reject ambiguous duplicates before
        # comparing the settings with the preflight recipient.
        folded = {key.upper(): item for key, item in value.items()}
        if len(folded) != len(value):
            _fail(label + " contains duplicate Windows environment names")
        return folded
    return value


def _active(value):
    return value not in (None, "", False, 0, "0", "false", "False")


def _endpoint(value):
    if not isinstance(value, str):
        _fail("direct API endpoint is missing")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        _fail("direct API endpoint is invalid")
    if (parts.scheme not in ("https", "http") or not parts.hostname or
            parts.username is not None or parts.password is not None or parts.query or parts.fragment):
        _fail("direct API endpoint must be an HTTP URL without credentials or query")
    host = parts.hostname.lower()
    if parts.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        _fail("unencrypted direct API endpoints are supported only on localhost")
    if ":" in host:
        host = "[" + host + "]"
    if port is not None and port != (443 if parts.scheme == "https" else 80):
        host += ":" + str(port)
    return urlunsplit((parts.scheme, host, parts.path.rstrip("/"), "", ""))


def _check_supported(config, label):
    environment = _env(config, label)
    if any(_active(config.get(key)) for key in HELPERS):
        _fail(label + " uses an unsupported authentication helper")
    for key, value in environment.items():
        upper = key.upper()
        unknown_route = (upper.startswith("ANTHROPIC_") and
                         any(part in upper for part in ("BASE_URL", "AUTH", "API_KEY", "TOKEN", "SOCKET")) and
                         key not in ROUTING_ENV)
        unknown_backend = upper.startswith("CLAUDE_CODE_USE_") and key not in ROUTING_ENV and any(
            part in upper for part in ("PROVIDER", "CLOUD", "AWS", "VERTEX", "BEDROCK", "FOUNDRY", "MANTLE", "ANTHROPIC")
        )
        unknown_auth = upper.startswith("CLAUDE_CODE_") and bool(re.search(
            r"(?:_TOKEN(?:_|$)|_CREDENTIAL|_AUTH_ENV|_AUTH_FILE|_CREDS_FILE)", upper
        )) and key not in ROUTING_ENV
        if _active(value) and (key in UNSUPPORTED_ENV or unknown_route or unknown_backend or unknown_auth):
            _fail(label + " uses an unsupported routing or authentication mechanism")
    return environment


def _selected_provider(directory):
    selection = _json(directory / "settings.json", "CC Switch settings", required=True).get("currentProviderClaude")
    if not isinstance(selection, str) or not selection:
        _fail("CC Switch has no selected Claude provider", "connection_selection_mismatch")
    try:
        connection = sqlite3.connect((directory / "cc-switch.db").resolve().as_uri() + "?mode=ro", uri=True)
        try:
            connection.execute("BEGIN")
            rows = connection.execute("SELECT id,name,settings_config FROM providers WHERE app_type='claude' AND is_current=1").fetchall()
            proxy = connection.execute("SELECT live_takeover_active,auto_failover_enabled FROM proxy_config WHERE app_type='claude'").fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        _fail("CC Switch database cannot be read")
    if len(rows) != 1 or rows[0][0] != selection:
        _fail("CC Switch selected provider and current database row disagree", "connection_selection_mismatch")
    if any(any(_active(value) for value in row) for row in proxy):
        _fail("CC Switch live takeover or automatic failover is enabled")
    try:
        config = json.loads(rows[0][2])
    except (ValueError, TypeError):
        _fail("CC Switch provider settings are invalid")
    if not isinstance(config, dict):
        _fail("CC Switch provider settings must be an object")
    return rows[0][0], rows[0][1], config


def _managed_sources(claude_dir):
    paths = [SYSTEM_MANAGED_DIR / "managed-settings.json"]
    try:
        paths.extend(sorted((SYSTEM_MANAGED_DIR / "managed-settings.d").glob("*.json")))
    except OSError:
        _fail("managed settings cannot be inspected")
    result = [("managed settings", _json(path, "managed settings")) for path in paths]
    if WINDOWS:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Policies\ClaudeCode", 0,
                                    winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY) as key:
                    value, _ = winreg.QueryValueEx(key, "Settings")
            except FileNotFoundError:
                continue
            except OSError:
                _fail("managed registry settings cannot be inspected")
            if value:
                _fail("managed registry settings require a supported policy evaluator")
    else:
        import pwd
        for path in (MANAGED_PREFERENCES / "com.anthropic.claudecode.plist",
                     MANAGED_PREFERENCES / pwd.getpwuid(os.getuid()).pw_name / "com.anthropic.claudecode.plist"):
            try:
                value = plistlib.loads(path.read_bytes())
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                _fail("managed preferences cannot be inspected")
            if value:
                _fail("managed preferences require a supported policy evaluator")
    if _json(claude_dir / "remote-settings.json", "remote managed settings"):
        _fail("remote managed settings require a supported policy evaluator")
    return result


def _project_sources(cwd):
    # Shared settings are cwd-local. Local consent settings can also come from an owned git root.
    paths = [("project", cwd / ".claude" / "settings.json")]
    git_root = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), None)
    if git_root is not None and git_root != cwd and git_root != Path.home():
        try:
            entries = [git_root, git_root / ".git"]
            if (git_root / ".claude").exists():
                entries.append(git_root / ".claude")
            # Windows has no POSIX uid. Check the root for conflicts too.
            # Project files can never supply the selected API credential.
            inspect_root = WINDOWS or all(p.lstat().st_uid == os.getuid() for p in entries)
        except OSError:
            inspect_root = False
        if inspect_root:
            paths.append(("local git root", git_root / ".claude" / "settings.local.json"))
    paths.append(("local", cwd / ".claude" / "settings.local.json"))
    return [(name, _json(path, name + " settings")) for name, path in paths]


@dataclass(frozen=True, repr=False)
class ConnectionSnapshot:
    model: str
    effort: str | None
    _environment: tuple = field(repr=False)
    _settings_json: str = field(repr=False)
    _metadata_json: str = field(repr=False)
    _secrets: tuple = field(repr=False)

    @property
    def metadata(self):
        return json.loads(self._metadata_json)

    @property
    def public_metadata(self):
        metadata = self.metadata
        return {key: metadata[key] for key in PUBLIC_METADATA_FIELDS}

    def require_destination(self, provider_id, endpoint):
        metadata = self.public_metadata
        if metadata["provider_id"] != provider_id or metadata["endpoint"] != _endpoint(endpoint):
            _fail("selected connection differs from expected provider or endpoint",
                  "connection_expectation_mismatch")
        return self

    @property
    def secret_values(self):
        return self._secrets

    def __repr__(self):
        return "ConnectionSnapshot(model=" + repr(self.model) + ", effort=" + repr(self.effort) + ")"

    def model_args(self):
        return ["--model", self.model]

    def settings_argument(self, path):
        # Claude vets every component of a --settings path. The Windows
        # sandbox can read the file but cannot inspect all of its ancestors.
        # Only the credential-free Windows overlay may travel on argv.
        return self._settings_json if WINDOWS else str(path)

    def child_environment(self, base_env):
        result = dict(base_env)
        for key in tuple(result):
            normalized = key.upper() if WINDOWS else key
            if normalized in ROUTING_ENV or normalized in MODEL_ENV:
                result.pop(key)
        result.update(self._environment)
        return result

    def write_settings(self, runtime_dir):
        directory = Path(runtime_dir)
        try:
            path = directory / "connection-settings.json"
            if WINDOWS:
                import windows_runtime
                windows_runtime.directory(directory)
                # Inherit this private directory's ACL, including the sandbox's
                # temporary grant when Codex launches its restricted account.
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_BINARY, 0o600)
            else:
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    _fail("connection runtime directory must be owner-only")
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self._settings_json)
                handle.flush()
                os.fsync(handle.fileno())
            return path
        except (OSError, ValueError):
            _fail("private connection settings could not be created")


def resolve_connection(cwd, *, environ=None, switch_dir=None, claude_dir=None,
                       model_override: str | None = None):
    ambient = dict(os.environ if environ is None else environ)
    directory = Path(switch_dir) if switch_dir is not None else Path.home() / ".cc-switch"
    config_dir = Path(claude_dir) if claude_dir is not None else Path(ambient.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    source = ambient.get("EXTERNAL_SUBAGENT_CLAUDE_CONNECTION", "cc-switch")
    if source not in ("cc-switch", "direct"):
        _fail("Claude connection source must be cc-switch or direct")
    legacy_path = config_dir / ".claude.json" if claude_dir is not None or ambient.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"
    if (config_dir / ".config.json").exists():
        legacy_path = config_dir / ".config.json"
    sources = [("ambient", {"env": ambient}), ("legacy user", _json(legacy_path, "legacy user settings")),
               ("user", _json(config_dir / "settings.json", "Claude user settings")), *_project_sources(Path(cwd).resolve())]
    managed = _managed_sources(config_dir)
    checked_sources = [(label, config, _check_supported(config, label)) for label, config in sources + managed]
    selected = None
    if source == "direct":
        identifier, name = "direct-api", "Claude direct API"
        provider_env = {}
        for label, config, environment in checked_sources[:3]:
            provider_env.update({key: value for key, value in environment.items()
                                 if key in ("ANTHROPIC_BASE_URL",) + AUTH_ENV})
    else:
        selected = _selected_provider(directory)
        identifier, name, provider = selected
        provider_env = _check_supported(provider, "selected provider")
    endpoint = _endpoint(provider_env.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"))
    credentials = {key: provider_env.get(key, "") for key in AUTH_ENV}
    if not any(credentials.values()):
        _fail("selected connection has no supported direct API credential")

    effective, effective_env, route_env, model_sources, secrets = {}, {}, {}, {}, set(credentials.values()) - {""}
    for label, config, environment in checked_sources:
        if label.startswith("managed"):
            if any(_active(environment.get(key)) for key in ROUTING_ENV) or any(_active(config.get(key)) for key in HELPERS):
                _fail("managed policy controls the connection")
            if config.get("sandbox", {}).get("enabled") is True:
                _fail("managed policy requires the Claude sandbox")
        if "ANTHROPIC_BASE_URL" in environment and _endpoint(environment["ANTHROPIC_BASE_URL"] or "https://api.anthropic.com") != endpoint:
            _fail(label + " API endpoint differs from selected provider", "connection_route_mismatch")
        for key in AUTH_ENV:
            value = environment.get(key)
            if value:
                secrets.add(value)
            if key in environment and (value or "") != credentials[key]:
                _fail(label + " API credential differs from selected provider", "connection_route_mismatch")
        route_env.update({key: value for key, value in environment.items() if key in ("ANTHROPIC_BASE_URL",) + AUTH_ENV})
        for key in MODEL_SETTINGS:
            if key in config and config[key] is not None:
                effective[key] = config[key]
                model_sources[key] = label
        effective_env.update({key: value for key, value in environment.items() if key in MODEL_ENV})
        if environment.get("ANTHROPIC_MODEL"):
            model_sources["env_model"] = label
        if environment.get("CLAUDE_CODE_EFFORT_LEVEL"):
            model_sources["env_effort"] = label

    if _endpoint(route_env.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com") != endpoint or any(
        route_env.get(key, "") != value for key, value in credentials.items()
    ):
        _fail("effective Claude connection differs from selected provider", "connection_route_mismatch")

    model = model_override if model_override is not None else (
        effective_env.get("ANTHROPIC_MODEL") or effective.get("model") or "default")
    if not isinstance(model, str) or not model or any(ord(char) < 32 for char in model):
        _fail("configured model is invalid")
    if any(secret in model for secret in secrets):
        _fail("configured model contains a credential")
    raw_effort = effective_env.get("CLAUDE_CODE_EFFORT_LEVEL", "")
    normalized_effort = raw_effort.lower()
    if normalized_effort in ("auto", "unset"):
        effort = None
    elif raw_effort:
        effort = {"med": "medium"}.get(normalized_effort, normalized_effort)
        if effort not in ("low", "medium", "high", "xhigh", "max") and not re.fullmatch(r"\d+", effort):
            _fail("configured effort is unsupported")
    else:
        effort = effective.get("effortLevel")
        if effort is not None and effort not in ("low", "medium", "high", "xhigh"):
            _fail("persisted effort is unsupported")

    if source == "cc-switch" and _selected_provider(directory) != selected:
        _fail("CC Switch changed while resolving the connection", "connection_selection_changed")
    frozen_env = {key.upper() if WINDOWS else key: "" for key in ROUTING_ENV + MODEL_ENV}
    frozen_env.update({"CLAUDE_CODE_USE_" + key: "0" for key in BACKENDS})
    frozen_env.update(credentials)
    frozen_env["ANTHROPIC_BASE_URL"] = endpoint
    frozen_env.update(effective_env)
    if WINDOWS and not raw_effort and effort and model_sources.get("effortLevel") in ("user", "legacy user"):
        # The sandbox has its own Claude home. Preserve the selected tier
        # without copying the original user settings or its other integrations.
        frozen_env["CLAUDE_CODE_EFFORT_LEVEL"] = effort
    if model_override is not None:
        frozen_env["ANTHROPIC_MODEL"] = model
    # User effortLevel has different semantics from flag effortLevel; keep persisted effort in its native tier.
    # On Windows the elevated sandbox receives a temporary ACL on this
    # directory. Keep credentials solely in the frozen child environment.
    settings_env = ({k: v for k, v in frozen_env.items() if k not in AUTH_ENV or not v}
                    if WINDOWS else frozen_env)
    settings = {"sandbox": {"enabled": False}, "env": settings_env,
                **{key: "" for key in HELPERS}, "model": model}
    metadata = {"provider_id": identifier, "provider_name": name, "endpoint": endpoint,
                "requested_model": model, "model_selection": "subagent" if model_override is not None else "cli",
                "model_source": "subagent config" if model_override is not None else (
                    model_sources.get("env_model") if effective_env.get("ANTHROPIC_MODEL") else model_sources.get("model", "default")),
                "requested_effort": effort, "effort_source": model_sources.get("env_effort") if raw_effort else model_sources.get("effortLevel", "default"),
                "auth_mechanism": "direct-api", "settings_sources": [label for label, config in sources if config]}
    def redact(value):
        if isinstance(value, str):
            for secret in secrets:
                value = value.replace(secret, "[REDACTED]")
        elif isinstance(value, dict):
            value = {key: redact(item) for key, item in value.items()}
        elif isinstance(value, list):
            value = [redact(item) for item in value]
        return value
    if WINDOWS and redact(settings) != settings:
        _fail("Claude settings contain a credential outside the authentication fields")
    metadata_json = json.dumps(redact(metadata), ensure_ascii=False)
    return ConnectionSnapshot(model, effort, tuple(frozen_env.items()), json.dumps(settings, ensure_ascii=False), metadata_json,
                              tuple(sorted(secrets, key=len, reverse=True)))
