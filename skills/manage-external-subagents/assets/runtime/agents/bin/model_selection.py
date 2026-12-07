"""Read the project-only external model overrides shared by the CLI adapters."""
from pathlib import Path
import tomllib


DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "models.toml"
BACKENDS = ("claude-code", "opencode", "agy")


def load_model_override(backend: str, config_path=None) -> str | None:
    """Return an explicit model, or None to follow that CLI's configuration."""
    if backend not in BACKENDS:
        raise ValueError("unsupported model selection backend")
    path = Path(config_path).expanduser() if config_path is not None else DEFAULT_CONFIG
    try:
        contents = path.read_bytes()
    except FileNotFoundError:
        if config_path is not None:
            raise ValueError("explicit model selection config is missing") from None
        return None
    try:
        config = tomllib.loads(contents.decode("utf-8"))
    except (UnicodeError, tomllib.TOMLDecodeError):
        raise ValueError("model selection config must be valid TOML") from None
    if config.keys() - set(BACKENDS):
        raise ValueError("model selection config contains an unsupported section")
    for settings in config.values():
        if not isinstance(settings, dict) or settings.keys() - {"model"}:
            raise ValueError("model selection sections accept only a model field")
        if "model" in settings:
            model = settings["model"]
            if (not isinstance(model, str) or not model or model != model.strip()
                    or any(ord(char) < 32 or ord(char) == 127 for char in model)):
                raise ValueError("model selection requires a nonempty model string without control characters")
    return config.get(backend, {}).get("model")
