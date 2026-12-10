"""Inspect the real Codex Windows sandbox before exercising the Relay."""
import json
from pathlib import Path
import subprocess
from cloud_setup import BIN_FILE, CODEX_HOME, PROJECT, ROOT, run

codex = json.loads(BIN_FILE.read_text())["codex"]
state = ROOT / "private fixture"
state.mkdir(exist_ok=True)
(state / "sample.txt").write_text("synthetic")
script = PROJECT / "boundaries.ps1"
script.write_text("""
param($PrivateSample, $WorkspaceSample)
$ErrorActionPreference = 'Stop'
try { [void][IO.File]::ReadAllText($PrivateSample); $private = 'readable' }
catch [System.UnauthorizedAccessException] { $private = 'denied' }
try { [IO.File]::WriteAllText($WorkspaceSample, 'sample'); $workspace = 'writable' }
catch [System.UnauthorizedAccessException] { $workspace = 'denied' }
Write-Output "private=$private workspace=$workspace"
""", encoding="utf-8")
for command in (["--version"], ["sandbox", "--help"], ["sandbox", "windows", "--help"]):
    result = run(codex, *command, capture=True, check=False)
    print((result.stdout + result.stderr)[:6500], flush=True)
for backend in ("mxc", "elevated"):
    fs = json.dumps(str(state))
    fs = '{":root"="read",' + fs + '="deny"}'
    result = run(codex, "-c", f'windows.sandbox="{backend}"', "sandbox", "--include-managed-config",
                 "-P", "opencode_worker", "-C", str(PROJECT),
                 "-c", "permissions.opencode_worker.filesystem=" + fs,
                 "-c", "permissions.opencode_worker.network.enabled=true",
                 "-c", "permissions.opencode_worker.network.allow_local_binding=true", "--",
                 "powershell.exe", "-NoProfile", "-NonInteractive", "-File", script,
                 state/"sample.txt", PROJECT/"sample-output.txt", capture=True, check=False, timeout=85)
    print(f"{backend} exit {result.returncode}\n{result.stdout}\n{result.stderr}", flush=True)
