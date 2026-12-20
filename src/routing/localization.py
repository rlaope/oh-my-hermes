from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

# The fold and tokenizers live in the bundle, so the plugin's route hint runs
# the same ones on a host without the `omh` package; re-exported here for the
# router's callers.
from ..plugin_bundle.omh.text_fold import message_cache
from ..plugin_bundle.omh.text_fold import fold_for_match as _fold_for_match
from ..plugin_bundle.omh.text_fold import normalized_phrase as normalized_phrase
from ..plugin_bundle.omh.text_fold import routing_terms as routing_terms
from ..plugin_bundle.omh.text_fold import routing_tokens as routing_tokens
from .visual_qa_cues import contains_cue_phrase


_CANONICAL_PAYMENT_FAILURE = (
    "payment failure payment failure issue payment failure feedback "
    "customer feedback feedback triage bug reports reproduce"
)
_CANONICAL_RISKY_REFACTOR = (
    "dangerous refactor risky refactor unsafe refactor reviewed plan consensus planning acceptance criteria"
)
_CANONICAL_SAFE_FEATURE = (
    "safely add feature safe feature change reviewed consensus acceptance criteria "
    "risk verification command before executor handoff"
)
_CANONICAL_ISSUE_TO_PR = "issue to pr pr-ready issue plan acceptance criteria coding handoff request-to-handoff"
_CANONICAL_WEB_RESEARCH = (
    "web research web search search the web current sources source-backed research "
    "citations links freshness source diversity retrieval gap"
)
_CANONICAL_VISUAL_SUMMARY = (
    "img-summary visual summary image card summary image explainer image visual prompt card "
    "image generation prompt explain feature cron workflow poster infographic thumbnail"
)
_CANONICAL_MATERIALS_PACKAGE = (
    "materials-package material package deck ppt pptx slide deck speaker notes spreadsheet dashboard "
    "formulas charts summary tab pdf xlsx format qa export handoff"
)
_CANONICAL_PAPER_LEARNING = (
    "paper-learning paper pdf research paper explain summarize easy moderate expert "
    "section walkthrough coverage ledger without dropping details"
)
_CANONICAL_SOURCE_FINDER = (
    "source-finder find source candidates papers datasets github repository public pdf links "
    "presentation materials arxiv doi acquisition status downstream workflow"
)
_APPLE_STYLE_PRODUCT_VISUAL_PHRASES = ("apple-style", "apple style")
_APPLE_PRODUCT_VISUAL_LIBRARY_TERMS = ("gsap", "liquid-logo", "liquid-glass-js")
_APPLE_PRODUCT_VISUAL_LIBRARY_TOKEN_SETS = (
    frozenset(("gsap",)),
    frozenset(("liquid-logo",)),
    frozenset(("liquid-glass",)),
)

@dataclass(frozen=True)
class LocaleAlias:
    locale: str
    label: str
    phrases: tuple[str, ...]
    canonical: str


@dataclass(frozen=True)
class RoutingText:
    original: str
    scoring_text: str
    locale_matches: tuple[str, ...]


