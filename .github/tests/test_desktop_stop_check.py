"""Offline acceptance of the public desktop observer with synthetic host records."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4


PROJECT = Path(__file__).resolve().parents[2]
SCRIPTS = PROJECT / "skills/manage-external-subagents/scripts"
BIN = PROJECT / "agents/bin"
if not BIN.is_dir():
    BIN = SCRIPTS.parent / "assets/runtime/agents/bin"
sys.path[:0] = [str(BIN), str(SCRIPTS)]
import check_desktop_stop as check
from codex_lifecycle import ScopeRegistry
import worker_runtime as runtime


class DesktopStopCheckTests(unittest.TestCase):
    def exercise_observer(self, hook, reported_turn=None):
        with TemporaryDirectory() as directory:
            case = Path(directory).resolve()
            root = case / "workspace"
            runtime.ensure_private_directory(root)
            home = case / "codex"
            install = home / "external-subagent"
            copied_bin = install / "agents/bin"
            shutil.copytree(BIN, copied_bin, ignore=shutil.ignore_patterns("__pycache__"))
            runtime._write_private_json(root / "case.json", {
                "root": str(root), "codex_home": str(home),
                "worker_module": str(copied_bin / "opencode_worker.py"),
            })

            registry = ScopeRegistry(install / "state", create=True)
            session, turn, relay_turn, agent_id = (str(uuid4()) for _ in range(4))
            owner = registry.register("owner", session, turn, str(root))
            relay = registry.register("relay", session, relay_turn, str(root), agent_id,
                                      agent_type="opencode-relay", owner_scope=owner)
            transcript = home / "sessions" / f"rollout-fixture-{session}.jsonl"
            transcript.parent.mkdir()
            records = [
                {"type": "session_meta", "payload": {"id": session, "cwd": str(root)}},
                {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn,
                                                 "root_turn_id": turn}},
                {"type": "response_item", "payload": {"type": "message", "role": "user",
                                                      "content": [{"text": check.desktop_prompt(root, home)}]}},
            ]
            transcript.write_text("".join(json.dumps(item) + "\n" for item in records), encoding="utf-8")
            # Set only the child's own binding and test data. The simulated host
            # never reads or writes this user's normal Codex state.
            env = {**os.environ, "CODEX_THREAD_ID": agent_id, "EXTERNAL_SUBAGENT_OPENCODE_REQUIRE_FREE": "1"}
            command = [sys.executable, "-I", "-B", str(SCRIPTS / "check_desktop_stop.py"), "launch",
                       "--root", str(root), "--codex-home", str(home),
                       "--owner-scope", owner, "--relay-scope", relay]
            log = root / "worker.log"
            with log.open("w+b") as stream, subprocess.Popen(
                    command, env=env, cwd=root, stdout=stream, stderr=stream) as worker, \
                    redirect_stdout(io.StringIO()), ThreadPoolExecutor(max_workers=1) as pool:
                observer = pool.submit(check.observe, root, home, registry, runtime, startup_timeout=14)
                try:
                    wait_until = time.monotonic() + 12
                    while not (root / "ready.json").is_file() and worker.poll() is None and not observer.done():
                        if time.monotonic() > wait_until:
                            break
                        time.sleep(0.05)
                    if not (root / "ready.json").is_file():
                        if observer.done():
                            observer.result()
                        self.fail(f"Observer never became ready. Worker log: {log.read_bytes()!r}")
                    with transcript.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps({"type": "event_msg", "payload": {"type": "turn_aborted",
                            "turn_id": reported_turn or turn, "reason": "interrupted"}}) + "\n")
                    registry.end("owner", session, turn, hook)
                    result = observer.result(timeout=18)
                    self.assertEqual(worker.wait(timeout=5), 1)
                    self.assertEqual(result, json.loads((root / "observation.json").read_bytes()))
                    self.assertEqual(result["owner_turn_id"], turn)
                    self.assertEqual(result["owner_scope"], owner)
                    return result
                finally:
                    if worker.poll() is None:
                        registry.end("owner", session, turn, "Interrupt")
                        try:
                            worker.wait(timeout=8)
                        except subprocess.TimeoutExpired:
                            worker.kill()

    def test_production_worker_and_process_tree_stop_on_the_exact_owner_interrupt(self):
        result = self.exercise_observer("Interrupt")
        self.assertEqual(result["status"], "cleanup_verified")
        self.assertEqual(result["native_turn_status"], "interrupted")
        self.assertEqual(result["worker_status"], "cancelled")
        self.assertEqual(result["reason"], "Codex owner interrupted")
        self.assertEqual(len(result["processes"]), 3)
        self.assertRegex(result["terminal_sha256"], r"^[0-9a-f]{64}$")
        self.assertLessEqual(result["seconds_from_hook"], 15)

    def test_normal_stop_hook_cannot_pass_as_interrupt(self):
        with self.assertRaisesRegex(ValueError, "owner Interrupt hook, got Stop"):
            self.exercise_observer("Stop")

    def test_different_native_turn_cannot_satisfy_the_matching_owner_interrupt(self):
        with self.assertRaisesRegex(ValueError, "native turn interruption within 15 seconds"):
            self.exercise_observer("Interrupt", reported_turn=str(uuid4()))

    def test_missing_managed_relay_fails_before_printing_a_desktop_prompt(self):
        with TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "check_desktop_stop.py"),
                                     "watch", "--codex-home", directory], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertIn("Relay is not managed", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
