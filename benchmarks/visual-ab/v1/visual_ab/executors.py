"""How an agent is started, confined and read.

Three executors: the logged-in `claude` CLI, the logged-in `codex` CLI, and a
fake one for tests. A real run gets a scratch home, an environment built from
nothing, and an operating-system sandbox (`sandbox-exec`) that hides the real
home, this repository and every other run. Only macOS has that sandbox, so a
real run is refused elsewhere.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any

from .base import REPO, BenchError

REAL = ("claude", "codex")
FAMILIES = (*REAL, "fake")

#: Any of these makes a CLI bill per use, or sends it to another provider,
#: instead of using the logged-in subscription.
BILLING_VARIABLES = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN",
)
CLAUDE_TOOLS = "Bash,Edit,Read,Write,Glob,Grep,Skill,Task,WebFetch,WebSearch"
#: Features that reach the person's own apps, browser or memory, or that make
#: media through a service.
CODEX_OFF = ("image_generation", "apps", "plugins", "remote_plugin", "memories", "hooks", "browser_use",
             "browser_use_external", "in_app_browser", "computer_use", "skill_mcp_dependency_install")
SKILL_DIRS = {"claude": ".claude/skills", "codex": ".agents/skills", "fake": ".claude/skills"}
#: Hidden beside the real home, this repository and the other runs: other people's files, shared scratch space, logs, service data.
HIDDEN = ("/Users", "/Volumes", "/private/tmp", "/private/var/folders", "/private/var/tmp", "/private/var/log", "/opt/homebrew/var", "/usr/local/var")
SYSTEM_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


@dataclass(frozen=True)
class Model:
    """One `--strong` or `--cheap` choice: `family:model` with an optional `@effort`."""

    family: str
    name: str
    effort: str | None = None

    @classmethod
    def parse(cls, text: str) -> Model:
        family, _, rest = text.partition(":")
        name, _, effort = rest.partition("@")
        if family not in FAMILIES or not name:
            raise BenchError(f"{text!r} is not family:model[@effort] with a family of {', '.join(FAMILIES)}")
        return cls(family, name, effort or None)

    def to_payload(self) -> dict[str, Any]:
        return {"family": self.family, "model": self.name, "effort": self.effort}


@dataclass
class Tools:
    """Programs every arm gets, fixed when the plan is written."""

    ffmpeg: str
    ffprobe: str
    browser: str | None = None
    node_modules: str | None = None
    checker_python: str = shlex.quote(sys.executable)  # may be several words, such as `uv run ... python`
    shared_home: list[str] = field(default_factory=list)


def refuse_billing(environ: dict[str, str] | None = None, families: Iterable[str] = ()) -> None:
    """Refuse whatever would make a CLI bill per use: a variable of the caller, or a Codex login that is an API key."""
    source = os.environ if environ is None else environ
    present = [name for name in BILLING_VARIABLES if source.get(name)]
    if present:
        raise BenchError(f"refusing to run: {', '.join(present)} is set, so the CLI would bill per use or leave the "
                         "subscription. Unset it and start again")
    if "codex" in families:
        refuse_codex_key()


def refuse_codex_key() -> None:
    """Only a ChatGPT login with no key stored beside it uses the subscription. The key itself is never shown."""
    try:
        login = json.loads((Path.home() / ".codex/auth.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        login = None
    if not isinstance(login, dict) or login.get("auth_mode") != "chatgpt" or login.get("OPENAI_API_KEY"):
        raise BenchError("refusing to run: ~/.codex/auth.json is not a plain ChatGPT login (it is absent, unreadable, or holds an API key), "
                         "so Codex could bill per use. Run `codex logout`, then `codex login` with ChatGPT")


def executable(family: str) -> str:
    found = shutil.which(family)
    if not found:
        raise BenchError(f"the {family} CLI is not on PATH")
    return found


def scratch_home(home: Path, family: str, tools: Tools) -> None:
    """A home that holds the login and shared read-only caches, and nothing else."""
    real = Path.home()
    home.mkdir(parents=True, exist_ok=True)
    if family == "claude":
        (home / "Library").mkdir(exist_ok=True)
        (home / "Library/Keychains").symlink_to(real / "Library/Keychains")
    if family == "codex":
        refuse_codex_key()  # again for every run: the login can change while the lane works
        (home / ".codex").mkdir(exist_ok=True)
        (home / ".codex/auth.json").symlink_to((real / ".codex/auth.json").resolve())
    for relative in tools.shared_home:
        link = home / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        if (real / relative).exists() and not link.exists():
            link.symlink_to(real / relative)


def child_environment(run: Path, family: str, tools: Tools) -> dict[str, str]:
    """Built from nothing: no variable of the caller reaches the agent except the account name."""
    user = os.environ.get("USER", "")
    env = {
        "PATH": f"{run / 'bin'}:{SYSTEM_PATH}", "HOME": str(run / "home"), "TMPDIR": f"{run / 'tmp'}/",
        "USER": user, "LOGNAME": user, "SHELL": "/bin/zsh", "LANG": "en_US.UTF-8", "TERM": "dumb",
        "npm_config_cache": str(run / "home/.npm"), "PYTHONDONTWRITEBYTECODE": "1",
    }
    if tools.browser:
        env["CHROME_PATH"] = env["PUPPETEER_EXECUTABLE_PATH"] = str(run / "bin/chromium")
    if tools.node_modules:
        env["NODE_PATH"] = tools.node_modules
    if family == "claude":
        env |= {"CLAUDE_CODE_TMPDIR": str(run / "tmp"), "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    if family == "codex":
        env["CODEX_HOME"] = str(run / "home/.codex")
    return env


def _ancestors(paths: list[Path]) -> list[Path]:
    found: set[Path] = set()
    for path in paths:
        found |= set(path.parents)
    return sorted(found)


def sandbox_profile(run: Path, family: str, tools: Tools, *, binary: str | None = None) -> str:
    """Later rules win: hide everything personal, then open this run and the programs it needs."""
    real = Path.home().resolve()
    run = run.resolve()
    writable = [run, Path("/dev")]
    readable = [Path(item).resolve() for item in (tools.browser and Path(tools.browser).parent, tools.node_modules) if item]
    readable += [(real / item).resolve() for item in tools.shared_home if (real / item).exists()]
    if binary:
        # The CLI's own files: the link that was found, and the install it points at.
        program = Path(binary).resolve()
        readable += [Path(binary).absolute(), program]
        if family == "claude":
            readable.append(real / ".local/share/claude")
    if family == "claude":
        # The login lives in the keychain, and a refreshed login must be saved there.
        writable.append(real / "Library/Keychains")
    if family == "codex":
        writable.append((real / ".codex/auth.json").resolve())
    quote = lambda path: json.dumps(str(path), ensure_ascii=False)
    hidden = [real, *map(Path, HIDDEN), REPO.resolve(), run.parent.parent]
    opened = [*writable, *readable]
    return "\n".join([
        "(version 1)", "(allow default)",
        '(deny mach-lookup (global-name "com.apple.pasteboard.1"))',  # the person's clipboard
        "(deny file-read* " + " ".join(f"(subpath {quote(path)})" for path in dict.fromkeys(hidden)) + ")",
        "(deny file-write*)",
        "(allow file-read-metadata " + " ".join(f"(literal {quote(path)})" for path in _ancestors(opened)) + ")",
        "(allow file-read* " + " ".join(f"(subpath {quote(path)})" for path in opened) + ")",
        "(allow file-write* " + " ".join(f"(subpath {quote(path)})" for path in writable) + ")",
        "",
    ])


def confinement() -> str:
    found = shutil.which("sandbox-exec") if sys.platform == "darwin" else None
    if not found:
        raise BenchError("a real run needs the macOS sandbox (sandbox-exec) to hide your home and the other runs; "
                         "this machine has none, so only the fake executor works here")
    return found


def prepare_run(run: Path, family: str, tools: Tools, skills: Path | None, inputs: Path) -> None:
    """Lay out one run directory: project, scratch home, private temp, tools."""
    project = run / "project"
    shutil.copytree(inputs, project)
    (run / "tmp").mkdir()
    (run / "bin").mkdir()
    if family == "fake":
        (run / "home").mkdir()
    else:
        scratch_home(run / "home", family, tools)
    if skills is not None:
        shutil.copytree(skills, project / SKILL_DIRS[family])
    if tools.browser:
        # Chromium cannot start its own sandbox inside another one.
        wrapper = run / "bin/chromium"
        wrapper.write_text(f'#!/bin/sh\nexec "{tools.browser}" --no-sandbox "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
    if tools.node_modules:
        (run / "node_modules").symlink_to(tools.node_modules)


def agent_command(model: Model, *, prompt_only: bool = False, claude_tools: str = CLAUDE_TOOLS, images: tuple[str, ...] = ()) -> list[str]:
    """The CLI call. The request goes in on stdin, never on the command line."""
    if model.family == "claude":
        command = [executable("claude"), "-p", "--output-format", "stream-json", "--verbose", "--model", model.name,
                   "--setting-sources", "project", "--strict-mcp-config", "--no-chrome", "--no-session-persistence",
                   "--permission-mode", "dontAsk", "--tools", claude_tools, "--allowedTools", claude_tools]
        return command + (["--effort", model.effort] if model.effort else [])
    off = [part for name in CODEX_OFF for part in ("--disable", name)]
    if prompt_only:
        return [executable("codex"), "debug", "prompt-input", *off, "hello"]
    # The outer sandbox is the boundary; a second one cannot start inside it.
    command = [executable("codex"), "exec", "--json", "--skip-git-repo-check", "--ignore-rules",
               "--sandbox", "danger-full-access", "-c", 'approval_policy="never"', "--model", model.name, *off,
               *(f"--image={name}" for name in images)]
    return command + (["-c", f'model_reasoning_effort="{model.effort}"'] if model.effort else []) + ["-"]


def confined(command: list[str], run: Path, family: str, tools: Tools) -> list[str]:
    profile = run / "confine.sb"
    profile.write_text(sandbox_profile(run, family, tools, binary=command[0]), encoding="utf-8")
    return [confinement(), "-f", str(profile), *command]


# --- reading what the agent did -------------------------------------------------

USAGE_LIMIT = re.compile(r"usage limit|rate limit|hit your .*limit|limit reached|too many requests", re.I)
SIGNED_OUT = re.compile(r"not logged in|please run /login|unauthori[sz]ed|authentication_failed|login expired", re.I)
#: The run's own doing, even when the CLI wraps it in the words of a lost connection.
TOO_LONG = re.compile(r"context window|context length|maximum context|\b(?:prompt|input|request|conversation) is too long", re.I)
#: Faults of the provider or the line, as the CLIs word them when they give no status.
PROVIDER_FAULT = re.compile(r"stream disconnected|error sending request|connection (?:error|reset|refused|closed|failed|timed out)|unable to connect|request timed out|"
                            r"ECONNRE|ENOTFOUND|ETIMEDOUT|overloaded|internal server error|bad gateway|service unavailable|gateway time-?out|"
                            r"(?:status:?|API Error:) 5\d\d\b", re.I)


class Stream:
    """Reads the CLI's JSON lines as they arrive."""

    def __init__(self, family: str) -> None:
        self.family = family
        self.messages: dict[str, dict[str, int]] = {}
        self.final: dict[str, int] | None = None
        self.start: dict[str, Any] | None = None
        self.models: list[str] = []
        self.skills_opened: set[str] = set()
        self.tool_calls = 0
        self.stop: str | None = None  # a reason that is nobody's work and still stands: limit, login, provider
        self.finished = False
        self.answer = ""

    def feed(self, line: str) -> None:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            return
        if isinstance(event, dict):
            (self._codex if self.family == "codex" else self._claude)(event)

    def _claude(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            self.start = event
        elif kind == "system" and event.get("subtype") == "api_retry":  # it waits and asks again by itself
            self.stop = "provider_error"
        elif kind == "assistant":
            if self.stop == "provider_error":  # the retry worked
                self.stop = None
            message = event.get("message") or {}
            usage = message.get("usage") or {}
            self.messages[str(message.get("id"))] = {
                "input": usage.get("input_tokens") or 0, "cache_write": usage.get("cache_creation_input_tokens") or 0,
                "cache_read": usage.get("cache_read_input_tokens") or 0, "output": usage.get("output_tokens") or 0}
            for part in message.get("content") or ():
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    self.tool_calls += 1
                    given = part.get("input") or {}
                    if part.get("name") == "Skill":
                        self.skills_opened.add(str(given.get("skill") or given.get("command") or "unknown"))
                    self._skill_paths(json.dumps(given))
        elif kind == "rate_limit_event" and (event.get("rate_limit_info") or {}).get("status") == "rejected":
            self.stop = "usage_limit"
        elif kind == "result":
            self.answer = str(event.get("result") or "")
            self.finished = not event.get("is_error")
            totals = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0}
            for name, usage in (event.get("modelUsage") or {}).items():
                self.models.append(name)
                for key, source in (("input", "inputTokens"), ("cache_write", "cacheCreationInputTokens"),
                                    ("cache_read", "cacheReadInputTokens"), ("output", "outputTokens")):
                    totals[key] += usage.get(source) or 0
            if any(totals.values()):
                self.final = totals
            if event.get("is_error"):
                self._error(str(event.get("result", "")), event.get("api_error_status"))

    def _codex(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind in ("turn.completed", "item.started", "item.completed"):  # it went on, so an earlier fault has passed
            self.stop = None
        if kind == "turn.completed":
            self.finished = True
            self.final = codex_usage(event.get("usage") or {})
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") in ("command_execution", "file_change", "mcp_tool_call", "web_search"):
                self.tool_calls += 1
            if item.get("type") == "agent_message":
                self.answer = str(item.get("text") or "")
            self._skill_paths(str(item.get("command", "")))
        elif kind in ("turn.failed", "error"):
            problem = event.get("error") or {}
            self._error(str(event.get("message") or (problem.get("message") if isinstance(problem, dict) else problem) or ""), None)

    def _skill_paths(self, text: str) -> None:
        self.skills_opened |= set(re.findall(r"(?:\.claude|\.agents)/skills/([a-z0-9-]+)/", text))

    def _error(self, text: str, status: int | None) -> None:
        if TOO_LONG.search(text):
            self.stop = None
        elif status == 429 or USAGE_LIMIT.search(text):
            self.stop = "usage_limit"
        elif status in (401, 403) or SIGNED_OUT.search(text):
            self.stop = "signed_out"
        elif (status and status >= 500) or PROVIDER_FAULT.search(text):
            self.stop = "provider_error"
        elif self.stop == "provider_error":  # an earlier fault passed; this error is another matter
            self.stop = None

    def tokens(self) -> dict[str, int]:
        rows = [self.final] if self.final else list(self.messages.values())
        total = {key: sum(row[key] for row in rows) for key in ("input", "cache_write", "cache_read", "output")}
        # Cache reads are listed but not limited: they grow with every turn of a long run.
        total["counted"] = total["input"] + total["cache_write"] + total["output"]
        return total


def codex_usage(usage: dict[str, Any]) -> dict[str, int]:
    cached, written = usage.get("cached_input_tokens") or 0, usage.get("cache_write_input_tokens") or 0
    return {"input": max(0, (usage.get("input_tokens") or 0) - cached - written), "cache_write": written, "cache_read": cached,
            "output": usage.get("output_tokens") or 0}


def codex_session(run: Path) -> tuple[dict[str, int] | None, list[str]]:
    """Running usage and the models that answered. Codex prints usage only at the end; its session file has both."""
    latest = None
    models = set()
    for path in sorted((run / "home/.codex/sessions").rglob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"token_count"' not in line and '"turn_context"' not in line:
                continue
            try:
                payload = json.loads(line).get("payload") or {}
            except (ValueError, RecursionError):
                continue  # the line being written right now
            if isinstance(payload.get("model"), str):
                models.add(payload["model"])
            if payload.get("type") == "token_count":
                latest = (payload.get("info") or {}).get("total_token_usage") or latest
    return codex_usage(latest) if latest else None, sorted(models)


# --- proof of isolation -----------------------------------------------------------

def claude_breaches(start: dict[str, Any] | None, arm_skills: list[str]) -> list[str]:
    """What the session's own start record shows that this arm should not have."""
    if start is None:
        return ["the CLI printed no start record"]
    found = []
    seen = {name for name in start.get("skills") or () if name.startswith("omh-")}
    if seen != set(arm_skills):
        found.append(f"skills differ from the arm: {sorted(seen ^ set(arm_skills))[:5]}")
    if start.get("mcp_servers"):
        found.append("connected servers: " + ", ".join(str(item.get("name")) for item in start["mcp_servers"]))
    outside = [str(item.get("name")) for item in start.get("plugins") or () if item.get("path") != "builtin"]
    if outside:
        found.append("installed plugins: " + ", ".join(outside))
    if start.get("apiKeySource") not in (None, "none"):
        found.append(f"an API key is in use ({start.get('apiKeySource')})")
    return found


def codex_breaches(prompt_input: str, run: Path, arm_skills: list[str]) -> list[str]:
    """The same, from the exact prompt Codex would send."""
    try:
        text = "\n".join(part.get("text", "") for message in json.loads(prompt_input) for part in message.get("content", ()))
    except (ValueError, AttributeError, TypeError):
        return ["codex did not print its prompt"]
    found = []
    seen = set(re.findall(r"^- (omh-[a-z0-9-]+):", text, re.M))
    if seen != set(arm_skills):
        found.append(f"skills differ from the arm: {sorted(seen ^ set(arm_skills))[:5]}")
    outside = [root for root in re.findall(r"^- `r\d+` = `([^`]+)`", text, re.M) if not Path(root).resolve().is_relative_to(run.resolve())]
    if outside:
        found.append(f"skill folders outside the run: {len(outside)}")
    if "AGENTS.md instructions for" in text:
        found.append("a project or user AGENTS.md was loaded")
    return found


def codex_look(run: Path, tools: Tools, arm_skills: list[str]) -> list[str]:
    """Ask Codex for the prompt it would send from this run, without a model, and read what it loaded."""
    done = subprocess.run(confined(agent_command(Model("codex", "unused"), prompt_only=True), run, "codex", tools), capture_output=True, text=True,
                          check=False, env=child_environment(run, "codex", tools), cwd=run / "project", stdin=subprocess.DEVNULL)
    return codex_breaches(done.stdout, run, arm_skills)


def reach_probe(run: Path, family: str, tools: Tools, targets: dict[str, Path]) -> dict[str, str]:
    """Try to read each target from inside the sandbox. No model is involved."""
    binary = executable(family)
    result = {}
    for name, path in targets.items():
        verb = ["/bin/ls", str(path)] if path.is_dir() else ["/bin/cat", str(path)]
        command = confined([binary], run, family, tools)[:3] + verb
        done = subprocess.run(command, capture_output=True, text=True, check=False, env=child_environment(run, family, tools), cwd=run / "project")
        result[name] = "readable" if done.returncode == 0 else "denied" if "not permitted" in done.stderr else f"error: {done.stderr.strip()[:80]}"
    return result
