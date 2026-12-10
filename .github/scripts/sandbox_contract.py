"""Exercise the installed worker's actual native Windows sandbox profiles."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from cloud_setup import CODEX_HOME, PROJECT, BIN_FILE

sys.path.insert(0, str(CODEX_HOME / "external-subagent/agents/bin"))
from opencode_worker import sandbox_command
from worker_runtime import ensure_private_directory

if os.name == 'nt':
    import re, tomllib
    role = tomllib.loads((CODEX_HOME/"agents/opencode-relay.toml").read_text(encoding="utf-8"))["developer_instructions"]
    sandbox_selection = re.search(r"\$env:EXTERNAL_SUBAGENT_WINDOWS_SANDBOX = '(host|elevated)'",role)[1]
    assert sandbox_selection == (os.environ.get("TEST_RELAY_MODE") or "host")
    os.environ["EXTERNAL_SUBAGENT_WINDOWS_SANDBOX"] = sandbox_selection
codex = json.loads(BIN_FILE.read_text())["codex"]
state = CODEX_HOME/"external-subagent/state"
ensure_private_directory(state)
for subdir in ["control_tokens", "events", "codex-lifecycle"]:
    ensure_private_directory(state/subdir)
token = state/"control_tokens/probe-only.txt"
token.write_text("synthetic")
child = """
from pathlib import Path
import json, sys
def can_write(target):
    try:
        Path(target).write_text("synthetic")
        return True
    except PermissionError:
        return False
root = Path(sys.argv[1])
print(json.dumps([can_write(root/"probe-output.txt"),can_write(root/".git/probe-output.txt")]))
"""
with tempfile.TemporaryDirectory() as directory:
    temp = Path(directory)
    scratch = temp/"runtime"
    data = temp/"data"
    scratch.mkdir()
    (scratch/"tmp").mkdir()
    data.mkdir()
    for profile, expected in [("read-only",[False, False]),("workspace-write",[True,False])]:
        args = sandbox_command([sys.executable,"-I","-c",child,str(PROJECT)], PROJECT,state,scratch,data,profile,
                               launcher=codex,token_path=token)
        proc = subprocess.run(args, cwd=PROJECT,capture_output=True,text=True,timeout=60,
                              env={**os.environ,"CODEX_HOME":str(CODEX_HOME),"TEMP":str(scratch)})
        assert proc.returncode==0,(proc.stdout,proc.stderr)
        assert json.loads(proc.stdout)==expected, (profile, proc.stdout)
        print(profile, "protected the control token and .git; workspace-write allowed =",expected[0],flush=True)
