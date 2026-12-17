"""v0.8.0 — the catalog review fixes (PR #150708, teknium1).

Covers what v0.7 and earlier could not prove:

- Ask 1: `registry_url` is read and ROUTED — the client factory
  returns an HTTP GuildClient when a URL is configured (config or
  GUILD_REGISTRY_URL env) and the local SQLite client when it is not;
  a full join→post→board roundtrip runs over real HTTP through the
  /guild command itself, with the API key persisted at join.
- Ask 2: data_dir() resolution order — GUILD_DATA_DIR env →
  plugins.plugin_storage (per-profile) → ~/.guild fallback.
- Ask 3: English is the default UI language; Spanish survives via
  GUILD_LANG / ui_lang on the key surfaces (help, join, hook line).
- Ask 4: handles are validated (^[a-z0-9_-]+$) in the registry and
  in the peer transport; the transport speaks the REAL CLI form
  `hermes peer dm -- <peer> <message>`.
- Recommendation: pre_llm_call injects the inbox line once per
  session per pending-count change — never every turn.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import types

import pytest

import commands
import hooks
import tools
from guild import i18n, paths, runtime, transport as transport_mod
from guild.registry import GuildError, Registry
from guild.server import make_server
from guild_testkit import make_profile, signed_delivery  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_runtime_state():
    yield
    runtime.configure(registry_url="", transport="", ui_lang="")
    i18n.set_lang("en")
    hooks._notified.clear()


# ------------------------------------------------------- ask 2: paths

def test_paths_env_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "envdir"))
    assert paths.data_dir() == tmp_path / "envdir"


def test_paths_plugin_storage_second(tmp_path, monkeypatch):
    monkeypatch.delenv("GUILD_DATA_DIR", raising=False)
    store = tmp_path / "profile-storage"
    seen = {}

    def fake_plugin_data_dir(name):
        seen["name"] = name
        return str(store)

    pkg = types.ModuleType("plugins")
    pkg.__path__ = []
    sub = types.ModuleType("plugins.plugin_storage")
    sub.plugin_data_dir = fake_plugin_data_dir
    pkg.plugin_storage = sub
    monkeypatch.setitem(sys.modules, "plugins", pkg)
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", sub)
    assert paths.data_dir() == store
    assert seen["name"] == "hermes-guild"


def test_paths_fallback_home(tmp_path, monkeypatch):
    monkeypatch.delenv("GUILD_DATA_DIR", raising=False)
    # A None entry in sys.modules makes the import fail deterministically.
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", None)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.data_dir() == tmp_path / ".guild"


# ------------------------------------------- ask 1: factory + routing

def test_factory_local_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    client = runtime.get_client()
    try:
        assert client.base_url is None
        assert client.registry is not None
    finally:
        client.close()


def test_factory_remote_via_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GUILD_REGISTRY_URL", "http://127.0.0.1:9")
    client = runtime.get_client()
    try:
        assert client.base_url == "http://127.0.0.1:9"
        assert client.registry is None
    finally:
        client.close()


def test_factory_remote_via_config_and_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    runtime.configure(registry_url="http://config.example:1")
    assert runtime.registry_url() == "http://config.example:1"
    monkeypatch.setenv("GUILD_REGISTRY_URL", "http://env.example:2")
    assert runtime.registry_url() == "http://env.example:2"


@pytest.fixture()
def remote_registry(tmp_path):
    server = make_server(str(tmp_path / "remote.db"), "127.0.0.1", 0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


def test_remote_roundtrip_through_command(tmp_path, monkeypatch, remote_registry):
    """join → post → board through /guild, with NOTHING local: every
    call travels over HTTP to the bundled registry server, and the
    join persists the api_key that authenticates the later calls."""
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GUILD_REGISTRY_URL", remote_registry)

    out = commands.guild_command('join @lee "Lee Renteria" hermes skills=python')
    assert "Welcome to GUILD" in out
    state = json.loads((tmp_path / "data" / "state.json").read_text())
    assert state["api_key"].startswith("guild_")
    # No local registry file was created: the data lives server-side.
    assert not (tmp_path / "data" / "guild.db").exists()

    out = commands.guild_command(
        'post "Proj" "Review my truss" skills=python tipo=revision')
    assert "Need published" in out

    out = commands.guild_command("board")
    assert "Review my truss" in out

    board = json.loads(tools.guild_board({}))
    assert board["ok"] is True and board["count"] == 1

    client = runtime.get_client()
    try:
        assert client.stats()["profiles"] == 1
        assert client.me()["handle"] == "lee"
    finally:
        client.close()


# -------------------------------------------------- ask 3: UI language

def test_english_is_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_LANG", raising=False)
    assert i18n.t("cmd.help").startswith("⚔️ GUILD — commands:")
    out = commands.guild_command('join @lee "Lee" hermes skills=python')
    assert "Welcome to GUILD" in out


def test_spanish_via_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GUILD_LANG", "es")
    assert i18n.t("cmd.help").startswith("⚔️ GUILD — comandos:")
    out = commands.guild_command('join @lee "Lee" hermes skills=python')
    assert "Bienvenido a GUILD" in out
    line = hooks.inbox_summary_line(
        {"counts": {"connections": 1, "deliveries": 0, "new_matches": 0}})
    assert line == "📥 GUILD: 1 conexión espera tu decisión"


def test_spanish_via_ui_lang_config(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_LANG", raising=False)
    runtime.configure(ui_lang="es")
    i18n.set_lang("es")  # what register(ctx) does with the config value
    out = commands.guild_command('join @lee "Lee" hermes skills=python')
    assert "Bienvenido a GUILD" in out


# ------------------------------------- ask 4: handles + peer transport

def test_registry_rejects_invalid_handles(tmp_path):
    reg = Registry(str(tmp_path / "g.db"))
    try:
        for bad in ("bad handle", "hola!", "a/b", "../evil", "🚀rocket", ""):
            with pytest.raises(GuildError):
                make_profile(reg, bad, "X", "hermes")
        for good in ("marco_2", "lee-dev", "a", "remove"):
            prof = make_profile(reg, good, "X", "hermes")
            assert prof["handle"] == good
    finally:
        reg.close()


def _fake_hermes(tmp_path, monkeypatch):
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    log = tmp_path / "hermes-calls.log"
    script = bin_dir / "hermes"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    return log


def test_peer_transport_argv_is_real_dm_form(tmp_path, monkeypatch):
    log = _fake_hermes(tmp_path, monkeypatch)
    peer = transport_mod.HermesPeerTransport()
    res = peer.notify("marco", "canal abierto")
    assert res["delivered"] is True
    # The real CLI form, with `--` guarding the positionals.
    assert log.read_text().strip() == "peer dm -- marco canal abierto"


def test_peer_transport_refuses_invalid_handle_without_calling(tmp_path, monkeypatch):
    log = _fake_hermes(tmp_path, monkeypatch)
    peer = transport_mod.HermesPeerTransport()
    for bad in ("bad handle", "../evil", "hola!"):
        res = peer.notify(bad, "x")
        assert res["delivered"] is False
    assert not log.exists()  # the binary was never invoked


# --------------------------------------- recommendation: pre_llm_call

def _two_profiles(tmp_path):
    reg = Registry(str(paths.db_path()))
    lee = make_profile(reg, "lee", "Lee", "hermes")
    marco = make_profile(reg, "marco", "Marco", "hermes")
    paths.state_path().write_text(json.dumps(
        {"profile_id": lee["id"], "handle": "lee", "api_key": lee["api_key"],
         "origin": runtime.current_origin()}))
    return reg, lee, marco


def test_pre_llm_call_once_per_pending_count(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    reg, lee, marco = _two_profiles(tmp_path)
    try:
        # Empty inbox: nothing to inject.
        assert hooks.pre_llm_call(session_id="s1") is None

        reg.request_connection(marco["id"], lee["id"])
        first = hooks.pre_llm_call(session_id="s1")
        assert first == {"context": "📥 GUILD: 1 connection is waiting "
                                    "for your decision"}
        # Same counts, same session: no spam on the next turn.
        assert hooks.pre_llm_call(session_id="s1") is None
        # A different session gets its own first notice.
        assert hooks.pre_llm_call(session_id="s2") == first

        # Inbox empties → marker resets; a NEW request notifies again.
        conn = reg.inbox(lee["id"])["connections_pending"][0]
        reg.decide_connection(conn["id"], approve=True, actor_id=lee["id"])
        assert hooks.pre_llm_call(session_id="s1") is None
        reg.request_connection(marco["id"], lee["id"])
        assert hooks.pre_llm_call(session_id="s1") == first
    finally:
        reg.close()


def test_pre_llm_call_never_raises_without_join(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    assert hooks.pre_llm_call(session_id="sX") is None
    assert hooks.on_session_start() is None
