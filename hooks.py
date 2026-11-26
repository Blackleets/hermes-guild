"""GUILD hooks.

At session start, the hook heartbeats (keeps the profile alive in the
registry: presence — online/recent/offline — derives from that
instant) and checks the owner's inbox.

Core IGNORES the return value of on_session_start, so the inbox line
also travels through `pre_llm_call` (v0.8, the catalog review's
recommendation): the first turn of a session whose inbox has pending
items gets the line as injected context — once per session per
pending-count change, so it never spams turn after turn. When the
inbox empties, the marker resets and a later item notifies again.
"""
from __future__ import annotations

import logging

try:
    from .guild import i18n, runtime
except ImportError:  # loaded as a flat package (tests, CLI)
    from guild import i18n, runtime

logger = logging.getLogger(__name__)


def _plural(n: int, one_key: str, many_key: str) -> str:
    return f"{n} {i18n.t(one_key if n == 1 else many_key)}"


def inbox_summary_line(inbox: dict) -> str | None:
    """The inbox line: "📥 GUILD: 1 connection and 1 delivery are
    waiting for your decision" (+ new matches when there are any), in
    the UI language. None when there is nothing pending."""
    counts = (inbox or {}).get("counts") or {}
    nc = int(counts.get("connections") or 0)
    nd = int(counts.get("deliveries") or 0)
    nm = int(counts.get("new_matches") or 0)
    parts = []
    if nc:
        parts.append(_plural(nc, "hook.conn_one", "hook.conn_many"))
    if nd:
        parts.append(_plural(nd, "hook.del_one", "hook.del_many"))
    line = None
    if parts:
        verbo = i18n.t("hook.wait_one" if (nc + nd) == 1 else "hook.wait_many")
        line = f"📥 GUILD: {i18n.t('hook.and').join(parts)} {verbo}"
    if nm:
        extra = (_plural(nm, "hook.match_one", "hook.match_many")
                 + " " + i18n.t("hook.for_needs"))
        line = f"{line} · {extra}" if line else f"📥 GUILD: {extra}"
    return line


def _pending_counts(inbox: dict) -> tuple[int, int, int]:
    counts = (inbox or {}).get("counts") or {}
    return (int(counts.get("connections") or 0),
            int(counts.get("deliveries") or 0),
            int(counts.get("new_matches") or 0))


def _my_inbox():
    """(client, inbox) for the joined profile, or (None, None).
    The caller closes the client."""
    state = runtime.load_state()
    if not state.get("profile_id"):
        return None, None
    client = runtime.get_client()
    try:
        return client, client.inbox()
    except Exception:
        client.close()
        raise


def on_session_start(**kwargs):
    try:
        state = runtime.load_state()
        if not state.get("profile_id"):
            return None
        client = runtime.get_client()
        try:
            client.heartbeat()
            return inbox_summary_line(client.inbox())
        finally:
            client.close()
    except Exception as exc:  # a hook must never break the session
        logger.debug("guild session-start hook failed: %s", exc)
    return None


# session_id -> pending-count tuple last notified about (pre_llm_call)
_notified: dict[str, tuple[int, int, int]] = {}


def pre_llm_call(session_id=None, **kwargs):
    """Inject the inbox line as context on the first turn where the
    pending counts changed for this session. Returns
    {"context": line} or None."""
    try:
        client, inbox = _my_inbox()
        if client is None:
            return None
        try:
            counts = _pending_counts(inbox)
            key = str(session_id or "default")
            if counts == (0, 0, 0):
                _notified.pop(key, None)
                return None
            if _notified.get(key) == counts:
                return None
            line = inbox_summary_line(inbox)
            if not line:
                return None
            _notified[key] = counts
            return {"context": line}
        finally:
            client.close()
    except Exception as exc:  # a hook must never break a turn
        logger.debug("guild pre_llm_call hook failed: %s", exc)
    return None
