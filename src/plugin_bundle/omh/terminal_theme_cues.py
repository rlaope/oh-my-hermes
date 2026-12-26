"""When a message names a terminal's theme, background or mood and still asks for something else.

`terminal-theme` makes a look for omher's own terminals. "review the PR that adds a terminal theme picker" is a review,
"translate the terminal's text to sound natural" a translation, and "how do I set the background in iTerm" is about a
program this skill cannot change. The router drops the skill for such a message and the plugin gives no hint for it.

A word that a wish may hold as well is left out on purpose: `rust` is a colour, `code` and `errors` are what a readable
theme is for, and `fix` is said of colours.

Stdlib only; this leaf imports no catalog or router.
"""
from __future__ import annotations

import re
import unicodedata

# Building, reviewing, repairing or translating something.
_WORK_WORDS = frozenset(
    {
        "api", "broke", "broken", "bug", "bugs", "codebase", "component", "crash", "crashed", "crashes", "crashing", "css",
        "debug", "debugging", "docs", "documentation", "emulator", "failed", "failing", "fails", "implement", "implementing",
        "issue", "patch", "picker", "pr", "process", "prop", "props", "react", "readme", "refactor", "repo", "repository",
        "review", "switcher", "tests", "toggle", "translate", "translation", "website",
    }
)
_WORK_PHRASES = ("design system", "pull request")
_SOURCE_FILE = re.compile(r"\w\.(?:css|js|jsx|md|py|rs|toml|ts|tsx|yaml|yml)$")
# Korean words are matched as stems, as particles and endings follow them.
_KOREAN_WORK_STEMS = ("구현", "디버그", "디버깅", "리뷰", "버그", "번역", "실행", "컴포넌트", "테스트", "프로세스")

# Other programs with a look of their own. `kitty` and `warp` are words of a mood too, so they need a neighbour.
_OTHER_TERMINALS = frozenset(
    {
        "alacritty", "ghostty", "iterm", "iterm2", "jetbrains", "konsole", "neovim", "nvim", "powershell", "terminal.app",
        "tmux", "vim", "vscode", "wezterm", "xterm", "아이텀",
    }
)
_OTHER_TERMINAL_PHRASES = (
    "for kitty", "for warp", "gnome terminal", "in kitty", "in warp", "kitty terminal", "vs code", "warp terminal",
    "windows terminal",
)

_KOREAN_MAKING_STEMS = ("깔아", "꾸며", "꾸미", "넣어", "만들", "바꾸", "바꿔", "변경", "설정", "써", "적용", "하고", "해")


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFC", text).casefold()
    return [word for raw in folded.split() if (word := raw.strip(",.!?;:()[]{}\"'`"))]


def _says(words: list[str], phrases: tuple[str, ...]) -> bool:
    text = f" {' '.join(words)} "
    return any(f" {phrase} " in text for phrase in phrases)


def terminal_theme_other_sense(text: str) -> bool:
    """The message is about code, a repair, a translation or another program's look."""
    words = _words(text)
    if not _WORK_WORDS.isdisjoint(words) or _says(words, _WORK_PHRASES):
        return True
    if any(word.startswith(_KOREAN_WORK_STEMS) or _SOURCE_FILE.search(word) for word in words):
        return True
    # "bring my iTerm colours to omher" is a wish for omher
    if any(word.startswith("omher") for word in words):
        return False
    return not _OTHER_TERMINALS.isdisjoint(words) or _says(words, _OTHER_TERMINAL_PHRASES)


def terminal_theme_korean_wish(text: str) -> bool:
    """A mood or a background for the terminal with a verb that makes it so. Korean puts the mood between the terminal
    and the verb, so no fixed phrase holds the wish: "터미널을 ... 느낌으로 만들어줘"."""
    words = _words(text)
    mood = "터미널을" in words and not {"느낌으로", "분위기로"}.isdisjoint(words)
    if not mood and not _says(words, ("터미널 배경을", "터미널 배경으로")):
        return False
    return any(word.startswith(_KOREAN_MAKING_STEMS) for word in words)


def terminal_theme_hint_phrases(text: str, phrases: list[str]) -> list[str]:
    return [] if terminal_theme_other_sense(text) else [phrase for phrase in phrases if phrase in text]
