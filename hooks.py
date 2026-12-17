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
import time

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
    nc, nd, nm = _pending_counts(inbox)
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


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, min(10 ** 6, int(value))) if value == value else 0


def _pending_counts(inbox: dict) -> tuple[int, int, int]:
    counts = (inbox or {}).get("counts") if isinstance(inbox, dict) else {}
    counts = counts if isinstance(counts, dict) else {}
    return (_count(counts.get("connections")),
            _count(counts.get("deliveries")),
            _count(counts.get("new_matches")))


HOOK_TIMEOUT = 2.5       # TOTAL hook budget, all calls included
CACHE_TTL = 60.0         # remote inbox: at most one call a minute
BACKOFF_TTL = 300.0      # after a failure, leave the registry alone
_cache: dict = {}  # (origin, profile_id) -> entry: never across profiles


def _my_inbox(timeout=HOOK_TIMEOUT):
    """(client, inbox) or (None, None); caller closes the client.
    Remote: 2.5s timeout, 60s cache, 5-minute backoff after a
    failure. Local SQLite is fast and read fresh. Only COUNTS ever
    leave this module — no third-party text enters the context."""
    state = runtime.bound_state()
    if not state.get("profile_id"):
        return None, None
    remote = bool(runtime.registry_url())
    now = time.monotonic()
    entry = _cache.setdefault((runtime.current_origin(), state["profile_id"]),
                              {"at": 0.0, "inbox": None, "fail_until": 0.0})
    if remote and now < entry["fail_until"]:
        return None, None
    client = runtime.get_client(timeout=max(0.1, timeout))
    if remote and entry["inbox"] is not None and now - entry["at"] < CACHE_TTL:
        return client, entry["inbox"]
    try:
        inbox = client.inbox()
    except Exception:
        if remote:
            entry["fail_until"] = now + BACKOFF_TTL
        client.close()
        raise
    if remote:
        entry.update(at=now, inbox=inbox)
    return client, inbox


def on_session_start(**kwargs):
    try:
        state = runtime.bound_state()
        if not state.get("profile_id"):
            return None
        started = time.monotonic()
        client = runtime.get_client(timeout=HOOK_TIMEOUT)
        try:
            client.heartbeat()
        finally:
            client.close()
        remaining = HOOK_TIMEOUT - (time.monotonic() - started)
        if remaining <= 0.1:
            return None   # heartbeat ate the budget; the turn goes on
        client, inbox = _my_inbox(timeout=remaining)
        if client is None:
            return None
        try:
            return inbox_summary_line(inbox)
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
