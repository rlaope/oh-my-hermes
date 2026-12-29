"""Human words for the internal names a coding briefing puts on screen.

A briefing used to print its own state-machine vocabulary at the reader:
``workspace_isolation``, ``executor_result``, ``merge_ready``. Those are step
ids, chosen to be stable keys, and a key is not a sentence. This module is the
one place that says what each of them is called in each language OMH renders.

Two locale sets exist in this repository and they are not the same size.
``LANGUAGE_CODES`` in ``src/commands/language.py`` is what ``--language`` and
``OMH_LANG`` accept -- four codes, and ``normalize_language`` raises on
anything else. ``SUPPORTED_COPY_LOCALES`` in ``src/wrapper/localized_copy.py``
is the chat-copy set, seven, resolved from the message itself rather than from
a flag. These tables are filled for the wider set, so the CLI surfaces keep
working on the four they can be given and the chat surfaces already have the
other three. ``tests/test_briefing_vocabulary.py`` pins the containment in that
direction, so a table that answers fewer languages than a caller can ask for
fails rather than silently falling back to English in production.

Every entry carries every locale. A partially translated row is worse than an
untranslated one: it reads as a bug in the sentence around it, and it hides
which language actually lacks the word.
"""

from __future__ import annotations

from typing import Final, Mapping

BRIEFING_VOCABULARY_LOCALES: Final[tuple[str, ...]] = ("en", "ko", "ja", "zh", "es", "fr", "de")

DEFAULT_LOCALE: Final[str] = "en"


def _labels(en: str, ko: str, ja: str, zh: str, es: str, fr: str, de: str) -> dict[str, str]:
    """Order short labels as English, Korean, Japanese, Chinese, Spanish, French and German."""
    return {"en": en, "ko": ko, "ja": ja, "zh": zh, "es": es, "fr": fr, "de": de}


# The ten steps `_progress_steps` returns, in ladder order. The keys are the
# step ids exactly as the briefing payload spells them, plus the one blocker id
# that is not a ladder step.
STEP_LABELS: Final[Mapping[str, Mapping[str, str]]] = {
    "plan": _labels("plan", "계획", "計画", "计划", "plan", "plan", "Plan"),
    "handoff": _labels("handoff", "작업 인계", "引き継ぎ", "任务交接", "traspaso", "transmission", "Übergabe"),
    "workspace_isolation": _labels("workspace isolation", "작업 폴더 분리", "作業フォルダの分離", "工作目录隔离",
        "aislamiento del espacio de trabajo", "isolation de l'espace de travail", "Arbeitsbereich-Isolierung"),
    "dispatch": _labels("dispatch", "작업 지시", "作業の発行", "任务下发", "envío", "envoi", "Beauftragung"),
    "executor_result": _labels("executor result", "실행 결과", "実行結果", "执行结果",
        "resultado del ejecutor", "résultat de l'exécuteur", "Ausführungsergebnis"),
    "verification": _labels("verification", "검증", "検証", "验证", "verificación", "vérification", "Verifikation"),
    "review": _labels("review", "리뷰", "レビュー", "评审", "revisión", "revue", "Review"),
    "ci": dict.fromkeys(BRIEFING_VOCABULARY_LOCALES, "CI"),
    "merge_ready": _labels("merge readiness", "머지 준비", "マージ準備", "合并就绪",
        "preparación para la fusión", "prêt à fusionner", "Merge-Bereitschaft"),
    "merged": _labels("merged", "머지 완료", "マージ済み", "已合并", "fusionado", "fusionné", "gemergt"),
    "executor_session_error": _labels("executor session error", "실행 세션 오류", "実行セッションのエラー", "执行会话错误",
        "error de sesión del ejecutor", "erreur de session d'exécuteur", "Fehler der Ausführungssitzung"),
}

