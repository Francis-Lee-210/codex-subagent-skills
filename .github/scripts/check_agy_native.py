#!/usr/bin/env python3
"""Verify the official AGY CLI against a temporary loopback Gemini service."""
import argparse
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlparse
from uuid import uuid4

BIN = Path(__file__).resolve().parents[1] / "bin"
MODEL = "gemini-4-hydrogen"

FIRST = "AGY first synthetic turn"
SECOND = "AGY resume synthetic turn"
CANCEL = "AGY cancel while waiting"
KEY = "synthetic-agy-loopback-test-key"


class GeminiFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, value, *, stream=False):
        response = json.dumps(value).encode()
        if stream:
            response = b"data: " + response + b"\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def do_GET(self):
        self.reply({"models": [{"name": "models/" + MODEL, "displayName": "Gemini 4 Hydrogen",
                                "supportedGenerationMethods": ["generateContent", "streamGenerateContent"]}]})

    def do_POST(self):
        if urlparse(self.path).path != "/v1beta/models/" + MODEL + ":streamGenerateContent":
            self.send_error(404, "Unexpected synthetic API route")
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = [part["text"] for content in body.get("contents", ()) for part in content.get("parts", ())
                    if isinstance(part.get("text"), str)]
        assert self.headers.get("x-goog-api-key") == KEY, "expected the synthetic key"
        self.server.requests.append(messages)
        if any(CANCEL in message for message in messages):
            self.server.waiting.set()
            self.server.finished.wait(42)
            return
        answer = "AGY_NATIVE_RESUMED" if any(SECOND in message for message in messages) else "AGY_NATIVE_FIRST"
        self.reply({"candidates": [{"index": 0, "content": {"role": "model", "parts": [{"text": answer}]},
                                    "finishReason": "STOP"}], "modelVersion": MODEL,
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2, "totalTokenCount": 9}},
                   stream=True)


