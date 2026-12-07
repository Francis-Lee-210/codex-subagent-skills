"""Install selected companion Skills from this release. Omit --apply to preview."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skills", nargs="+", choices=("configure-subagents", "manage-external-subagents"))
    parser.add_argument("--dest", required=True, type=Path, help="Destination Skill directory for the chosen scope")
    parser.add_argument("--apply", action="store_true", help="Install the Skills approved by the user")
    args = parser.parse_args()

    destination = args.dest.expanduser().resolve()
    pending = []
    for name in dict.fromkeys(args.skills):
        target = destination / name
        if (target / "SKILL.md").is_file():
            print(f"Already present: {target}")
        elif target.exists() or target.is_symlink():
            parser.exit(1, f"Existing path has no SKILL.md: {target}\n")
        else:
            pending.append(name)
    if not pending:
        return

    archive = Path(__file__).resolve().parents[1] / "assets" / "companions.zip"
    with ZipFile(archive) as bundle:
        for name in pending:
            if name + "/SKILL.md" not in bundle.namelist():
                parser.exit(1, f"Companion missing from {archive}: {name}\n")
            if not args.apply:
                print(f"Would install: {destination / name}")
        if not args.apply:
            return

        destination.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination, prefix=".setup-subagents-") as scratch:
            members = [entry for entry in bundle.namelist() if entry.partition("/")[0] in pending]
            bundle.extractall(scratch, members=members)
            for name in pending:
                target = destination / name
                if target.exists() or target.is_symlink():
                    parser.exit(1, f"Destination now exists: {target}\n")
                (Path(scratch) / name).rename(target)
                print(f"Installed: {target}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, BadZipFile) as error:
        raise SystemExit(str(error)) from None
