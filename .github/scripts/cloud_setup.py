"""Exercise an public candidate in a throwaway Codex home on a hosted VM."""
import hashlib
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
from zipfile import ZipFile

ROOT = Path(os.environ["RUNNER_TEMP"]) / "cloud-skill-acceptance"
HOME = ROOT / "test user"
CODEX_HOME = HOME / ".codex"
PROJECT = ROOT / "form project"
SKILLS = PROJECT / ".agents" / "skills"
SETUP = SKILLS / "setup-subagents"
NATIVE = SKILLS / "configure-subagents"
EXTERNAL = SKILLS / "manage-external-subagents"
BIN_FILE = ROOT / "binaries.json"
IS_WINDOWS = sys.platform == "win32"
COMPANIONS = [NATIVE.name, EXTERNAL.name]
INPUTS = {
    "macos": (
        "aarch64-apple-darwin", "b945d88aa513c6eaa7bb8cacf8e81622e87653e72b205babacd8962362000915",
        "darwin-arm64", "d5a8c9fb4b121ebd531d9369d7ba6ce8af91c9d4d51d6685dbb4e0c7224fa5f3"),
    "windows-arm": (
        "aarch64-pc-windows-msvc", "0c67784fd30b62f56fa707cd734f8af5cfee473a4b4276a0a74ea292b979e477",
        "windows-arm64", "0081574c145d60fc6b0079db558ca1b071394b8ccc4549424dec0acb66706942"),
    "windows-x64": (
        "x86_64-pc-windows-msvc", "d573b2f9ccf380d05a1628b2e17c991230e7efa7064c6899c98653c019a51886",
        "windows-x64", "a8ab3034ca5b3ec8476e9ee73b1dc334b6d8e93edaaf224b3d2a5205e2cbfb99"),
}


def run(*args, check=True, capture=False, timeout=240):
    env = os.environ.copy()
    for name in ("HOME", "USERPROFILE"):
        env[name] = str(HOME)
    env.update(CODEX_HOME=str(CODEX_HOME), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if BIN_FILE.exists():
        bins = json.loads(BIN_FILE.read_text())
        env["EXTERNAL_SUBAGENT_CODEX_BIN"] = bins["codex"]
        env["EXTERNAL_SUBAGENT_OPENCODE_BIN"] = bins["opencode"]
        env["PATH"] = os.pathsep.join([*(str(Path(b).parent) for b in bins.values()), env["PATH"]])
    return subprocess.run([os.fspath(a) for a in args], env=env, cwd=PROJECT,
                          check=check, capture_output=capture, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def download(base, name, digest, algorithm="sha256"):
    dest = ROOT / name
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
                    "--max-time", "240", "--output", str(dest), f"{base}/{name}"], check=True)
    with dest.open("rb") as f:
        actual = hashlib.file_digest(f, algorithm).hexdigest()
    if actual != digest:
        raise RuntimeError(f"{name}: {algorithm} mismatch {actual}")
    print(f"Verified {name} {algorithm}={actual}", flush=True)
    return dest