# What stopped a step, from `blockers[].kind`. Distinct words on purpose: a
# reader decides whether to act from this one, and "failed" and "cancelled"
# call for different actions.
BLOCKER_KIND_LABELS: Final[Mapping[str, Mapping[str, str]]] = {
    "failed": _labels("failed", "실패", "失敗", "失败", "falló", "échec", "fehlgeschlagen"),
    "blocked": _labels("blocked", "차단됨", "ブロック", "被阻塞", "bloqueado", "bloqué", "blockiert"),
    "cancelled": _labels("cancelled", "취소됨", "キャンセル", "已取消", "cancelado", "annulé", "abgebrochen"),
}


# Format strings for `omh coding status-board`. They were an `if korean:` pair
# inside the renderer, which is why five of the seven locales could never be
# rendered no matter what a caller passed. Placeholders are named, not
# positional, because the clause order differs between languages.
STATUS_BOARD_COPY: Final[Mapping[str, Mapping[str, str]]] = {
    "header": {
        "en": "Coding status board ({moving} running{stuck} of {total} observed) — observed at {observed_at}",
        "ko": "코딩 작업 현황 (실행 중 {moving}{stuck} / 전체 {total}) — 관측 시각 {observed_at}",
        "ja": "コーディング作業の状況 (実行中 {moving}{stuck} / 全 {total}) — 観測時刻 {observed_at}",
        "zh": "编码作业看板 (运行中 {moving}{stuck} / 共 {total}) — 观测时间 {observed_at}",
        "es": "Panel de trabajo de código ({moving} en curso{stuck} de {total} observados) — observado a las {observed_at}",
        "fr": "Tableau des travaux de code ({moving} en cours{stuck} sur {total} observés) — observé à {observed_at}",
        "de": "Coding-Statusboard ({moving} laufend{stuck} von {total} beobachtet) — beobachtet um {observed_at}",
    },
    "header_stuck_suffix": {
        "en": ", {stuck} stuck", "ko": ", 멈춤 {stuck}", "ja": ", 停止 {stuck}", "zh": ", 停滞 {stuck}",
        "es": ", {stuck} atascados", "fr": ", {stuck} bloqués", "de": ", {stuck} hängend",
    },
    "empty": {
        "en": "No coding work observed.",
        "ko": "관측된 코딩 작업이 없습니다.",
        "ja": "観測されたコーディング作業はありません。",
        "zh": "未观测到编码作业。",
        "es": "No se observó trabajo de código.",
        "fr": "Aucun travail de code observé.",
        "de": "Keine Coding-Arbeit beobachtet.",
    },
    "truncation": {
        "en": "Showing {shown} of {total} units; {dropped} not shown because of the display limit.",
        # The Korean line carried `shown` and `dropped` but never `total`, so a
        # reader had to add the two to learn how much work there was. Every
        # other locale states it; this one now does too.
        "ko": "전체 {total}개 중 {shown}개만 표시했습니다. {dropped}개는 표시 한도로 생략되었습니다.",
        "ja": "{total} 件のうち {shown} 件を表示しています。{dropped} 件は表示上限により省略しました。",
        "zh": "共 {total} 项，显示 {shown} 项；{dropped} 项因显示上限未列出。",
        "es": "Mostrando {shown} de {total} unidades; {dropped} no se muestran por el límite de visualización.",
        "fr": "Affichage de {shown} sur {total} unités ; {dropped} non affichées en raison de la limite d'affichage.",
        "de": "{shown} von {total} Einheiten angezeigt; {dropped} wegen des Anzeigelimits nicht gezeigt.",
    },
    # The board's Hermes section. A source the board could not read gets one of
    # these lines instead of no rows, because no rows reads as "nothing runs".
    "hermes_delegate_source": {
        "en": "Hermes delegate children",
        "ko": "Hermes 위임 하위 에이전트",
        "ja": "Hermes の委任子エージェント",
        "zh": "Hermes 委派子代理",
        "es": "Subagentes delegados de Hermes",
        "fr": "Sous-agents délégués de Hermes",
        "de": "Delegierte Hermes-Unteragenten",
    },
    "hermes_kanban_source": {
        "en": "Hermes kanban board ({board})",
        "ko": "Hermes 칸반 보드 ({board})",
        "ja": "Hermes カンバンボード ({board})",
        "zh": "Hermes 看板 ({board})",
        "es": "Tablero kanban de Hermes ({board})",
        "fr": "Tableau kanban Hermes ({board})",
        "de": "Hermes-Kanban-Board ({board})",
    },
    "hermes_absent": {
        "en": "{source}: not available — {file} does not exist.",
        "ko": "{source}: 확인 불가 — {file} 파일이 없습니다.",
        "ja": "{source}: 取得できません — {file} が存在しません。",
        "zh": "{source}: 不可用 — {file} 不存在。",
        "es": "{source}: no disponible — {file} no existe.",
        "fr": "{source} : indisponible — {file} n'existe pas.",
        "de": "{source}: nicht verfügbar — {file} existiert nicht.",
    },
    "hermes_unreadable": {
        "en": "{source}: not available — {file} could not be read.",
        "ko": "{source}: 확인 불가 — {file} 파일을 읽을 수 없습니다.",
        "ja": "{source}: 取得できません — {file} を読み取れませんでした。",
        "zh": "{source}: 不可用 — 无法读取 {file}。",
        "es": "{source}: no disponible — no se pudo leer {file}.",
        "fr": "{source} : indisponible — {file} n'a pas pu être lu.",
        "de": "{source}: nicht verfügbar — {file} konnte nicht gelesen werden.",
    },
    "hermes_refused": {
        "en": "{source}: not available — its path is a symbolic link or names an invalid board, so it was not opened.",
        "ko": "{source}: 확인 불가 — 경로가 심볼릭 링크이거나 잘못된 보드 이름이라 열지 않았습니다.",
        "ja": "{source}: 取得できません — パスがシンボリックリンクか無効なボード名のため、開きませんでした。",
        "zh": "{source}: 不可用 — 其路径是符号链接或无效的看板名称，因此未打开。",
        "es": "{source}: no disponible — su ruta es un enlace simbólico o nombra un tablero no válido, así que no se abrió.",
        "fr": "{source} : indisponible — son chemin est un lien symbolique ou désigne un tableau invalide, il n'a donc pas été ouvert.",
        "de": "{source}: nicht verfügbar — der Pfad ist ein symbolischer Link oder nennt ein ungültiges Board und wurde daher nicht geöffnet.",
    },
    "hermes_partial": {
        "en": "{source}: read in part — {file} did not answer every query.",
        "ko": "{source}: 일부만 읽음 — {file} 파일이 일부 조회에 응답하지 않았습니다.",
        "ja": "{source}: 一部のみ読み取り — {file} が一部の問い合わせに応答しませんでした。",
        "zh": "{source}: 仅部分读取 — {file} 未响应全部查询。",
        "es": "{source}: lectura parcial — {file} no respondió a todas las consultas.",
        "fr": "{source} : lecture partielle — {file} n'a pas répondu à toutes les requêtes.",
        "de": "{source}: nur teilweise gelesen — {file} hat nicht jede Abfrage beantwortet.",
    },
    "hermes_truncation": {
        "en": "Showing {shown} of {total} Hermes workers; {dropped} not shown because of the display limit.",
        "ko": "Hermes 작업 전체 {total}개 중 {shown}개만 표시했습니다. {dropped}개는 표시 한도로 생략되었습니다.",
        "ja": "Hermes の作業 {total} 件のうち {shown} 件を表示しています。{dropped} 件は表示上限により省略しました。",
        "zh": "Hermes 作业共 {total} 项，显示 {shown} 项；{dropped} 项因显示上限未列出。",
        "es": "Mostrando {shown} de {total} trabajos de Hermes; {dropped} no se muestran por el límite de visualización.",
        "fr": "Affichage de {shown} sur {total} travaux Hermes ; {dropped} non affichés en raison de la limite d'affichage.",
        "de": "{shown} von {total} Hermes-Workern angezeigt; {dropped} wegen des Anzeigelimits nicht gezeigt.",
    },
    # A count a Hermes reader limit may have cut, wherever the board shows one.
    "at_least": {
        "en": "at least {count}",
        "ko": "최소 {count}",
        "ja": "少なくとも {count}",
        "zh": "至少 {count}",
        "es": "al menos {count}",
        "fr": "au moins {count}",
        "de": "mindestens {count}",
    },
    "hermes_lower_bound": {
        "en": "{source}: read up to a reader limit; more may exist, so these counts are lower bounds.",
        "ko": "{source}: 읽기 한도까지만 읽었습니다. 더 있을 수 있으므로 이 수치는 최솟값입니다.",
        "ja": "{source}: 読み取り上限まで読みました。さらにある可能性があるため、この件数は下限です。",
        "zh": "{source}: 只读到读取上限，可能还有更多，因此这些计数是下限。",
        "es": "{source}: se leyó hasta un límite de lectura; puede haber más, así que estos recuentos son mínimos.",
        "fr": "{source} : lu jusqu'à une limite de lecture ; il peut y en avoir davantage, ces décomptes sont donc des minimums.",
        "de": "{source}: bis zu einem Leselimit gelesen; es kann mehr geben, daher sind diese Zahlen Untergrenzen.",
    },
}


