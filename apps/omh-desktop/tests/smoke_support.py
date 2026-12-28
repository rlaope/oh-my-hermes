"""Disposable Hermes environment for the opt-in macOS integration test only."""

from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[3]
MODELS = ("desktop-test-a", "desktop-test-b")
PROVIDER = "desktop-test"
# Restrict Hermes, the adapter and their descendants to loopback and Unix sockets.
# No fallback to an unrestricted gateway if this policy is unavailable.
POLICY = """(version 1)
(allow default)
(deny network*)
(allow network* (remote ip "localhost:*") (local ip "localhost:*")
                (local unix-socket) (remote unix-socket))"""


def sample_graph():
    prompt = "TASK: Read the fixture\nDELIVERABLE: report\nSCOPE: read only\nVERIFY: inspect file\nSTOP WHEN: read"
    return {
        "action": "define",
        "run": "desktop-check",
        "name": "Desktop check",
        "goal": "Inspect the fixture",
        "nodes": [
            {"id": "inspect", "label": "Inspect", "category": "quick", "prompt": prompt, "read_only": True},
            {
                "id": "verify",
                "label": "Verify",
                "category": "quick",
                "prompt": prompt,
                "role": "verify",
                "depends_on": ["inspect"],
                "read_only": True,
            },
        ],
    }


