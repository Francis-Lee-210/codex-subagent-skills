#!/usr/bin/env python3
"""Print native Codex role TOMLs and Relay model defaults for a preset."""

import argparse
import json
from pathlib import Path
import tomllib


def main():
    assets = Path(__file__).resolve().parents[1] / "assets"
    profiles = tomllib.loads((assets / "profiles.toml").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=tuple(profiles))
    args = parser.parse_args()
    preset = profiles[args.profile]
    role_templates = tomllib.loads((assets / "native-roles.toml").read_text(encoding="utf-8"))
    native_roles = {}
    for name, template in role_templates.items():
        fields = {"name": name, **preset[name], **template}
        native_roles[name] = "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in fields.items()
        )
    print(json.dumps({"profile": args.profile, "native_roles": native_roles,
                      "relay_defaults": preset["relay"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
