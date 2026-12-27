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
        "api", "broke", "broken", "bug", "bugs", "codebase", "component", "config", "configurable", "crash", "crashed", "crashes", "crashing", "css",
        "debug", "debugging", "docs", "documentation", "emulator", "failed", "failing", "fails", "implement", "implementing",
        "issue", "job", "jobs", "json", "persist", "persistent", "persists", "plugin", "restart", "restarts", "startup", "stored",
        "patch", "picker", "pr", "process", "prop", "props", "react", "readme", "refactor", "repo", "repository",
        "review", "script", "scripts", "switcher", "tests", "toggle", "translate", "translation", "website",
    }
)
_WORK_PHRASES = (
    "a setting", "by default", "change the default", "design system", "every new", "make sure", "new tab", "new tabs", "preview pane",
    "pull request", "set the default", "settings page", "when idle",
)
_SOURCE_FILE = re.compile(r"\w\.(?:css|js|jsx|md|py|rs|toml|ts|tsx|yaml|yml)$")
_LATIN_START = re.compile("([a-z]+)[가-힣]")
# Korean words are matched as stems, as particles and endings follow them.
_KOREAN_WORK_STEMS = (
    "구현", "기능", "디버그", "디버깅", "라이브러리", "렌더링", "로그", "로깅", "로직", "리뷰", "리팩", "문서", "버그", "번역",
    "변수", "보고서", "사용자", "상수", "스크린샷", "스크립트", "실행", "아이콘", "에러", "오류", "옵션", "이슈", "자료", "지원", "출력", "컴포넌트", "테스트", "토글",
    "파싱", "프로세스", "플러그인", "하드코딩", "함수",
)

# Other programs with a look of their own. `kitty` and `warp` are words of a mood too, so they need a neighbour.
_OTHER_TERMINALS = frozenset(
    {
        "alacritty", "android", "electron", "emacs", "ghostty", "intellij", "ipad", "iphone", "iterm", "iterm2", "jetbrains",
        "konsole", "neovim", "nvim", "powershell", "sublime", "terminal.app", "tmux", "vim", "vscode", "wezterm", "xterm",
        "zed", "아이텀",
    }
)
_OTHER_TERMINAL_PHRASES = (
    "for cursor", "for kitty", "for warp", "gnome terminal", "in cursor", "in kitty", "in warp", "kitty terminal", "vs code", "warp terminal",
    "windows terminal",
)

# An app is one that somebody builds, unless the message names omher.
_APPS = frozenset({"app", "apps", "extension", "product", "앱", "앱에", "앱에서", "앱은", "앱을", "앱의", "제품", "제품의"})
# "in our dashboard": whatever follows, it is the person's own product.
_IN_OUR_PRODUCT = ("for our", "in our", "of our", "on our")
_KOREAN_OWN_PRODUCTS = ("대시보드", "서비스", "웹앱", "저희", "프로젝트")
_KOREAN_DEVICES = ("맥용", "아이패드", "아이폰", "안드로이드", "윈도우")

# The look as a noun. "terminal theme migration" and "omher theme list" are about a migration and a command: another noun
# after it takes its place as the thing that is asked for. Which nouns those are has no end, so the words that may follow
# are listed instead: more of the look, and the closed class of words that begin a new part of the sentence.
_LOOKS = (
    ("omher", "theme"), ("terminal", "theme"), ("terminal", "background"), ("terminal", "wallpaper"),
    ("terminal", "colour", "scheme"), ("terminal", "color", "scheme"), ("theme", "my", "terminal"), ("theme", "for", "my", "terminal"),
)
_MORE_LOOK = frozenset(
    {"color", "colors", "colour", "colours", "gradient", "image", "photo", "picture", "theme", "wallpaper"}
)
_NEW_PART = frozenset(
    {
        "a", "again", "all", "also", "an", "and", "any", "as", "at", "back", "based", "be", "because", "but", "by", "called", "can",
        "for", "from", "i", "if", "in", "inspired", "instead", "into", "is", "it", "just", "like", "looking", "more", "my",
        "named", "now", "of", "on", "or", "out", "please", "pls", "plz", "so", "than", "thanks", "that", "the", "then", "this", "to",
        "too", "using", "very",
        "when", "where", "which", "while", "with", "without", "you",
    }
)
# "make my terminal theme darker": the word after it is what the look becomes. With "the" it may be work as well, as in
# "make the terminal theme load faster", so there it has to be a word for how a look is.
_BECOMES = frozenset({"keep", "make", "turn"})
_ANY = frozenset({"our", "the", "this"})
_HOW_IT_LOOKS = frozenset(
    {
        "beige", "black", "blue", "bright", "brighter", "brown", "calm", "calmer", "cosier", "cosy", "cozier", "cozy", "dark",
        "darker", "dim", "dimmer", "gray", "green", "grey", "light", "lighter", "minimal", "moody", "muted", "navy", "neon",
        "orange", "pastel", "pink", "prettier", "pretty", "purple", "readable", "red", "retro", "soft", "softer", "teal",
        "transparent", "vivid", "warm", "warmer", "white", "yellow",
    }
)

