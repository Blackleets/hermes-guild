"""v0.10 Hermes entrypoints: two-step human consent, safe fetch, and
the teknium1 review rules named one by one (Gazette/SpendGuard too).

The circuits run the real /guild command for two profiles against a
real HTTP registry: preview -> confirm hash -> connect -> approve ->
bundle preview -> confirm -> validate -> fetch -> applied/review.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
import threading
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import commands  # noqa: E402
import hooks  # noqa: E402
import tools  # noqa: E402
from guild import i18n, paths, runtime  # noqa: E402
from guild.server import make_server  # noqa: E402


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.delenv("GUILD_LANG", raising=False)
    monkeypatch.delenv("GUILD_KEYS_PASSPHRASE", raising=False)
    hooks._cache.clear(); hooks._notified.clear()
    yield
    runtime.configure(registry_url="", transport="", ui_lang="")
    i18n.set_lang("en")


@pytest.fixture()
def net(tmp_path, monkeypatch):
    server = make_server(str(tmp_path / "reg.db"), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("GUILD_REGISTRY_URL", url)

    def run(who, cmd):
        monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / who))
        return commands.guild_command(cmd)
    yield run, url
    server.shutdown()


def _hash(out):
    return re.search(r"confirm(?: hash)?:? ([0-9a-f]{64})|confirm=([0-9a-f]{64})",
                     out).group(1) or re.search(r"confirm=([0-9a-f]{64})", out).group(1)


def _join(run):
    a = run("alice", 'join @alice "Alice" hermes skills=python languages=en')
    b = run("bob", 'join @bob "Bob" hermes skills=python languages=en')
    assert "Welcome" in a and "guild_" not in a and "guild_" not in b
    return a, b


def _job(tmp_path, kind="objective", name="job.json", checks=None):
    doc = {"project": "P", "task": "Make data", "required_skills": ["python"],
           "kind": kind, "need_type": "capacidad",
           "checks": checks or [{"id": "data", "type": "file_present",
                                 "path": "out/data.json"}],
           "allowed_paths": ["out/**"]}
    p = tmp_path / name; p.write_text(json.dumps(doc)); return p


def _publish(run, tmp_path, **kw):
    p = _job(tmp_path, **kw)
    prev = run("alice", f"job preview {p}")
    assert "PUBLIC" in prev and "nothing published" in prev
    out = run("alice", f"job publish {p} confirm={_hash(prev)}")
    return re.search(r"id ([0-9a-f]+)", out).group(1), prev, out


def _bundle(run, tmp_path, cid, content='{"ok": true}'):
    root = tmp_path / "work"; (root / "out").mkdir(parents=True, exist_ok=True)
    (root / "out/data.json").write_text(content)
    (root / "secret-notes.txt").write_text("never sent")
    args = f'{cid} "Done" "summary" root={root} paths=out/data.json skills=python'
    prev = run("bob", f"deliver-bundle preview {args}")
    assert "nothing sent" in prev and "out/data.json" in prev
    assert "secret-notes" not in prev
    return args, prev


def test_objective_circuit_http_two_steps(net, tmp_path):
    run, _url = net; _join(run)
    post, _p, _o = _publish(run, tmp_path)
    board = run("bob", "board")
    assert "locked spec [objective]" in board and "connect @alice" in board
    assert "PUBLIC spec" in run("bob", f"job {post}")
    cid = re.search(r"id ([0-9a-f]+)", run(
        "bob", f'connect @alice {post} "I can"')).group(1)
    assert "approved" in run("alice", f"approve {cid}")
    # classic shortcut refused on a locked job
    assert "deliver-bundle" in run("bob", f'deliver {cid} "x"')
    args, prev = _bundle(run, tmp_path, cid)
    did = re.search(r"id ([0-9a-f]+)", run(
        "bob", f"deliver-bundle send {args} confirm={_hash(prev)}")).group(1)
    inbox = run("alice", "inbox")
    assert f"/guild validate {did}" in inbox
    val = run("alice", f"validate {did}")
    assert "accepted" in val and "✅ data" in val and "fetch" in val
    dest = tmp_path / "got"
    out = run("alice", f"fetch {did} {dest}")
    assert "UNTRUSTED" in out
    assert (dest / "out/data.json").read_text() == '{"ok": true}'
    if os.name == "posix":
        assert stat.S_IMODE(dest.stat().st_mode) == 0o700
        assert stat.S_IMODE((dest / "out/data.json").stat().st_mode) == 0o600
    assert "marked applied" in run("alice", f"applied {did}")
    assert post not in run("alice", "mine")  # resolved: not open


def test_subjective_circuit_http_owner_decides(net, tmp_path):
    run, _ = net; _join(run)
    post, _p, _o = _publish(run, tmp_path, kind="subjective")
    cid = re.search(r"id ([0-9a-f]+)", run(
        "bob", f'connect @alice {post} "design"')).group(1)
    run("alice", f"approve {cid}")
    args, prev = _bundle(run, tmp_path, cid)
    did = re.search(r"id ([0-9a-f]+)", run(
        "bob", f"deliver-bundle send {args} confirm={_hash(prev)}")).group(1)
    val = run("alice", f"validate {did}")
    assert "needs_owner" in val and "review" in val
    # typo never decides
    assert "bad arguments" in run("alice", f"review {did} acept")
    assert "proposed" in run("alice", f"delivery {did}")
    run("alice", f"fetch {did} {tmp_path / 'read'}")
    assert "accepted" in run("alice", f"review {did} accept")


def test_confirm_hash_aborts_on_change_and_sandbox_blocked(net, tmp_path):
    run, _ = net; _join(run)
    p = _job(tmp_path)
    prev = run("alice", f"job preview {p}")
    doc = json.loads(p.read_text()); doc["task"] = "changed"
    p.write_text(json.dumps(doc))
    assert "ABORTED" in run("alice", f"job publish {p} confirm={_hash(prev)}")
    assert "Empty board" in run("alice", "board")
    sb = _job(tmp_path, kind="code_needs_sandbox", name="sb.json")
    assert "blocked" in run("alice", f"job preview {sb}")
    syn = _job(tmp_path, name="syn.json", checks=[
        {"id": "s", "type": "syntax", "path": "out/x.py", "language": "python"}])
    assert "PARSES" in run("alice", f"job preview {syn}")


def test_bundle_change_aborts_and_fetch_refuses_dirty_dest(net, tmp_path):
    run, _ = net; _join(run)
    post, _p, _o = _publish(run, tmp_path)
    cid = re.search(r"id ([0-9a-f]+)", run("bob", f'connect @alice {post} "x"')).group(1)
    run("alice", f"approve {cid}")
    args, prev = _bundle(run, tmp_path, cid)
    (tmp_path / "work/out/data.json").write_text('{"ok": false}')
    assert "ABORTED" in run("bob", f"deliver-bundle send {args} confirm={_hash(prev)}")
    args, prev = _bundle(run, tmp_path, cid, content='{"ok": false}')
    did = re.search(r"id ([0-9a-f]+)", run(
        "bob", f"deliver-bundle send {args} confirm={_hash(prev)}")).group(1)
    dirty = tmp_path / "dirty"; dirty.mkdir(); (dirty / "x").write_text("x")
    assert "NEW empty" in run("alice", f"fetch {did} {dirty}")
    assert (dirty / "x").read_text() == "x"


def test_join_non_destructive_origin_bound_pins_and_rotation(net, tmp_path, monkeypatch):
    run, url = net; _join(run)
    before = (tmp_path / "alice/keys.json").read_text()
    assert "already joined" in run("alice", 'join @alice2 "A2" hermes skills=go')
    assert (tmp_path / "alice/keys.json").read_text() == before
    # TOFU pins persisted after a bundle send (bob pinned alice)
    post, _p, _o = _publish(run, tmp_path)
    cid = re.search(r"id ([0-9a-f]+)", run("bob", f'connect @alice {post} "x"')).group(1)
    run("alice", f"approve {cid}")
    args, prev = _bundle(run, tmp_path, cid)
    run("bob", f"deliver-bundle send {args} confirm={_hash(prev)}")
    state = json.loads((tmp_path / "bob/state.json").read_text())
    assert state["key_pins"] and state["origin"] == url
    # origin mismatch: key never presented elsewhere, nothing overwritten
    monkeypatch.setenv("GUILD_REGISTRY_URL", "http://127.0.0.1:9")
    out = run("alice", "board")
    assert "never sent to another registry" in out
    monkeypatch.setenv("GUILD_REGISTRY_URL", url)
    old = json.loads((tmp_path / "alice/state.json").read_text())["api_key"]
    out = run("alice", "keys rotate-api")
    assert "rotated" in out and old not in out
    assert json.loads((tmp_path / "alice/state.json").read_text())["api_key"] != old
    assert "already client-generated" in run("alice", "keys rotate-identity")


def test_strict_commands_and_status_before_join(net, tmp_path, monkeypatch):
    run, _ = net
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "fresh"))
    st = json.loads(tools.guild_status({}))
    assert st["ok"] and st["me"] is None and st["untrusted_third_party_data"]
    assert "not on the network" in run("fresh", "")
    _join(run)
    assert "unknown subcommand" in run("alice", "frobnicate")
    assert "bad arguments" in run("alice", "pause onn")
    assert "bad arguments" in run("alice", "rate @bob x 5 5")
    assert "bad arguments" in run("alice", "matches abc extra")
    assert "bad arguments" in run("alice", "watch 9999")
    assert "no job" in run("bob", 'connect @alice deadbeefdeadbeef "x"')


def test_teknium_plugin_data_dir_no_fallback_no_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "env"))
    pkg = types.ModuleType("plugins"); pkg.__path__ = []
    sub = types.ModuleType("plugins.plugin_storage")
    sub.plugin_data_dir = lambda name: str(tmp_path / "profile")
    pkg.plugin_storage = sub
    monkeypatch.setitem(sys.modules, "plugins", pkg)
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", sub)
    assert paths.data_dir() == tmp_path / "profile"  # env never merges profiles
    def boom(name):
        raise RuntimeError("profile deleted")
    sub.plugin_data_dir = boom
    with pytest.raises(RuntimeError, match="profile deleted"):
        paths.data_dir()  # Gazette: no fallback on core exception
    sub.plugin_data_dir = lambda name: str(tmp_path / "profile")


def test_teknium_no_syspath_dead_config_relay_default_args_hint():
    for name in ("__init__.py", "commands.py", "tools.py", "hooks.py"):
        assert "sys.path.insert" not in (ROOT / name).read_text()
    yaml = (ROOT / "plugin.yaml").read_text()
    for dead in ("max_open_posts", "report_suspension_threshold",
                 "max_connection_requests_day", "  platform:"):
        assert dead not in yaml
    assert "default: relay" in yaml
    assert runtime.transport_setting() in ("relay", "peer", "auto")
    init = (ROOT / "__init__.py").read_text()
    assert "args_hint" in init and "get_config" in init


def test_teknium_config_fails_loud_and_capabilities_exact(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "guild_plugin_probe", ROOT / "__init__.py",
        submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod; spec.loader.exec_module(mod)
    rec = {"tools": [], "hooks": [], "commands": []}
    class Ctx:
        def __init__(self, cfg=None, boom=False):
            self.cfg, self.boom = cfg or {}, boom
        def get_config(self, k, d=None):
            if self.boom: raise RuntimeError("config broken")
            return self.cfg.get(k, d)
        def register_tool(self, name, **k): rec["tools"].append(name)
        def register_hook(self, n, cb): rec["hooks"].append(n)
        def register_command(self, n, cb, description="", args_hint=""):
            rec["commands"].append((n, args_hint))
        def register_skill(self, n, p): pass
    with pytest.raises(RuntimeError):
        mod.register(Ctx(boom=True))
    with pytest.raises(ValueError):
        mod.register(Ctx({"transport": "telepathy"}))
    mod.register(Ctx())
    assert rec["tools"] == ["guild_board", "guild_matches",
                            "guild_status", "guild_inbox"]
    assert sorted(rec["hooks"]) == ["on_session_start", "pre_llm_call"]
    assert rec["commands"][0][0] == "guild" and rec["commands"][0][1]


def test_teknium_hook_timeout_cache_backoff(net, tmp_path, monkeypatch):
    run, _ = net; _join(run)
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "alice"))
    assert hooks.HOOK_TIMEOUT <= 3
    calls = []
    real = runtime.get_client
    def counting(timeout=15):
        c = real(timeout=timeout)
        assert timeout == hooks.HOOK_TIMEOUT
        orig = c.inbox
        c.inbox = lambda: (calls.append(1), orig())[1]
        return c
    monkeypatch.setattr(runtime, "get_client", counting)
    hooks.pre_llm_call(session_id="s"); hooks.pre_llm_call(session_id="s")
    assert len(calls) == 1  # remote cache: not one call per turn


def test_teknium_english_default_spanish_option(net, tmp_path, monkeypatch):
    run, _ = net
    run("a", 'join @a "A" hermes')
    monkeypatch.setenv("GUILD_LANG", "es")
    assert "desconocido" in run("a", "frobnicate")
    monkeypatch.delenv("GUILD_LANG")
    assert "unknown subcommand" in run("a", "frobnicate")


def test_tools_bounded_untrusted_no_spec_body(net, tmp_path, monkeypatch):
    run, _ = net; _join(run); _publish(run, tmp_path)
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "bob"))
    board = json.loads(tools.guild_board({}))
    assert board["untrusted_third_party_data"]
    assert board["posts"][0]["locked_spec"] and "spec" not in board["posts"][0]
    assert "spec_signature" not in json.dumps(board)


def test_classic_fetch_file_cap_and_report(net, tmp_path):
    run, _ = net; _join(run)
    post = re.search(r"id ([0-9a-f]+)", run(
        "alice", 'post "P" "help" skills=python type=capacidad')).group(1)
    cid = re.search(r"id ([0-9a-f]+)", run(
        "bob", f'connect @alice {post} "x"')).group(1)
    run("alice", f"approve {cid}")
    big = tmp_path / "big.bin"; big.write_bytes(b"x" * 2_000_001)
    assert "cap" in run("bob", f'deliver {cid} "t" file={big}')
    f = tmp_path / "w.txt"; f.write_text("classic work")
    did = re.search(r"id ([0-9a-f]+)", run(
        "bob", f'deliver {cid} "t" "s" file={f}')).group(1)
    dest = tmp_path / "classic"
    assert "UNTRUSTED" in run("alice", f"fetch {did} {dest}")
    assert (dest / "delivery-content.bin").read_text() == "classic work"
    assert "reported" in run("alice", "report @bob spam after channel")


def test_legacy_identity_rotation_by_command(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    assert "Welcome" in commands.guild_command('join @old "Old" hermes skills=python')
    from guild.registry import Registry
    reg = Registry(paths.db_path())
    reg.db.execute("UPDATE profiles SET identity_proof=''")
    reg.db.commit(); reg.close()
    (tmp_path / "keys.json").unlink()
    out = commands.guild_command("keys rotate-identity")
    assert "Legacy identity replaced" in out and "NOT re-signed" in out
    assert json.loads((tmp_path / "keys.json").read_text())["private_key"]
