"""GUILD dashboard backend — FastAPI router at /api/plugins/hermes-guild/.

Read-only: it serves the registry's view — your profile with its
dimensional reputation, the open board, the builders of the network
and the network stats. Opening the tab never writes anything and
never calls a model: every decision (join, post, approve, rate…)
still happens from the human-typed /guild command.

Since v0.8 the data comes through the runtime client factory
(guild/runtime.py): the local SQLite registry by default, or the
remote registry at the configured `registry_url`.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter()

_PLUGIN_ROOT = Path(__file__).parent.parent


def _load_core() -> None:
    """Load the plugin's `guild` core package from its folder WITHOUT
    touching sys.path. Putting the plugin root on sys.path (let alone
    first) would let the plugin's top-level modules (tools.py,
    hooks.py, commands.py) shadow Hermes core packages of the same
    name; loading by file location leaves the global import namespace
    exactly as it was."""
    if "guild" in sys.modules:
        return
    pkg_dir = _PLUGIN_ROOT / "guild"
    spec = importlib.util.spec_from_file_location(
        "guild", pkg_dir / "__init__.py",
        submodule_search_locations=[str(pkg_dir)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["guild"] = module
    spec.loader.exec_module(module)


_load_core()

from guild import runtime  # noqa: E402
from guild.taxonomy import canonical  # noqa: E402


@router.get("/status")
def status():
    client = runtime.get_client()
    try:
        state = runtime.load_state()
        me = client.me() if state.get("profile_id") else None
        builders = [{
            "handle": p["handle"], "display_name": p["display_name"],
            "platform": p["platform"], "skills_offered": p["skills_offered"],
            # v0.3: skills verified by accepted deliveries — marked
            # with ✓ in the offered list (compared in canonical form)
            # and also exposed raw.
            "verified_skills": p["verified_skills"],
            "skills_offered_display": [
                s + " ✓" if canonical(s) in p["verified_skills"] else s
                for s in p["skills_offered"]],
            "collaborations": p["collaborations"],
            # v0.4: presence derived from the heartbeat + availability.
            "presence": p["presence"], "availability": p["availability"],
            "last_seen": p["last_seen"],
            "reputation_score": p["reputation_score"],
            "ratings_count": p["ratings_count"],
            "reputation_detail": p["reputation_detail"],
            "paused": p["paused"], "suspended": p["suspended"],
        } for p in client.list_profiles()]
        builders.sort(key=lambda b: (-b["reputation_score"], b["handle"]))
        return JSONResponse({
            "ok": True,
            "me": me,
            "board": client.board()[:12],
            "builders": builders[:24],
            "network": client.stats(),
        })
    finally:
        client.close()
