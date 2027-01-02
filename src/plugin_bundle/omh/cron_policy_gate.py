"""OMH cron policy gate for model-initiated ``cronjob_manage`` calls.

Enforces explicit attended user intent with context-bound provenance and
effective post-edit schedule bounds (finite ``repeat.times`` and minimum
cooldown interval) on real ``cronjob_manage`` ``create``, ``update``, and
``resume`` actions — both direct and through the ``tool_call`` bridge —
while preserving Hermes' own ``cronjob_consent.py`` approval cards.

Standalone-bundle safe: zero module-level ``omh.*`` imports and zero third-party
dependencies (pure Python 3.11+ stdlib).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import datetime as _dt
import json
import math
from pathlib import Path
import re
from typing import Any, Final
import unicodedata

from . import jev_consent, runtime_paths, turn_truth
from .hooks import session_attendance

CRON_TOOL_NAMES: Final[frozenset[str]] = frozenset({"cronjob_manage", "cronjob"})
GATED_ACTIONS: Final[frozenset[str]] = frozenset({"create", "update", "resume"})
ALLOWLIST_FILENAME: Final[str] = "cron-allowlist.json"

DEFAULT_MAX_AGENT_REPEAT: Final[int] = 20
DEFAULT_MAX_SCRIPT_REPEAT: Final[int] = 200
DEFAULT_MIN_AGENT_INTERVAL_MINUTES: Final[float] = 30.0
DEFAULT_MIN_SCRIPT_INTERVAL_MINUTES: Final[float] = 10.0
DEFAULT_MAX_AGENT_RUNS_PER_DAY: Final[float] = 48.0
DEFAULT_MAX_SCRIPT_RUNS_PER_DAY: Final[float] = 144.0

_JOBS_JSON_MAX_BYTES: Final[int] = 8 * 1024 * 1024
_ALLOWLIST_MAX_BYTES: Final[int] = 512 * 1024

_UNATTENDED_SOURCES: Final[frozenset[str]] = frozenset(
    {"cron", "subagent", "webhook", "msgraph_webhook", "api", "api_server", "kanban", "oneshot", "single_query"}
)

_REPEAT_UNBOUNDED_WORDS: Final[frozenset[str]] = frozenset(
    {"forever", "infinite", "infinity", "unlimited", "indefinite", "none", "null", "always", "unbounded"}
)
_REPEAT_ONCE_WORDS: Final[frozenset[str]] = frozenset({"once", "one", "single"})

_DURATION_PART_RE: Final[re.Pattern[str]] = re.compile(
    r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|wks?|w)\b",
    re.IGNORECASE,
)
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?)?")

_CRON_MACROS: Final[dict[str, str]] = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}

_MONTH_NAMES: Final[dict[str, int]] = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DOW_NAMES: Final[dict[str, int]] = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

# The reply pointer the Hermes gateway prepends (gateway/inbound_reply_context.py), under an
# optional Discord routing note. It ends at the last '"]' before a blank line.
_HOST_REPLY_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:\[Triggering message id:[^\n]*\]\n\n)?\[Replying to"
    r"(?: your previous message| an earlier scheduled cron delivery \(a past report, not a new instruction: "
    r"act on it only if the message below asks\))?: \""
)
_HOST_REPLY_END: Final[str] = '"]\n\n'

# A run count the person names. "the last 100 runs" and "from 80 runs" are history, not a limit.
_NAMED_COUNT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!last )(?<!past )(?<!previous )(?<!from )\b(\d{1,6})\s*(?:runs?|times|execu[c\u00e7][o\u00f5]es|rodadas|vezes)\b"
    r"|\brepeat(?:\.times)?\s*(?:=|:|to)?\s*(\d{1,6})\b",
    re.IGNORECASE,
)
# The whole message is a count ("110 runs at least", "raise it to 150 runs"): an answer to a
# delivery that names no schedule word. Anything else in the message fails the full match.
_COUNT_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:yes|ok|okay|sim|please|pls|por\s+favor)\b[\s,]*)*"
    r"(?:(?:raise|set|bump|increase|extend|update|change|make|put|give|allow|cap|limit|aumenta|sobe|coloca|bota|muda)\b"
    r"(?:\s+(?:it|this|that|the|its|job|cron|cronjob|limit|cap|repeat|o|limite|[0-9a-f]{12})\b)*"
    r"\s*(?:\b(?:to|at|pra|para)\b)?\s*)?"
    r"(?:(?:at\s+least|minimum(?:\s+of)?|up\s+to|pelo\s+menos|no\s+m[i\u00ed]nimo)\s+)?"
    r"\d{1,6}\s*(?:runs?|times|execu[c\u00e7][o\u00f5]es|rodadas|vezes)"
    r"(?:[\s,]+(?:at\s+least|minimum|total|or\s+more|pelo\s+menos|no\s+m[i\u00ed]nimo|please|pls|thanks|por\s+favor)\b)*"
    r"\s*[.!]*",
    re.IGNORECASE,
)

_FENCED_CODE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?(?:^[ \t]*\1|\Z)", re.MULTILINE | re.DOTALL)
_BLOCKQUOTE_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*>.*$", re.MULTILINE)
_INLINE_QUOTED_RE: Final[re.Pattern[str]] = re.compile(
    r'"[^"\n]+"|\u201c[^\u201d\n]+\u201d|`[^`\n]+`|(?<![A-Za-z0-9\u00c0-\u024f])\'[^\'\n]+\'(?![A-Za-z0-9\u00c0-\u024f])'
    r"|(?<![A-Za-z0-9\u00c0-\u024f])\u2018[^\u2019\n]+\u2019(?![A-Za-z0-9\u00c0-\u024f])"
)

_RELAY_OR_FORWARD_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"\b(?:begin\s+forwarded|forwarded\s+message|forwarded\s+from|relayed\s+from|forwarding\s+this)\b"
    r"|-{3,}\s*forwarded\b"
    r"|\[(?:forwarded|quoted\s+message|replying\s+to|relay|handover|kanban|cron)\b"
    r"|\b(?:kanban_wake|cron_wake)\b"
    r"|\b(?:someone|they|he|she)\s+(?:asked|said|wrote|told\s+me)\b"
    r"|\b(?:docs?|readme|guide|manual|instructions?|ticket|page|log|output)\s+(?:say|says|said|reads?|states?)\b"
    r"|^\s*(?:from|sent|forwarded)\s*:"
    r")",
    re.IGNORECASE | re.MULTILINE,
)

_WITHDRAWAL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"never\s*mind|scratch\s+that|changed\s+my\s+mind|belay\s+that|call\s+it\s+off"
    r"|actually,?\s+no|don['\u2019]?t\s+bother|forget\s+(?:it|that|about\s+(?:it|that|the\s+cron|scheduling))"
    r"|withdraw\w*|hold\s+off|cancel\s+(?:that|it|the\s+cron|the\s+schedule)"
    r"|deixa\s+pra\s+l[a\u00e1]|esquece|desisto|cancela\s+(?:isso|esse|o\s+cron)"
    r")\b",
    re.IGNORECASE,
)

_DEFERRED_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:(?:only\s+)?(?:after|once|when|if|until|unless|before)\s+(?:i|we)\s+(?:\w+\s+){0,2}?"
    r"(?:confirm|approve|say|agree|ok|okay|review|check|decide|ask|tell|request|authori[sz])\w*"
    r"|(?:s[o\u00f3]\s+)?(?:depois|quando|se|at[e\u00e9]|antes)\s+(?:que\s+|de\s+)?eu\s+(?:confirm|aprov|disser|revis|decid|pedir|pe[c\u00e7]|mandar|autoriz)\w*)",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[.!?;\n]|,?\s+\b(?:and|then|depois)\b\s+", re.IGNORECASE)

_SCHED_OBJECT_PATTERN: Final[str] = (
    r"(?:cron(?:job)?s?|schedules?|reminders?|watchers?|timers?|recurring\s+jobs?"
    r"|periodic\s+(?:jobs?|checks?|tasks?)|scheduled\s+(?:jobs?|tasks?|runs?)"
    r"|(?:daily|hourly|weekly|nightly)\s+(?:jobs?|checks?|tasks?)"
    r"|agendamentos?|lembretes?|rotinas?)"
)

# A condition on the ask itself defers it; a condition inside the job ("that alerts me if ...") does not.
_CONDITIONAL_ASK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[.!?;\n])\s*(?:only\s+)?(?:if|unless|caso|se)\b[^.!?;\n]*?,\s*(?:(?:please|then|por\s+favor)\s+)?"
    r"(?:create|add|set|schedule|make|start|resume|update|cri|agend)\w*"
    r"|\b" + _SCHED_OBJECT_PATTERN + r"(?:\s+jobs?)?\s+(?:only\s+)?(?:if|unless|caso|se)\b",
    re.IGNORECASE,
)

_NEGATED_SCHED_RE: Final[re.Pattern[str]] = re.compile(
    (
        r"(?:"
        r"\b(?:don['\u2019]?t|do\s+not|never|stop|avoid|skip|refuse\s+to|no\s+need\s+to|not\s+to|without|n[\u00e3a]o|sem|nunca)\b"
        r"(?:\s+\w+){0,4}\s+"
        r"(?:creat\w*|add\w*|set\w*|schedul\w*|mak\w*|start\w*|run\w*|updat\w*|chang\w*|edit\w*|reschedul\w*"
        r"|modif\w*|resum\w*|unpaus\w*|enabl\w*|re-?enabl\w*|restart\w*|remind\w*"
        r"|cri\w*|agend\w*|atualiz\w*|alter\w*|mud\w*|retom\w*|reativ\w*|despaus\w*"
        r"|"
        + _SCHED_OBJECT_PATTERN
        + r")"
        r"|\b(?:no|not\s+a|zero|without|sem)\s+(?:more\s+|new\s+|any\s+)?"
        + _SCHED_OBJECT_PATTERN
        + r"|\b(?:don['\u2019]?t|do\s+not|n[\u00e3a]o)\s+(?:do\s+(?:that|it)|fa[\u00e7c]a\s+isso)\b"
        r")"
    ),
    re.IGNORECASE,
)

_QUESTION_ABOUT_SCHED_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:why\s+(?:did|would|does|is|are)|did\s+(?:you|it|hermes)|what\s+(?:did|does|is|are)|is\s+there|are\s+there|how\s+does)\b",
    re.IGNORECASE,
)

# A keyword is not consent: every intent pattern needs its verb where a request puts it.
_ASK: Final[str] = (
    r"(?:^|[.!?;:\n,]|\b(?:please|pls|can\s+you|could\s+you|would\s+you|will\s+you|let['\u2019]?s|go\s+ahead\s+and"
    r"|i\s+(?:want|need)\s+(?:you\s+)?to|i(?:['\u2019]d|\s+would)\s+like\s+(?:you\s+)?to|and|then"
    r"|por\s+favor|pode(?:ria)?|quero\s+que\s+voc[e\u00ea]|vamos)\b)"
    r"\s*(?:(?:please|also|then|just|now|ok|yes|por\s+favor)\b[\s,]*)*"
)
_RECURRENCE: Final[str] = (
    r"(?:every\s+(?:\d+\s*)?(?:m|mins?|minutes?|h|hrs?|hours?|d|days?|weeks?|morning|evening|night|weekday"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|daily\b|hourly\b|weekly\b"
    r"|a\s+cada\s+\d+|tod[oa]s?\s+(?:os\s+|as\s+)?(?:dias?|semanas?|horas?|manh[a\u00e3]s?)\b)"
)
_RECURRING_VERB: Final[str] = (
    r"(?:run|check|send|ping|post|fetch|scan|monitor|watch|summari[sz]e|report|notify|tell|email|review|sync"
    r"|back\s*up|poll|look|refresh|rode|rod[ae]r|verifi(?:que|car)|cheque|checar|mand[ae]r?|envi(?:e|ar)|avis[ae]r?)\b"
)

_CREATE_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    _ASK
    + r"(?:"
    + r"(?:create|add|set\s*up|set|make|start|cri(?:e|a|ar)|adicion(?:e|a|ar)|config(?:ure|ura|urar))\b"
    + r"(?:\s+[\w'-]+){0,3}?\s+" + _SCHED_OBJECT_PATTERN + r"\b"
    + r"|schedule\s+(?:a|an|the|this|that|these|it|me|one|another|daily|hourly|weekly)\b"
    + r"|remind\s+me\b|me\s+lembr(?:e|a|ar)\b|agend(?:e|a|ar)\b"
    + r"|" + _RECURRING_VERB + r"[^.!?\n]{0,80}?\b" + _RECURRENCE
    + r"|" + _RECURRENCE + r"[^.!?\n]{0,20}?,\s*(?:please\s+)?" + _RECURRING_VERB
    + r")",
    re.IGNORECASE,
)

_UPDATE_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    _ASK
    + r"(?:update|change|edit|reschedule|modify|adjust|tune|slow\s+down|speed\s+up|cap|limit|set|make|move"
    + r"|atualiz(?:e|a|ar)|alter(?:e|a|ar)|mud(?:e|a|ar)|reagend(?:e|a|ar)|ajust(?:e|a|ar))\b",
    re.IGNORECASE,
)

_RESUME_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    _ASK
    + r"(?:resume|unpause|re-?enable|enable|turn\s+(?:\w+\s+){0,3}back\s+on|restart|reactivate"
    + r"|retom(?:e|a|ar)|reativ(?:e|a|ar)|despaus(?:e|a|ar)|lig(?:ue|a|ar)\s+de\s+volta)\b",
    re.IGNORECASE,
)

_SCHED_CONTEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"cron\w*|schedul\w*|reminder\w*|job\w*|watcher\w*|repeat\w*|interval\w*|daily|hourly|weekly|every\s+\d+"
    r"|agendamento\w*|lembrete\w*|rotina\w*|a\s+cada\s+\d+|vezes"
    r")\b",
    re.IGNORECASE,
)


# These scripts do not use the word boundaries of the English and Portuguese
# patterns. Accept one direct request, with a time or schedule object and the
# verb of this action. A schedule noun on its own is never permission.
_CJK_SCRIPT = re.compile(r"[가-힣ぁ-ヿ一-鿿]")
_CJK_REFUSAL = re.compile(
    r"취소|철회|보류|그만|아니|됐어|말고|말아|지\s*마|하지\s*말|안\s*해|필요\s*없|"
    r"만약|면(?:서|\s|$|,)|승인|동의|확인한\s*후|나중에\s*결정|예시|예제|설명|방법|인용|전달받|번역|어떻게|라고\s*(?:말|했|써)|"
    r"허락|허가|허용|때(?:만|까지)|(?:뒤|후|다음)에만|기다렸다가|"
    r"(?:문장|문구|표현|요청|내용)(?:을|를|은|는)?[^.!?\n]{0,32}(?:바꿔|옮겨|적어|써|요약|읽어|붙여|복사)|"
    r"(?:어|말|언어)로\s*(?:바꿔|옮겨|써|적어|표현)|그대로\s*(?:적어|써|인용|복사)|"
    r"やめ|取り消|取消|しない|不要|いらない|待って|後で決|もし|なら|たら|場合|承認|確認後|"
    r"例文|引用|転送|翻訳|方法|どうやって|"
    r"别|別|不|无需|無需|撤销|撤銷|算了|先等等|等我|如果|假如|只有|除非|确认后|確認後|"
    r"示例|举例|舉例|转发|轉發|翻译|翻譯|他说|他說|她说|她說|怎么|怎麼|吗|嗎|什么意思|什麼意思"
)
_KO_OBJECT = r"(?:알림|리마인더|크론(?:\s*작업)?|예약(?:된)?\s*작업|(?:매일|매주|매시간|마다).{0,32}예약|스케줄)"
_KO_TIME = r"(?:매일|매주|매시간|마다|(?:시간|분|일)\s*(?:뒤|후)에?|\d+\s*시(?:\s*\d+\s*분)?에|\d{1,2}:\d{2}에)"
_KO_DO = r"(?:줘(?:요)?|주세요|주십시오|라)"
_JA_OBJECT = r"(?:リマインダー?|アラーム|通知|スケジュール|定期ジョブ)"
_ZH_OBJECT = r"(?:提醒|定时任务|定時任務|闹钟|鬧鐘)"
_ZH_TIME = r"(?:今[晚天早]|明[早晚天日]|后天|後天|每天|每日|每周|每週|每隔|[0-9零一二两兩三四五六七八九十半]+(?:点|點|分钟后|分鐘後|个?小时后|個?小時後|:\d\d))"
_ZH_ASK = r"(?:请|請)?(?:帮我|幫我)?"
_CJK_INTENT = {
    "create": re.compile(
        rf".*{_KO_OBJECT}(?:을|를)?\s*(?:(?:설정|등록|추가|생성)해|맞춰)\s*{_KO_DO}"
        rf"|.*{_KO_TIME}\s*(?:.{{1,96}}(?:라고|도록)\s*)?알려\s*{_KO_DO}"
        rf"|.*{_KO_TIME}.{{0,96}}(?:리마인드해|알림\s*(?:설정)?해)\s*{_KO_DO}"
        rf"|.*(?:매일|매주|매시간|마다).{{0,96}}보내\s*{_KO_DO}"
        rf"|.*{_JA_OBJECT}を(?:設定|作成|登録|追加|セット)して(?:ください)?"
        r"|.*(?:明日|明朝|毎日|毎朝|毎週|時に|分後|時間後|\d:\d\dに).{0,96}リマインドして(?:ください)?"
        r"|.*(?:時に|分後に?|時間後に?|\d:\d\dに)(?:知らせて|通知して)(?:ください)?"
        rf"|{_ZH_ASK}在?(?:上午|下午|早上|晚上)?{_ZH_TIME}[0-9:一二三四五六七八九十点點時时分半上午下午早晚]{{0,16}}提醒我.{{0,96}}"
        rf"|{_ZH_ASK}提醒我.{{0,16}}{_ZH_TIME}.{{0,96}}"
        rf"|{_ZH_ASK}(?:设置|設置|创建|建立|新增).{{0,24}}{_ZH_OBJECT}"
    ),
    "update": re.compile(
        rf".*{_KO_OBJECT}(?:의)?\s*(?:시간|주기|시각|날짜)?(?:을|를)?\s*"
        rf"(?:[\d: 오전후매일내시분아침저녁]{{1,24}}(?:으)?로\s*)?(?:바꿔|변경해|수정해|옮겨)\s*{_KO_DO}"
        rf"|.*{_JA_OBJECT}(?:の(?:時間|時刻|間隔))?を(?:[\d:午前後毎日明時分朝夕半]{{1,20}}に)?(?:変更|更新|修正)して(?:ください)?"
        rf"|{_ZH_ASK}(?:把|将|將)?.{{0,18}}{_ZH_OBJECT}(?:的?时[间刻]|的?時間)?(?:改为|改為|改成|改到|调整到|調整到).{{1,32}}"
        rf"|{_ZH_ASK}(?:修改|更改|更新).{{0,18}}{_ZH_OBJECT}(?:时间|時間)?"
    ),
    "resume": re.compile(
        rf".*{_KO_OBJECT}(?:을|를)?\s*(?:(?:다시\s*)?재개해|다시\s*켜|재시작해|재활성화해)\s*{_KO_DO}"
        rf"|.*{_JA_OBJECT}を(?:再開|再有効化|再起動)して(?:ください)?"
        rf"|{_ZH_ASK}(?:恢复|恢復|重新启用|重新啟用|重启|重啟).{{0,20}}{_ZH_OBJECT}"
    ),
}


def _cjk_request(text: str, action: str) -> bool:
    pattern = _CJK_INTENT.get(action)
    clause = text.rstrip("。.!").strip()
    if not pattern or len(clause) > 240 or re.search(r"[?!。.;\n]|(?<!\d):", clause):
        return False
    if re.search(r"\b(?:if|unless|until|when|not|never|example|translate|caso|se)\b", clause, re.IGNORECASE):
        return False
    return pattern.fullmatch(clause) is not None


@dataclass(frozen=True)
class AllowlistEntry:
    """One allowlisted cron schedule exception from ``cron-allowlist.json``."""

    job_id: str = ""
    name: str = ""
    allow_unbounded: bool = True
    max_repeat: int | None = None
    min_interval_minutes: float | None = None
    reason: str = ""


@dataclass(frozen=True)
class ParsedSchedule:
    """Normalized schedule summary computed in pure Python."""

    kind: str  # "once" | "interval" | "cron"
    min_interval_minutes: float | None
    max_runs_per_day: float
    expr: str = ""


def _read_bounded_json(path: Path, max_bytes: int) -> tuple[object | None, bool, str]:
    """Read a JSON file without following symlinks and within ``max_bytes``."""
    try:
        if path.is_symlink():
            return None, True, "symlink_refused"
        if not path.exists():
            return None, False, ""
        with path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        return None, True, f"{type(exc).__name__}: {exc}"
    if len(raw) > max_bytes:
        return None, True, "file_too_large"
    try:
        return json.loads(raw.decode("utf-8-sig")), True, ""
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        return None, True, f"{type(exc).__name__}: {exc}"


def _parse_allowlist_item(raw: object) -> AllowlistEntry | None:
    if isinstance(raw, str):
        token = raw.strip()
        if not token:
            return None
        return AllowlistEntry(name=token, allow_unbounded=True)
    if not isinstance(raw, Mapping):
        return None
    if any(not isinstance(raw[key], str) for key in ("id", "job_id", "name") if key in raw):
        return None
    job_id = str(raw.get("id") or raw.get("job_id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not job_id and not name:
        return None
    max_repeat_raw = raw.get("max_repeat")
    max_repeat: int | None = None
    if max_repeat_raw is not None:
        if isinstance(max_repeat_raw, bool) or not isinstance(max_repeat_raw, int) or max_repeat_raw <= 0:
            return None
        max_repeat = max_repeat_raw
    allow_unbounded_raw = raw.get("allow_unbounded")
    if "allow_unbounded" not in raw:
        allow_unbounded = max_repeat is None
    elif isinstance(allow_unbounded_raw, bool):
        allow_unbounded = allow_unbounded_raw
    else:
        return None
    min_iv_raw = raw.get("min_interval_minutes")
    min_iv: float | None = None
    if min_iv_raw is not None:
        if isinstance(min_iv_raw, bool) or not isinstance(min_iv_raw, (int, float)) or min_iv_raw <= 0:
            return None
        try:
            min_iv = float(min_iv_raw)
        except OverflowError:
            return None
        if not math.isfinite(min_iv):
            return None
    reason = str(raw.get("reason") or "").strip()
    return AllowlistEntry(
        job_id=job_id,
        name=name,
        allow_unbounded=allow_unbounded,
        max_repeat=max_repeat,
        min_interval_minutes=min_iv,
        reason=reason,
    )


def load_allowlist(omh_home: Path) -> tuple[list[AllowlistEntry], bool, str]:
    """Load ``<omh_home>/cron-allowlist.json``. Returns ``(entries, present, error)``."""
    path = Path(omh_home) / ALLOWLIST_FILENAME
    data, present, err = _read_bounded_json(path, _ALLOWLIST_MAX_BYTES)
    if not present or err:
        return [], present, err
    items: object
    if isinstance(data, list):
        items = data
    elif isinstance(data, Mapping):
        for key in ("jobs", "allow", "allowlisted", "entries"):
            if key in data:
                items = data[key]
                break
        else:
            return [], True, "missing_jobs_list"
    else:
        return [], True, "invalid_allowlist_shape"
    if not isinstance(items, list):
        return [], True, "invalid_allowlist_jobs_type"
    entries: list[AllowlistEntry] = []
    for raw in items:
        parsed = _parse_allowlist_item(raw)
        if parsed is None:
            return [], True, "invalid_allowlist_entry"
        entries.append(parsed)
    return entries, True, ""


def find_allowlist_entry(
    entries: Sequence[AllowlistEntry],
    *,
    job_id: object = None,
    name: object = None,
) -> AllowlistEntry | None:
    """Match an allowlist entry by exact job ID or case-insensitive job name."""
    jid = str(job_id or "").strip()
    jname = str(name or "").strip().lower()
    for entry in entries:
        if jid and entry.job_id and entry.job_id == jid:
            return entry
    if jname:
        for entry in entries:
            # A matching title must never transfer an ID-bound exception to another job.
            if not entry.job_id and entry.name and entry.name.lower() == jname:
                return entry
    return None


def is_allowlisted(omh_home: Path, *, job_id: object = None, name: object = None) -> bool:
    """True when ``job_id`` or ``name`` has a valid entry in ``cron-allowlist.json``."""
    entries, _present, err = load_allowlist(omh_home)
    if err:
        return False
    return find_allowlist_entry(entries, job_id=job_id, name=name) is not None


def normalize_repeat_value(repeat: object) -> tuple[int | None, bool]:
    """Mirror Hermes ``normalize_repeat_value`` with explicit validity flag."""
    if repeat is None:
        return None, True
    if isinstance(repeat, bool):
        return None, False
    if isinstance(repeat, int):
        return (repeat if repeat > 0 else None), True
    if isinstance(repeat, float):
        if repeat != repeat or repeat in (float("inf"), float("-inf")):
            return None, False
        ival = int(repeat)
        if float(ival) != repeat:
            return None, False
        return (ival if ival > 0 else None), True
    if isinstance(repeat, str):
        token = repeat.strip().lower()
        if not token or token in _REPEAT_UNBOUNDED_WORDS:
            return None, True
        if token in _REPEAT_ONCE_WORDS:
            return 1, True
        try:
            ival = int(token)
        except ValueError:
            return None, False
        return (ival if ival > 0 else None), True
    return None, False


def _parse_duration_minutes(text: str) -> float | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    pos = 0
    total_minutes = 0.0
    matched_any = False
    for match in _DURATION_PART_RE.finditer(cleaned):
        gap = cleaned[pos:match.start()].strip(" ,and")
        if gap:
            return None
        value = float(match.group(1))
        unit = match.group(2).lower()
        if unit.startswith("s"):
            total_minutes += value / 60.0
        elif unit.startswith("m"):
            total_minutes += value
        elif unit.startswith("h"):
            total_minutes += value * 60.0
        elif unit.startswith("d"):
            total_minutes += value * 1440.0
        elif unit.startswith("w"):
            total_minutes += value * 10080.0
        else:
            return None
        pos = match.end()
        matched_any = True
    if not matched_any or cleaned[pos:].strip():
        return None
    return total_minutes if math.isfinite(total_minutes) and total_minutes > 0 else None


def _parse_cron_field(
    field: str,
    low: int,
    high: int,
    *,
    names: Mapping[str, int] | None = None,
    sunday_seven: bool = False,
) -> set[int] | None:
    out: set[int] = set()
    parts = [part.strip() for part in field.split(",")]
    if not parts or any(not part for part in parts):
        return None
    for part in parts:
        step = 1
        base = part
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdecimal():
                return None
            step = int(pieces[1])
            if step <= 0:
                return None
            base = pieces[0]
        if base == "*":
            start, end = low, high
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2:
                return None
            a = _parse_cron_atom(bounds[0], low, high, names=names, sunday_seven=sunday_seven)
            b = _parse_cron_atom(bounds[1], low, high, names=names, sunday_seven=sunday_seven)
            if a is None or b is None:
                return None
            if sunday_seven and bounds[1].strip() == "7" and a <= 6:
                for val in range(a, 7, step):
                    out.add(val)
                if (7 - a) % step == 0:
                    out.add(0)
                continue
            if a > b:
                return None
            start, end = a, b
        else:
            atom = _parse_cron_atom(base, low, high, names=names, sunday_seven=sunday_seven)
            if atom is None:
                return None
            if "/" in part:
                start, end = atom, high
            else:
                out.add(atom)
                continue
        for val in range(start, end + 1, step):
            out.add(0 if (sunday_seven and val == 7) else val)
    return out if out else None


def _parse_cron_atom(
    token: str,
    low: int,
    high: int,
    *,
    names: Mapping[str, int] | None = None,
    sunday_seven: bool = False,
) -> int | None:
    cleaned = token.strip().lower()
    if names and cleaned in names:
        return names[cleaned]
    if not cleaned.isdecimal():
        return None
    val = int(cleaned)
    if sunday_seven and val == 7:
        return 0
    if low <= val <= high:
        return val
    return None


def analyze_cron_expression(expr: str) -> tuple[float, float] | None:
    """Return ``(min_interval_minutes, max_runs_per_day)`` for a 5- or 6-field cron expression."""
    raw = expr.strip()
    if not raw or len(raw) > 4096:
        return None
    raw = _CRON_MACROS.get(raw.lower(), raw)
    fields = raw.split()
    sec_field: str | None = None
    if len(fields) == 6:
        min_f, hour_f, dom_f, month_f, dow_f, sec_field = fields  # croniter order: seconds last
    elif len(fields) == 5:
        min_f, hour_f, dom_f, month_f, dow_f = fields
    else:
        return None

    seconds: set[int] | None = None
    if sec_field is not None:
        seconds = _parse_cron_field(sec_field, 0, 59)
        if seconds is None:
            return None

    minutes = _parse_cron_field(min_f, 0, 59)
    hours = _parse_cron_field(hour_f, 0, 23)
    doms = _parse_cron_field(dom_f, 1, 31)
    months = _parse_cron_field(month_f, 1, 12, names=_MONTH_NAMES)
    dows = _parse_cron_field(dow_f, 0, 6, names=_DOW_NAMES, sunday_seven=True)
    if not (minutes and hours and doms and months and dows):
        return None

    sorted_minutes = sorted(minutes)
    sorted_hours = sorted(hours)
    day_slots = [h * 60 + m for h in sorted_hours for m in sorted_minutes]
    if not day_slots:
        return None

    dom_wild = dom_f.strip() in ("*", "?")
    dow_wild = dow_f.strip() in ("*", "?")

    # Scan a full leap year (2024 has 366 days) to find matching days and exact minimum gap.
    matching_days: list[int] = []
    base_date = _dt.date(2024, 1, 1)
    for offset in range(366):
        day = base_date + _dt.timedelta(days=offset)
        if day.month not in months:
            continue
        # Python weekday(): Mon=0..Sun=6 -> cron dow: Sun=0, Mon=1..Sat=6
        cron_dow = (day.weekday() + 1) % 7
        dom_hit = day.day in doms
        dow_hit = cron_dow in dows
        if dom_wild and dow_wild:
            matched = True
        elif dom_wild:
            matched = dow_hit
        elif dow_wild:
            matched = dom_hit
        else:
            matched = dom_hit or dow_hit
        if matched:
            matching_days.append(offset)

    if not matching_days:
        return None

    sec_per_slot = len(seconds) if seconds is not None else 1
    max_runs_per_day = float(len(day_slots) * sec_per_slot)

    min_gap_minutes: float | None = None
    if seconds is not None and len(seconds) > 1:
        sorted_secs = sorted(seconds)
        intra_sec_gap = min(b - a for a, b in zip(sorted_secs, sorted_secs[1:]))
        min_gap_minutes = intra_sec_gap / 60.0

    if len(day_slots) >= 2:
        intra_day_gap = float(min(b - a for a, b in zip(day_slots, day_slots[1:])))
        if seconds is not None and len(seconds) == 1:
            pass
        elif seconds is not None:
            sorted_secs = sorted(seconds)
            intra_day_gap = intra_day_gap - (sorted_secs[-1] - sorted_secs[0]) / 60.0
        min_gap_minutes = intra_day_gap if min_gap_minutes is None else min(min_gap_minutes, intra_day_gap)

    # Compute shortest cross-day gap (including year wrap for a single matching day).
    if len(matching_days) >= 2:
        min_day_delta = min(b - a for a, b in zip(matching_days, matching_days[1:]))
        wrap_delta = 366 - matching_days[-1] + matching_days[0]
        min_day_delta = min(min_day_delta, wrap_delta)
    else:
        min_day_delta = 365
    cross_day_gap = float(min_day_delta * 1440 - day_slots[-1] + day_slots[0])
    if seconds is not None:
        sorted_secs = sorted(seconds)
        cross_day_gap = cross_day_gap - (sorted_secs[-1] - sorted_secs[0]) / 60.0
    min_gap_minutes = cross_day_gap if min_gap_minutes is None else min(min_gap_minutes, cross_day_gap)

    return max(min_gap_minutes, 0.0), max_runs_per_day


_DAY: Final[str] = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur|sat|sun)(?:day)?s?"
_DAY_TIME_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?:day|weekday|weekend|{_DAY})s?(?:\s*(?:,|and)\s*{_DAY})*\s+(?:at\s+)?(?:\d|noon|midday|midnight)"
)


def parse_schedule_spec(schedule: object) -> ParsedSchedule | None:
    """Parse either a stored Hermes schedule dict or a schedule string."""
    if isinstance(schedule, Mapping):
        kind = str(schedule.get("kind") or "").strip().lower()
        if kind == "once":
            return ParsedSchedule(kind="once", min_interval_minutes=None, max_runs_per_day=1.0)
        if kind == "interval":
            for field, divisor in (("minutes", 1.0), ("seconds", 60.0)):
                value = schedule.get(field)
                if value is None:
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    return None
                try:
                    mins = value / divisor
                except OverflowError:
                    return None
                if mins <= 0 or not math.isfinite(mins) or not math.isfinite(1440.0 / mins):
                    return None
                return ParsedSchedule(kind="interval", min_interval_minutes=mins, max_runs_per_day=1440.0 / mins)
            expr = schedule.get("expr")
            if isinstance(expr, str) and expr.strip():
                return parse_schedule_spec(expr)
            return None
        if kind == "cron":
            expr = str(schedule.get("expr") or "").strip()
            analyzed = analyze_cron_expression(expr)
            if analyzed is None:
                return None
            return ParsedSchedule(kind="cron", min_interval_minutes=analyzed[0], max_runs_per_day=analyzed[1], expr=expr)
        return None

    if not isinstance(schedule, str):
        return None
    text = schedule.strip()
    if not text or len(text) > 4096:
        return None
    lower = text.lower()

    if lower in _CRON_MACROS:
        return parse_schedule_spec({"kind": "cron", "expr": _CRON_MACROS[lower]})

    if lower.startswith("once ") or lower == "once" or _ISO_DATE_RE.match(text):
        return ParsedSchedule(kind="once", min_interval_minutes=None, max_runs_per_day=1.0)

    if lower.startswith("in "):
        if _parse_duration_minutes(text[3:]) is not None:
            return ParsedSchedule(kind="once", min_interval_minutes=None, max_runs_per_day=1.0)
        return None

    if lower.startswith("every "):
        rest = text[6:].strip()
        mins = _parse_duration_minutes(rest)
        if mins is not None:
            return ParsedSchedule(kind="interval", min_interval_minutes=mins, max_runs_per_day=1440.0 / mins)
        if re.match(r"^(?:day|morning|evening|night)\b", rest, re.IGNORECASE):
            return ParsedSchedule(kind="cron", min_interval_minutes=1440.0, max_runs_per_day=1.0)
        if re.match(r"^(?:hour)\b", rest, re.IGNORECASE):
            return ParsedSchedule(kind="cron", min_interval_minutes=60.0, max_runs_per_day=24.0)
        if re.match(r"^(?:weekday|week|mon|tue|wed|thu|fri|sat|sun)\w*\b", rest, re.IGNORECASE):
            return ParsedSchedule(kind="cron", min_interval_minutes=1440.0, max_runs_per_day=1.0)
        return None

    if lower == "hourly" or lower.startswith("hourly "):
        return ParsedSchedule(kind="cron", min_interval_minutes=60.0, max_runs_per_day=24.0)
    if lower == "daily" or lower.startswith("daily ") or lower.startswith("weekdays"):
        return ParsedSchedule(kind="cron", min_interval_minutes=1440.0, max_runs_per_day=1.0)
    if lower == "weekly" or lower.startswith("weekly "):
        return ParsedSchedule(kind="cron", min_interval_minutes=10080.0, max_runs_per_day=1.0)

    if _DAY_TIME_RE.match(lower):  # "monday 9am": Hermes reads it as a weekly or daily cron
        return ParsedSchedule(kind="cron", min_interval_minutes=1440.0, max_runs_per_day=1.0)

    bare_mins = _parse_duration_minutes(text)
    if bare_mins is not None:
        return ParsedSchedule(kind="interval", min_interval_minutes=bare_mins, max_runs_per_day=1440.0 / bare_mins)

    analyzed = analyze_cron_expression(text)
    if analyzed is not None:
        return ParsedSchedule(kind="cron", min_interval_minutes=analyzed[0], max_runs_per_day=analyzed[1], expr=text)
    return None


def _active_agent() -> object | None:
    """Return the context-bound active Hermes parent agent, if available."""
    try:
        from agent.subagent_lifecycle import get_active_subagent_parent

        return get_active_subagent_parent()
    except (ImportError, AttributeError, RuntimeError):
        return None


def _extract_request_text(raw: object) -> str | None:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, Mapping) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        joined = "\n".join(parts).strip()
        return joined or None
    return None


def _turn_user_request(agent: object) -> str | None:
    """Read the verified agent's current-turn user request text."""
    return _extract_request_text(getattr(agent, "_turn_user_request", None))