def verify(root, server, args):
    sys.path.insert(0, str(args.bin_dir))
    import agy_worker as worker
    from codex_lifecycle import LifecycleBinding, ScopeRegistry, handle_hook
    import worker_runtime as runtime

    cwd, state = root / "workspace", root / "relay-state"
    cwd.mkdir()
    runtime.ensure_private_directory(state)
    test_home = root / "codex-home"
    test_home.mkdir()
    env = {**os.environ, "CODEX_HOME": str(test_home), "GEMINI_API_KEY": KEY,
           "EXTERNAL_SUBAGENT_AGY_BIN": str(args.agy), "EXTERNAL_SUBAGENT_CODEX_BIN": str(args.codex)}
    # Keep host session storage and cleanup entirely within this fixture.
    if os.name == "nt":
        os.environ["LOCALAPPDATA"] = env["LOCALAPPDATA"] = str(root / "user-data")
        os.environ["EXTERNAL_SUBAGENT_WINDOWS_SANDBOX"] = args.windows_sandbox
    registry = ScopeRegistry(state, create=True)

    def factory(*positional, **keyword):
        conn = worker.AgyConnection(*positional, environ=env, **keyword)
        endpoint = f"http://127.0.0.1:{server.server_port}"
        conn.env.update(GOOGLE_GEMINI_BASE_URL=endpoint,
                        HTTPS_PROXY="http://127.0.0.1:1", HTTP_PROXY="http://127.0.0.1:1",
                        NO_PROXY="127.0.0.1")
        conn.public_metadata["endpoint"] = endpoint
        return conn

    def run(task, *, resume=None, interrupt=False):
        owner_session, owner_turn, relay_turn, agent = (str(uuid4()) for _ in range(4))
        owner = registry.register("owner", owner_session, owner_turn, str(cwd))
        relay = registry.register("relay", owner_session, relay_turn, str(cwd),
                                  agent_id=agent, agent_type="agy-relay", owner_scope=owner)
        binding = LifecycleBinding(state, owner, relay, agent_id=agent, backend="agy")
        stopped = threading.Event()

        def request_stop():
            if server.waiting.wait(32):
                handle_hook({"hook_event_name": "Interrupt", "session_id": owner_session,
                             "turn_id": owner_turn, "cwd": str(cwd)}, state)
                stopped.set()

        if interrupt:
            stop_thread = threading.Thread(target=request_stop, daemon=True)
            stop_thread.start()
        output = io.StringIO()
        with redirect_stdout(output):
            code = worker.run_worker("agy-native-test", cwd, task, state_dir=state, lifecycle=binding,
                                     timeout=35, resume=resume, connection_factory=factory,
                                     sandbox_launcher=str(args.codex), model_config=root / "models.toml")
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        started = next((event for event in events if event["type"] == "worker.started"), None)
        assert started is not None, events[-2:]
        session, run_id, _ = runtime.resolve_run_reference(state, started["run_ref"], backend="agy")
        with runtime._open_private(state / "events" / session / run_id / "manifest.json") as handle:
            manifest = json.load(handle)
        final = events[-1]
        command = [sys.executable, "-X", "utf8", "-B", str(args.bin_dir / "agy_worker.py"),
                   "--state-dir", str(state), "--run-ref", started["run_ref"]]

        def readback(*arguments):
            result = subprocess.run([*command, *arguments], check=True, capture_output=True,
                                    encoding="utf-8", timeout=10)
            return json.loads(result.stdout)

        packet = readback("--events", "--event-id", str(final["seq"]), "--complete")
        assert packet["verified"] and packet["event"] == final, packet
        if interrupt:
            assert stopped.is_set(), final
            assert code == 1 and final["reason"] == "Codex owner interrupted", final
            assert manifest["status"] == "cancelled", manifest
        else:
            assert code == 0 and final["type"] == "worker.final", final
            marker = "AGY_NATIVE_RESUMED" if resume else "AGY_NATIVE_FIRST"
            assert final["text"] in (marker, marker + "\n"), final
            receipt = readback("--acknowledge", "--through", str(final["seq"]), "--sha256", final["event_sha256"])
            assert receipt["delivered_through"] == final["seq"], receipt
            assert manifest["status"] == "completed", manifest
        assert manifest["cleanup_confirmed"] and final["cleanup_confirmed"], manifest
        assert runtime._owned_tree_confirmed_dead(manifest), manifest
        assert not Path(manifest["owned_runtime"]["path"]).exists(), manifest
        assert not (runtime.socket_directory(state) / (session + ".sock")).exists()
        assert not (state / "control_tokens" / (session + ".token")).exists()
        assert not (state / "control_tokens" / (session + ".owner.json")).exists()
        return session, manifest["native_session_id"]

    (root / "models.toml").write_text(f'[agy]\nmodel = "{MODEL}"\n', encoding="utf-8")
    session, conversation = run(FIRST)
    resumed_session, resumed_conversation = run(SECOND, resume=session)
    assert (resumed_session, resumed_conversation) == (session, conversation)
    assert any(any(FIRST in part for part in request) and any(SECOND in part for part in request)
               for request in server.requests), "resumed request has no original context"
    run(CANCEL, interrupt=True)
    print(json.dumps({"model": MODEL, "success": True, "resume": True, "ack": True, "interrupt": True,
                      "cleanup": True, "api": "synthetic loopback", "sandbox": args.windows_sandbox if os.name == "nt" else "macOS"}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agy", required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--codex", required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--bin-dir", type=Path, default=BIN, help="test the worker in this agents/bin directory")
    parser.add_argument("--windows-sandbox", choices=("host", "elevated"), default="elevated")
    args = parser.parse_args()
    args.bin_dir = args.bin_dir.expanduser().resolve()
    if not (args.bin_dir / "agy_worker.py").is_file():
        parser.error("--bin-dir must contain agy_worker.py")
    with tempfile.TemporaryDirectory(prefix="agy-native-test-") as tmp, ThreadingHTTPServer(
            ("127.0.0.1", 0), GeminiFixture) as server:
        server.requests = []
        server.waiting, server.finished = threading.Event(), threading.Event()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            verify(Path(tmp).resolve(), server, args)
        finally:
            server.finished.set()
            server.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    main()
