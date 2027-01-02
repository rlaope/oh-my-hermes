"""Opt-in integration test: real Hermes gateway and OMH, synthetic local model only.

Run from the checkout on macOS with the project's OMH interpreter:
.venv/bin/python apps/omh-desktop/tests/live_smoke.py --hermes-source ~/.hermes/hermes-agent
No model provider credentials, network access beyond loopback, or user sessions are used.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import sys
from threading import Thread
import time

from smoke_support import MODELS, POLICY, PROVIDER, ROOT, isolated

BRIDGE = Path(__file__).resolve().parents[1] / "adapter/bridge.py"
MIXED_CAPTION = "Check both attachments."


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


class Client:
    def __init__(self, process):
        self.process = process
        self.inbox = Queue()
        self.events = []
        self.seq = 0
        self.interview = False
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.inbox.put(json.loads(line))
        finally:
            self.inbox.put(None)

    def take(self, deadline):
        try:
            frame = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
        except Empty as error:
            raise TimeoutError(f"No reply. Last events: {[e['event'] for e in self.events[-10:]]}") from error
        require(frame is not None, "The bridge exited unexpectedly.")
        if frame.get("event"):
            self.events.append(frame)
            require(frame["event"] not in {"error", "disconnected"}, frame)
            if frame["event"] == "decision":
                require(self.interview and frame["params"]["kind"] == "clarify", frame)
        return frame

    def call(self, method, *, expected_error=None, **params):
        self.seq += 1
        line = json.dumps({"id": self.seq, "method": method, "params": params})
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        deadline = time.monotonic() + 130
        while True:
            frame = self.take(deadline)
            if "event" not in frame:
                if expected_error:
                    require(frame.get("id") == self.seq and frame.get("error", {}).get("code") == expected_error,
                            (method, frame))
                    return
                require(frame.get("id") == self.seq and "result" in frame, (method, frame))
                return frame["result"]

    def wait(self, name, sid, check=lambda p: True):
        deadline = time.monotonic() + 90
        while True:
            for i, frame in enumerate(self.events):
                p = frame["params"]
                if frame["event"] == name and p.get("session_id") == sid and check(p):
                    self.events.pop(i)
                    return p
            self.take(deadline)

    def turn(self, sid):
        done = self.wait("message.complete", sid)
        require(done.get("status") == "complete", done)
        require(self.wait("message.delta", sid).get("text"), "No streamed content.")
        return done


@contextmanager
def attached(env):
    with subprocess.Popen(
        ["/usr/bin/sandbox-exec", "-p", POLICY, sys.executable, "-I", "-B", "-u", str(BRIDGE)],
        cwd=env["HERMES_CWD"],
        env=env,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            client = Client(child)
            discovery = client.call("environment")
            profiles = discovery["profiles"]
            require(discovery["version"], "Missing installed OMH version.")
            if (Path(env["HERMES_PYTHON_SRC_ROOT"]) / "install-stamp.json").is_file():
                require(discovery["hermes_version"], "Missing stamped Hermes version.")
            require(len(profiles) == 1 and profiles[0]["home"] == env["HERMES_HOME"], profiles)
            info = client.call("connect", profile="default")
            require(not info["cwd"], "Connection inherited a project.")
            require(info["omh"], "OMH not detected.")
            yield client
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=12)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
            require(child.returncode == 0, f"Adapter exited with code {child.returncode}")


def interview(client, model, sid):
    client.interview = True
    client.call("prompt.submit", session_id=sid, text="desktop-smoke-interview")
    # Depending on the installed transport this is a batch or two sequential requests.
    answered = 0
    while answered < 2:
        card = client.wait("decision", sid)
        answers = {}
        for item in card["questions"]:
            if answered == 0:
                require(item["multi_select"] and len(item["choices"]) == 2, item)
                answers[item["qid"]] = [item["choices"][0], "추가 항목"]
            else:
                require(not item["choices"], item)
                answers[item["qid"]] = "인터뷰 결과"
            answered += 1
        client.call("decision", session_id=sid, request_id=card["request_id"], answer=answers)
    client.turn(sid)
    client.interview = False
    require(not client.call("approval.pending", session_id=sid)["requests"], "Stale interview")
    reply = json.loads(model.interviews[-1])
    require([r["user_response"] for r in reply["responses"]] == [["Notes", "추가 항목"], "인터뷰 결과"], reply)
    print("PASS  Live Hermes interview, mixed selections, custom text and Korean free response")


def read_images(client, sid, row, expected):
    images = row.get("images", [])
    require(len(images) == len(expected), f"Expected {len(expected)} images, got {len(images)}")
    require(len({image["ref"] for image in images}) == len(images), "Duplicate image reference.")
    for image, original in zip(images, expected, strict=True):
        require(image["name"].lower().endswith(".png") and image["ref"].startswith("media-"), image.keys())
        source = client.call("media.read", session_id=sid, ref=image["ref"])["src"]
        prefix = "data:image/png;base64,"
        require(source.startswith(prefix), "Missing PNG preview.")
        require(base64.b64decode(source[len(prefix):], validate=True) == original,
                "Preview bytes or gallery order changed.")


def image_history(client, sid, history, expected):
    require("data:image/" not in json.dumps(history), "Inline image leaked into transcript.")
    for caption, originals in expected.items():
        matches = [row for row in history if row["role"] == "user" and caption in row["content"]]
        require(len(matches) == 1, f"Expected a single image turn for {caption}.")
        row = matches[0]
        require(row["content"].strip() == caption, "Unexpected attachment metadata in caption.")
        if caption == MIXED_CAPTION:
            require(row.get("documents") == ["release notes.txt"], "Missing staged document name.")
        read_images(client, sid, row, originals)


def attachments(client, model, env, sid):
    # Use a real out-of-workspace file and a pasted PNG. The original paste is
    # released on admission, before an asynchronous gateway may run the turn.
    document = Path(env["HOME"]) / "release notes.txt"
    document.write_text("desktop-document-body-2890", encoding="utf-8")
    image = Path(env["HOME"]) / "omh-desktop-test" / "Pasted-1.png"
    image.parent.mkdir()
    icons = BRIDGE.parents[1] / "src-tauri/icons"
    expected = {MIXED_CAPTION: [(icons / "32x32.png").read_bytes()]}
    image.write_bytes(expected[MIXED_CAPTION][0])
    reply = client.call("prompt.submit", session_id=sid, text=MIXED_CAPTION,
                        attachments=[str(document), str(image)])
    image.unlink()
    read_images(client, sid, reply, expected[MIXED_CAPTION])
    client.turn(sid)
    require(model.document_seen, "Hermes did not expand the attached text for the model.")
    require(1 in model.image_counts, "Hermes did not deliver the pasted image.")
    print("PASS  Mixed document and clipboard image reached Hermes and the loopback model")

    # Distinct, local PNGs so a dropped, duplicated or reordered tile fails the readback.
    gallery = "Compare these six images."
    sources = [
        icons / "32x32.png", icons / "128x128.png", icons / "128x128@2x.png", icons / "icon.png",
        ROOT / "assets/omh-logo.png", ROOT / "assets/hermes-agent-icon.png",
    ]
    expected[gallery] = [p.read_bytes() for p in sources]
    paths = [image.with_name(f"Pasted-{i}.png") for i in range(2, 8)]
    for path, original in zip(paths, expected[gallery], strict=True):
        path.write_bytes(original)
    reply = client.call("prompt.submit", session_id=sid, text=gallery, attachments=list(map(str, paths)))
    for path in paths:
        path.unlink()
    read_images(client, sid, reply, expected[gallery])
    client.turn(sid)
    require(6 in model.image_counts, f"Expected six images at the model, saw {model.image_counts}")
    history = client.call("session.history", session_id=sid)["history"]
    image_history(client, sid, history, expected)
    print("PASS  Six photos delivered in one turn and readable in order after clipboard cleanup")
    return expected


def exercise(env, model):
    config = Path(env["HERMES_HOME"]) / "config.yaml"
    before = config.read_bytes()
    shutil.copytree(ROOT / "skills/omh-docs", config.parent / "skills/omh-docs")
    with attached(env) as client:
        draft = client.call("commands.catalog")["commands"]
        require(any(c["name"] == "/omh-docs" and c["skill"] for c in draft), "Missing profile skill.")
        require(not client.call("session.list")["sessions"], "Expected a new empty profile.")
        client.call("session.create", expected_error="invalid")
        client.call("session.create", cwd=env["HERMES_CWD"], expected_error="invalid")
        client.call("workspace.files", expected_error="invalid")
        require(not model.calls, "Missing project triggered a model call.")
        scratch = client.call("session.create", project="none")
        blank = Path(scratch["info"]["cwd"])
        require(blank.is_relative_to(Path(env["HOME"]) / "Library/Application Support"), blank)
        require(scratch["info"]["project"] == "none" and not list(blank.iterdir()), blank)
        (blank / "scope.txt").write_text("private-conversation")
        client.call("prompt.submit", session_id=scratch["session_id"], text="desktop-smoke-scope")
        client.turn(scratch["session_id"])
        require("private-conversation" in model.scopes[-1], model.scopes)
        expected_images = attachments(client, model, env, scratch["session_id"])
        client.call("tasks.leave", session_id=scratch["session_id"])
        print("PASS  No selection refused, No project in a private working directory and real file read")
        workspace = Path(env["HERMES_CWD"]) / "selected"
        workspace.mkdir()
        (workspace / "scope.txt").write_text("selected-folder")
        session = client.call("session.create", project="folder", cwd=str(workspace))
        require(session["info"]["project"] == "folder" and session["info"]["cwd"] == str(workspace), session)
        sid, stored = session["session_id"], session["stored_id"]
        require(session["info"].get("model") == MODELS[0], session["info"])
        print("PASS  Profile discovery, attach and create")
        question = "Describe the purpose of OMH."
        client.call("slash", session_id=sid, text="/omh-docs " + question)
        client.turn(sid)
        transcript = client.call("session.history", session_id=sid)["history"]
        prompt = next(row["content"] for row in transcript if row["role"] == "user")
        # Newer gateways project the invocation as a slash command. Older
        # versions keep the expanded skill instructions in the user row.
        require(prompt == "/omh-docs " + question or (
            'invoked the "omh-docs" skill' in prompt and question in prompt
        ), prompt[:120])
        print("PASS  Profile skill discovery before session creation and first-turn skill dispatch")
        require(client.call("cron.list")["jobs"] == [], "Unexpected existing automation.")
        require(
            any(p["name"] == "omh" and p["enabled"] for p in client.call("plugins.list")["plugins"]),
            "The gateway did not load OMH.",
        )
        # Supply a fresh, local-only directory snapshot. The real Hermes
        # loader must validate its entries and apply the removal list.
        if (Path(env["HERMES_PYTHON_SRC_ROOT"]) / "plugin-catalog").is_dir():
            cache = config.parent / "cache/plugin-catalog.json"
            cache.parent.mkdir(exist_ok=True)
            entry = {"name": "shop-check", "title": "Shop Check", "tier": "community",
                     "repo": "https://github.com/example/shop-check", "sha": "f" * 40}
            cache.write_text(json.dumps({"entries": [entry, {**entry, "name": "retired"}],
                                         "removed": [{"name": "retired", "reason": "Test removal"}]}))
            shop = client.call("plugins.catalog")
            require(shop["source"] == "cache" and [row["name"] for row in shop["plugins"]] == ["shop-check"],
                    "Hermes did not apply the local catalog and its removals.")
            require(all({"name", "title", "description", "category", "tier", "repo"} <= set(row)
                        for row in shop["plugins"]), "Unexpected catalog fields.")
            print("PASS  Plugin shop reads Hermes' profile cache and filters removed entries")
        commands = client.call("commands.catalog", session_id=sid)["commands"]
        require(any(c["name"] == "/dag-ulw" for c in commands), "Missing DAG skill.")
        (workspace / "fixture.txt").write_text("Desktop smoke")
        files = client.call("workspace.files", session_id=sid, query="fixture")["files"]
        require(files[0]["path"] == "fixture.txt", files)
        preview = client.call("workspace.preview", session_id=sid, path="fixture.txt")
        require(preview["text"] == "Desktop smoke", preview)
        print("PASS  Plugins, automations, skills, workspace files and preview")
        rows = client.call("model.options", session_id=sid)["models"]
        require(any(r["model"] == MODELS[1] and r["provider"] == PROVIDER for r in rows), rows[:3])
        enabled = client.call("session.yolo", session_id=sid, enabled=True, confirmed=True)
        require(enabled["info"]["yolo"] is True, "Hermes did not enable session YOLO.")
        disabled = client.call("session.yolo", session_id=sid, enabled=False)
        require(disabled["info"]["yolo"] is False, "Hermes did not turn session YOLO off.")
        require(config.read_bytes() == before, "The profile changed during a session toggle.")
        print("PASS  Hermes session auto-accept on and off")
        reasoning = client.call("model.reasoning", session_id=sid, effort="medium")
        require(reasoning["info"]["reasoning_effort"] == "medium", reasoning)
        change = client.call("model.switch", session_id=sid, provider=PROVIDER, model=MODELS[1])
        require(change["info"]["model"] == MODELS[1], change)
        client.call("prompt.submit", session_id=sid, text="desktop-smoke-todo")
        client.turn(sid)
        require(MODELS[1] in model.calls, "The selected model never received a request.")
        require(config.read_bytes() == before, "A session-scoped change modified the profile configuration.")
        require(client.call("session.usage", session_id=sid), "Missing usage data.")
        print("PASS  Session-scoped model and reasoning, usage and streamed reply")
        client.call("prompt.submit", session_id=sid, text="desktop-smoke-scope")
        client.turn(sid)
        require("selected-folder" in model.scopes[-1], model.scopes)
        print("PASS  Real file tool uses the chosen project, independent of the gateway launch directory")
        update = client.wait("tasks.updated", sid, lambda x: bool(x["todos"]))
        require(update["todos"][0]["status"] == "in_progress", update)
        print("PASS  Hermes todo_list tool and live Todo")
        client.call("tasks.command", session_id=sid, text="/dag desktop-smoke-graph")
        client.turn(sid)
        graph = client.call("tasks.get", session_id=sid)["dag"]
        require(graph and graph["run_id"] == "desktop-check", graph)
        require(any(n["id"] == "verify" and n["depends_on"] == ["inspect"] for n in graph["nodes"]), graph)
        print("PASS  /dag, real OMH graph definition and dependency")
        client.call("tasks.command", session_id=sid, text="/persistent start desktop-smoke-loop")
        client.turn(sid)
        client.turn(sid)
        snapshot = client.call("tasks.get", session_id=sid)["persistent"]
        require(snapshot["status"] == "completed" and snapshot["turns"] == 2, snapshot)
        print("PASS  Persistent follow-up and completion")
        client.call("tasks.leave", session_id=sid)
    # No cached bridge state may satisfy the resume assertion.
    with attached(env) as client:
        sessions = client.call("session.list")["sessions"]
        require(any(s["id"] == stored and s["resumable"] for s in sessions), sessions)
        locations = {s["id"]: (s["project"], s["cwd"]) for s in sessions}
        require(locations.get(stored) == ("folder", str(workspace)), locations)
        require(locations.get(scratch["stored_id"]) == ("none", str(blank)), locations)
        print("PASS  Project and No project visible in the sidebar after restart before any resume")
        restored = client.call("session.resume", session_id=scratch["stored_id"])
        require(restored["info"]["project"] == "none" and restored["info"]["cwd"] == str(blank), restored["info"])
        image_history(client, restored["session_id"], restored["history"], expected_images)
        print("PASS  Mixed attachment and six-photo gallery restored byte for byte after adapter restart")
        client.call("prompt.submit", session_id=restored["session_id"], text="desktop-smoke-scope")
        client.turn(restored["session_id"])
        require("private-conversation" in model.scopes[-1], model.scopes)
        client.call("tasks.leave", session_id=restored["session_id"])
        print("PASS  No project resumes in its original directory")
        resumed = client.call("session.resume", session_id=stored)
        require(resumed["info"]["project"] == "folder" and resumed["info"]["cwd"] == str(workspace),
                resumed["info"])
        require(resumed["stored_id"] == stored and resumed["history"], resumed.keys())
        require(resumed["tasks"]["todos"][0]["id"] == "check", "No recovered Todo")
        require(resumed["tasks"]["dag"]["run_id"] == "desktop-check", "No recovered DAG")
        sid = resumed["session_id"]
        other_photo = next(row["images"][0]["ref"] for row in restored["history"] if row.get("images"))
        client.call("media.read", session_id=sid, ref=other_photo, expected_error="invalid")
        print("PASS  Other conversations cannot use the restored photo handles")
        client.call("prompt.submit", session_id=sid, text="desktop-smoke-resume")
        client.turn(sid)
        print("PASS  Restart adapter, list, resume, recover Todo and DAG, and continue")
        task = client.call("prompt.btw", session_id=sid, text="desktop-smoke-note")
        answer = client.wait("btw.complete", sid, lambda x: x["task_id"] == task["task_id"])
        require("acknowledged" in answer["text"], answer)
        fork = client.call("session.fork", session_id=sid, title="Desktop smoke fork")
        require(fork["branched_session_id"] != stored, fork)
        branch = next(s for s in client.call("session.list")["sessions"] if s["id"] == fork["branched_session_id"])
        require(branch["project"] == "folder" and branch["cwd"] == str(workspace), branch)
        print("PASS  Side question with async response and conversation fork")
        command = "/persistent background desktop-smoke-background"
        plan = client.call("tasks.command", session_id=sid, text=command)
        require(plan.get("confirmation") and not plan["background"], plan)
        submitted = client.call("tasks.command", session_id=sid, text=command, confirmed=True)
        require(len(submitted["background"]) == 1, submitted)
        ticket = submitted["background"][0]
        lookup = f"/persistent status {ticket['task_id']} {ticket['board']}"
        check = client.call("tasks.command", session_id=sid, text=lookup)
        require(check["background"][0].get("kanban_status"), check)
        print("PASS  Background Persistent confirmation, Kanban receipt and board lookup")
        interview(client, model, sid)
        client.call("offline", profile="default")
        records = client.call("session.list")["sessions"]
        locations = {(s["project"], s["cwd"]) for s in records}
        require({("folder", str(workspace)), ("none", str(blank))} <= locations, locations)
        require(all(not s["resumable"] and s["id"].startswith("history-") for s in records), records)
        print("PASS  Read-only local history retains project groups with ephemeral handles")
        offline = next(s["id"] for s in records if s["cwd"] == str(blank))
        transcript = client.call("session.transcript", session_id=offline)
        require(transcript["read_only"], "Expected an offline transcript.")
        image_history(client, offline, transcript["history"], expected_images)
        print("PASS  Cached photos remain readable in offline history")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-source", required=True, type=Path)
    args = parser.parse_args()
    print("Real local Hermes + OMH. Scripted loopback model. Disposable data only.")
    with isolated(args.hermes_source.expanduser().resolve()) as (environment, provider):
        exercise(environment, provider)
