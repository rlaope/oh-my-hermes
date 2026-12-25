"""User-only syntax shared by the lightweight terminal parser and the plugin command fallback."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import unicodedata

from . import runtime_paths
from .invocation_cues import invoked_instruction
from .workflow_commands import declines_workflow
from .name_report_cues import asks_after_the_name

OUTCOME = ("A number to reach or to keep is an Outcome: say it in the chat, such as \"keep the open todos below 5\". "
           "The chat takes it once `omh handover on` is set.")
GONE = re.compile(r"(?:/persistent\s+)?(?:outcome|approve|reject|unwatch)\b", re.IGNORECASE)
HELP = ("Persistent mode: /persistent start [objective], /persistent status, /persistent pause, "
        "/persistent resume, /persistent stop. Without an objective, start arms your next message. "
        "/persistent background <objective> queues a separate Hermes Kanban task. " + OUTCOME)
DISABLED = "Persistent mode is disabled. Check persistent_mode in this Hermes profile."
_LOOP = "/ulw-loop"
_COMMANDS = frozenset({"status", "pause", "resume", "stop", "help"})
# Consent is a narrower question than workflow matching. Only standalone imperatives on a direct
# user turn qualify. Quoted examples, documentation, pasted logs and questions never authorize a loop.
_IMPERATIVE = re.compile(
    r"(?:"
    r"(?:(?:please )?(?:fix|finish|repair|test|verify) (?:it|this|the (?:build|project|tests?|task))"
    r"(?: and |[,.!] ))?(?:"
    r"(?:please )?(?:keep (?:working|going)|continue working) until (?:it(?:'s| is) (?:done|finished)|done|"
    r"(?:the (?:task|job|work)|everything) is (?:done|complete)|all tests pass)|"
    r"(?:please )?(?:do not|don't) stop until (?:all (?:the )?tests pass|it(?:'s| is) done|everything (?:works|passes)))|"
    r"(?:(?:dag-ulw|ulw) )?(?:(?:이거|이 작업|작업이|(?:모든 )?테스트(?:가)?|전부|모두|다) )?"
    r"(?:완성될|끝날|완료될|통과할) ?때까지 (?:계속해(?:줘| 줘|주세요| 주세요)?|멈추지 마(?:세요)?)|"
    r"(?:자러 갈 테니까 )?(?:알아서 )?끝까지 (?:해놔|해줘|해 주세요|진행해(?:줘| 줘|주세요| 주세요)?)|"
    r"끝날 때까지 계속|最後まで続けて(?:ください)?|请一直执行直到完成)[.!。！]*$"
)
_EXAMPLE = re.compile(
    r"[?`<>\"“”‘’「」\n\r]|(?:^|\s)(?:no|not|never|if|unless|say|said|says|print|means|phrase|term|mention|someone|translate|explain|example|"
    r"quote|document|meaning|would|could|should|can|how|what|why|when|whether|write the words)\b|"
    r"(?:하지 마|하지마|예시|번역|설명|문구|따옴표|인용|라고 말|사용하지|금지|말고)"
)


def policy(hermes_home: str | Path | None) -> str:
    """Read the active profile at the decision point. Never infer opt-in from an absent setting."""
    if not hermes_home:
        return "off"
    try:
        text = (Path(hermes_home) / "config.yaml").read_text(encoding="utf-8")
        setting = runtime_paths.plugin_setting_text(text, "persistent_mode")
    except FileNotFoundError:
        return "explicit"
    except (OSError, ValueError):
        return "off"
    if setting is None:
        return "explicit"
    value = setting.strip().casefold()
    return value if value in ("explicit", "natural") else "off"


def _legacy_loop(rest: str, policy: str) -> tuple[str, str]:
    """The installed loop skill is a foreground alias, never a grant for unattended work."""
    verb, *args = rest.split(maxsplit=1)
    if verb.casefold() == "background":
        # Only the canonical background command can enqueue a card.
        return "invalid", ""
    if verb.casefold() == "stop":
        return ("stop", "") if invoked_instruction("loop", rest) == "stop" else ("invalid", "")
    if verb.casefold() == "start":
        rest = args[0] if args else ""
    if rest:
        if rest.startswith(("/", ">", "`", '"', "'", "“", "‘", "「", "?", "？")) or rest.endswith(("?", "？")):
            return "help", ""
        instruction = invoked_instruction("loop", rest)
        if instruction in ("stop", "status"):
            return instruction, ""
        if instruction or declines_workflow(rest) or asks_after_the_name(rest, about_anything=True):
            return "help", ""
    return ("start", rest) if policy in ("explicit", "natural") else ("disabled", "")


def parse(text: str, *, policy: str = "explicit") -> tuple[str, str] | None:
    """Recognize a direct human control. Callers must exclude replays, agents and synthetic prompts."""
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip()
    first, *tail = raw.split(maxsplit=1)
    rest = tail[0] if tail else ""
    if first.casefold() in ("/persistent", _LOOP):
        # A pasted command list is not a single invocation. The objective itself may span lines.
        if rest and not re.match(r"[ \t]+\S", raw[len(first):]):
            return "invalid", ""
        verb, *args = rest.split(maxsplit=1) or ["help"]
        action = verb.casefold()
        if first.casefold() == _LOOP and (action not in _COMMANDS or (action == "stop" and args)):
            return _legacy_loop(rest, policy)
        if action in ("start", "resume", "background") and policy not in ("explicit", "natural"):
            return "disabled", ""
        if action == "start":
            return "start", args[0] if args else ""
        if action == "status" and args and re.fullmatch(r"t_[0-9a-f]{4,64}(?: +[a-z0-9][a-z0-9_-]{0,63})?", args[0]):
            return "task", args[0]
        if action == "background" and args:
            return "background", args[0]
        return (action, "") if action in _COMMANDS and not args else ("invalid", "")
    if policy != "natural" or raw.startswith(("/", "!", "@", "#", "-", ">", "'", "[")):
        return None
    if len(raw) > 4000:
        return None
    folded = unicodedata.normalize("NFKC", raw).casefold().replace("’", "'")
    # "no more than 3 commits" is a bound, not the negation _EXAMPLE screens for.
    bounded = re.sub(r"\bno[t]? (?:(?:more|less|fewer|higher|greater|lower) than|above(?: than)?)(?!\w)", "at most",
                     folded)
    if _EXAMPLE.search(bounded.replace("do not stop until", "don't stop until")) or re.search(
        r"(?<!\w)'|'(?!\w)", folded
    ):
        return None
    if first.casefold() == "persistent":
        if not rest or rest.casefold() in _COMMANDS:
            return rest.casefold() or "help", ""
        # A leading adjective in a bug report ("persistent failures ...") is not an invocation.
        verb, *args = rest.split(maxsplit=1)
        if verb.casefold() == "background":
            return None
        if verb.casefold() == "start":
            return "start", args[0] if args else ""
        if (verb.casefold() in {"dag-ulw", "ulw"} and args) or re.match(
            r"(?i)^(?:fix|implement|finish|build|create|verify|test|run|check|complete|investigate|resolve|"
            r"repair|review|update|migrate|audit|ship|refactor|deploy|debug|write|research|find|make) "
            r"(?:the|this|these|my|our|a|an|all) \S", rest
        ) or re.search(r"(?:해줘|해 줘|해 주세요|해주세요|해놔|해봐|고쳐|만들어줘|(?:완료|수정|구현|검증|진행|해결)해|해라|하자)[.!]*$", rest):
            return "start", rest
        return None
    if _IMPERATIVE.fullmatch(folded) or re.fullmatch(
        r"(?:모든 )?(?:버그|오류)(?:를)? (?:전부|모두|다) 찾아서 고치고 검증까지 해(?:줘| 줘|주세요| 주세요)?[.!]*", folded
    ):
        return "start", raw
    return None


def state_path(home: str | Path, hermes: str | Path, session: str) -> Path:
    binding = (str(Path(hermes)) + "\0" + session).encode("utf-8", errors="replace")
    return Path(home) / "runtime" / "persistent" / (hashlib.sha256(binding).hexdigest() + ".json")
