"""GUILD tool handlers — read views over the registry.

Hermes contract: (args: dict, **kwargs), always a JSON string, never
raise. Since v0.8 the registry is reached through the runtime client
factory (guild/runtime.py): the local SQLite registry, or the remote
registry at the configured `registry_url` — the tools don't know or
care which."""
from __future__ import annotations

import json

try:
    from .guild import i18n, runtime
    from .guild.paths import state_path
except ImportError:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    from guild import i18n, runtime
    from guild.paths import state_path


def guild_board(args: dict, **kwargs) -> str:
    try:
        client = runtime.get_client()
        try:
            posts = client.board()
            return json.dumps({"ok": True, "count": len(posts), "posts": posts},
                              ensure_ascii=False)
        finally:
            client.close()
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def guild_matches(args: dict, **kwargs) -> str:
    try:
        client = runtime.get_client()
        try:
            limit = int((args or {}).get("limit") or 3)
            found = client.matches_for((args or {}).get("post_id", ""), limit=limit)
            return json.dumps({"ok": True, "matches": found}, ensure_ascii=False)
        finally:
            client.close()
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def guild_inbox(args: dict, **kwargs) -> str:
    """The owner's inbox (v0.4): connections to decide, deliveries to
    review and new matches. Read-only — deciding stays with the human
    /guild command."""
    try:
        state = runtime.load_state()
        if not state.get("profile_id"):
            return json.dumps({"ok": True, "inbox": None,
                               "detail": i18n.t("tools.not_joined")},
                              ensure_ascii=False)
        client = runtime.get_client()
        try:
            return json.dumps({"ok": True, "inbox": client.inbox()},
                              ensure_ascii=False)
        finally:
            client.close()
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def guild_status(args: dict, **kwargs) -> str:
    try:
        client = runtime.get_client()
        try:
            st = client.status()
            return json.dumps({"ok": True, "me": st["me"], "network": st["network"]},
                              ensure_ascii=False)
        finally:
            client.close()
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
