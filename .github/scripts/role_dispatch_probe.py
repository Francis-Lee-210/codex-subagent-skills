"""Use scripted loopback Responses to exercise one real Codex native dispatch."""

import argparse
import json
import re
from pathlib import Path
from queue import Queue
import tomllib
from uuid import uuid4

import cloud_host


ASSIGNMENT = "Run the synthetic child role selection check."
RETURN_MARKER = "SYNTHETIC_CHILD_ROLE_COMPLETE"
PARENT_MODEL = "gpt-5.4"
SPAWN_CALL = "call_synthetic_spawn"
WAIT_CALL = "call_synthetic_wait"


def function_call(request, tool_names, call_id, values):
    for container in request["tools"]:
        for tool in container.get("tools", [container]):
            if tool.get("name") not in tool_names:
                continue
            params = tool["parameters"]
            unknown = set(params.get("required", ())) - values.keys()
            if unknown:
                raise RuntimeError(f"Unsupported required arguments on {tool['name']}: {sorted(unknown)}")
            arguments = {key: value for key, value in values.items() if key in params["properties"]}
            result = {"id": "fc_" + uuid4().hex, "type": "function_call", "status": "completed",
                      "name": tool["name"], "call_id": call_id, "arguments": json.dumps(arguments)}
            if container is not tool:
                result["namespace"] = container["name"]
            return result
    raise RuntimeError(f"No {tool_names} under {[(s.get('type'), s.get('name')) for s in request['tools']]}")


def finish(text):
    return {"id": "msg_" + uuid4().hex, "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}


class DispatchResponse(cloud_host.LocalResponse):
    def respond(self, model, item):
        response = {"id": "resp_" + uuid4().hex, "object": "response", "created_at": 0, "model": model,
                    "status": "completed", "output": [item],
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events = [("response.created", {"response": {**response, "status": "in_progress", "output": []}}),
                  ("response.output_item.added", {"item": {**item, "status": "in_progress"}, "output_index": 0}),
                  ("response.output_item.done", {"item": item, "output_index": 0}),
                  ("response.completed", {"response": response})]
        for event, payload in events:
            self.wfile.write(f"event: {event}\ndata: {json.dumps({'type': event, **payload})}\n\n".encode("utf-8"))

    def complete_child(self, request, model):
        self.respond(model, finish(RETURN_MARKER))

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = request["model"]
        if model == PARENT_MODEL and not self.server.parent:
            self.server.parent = request
            item = function_call(
                request, {"spawn_agent", "spawn"}, SPAWN_CALL,
                {"task_name": self.probe_role.replace("-", "_"),
                 "message": ASSIGNMENT, "agent_type": self.probe_role, "fork_turns": "none"},
            )
            self.respond(model, item)
            return
        if model != PARENT_MODEL:
            if ASSIGNMENT not in json.dumps(request.get("input", [])):
                raise RuntimeError("Unexpected prompt on the child request")
            if self.require_real_scopes:
                context = json.dumps(request["input"])
                owner = re.search(r"RELAY_LIFECYCLE_OWNER_SCOPE=([a-f0-9-]{36})", context)
                relay = re.search(r"RELAY_LIFECYCLE_RELAY_SCOPE=([a-f0-9-]{36})", context)
                if not owner or not relay:
                    raise RuntimeError("The actual host did not bind this subagent to two lifecycle scopes")
                print("Real SubagentStart delivered parent and child lifecycle scope IDs.", flush=True)
            self.server.child = request
            self.complete_child(request, model)
            return
        inputs = request.get("input", [])
        if RETURN_MARKER in json.dumps(inputs):
            self.respond(model, finish("Parent saw the synthetic role result."))
            self.server.requests.put(self.server.parent)
            self.server.requests.put(self.server.child)
            return
        spawn_result = next((entry for entry in inputs if entry.get("call_id") == SPAWN_CALL and
                             entry.get("type") == "function_call_output"), None)
        if spawn_result is None:
            raise RuntimeError("The parent request did not include the spawn tool result")
        result = json.loads(spawn_result["output"])
        print("Codex spawn output:", result, flush=True)
        targets = result.get("agent_id") or result.get("task_name") or result.get("agent_name")
        if targets is None:
            raise RuntimeError(f"Cannot route wait_agent using {result}")
        self.respond(model, function_call(request, {"wait_agent", "wait"}, WAIT_CALL + uuid4().hex,
                                          {"targets": [targets], "ids": [targets], "timeout_ms": getattr(self, "wait_ms", 5000)}))


class DispatchServer(cloud_host.ThreadingHTTPServer):
    child = None
    parent = None

    def __exit__(self, *args):
        super().__exit__(*args)
        if args[0] is not None:
            return
        actual = (self.child["model"], self.child["reasoning"]["effort"])
        assert actual == self.RequestHandlerClass.expected, (actual, self.RequestHandlerClass.expected)
        print(f"Parent received the synthetic {self.RequestHandlerClass.probe_role} result. "
              f"Child request used {actual[0]} / {actual[1]}.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("codex_home", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("--role", default="luna-worker")
    args = parser.parse_args()
    DispatchResponse.probe_role = args.role
    DispatchResponse.require_real_scopes = args.role == "opencode-relay"
    definitions = (args.project / ".codex" / "agents", args.codex_home / "agents")
    role_path = next((p / f"{args.role}.toml" for p in definitions if (p / f"{args.role}.toml").is_file()), None)
    if role_path is None:
        parser.error(f"could not find the rendered {args.role} role")
    role = tomllib.loads(role_path.read_text(encoding="utf-8"))
    DispatchResponse.expected = (role["model"], role["model_reasoning_effort"])
    cloud_host.LocalResponse = DispatchResponse
    cloud_host.ThreadingHTTPServer = DispatchServer
    cloud_host.verify(args.binary, args.codex_home, args.project, "native")
