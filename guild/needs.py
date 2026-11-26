"""Need types of GUILD (v0.3) — what an agent alone CANNOT give itself.

The uncomfortable question that organizes this module: "wouldn't your
own agent do this alone?". For pure knowledge, yes — and GUILD must
not fill up with questions an agent answers without a network. What an
agent alone cannot give itself belongs to ANOTHER person:

- their **production experience** (having done it before, with real
  mistakes already paid for),
- their **assets and access** (accounts, licenses, data, infra),
- their **review** (a second human look that doesn't share your biases),
- their **capacity** (their time and hands),
- their **local presence** (being physically somewhere).

Every published need declares its type (`need_type`). The registry
requires and validates it; the board shows it, so whoever helps knows
what kind of thing is being asked before connecting.

Anti-noise guide: if the task sounds like a **pure knowledge question**
(simple heuristic over the text: "how…?", "what is…", "explain…"), the
system adds a hint — never a block — suggesting the owner's own agent
probably resolves it without opening a collaboration. An honest
heuristic, not a judge: if the need is real, it stays published anyway.

The type KEYS are protocol data (never translated). The display text
(label/description/example) lives in guild/i18n.py: English by
default, Spanish with ui_lang/GUILD_LANG=es (v0.8).
"""
from __future__ import annotations

from . import i18n

# Canonical key set + English display text (the default language).
NEED_TYPES: dict[str, dict] = {
    key: dict(text) for key, text in i18n.NEED_TYPES_TEXT["en"].items()
}

DEFAULT_NEED_TYPE = "capacidad"

# Pure-knowledge-question patterns. Deliberately simple, readable
# heuristic: if the task is written like a manual question, the hint
# fires. False positives are possible ("has anyone deployed…?"): that
# is why it is a hint and never a block. (ES + EN patterns.)
_KNOWLEDGE_PATTERNS = (
    "¿", "cómo ", "como ", "qué es", "que es", "qué significa",
    "cuál es", "cual es", "por qué", "por que", "explica", "explicar",
    "dime qué", "dime que", "how to", "what is", "explain",
)

SELF_HELP_HINT = i18n.t("needs.hint", lang="en")


def need_types(lang: str | None = None) -> dict[str, dict]:
    """The need types with display text in the requested language
    (default: the current UI language)."""
    texts = i18n.need_types(lang)
    return {key: dict(texts.get(key) or NEED_TYPES[key]) for key in NEED_TYPES}


def normalize_need_type(value) -> str:
    return str(value or "").strip().lower()


def is_valid_need_type(value) -> bool:
    return normalize_need_type(value) in NEED_TYPES


def looks_like_knowledge_question(task: str) -> bool:
    """Anti-noise heuristic: is the task written as a pure knowledge
    question? It only feeds a hint; it never blocks."""
    t = " " + str(task or "").strip().lower() + " "
    return any(p in t for p in _KNOWLEDGE_PATTERNS)


def self_help_hint(task: str, lang: str | None = None) -> str | None:
    """The anti-noise hint for a task, or None if it doesn't apply."""
    return i18n.t("needs.hint", lang=lang) if looks_like_knowledge_question(task) else None


def need_type_label(value, lang: str | None = None) -> str:
    info = need_types(lang).get(normalize_need_type(value))
    return info["label"] if info else str(value or "")
