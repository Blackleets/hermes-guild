"""Runtime configuration + client factory for the plugin surfaces
(v0.8, catalog review #150708, ask 1).

The reviewer was right: plugin.yaml declared `registry_url` but no
code read it — every entry point opened the local SQLite registry and
the network mode was dead. Now:

- `register(ctx)` in the plugin's `__init__.py` reads the plugin
  config through the real Hermes API (`ctx.get_config(...)`, see
  hermes_cli/plugins.py PluginContext.get_config: it reads
  `plugins.entries.<plugin_id>.settings.<key>`) and calls
  `configure(...)` here.
- Every entry point (tools, hooks, /guild command, dashboard) builds
  its client through `get_client()` — never by opening a Registry
  directly.
- When a registry URL is configured, the client is a GuildClient in
  HTTP mode (`guild/client.py`): the same surface, spoken to a real
  `guild/server.py` over REST with the profile's API key (persisted in
  state.json at join time, exactly as in local mode). When the URL is
  empty, the client wraps the local SQLite Registry, as before.
- Env `GUILD_REGISTRY_URL` overrides the configured URL (standalone
  use and tests); env `GUILD_TRANSPORT` still wins for the channel
  transport, then the data-dir config.json, then the configured
  value, then "auto".
"""
from __future__ import annotations

import json
import os

from .client import GuildClient
from .paths import db_path, state_path
from .registry import Registry

_config: dict = {"registry_url": "", "transport": "", "ui_lang": ""}


def configure(registry_url=None, transport=None, ui_lang=None) -> None:
    """Stash values read from the Hermes plugin config at register()
    time. Anything not passed keeps its previous value."""
    if registry_url is not None:
        _config["registry_url"] = str(registry_url or "").strip()
    if transport is not None:
        _config["transport"] = str(transport or "").strip()
    if ui_lang is not None:
        _config["ui_lang"] = str(ui_lang or "").strip()


def registry_url() -> str:
    """The effective registry URL: env override → plugin config → ""
    (local mode)."""
    env = os.environ.get("GUILD_REGISTRY_URL")
    if env:
        return env.strip()
    return _config["registry_url"]


def transport_setting() -> str:
    """Channel transport: env GUILD_TRANSPORT → data-dir config.json
    → plugin config → "auto" (the pre-v0.8 resolution order, with the
    plugin config added before the default)."""
    env = os.environ.get("GUILD_TRANSPORT")
    if env:
        return env
    try:
        from .paths import data_dir
        cfg_file = data_dir() / "config.json"
        if cfg_file.exists():
            value = str(json.loads(cfg_file.read_text()).get("transport", "") or "")
            if value:
                return value
    except Exception:
        pass
    return _config["transport"] or "auto"


def load_state() -> dict:
    sp = state_path()
    if sp.exists():
        try:
            data = json.loads(sp.read_text())
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def get_client() -> GuildClient:
    """The one factory every plugin surface uses.

    Identity comes from state.json (written at join): profile_id for
    both modes, plus the API key the remote registry authenticates
    with. Private keys are NOT loaded here — the /guild command adds
    them from keys.json when it needs to sign or decrypt."""
    state = load_state()
    url = registry_url()
    if url:
        return GuildClient(base_url=url,
                           api_key=state.get("api_key") or None,
                           profile_id=state.get("profile_id") or None,
                           transport=transport_setting())
    return GuildClient(registry=Registry(db_path()),
                       profile_id=state.get("profile_id") or None,
                       transport=transport_setting())