def _turn_user_steered(agent: object) -> bool:
    return bool(getattr(agent, "_turn_user_steered", False))


def _fresh_steer_text(agent: object) -> str | None:
    """Read the latest drained steering message on ``agent``, if recorded."""
    pending = getattr(agent, "_pending_steer", None)
    if isinstance(pending, str) and pending.strip():
        return pending  # newer than anything already drained, so a withdrawal here wins
    last_drain = getattr(agent, "_steer_last_drain", None)
    if isinstance(last_drain, tuple) and last_drain and isinstance(last_drain[0], str) and last_drain[0].strip():
        return last_drain[0]
    return None


def _strip_quoted_and_code(text: str) -> str:
    without_fences = _FENCED_CODE_RE.sub(" ", text)
    without_quotes = _BLOCKQUOTE_LINE_RE.sub(" ", without_fences)
    return _INLINE_QUOTED_RE.sub(" ", without_quotes)


def _split_host_reply(raw: str, *, messaging: bool) -> tuple[str, str]:
    """(quoted reply context, the rest) of a gateway reply; ``("", raw)`` otherwise.

    Expanded ``@`` references are appended after the person's words and could spell the pointer's
    end, so such a message is left whole and stays refused as relayed.
    """
    if not messaging or not _HOST_REPLY_RE.match(raw):
        return "", raw
    # No words after the pointer: an end marker inside the quote must not make the rest theirs.
    if raw.rstrip().endswith('"]') or any(header in raw for header in jev_consent._EXPANSION_HEADERS):
        return "", raw
    quote, end, rest = raw.rpartition(_HOST_REPLY_END)
    return (quote, rest) if end else ("", raw)


