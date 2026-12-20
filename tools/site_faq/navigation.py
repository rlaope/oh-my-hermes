"""Shared, static navigation for the central FAQ in every language."""

from html import escape

GROUPS = (
    ("what-is-omh", "everyday-use", "official", "what-is-omher", "other-projects", "no-code", "first-task"),
    ("install", "existing-hermes", "platforms", "setup-check", "update-stale"),
    ("models", "local-models", "license", "model-usage"),
    ("choose-skills", "workflows", "resume-work", "check-results", "restart-check"),
    ("omher-privacy", "diagnostics", "safe-report", "help"),
)
SHORTCUTS = ("setup-check", "update-stale", "resume-work", "help")
ENGLISH = {
    "topics": ["Getting started", "Installation and updates", "Models and cost", "Work and recovery", "Privacy and support"],
    "shortcuts": ["Check setup", "Update", "Resume work", "Get help"],
    "nav": "Browse questions",
    "quick": "Quick links",
}


def navigation(questions, labels):
    """Escape all labels. Only the anchors above may become links."""
    lines = [f'<nav class="faq-page__quick" aria-label="{escape(labels["quick"])}">']
    for key, title in zip(SHORTCUTS, labels["shortcuts"], strict=True):
        if key in questions:
            lines.append(f'  <a href="#{key}">{escape(title)}<span aria-hidden="true">↓</span></a>')
    name = escape(labels["nav"])
    lines.extend([
        '</nav>',
        f'<nav class="faq-page__toc" aria-label="{name}">',
        f'  <button hidden type="button" aria-expanded="true" aria-controls="faq-topics">{name}</button>',
        '  <div id="faq-topics">',
    ])
    for ids, label in zip(GROUPS, labels["topics"], strict=True):
        links = [f'      <li><a href="#{key}">{escape(questions[key])}</a></li>' for key in ids if key in questions]
        if links:
            lines.extend([f'    <strong>{escape(label)}</strong>', '    <ul>', *links, '    </ul>'])
    lines.extend(['  </div>', '</nav>'])
    return '\n      '.join(lines)
