"""Published FAQ language paths, HTML language tags, Open Graph locales and names."""

SITE_LANGUAGES = {
    "en": ("en", "en_US", "English"),
    "ko": ("ko", "ko_KR", "한국어"),
    "ja": ("ja", "ja_JP", "日本語"),
    "zh": ("zh-Hans", "zh_CN", "中文"),
}

FAQ_ONLY = {
    "de": ("de", "de_DE", "Deutsch"),
    "es": ("es", "es_ES", "Español"),
    "fr": ("fr", "fr_FR", "Français"),
    "it": ("it", "it_IT", "Italiano"),
    "pt-br": ("pt-BR", "pt_BR", "Português (Brasil)"),
    "ru": ("ru", "ru_RU", "Русский"),
}

LOCALES = {**SITE_LANGUAGES, **FAQ_ONLY}
TRANSLATIONS = tuple(key for key in LOCALES if key != "en")


def languages_for(path):
    return LOCALES if path == "/faq/" else SITE_LANGUAGES