# A theme that has a name of its own may stand after the look: "apply the terminal theme dracula".
_THEME_NAMES = frozenset(
    {
        "ayu", "catppuccin", "dracula", "everforest", "github", "gruvbox", "kanagawa", "monokai", "nightfox", "nord",
        "palenight", "solarized", "tokyo",
    }
)
_MAKING_WORDS = frozenset({"apply", "change", "give", "make", "put", "set", "switch", "turn", "use"})

# What a terminal's look is made of, and how it may feel; also as the end of a word ("글자색", "파스텔톤으로").
_KOREAN_LOOKS = (
    "감성", "검은", "검정", "그라데이션", "그라디언트", "까맣", "네온", "눈부", "느낌", "다크", "따뜻", "레트로", "멋있", "멋지",
    "모던", "무드", "밋밋", "바탕", "밝", "배경", "분위기", "블러", "비치", "뿌옇", "산뜻", "선명", "스킨", "심플", "아늑", "어두", "어둡", "예쁘", "은은",
    "이쁘", "차분", "초록", "촌스", "칙칙", "컬러", "테마", "톤", "투명", "파란", "파랗", "포근", "하얀", "하얗", "핑크", "화사", "흐리",
)
# Whole words, as each begins another one: "장애에 대비해줘".
_KOREAN_LOOK_WORDS = frozenset({"대비", "대비를", "옷", "옷을"})
_COLOUR = re.compile("(?<![검모물수탐])색")  # not 검색, 모색, 물색, 수색, 탐색
# A picture is part of a look only once something says that it goes behind the text: "터미널 이미지 만들어줘" asks for a
# picture of a terminal.
_KOREAN_PICTURES = ("그림", "사진", "월페이퍼", "이미지")
_KOREAN_MAKING_STEMS = (
    "고르", "골라", "교체", "깔", "꺼", "꾸며", "꾸미", "꾸밀", "내고", "낮춰", "낮추", "넣", "높여", "높이", "만들", "맞춰", "바꾸", "바꿀",
    "바꿔", "바뀌", "변경", "빼", "설정", "써", "없애", "올려", "입혀", "적용", "조절", "조정", "주고", "죽여", "줄여", "지워", "추가",
    "추천", "켜", "하", "할", "해",
)
# Small words that say nothing of what is asked for, and the ends of a polite or a hesitating request.
_KOREAN_FILLERS = frozenset({"걍", "그냥", "다시", "더", "덜", "살짝", "살짝만", "새로", "제발", "조금", "조금만", "좀", "뭐", "하나", "한번", "효과"})
_KOREAN_REQUEST_ENDS = (
    "가능", "가자", "부탁", "수", "싶", "어때", "없나", "없을까", "원하", "원해", "있", "좋겠", "주", "줄", "줘", "ㄱ",
    "\u1100",  # ㄱ in the router's letters
)
# Where a request ends when its reason follows: "겨울 분위기로 해줘 눈도 왔으니까".
_KOREAN_ASKED = ("봐", "주라", "주세요", "줄래", "줘", "줘요")
# The end of a reason or of a first step. What is changed was named before it: "배경 밋밋한데 바꿔줘".
_KOREAN_CLAUSE_ENDS = ("니까", "데", "서")
# "원래대로 돌려줘" takes a look back; "서버 돌려줘" runs one.
_KOREAN_BACK_STEMS = ("기본", "되돌", "방금", "아까", "예전", "원래", "이전", "처음")
# "터미널 색상을 파일로 바꿔줘" makes a file: a word with -로 that is no look.
_KOREAN_CODE_STEMS = ("값", "작업", "코드", "파일")
_KOREAN_TERMINAL = re.compile("터미널(?:[을에의도은이]|배경.*|색.*|테마.*)?$")
_KOREAN_VENUES = ("맛집", "빵집", "숙소", "술집", "식당", "카페", "호텔")  # to go to, near a bus terminal
_OTHER_PLACES = ("공항", "버스", "여객", "웹", "화물")  # also as the end of a word: "고속버스 터미널"


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFC", text).casefold()
    return [word for raw in folded.split() if (word := raw.strip(",.!?;:()[]{}\"'`"))]


