"""Native Windows job and private-state behavior. No external services."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import worker_runtime as runtime

if os.name == "nt":
    import windows_runtime


@unittest.skipUnless(os.name == "nt", "Win32 job objects and ACLs")
class WindowsRuntimeTests(unittest.TestCase):
    def test_worker_start_event_reaches_real_stdout_pipe_and_file(self):
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import worker_runtime as w;"
                  "w.emit('worker.started', run_ref='测-7')")
        cmd = [sys.executable, "-X", "utf8", "-B", "-c", script, str(Path(runtime.__file__).parent)]
        pipe = subprocess.check_output(cmd, timeout=12)
        self.assertEqual(json.loads(pipe)["run_ref"], "测-7")
        with tempfile.TemporaryFile() as f:
            subprocess.run(cmd, stdout=f, check=True, timeout=12)
            f.seek(0)
            self.assertEqual(json.load(f)["run_ref"], "测-7")

    def test_active_lock_allows_readback_and_rejects_a_second_writer(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "private"
            runtime.ensure_private_directory(root)
            path = root / "session.json"
            runtime._write_private_json(path, {"value": 2})
            with runtime._open_private(path, "r+") as owner, runtime._open_private(path, "r+") as other:
                runtime.lock_fd(owner.fileno())
                self.assertEqual(other.read(), '{"value": 2}')
                with self.assertRaises(BlockingIOError):
                    runtime.lock_fd(other.fileno())
                runtime.lock_fd(owner.fileno(), unlock=True)
                runtime.lock_fd(other.fileno())
            subprocess.run(["icacls", str(path), "/grant", "*S-1-1-0:(R)"],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(ValueError, "unexpected principal"):
                runtime._open_private(path)

    def test_sandbox_runtime_with_a_mapped_file_can_be_verified_and_retried(self):
        path = runtime.make_temp_runtime("opencode-worker-runtime-")
        self.addCleanup(shutil.rmtree, path, True)
        marker = path / "owner.json"
        runtime._write_private_json(marker, {"version": 1})
        record = runtime._runtime_record(path, marker, backend="opencode")
        # The sandbox grants access to its working directory, while control records
        # are still held outside it. Both identities must still match the journal.
        subprocess.run(["icacls", str(path), "/grant", "*S-1-1-0:(OI)(CI)(R)"],
                       check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, "unexpected principal"):
            windows_runtime.owned_path(path)
        mapped = path / "temporary.dll"
        with mapped.open("wb"):
            runtime_path = runtime._validate_runtime(record, backend="opencode")
            with self.assertRaises(PermissionError):
                runtime._remove_runtime(runtime_path, record)
            self.assertTrue(marker.exists())
        runtime_path = runtime._validate_runtime(record, backend="opencode")
        runtime._remove_runtime(runtime_path, record)
        self.assertFalse(path.exists())

    def test_worker_exit_terminates_its_job_and_preserves_a_sibling_job(self):
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "child.json"
            child = ("import os,sys,time,pathlib,json,subprocess;"
                     "g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
                     "p=pathlib.Path(sys.argv[1]);"
                     "p.with_suffix('.tmp').write_text(json.dumps([os.getpid(),g.pid]));"
                     "p.with_suffix('.tmp').replace(p);time.sleep(60)")
            ready = marker.with_name("launcher-ready")
            release = marker.with_name("release")
            owner = ("import sys,os,time,pathlib,subprocess;sys.path.insert(0,sys.argv[1]);import windows_runtime as w;"
                     "p=w.popen_job([sys.executable,'-c',sys.argv[2],sys.argv[3]], stdin=subprocess.DEVNULL);"
                     "pathlib.Path(sys.argv[4]).write_text(str(p.pid));"
                     "\nwhile not pathlib.Path(sys.argv[5]).exists():"
                     "\n if p.poll() is not None: raise RuntimeError(f'child exited: {p.returncode}')"
                     "\n time.sleep(0.02)"
                     "\nos._exit(0)")
            argv = [sys.executable, "-B", "-c", owner, str(Path(windows_runtime.__file__).parent),
                    child, str(marker), str(ready), str(release)]
            with tempfile.TemporaryFile(mode="w+b") as log, subprocess.Popen(argv,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log) as parent:
                sibling = windows_runtime.popen_job([sys.executable, "-c", "import time;time.sleep(60)"])
                try:
                    limit = time.monotonic() + 10
                    while not marker.exists() and parent.poll() is None and time.monotonic() < limit:
                        time.sleep(0.05)
                    if not marker.exists():
                        log.seek(0)
                        self.fail(f"launcher_ready={ready.exists()} owner_exit={parent.poll()}: {log.read()!r}")
                    root, descendant = json.loads(marker.read_text())
                    started, alive = windows_runtime.process_status(root)
                    self.assertTrue(alive and started)
                    descendant_birth, alive = windows_runtime.process_status(descendant)
                    self.assertTrue(alive and descendant_birth)
                    release.touch()
                    parent.wait(5)
                    limit = time.monotonic() + 5
                    while not windows_runtime.tree_gone(root, started) and time.monotonic() < limit:
                        time.sleep(0.05)
                    self.assertTrue(windows_runtime.tree_gone(root, started))
                    current, alive = windows_runtime.process_status(descendant)
                    self.assertFalse(alive and current == descendant_birth)
                    self.assertIsNone(sibling.poll())
                    self.assertTrue(runtime.stop_group(sibling))
                finally:
                    if sibling.poll() is None:
                        runtime.stop_group(sibling)
                    if parent.poll() is None:
                        parent.kill()


if __name__ == "__main__":
    unittest.main()
