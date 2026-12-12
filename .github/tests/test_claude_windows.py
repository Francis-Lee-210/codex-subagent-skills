"""Claude-specific Windows boundaries, exercised without a model or host credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import claude_connection as connection
import claude_worker as worker


class ClaudeWindowsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"EXTERNAL_SUBAGENT_CLAUDE_CONNECTION": "direct",
                    "ANTHROPIC_BASE_URL": "https://fixture.invalid",
                    "ANTHROPIC_API_KEY": "private-fixture-key"}
        self.registry = MagicMock()
        self.registry.OpenKey.side_effect = FileNotFoundError
        self.enterContext(patch.dict(sys.modules, {"winreg": self.registry}))
        self.enterContext(patch.object(connection, "WINDOWS", True))
        self.enterContext(patch.object(connection, "SYSTEM_MANAGED_DIR", self.root / "managed"))

    def resolve(self):
        return connection.resolve_connection(self.root, environ=self.env, claude_dir=self.home)

    def test_windows_connection_uses_child_environment_for_auth_and_preserves_effort(self):
        (self.home / "settings.json").write_text('{"effortLevel":"high"}', encoding="utf-8")
        snapshot = self.resolve()
        env = snapshot.child_environment({"Anthropic_API_key": "stale", "https_proxy": "stale"})
        self.assertEqual(env["ANTHROPIC_API_KEY"], self.env["ANTHROPIC_API_KEY"])
        self.assertEqual(env["CLAUDE_CODE_EFFORT_LEVEL"], "high")
        self.assertNotIn("Anthropic_API_key", env)
        self.assertEqual(env["HTTPS_PROXY"], "")
        self.assertNotIn("https_proxy", env)
        self.assertNotIn(self.env["ANTHROPIC_API_KEY"], snapshot._settings_json)
        self.assertNotIn(self.env["ANTHROPIC_API_KEY"], json.dumps(snapshot.public_metadata))
        with patch.dict(self.env, {"CLAUDE_CODE_SUBAGENT_MODEL": self.env["ANTHROPIC_API_KEY"]}):
            with self.assertRaisesRegex(connection.ConnectionError, "credential outside"):
                self.resolve()
        if os.name == "nt":
            import windows_runtime
            private = self.root / "runtime"
            windows_runtime.directory(private, create=True)
            marker = snapshot.write_settings(private)
            windows_runtime.owned_path(marker)
            self.assertEqual(marker.read_text(encoding="utf-8"), snapshot._settings_json)
            with self.assertRaises(connection.ConnectionError):
                snapshot.write_settings(private)

    def test_ambiguous_and_conflicting_project_environment_names_block_preflight(self):
        settings = self.root / ".claude" / "settings.json"
        settings.parent.mkdir()
        for data in ({"aNtHrOpIc_BaSe_Url": "https://other.invalid"},
                     {"Anthropic_Api_Key": "wrong"},
                     {"Https_Proxy": "https://other.invalid"},
                     {"ANTHROPIC_MODEL": "a", "anthropic_model": "b"}):
            with self.subTest(names=list(data)):
                settings.write_text(json.dumps({"env": data}), encoding="utf-8")
                with self.assertRaises(connection.ConnectionError):
                    self.resolve()

    def test_registry_checks_both_machine_and_user_and_blocks_unreadable_policy(self):
        self.resolve()
        self.assertEqual([call.args[0] for call in self.registry.OpenKey.call_args_list],
                         [self.registry.HKEY_LOCAL_MACHINE, self.registry.HKEY_CURRENT_USER])
        self.registry.OpenKey.side_effect = [FileNotFoundError, MagicMock()]
        self.registry.QueryValueEx.return_value = ('{"env":{"ANTHROPIC_API_KEY":"hidden"}}', 1)
        with self.assertRaisesRegex(connection.ConnectionError, "managed registry") as failure:
            self.resolve()
        self.assertNotIn("hidden", str(failure.exception))
        self.registry.OpenKey.side_effect = PermissionError
        with self.assertRaisesRegex(connection.ConnectionError, "cannot be inspected"):
            self.resolve()

    def test_windows_profile_exposes_only_session_data_and_checks_live_token(self):
        cwd, state, runtime, data = (self.root / name for name in ("work", "state", "runtime", "data"))
        token = state / "control_tokens" / "session.token"
        snapshot = self.resolve()
        with patch.object(worker, "os") as system, patch.object(
                worker.worker_runtime, "windows_sandbox_command") as wrap:
            system.name = "nt"
            command = worker.claude_command("claude-check", "workspace-write", "session", True,
                                             "claude.exe", connection=snapshot, settings_path=runtime / "settings.json")
            settings = json.loads(command[command.index("--settings") + 1])
            self.assertEqual(settings["env"]["ANTHROPIC_BASE_URL"], self.env["ANTHROPIC_BASE_URL"])
            self.assertNotIn(self.env["ANTHROPIC_API_KEY"], " ".join(command))
            self.assertEqual(command[command.index("--setting-sources") + 1], "project,local")
            self.assertEqual(command[-2:], ["--resume", "session"])
            for mode in ("read-only", "workspace-write"):
                worker.sandbox_command(command, cwd, state, runtime, mode, data_dir=data, token_path=token)
                argv, project, profile, name, launcher, private = wrap.call_args.args
                self.assertEqual((argv, project, name, launcher, private),
                                 (command, cwd, "claude_worker", "codex", token))
                self.assertEqual(profile[str(cwd)], "read" if mode == "read-only" else "write")
                self.assertEqual(profile[str(data)], "write")
                self.assertEqual(profile[str(runtime)], "write")
                self.assertEqual(profile[str(token.parent)], "deny")
                self.assertEqual(profile[str(state / "events")], "deny")
                self.assertEqual(profile[str(state / "codex-lifecycle")], "deny")
                if mode == "workspace-write":
                    self.assertEqual(profile[str(cwd / ".claude")], "read")

    def test_windows_pipe_retries_short_writes_and_blocks_further_input_after_timeout(self):
        controller = worker.Controller.__new__(worker.Controller)
        controller.phase = "running"
        controller.terminal_lock = threading.Lock()
        controller.stdin_lock = threading.Lock()
        controller.input_failure = None
        controller.proc = Mock()
        controller.proc.poll.return_value = None
        controller.proc.stdin.closed = False
        controller.proc.stdin.fileno.return_value = 99
        stream = bytearray()
        def write(_fd, data):
            stream.extend(data[:3])
            return min(3, len(data))
        with patch.object(worker, "os") as system:
            system.name = "nt"
            system.write.side_effect = write
            controller.send({"text": "多字节字符"})
            self.assertEqual(json.loads(stream), {"text": "多字节字符"})
            release = threading.Event()
            system.write.side_effect = lambda _fd, data: release.wait(2) and len(data)
            try:
                with self.assertRaises(TimeoutError):
                    controller._write_windows_pipe(99, b"pending", time.monotonic() + 0.1)
                with self.assertRaisesRegex(ValueError, "input stream failed"):
                    controller.send({"text": "do not interleave"})
            finally:
                release.set()

    def test_windows_launcher_preserves_unicode_frame_and_forwards_interrupt_to_own_group(self):
        lifecycle = Mock()
        proc = MagicMock(returncode=1)
        proc.communicate.side_effect = KeyboardInterrupt
        with patch.object(worker, "os") as system, patch.object(worker, "subprocess") as sp, \
                patch.object(worker, "signal") as sig, patch.object(sys, "argv", ["worker", "--launch"]):
            system.name = "nt"
            sp.TimeoutExpired = subprocess.TimeoutExpired
            sp.Popen.return_value.__enter__.return_value = proc
            self.assertEqual(worker.launch_worker("实际任务", lifecycle), 1)
            self.assertEqual(sp.Popen.call_args.kwargs["creationflags"], sp.CREATE_NEW_PROCESS_GROUP)
            command = sp.Popen.call_args.args[0]
            self.assertEqual(command[1:4], ["-X", "utf8", "-B"])
            self.assertEqual(command[-1], "--worker-child")
            self.assertNotIn("--launch", command)
            self.assertEqual(json.loads(proc.communicate.call_args.args[0])["task"], "实际任务")
            proc.send_signal.assert_called_once_with(sig.CTRL_BREAK_EVENT)
            proc.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