def prepare():
    print(f"Host: {platform.platform()} ({platform.machine()}); Python {platform.python_version()}", flush=True)
    for path in (CODEX_HOME, PROJECT):
        path.mkdir(parents=True)
    run("git", "init", "--quiet")
    with (CODEX_HOME / "config.toml").open("w", encoding="utf-8") as f:
        f.write("[projects." + json.dumps(str(PROJECT.resolve())) + ']\ntrust_level = "trusted"\n')
    shutil.copytree(Path(__file__).resolve().parents[2] / "skills/setup-subagents", SETUP)
    if IS_WINDOWS:
        mode = os.environ["TEST_WINDOWS_BACKEND"]
        with (CODEX_HOME / "config.toml").open("a", encoding="utf-8") as f:
            f.write(f'[windows]\nsandbox = "{mode}"\n')
        print(f"Native sandbox chosen for this fixture: {mode}", flush=True)
    kind = "macos"
    if IS_WINDOWS:
        arch = os.environ["RUNNER_ARCH"].upper()
        kind = {"ARM64": "windows-arm", "X64": "windows-x64"}[arch]
    codex_arch, codex_hash, cli_arch, cli_hash = INPUTS[kind]
    if IS_WINDOWS and os.environ.get("TEST_OPENCODE_X64") == "1":
        _, _, cli_arch, cli_hash = INPUTS["windows-x64"]
    codex_package = download("https://github.com/openai/codex/releases/download/rust-v0.175.0",
                             f"codex-package-{codex_arch}.tar.gz", codex_hash)
    cli_package = download("https://github.com/anomalyco/opencode/releases/download/v2.4.2",
                           f"opencode-{cli_arch}.zip", cli_hash)
    tools = ROOT / "tools"
    for package, tool in ((codex_package, "codex"), (cli_package, "opencode")):
        dest = tools / tool
        dest.mkdir(parents=True)
        run("tar", "-xf", package, "-C", dest)
    bins = {}
    for name in ("codex", "opencode"):
        filename = name + (".exe" if IS_WINDOWS else "")
        files = [p for p in (tools/name).rglob(filename) if p.is_file()]
        if not files:
            raise RuntimeError(f"Missing {filename} in official package")
        binary = min(files, key=lambda p: len(p.parts))
        if not IS_WINDOWS:
            binary.chmod(0o755)
        bins[name] = str(binary)
    arm = kind == "windows-arm"
    suffix = "arm64" if arm else "x64"
    claude = download(f"https://downloads.claude.ai/claude-code-releases/2.1.332/win32-{suffix}", "claude.exe",
                      "3e5f5a60279364592f2be7b35a7812f8474e5c8ac809203ceb0a4b12bcd02f32" if arm else
                      "e6652f9170a07df45f1db3e0520f1df0f7b385181ff74f70f49398a67b5fd320")
    agy = download("https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.29-4984632496750592/" + kind,
                   f"cli_windows_{suffix}.exe",
                   "d52c46048399dd3f880ecadf9667b716ceb45086055fde6c6079cedacdcd75b4b7ec17169ea721a07957c298a5fb6b2e59e8c88d368c5807a89f0ecba962c1b6" if arm else
                   "63eefc00e67f8ccde8a0d24abcb1af4a6ebb275f81391ffd2d6393f67048e5368b4bcfa3fcf8eeb73ab219a8ca4ac03fc56eae12ac1154f2507805cc9a0bd4ab",
                   "sha512")
    for name, path in (("claude", claude), ("agy", agy)):
        dest = tools / name / (name + ".exe")
        dest.parent.mkdir()
        path.rename(dest)
        bins[name] = str(dest)
    BIN_FILE.write_text(json.dumps(bins))
    for name, binary in bins.items():
        version = run(binary, "--version", capture=True)
        print(name, version.stdout.strip(), flush=True)
    print("Installed setup-subagents into fresh project's .agents/skills; no companion copies.", flush=True)


def companions():
    installer = SETUP / "scripts/install_companions.py"
    assert list(SKILLS.iterdir()) == [SETUP]
    run(sys.executable, "-B", installer, "--dest", SKILLS, *COMPANIONS)
    assert list(SKILLS.iterdir()) == [SETUP]
    run(sys.executable, "-B", installer, "--dest", SKILLS, *COMPANIONS, "--apply")
    assert all((SKILLS / name / "SKILL.md").is_file() for name in COMPANIONS)
    print("User choice exercised: install both companions. Preview was read-only.", flush=True)


def native():
    renderer = NATIVE / "scripts/render_roles.py"
    roles = json.loads(run(sys.executable, "-B", renderer, "--profile", "economy", capture=True).stdout)
    dest = CODEX_HOME / "agents"
    dest.mkdir(exist_ok=True)
    for name, content in roles["native_roles"].items():
        path = dest / (name + ".toml")
        path.write_text(content, encoding="utf-8")
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        print(f"Installed {name}: {data['model']} / {data['model_reasoning_effort']}", flush=True)
    assert len(roles["native_roles"]) == 3


