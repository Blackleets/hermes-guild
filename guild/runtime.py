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
- Env `GUILD_REGISTRY_URL`/`GUILD_TRANSPORT` override ONLY
  standalone; inside Hermes the per-profile plugin config governs,
  then the persisted config.json (dashboard), then "relay".
- `configure()` also persists the configured registry URL into the
  data-dir config.json, and `registry_url()` reads it back: the
  dashboard process never runs `register()`, so without this it would
  always fall back to the local registry while the agent's surfaces
  talk to the remote one (v0.8.1, catalog review).
"""
from __future__ import annotations

import json
import os

from .client import GuildClient
from .paths import db_path, inside_hermes, state_path, write_secret_file
from .registry import GuildError, Registry

_config: dict = {"registry_url": "", "transport": "", "ui_lang": ""}
_configured: set = set()   # keys register() actually set this process


def _persisted_config() -> dict:
    """The data-dir config.json (shared across the plugin's processes:
    agent, gateway, dashboard)."""
    from .paths import data_dir
    cfg_file = data_dir() / "config.json"
    if not cfg_file.exists():
        return {}
    try:
        data = json.loads(cfg_file.read_text())
    except (OSError, ValueError) as exc:
        # Fail loud at the boundary: a corrupt config must not turn
        # into "local registry, English" behind the user's back.
        raise GuildError(f"corrupt GUILD config {cfg_file}: {exc}",
                         code="bad_config") from exc
    if not isinstance(data, dict):
        raise GuildError(f"corrupt GUILD config {cfg_file}: not an object",
                         code="bad_config")
    return data


def _persist_config(values: dict) -> None:
    """Write configured values into the data-dir config.json (merged)
    so processes that never run register() — the dashboard — resolve
    the same registry, transport AND language as the agent."""
    from .paths import data_dir
    cfg = _persisted_config()
    if all(cfg.get(k, "") == v for k, v in values.items()):
        return
    cfg.update(values)
    (data_dir() / "config.json").write_text(json.dumps(cfg, indent=2))


def configure(registry_url=None, transport=None, ui_lang=None) -> None:
    """Stash values read from the Hermes plugin config at register()
    time and persist them for the dashboard process. Anything not
    passed keeps its previous value."""
    given = {}
    for key, value in (("registry_url", registry_url),
                       ("transport", transport), ("ui_lang", ui_lang)):
        if value is not None:
            _config[key] = str(value or "").strip()
            _configured.add(key)
            given[key] = _config[key]
    if given:
        _persist_config(given)


def _env(name):
    """GUILD_* env overrides are STANDALONE only: inside Hermes the
    per-profile plugin config governs."""
    return None if inside_hermes() else os.environ.get(name)


def ui_lang() -> str:
    """Configured UI language for processes that never ran register()
    (the dashboard): this process's config, else the persisted one."""
    if "ui_lang" in _configured and _config["ui_lang"]:
        return _config["ui_lang"]
    return str(_persisted_config().get("ui_lang") or "en")


def registry_url() -> str:
    """The effective registry URL: env override → plugin config → ""
    (local mode)."""
    env = _env("GUILD_REGISTRY_URL")
    if env:
        return env.strip()
    if "registry_url" in _configured:
        return _config["registry_url"]   # "" = local, on purpose
    return str(_persisted_config().get("registry_url") or "").strip()


def transport_setting() -> str:
    """Channel transport: env GUILD_TRANSPORT -> data-dir config.json
    -> plugin config -> "relay". Relay is the default (v0.10): the
    `hermes peer dm` subprocess runs only when the user opts in with
    transport=peer (or the legacy explicit auto). An unknown value
    is an error, never a silent default."""
    # Plugin config beats a stale persisted value; persisted only
    # serves processes that never ran register().
    value = (_env("GUILD_TRANSPORT")
             or (_config["transport"] if "transport" in _configured else "")
             or str(_persisted_config().get("transport", "") or "")
             or "relay").strip().lower()
    if value not in ("relay", "peer", "auto"):
        raise GuildError(f"invalid GUILD transport {value!r}: "
                         "use relay|peer", code="bad_config")
    return value


def load_state() -> dict:
    sp = state_path()
    if not sp.exists():
        return {}
    try:
        data = json.loads(sp.read_text())
    except (OSError, ValueError) as exc:
        raise GuildError(f"corrupt GUILD state {sp}: {exc} — not "
                         "overwritten; fix or move it aside",
                         code="bad_state") from exc
    return data if isinstance(data, dict) else {}


def current_origin() -> str:
    """What a saved identity is bound to: the registry URL, or the
    exact local database. An API key minted by one registry must
    never be presented to another."""
    url = registry_url()
    return url.rstrip("/") if url else f"local:{db_path()}"


def origin_mismatch() -> dict | None:
    state = load_state()
    if not state.get("profile_id"):
        return None
    if not state.get("origin"):
        # Pre-v0.10 state: its API key's registry is UNKNOWN, so it is
        # presented nowhere until the human binds it explicitly
        # (/guild keys bind-origin confirm).
        return {"saved": "(pre-1.8 state, no origin recorded)",
                "current": current_origin(),
                "handle": state.get("handle", "?")}
    if state["origin"] != current_origin():
        return {"saved": state["origin"], "current": current_origin(),
                "handle": state.get("handle", "?")}
    return None


def bound_state() -> dict:
    """state.json only when it belongs to the configured registry.
    A mismatch — including a pre-v0.10 state with no origin at all —
    yields {} (the surfaces say so via origin_mismatch)."""
    return {} if origin_mismatch() else load_state()


def save_state(state: dict) -> bool:
    return write_secret_file(state_path(), json.dumps(state, indent=2))


def save_key_pins(client) -> None:
    """Persist TOFU key pins learned this call into state.json
    (0600, atomic), MERGED under an inter-process lock: two surfaces
    that loaded state at different times must not erase each other's
    pins (a lost pin is a TOFU window reopened). An existing pin is
    never overwritten by a different one here — that disagreement is
    exactly what the pin exists to catch at use time."""
    if not (client.key_pins or {}):
        return
    import contextlib
    lock_path = state_path().with_name("state.json.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        if os.name == "posix":
            import fcntl
            fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        state = load_state()
        if not state.get("profile_id") or origin_mismatch():
            return
        pins = {k: list(v) for k, v in
                (state.get("key_pins") or {}).items()
                if isinstance(v, (list, tuple))}
        changed = False
        for k, v in (client.key_pins or {}).items():
            if k not in pins:
                pins[k] = list(v); changed = True
        if changed:
            state["key_pins"] = pins
            save_state(state)


def get_client(timeout: float = 15) -> GuildClient:
    """The one factory every plugin surface uses.

    Identity comes from state.json (written at join, bound to its
    registry origin): profile_id, API key and persisted TOFU key
    pins. Private keys are NOT loaded here — the /guild command adds
    them from keys.json when it needs to sign or decrypt."""
    state = bound_state()
    url = registry_url()
    pins = state.get("key_pins") if isinstance(state.get("key_pins"), dict) else {}
    if url:
        return GuildClient(base_url=url, api_key=state.get("api_key") or None,
                           profile_id=state.get("profile_id") or None,
                           transport=transport_setting(), key_pins=pins,
                           timeout=timeout)
    return GuildClient(registry=Registry(db_path()),
                       profile_id=state.get("profile_id") or None,
                       transport=transport_setting(), key_pins=pins,
                       timeout=timeout)
