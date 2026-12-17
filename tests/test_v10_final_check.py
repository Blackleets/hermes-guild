"""Regressions for the independent v0.10.0 final check (2026-12-17).

Each test names the confirmed defect it closes: TOFU id-swap against a
hostile registry, canonical evidence larger than the file, key
uniqueness under races, total (not per-read) timeouts, tools bounded
against hostile shapes, English by default on server/page/events,
legacy/scale in matching, TOFU pin merges, and the reasonable lows.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import commands  # noqa: E402
import hooks  # noqa: E402
import tools  # noqa: E402
from guild import identity, marketplace, matching, runtime  # noqa: E402
from guild.client import GuildClient  # noqa: E402
from guild.profile_page import render_not_found, render_profile_page  # noqa: E402
from guild.registry import GuildError, Registry  # noqa: E402
from guild.server import make_server  # noqa: E402


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.delenv("GUILD_LANG", raising=False)
    yield
    runtime._configured.clear()
    runtime._config.update({"registry_url": "", "transport": "",
                            "ui_lang": ""})


def _prof(pid, handle, ident):
    return {"id": pid, "handle": handle, **ident["registration"],
            "identity_status": "client_generated"}


def _serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class _Json(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def sendj(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


# ---------------------------------------------------------- ALTA 1 TOFU
def test_tofu_id_and_handle_swap_never_encrypts_to_attacker():
    me = identity.new_client_identity("helper")
    real = identity.new_client_identity("owner")
    atk = identity.new_client_identity("attacker")
    captured = {}

    class H(_Json):
        def do_GET(self):
            if "/connections/" in self.path:
                self.sendj({"id": "c1", "requester_id": "me1",
                            "target_id": "real1", "requester_handle": "helper",
                            "target_handle": "owner", "status": "approved",
                            "post_id": None})
            else:
                self.sendj(_prof("atk1", "attacker", atk))

        def do_POST(self):
            captured["posted"] = True
            self.sendj({"id": "d1"})

    srv, url = _serve(H)
    pins = {"real1": ["owner", real["registration"]["public_key"],
                      real["registration"]["enc_public_key"]]}
    c = GuildClient(base_url=url, profile_id="me1", api_key="x",
                    private_key=me["private_key"],
                    enc_private_key=me["enc_private_key"], key_pins=pins)
    try:
        with pytest.raises(GuildError, match="different profile id"):
            c.deliver("c1", "t", payload=b"SECRET")
        assert not captured and c.key_pins == pins  # nothing sent, no new pin
        # Same id, wrong handle; and a profile that is not a party.
        with pytest.raises(GuildError, match="different handle"):
            c._verified_recipient(_prof("real1", "attacker", atk),
                                  expected_id="real1",
                                  expected_handle="owner")
        with pytest.raises(GuildError, match="not a party"):
            c._profile_of("atk1", {"requester_id": "me1",
                                   "target_id": "real1",
                                   "requester_handle": "helper",
                                   "target_handle": "owner"})
        # Author side: a swapped author verifies nothing.
        assert c._author_public_key(_prof("atk1", "attacker", atk),
                                    expected_id="real1") is None
        with pytest.raises(GuildError, match="different author"):
            commands._verified_author_key(c, _prof("atk1", "attacker", atk),
                                          "real1")
    finally:
        srv.shutdown()


def test_hostile_registry_shapes_are_clean_errors():
    c = GuildClient(base_url="https://example.com")
    for info in ({"capabilities": [{"x": 1}, 3, None, ["a"]]}, ["no"],
                 {"capabilities": "verdict"}, None):
        c._server_info = info if info is not None else {}
        assert c._capabilities() == set()

    class H(_Json):
        def do_GET(self):
            body = b"not json" if "stats" in self.path else b"42"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, url = _serve(H)
    try:
        bad = GuildClient(base_url=url, timeout=2)
        with pytest.raises(GuildError, match="invalid JSON"):
            bad.stats()
        with pytest.raises(GuildError, match="scalar"):
            bad._http("GET", "/v1/posts")
    finally:
        srv.shutdown()


# --------------------------------------------------- ALTA 2 evidence
@pytest.mark.parametrize("token", ["1e2", "1e15"])
def test_canonical_evidence_larger_than_file_still_decides(token):
    spec = marketplace.make_spec(
        "owner1", "objective",
        [{"id": "j", "type": "json_pointer_equals", "path": "a.json",
          "pointer": "", "value": 1}])
    data = ("[" + ",".join([token] * 100000) + "]").encode()
    assert len(data) <= marketplace.MAX_FILE_BYTES
    bundle = marketplace.build_bundle({"a.json": data})
    val = marketplace.validate_bundle(spec, bundle["bytes"],
                                      bundle["bundle_hash"],
                                      bundle["manifest_hash"])
    actual = val["results"][-1]["evidence"]["actual"]
    assert actual["size_bytes"] > len(data)  # canonical really is bigger
    assert actual["size_bytes"] <= marketplace.MAX_EVIDENCE_CANONICAL_BYTES
    verdict = marketplace.build_verdict(
        spec, "p1", "d1", bundle["bundle_hash"], bundle["manifest_hash"], val)
    assert marketplace.validate_verdict_against_spec(spec, verdict)


# ------------------------------------------------- MEDIA 3 key uniqueness
def test_signing_key_unique_under_race_and_rotation(tmp_path):
    reg = Registry(tmp_path / "r.db")
    base = identity.new_client_identity("a1")
    pub = base["registration"]["public_key"]
    regs = []
    for h in ("a1", "a2", "a3", "a4"):
        enc = identity.generate_enc_keypair()
        regs.append((h, {"public_key": pub,
                         "enc_public_key": enc["public_key"],
                         "identity_proof": identity.sign(
                             base["private_key"],
                             identity.identity_document(
                                 h, pub, enc["public_key"]))}))
    barrier, outs = threading.Barrier(4), []

    def create(h, r):
        barrier.wait()
        try:
            outs.append(reg.create_profile(h, h, "x", **r)["handle"])
        except GuildError:
            pass
        finally:
            reg.close_thread_connection()

    threads = [threading.Thread(target=create, args=x) for x in regs]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(outs) == 1
    assert reg.db.execute("SELECT COUNT(*) FROM profiles"
                          " WHERE public_key=?", (pub,)).fetchone()[0] == 1
    # Legacy rotation onto another profile's signing OR encryption key.
    reg.db.execute(
        "INSERT INTO profiles(id,handle,display_name,api_key_hash,"
        "public_key,enc_public_key,identity_proof,created_at,last_seen)"
        " VALUES('leg1','legacy','L','x',?,?,'',0,0)",
        (identity.generate_keypair()["public_key"],
         identity.generate_enc_keypair()["public_key"]))
    reg.db.commit()
    enc = identity.generate_enc_keypair()
    proof = identity.sign(base["private_key"], identity.identity_document(
        "legacy", pub, enc["public_key"]))
    with pytest.raises(GuildError, match="signing key already"):
        reg.rotate_identity("leg1", pub, enc["public_key"], proof)
    owner_enc = reg.db.execute(
        "SELECT enc_public_key FROM profiles WHERE public_key=?",
        (pub,)).fetchone()[0]
    fresh = identity.generate_keypair()
    proof = identity.sign(fresh["private_key"], identity.identity_document(
        "legacy", fresh["public_key"], owner_enc))
    with pytest.raises(GuildError, match="encryption key already"):
        reg.rotate_identity("leg1", fresh["public_key"], owner_enc, proof)
    reg.close()


# ---------------------------------------------------- MEDIA 4 timeouts
def test_slow_drip_is_cut_by_total_timeout():
    class Slow(_Json):
        def do_GET(self):
            body = b'{"ok": true, "pad": "' + b"x" * 40 + b'"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for i in range(0, len(body), 4):
                    self.wfile.write(body[i:i + 4])
                    self.wfile.flush()
                    time.sleep(0.25)
            except (BrokenPipeError, ConnectionResetError):
                pass

    srv, url = _serve(Slow)
    try:
        c = GuildClient(base_url=url, timeout=0.4)
        started = time.monotonic()
        with pytest.raises(GuildError, match="total request timeout"):
            c.stats()
        assert time.monotonic() - started < 1.5  # was 2.5 s and OK
        # SSE: a drip without newlines ends with the watch budget.
        started = time.monotonic()
        assert list(c.watch_events(timeout=0.6, max_events=1)) == []
        assert time.monotonic() - started < 2.0
    finally:
        srv.shutdown()


def test_hook_budget_covers_heartbeat_plus_inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    runtime.save_state({"profile_id": "me", "handle": "me",
                        "origin": runtime.current_origin()})
    seen = []

    class Fake:
        def heartbeat(self):
            time.sleep(0.3)

        def inbox(self):
            return {"counts": {"connections": 1}}

        def close(self):
            pass

    monkeypatch.setattr(hooks, "HOOK_TIMEOUT", 0.5)
    monkeypatch.setattr(runtime, "get_client",
                        lambda timeout=15: (seen.append(timeout), Fake())[1])
    hooks._cache.clear()
    assert hooks.on_session_start()
    assert seen[0] == 0.5 and seen[1] < 0.3  # remainder, not a fresh budget


# ------------------------------------------------------- MEDIA 5 tools
def test_tools_bounded_against_hostile_registry(monkeypatch, tmp_path):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    runtime.save_state({"profile_id": "me", "handle": "me",
                        "origin": runtime.current_origin()})
    big = "x" * 100000
    row = {"id": big, "author_handle": big, "project": big, "task": big,
           "need_type": big, "status": big, "required_skills": [big] * 50,
           "offer_type": big, "author_presence": big,
           "spec": {"kind": big, "checks": [{}] * 5000}}

    class Fake:
        def board(self):
            return [row] * 100

        def matches_for(self, pid, limit=3):
            return [{"profile_id": big, "handle": big, "platform": big,
                     "score": 10 ** 30, "breakdown": {"skills": big},
                     "presence": big, "reasons": [big] * 30}] * 50

        def inbox(self):
            return {"counts": {"connections": big, "total": 10 ** 30},
                    "connections_pending": [{"id": big, "message": big}] * 50,
                    "deliveries_pending": [{"id": big, "title": big,
                                            "signed": big}] * 50,
                    "new_matches": [{"post_id": big, "score": big}] * 50}

        def me(self):
            return {"id": big, "handle": big, "display_name": big,
                    "verified_skills": [big] * 50, "reputation_score": big}

        def stats(self):
            return {"profiles": 10 ** 30, "capabilities": [big] * 100,
                    "protocol_version": big}

        def close(self):
            pass

    monkeypatch.setattr(runtime, "get_client", lambda timeout=15: Fake())
    for out in (tools.guild_board({}), tools.guild_matches({"post_id": "p"}),
                tools.guild_inbox({}), tools.guild_status({})):
        assert json.loads(out)["ok"] is True
        assert len(out.encode()) < 90_000, len(out.encode())


# ------------------------------------------- MEDIA 6 English by default
def test_english_server_page_events_and_dashboard_lang(tmp_path, monkeypatch):
    server = make_server(str(tmp_path / "r.db"), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        c = GuildClient(base_url=url, timeout=5)
        with pytest.raises(GuildError, match="missing or invalid API key"):
            c.me()
        with pytest.raises(GuildError, match="route not found"):
            c._http("GET", "/nope")
        prof = c.join("alice", "Alice", "hermes", skills_offered=["python"])
        reg = server.registry
        reg.mark_inbox_read(prof["id"])
        details = " ".join(r["detail"] or "" for r in reg.db.execute(
            "SELECT detail FROM events"))
        assert "marcados" not in details and "marked seen" in details
    finally:
        server.shutdown()
    page = render_profile_page({"handle": "a", "presence": "online"})
    assert 'lang="en"' in page and "/guild export-reputation" in page
    assert "verify_reputation" not in page and "404" in render_not_found("x")
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "data"))
    runtime.configure(ui_lang="es", transport="relay")
    runtime._configured.clear()          # dashboard: register() never ran
    runtime._config["ui_lang"] = ""
    assert runtime.ui_lang() == "es"


# ---------------------------------------------- MEDIA 7 legacy and scale
def test_matching_excludes_legacy_and_sees_past_500(tmp_path):
    reg = Registry(tmp_path / "r.db")
    owner = identity.new_client_identity("owner")
    owner_p = reg.create_profile("owner", "O", "x", skills_offered=[],
                                 languages=["en"], **owner["registration"])
    reg.db.execute(
        "INSERT INTO profiles(id,handle,display_name,api_key_hash,public_key,"
        "enc_public_key,identity_proof,skills_offered,languages,created_at,"
        "last_seen) VALUES('leg1','legacy','L','x',?,?,'',?, ?,0,9999999999)",
        (identity.generate_keypair()["public_key"],
         identity.generate_enc_keypair()["public_key"],
         json.dumps(["python"]), json.dumps(["en"])))
    import hashlib
    for i in range(500):   # filler ROWS, all older than the candidate
        # (proofs were verified at registration in real life; matching
        # is not a trust gate and must not re-verify 500 of them)
        h = f"f{i}"
        r = {"public_key": hashlib.sha256(f"s{i}".encode()).hexdigest(),
             "enc_public_key": hashlib.sha256(f"e{i}".encode()).hexdigest(),
             "identity_proof": "ab" * 64}
        reg.db.execute(
            "INSERT INTO profiles(id,handle,display_name,api_key_hash,"
            "public_key,enc_public_key,identity_proof,skills_offered,"
            "languages,created_at,last_seen) VALUES(?,?,?,'x',?,?,?,?,?,?,0)",
            (f"f{i:04d}", h, h, r["public_key"], r["enc_public_key"],
             r["identity_proof"], json.dumps(["docker"]),
             json.dumps(["fr"]), i + 1))
    perfect = identity.new_client_identity("perfect")
    reg.create_profile("perfect", "P", "x", skills_offered=["python"],
                       languages=["en"], **perfect["registration"])
    reg.db.commit()
    post = reg.create_post(owner_p["id"], "P", "task", ["python"],
                           need_type="capacidad")
    found = matching.find_matches(reg, post["id"], limit=3)
    assert found[0]["handle"] == "perfect"
    assert "legacy" not in [m["handle"] for m in
                            matching.find_matches(reg, post["id"], limit=50)]
    # An old own post behind 501 newer posts of others stays in inbox.
    for i in range(501):
        reg.db.execute(
            "INSERT INTO posts(id,author_id,project,task,required_skills,"
            "need_type,status,created_at) VALUES(?, 'f0000','X','t','[]',"
            "'capacidad','open',?)", (f"other{i:04d}", 10 ** 10 + i))
    reg.db.commit()
    pairs = reg.match_pairs(owner_p["id"])
    assert any(pid == post["id"] for pid, _ in pairs)
    reg.close()


# -------------------------------------------------------- MEDIA 8 pins
def test_key_pins_merge_never_lose_update(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    runtime.save_state({"profile_id": "me", "handle": "me",
                        "origin": runtime.current_origin(), "key_pins": {}})
    a = types.SimpleNamespace(key_pins={"p1": ["a", "1", "2"]})
    b = types.SimpleNamespace(key_pins={"p2": ["b", "3", "4"]})
    runtime.save_key_pins(a)
    runtime.save_key_pins(b)   # b loaded state before a saved
    assert set(runtime.load_state()["key_pins"]) == {"p1", "p2"}
    runtime.save_key_pins(types.SimpleNamespace(
        key_pins={"p1": ["evil", "9", "9"]}))
    assert runtime.load_state()["key_pins"]["p1"] == ["a", "1", "2"]


# ------------------------------------------------------------- lows
def test_legacy_state_without_origin_needs_explicit_bind(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GUILD_REGISTRY_URL", "https://new.example")
    runtime.save_state({"profile_id": "me", "handle": "me",
                        "api_key": "OLDKEY"})
    assert runtime.bound_state() == {} and runtime.origin_mismatch()
    assert "bind-origin confirm" in commands.guild_command("keys bind-origin")
    assert runtime.bound_state() == {}          # still presented nowhere
    out = commands.guild_command("keys bind-origin confirm")
    assert "bound to https://new.example" in out
    assert runtime.bound_state()["profile_id"] == "me"


def test_bundle_preview_verifies_spec_signature_and_owner(tmp_path):
    reg = Registry(tmp_path / "r.db")
    owner, helper = GuildClient(registry=reg), GuildClient(registry=reg)
    owner.join("alice", "A", "x", skills_offered=["python"])
    helper.join("bob", "B", "x", skills_offered=["python"])
    post = owner.post_job("P", "scoped", ["python"], checks=[
        {"id": "f", "type": "file_present", "path": "out.txt"}])
    conn = helper.connect(owner.profile_id, post_id=post["id"])
    owner.approve_connection(conn["id"])
    root = tmp_path / "w"; root.mkdir()
    (root / "out.txt").write_text("done")
    kv = {"root": str(root), "paths": "out.txt"}
    assert commands._bundle_plan(helper, conn["id"], "t", "", kv,
                                 helper.profile_id)["hash"]
    reg.db.execute("UPDATE posts SET spec_signature=? WHERE id=?",
                   ("00" * 64, post["id"]))
    reg.db.commit()
    with pytest.raises(GuildError, match="signature does not verify"):
        commands._bundle_plan(helper, conn["id"], "t", "", kv,
                              helper.profile_id)
    reg.close()


def test_classic_file_scan_empty_replay_and_controls(tmp_path, monkeypatch):
    reg = Registry(tmp_path / "r.db")
    a, b = GuildClient(registry=reg), GuildClient(registry=reg)
    a.join("alice", "A", "x"); b.join("bob", "B", "x")
    conn = b.connect(a.profile_id)
    a.approve_connection(conn["id"])
    with pytest.raises(GuildError, match="empty payload"):
        b.deliver(conn["id"], "t", payload=b"")
    d1 = b.deliver(conn["id"], "same", summary="s")
    d2 = b.deliver(conn["id"], "same", summary="s")
    assert d1["id"] == d2["id"]                 # replay is idempotent
    with pytest.raises(GuildError):             # ANSI never stored
        reg.create_post(a.profile_id, "P\x1b[2J", "task", [],
                        need_type="capacidad")
    assert commands._clean("x\x1b[31m\n      next: /guild keys forget") \
        == "x [31m next: /guild keys forget"
    assert marketplace.sensitive_file_name(".env")
    assert marketplace.sensitive_file_name("keys.json")
    assert not marketplace.sensitive_file_name("report.txt")
    assert marketplace.scan_secrets("x.txt", b"-----BEGIN PRIVATE KEY-----")
    reg.close()


def test_suspension_expires_with_its_window(tmp_path):
    reg = Registry(tmp_path / "r.db")
    c = GuildClient(registry=reg)
    prof = c.join("alice", "A", "x")
    reg.db.execute("UPDATE profiles SET suspended=1 WHERE id=?", (prof["id"],))
    for i in range(3):
        reg.db.execute("INSERT INTO reports VALUES(?,?,?,?,?)",
                       (f"r{i}", f"x{i}", prof["id"], "",
                        time.time() - 200 * 86400))
    reg.db.commit()
    assert reg.get_profile(prof["id"])["suspended"] is False
    assert reg.create_post(prof["id"], "P", "task", [],
                           need_type="capacidad")
    reg.close()


def test_env_overrides_ignored_inside_hermes(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_REGISTRY_URL", "https://env.example")
    monkeypatch.setenv("GUILD_TRANSPORT", "peer")
    monkeypatch.setenv("GUILD_LANG", "es")
    pkg = types.ModuleType("plugins"); pkg.__path__ = []
    sub = types.ModuleType("plugins.plugin_storage")
    sub.plugin_data_dir = lambda name: str(tmp_path)
    pkg.plugin_storage = sub
    monkeypatch.setitem(sys.modules, "plugins", pkg)
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", sub)
    runtime.configure(registry_url="", transport="relay", ui_lang="en")
    from guild import i18n
    i18n.set_lang("en")
    assert runtime.registry_url() == ""
    assert runtime.transport_setting() == "relay"
    assert i18n.lang() == "en"
    # A stale persisted transport never beats the plugin config.
    (tmp_path / "config.json").write_text(json.dumps(
        {"transport": "peer", "registry_url": "https://old.example"}))
    assert runtime.transport_setting() == "relay"
    assert runtime.registry_url() == ""


def test_classic_file_command_scans_and_refuses_empty(tmp_path, monkeypatch):
    import re
    server = make_server(str(tmp_path / "reg.db"), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(
        "GUILD_REGISTRY_URL",
        f"http://127.0.0.1:{server.server_address[1]}")

    def run(who, cmd):
        monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / who))
        return commands.guild_command(cmd)

    try:
        run("alice", 'join @alice "A" hermes skills=python')
        run("bob", 'join @bob "B" hermes skills=python')
        cid = re.search(r"id ([0-9a-f]+)",
                        run("bob", 'connect @alice "x"')).group(1)
        run("alice", f"approve {cid}")
        secret = tmp_path / "notes.txt"
        secret.write_bytes(b"-----BEGIN PRIVATE KEY-----\nxyz")
        assert "secret scan" in run("bob", f'deliver {cid} "t" file={secret}')
        env = tmp_path / ".env"; env.write_text("A=1")
        assert "sensitive" in run("bob", f'deliver {cid} "t" file={env}')
        empty = tmp_path / "empty.txt"; empty.write_bytes(b"")
        assert "empty file" in run("bob", f'deliver {cid} "t" file={empty}')
        ok = tmp_path / "work.txt"; ok.write_text("real work")
        assert "Delivery proposed" in run("bob", f'deliver {cid} "t" file={ok}')
    finally:
        server.shutdown()
