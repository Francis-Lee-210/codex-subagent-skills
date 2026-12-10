"""Install or repair selected companion Skills. Omit --apply to preview missing files."""
import argparse
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skills", nargs="+", choices=("configure-subagents", "manage-external-subagents"))
    parser.add_argument("--dest", required=True, type=Path, help="Destination Skill directory for the chosen scope")
    parser.add_argument("--apply", action="store_true", help="Add the files approved by the user")
    args = parser.parse_args()

    destination = args.dest.expanduser().resolve()
    archive = Path(__file__).resolve().parents[1] / "assets" / "companions.zip"
    with ZipFile(archive) as bundle:
        files = {}
        for member in bundle.infolist():
            parts = member.filename.split("/")
            if member.is_dir() or parts[0] not in args.skills:
                continue
            if len(parts) < 2 or any(part in ("", ".", "..") or "\\" in part or ":" in part for part in parts):
                parser.exit(1, f"Invalid companion file in {archive}: {member.filename}\n")
            relative = Path(*parts)
            if relative in files:
                parser.exit(1, f"Duplicate companion file in {archive}: {relative}\n")
            files[relative] = member

        for name in dict.fromkeys(args.skills):
            if Path(name, "SKILL.md") not in files:
                parser.exit(1, f"Companion missing from {archive}: {name}\n")

        directories = {destination / parent for relative in files for parent in relative.parents}
        directories.update(destination.parents)
        for directory in sorted(directories):
            if directory.is_symlink() or (
                directory.exists() and (not directory.is_dir() or directory.resolve() != directory)
            ):
                parser.exit(1, f"Expected a regular directory: {directory}\n")

        pending = {}
        # Add a new Skill entrypoint after its supporting files are in place.
        for relative, member in sorted(files.items(), key=lambda item: item[0].name == "SKILL.md"):
            target = destination / relative
            if target.is_symlink() or (target.exists() and not target.is_file()):
                parser.exit(1, f"Expected a regular file: {target}\n")
            if not target.exists():
                pending[relative] = member

        missing_skills = {relative.parts[0] for relative in pending}
        for name in dict.fromkeys(args.skills):
            if name not in missing_skills:
                print(f"Release files already present: {destination / name}")

        for relative, member in pending.items():
            target = destination / relative
            if not args.apply:
                print(f"Would add: {target}")
                continue
            contents = bundle.read(member)
            target.parent.mkdir(parents=True, exist_ok=True)
            output = target.open("xb")
            try:
                with output:
                    output.write(contents)
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            print(f"Added: {target}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, BadZipFile) as error:
        raise SystemExit(str(error)) from None
