"""One read-only synthetic inference via the worker's strict anonymous zero-price mode."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
import cloud_setup as cloud

bins = json.loads(cloud.BIN_FILE.read_text())
base = cloud.CODEX_HOME / "external-subagent"
bin_dir = base / "agents/bin"
sys.path.insert(0, str(bin_dir))
from codex_lifecycle import ScopeRegistry
import worker_runtime as runtime

state = cloud.ROOT / "live-state"
runtime.ensure_private_directory(state)
registry = ScopeRegistry(state, create=True)
project = cloud.ROOT / "live-math"
project.mkdir()
parent, turn, relay_turn, child = [str(uuid4()) for _ in range(4)]
owner = registry.register("owner", parent, turn, str(project))
relay = registry.register("relay", parent, relay_turn, str(project), child, "opencode-relay", owner_scope=owner)
model = "opencode/deepseek-v4.1-flash-free"
config = cloud.ROOT / "live-model.toml"
config.write_text('[opencode]\nmodel = "' + model + '"\n', encoding="utf-8")
env = {k: v for k,v in os.environ.items() if k.upper() in (
    "PATH","SYSTEMROOT","WINDIR","PATHEXT","COMSPEC","TEMP","TMP","APPDATA","LOCALAPPDATA","PROGRAMDATA","USERNAME","SYSTEMDRIVE")}
env.update(USERPROFILE=str(cloud.HOME), HOME=str(cloud.HOME), CODEX_HOME=str(cloud.CODEX_HOME),
           CODEX_THREAD_ID=child, EXTERNAL_SUBAGENT_WINDOWS_SANDBOX="elevated", PYTHONUTF8="1",
           EXTERNAL_SUBAGENT_OPENCODE_BIN=bins["opencode"], EXTERNAL_SUBAGENT_CODEX_BIN=bins["codex"])
base_cmd = [sys.executable, "-X", "utf8", "-B", str(bin_dir/"opencode_worker.py"), "--state-dir", str(state)]
cmd = [*base_cmd, "--cwd", str(project), "--name", "opencode-free-smoke", "--model-config", str(config),
       "--require-free", "--timeout", "120", "--sandbox", "read-only", "--owner-scope", owner, "--relay-scope", relay]
response = subprocess.run(cmd, input="Do not use tools. Multiply 61 by 47. Reply with just the decimal integer.",
                          text=True, encoding="utf-8", capture_output=True, env=env, cwd=project, timeout=155)
events = [json.loads(line) for line in response.stdout.splitlines()]
assert events, response.stderr[-600:]
last = events[-1]
print("Terminal event:",last["type"],"cleanup:",last.get("cleanup_confirmed"),"reason:",last.get("reason","")[:400],flush=True)
checked = next((event for event in events if event.get("status")=="connection_verified"),None)
assert checked and checked["requested_model"] == model and checked["auth_mechanism"]=="anonymous-public"
assert checked["other_models_disabled"] and checked["provider_id"]=="opencode"
assert checked["cost"] and all(b["input"]==b["output"]==0 and not any(b.get("cache",{}).values()) for b in checked["cost"])
print("Verified anonymous model, zero input/output/cache rate and no fallback:",model,flush=True)
assert response.returncode==0 and last["type"]=="worker.final" and last["cleanup_confirmed"] and last["text"].strip()=="2867"
ref=events[0]["run_ref"]
for args in (["--events","--event-id",str(last["seq"]),"--complete"],
             ["--acknowledge","--through",str(last["seq"]),"--sha256",last["event_sha256"]]):
    subprocess.run([*base_cmd,"--run-ref",ref,*args],check=True,env=env,cwd=project,capture_output=True,timeout=15)
print("Real anonymous arithmetic inference, exact final verification, ACK and cleanup passed.")
