"""Compare native chdir in the CI workspace, with an explicit read-only project."""
import json
import os
from pathlib import Path
import shutil
import sys
from cloud_setup import BIN_FILE, PROJECT, ROOT, run

codex = json.loads(BIN_FILE.read_text())["codex"]
node = shutil.which("node.exe")
mode = "mxc" if os.environ["RUNNER_ARCH"].upper() == "ARM64" else "elevated"
work = Path(os.environ["TEMP"])/"native relay project"
work.mkdir(exist_ok=True)
for project in (work, PROJECT):
    sample = project / "probe-input.json"
    sample.write_text('"readable"')
    for explicit in (False, True):
        fs = {":root": "read"}
        if explicit:
            fs[str(project)] = "read"
        profile = "{" + ",".join(json.dumps(k)+"="+json.dumps(v) for k,v in fs.items())+"}"
        cmd = [codex, "sandbox", "--include-managed-config", "-C", str(project), "-P", "probe",
               "-c", "permissions.probe.filesystem=" + profile,
               "-c", "permissions.probe.network.enabled=true", "-c", "permissions.probe.network.allow_local_binding=true", "--"]
        for label, command in (("python", [sys.executable, "-I", "-c", "import os,sys; os.chdir(sys.argv[1]); print(open('probe-input.json').read());", str(project)]),
                               ("node", [node, "-e", "process.chdir(process.argv[1]); console.log(require('fs').readFileSync('probe-input.json','utf8'))", str(project)])):
            proc = run(*cmd,*command, capture=True, check=False,timeout=20)
            print(mode, project.drive, explicit, label, proc.returncode, (proc.stdout + proc.stderr)[-1200:], flush=True)