# The runtime observation ladder, a different set from `STEP_LABELS`: those are
# briefing progress steps, these are the event types a Hermes coding path
# records. They overlap without matching, so they get their own table rather
# than one merged table with entries that only some callers may use.
RUNTIME_EVENT_LABELS: Final[Mapping[str, Mapping[str, str]]] = {
    "runtime_start": _labels("runtime start", "런타임 시작", "ランタイム開始", "运行时启动",
        "inicio del entorno", "démarrage du runtime", "Runtime-Start"),
    "worktree_creation": _labels("worktree creation", "작업 폴더 생성", "作業フォルダの作成", "工作目录创建",
        "creación del worktree", "création du worktree", "Worktree-Erstellung"),
    "worker_dispatch": _labels("worker dispatch", "작업자 배정", "ワーカーの割り当て", "工作单元下发",
        "envío del worker", "envoi du worker", "Worker-Beauftragung"),
    "worker_result": _labels("worker result", "작업자 결과", "ワーカーの結果", "工作单元结果",
        "resultado del worker", "résultat du worker", "Worker-Ergebnis"),
    "verification": dict(STEP_LABELS["verification"]),
    "review": dict(STEP_LABELS["review"]),
    "ci": dict(STEP_LABELS["ci"]),
    "merge_readiness": dict(STEP_LABELS["merge_ready"]),
    "merge": _labels("merge", "머지", "マージ", "合并", "fusión", "fusion", "Merge"),
}

