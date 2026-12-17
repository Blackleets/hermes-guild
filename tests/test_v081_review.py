"""v0.8.1 — the catalog re-review fixes (PR #150708, teknium1).

Covers the three blocking asks of the 2026-11-30 re-review plus the
two recommendations:

- Ask 1: the HTTP client refuses redirects to a different origin (the
  default opener follows them and re-sends the Authorization header to
  the new host) and requires https:// for non-loopback registry URLs.
- Ask 2: GUILD_KEYS_PASSPHRASE is read through the active profile's
  secret scope inside Hermes (agent.secret_scope.get_secret); plain
  env remains the path outside Hermes. Declared as an optional secret
  in plugin.yaml (keys_passphrase).
- Ask 3: state.json — which holds the registry api_key — is written
  with 0600 permissions, like keys.json.
- Recommended: the configured registry_url is persisted to the data
  dir at register() time, so the dashboard process (which never runs
  register()) resolves the same registry as the agent.
- Recommended: error strings in guild/client.py and guild/registry.py
  go through i18n.t — English by default, Spanish via GUILD_LANG=es.
"""
from __future__ import annotations

import http.server
import os
import threading

import pytest

import commands
from guild import i18n, runtime
from guild.client import GuildClient
from guild.paths import state_path
from guild.registry import GuildError, Registry
from guild_testkit import make_profile, signed_delivery  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_runtime_state():
    yield
    runtime.configure(registry_url="", transport="", ui_lang="")
    i18n.set_lang("en")


# ------------------------------------------------------- ask 1: redirects

class _Redirector(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/hop":
            self.send_response(302)
            self.send_header("Location", self.server.target)
            self.end_headers()
        elif self.path == "/final":
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


def _serve(target: str):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Redirector)
    server.target = target
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_redirect_to_another_origin_is_refused():
    other = _serve("")
    other_port = other.server_address[1]
    server = _serve(f"http://127.0.0.1:{other_port}/final")
    try:
        client = GuildClient(
            base_url=f"http://127.0.0.1:{server.server_address[1]}",
            api_key="secret-key")
        with pytest.raises(GuildError):
            client._http("GET", "/hop")
    finally:
        server.shutdown()
        other.shutdown()


def test_same_origin_redirect_still_works():
    server = _serve("/final")
    try:
        client = GuildClient(
            base_url=f"http://127.0.0.1:{server.server_address[1]}",
            api_key="secret-key")
        assert client._http("GET", "/hop") == {"ok": True}
    finally:
        server.shutdown()


def test_registry_url_requires_https_unless_loopback():
    with pytest.raises(GuildError):
        GuildClient(base_url="http://registry.example.com")
    GuildClient(base_url="https://registry.example.com")
    GuildClient(base_url="http://127.0.0.1:9999")
    GuildClient(base_url="http://localhost:9999")


# ------------------------------------------------------- ask 2: passphrase

def test_keys_passphrase_reads_env_outside_hermes(monkeypatch):
    monkeypatch.setenv("GUILD_KEYS_PASSPHRASE", "frase-secreta")
    assert commands._keys_passphrase() == "frase-secreta"
    monkeypatch.delenv("GUILD_KEYS_PASSPHRASE")
    assert commands._keys_passphrase() == ""


# ------------------------------------------------------- ask 3: state 0600

@pytest.mark.skipif(os.name != "posix", reason="0600 is a POSIX check")
def test_state_json_written_0600(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    commands._save_state({"profile_id": "p1", "api_key": "secret"})
    path = state_path()
    assert path.exists()
    assert (path.stat().st_mode & 0o777) == 0o600
    assert runtime.load_state()["api_key"] == "secret"


# ------------------------------------------- recommended: dashboard registry

def test_registry_url_persists_for_processes_without_register(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    runtime.configure(registry_url="https://registry.example")
    # A process that never runs register(): the in-memory config is at
    # its defaults, only the persisted data-dir config can answer.
    saved, configured = dict(runtime._config), set(runtime._configured)
    runtime._config.update({"registry_url": "", "transport": "",
                            "ui_lang": ""})
    runtime._configured.clear()   # register() never ran in this process
    try:
        assert runtime.registry_url() == "https://registry.example"
    finally:
        runtime._config.update(saved)
        runtime._configured.update(configured)


# ------------------------------------------- recommended: error strings i18n

def test_registry_errors_default_to_english(tmp_path):
    reg = Registry(tmp_path / "g.db")
    with pytest.raises(GuildError) as ei:
        make_profile(reg, "", "Nobody")
    assert "empty handle" in str(ei.value)


def test_registry_errors_spanish_opt_in(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_LANG", "es")
    reg = Registry(tmp_path / "g.db")
    with pytest.raises(GuildError) as ei:
        make_profile(reg, "", "Nobody")
    assert "handle vacío" in str(ei.value)
