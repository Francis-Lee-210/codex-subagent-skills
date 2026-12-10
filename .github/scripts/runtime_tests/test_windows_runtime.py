"""Native Windows job and private-state behavior. No external services."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills/manage-external-subagents/assets/runtime/agents/bin"))
import worker_runtime as runtime

if os.name == "nt":
    import windows_runtime


@unittest.skipUnless(os.name == "nt", "Win32 job objects and ACLs")
class WindowsRuntimeTests(unittest.TestCase):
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

    def test_worker_exit_terminates_its_job_and_preserves_a_sibling_job(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "child.json"
            child = ("import os,sys,time,pathlib,json;"
                     "pathlib.Path(sys.argv[1]).write_text(json.dumps(os.getpid()));time.sleep(60)")
            owner = ("import sys,os;sys.path.insert(0,sys.argv[1]);import windows_runtime as w;"
                     "p=w.popen_job([sys.executable,'-c',sys.argv[2],sys.argv[3]]);"
                     "sys.stdin.readline();os._exit(0)")
            with subprocess.Popen([sys.executable, "-B", "-c", owner, sys.path[0], child, str(marker)],
                                  stdin=subprocess.PIPE) as parent:
                sibling = windows_runtime.popen_job([sys.executable, "-c", "import time;time.sleep(60)"])
                try:
                    limit = time.monotonic() + 10
                    while not marker.exists() and time.monotonic() < limit:
                        time.sleep(0.05)
                    self.assertTrue(marker.exists())
                    pid = json.loads(marker.read_text())
                    started, alive = windows_runtime.process_status(pid)
                    self.assertTrue(alive and started)
                    parent.stdin.close()
                    parent.wait(5)
                    limit = time.monotonic() + 5
                    while not windows_runtime.tree_gone(pid, started) and time.monotonic() < limit:
                        time.sleep(0.05)
                    self.assertTrue(windows_runtime.tree_gone(pid, started))
                    self.assertIsNone(sibling.poll())
                    self.assertTrue(runtime.stop_group(sibling))
                finally:
                    if sibling.poll() is None:
                        runtime.stop_group(sibling)
                    if parent.poll() is None:
                        parent.kill()


if __name__ == "__main__":
    unittest.main()