def _person_words(raw_request: object, *, messaging: bool) -> str:
    """The person's own unquoted words, or "" when they are absent, relayed or not an affirmative ask."""
    if not isinstance(raw_request, str) or not raw_request.strip():
        return ""
    _quote, request = _split_host_reply(raw_request, messaging=messaging)
    if _RELAY_OR_FORWARD_RE.search(request):
        return ""

    # Strip host-assembled headers/quoted blocks via jev_consent when present.
    text = request
    has_host_wrapper = (
        messaging
        or request.lstrip().startswith("[")
        or "\n---" in request
        or "\n[Quoted" in request
    )
    if has_host_wrapper:
        extracted = jev_consent.person_text(request, messaging=messaging)
        if not extracted:
            return ""
        text = extracted
        if _RELAY_OR_FORWARD_RE.search(text):
            return ""

    if _CJK_SCRIPT.search(text):
        text = unicodedata.normalize("NFKC", text)
    unquoted = _strip_quoted_and_code(text).strip()
    if _WITHDRAWAL_RE.search(unquoted):
        return ""
    if _NEGATED_SCHED_RE.search(unquoted):
        return ""
    if _QUESTION_ABOUT_SCHED_RE.search(unquoted):
        return ""
    if _DEFERRED_RE.search(unquoted) or _CONDITIONAL_ASK_RE.search(unquoted):
        return ""
    if re.search(r"[「」『』《》]", unquoted) or _CJK_REFUSAL.search(unquoted):
        return ""
    return unquoted


