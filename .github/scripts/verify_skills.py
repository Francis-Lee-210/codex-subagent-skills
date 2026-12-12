"""Exercise the public checkout with temporary homes, without any model calls."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from zipfile import ZipFile


def verify():
    root = Path(__file__).resolve().parents[2]
    skills = root / "skills"
    companions = ("configure-subagents", "manage-external-subagents")
    expected = {p.relative_to(skills).as_posix(): p for name in companions
                for p in (skills / name).rglob("*") if p.is_file()}
    with ZipFile(skills / "setup-subagents/assets/companions.zip") as archive:
        assert sorted(archive.namelist()) == sorted(expected), "Companion file list differs"
        for name, path in expected.items():
            assert archive.read(name) == path.read_bytes(), f"Stale companion file: {name}"
    for name in ("setup-subagents", *companions):
        assert (skills / name / "LICENSE").read_bytes() == (root / "LICENSE").read_bytes()
    print("Bundled companions match the published files.", flush=True)

    with tempfile.TemporaryDirectory(prefix="skill verification ") as directory:
        home = Path(directory).resolve()
        config = home / ".codex"
        dest = home / ".agents/skills"
        setup = dest / "setup-subagents"
        shutil.copytree(skills / setup.name, setup)
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "CODEX_HOME": str(config),
               "PYTHONUTF8": "1"}

        def run(script, *args, check=True):
            return subprocess.run([sys.executable, "-B", str(script), *args], cwd=home,
                                  env=env, check=check, text=True, encoding="utf-8", stdout=subprocess.PIPE)

        benchmark = root / "docs/benchmark"
        env["TMPDIR"] = env["TMP"] = env["TEMP"] = str(home)
        run(benchmark / "fixtures.py")
        run(benchmark / "summary.py")
        print("Benchmark input hashes and anonymized attempt counts passed.", flush=True)

        installer = setup / "scripts/install_companions.py"
        install = ["--dest", str(dest), *companions]
        run(installer, *install)
        assert list(dest.iterdir()) == [setup], "Preview wrote to the Skill directory"
        run(installer, *install, "--apply")
        for name, path in expected.items():
            assert (dest / name).read_bytes() == path.read_bytes(), f"Incomplete installation: {name}"

        native = dest / "configure-subagents"
        renderer = native / "scripts/render_roles.py"
        renderer.unlink()
        entry = native / "SKILL.md"
        entry.write_bytes(b"Local instructions\n")
        run(installer, *install)
        assert not renderer.exists(), "Repair preview wrote a file"
        run(installer, *install, "--apply")
        assert entry.read_bytes() == b"Local instructions\n", "Repair overwrote an existing file"
        assert renderer.read_bytes() == (skills / "configure-subagents/scripts/render_roles.py").read_bytes()
        print("Setup-only install, read-only preview and missing-file repair passed.", flush=True)

        roles = tomllib.loads((native / "assets/native-roles.toml").read_text(encoding="utf-8"))
        profiles = tomllib.loads((native / "assets/profiles.toml").read_text(encoding="utf-8"))
        core_roles = {"luna-worker", "sol-worker", "astra-specialist"}
        for profile in ("economy", "balanced", "capability"):
            for terra_options in ([], ["--include-terra"]):
                output = json.loads(run(renderer, "--profile", profile, *terra_options).stdout)
                assert output["routing"] == (native / "references/routing.md").read_text(encoding="utf-8")
                expected_roles = core_roles | {"computer-use-worker"} if terra_options else core_roles
                assert output["native_roles"].keys() == expected_roles
                for name, role in output["native_roles"].items():
                    assert tomllib.loads(role) == {"name": name, **profiles[profile][name], **roles[name]}
                assert output["relay_defaults"] == profiles[profile]["relay"]
                assert output["main_suggestion"] == profiles[profile]["main"]
        assert not config.exists(), "Rendering presets wrote to the Codex home"
        print("Three native role presets and optional Terra passed.", flush=True)

        if sys.platform in ("darwin", "win32"):
            manager = dest / "manage-external-subagents/scripts/manage_relays.py"
            env.update(EXTERNAL_SUBAGENT_OPENCODE_BIN=sys.executable, EXTERNAL_SUBAGENT_CODEX_BIN=sys.executable)
            for cli in ("opencode", "claude", "agy"):
                env[f"EXTERNAL_SUBAGENT_{cli.upper()}_BIN"] = sys.executable
                options = ["--windows-sandbox", "elevated"] if sys.platform == "win32" and cli == "agy" else []
                run(manager, "install", cli, *options, "--apply")
                run(manager, "doctor", cli)
            run(manager, "doctor")
            run(manager, "remove", "claude", "--apply")
            run(manager, "doctor")
            assert not (config / "agents/claude-relay.toml").exists()
            (config / "hooks.json").unlink()
            assert run(manager, "doctor", "opencode", check=False).returncode != 0, "Missing hooks went undetected"
            print("All three offline Relay installations, shared hooks and diagnosis passed.")

        if sys.platform == "win32":
            runtime = dest / "manage-external-subagents/assets/runtime/agents/bin"
            subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(root / ".github/tests"),
                            "-p", "test_*.py", "-v"], cwd=home, check=True,
                           env={**env, "PYTHONPATH": str(runtime)})


if __name__ == "__main__":
    verify()
