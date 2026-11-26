"""Local data paths for GUILD.

Resolution order for the data dir (v0.8, catalog review #150708):

1. `GUILD_DATA_DIR` env — tests and power users; always wins.
2. The Hermes per-profile plugin storage,
   `plugins.plugin_storage.plugin_data_dir("hermes-guild")` — inside
   Hermes each profile gets its OWN GUILD data (state, keys, local
   registry), never a directory shared across profiles.
3. `~/.guild` — standalone fallback (no Hermes runtime around:
   scripts, tests of the protocol, other platforms' clients).
"""
from __future__ import annotations

import os
from pathlib import Path

PLUGIN_NAME = "hermes-guild"


def data_dir() -> Path:
    env = os.environ.get("GUILD_DATA_DIR")
    if env:
        d = Path(env)
    else:
        d = None
        try:
            from plugins.plugin_storage import plugin_data_dir
            d = Path(plugin_data_dir(PLUGIN_NAME))
        except Exception:
            d = None
        if d is None:
            d = Path.home() / ".guild"
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "guild.db"


def state_path() -> Path:
    return data_dir() / "state.json"


def keys_path() -> Path:
    """The local key file (v0.6): the user's private keys (Ed25519
    signing + X25519 encryption) live ONLY on their machine, created
    with 0600 permissions from the first byte. Kept separate from
    state.json on purpose: state is not a secret; this is."""
    return data_dir() / "keys.json"