# The labels that structure a rendered briefing line. Separate from the names
# they introduce: a reader who understands "workspace isolation" still has to
# be told whether it stopped or has simply not happened.
LINE_LABELS: Final[Mapping[str, Mapping[str, str]]] = {
    "stopped": _labels("Stopped", "중단", "停止", "已停止", "Detenido", "Arrêté", "Gestoppt"),
    "remaining": _labels("Remaining", "잔여", "残り", "剩余", "Restante", "Restant", "Ausstehend"),
    "action": _labels("Action", "조치", "対応", "处理", "Acción", "Action", "Aktion"),
    "action_none": _labels("none", "불필요", "不要", "无需处理", "ninguna", "aucune", "keine"),
    # A whole sentence rather than a `label: value` pair like its neighbours,
    # because it reports the absence of the things those pairs list. There is no
    # value to put after a colon; the point is that the lists are empty.
    "nothing_left": _labels("Nothing left to do — this run is finished", "남은 작업 없음 — 이 실행은 끝났습니다",
        "残作業なし — この実行は完了しました", "没有待办事项 — 本次运行已结束",
        "No queda nada por hacer: esta ejecución ha terminado", "Plus rien à faire — cette exécution est terminée",
        "Nichts mehr zu tun — dieser Lauf ist abgeschlossen"),
    # The team-path line reports the RUNTIME LADDER, which is a different set
    # from the progress steps the `Remaining:` line reports. Without a word
    # naming which one it is, the two lines read as one contradicting itself.
    "team_path": _labels("Hermes team path", "Hermes 팀 경로", "Hermes チーム経路", "Hermes 团队路径",
        "ruta de equipo de Hermes", "parcours d'équipe Hermes", "Hermes-Teampfad"),
    "observations": _labels("observed", "관측됨", "観測済み", "已观测", "observado", "observé", "beobachtet"),
}