def _says(words: list[str], phrases: tuple[str, ...]) -> bool:
    text = f" {' '.join(words)} "
    return any(f" {phrase} " in text for phrase in phrases)


def _look_is_asked_for(text: str) -> bool:
    """Whether a named look stands for itself somewhere, not as the first part of another noun; true without a name."""
    raw = unicodedata.normalize("NFC", text).casefold().split()
    bare = [word.strip(",.!?;:()[]{}\"'`") for word in raw]
    named = False
    for look in _LOOKS:
        for start in range(len(bare) - len(look) + 1):
            if tuple(bare[start : start + len(look)]) != look:
                continue
            named, end = True, start + len(look)
            while end < len(bare) and bare[end] in _MORE_LOOK and raw[end - 1] == bare[end - 1]:
                end += 1
            ends_here = end == len(bare) or raw[end - 1] != bare[end - 1]
            if ends_here or not bare[end].isascii() or bare[end] in _NEW_PART | _THEME_NAMES:
                return True
            # "theme my terminal purple", but not "theme my terminal ui"
            if look[0] == "theme" and bare[end] in _HOW_IT_LOOKS:
                return True
            if start > 1 and bare[start - 2] in _BECOMES:
                # `omher theme` is a command too, with words of its own: "make my omher theme command faster"
                ends_next = end + 1 == len(bare) or bare[end + 1] in _NEW_PART
                if bare[start - 1] == "my" and (look[0] != "omher" or ends_next):
                    return True
                if bare[start - 1] in _ANY and not _HOW_IT_LOOKS.isdisjoint(bare[end : end + 2]):
                    return True
    return not named


def _is_korean_look(word: str) -> bool:
    return any(look in word for look in _KOREAN_LOOKS) or bool(_COLOUR.search(word)) or word in _KOREAN_LOOK_WORDS or word.startswith("터미널")


def _korean_makes_another_thing(words: list[str]) -> bool:
    """"터미널 배경 작업 일정을 바꿔줘": the object right before the making verb is not the look. Only a place ("앱에") may
    stand between the two."""
    objects = [at for at, word in enumerate(words) if len(word) > 1 and word.endswith(("을", "를"))]
    if not objects or any(_is_korean_look(words[at]) or words[at].startswith(_KOREAN_PICTURES) for at in objects):
        return False
    after = objects[-1] + 1
    while after < len(words) and words[after].endswith("에"):
        after += 1
    return after < len(words) and words[after].startswith(_KOREAN_MAKING_STEMS)


def _is_for_another_product(words: list[str]) -> bool:
    """"make a terminal theme for Zed", "우리 앱 터미널 배경", "아이폰용 터미널 배경화면"."""
    if _says(words, _IN_OUR_PRODUCT):
        return True
    terminal = next((at for at, word in enumerate(words) if word.startswith("터미널")), 0)
    # "프로젝트 할 때": while the person works
    if any(word.startswith(_KOREAN_OWN_PRODUCTS) and not after.startswith("할") for word, after in zip(words[:terminal], words[1:])):
        return True
    for word in words:
        if word in _APPS or word in {"맥", "맥의"}:
            return True
        latin = _LATIN_START.match(word)
        if word.startswith(_KOREAN_DEVICES) or (latin and (latin[1] in _OTHER_TERMINALS or word[latin.end(1) :] == "용")):
            return True
    return False