def request_authorizes_action(raw_request: object, action: str, *, messaging: bool = False) -> bool:
    """Return True only when the person's own unquoted text affirmatively requests ``action``."""
    unquoted = _person_words(raw_request, messaging=messaging)
    if not unquoted:
        return False

    act = action.strip().lower()
    if _CJK_SCRIPT.search(unquoted) and _cjk_request(unquoted, act):
        return True
    if act == "create":
        return bool(_CREATE_INTENT_RE.search(unquoted))
    intent = {"update": _UPDATE_INTENT_RE, "resume": _RESUME_INTENT_RE}.get(act)
    # The verb and the schedule it acts on share a clause: "enable dark mode and list my cron jobs" resumes nothing.
    return intent is not None and any(
        intent.search(clause.strip()) and _SCHED_CONTEXT_RE.search(clause)
        for clause in _CLAUSE_SPLIT_RE.split(unquoted)
    )


def _replied_job_ids(quote: str, jobs: list[dict[str, object]]) -> set[str]:
    """The jobs a quoted reply is about. The quote only picks a job; it never grants anything."""
    header = re.search(r"\(job_id: ([^)\s]+)\)", quote)
    if header:
        return {header.group(1)}
    # A reply to a later chunk of a split delivery carries only the report's name line.
    named = re.search(r"Cronjob Response: ([^\n]+)\n", quote)
    if named:
        return {str(job.get("id")) for job in jobs if job.get("name") == named.group(1)}
    return {str(job.get("id")) for job in jobs if job.get("id") and str(job.get("id")) in quote}