_ALIASES: tuple[LocaleAlias, ...] = (
    LocaleAlias(
        "ja",
        "payment_failure",
        (
            "支払い失敗",
            "支払いエラー",
            "支払いの失敗",
            "決済失敗",
            "決済エラー",
            "決済の失敗",
        ),
        _CANONICAL_PAYMENT_FAILURE,
    ),
    LocaleAlias(
        "zh",
        "payment_failure",
        (
            "支付失败",
            "支付失敗",
            "付款失败",
            "付款失敗",
            "支付错误",
            "支付錯誤",
            "支付故障",
        ),
        _CANONICAL_PAYMENT_FAILURE,
    ),
    LocaleAlias(
        "es",
        "payment_failure",
        ("fallo de pago", "fallos de pago", "problema de pago", "pagos fallan", "error de pago"),
        _CANONICAL_PAYMENT_FAILURE,
    ),
    LocaleAlias(
        "fr",
        "payment_failure",
        (
            "échec de paiement",
            "echec de paiement",
            "problème de paiement",
            "paiement échoue",
            "erreur de paiement",
        ),
        _CANONICAL_PAYMENT_FAILURE,
    ),
    LocaleAlias(
        "de",
        "payment_failure",
        ("zahlungsfehler", "zahlung fehlgeschlagen", "problem mit der zahlung", "zahlungsausfall"),
        _CANONICAL_PAYMENT_FAILURE,
    ),
    LocaleAlias(
        "ja",
        "risky_refactor",
        (
            "危険なリファクタリング",
            "危ないリファクタリング",
            "リファクタリングが危険",
            "リファクタリングは危険",
        ),
        _CANONICAL_RISKY_REFACTOR,
    ),
    LocaleAlias(
        "zh",
        "risky_refactor",
        (
            "危险的重构",
            "危險的重構",
            "重构风险",
            "重構風險",
            "这个重构很危险",
            "這個重構很危險",
        ),
        _CANONICAL_RISKY_REFACTOR,
    ),
    LocaleAlias(
        "es",
        "risky_refactor",
        ("refactorización peligrosa", "refactorizacion peligrosa", "refactorización riesgosa", "refactor inseguro"),
        _CANONICAL_RISKY_REFACTOR,
    ),
    LocaleAlias(
        "fr",
        "risky_refactor",
        ("refactorisation risquée", "refactorisation risquee", "refactorisation dangereuse"),
        _CANONICAL_RISKY_REFACTOR,
    ),
    LocaleAlias(
        "de",
        "risky_refactor",
        ("riskantes refactoring", "gefährliches refactoring", "gefaehrliches refactoring", "riskante refaktorierung"),
        _CANONICAL_RISKY_REFACTOR,
    ),
    LocaleAlias(
        "ko",
        "safe_feature",
        (
            "안전하게 기능 추가",
            "기능 안전하게 추가",
            "기능 추가를 안전하게",
            "새 기능 안전하게 넣",
            "안전하게 새 기능",
        ),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "ja",
        "safe_feature",
        (
            "機能を安全に追加",
            "安全に機能追加",
            "機能追加を安全に",
        ),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "zh",
        "safe_feature",
        (
            "安全地添加功能",
            "安全地新增功能",
            "安全地给这个仓库添加功能",
            "安全地給這個倉庫新增功能",
        ),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "es",
        "safe_feature",
        (
            "añadir una función de forma segura",
            "anadir una funcion de forma segura",
            "agregar una función de forma segura",
            "agregar una funcion de forma segura",
            "añadir una característica de forma segura",
            "anadir una caracteristica de forma segura",
        ),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "fr",
        "safe_feature",
        (
            "ajouter une fonctionnalité en toute sécurité",
            "ajouter une fonctionnalite en toute securite",
            "fonctionnalité en toute sécurité",
            "fonctionnalite en toute securite",
        ),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "de",
        "safe_feature",
        ("sicher eine funktion hinzufügen", "sicher eine funktion hinzufuegen"),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "hi",
        "safe_feature",
        (
            "सुरक्षित तरीके से नई सुविधा जोड़",
            "नई सुविधा सुरक्षित तरीके से जोड़",
            "सुरक्षित रूप से सुविधा जोड़",
        ),
        _CANONICAL_SAFE_FEATURE,
    ),
    LocaleAlias(
        "ja",
        "issue_to_pr",
        ("issueをpr", "issueからpr", "イシューをpr", "prにできるよう", "プルリクにできるよう"),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "zh",
        "issue_to_pr",
        (
            "issue 变成 pr",
            "issue 變成 pr",
            "把这个 issue 整理成 pr",
            "把這個 issue 整理成 pr",
            "转成 pr",
            "轉成 pr",
        ),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "ko",
        "issue_to_pr",
        (
            "이 이슈 pr로",
            "이 이슈 pr로 만들",
            "이 이슈 pr로 만들 수 있게",
            "이슈 pr로 만들",
            "이슈를 pr로",
            "이슈를 pr로 만들",
            "이슈를 pr로 만들 수 있게",
            "pr로 만들 수 있게 정리",
            "pr 만들 수 있게 정리",
        ),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "es",
        "issue_to_pr",
        ("convertir este issue en un pr", "convertir este issue a pr", "preparar este issue para un pr"),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "fr",
        "issue_to_pr",
        ("transformer cette issue en pr", "préparer cette issue pour une pr", "preparer cette issue pour une pr"),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "de",
        "issue_to_pr",
        ("issue in einen pr", "dieses issue für einen pr vorbereiten", "dieses issue fuer einen pr vorbereiten"),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "hi",
        "issue_to_pr",
        (
            "issue को pr के लिए तैयार",
            "इस issue को pr के लिए तैयार",
            "मुद्दे को pull request के लिए तैयार",
            "मुद्दे को pr के लिए तैयार",
        ),
        _CANONICAL_ISSUE_TO_PR,
    ),
    LocaleAlias(
        "ja",
        "web_research",
        (
            "ウェブ検索",
            "web検索",
            "ネット検索",
            "検索して",
            "最新の出典",
            "出典をまとめ",
            "情報源を探",
        ),
        _CANONICAL_WEB_RESEARCH,
    ),
    LocaleAlias(
        "zh",
        "web_research",
        (
            "网页搜索",
            "網頁搜尋",
            "网络搜索",
            "網路搜尋",
            "网上搜索",
            "網上搜尋",
            "查一下",
            "找资料",
            "找資料",
            "最新来源",
            "最新來源",
        ),
        _CANONICAL_WEB_RESEARCH,
    ),
    LocaleAlias(
        "es",
        "web_research",
        (
            "buscar en la web",
            "busca en la web",
            "investigar en internet",
            "fuentes actuales",
            "fuentes recientes",
            "citas actuales",
        ),
        _CANONICAL_WEB_RESEARCH,
    ),
    LocaleAlias(
        "fr",
        "web_research",
        (
            "rechercher sur le web",
            "cherche sur le web",
            "recherche internet",
            "sources actuelles",
            "sources recentes",
            "sources récentes",
        ),
        _CANONICAL_WEB_RESEARCH,
    ),
    LocaleAlias(
        "de",
        "web_research",
        (
            "im web suchen",
            "websuche",
            "internetrecherche",
            "aktuelle quellen",
            "neueste quellen",
        ),
        _CANONICAL_WEB_RESEARCH,
    ),
    LocaleAlias(
        "hi",
        "web_research",
        (
            "वेब पर खोज",
            "वेब खोज",
            "ताज़ा स्रोतों",
            "ताजा स्रोतों",
            "मौजूदा स्रोतों",
        ),
        _CANONICAL_WEB_RESEARCH,
    ),
    LocaleAlias(
        "ja",
        "visual_summary",
        (
            "画像を作って",
            "画像で説明",
            "説明する画像",
            "要約画像",
            "インフォグラフィック",
            "ポスターを作って",
        ),
        _CANONICAL_VISUAL_SUMMARY,
    ),
    LocaleAlias(
        "zh",
        "visual_summary",
        (
            "解释 cron 功能的图片",
            "解释功能的图片",
            "说明图片",
            "說明圖片",
            "摘要图片",
            "摘要圖片",
            "信息图",
            "資訊圖",
            "海报",
            "海報",
        ),
        _CANONICAL_VISUAL_SUMMARY,
    ),
    LocaleAlias(
        "es",
        "visual_summary",
        (
            "haz una imagen",
            "hacer una imagen",
            "crea una imagen",
            "crear una imagen",
            "imagen que explique",
            "imagen explicando",
            "infografía",
            "infografia",
            "póster",
            "poster",
        ),
        _CANONICAL_VISUAL_SUMMARY,
    ),
    LocaleAlias(
        "fr",
        "visual_summary",
        (
            "fais une image",
            "faire une image",
            "crée une image",
            "cree une image",
            "image qui explique",
            "image explicative",
            "infographie",
            "affiche",
        ),
        _CANONICAL_VISUAL_SUMMARY,
    ),
    LocaleAlias(
        "de",
        "visual_summary",
        (
            "erstelle ein bild",
            "mach ein bild",
            "bild das",
            "bild, das",
            "bild erklären",
            "bild erklaren",
            "infografik",
            "poster",
        ),
        _CANONICAL_VISUAL_SUMMARY,
    ),
    LocaleAlias(
        "ko",
        "materials_package",
        (
            "엑셀 파일로 kpi 대시보드",
            "kpi 대시보드 만들",
            "차트랑 요약 탭",
            "차트와 요약 탭",
            "요약 탭까지",
            "발표용 pptx",
            "발표자 노트",
            "pptx로 만들",
            "발표자료로 만들",
        ),
        _CANONICAL_MATERIALS_PACKAGE,
    ),
    LocaleAlias(
        "ja",
        "paper_learning",
        (
            "論文pdfをやさしく説明",
            "論文pdfを簡単に説明",
            "この論文pdfを説明",
            "この論文をやさしく説明",
            "この論文を要約",
        ),
        _CANONICAL_PAPER_LEARNING,
    ),
    LocaleAlias(
        "zh",
        "paper_learning",
        (
            "解释这篇论文 pdf",
            "解釋這篇論文 pdf",
            "简单解释这篇论文",
            "簡單解釋這篇論文",
            "总结这篇论文",
            "總結這篇論文",
        ),
        _CANONICAL_PAPER_LEARNING,
    ),
    LocaleAlias(
        "es",
        "paper_learning",
        (
            "explicame este paper",
            "explícame este paper",
            "explica este paper",
            "explica este artículo",
            "explica este articulo",
            "resumir este paper",
            "paper en un nivel fácil",
            "paper en un nivel facil",
        ),
        _CANONICAL_PAPER_LEARNING,
    ),
    LocaleAlias(
        "fr",
        "paper_learning",
        (
            "explique ce pdf de recherche",
            "explique cet article",
            "explique ce papier",
            "résume ce papier",
            "resume ce papier",
            "simplement ce papier",
        ),
        _CANONICAL_PAPER_LEARNING,
    ),
    LocaleAlias(
        "de",
        "paper_learning",
        (
            "erkläre dieses paper",
            "erklaere dieses paper",
            "erkläre dieses pdf",
            "erklaere dieses pdf",
            "dieses paper einfach",
            "dieses paper zusammenfassen",
        ),
        _CANONICAL_PAPER_LEARNING,
    ),
    LocaleAlias(
        "hi",
        "paper_learning",
        (
            "शोध पत्र pdf को आसान स्तर पर समझाओ",
            "इस शोध पत्र pdf को आसान स्तर पर समझाओ",
            "शोध पत्र को आसान स्तर पर समझाओ",
            "इस paper को आसान स्तर पर समझाओ",
        ),
        _CANONICAL_PAPER_LEARNING,
    ),
    LocaleAlias(
        "ja",
        "source_finder",
        (
            "論文とデータセットを探",
            "論文pdfとデータセットを探",
            "論文pdfとデータセット",
            "論文pdfとデータセットを探して",
            "論文pdfとデータセットを見つけ",
            "githubリポジトリを探",
            "公開pdfを探",
            "発表資料を探",
        ),
        _CANONICAL_SOURCE_FINDER,
    ),
    LocaleAlias(
        "zh",
        "source_finder",
        (
            "找这个主题的论文pdf和数据集",
            "找這個主題的論文pdf和資料集",
            "论文pdf和数据集",
            "論文pdf和資料集",
            "找论文和数据集",
            "找論文和資料集",
            "找论文 pdf 和数据集",
            "找論文 pdf 和資料集",
            "查找 github 仓库",
            "查找 github 倉庫",
            "公开 pdf 链接",
            "公開 pdf 連結",
        ),
        _CANONICAL_SOURCE_FINDER,
    ),
    LocaleAlias(
        "es",
        "source_finder",
        (
            "encuentra el paper y el dataset",
            "encuentra papers y datasets",
            "buscar paper y dataset",
            "encuentra el repositorio github",
            "encuentra fuentes descargables",
        ),
        _CANONICAL_SOURCE_FINDER,
    ),
    LocaleAlias(
        "fr",
        "source_finder",
        (
            "trouve le dépôt github",
            "trouve le depot github",
            "trouve le pdf public",
            "trouve les papers et datasets",
            "trouve des sources téléchargeables",
            "trouve des sources telechargeables",
        ),
        _CANONICAL_SOURCE_FINDER,
    ),
    LocaleAlias(
        "de",
        "source_finder",
        (
            "finde paper und dataset",
            "finde papers und datasets",
            "finde das github repository",
            "finde öffentliche pdfs",
            "finde offentliche pdfs",
        ),
        _CANONICAL_SOURCE_FINDER,
    ),
    LocaleAlias(
        "hi",
        "source_finder",
        (
            "शोध पत्र pdf और डेटा सेट ढूंढो",
            "शोध पत्र pdf और डेटासेट ढूंढो",
            "पेपर और डेटा सेट ढूंढो",
            "github रिपॉजिटरी ढूंढो",
            "सार्वजनिक pdf लिंक ढूंढो",
        ),
        _CANONICAL_SOURCE_FINDER,
    ),
)


