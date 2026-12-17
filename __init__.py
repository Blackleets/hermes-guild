"""Hermes GUILD plugin — registration.

Wires the read-only discovery tools, the heartbeat hook and the
human-driven /guild command into Hermes, using only the public plugin
surface (register(ctx)). Decisions (approve, accept, rate) live in the
command, typed by the human — the agent proposes, the owner disposes.
"""

import inspect
import logging
from pathlib import Path

try:
    from . import commands, hooks, schemas, tools
    from .guild import i18n, runtime
except ImportError:  # flat load: never touch sys.path (tools.py would shadow core)
    import commands  # type: ignore
    import hooks  # type: ignore
    import schemas  # type: ignore
    import tools  # type: ignore
    from guild import i18n, runtime  # type: ignore

logger = logging.getLogger(__name__)


def _cfg(ctx, key, default):
    """Plugin config via PluginContext.get_config. A ctx WITHOUT the
    method (old core, test double) yields the default; a get_config
    that raises, or a value of the wrong type, fails LOUD — config
    must never silently become "local registry, English"."""
    get = getattr(ctx, "get_config", None)
    if get is None:
        return default
    value = get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"hermes-guild config {key} must be text, "
                         f"got {type(value).__name__}")
    return value


def register(ctx):
    # v0.8 (catalog review, ask 1+3): the declared config is finally
    # READ. registry_url routes every surface through the remote
    # registry when set (env GUILD_REGISTRY_URL overrides); ui_lang
    # picks the UI language (English by default).
    transport = _cfg(ctx, "transport", "relay").strip().lower()
    if transport not in ("relay", "peer", "auto"):
        raise ValueError(f"hermes-guild transport {transport!r}: use relay|peer")
    ui_lang = _cfg(ctx, "ui_lang", "en").strip().lower()
    if ui_lang not in ("en", "es"):
        raise ValueError(f"hermes-guild ui_lang {ui_lang!r}: use en|es")
    runtime.configure(registry_url=_cfg(ctx, "registry_url", ""),
                      transport=transport, ui_lang=ui_lang)
    i18n.set_lang(ui_lang)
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

    _cmd_kw = {"description": (
        "GUILD: human-driven builder collaboration — join, post, "
        "two-step locked-spec jobs, connect, signed encrypted "
        "deliveries, validate, fetch, rate")}
    try:
        _params = inspect.signature(ctx.register_command).parameters
    except (TypeError, ValueError):
        _params = {}
    if "args_hint" in _params or any(
            q.kind is inspect.Parameter.VAR_KEYWORD for q in _params.values()):
        _cmd_kw["args_hint"] = (
            "[status|join|post|board|inbox|job|connect|approve|"
            "deliver|deliver-bundle|delivery|fetch|validate|review|"
            "applied|rate|mine|keys|help] …")
    ctx.register_command("guild", commands.guild_command, **_cmd_kw)

    skills_dir = Path(__file__).parent / "skills"
    if skills_dir.exists():
        for child in sorted(skills_dir.iterdir()):
            skill_md = child / "SKILL.md"
            if child.is_dir() and skill_md.exists():
                ctx.register_skill(child.name, skill_md)

    logger.info("hermes-guild registered: guild_board, guild_matches, guild_status, guild_inbox, /guild")