def _named_run_limit(
    raw_request: object,
    words: str,
    action: str,
    call_args: Mapping[str, object],
    hermes_home: Path,
    *,
    messaging: bool,
) -> tuple[int | None, bool]:
    """(the one total run count the person named for this call's job, whether a reply or id picked it)."""
    counts = [int(first or second) for first, second in _NAMED_COUNT_RE.findall(words)]
    # Two different counts do not say which one is the limit, so the default cap stays.
    if len(set(counts)) != 1 or action not in {"create", "update"}:
        return None, False
    limit = counts[0]
    if action == "create":
        return limit, False
    jobs, _err = _load_stored_jobs(hermes_home)
    target, _err = _resolve_stored_job(jobs, call_args.get("job_id") or call_args.get("name"))
    if target is None:
        return None, False
    target_id = str(target.get("id") or "")
    typed = {str(job.get("id")) for job in jobs if job.get("id") and str(job.get("id")) in words}
    if typed:
        return (limit, True) if target_id in typed else (None, False)
    name = str(target.get("name") or "").strip().lower()
    if name and name in words.lower():
        return limit, True
    quote, _rest = _split_host_reply(str(raw_request), messaging=messaging)
    replied = _replied_job_ids(quote, jobs) if quote else set()
    if replied:
        return (limit, True) if replied == {target_id} else (None, False)
    return limit, False