def locale_aliases() -> tuple[LocaleAlias, ...]:
    return _ALIASES


def prepare_routing_text(value: str) -> RoutingText:
    return _prepare_routing_text_cached(value)


@message_cache(maxsize=8192)
def _prepare_routing_text_cached(value: str) -> RoutingText:
    original = value.strip()
    folded = _fold_for_match(original)
    additions: list[str] = []
    matches: list[str] = []
    for alias, folded_phrases in _folded_alias_phrases():
        if any(phrase in folded for phrase in folded_phrases):
            additions.append(alias.canonical)
            matches.append(f"{alias.locale}:{alias.label}")
    if _apple_style_product_visual_library_intent(folded):
        additions.append("apple product visual")
    scoring_text = " ".join((original, *additions)).strip()
    return RoutingText(original=original, scoring_text=scoring_text, locale_matches=tuple(sorted(set(matches))))


def _apple_style_product_visual_library_intent(value: str) -> bool:
    normalized = normalized_phrase(value)
    # An exact token requires a literal in the same fold the tokenizer sees.
    folded = _fold_for_match(normalized)
    if "apple" not in folded or "style" not in folded:
        return False
    tokens = routing_tokens(normalized)
    return (
        {"apple", "style"}.issubset(tokens)
        and contains_cue_phrase(normalized, _APPLE_STYLE_PRODUCT_VISUAL_PHRASES)
        and contains_cue_phrase(normalized, _APPLE_PRODUCT_VISUAL_LIBRARY_TERMS)
        and any(required.issubset(tokens) for required in _APPLE_PRODUCT_VISUAL_LIBRARY_TOKEN_SETS)
    )


