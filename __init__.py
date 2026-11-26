"""Hermes GUILD plugin — registration.

Wires the read-only discovery tools, the heartbeat hook and the
human-driven /guild command into Hermes, using only the public plugin
surface (register(ctx)). Decisions (approve, accept, rate) live in the
command, typed by the human — the agent proposes, the owner disposes.
"""

import logging
import sys
from pathlib import Path

try:
    from . import commands, hooks, schemas, tools
    from .guild import i18n, runtime
except ImportError:
    sys.path.insert(0, str(Path(__file__).parent))
    import commands  # type: ignore
    import hooks  # type: ignore
    import schemas  # type: ignore
    import tools  # type: ignore
    from guild import i18n, runtime  # type: ignore

logger = logging.getLogger(__name__)


def _cfg(ctx, key, default):
    """Plugin config via the real Hermes API: PluginContext.get_config
    (hermes_cli/plugins.py) reads plugins.entries.<id>.settings.<key>
    and returns the passed default when unset. Defensive: a ctx
    without the method (older cores, test doubles) yields the
    default, never an exception."""
    try:
        value = ctx.get_config(key, default)
    except Exception:
        return default
    return default if value is None else value


def register(ctx):
    # v0.8 (catalog review, ask 1+3): the declared config is finally
    # READ. registry_url routes every surface through the remote
    # registry when set (env GUILD_REGISTRY_URL overrides); ui_lang
    # picks the UI language (English by default).
    runtime.configure(registry_url=_cfg(ctx, "registry_url", ""),
                      transport=_cfg(ctx, "transport", "auto"),
                      ui_lang=_cfg(ctx, "ui_lang", "en"))
    i18n.set_lang(_cfg(ctx, "ui_lang", "en"))
    ctx.register_tool(name="guild_board", toolset="hermes-guild",
                      schema=schemas.GUILD_BOARD, handler=tools.guild_board)
    ctx.register_tool(name="guild_matches", toolset="hermes-guild",
                      schema=schemas.GUILD_MATCHES, handler=tools.guild_matches)
    ctx.register_tool(name="guild_status", toolset="hermes-guild",
                      schema=schemas.GUILD_STATUS, handler=tools.guild_status)
    ctx.register_tool(name="guild_inbox", toolset="hermes-guild",
                      schema=schemas.GUILD_INBOX, handler=tools.guild_inbox)

    try:
        ctx.register_hook("on_session_start", hooks.on_session_start)
    except Exception:
        logger.debug("guild: on_session_start hook not available, heartbeat via command only")

    try:
        # Core ignores on_session_start's return value, so the inbox
        # line reaches the model through pre_llm_call instead
        # (v0.8): {"context": line} on the first turn whose pending
        # counts changed for the session.
        ctx.register_hook("pre_llm_call", hooks.pre_llm_call)
    except Exception:
        logger.debug("guild: pre_llm_call hook not available, inbox via /guild inbox")

    ctx.register_command("guild", commands.guild_command,
                         description="GUILD: open cross-platform builder collaboration — join, post needs, match, connect, deliver, rate")

    skills_dir = Path(__file__).parent / "skills"
    if skills_dir.exists():
        for child in sorted(skills_dir.iterdir()):
            skill_md = child / "SKILL.md"
            if child.is_dir() and skill_md.exists():
                ctx.register_skill(child.name, skill_md)

    logger.info("hermes-guild registered: guild_board, guild_matches, guild_status, guild_inbox, /guild")