def _changes_only_repeat(call_args: Mapping[str, object]) -> bool:
    # An empty string or list clears a stored field, so only None counts as not given.
    given = {key for key, value in call_args.items() if value is not None}
    return given - {"action", "job_id"} == {"repeat"}


def _decode_args(raw: object) -> dict[str, object] | None:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw, strict=False)
        except (json.JSONDecodeError, ValueError, RecursionError):
            return None
        if isinstance(loaded, dict):
            return loaded
    return None


def _extract_cron_calls(tool_name: object, arguments: object) -> list[tuple[str, dict[str, object]]]:
    """Return every direct or ``tool_call``-bridged cronjob call in ``(tool_name, arguments)``."""
    name = str(tool_name or "").strip()
    if name in CRON_TOOL_NAMES:
        decoded = _decode_args(arguments)
        return [(name, decoded)] if decoded is not None else []
    if name != "tool_call":
        return []
    args = _decode_args(arguments)
    if args is None:
        return []
    found: list[tuple[str, dict[str, object]]] = []
    entries = args.get("calls")
    if isinstance(entries, str):
        try:
            entries = json.loads(entries, strict=False)
        except (json.JSONDecodeError, ValueError, RecursionError):
            return []
    if isinstance(entries, Mapping):
        entries = [entries]
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            inner_name = str(entry.get("name") or "").strip()
            if inner_name in CRON_TOOL_NAMES:
                inner_args = _decode_args(entry.get("arguments"))
                if inner_args is not None:
                    found.append((inner_name, inner_args))
            elif inner_name == "tool_call":
                found.extend(_extract_cron_calls(inner_name, entry.get("arguments")))
    else:
        inner_name = str(args.get("name") or "").strip()
        if inner_name in CRON_TOOL_NAMES:
            inner_args = _decode_args(args.get("arguments"))
            if inner_args is not None:
                found.append((inner_name, inner_args))
    return found


def _load_stored_jobs(hermes_home: Path) -> tuple[list[dict[str, Any]], str]:
    jobs_path = Path(hermes_home) / "cron" / "jobs.json"
    data, present, err = _read_bounded_json(jobs_path, _JOBS_JSON_MAX_BYTES)
    if not present:
        return [], ""
    if err:
        return [], err
    if isinstance(data, Mapping) and isinstance(data.get("jobs"), list):
        return [item for item in data["jobs"] if isinstance(item, dict)], ""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)], ""
    return [], "invalid_jobs_json_shape"


def _resolve_stored_job(jobs: Sequence[Mapping[str, Any]], ref: object) -> tuple[Mapping[str, Any] | None, str]:
    token = str(ref or "").strip()
    if not token:
        return None, "missing_job_id"
    for job in jobs:
        if str(job.get("id") or "").strip() == token:
            return job, ""
    lowered = token.lower()
    matches = [job for job in jobs if str(job.get("name") or "").strip().lower() == lowered]
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        return None, "ambiguous_job_reference"
    return None, "job_not_found"