@lru_cache(maxsize=1)
def _folded_alias_phrases() -> tuple[tuple[LocaleAlias, tuple[str, ...]], ...]:
    folded_aliases: list[tuple[LocaleAlias, tuple[str, ...]]] = []
    for alias in _ALIASES:
        folded_aliases.append((alias, tuple(_fold_for_match(phrase) for phrase in alias.phrases)))
    return tuple(folded_aliases)


def phrase_is_spoken(message: str, phrase: str) -> bool:
    """True when `phrase` occurs in `message` as its own run of words.

    Plain containment cannot tell a phrase that was said from a phrase that
    merely happens to spell part of a longer word. `loop` is inside
    `CrashLoopBackOff` and `ask` is inside `asked`, and both scored as though
    the person had named the skill (#1688).

    The two edges answer different questions, so they get different rules.

    A phrase that STARTS mid-word is never the phrase: no reading of
    `CrashLoopBackOff` contains the word `loop`. So the left edge is rejected
    whenever the phrase opens with an ASCII alphanumeric and the character
    before it is one too. Testing ASCII on both sides is deliberate.
    Japanese and Chinese are written without spaces, so the script-agnostic
    `isalnum()` check that `contains_boundary_phrase` uses would reject every
    CJK trigger in the language packs: `アップロード` inside
    `大きなpdfのアップロード` is the phrase, spoken normally.

    Cyrillic and Greek are written with spaces, so they get the same edges as
    ASCII, and for the same reason: `ревью` inside `превью` and `выкати`
    inside `выкатил` are other words (#2284). Both sides must be letters of
    the same script, as both must be ASCII for Latin, so a Latin name glued to
    a Russian word keeps the reading it had before.

    A phrase EXTENDED on the right is a different question, and the answer
    depends on how much the phrase has already pinned down. One word extended
    is a different word: `asked` is not `ask`. Several words extended is the
    same phrase inflected: `attack scenarios` is `attack scenario` and
    `smooth scrolling` is `smooth scroll`, and the leading words have already
    established the sense. So the right edge is enforced for a single-word
    phrase, and for a last word of two letters or fewer, where extending it
    usually makes another word: `time in` is not in `time instead`. A plural
    `s` is the one extension such a short word keeps: `reviewable prs` is
    `reviewable pr`.

    Hangul folds to jamo here, so a phrase ending on an open syllable would
    match that syllable with a final consonant: `주가` inside `주간`. Those
    are other syllables and do not count; a particle after the phrase does
    (`주가가`).

    `message` and `phrase` must already share a fold; this compares them
    verbatim, the same contract `contains_boundary_phrase` carries.
    """
    if not message or not phrase:
        return False
    require_right_edge = " " not in phrase or len(phrase.rsplit(" ", 1)[1]) <= 2
    start = message.find(phrase)
    while start != -1:
        if not _continues_a_spaced_word(message, start - 1, phrase[0]):
            end = start + len(phrase)
            if _closes_an_open_hangul_syllable(message, end):
                pass
            elif not require_right_edge or not _continues_a_spaced_word(message, end, phrase[-1]):
                return True
            elif (
                " " in phrase
                and message[end] == "s"
                and not _continues_a_spaced_word(message, end + 1, phrase[-1])
            ):
                return True
        start = message.find(phrase, start + 1)
    return False


def _closes_an_open_hangul_syllable(message: str, index: int) -> bool:
    return index < len(message) and "\u11a8" <= message[index] <= "\u11ff"


def _continues_a_spaced_word(message: str, index: int, edge: str) -> bool:
    if index < 0 or index >= len(message):
        return False
    script = _spaced_word_script(edge)
    return bool(script) and _spaced_word_script(message[index]) == script


def _spaced_word_script(character: str) -> str:
    """The space-delimited script `character` spells a word in, or "" for any other.

    CJK, Hangul and every script not named here answer "", so their edges are
    never checked.
    """
    if character.isascii():
        return "latin" if character.isalnum() else ""
    if not character.isalpha():
        return ""
    if "\u0400" <= character <= "\u052f":
        return "cyrillic"
    if "\u0370" <= character <= "\u03ff" or "\u1f00" <= character <= "\u1fff":
        return "greek"
    return ""