class Model(BaseHTTPRequestHandler):
    """A test double for inference only. Hermes itself executes its real tools."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        if not self.path.rstrip("/").endswith("/models"):
            self.send_error(404)
            return
        self.reply({"object": "list", "data": [{"id": name, "object": "model"} for name in MODELS]})

    def reply(self, payload):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_error(404)
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = req["messages"]
        last_user = next((str(m["content"]) for m in reversed(messages) if m["role"] == "user"), "")
        tools = req.get("tools") or []
        self.server.calls.append(req["model"])
        if "desktop-document-body-2890" in last_user:
            self.server.document_seen = True
        # A user-role context reminder can follow the current image turn.
        for row in messages:
            if row["role"] == "user" and isinstance(row["content"], list):
                self.server.image_counts.append(sum(
                    1 for part in row["content"] if isinstance(part, dict) and part.get("type") == "image_url"
                    and isinstance(part.get("image_url"), dict)
                    and str(part["image_url"].get("url", "")).startswith("data:image/")
                ))
        message = {"role": "assistant", "content": "Desktop test acknowledged."}
        finish = "stop"
        has_tool = messages[-1]["role"] == "tool"
        if has_tool and "desktop-smoke-scope" in last_user:
            self.server.scopes.append(str(messages[-1]["content"]))
        if has_tool and "desktop-smoke-interview" in last_user:
            self.server.interviews.append(str(messages[-1]["content"]))
        if (
            tools
            and not has_tool
            and any(marker in last_user for marker in (
                "desktop-smoke-todo", "desktop-smoke-graph", "desktop-smoke-scope", "desktop-smoke-interview"))
        ):
            if "desktop-smoke-interview" in last_user:
                name = "clarify"
                args = {"questions": [
                    {"question": "Choose sections", "choices": ["Notes", "Files"], "multi_select": True},
                    {"question": "What title should we use?"},
                ]}
            elif "desktop-smoke-scope" in last_user:
                name, args = "read_file", {"path": "scope.txt"}
            elif "desktop-smoke-graph" in last_user:
                name, args = "omh_dag", sample_graph()
            else:
                name = "todo_list"
                args = {"todos": [{"id": "check", "content": "Read the fixture", "status": "in_progress"}]}
            finish = "tool_calls"
            call = {
                "id": "call_" + name,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            message = {"role": "assistant", "tool_calls": [call]}
        elif tools and ("desktop-smoke-loop" in last_user or self.server.continue_loop):
            if self.server.continue_loop:
                message["content"] = "Explained.\nPersistent: complete"
            else:
                message["content"] = "Progress\nPersistent: continue"
            self.server.continue_loop = not self.server.continue_loop
        body = {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": req["model"],
        }
        if not req.get("stream"):
            self.reply(
                {
                    **body,
                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
                }
            )
            return
        if finish == "tool_calls":
            message["tool_calls"][0]["index"] = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, reason in ((message, None), ({}, finish)):
            entry = {
                **body,
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
            }
            self.wfile.write(("data: " + json.dumps(entry) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


@contextmanager
def isolated(source: Path):
    """Own the gateway process group. Never attach to a user's HOME or reuse credentials."""
    python = source / "venv/bin/python"
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        raise RuntimeError("The live smoke requires macOS sandbox-exec for loopback isolation.")
    if not python.is_file() or (source / ".env").exists():
        raise RuntimeError("Use a Hermes source checkout with venv/bin/python and no project .env.")
    with (
        tempfile.TemporaryDirectory(prefix="omh-dt-", dir="/private/tmp") as tmp,
        ThreadingHTTPServer(("127.0.0.1", 0), Model) as server,
    ):
        home = Path(tmp)
        hh, oh, cwd = home / ".hermes", home / ".omh", home / "project"
        for path in (hh, oh, cwd):
            path.mkdir()
        server.calls = []
        server.scopes = []
        server.interviews = []
        server.document_seen = False
        server.image_counts = []
        server.continue_loop = False
        config = {
            "model": {"provider": PROVIDER, "default": MODELS[0]},
            "providers": {
                PROVIDER: {
                    "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                    "api_mode": "chat_completions",
                    "key_env": "DESKTOP_TEST_KEY",
                    # Exercise native multimodal turns. With no vision declaration
                    # Hermes can send a separate auxiliary request for each image.
                    "models": {model: {"context_length": 65536, "supports_vision": True} for model in MODELS},
                }
            },
            "plugins": {"enabled": ["omh"], "entries": {"omh": {"settings": {"omh_home": str(oh)}}}},
        }
        (hh / "config.yaml").write_text(json.dumps(config))
        (hh / ".env").write_text("DESKTOP_TEST_KEY=loopback-only\n")
        shutil.copytree(
            ROOT / "src/plugin_bundle/omh", hh / "plugins/omh", ignore=shutil.ignore_patterns("__pycache__")
        )
        shutil.copytree(ROOT / "skills/dag-ulw", hh / "skills/dag-ulw")
        env = {
            "HOME": str(home),
            "TMPDIR": tmp,
            "PATH": f"{python.parent}:/usr/bin:/bin:/usr/sbin:/sbin",
            "HERMES_PYTHON": str(python),
            "HERMES_PYTHON_SRC_ROOT": str(source),
            "HERMES_HOME": str(hh),
            "OMH_HOME": str(oh),
            "HERMES_CWD": str(cwd),
            "HERMES_TUI_CWD": str(cwd),
            "HERMES_DISABLE_LAZY_INSTALLS": "1",
            "HERMES_MANAGED_DIR": str(home / "managed"),
            "DESKTOP_TEST_KEY": "loopback-only",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": "en_US.UTF-8",
        }
        Thread(target=server.serve_forever, daemon=True).start()
        with (home / "gateway.log").open("w") as log:
            proc = subprocess.Popen(
                ["/usr/bin/sandbox-exec", "-p", POLICY, str(python), "-m", "gateway.run"],
                env=env,
                cwd=cwd,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError(
                            "Disposable gateway stopped during startup. " + (home / "gateway.log").read_text()[-800:]
                        )
                    if (hh / "gateway_state.json").is_file() and (hh / "gateway.pid").is_file():
                        state = json.loads((hh / "gateway_state.json").read_text())
                        if state.get("gateway_state") == "running" and state.get("pid") == proc.pid:
                            break
                    time.sleep(0.25)
                else:
                    raise TimeoutError("Disposable gateway did not start.")
                yield env, server
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                server.shutdown()