# What the reader is being asked to do. Keyed by `next_action`, which is an OPEN
# set -- an executor supplies its own, and the runtime composes
# `surface_runtime_failure:ci` from a prefix and an event -- so `action_text`
# splits on the colon and falls back to `unknown`. That fallback is the point:
# an unrecognized token must not reach a chat bubble just because nobody
# enumerated it here, which is what happened to `show_runtime_handoff`.
ACTION_LABELS: Final[Mapping[str, Mapping[str, str]]] = {
    "unknown": _labels("check the current status", "현재 상태 확인", "現在の状況を確認", "确认当前状态",
        "revisar el estado actual", "vérifier l'état actuel", "aktuellen Status prüfen"),
    "accept_or_revise_plan": _labels("approve the plan, or ask for changes", "계획 승인, 또는 수정 요청",
        "計画を承認、または修正を依頼", "批准计划，或提出修改",
        "aprobar el plan o pedir cambios", "approuver le plan ou demander des modifications",
        "Plan freigeben oder Änderungen anfordern"),
    "choose_executor": _labels("choose which coding agent runs this", "어떤 코딩 에이전트가 실행할지 선택",
        "どのコーディングエージェントが実行するかを選択", "选择由哪个编码代理执行",
        "elegir qué agente de código lo ejecuta", "choisir quel agent de code exécute la tâche",
        "wählen, welcher Coding-Agent das ausführt"),
    "prepare_handoff": _labels("none — the handoff is being prepared", "불필요 — 작업 인계 준비 중",
        "不要 — 引き継ぎを準備中", "无需处理 — 正在准备任务交接",
        "ninguna — se está preparando el traspaso", "aucune — la transmission est en préparation",
        "keine — die Übergabe wird vorbereitet"),
    "show_prompt_handoff": _labels("approve to start, or adjust the scope", "시작 승인, 또는 범위 조정",
        "開始を承認、または範囲を調整", "批准开始，或调整范围",
        "aprobar el inicio o ajustar el alcance", "approuver le démarrage ou ajuster le périmètre",
        "Start freigeben oder den Umfang anpassen"),
    "show_status": dict(LINE_LABELS["action_none"]),
    "report_completion_with_evidence": _labels("none — the result is being reported", "불필요 — 결과 보고 중",
        "不要 — 結果を報告中", "无需处理 — 正在报告结果",
        "ninguna — se está informando el resultado", "aucune — le résultat est en cours de rapport",
        "keine — das Ergebnis wird berichtet"),
    # Runtime-composed prefixes. The event after the colon is named separately
    # through `RUNTIME_EVENT_LABELS`, so these read as a sentence with a blank.
    "surface_runtime_failure": _labels("look at the failure on {event}", "{event}에서 난 실패 확인",
        "{event} の失敗を確認", "查看 {event} 的失败",
        "revisar el fallo en {event}", "examiner l'échec sur {event}",
        "den Fehler bei {event} ansehen"),
    "surface_runtime_blocker": _labels("clear the blocker on {event}", "{event} 차단 해제",
        "{event} のブロックを解除", "解除 {event} 的阻塞",
        "desbloquear {event}", "débloquer {event}",
        "die Blockade bei {event} auflösen"),
    "surface_runtime_cancellation": _labels("restart {event}, or drop it", "{event} 재시작, 또는 중단 확정",
        "{event} を再実行、または取りやめ", "重启 {event}，或放弃",
        "reiniciar {event} o descartarlo", "relancer {event} ou l'abandonner",
        "{event} neu starten oder verwerfen"),
    "record_runtime_observation": _labels("none — waiting on {event}", "불필요 — {event} 대기 중",
        "不要 — {event} を待機中", "无需处理 — 等待 {event}",
        "ninguna — a la espera de {event}", "aucune — en attente de {event}",
        "keine — wartet auf {event}"),
    "report_runtime_observed": dict(LINE_LABELS["action_none"]),
}

