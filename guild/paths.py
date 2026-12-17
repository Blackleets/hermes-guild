"""Local data paths for GUILD.

Resolution (v0.10, teknium1's Gazette/SpendGuard reviews applied):

- INSIDE Hermes (`plugins.plugin_storage` importable):
  `plugin_data_dir("hermes-guild")` is called directly and its result
  is the only data dir. `GUILD_DATA_DIR` is ignored (one env var must
  never merge every profile into one identity), and an exception
  from the core PROPAGATES: Hermes raises on purpose when a profile
  was deleted or renamed, and a fallback would quietly write state
  and private keys into another home.
- STANDALONE (no Hermes runtime importable): `GUILD_DATA_DIR` env,
  else `~/.guild` — scripts, protocol tests, other clients.
"""
from __future__ import annotations

import os
from pathlib import Path

PLUGIN_NAME = "hermes-guild"


def _plugin_storage():
    try:
        from plugins.plugin_storage import plugin_data_dir
    except ModuleNotFoundError as exc:
        if not (exc.name or "").startswith("plugins"):
            raise
        return None
    return plugin_data_dir


def inside_hermes() -> bool:
    """True when the Hermes runtime is importable. Inside Hermes the
    plugin config (per profile) governs registry/transport/language
    and GUILD_* env overrides are ignored: one process environment
    must never repoint every profile at once. Env is standalone."""
    return _plugin_storage() is not None


def data_dir() -> Path:
    plugin_data_dir = _plugin_storage()
    if plugin_data_dir is not None:
        d = Path(plugin_data_dir(PLUGIN_NAME))  # errors propagate
    else:
        env = os.environ.get("GUILD_DATA_DIR")
        d = Path(env) if env else Path.home() / ".guild"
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


def write_secret_file(path, text: str) -> bool:
    """Atomic 0600 write that never follows a symlink at ``path``.

    The content goes to a fresh O_EXCL temp file in the same directory
    (0600 from the first byte, fsync before it counts), then
    os.replace swaps it in: a symlink planted at the target is
    replaced itself, its victim never touched, and a crash mid-write
    leaves the old file whole instead of a truncated secret. On
    Windows 0600 is best-effort (no POSIX mode); the atomicity and
    no-follow properties still hold.
    """
    import secrets as _secrets
    import stat as _stat

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{_secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, text.encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False
    if os.name == "posix":
        os.chmod(path, 0o600)
        return _stat.S_IMODE(path.stat().st_mode) == 0o600
    return True
