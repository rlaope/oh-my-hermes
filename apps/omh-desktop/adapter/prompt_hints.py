"""Project the optional OMH reply fence without making a second request."""

from __future__ import annotations

from io import StringIO
from pathlib import Path

try:
    from omh.plugin_bundle.omh import next_prompt as contract
except ImportError:  # Profiles installed before the suggestion contract still support chat.
    contract = None


def split_reply(text):
    if contract is None or not isinstance(text, str):
        return text, ""
    return contract.split_next_prompt(text)


class _Segment:
    """Hold only ambiguous output back. Replayed gateway offsets count UTF-16 units."""

    def __init__(self, payload):
        self.turn = payload.get("turn_id")
        self.admission = payload.get("admission_id")
        self.segment = payload.get("segment")
        self.raw = StringIO()
        self.sent = self.offset = 0

    def matches(self, payload):
        return not ((self.turn and payload.get("turn_id") and self.turn != payload["turn_id"])
                    or (self.admission and payload.get("admission_id") and self.admission != payload["admission_id"]))

    def append(self, payload):
        text = payload.get("text")
        if not isinstance(text, str) or not text:
            return payload
        offset = payload.get("offset")
        if type(offset) is int and offset < self.offset:
            return None
        self.offset = (offset if type(offset) is int else self.offset) + len(
            text.encode("utf-16-le", errors="surrogatepass")) // 2
        held = self.raw.tell() != self.sent
        self.raw.write(text)
        if not held and "`" not in text:
            self.sent += len(text)
            return payload
        # Only re-parse when a backtick may start a fence or a suffix is still ambiguous.
        # A block followed by prose is part of the answer and must be released intact.
        raw = self.raw.getvalue()
        shown, _ = split_reply(raw)
        if shown == raw and "```omh-next" in raw:
            closed = raw + "\n```"
            cut, _ = split_reply(closed)
            if cut != closed:
                shown = cut
        head, _, last = shown.rpartition("\n")
        if last.strip() and "```omh-next".startswith(last.strip()):
            shown = head
        delta = shown[self.sent:]
        if not delta:
            return None
        self.sent += len(delta)
        return {**payload, "text": delta}


class PromptHints:
    """Ephemeral, connection-local streams. No suggestion is read from chat history."""

    def __init__(self, home, emit):
        self.home = home
        self.emit = emit
        self.streams = {}

    def mode(self):
        if contract is None or not self.home or not hasattr(contract, "read_suggest_choice"):
            return "unavailable"
        return contract.read_suggest_choice(self.home) or "default"

    def configure(self, params):
        if set(params) != {"confirmed", "mode", "previous"} or params.get("confirmed") is not True:
            raise ValueError("Confirm a suggestion source for this profile first.")
        mode = params["mode"]
        current = self.mode()
        if current == "unavailable" or mode not in ("state", "hermes", "off"):
            raise ValueError("Update OMH to configure next prompt suggestions.")
        if params["previous"] != current:
            raise ValueError("This profile changed. Reopen General and check the current source.")
        from omh.skin_pack import write_suggest_choice
        write_suggest_choice(Path(self.home), mode)
        if self.mode() != mode:
            raise ValueError("The profile did not save the new suggestion source.")
        return {"mode": mode}

    def project(self, event, payload):
        sid = payload.get("session_id")
        if event == "message.complete":
            # Only an adapter-verified profile may supply a suggestion.
            payload = dict(payload)
            payload.pop("next_prompt", None)
            payload.pop("prompt_hints", None)
        if not sid or contract is None:
            return payload
        if event in ("error", "session.interrupted", "session.replay_gap", "session.disconnected"):
            self.streams.pop(sid, None)
            return payload
        stream = self.streams.get(sid)
        if event == "message.start":
            if not (stream and (stream.turn or stream.admission) and stream.matches(payload)
                    and (payload.get("turn_id") or payload.get("admission_id"))):
                self.streams[sid] = _Segment(payload)
            return payload
        if event in ("tool.start", "tool.complete"):
            if stream and stream.matches(payload):
                # Some gateways start a tool without sealing the segment with
                # an interim frame. Release any held prose before the tool row.
                stamp = {"turn_id": stream.turn, "admission_id": stream.admission, "segment": stream.segment}
                if stream.sent < stream.raw.tell():
                    remaining = split_reply(stream.raw.getvalue())[0][stream.sent:]
                    if remaining:
                        self.emit("message.delta", {**stamp, "session_id": sid, "text": remaining})
                self.streams[sid] = _Segment(stamp)
            return payload
        if event not in ("message.delta", "message.complete", "message.interim"):
            return payload
        segment = payload.get("segment")
        if stream and (not stream.matches(payload)
                       or type(segment) is int and type(stream.segment) is int and segment < stream.segment):
            # Stale replay. Never lose the active segment or attach its suggestion
            # to an unrelated completion. Preserve the renderer's status handling.
            if event != "message.complete":
                return None
            return {**payload, "text": split_reply(payload.get("text"))[0]}
        if event == "message.delta":
            if not stream or segment is not None and stream.segment != segment:
                stream = self.streams[sid] = _Segment(payload)
            return stream.append(payload)
        if event == "message.interim" and type(segment) is int:
            self.streams[sid] = _Segment({**payload, "segment": segment + 1})
        else:
            self.streams.pop(sid, None)
        original = payload.get("text")
        reply, block = split_reply(original)
        if stream:
            said, proposed = split_reply(stream.raw.getvalue())
            if original is None or isinstance(reply, str) and reply.strip() == said.strip():
                block = block or proposed
            # The gateway can send null or empty text after streaming. Settle any held suffix
            # (including a literal unfinished Markdown fence) on the original row.
            if (original is None or (original == "" and not payload.get("images"))) and len(said) != stream.sent:
                reply = said
        result = dict(payload)
        if event == "message.interim" and stream and stream.raw.tell() and not stream.sent and reply:
            # The entire literal line was held, so there is no existing row to settle.
            result["already_streamed"] = False
        if reply != original:
            result["text"] = reply
        if event == "message.complete" and (payload.get("status") or "complete") == "complete" and not any(
                payload.get(k) for k in ("partial", "paused", "error", "response_reused", "queued", "unsaved", "failure_reason")):
            choice = self.mode()
            # An unset profile permits Desktop's own local hints only. Never request
            # generation, change the plugin preference or inherit a shell override.
            if choice not in ("off", "unavailable"):
                result["prompt_hints"] = True
                if choice == contract.MODE_HERMES and block:
                    result["next_prompt"] = block
        return result