def external():
    manager = EXTERNAL / "scripts/manage_relays.py"
    base = [sys.executable, "-B", manager, "install", "opencode", "--codex-home", CODEX_HOME, "--connection", "configured"]
    if os.environ.get("TEST_RELAY_MODE"):
        base += ["--windows-sandbox",os.environ["TEST_RELAY_MODE"]]
    run(*base)
    assert not (CODEX_HOME / "hooks.json").exists()
    run(*base, "--apply")
    repeat = json.loads(run(*base, "--apply", capture=True).stdout)
    assert repeat["changed"] == []
    for cli in ("agy", "claude"):
        run(sys.executable, "-B", manager, "install", cli, "--codex-home", CODEX_HOME,
            "--windows-sandbox", "elevated", "--apply")
    run(sys.executable, "-B", manager, "doctor", "--codex-home", CODEX_HOME)
    hooks = json.loads((CODEX_HOME / "hooks.json").read_text())["hooks"]
    assert set(hooks) == {"UserPromptSubmit", "SubagentStart", "Interrupt", "Stop", "SubagentStop"}
    print("Installed three Relays and all five local hook entries.", flush=True)
    return 0


def observe(stage):
    codex_bin = json.loads(BIN_FILE.read_text())["codex"]
    subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("cloud_host.py").resolve()),
                    codex_bin, str(CODEX_HOME), str(PROJECT), stage], cwd=PROJECT, check=True, timeout=320)


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "prepare":
        prepare()
    elif action == "companions":
        companions()
    elif action == "native":
        native()
    elif action == "external":
        sys.exit(external())
    elif action in ("claude", "agy"):
        bins = json.loads(BIN_FILE.read_text())
        run(sys.executable, "-X", "utf8", "-B", Path(__file__).with_name(f"check_{action}_native.py"),
            "--bin-dir", CODEX_HOME / "external-subagent/agents/bin",
            f"--{action}", bins[action], "--codex", bins["codex"], "--windows-sandbox", "elevated", timeout=420)
    elif action == "host":
        observe(sys.argv[2])
    elif action == "runtime-tests":
        tests = Path(__file__).with_name("runtime_tests").resolve()
        if tests.exists():
            run(sys.executable, "-B", "-m", "unittest", "discover", "-s", tests, "-v")
    elif action in ("native-dispatch", "hook-dispatch"):
        binary = json.loads(BIN_FILE.read_text())["codex"]
        subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("role_dispatch_probe.py").resolve()),
                        binary, str(CODEX_HOME), str(PROJECT), "--role",
                        "opencode-relay" if action == "hook-dispatch" else "luna-worker"], cwd=PROJECT, check=True, timeout=125)
    elif action == "host-worker":
        bins = json.loads(BIN_FILE.read_text())
        subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("actual_relay_dispatch.py").resolve()),
                        bins["codex"], bins["opencode"], str(CODEX_HOME), str(PROJECT), sys.argv[2]], cwd=PROJECT,
                       check=True, timeout=225)
    elif action == "diag-setup":
        path = CODEX_HOME / "external-subagent/agents/bin/opencode_connection.py"
        src = path.read_text(encoding="utf-8")
        src = src.replace('[self.executable, "serve",', '[self.executable, "--print-logs", "--log-level", "debug", "serve",')
        src = src.replace('(self.runtime_dir / "server.stderr.log").open("xb")', 'open(' + repr(str(ROOT / "synthetic-server.log")) + ', "ab")')
        path.write_text(src, encoding="utf-8")
    elif action == "dispatch":
        bins = json.loads(BIN_FILE.read_text())
        args = (sys.executable, "-B", Path(__file__).with_name("cloud_relay.py"), "--codex-home", CODEX_HOME,
                "--project", PROJECT, "--opencode", bins["opencode"], "--codex", bins["codex"])
        if os.environ.get("TEST_WINDOWS_BACKEND") == "mxc" and not os.environ.get("TEST_RELAY_MODE"):
            result = run(*args, timeout=300, capture=True, check=False)
            if result.returncode:
                log = result.stdout + result.stderr
                assert "EPERM: operation not permitted, chdir" in log, log
                assert "OpenCode API GET /api/plugin returned 500" in log and '"cleanup_confirmed": true' in log, log
                assert "configure this Relay with --windows-sandbox elevated" in log, log
                assert "OpenCode did not reach the local fixture" in log, log
                print("OpenCode 2.4.2 in MXC could not enter the project. Verified actionable failure, zero model requests and confirmed cleanup.", flush=True)
            else:
                print(result.stdout)
        else:
            run(*args, timeout=300)
    else:
        raise SystemExit("Unsupported stage")