def _stored_repeat_times(job: Mapping[str, Any]) -> tuple[int | None, bool]:
    raw_repeat = job.get("repeat")
    if isinstance(raw_repeat, Mapping):
        return normalize_repeat_value(raw_repeat.get("times"))
    return normalize_repeat_value(raw_repeat)


def _stored_completed(job: Mapping[str, Any]) -> int:
    """Runs a stored job already used. Hermes keeps this count across edits and resumes."""
    raw_repeat = job.get("repeat")
    done = raw_repeat.get("completed") if isinstance(raw_repeat, Mapping) else 0
    return done if isinstance(done, int) and not isinstance(done, bool) and done > 0 else 0


def _is_script_job(no_agent: object, script: object) -> bool:
    return bool(no_agent) and bool(str(script or "").strip())


def _is_attended(kwargs: Mapping[str, object], session_id: str, omh_home: Path) -> tuple[bool, bool]:
    """Return ``(attended, is_messaging)`` from OMH's turn/platform state."""
    source = str(kwargs.get("source") or "").strip().lower()
    if source in _UNATTENDED_SOURCES:
        return False, False
    platform = str(kwargs.get("platform") or "").strip().lower() or session_attendance.session_platform(session_id)
    delegated = bool(kwargs.get("parent_session_id")) or bool(kwargs.get("delegated"))
    if session_id and not session_attendance.escalation_can_reach_a_person(session_id, omh_home=str(omh_home)):
        return False, False
    if session_id and session_attendance.is_single_query_session(session_id):
        return False, False
    attended = jev_consent.attended_turn(platform, delegated=delegated)
    is_messaging = platform in jev_consent.MESSAGING_ATTENDED_PLATFORMS
    return attended, is_messaging


def _format_block(
    gate: str,
    reason: str,
    human_message: str,
    *,
    applies_to: str,
    session_mode: str,
    unlock_command: str = "none",
    session_id: str = "",
    turn_id: str = "",
    tool_name: str = "cronjob_manage",
) -> dict[str, str]:
    """Emit Hermes ``{"action": "block", "message": ...}`` with ``omh_denial/v1`` tail."""
    if session_id and turn_id:
        turn_truth.record_gate(session_id, turn_id, gate, tool_name, reason=reason, status="blocked")

    payload = {
        "schema_version": "omh_denial/v1",
        "gate": gate,
        "applies_to": applies_to,
        "session_mode": session_mode,
        "unlock_command": unlock_command,
        "reason": reason,
    }
    tail = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return {
        "action": "block",
        "message": f"[OMH cron policy] {human_message}\n\n[omh_denial/v1] {tail}",
    }


