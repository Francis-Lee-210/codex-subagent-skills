#!/usr/bin/env python3
"""Preview role TOMLs, parent routing, Relay defaults and a separate main model suggestion."""

import argparse
import json
from pathlib import Path
import tomllib


def main():
    assets = Path(__file__).resolve().parents[1] / "assets"
    profiles = tomllib.loads((assets / "profiles.toml").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=tuple(profiles))
    parser.add_argument("--include-terra", action="store_true", help="Add the optional visual specialist.")
    args = parser.parse_args()
    preset = profiles[args.profile]
    role_templates = tomllib.loads((assets / "native-roles.toml").read_text(encoding="utf-8"))
    native_roles = {}
    for name, template in role_templates.items():
        if name == "computer-use-worker" and not args.include_terra:
            continue
        fields = {"name": name, **preset[name], **template}
        native_roles[name] = "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in fields.items()
        )
    routing = (assets.parent / "references/routing.md").read_text(encoding="utf-8")
    print(json.dumps({"profile": args.profile, "native_roles": native_roles, "routing": routing,
                      "relay_defaults": preset["relay"], "main_suggestion": preset["main"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