def terminal_theme_other_sense(text: str) -> bool:
    """The message is about code, a repair, a translation, another program's look, or a thing named after a look."""
    words = _words(text)
    if not _look_is_asked_for(text) or _korean_makes_another_thing(words):
        return True
    # "터미널 배경에서 서버 돌려줘": a place to run something
    if any("배경에서" in word for word in words):
        return True
    # "버스 터미널 분위기 어때": a building
    if any(word.endswith(_OTHER_PLACES) and after.startswith("터미널") for word, after in zip(words, words[1:])):
        return True
    # "터미널 분위기 카페 추천해줘": a place to find; "카페 분위기로" is a mood
    if any(word.startswith(_KOREAN_VENUES) and after.startswith(("추천", "찾", "알려")) for word, after in zip(words, words[1:])):
        return True
    if not _WORK_WORDS.isdisjoint(words) or _says(words, _WORK_PHRASES):
        return True
    if any(word.startswith(_KOREAN_WORK_STEMS) or _SOURCE_FILE.search(word) for word in words):
        return True
    # "터미널 앱 소개 글 분위기를 바꿔줘": the mood of a text
    if any(word in {"글", "글을", "글의", "글은"} for word in words):
        return True
    # "배경색을 바꿀 수 있게 해줘" is a feature; "잘 보일 수 있게" is how the look should be
    if any(two == ("수", "있게") and not can.startswith(("보", "볼", "읽")) for can, two in zip(words, zip(words[1:], words[2:]))):
        return True
    # "README에", "PR을": a work word with a Korean particle
    if any((said := _LATIN_START.match(word)) and said[1] in _WORK_WORDS for word in words):
        return True
    # "bring my iTerm colours to omher" is a wish for omher
    if any(word.startswith(("omher", "오므허")) for word in words):
        return False
    if _is_for_another_product(words):
        return True
    return not _OTHER_TERMINALS.isdisjoint(words) or _says(words, _OTHER_TERMINAL_PHRASES)


def terminal_theme_korean_wish(text: str) -> bool:
    """A wish for the terminal's look in everyday Korean, with or without particles and a verb: "터미널 테마 좀 따뜻하게
    바꿔줘", "터미널 색 좀 어둡게". The message names the terminal and a look, and what stands right before the verb, or at
    the end without one, is the look, or how or into what it changes."""
    if terminal_theme_other_sense(text):
        return False
    words = [word for word in _words(text) if word not in _KOREAN_FILLERS]
    terminal = next((word for word in words if _KOREAN_TERMINAL.match(word)), None)
    if terminal is None:
        return False
    asked = [at for at, word in enumerate(words) if word.endswith(_KOREAN_ASKED)]
    if asked:
        words = words[: asked[-1] + 1]
    while len(words) > 1 and words[-1].startswith(_KOREAN_REQUEST_ENDS):
        words.pop()
    if len(words) > 2 and words[-1].startswith(("돌려", "되돌")) and words[-2].startswith(_KOREAN_BACK_STEMS):
        return True
    # to dress it up is a look by itself
    dresses = words[-1].startswith("꾸")
    if dresses and len(words) > 1 and words[-2] == terminal:
        return True
    looks = dresses or any(_is_korean_look(word) for word in words if word != terminal) or terminal[3:4] in {"배", "색", "테"}
    # a picture goes behind the text: "터미널에 사진 깔아줘", "바다 사진으로 해줘", but "이미지로 만들어줘" makes a picture
    pictures = [word for word in words if word.startswith(_KOREAN_PICTURES)]
    behind = terminal == "터미널에" or "뒤에" in words or (any(word.endswith("로") for word in pictures) and not words[-1].startswith("만들"))
    if not looks and not (pictures and behind):
        return False
    writes = words[-1].startswith("써")  # "use", and "write" as well
    adds = words[-1].startswith("추가")  # a photo is added to a look, a dark mode to a program
    if words[-1].startswith(_KOREAN_MAKING_STEMS) and not _is_korean_look(words[-1]):
        words.pop()
    if not words or words[-1].startswith(_KOREAN_CODE_STEMS):
        return False
    last = words[-1]
    if adds and last.endswith("모드"):
        return False
    if _is_korean_look(last) or last.startswith(_KOREAN_PICTURES):
        return True
    objects = [word for word in words if len(word) > 1 and word.endswith(("을", "를"))]
    if objects and not any(_is_korean_look(word) or word.startswith(_KOREAN_PICTURES) for word in objects):
        return False
    if not writes and (last.endswith(_KOREAN_CLAUSE_ENDS) or last in {"거", "걸"}):
        return True
    return last.endswith(("게", "로", "처럼")) and not last.endswith("되게")


def _english_wish(text: str) -> bool:
    """A making verb and then the look; "run this in the terminal background and make a report" makes something else."""
    words = _words(text)
    first = next((at for at, word in enumerate(words) if word in _MAKING_WORDS), len(words))
    return _says(words[first:], tuple(" ".join(look) for look in _LOOKS))


def terminal_theme_hint_phrases(text: str, phrases: list[str]) -> list[str]:
    if terminal_theme_other_sense(text):
        return []
    said = [phrase for phrase in phrases if phrase in text]
    return said or (["terminal theme"] if _english_wish(text) or terminal_theme_korean_wish(text) else [])
