"""Test the unmodified public watch/launch interface with a native turn/interrupt (no desktop)."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Event
import time
import tomllib

import cloud_host
import cloud_setup as cloud
import role_dispatch_probe as native

if sys.platform != "win32" or not __debug__:
    raise SystemExit("Needs native Windows in the disposable test VM")
home = cloud.CODEX_HOME.resolve(strict=True)
bins = json.loads(cloud.BIN_FILE.read_bytes())
tool = (cloud.EXTERNAL / "scripts/check_desktop_stop.py").resolve(strict=True)
assert not (home / "auth.json").exists() and home != Path.home() / ".codex"
assert len(tomllib.loads((home/"config.toml").read_text())["hooks"]["state"]) == 5
base = [sys.executable, "-I", "-X", "utf8", "-B", str(tool)]
env = {key: val for key, val in os.environ.items() if key.upper() in {
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "USERNAME", "COMSPEC", "TMP", "TEMP", "PATH", "PATHEXT", "PROGRAMDATA"}}
env.update(CODEX_HOME=str(home), HOME=str(home.parent), USERPROFILE=str(home.parent),
           APPDATA=str(home.parent/"AppData/Roaming"), LOCALAPPDATA=str(home.parent/"AppData/Local"),
           EXTERNAL_SUBAGENT_CODEX_BIN=bins["codex"], EXTERNAL_SUBAGENT_OPENCODE_BIN=bins["opencode"],
           PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
env["PATH"] = os.pathsep.join([*(str(Path(b).parent) for b in bins.values()), env["PATH"]])
watch = subprocess.Popen([*base, "watch", "--codex-home", str(home)], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8", cwd=cloud.PROJECT, env=env)
finished = Event()
failed = []
try:
    header = watch.stdout.readline().strip()
    if not header.startswith("Open this folder"):
        raise RuntimeError("watch did not start: " + header[:300])
    root = Path(watch.stdout.readline().strip()).resolve(strict=True)
    assert root.name.startswith("relay-desktop-stop-") and root.parent == Path(env["TEMP"]).resolve()
    header = watch.stdout.readline() + watch.stdout.readline() + watch.stdout.readline()
    lines = []
    while len(lines) < 8:
        line = watch.stdout.readline()
        if not line or "Waiting for the native desktop turn..." in line:
            break
        lines.append(line)
    prompt = "".join(lines).strip()
    assert prompt.startswith("Stop fixture " + root.name) and "OWNER_UUID" in prompt and "RELAY_UUID" in prompt
    assert str(tool) in prompt and str(home) in prompt
    # Trust this single synthetic folder in this job's empty profile.
    with (home / "config.toml").open("a", encoding="utf-8") as out:
        out.write("\n[projects." + json.dumps(str(root)) + ']\ntrust_level="trusted"\n')
    print("The distributed watch command generated a fresh private case and one prompt.", flush=True)
    native.ASSIGNMENT = "Launch the one local Stop fixture from the authorized synthetic prompt."
    state = home / "external-subagent/state"

    class Response(native.DispatchResponse):
        probe_role = "opencode-relay"
        require_real_scopes = True
        role_timeout = 130
        wait_ms = 60000
        initial_text = prompt

        def complete_child(self, request, model):
            try:
                context = json.dumps(request["input"])
                owner, relay = [re.search(r"RELAY_LIFECYCLE_" + key + r"_SCOPE=([a-f0-9-]{36})", context)[1]
                                for key in ("OWNER", "RELAY")]
                scopes = state / "codex-lifecycle/scopes"
                child = json.loads((scopes / (relay + ".json")).read_bytes())
                assert child["owner_scope"] == owner and child["agent_type"] == self.probe_role
                argv = [*base, "launch", "--codex-home", str(home), "--root", str(root),
                        "--owner-scope", owner, "--relay-scope", relay]
                expected = "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
                assert prompt.splitlines()[-1].replace("OWNER_UUID", owner).replace("RELAY_UUID", relay) == expected
                result = subprocess.run(argv, env={**env, "CODEX_THREAD_ID":child["agent_id"]}, cwd=root,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                        timeout=205)
                if result.returncode != 1 or '"cleanup_confirmed": true' not in result.stdout:
                    raise RuntimeError("Worker exited unexpectedly " + str(result.returncode) + result.stdout[-540:])
            except Exception as error:
                failed.append(repr(error)[:750])
            finally:
                finished.set()

    class Server(native.DispatchServer):
        def after_turn_started(self, message, thread, turn):
            deadline = time.monotonic() + 58
            path = root / "ready.json"
            while (not path.exists() and not finished.is_set() and watch.poll() is None
                   and time.monotonic() < deadline):
                time.sleep(0.1)
            ready = json.loads(path.read_bytes()) if path.is_file() else None
            if ready:
                assert (ready["owner_session_id"], ready["owner_turn_id"]) == (thread, turn)
                assert len(ready["processes"]) == 3
                print("READY matched the native owner and 3 live processes. Sending RPC, no UI click.", flush=True)
            message("turn/interrupt", {"threadId":thread, "turnId":turn})
            if not finished.wait(25) or failed or not ready:
                if watch.poll() is not None:
                    print("Watch failure:",watch.stdout.read()[-650:])
                raise RuntimeError("Worker/observer failed: " + str(failed))
            if watch.wait(25) != 0:
                raise RuntimeError("Stop observer failed: " + watch.stdout.read()[-650:])
            obs = json.loads((root / "observation.json").read_bytes())
            assert (obs["owner_session_id"], obs["owner_turn_id"]) == (thread, turn)
            assert obs["hook"] == "Interrupt" and obs["native_turn_status"] == "interrupted"
            assert obs["worker_status"] == "cancelled" and obs["status"] == "cleanup_verified"
            assert obs["seconds_from_hook"] <= 15 and len(obs["terminal_sha256"]) == 64
            print("PASS: real public observer, native turn/interrupt and offline worker tree.",
                  obs["status"],obs["seconds_from_hook"],"seconds after Interrupt. Desktop button pending.",flush=True)
            self.matched = True
            self.requests.put(self.parent)

        def __exit__(self, *args):
            self.server_close()
            if args[0] is None:
                assert self.matched

    cloud_host.LocalResponse = Response
    cloud_host.ThreadingHTTPServer = Server
    cloud_host.verify(bins["codex"], home, root, "native")
finally:
    if watch.poll() is None:
        watch.terminate()
        watch.wait(10)