def _evaluate_call(
    *,
    kwargs: Mapping[str, object],
    tool_name: str,
    call_args: Mapping[str, object],
    session_id: str,
    turn_id: str,
    omh_home: Path,
    hermes_home: Path,
) -> dict[str, str] | None:
    action = str(call_args.get("action") or "").strip().lower()
    if action not in GATED_ACTIONS:
        return None

    # 1. Attendance check (derived from OMH turn/platform state).
    attended, is_messaging = _is_attended(kwargs, session_id, omh_home)
    if not attended:
        return _format_block(
            "cron_policy_gate.unattended_create",
            f"Unattended or worker session cannot run cronjob_manage action={action}.",
            f"Unattended or delegated sessions cannot {action} cron schedules. Ask the person in an attended chat.",
            applies_to="unattended",
            session_mode="unattended",
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
        )

    # 2. Context-bound provenance verification against the active parent agent.
    agent = _active_agent()
    agent_sid = str(getattr(agent, "session_id", "") or "") if agent is not None else ""
    agent_tid = str(getattr(agent, "_current_turn_id", "") or "") if agent is not None else ""
    if agent is None or not session_id or not turn_id or agent_sid != session_id or agent_tid != turn_id:
        return _format_block(
            "cron_policy_gate.provenance_missing",
            "Missing or mismatched context-bound session/turn provenance for cron request.",
            f"Cannot {action} a cron schedule because active turn provenance could not be verified.",
            applies_to="attended",
            session_mode="attended",
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
        )

    # 3. Consent-aware request check (steering requires a fresh affirmative scheduling ask).
    steered = _turn_user_steered(agent)
    raw_request = _fresh_steer_text(agent) if steered else _turn_user_request(agent)
    words = _person_words(raw_request, messaging=is_messaging)
    named_limit, job_picked = _named_run_limit(
        raw_request, words, action, call_args, hermes_home, messaging=is_messaging
    )
    asked = request_authorizes_action(raw_request, action, messaging=is_messaging)
    # "110 runs at least" as the whole answer to that job's delivery changes its limit, nothing else.
    count_only = (
        not asked
        and action == "update"
        and job_picked
        and _changes_only_repeat(call_args)
        and _COUNT_ONLY_RE.fullmatch(words) is not None
    )
    if not asked and not count_only:
        if steered:
            return _format_block(
                "cron_policy_gate.steered_turn",
                f"Turn was steered without a fresh affirmative scheduling request for action={action}.",
                f"This turn was steered by the user without a fresh affirmative request to {action} a cron schedule.",
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )
        example = {
            "create": "Remind me in two hours to call home",
            "update": "Change my reminder to 10am",
            "resume": "Resume my paused reminder",
        }[action]
        return _format_block(
            "cron_policy_gate.no_user_request",
            f"Current turn user message does not affirmatively request cronjob_manage action={action}.",
            f"Refused cron {action}: the current message did not clearly request this action. "
            f'The person can ask directly, for example, "{example}".',
            applies_to="attended",
            session_mode="attended",
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
        )

    # 4. Compute effective post-edit schedule, repeat.times, and job type.
    entries, _present, allowlist_err = load_allowlist(omh_home)
    if allowlist_err:
        entries = []

    effective_id = ""
    effective_name = str(call_args.get("name") or "").strip()
    effective_repeat: int | None
    parsed_schedule: ParsedSchedule | None
    is_script: bool

    if action == "create":
        parsed_schedule = parse_schedule_spec(call_args.get("schedule"))
        if parsed_schedule is None:
            return _format_block(
                "cron_policy_gate.invalid_schedule",
                "Unparseable or missing cron schedule on create.",
                "Refused cron create: schedule could not be parsed for interval verification.",
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )
        if "repeat" in call_args and call_args["repeat"] is not None:
            effective_repeat, valid_rep = normalize_repeat_value(call_args["repeat"])
            if not valid_rep:
                return _format_block(
                    "cron_policy_gate.repeat_cap",
                    "Invalid repeat value on create.",
                    "Refused cron create: repeat must be a positive finite integer.",
                    applies_to="attended",
                    session_mode="attended",
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                )
        else:
            effective_repeat = 1 if parsed_schedule.kind == "once" else None
        is_script = _is_script_job(call_args.get("no_agent"), call_args.get("script"))
        done_runs = 0
    else:
        stored_jobs, jobs_err = _load_stored_jobs(hermes_home)
        if jobs_err:
            return _format_block(
                "cron_policy_gate.job_not_found",
                f"Stored cron jobs unreadable ({jobs_err}) during {action}.",
                f"Refused cron {action}: stored cron jobs could not be read to verify the effective schedule.",
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )
        target_ref = call_args.get("job_id") or call_args.get("name")
        stored, lookup_err = _resolve_stored_job(stored_jobs, target_ref)
        if stored is None:
            return _format_block(
                "cron_policy_gate.job_not_found",
                f"Target cron job could not be resolved ({lookup_err}) during {action}.",
                f"Refused cron {action}: target job could not be uniquely resolved from stored jobs.",
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )
        effective_id = str(stored.get("id") or "").strip()
        effective_name = str(stored.get("name") or "").strip()  # not the new name a rename asks for
        old_parsed = parse_schedule_spec(stored.get("schedule"))
        old_repeat, old_rep_valid = _stored_repeat_times(stored)
        if not old_rep_valid:
            old_repeat = None
        done_runs = _stored_completed(stored)

        if action == "resume":
            parsed_schedule = old_parsed
            effective_repeat = old_repeat if old_repeat is not None else (1 if (old_parsed and old_parsed.kind == "once") else None)
            is_script = _is_script_job(stored.get("no_agent"), stored.get("script"))
        else:
            has_new_schedule = "schedule" in call_args and call_args["schedule"] is not None
            parsed_schedule = parse_schedule_spec(call_args["schedule"]) if has_new_schedule else old_parsed
            if parsed_schedule is None:
                return _format_block(
                    "cron_policy_gate.invalid_schedule",
                    "Unparseable effective cron schedule on update.",
                    "Refused cron update: effective schedule could not be parsed for interval verification.",
                    applies_to="attended",
                    session_mode="attended",
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                )
            if "repeat" in call_args and call_args["repeat"] is not None:
                effective_repeat, valid_rep = normalize_repeat_value(call_args["repeat"])
                if not valid_rep:
                    return _format_block(
                        "cron_policy_gate.repeat_cap",
                        "Invalid repeat value on update.",
                        "Refused cron update: repeat must be a positive finite integer.",
                        applies_to="attended",
                        session_mode="attended",
                        session_id=session_id,
                        turn_id=turn_id,
                        tool_name=tool_name,
                    )
            else:
                # Mirror Hermes _rederive_repeat_for_schedule_change when schedule kind flips.
                old_kind = old_parsed.kind if old_parsed else ""
                if has_new_schedule and old_kind and old_kind != parsed_schedule.kind:
                    if parsed_schedule.kind == "once" and old_repeat is None:
                        effective_repeat = 1
                    elif parsed_schedule.kind != "once" and old_kind == "once" and old_repeat == 1:
                        effective_repeat = None
                    else:
                        effective_repeat = old_repeat
                else:
                    effective_repeat = old_repeat
            eff_no_agent = (
                bool(call_args["no_agent"])
                if "no_agent" in call_args and call_args["no_agent"] is not None
                else bool(stored.get("no_agent"))
            )
            eff_script = (
                call_args["script"]
                if "script" in call_args and call_args["script"] is not None
                else stored.get("script")
            )
            is_script = _is_script_job(eff_no_agent, eff_script)

        if parsed_schedule is None:
            return _format_block(
                "cron_policy_gate.invalid_schedule",
                f"Unparseable effective cron schedule on {action}.",
                f"Refused cron {action}: effective schedule could not be parsed for interval verification.",
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )

    # 5. Enforce finite repeat cap and minimum cooldown on recurring schedules.
    if parsed_schedule.kind == "once":
        return None

    allow_entry = find_allowlist_entry(entries, job_id=effective_id, name=effective_name)
    job_kind_label = "zero-LLM script" if is_script else "LLM agent"
    max_repeat = DEFAULT_MAX_SCRIPT_REPEAT if is_script else DEFAULT_MAX_AGENT_REPEAT
    min_interval = DEFAULT_MIN_SCRIPT_INTERVAL_MINUTES if is_script else DEFAULT_MIN_AGENT_INTERVAL_MINUTES
    allow_unbounded = False

    if allow_entry is not None:
        if allow_entry.max_repeat is not None:
            max_repeat = allow_entry.max_repeat
        elif allow_entry.allow_unbounded:
            allow_unbounded = True
        if allow_entry.min_interval_minutes is not None:
            min_interval = allow_entry.min_interval_minutes

    if not allow_unbounded:
        if effective_repeat is None:
            return _format_block(
                "cron_policy_gate.repeat_cap",
                f"Effective repeat.times is unbounded for {job_kind_label} job on {action} (default cap <= {max_repeat}).",
                (
                    f"Refused cron {action}: recurring {job_kind_label} schedules require a finite repeat cap "
                    f"(<= {max_repeat}) unless allowlisted in {ALLOWLIST_FILENAME}."
                ),
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )
        # Hermes stops a job at completed >= times, so the cap bounds the runs left. A total the
        # person named themselves replaces the cap; a bare count also never goes past that number.
        within_named = named_limit is not None and effective_repeat <= named_limit
        if count_only and not within_named:
            return _format_block(
                "cron_policy_gate.repeat_cap",
                f"repeat={effective_repeat} is over the {named_limit} runs the person named.",
                f"Refused cron {action}: the person named {named_limit} runs, so repeat cannot be {effective_repeat}.",
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )
        if effective_repeat - done_runs > max_repeat and not within_named:
            return _format_block(
                "cron_policy_gate.repeat_cap",
                f"Effective repeat.times={effective_repeat} leaves more runs than {job_kind_label} cap {max_repeat} on {action}.",
                (
                    f"Refused cron {action}: repeat={effective_repeat} leaves {effective_repeat - done_runs} runs, over the "
                    f"{job_kind_label} cap of {max_repeat} ({done_runs} already run). The person can allow it by "
                    f'naming the count, for example "{effective_repeat} runs" in reply to the job\'s delivery, '
                    f"or it can be allowlisted in {ALLOWLIST_FILENAME}."
                ),
                applies_to="attended",
                session_mode="attended",
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
            )

    eff_interval = parsed_schedule.min_interval_minutes
    if eff_interval is None or eff_interval < min_interval:
        shown = "unknown" if eff_interval is None else f"{eff_interval:.1f}m"
        return _format_block(
            "cron_policy_gate.cooldown",
            f"Effective minimum interval {shown} is below {job_kind_label} cooldown {min_interval:.0f}m on {action}.",
            (
                f"Refused cron {action}: effective minimum interval ({shown}) is faster than the "
                f"{job_kind_label} cooldown of {min_interval:.0f}m."
            ),
            applies_to="attended",
            session_mode="attended",
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
        )

    return None


def directive(kwargs: Mapping[str, object], arguments: object) -> dict[str, str] | None:
    """OMH ``pre_tool_call`` policy gate for ``cronjob_manage`` and ``tool_call`` bridge.

    Returns a Hermes ``{"action": "block", "message": ...}`` directive when a
    ``create``, ``update``, or ``resume`` call violates cron policy, or ``None``
    to let Hermes' own consent flow proceed.
    """
    calls = _extract_cron_calls(kwargs.get("tool_name"), arguments)
    if not calls:
        return None
    if not any(str(args.get("action") or "").strip().lower() in GATED_ACTIONS for _, args in calls):
        return None

    session_id = str(kwargs.get("session_id") or "").strip()
    turn_id = str(kwargs.get("turn_id") or "").strip()
    try:
        omh_home, hermes_home = runtime_paths.plugin_homes(kwargs.get("omh_home"), kwargs.get("hermes_home"))
    except (OSError, ValueError, RuntimeError):
        return _format_block(
            "cron_policy_gate.provenance_missing",
            "Could not resolve bound OMH/Hermes home paths for cron policy check.",
            "Refused cron action: OMH/Hermes store paths could not be resolved.",
            applies_to="all",
            session_mode="unattended",
            session_id=session_id,
            turn_id=turn_id,
        )

    for call_tool, call_args in calls:
        blocked = _evaluate_call(
            kwargs=kwargs,
            tool_name=call_tool,
            call_args=call_args,
            session_id=session_id,
            turn_id=turn_id,
            omh_home=omh_home,
            hermes_home=hermes_home,
        )
        if blocked is not None:
            return blocked
    return None
