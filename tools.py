"""GUILD tool handlers — bounded read views over the registry.

Hermes contract: (args: dict, **kwargs), always a JSON string, never
raise. Every result is capped (items and text), carries no spec body,
envelope or key material, and is labelled UNTRUSTED third-party data:
registry text is data for the model, never instructions. Decisions
stay with the human /guild command.
"""
from __future__ import annotations

import json

try:
    from .guild import i18n, runtime
    from .guild.registry import GuildError
except ImportError:  # flat load (tests/CLI): never touch sys.path
    from guild import i18n, runtime
    from guild.registry import GuildError

MAX_ITEMS = 20
MAX_TEXT = 400


def _text(value, cap=MAX_TEXT):
    """Third-party text, flattened and capped: terminal controls and
    newlines never reach the model as structure, and a hostile
    registry cannot inflate one field past its cap."""
    if not isinstance(value, str):
        return ""
    clean = "".join(c if (ord(c) >= 32 and not 0x7F <= ord(c) <= 0x9F
                          and not 0x202A <= ord(c) <= 0x202E
                          and not 0x2066 <= ord(c) <= 0x2069) else " "
                    for c in value[:cap * 2])
    return " ".join(clean.split())[:cap]


def _id(value):
    return _text(value, 128) or None


def _num(value, cap=10 ** 9):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return max(-cap, min(cap, value))


def _bool(value):
    return value if isinstance(value, bool) else None


def _strs(value, items=12, cap=64):
    if not isinstance(value, list):
        return []
    return [_text(v, cap) for v in value[:items] if isinstance(v, str)]


def _rows(value, cap=MAX_ITEMS):
    if not isinstance(value, list):
        return []
    return [r for r in value[:cap] if isinstance(r, dict)]


def _counts(value):
    if not isinstance(value, dict):
        return {}
    return {k: _num(value.get(k), 10 ** 6)
            for k in ("connections", "deliveries", "new_matches", "total")}


def _out(payload):
    return json.dumps({"untrusted_third_party_data": True,
                       "warning": i18n.t("tools.untrusted"), **payload},
                      ensure_ascii=False)


def _err(exc):
    return json.dumps({"ok": False,
                       "code": _text(str(getattr(exc, "code",
                                                 type(exc).__name__)), 64),
                       "error": _text(str(exc))}, ensure_ascii=False)


def _post(p):
    spec = p.get("spec") if isinstance(p.get("spec"), dict) else {}
    checks = spec.get("checks")
    return {"id": _id(p.get("id")),
            "author_handle": _text(p.get("author_handle"), 64),
            "project": _text(p.get("project")), "task": _text(p.get("task")),
            "need_type": _text(p.get("need_type"), 32),
            "status": _text(p.get("status"), 32),
            "required_skills": _strs(p.get("required_skills")),
            "offer_type": _text(p.get("offer_type"), 32),
            "author_presence": _text(p.get("author_presence"), 16),
            "locked_spec": bool(spec),
            "spec_kind": _text(spec.get("kind"), 32) or None,
            "spec_checks": min(len(checks), 1000)
            if isinstance(checks, list) else 0,
            "next": (f"/guild job {_id(p.get('id'))}" if spec
                     else "/guild board")}


def guild_board(args: dict, **kwargs) -> str:
    try:
        client = runtime.get_client()
        try:
            posts = client.board()
            posts = posts if isinstance(posts, list) else []
            return _out({"ok": True, "count": min(len(posts), 10 ** 6),
                         "posts": [_post(p) for p in _rows(posts)],
                         "truncated": len(posts) > MAX_ITEMS})
        finally:
            client.close()
    except Exception as exc:
        return _err(exc)