# `show_runtime_handoff` means the same thing to a reader as its prompt-only
# twin; both say "a handoff is ready and nobody has started it". One entry with
# an alias rather than two rows that must be kept in step.
_ACTION_ALIASES: Final[Mapping[str, str]] = {"show_runtime_handoff": "show_prompt_handoff"}


def status_board_copy(key: str, *, locale: str = DEFAULT_LOCALE) -> str:
    return _lookup(STATUS_BOARD_COPY, key, locale)


def line_label(key: str, *, locale: str = DEFAULT_LOCALE) -> str:
    return _lookup(LINE_LABELS, key, locale)


def runtime_event_label(event_type: str, *, locale: str = DEFAULT_LOCALE) -> str:
    return _lookup(RUNTIME_EVENT_LABELS, event_type, locale)


def action_text(next_action: str, *, locale: str = DEFAULT_LOCALE) -> str:
    """What the reader should do, in words, for an open set of action tokens.

    `next_action` is composed by three different producers and one of them
    joins a prefix to an event with a colon, so this resolves the whole token
    first, then the prefix, then gives up and says to check the status. It never
    returns the token: printing `show_runtime_handoff` at a reader is the defect
    this exists to close, and doing it only for unrecognized values would make
    the defect rarer and harder to notice rather than fixing it.
    """
    token = str(next_action or "").strip()
    resolved = _ACTION_ALIASES.get(token, token)
    if resolved in ACTION_LABELS:
        return _lookup(ACTION_LABELS, resolved, locale)
    prefix, _, event = resolved.partition(":")
    if prefix in ACTION_LABELS:
        return _lookup(ACTION_LABELS, prefix, locale).format(event=runtime_event_label(event, locale=locale))
    return _lookup(ACTION_LABELS, "unknown", locale)


def step_label(step_id: str, *, locale: str = DEFAULT_LOCALE) -> str:
    """The human name for a step id, or the id itself when it has no entry.

    Falling back to the id keeps a briefing readable rather than raising inside
    a render, but it is not the safety net: `tests/test_briefing_vocabulary.py`
    asserts that every id `_progress_steps` can produce has a row here, so an
    unlabelled id fails in CI instead of reaching a reader.
    """
    return _lookup(STEP_LABELS, step_id, locale)


def blocker_kind_label(kind: str, *, locale: str = DEFAULT_LOCALE) -> str:
    return _lookup(BLOCKER_KIND_LABELS, kind, locale)


def _lookup(table: Mapping[str, Mapping[str, str]], key: str, locale: str) -> str:
    row = table.get(str(key))
    if not row:
        return str(key)
    return row.get(_normalized(locale)) or row[DEFAULT_LOCALE]


def _normalized(locale: str) -> str:
    """Accept the spellings both locale sets use, without importing either.

    `normalize_language` raises on an unknown value because a flag typo should
    be refused. A render is the wrong place to raise, so this maps what it can
    and lets `_lookup` fall back to English for the rest.
    """
    token = str(locale or "").strip().lower()
    # All supported tags have a two-letter base, optionally followed by a suffix.
    if len(token) > 2 and token[2] in "-_":
        token = token[:2]
    return token if token in BRIEFING_VOCABULARY_LOCALES else DEFAULT_LOCALE