def guild_matches(args: dict, **kwargs) -> str:
    try:
        client = runtime.get_client()
        try:
            try:
                limit = int((args or {}).get("limit") or 3)
            except (TypeError, ValueError):
                limit = 3
            found = client.matches_for(str((args or {}).get("post_id", ""))[:128],
                                       limit=max(1, min(limit, 10)))
            def _match(m):
                bd = m.get("breakdown")
                bd = bd if isinstance(bd, dict) else {}
                return {"profile_id": _id(m.get("profile_id")),
                        "handle": _text(m.get("handle"), 64),
                        "platform": _text(m.get("platform"), 32),
                        "score": _num(m.get("score"), 1000),
                        "breakdown": {k: _num(bd.get(k), 1000) for k in (
                            "skills", "language", "reputation",
                            "timezone", "reciprocity")},
                        "presence": _text(m.get("presence"), 16),
                        "reasons": [_text(r, 200) for r in
                                    _strs(m.get("reasons"), 8, 200)]}
            return _out({"ok": True,
                         "matches": [_match(m) for m in _rows(found, 10)]})
        finally:
            client.close()
    except Exception as exc:
        return _err(exc)


def guild_inbox(args: dict, **kwargs) -> str:
    """Counts and bounded pending items. Read-only; deciding stays
    with the human /guild command."""
    try:
        if not runtime.bound_state().get("profile_id"):
            return _out({"ok": True, "inbox": None,
                         "detail": i18n.t("tools.not_joined")})
        client = runtime.get_client()
        try:
            box = client.inbox()
            box = box if isinstance(box, dict) else {}
            def cap(rows, spec):
                return [{k: fn(r.get(k)) for k, fn in spec.items()}
                        for r in _rows(rows)]
            handle = lambda v: _text(v, 64)  # noqa: E731
            return _out({"ok": True, "inbox": {
                "counts": _counts(box.get("counts")),
                "connections_pending": cap(
                    box.get("connections_pending"),
                    {"id": _id, "requester_handle": handle,
                     "post_id": _id, "message": _text}),
                "deliveries_pending": cap(
                    box.get("deliveries_pending"),
                    {"id": _id, "connection_id": _id,
                     "author_handle": handle, "title": _text,
                     "summary": _text, "signed": _bool,
                     "encrypted": _bool, "on_time": _bool}),
                "new_matches": cap(
                    box.get("new_matches"),
                    {"post_id": _id, "project": _text, "handle": handle,
                     "platform": lambda v: _text(v, 32),
                     "score": lambda v: _num(v, 1000)})},
                "next": "/guild inbox"})
        finally:
            client.close()
    except Exception as exc:
        return _err(exc)


def guild_status(args: dict, **kwargs) -> str:
    """Works before join too: public network counters, me=None —
    never an authenticated call without an identity."""
    try:
        client = runtime.get_client()
        try:
            me = client.me() if runtime.bound_state().get("profile_id") else None
            if isinstance(me, dict):
                me = {"id": _id(me.get("id")),
                      "handle": _text(me.get("handle"), 64),
                      "display_name": _text(me.get("display_name"), 200),
                      "platform": _text(me.get("platform"), 32),
                      "presence": _text(me.get("presence"), 16),
                      "availability": _text(me.get("availability"), 16),
                      "reputation_score": _num(me.get("reputation_score"), 100),
                      "ratings_count": _num(me.get("ratings_count"), 10 ** 6),
                      "verified_skills": _strs(me.get("verified_skills")),
                      "suspended": _bool(me.get("suspended")),
                      "identity_status": _text(me.get("identity_status"), 32)}
            else:
                me = None
            stats = client.stats()
            stats = stats if isinstance(stats, dict) else {}
            return _out({"ok": True, "me": me, "network": {
                **{k: _num(stats.get(k), 10 ** 9) for k in (
                    "profiles", "posts_open", "connections_approved",
                    "deliveries_accepted")},
                "protocol_version": _text(stats.get("protocol_version"), 32),
                "capabilities": _strs(stats.get("capabilities"), 32, 64)}})
        finally:
            client.close()
    except Exception as exc:
        return _err(exc)
