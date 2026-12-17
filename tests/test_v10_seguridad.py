"""v0.10 / protocol 1.8 security regressions.

Every test names a defect confirmed against v0.9.0 in the 17/12/2026
adversarial audit: registry-generated private keys, ambiguous and
envelope-blind delivery signatures, unsigned classics, legacy rows
resolving a stranger's post, retroactive verified skills, blocks and
suspensions that did not stop a channel, Sybil reports, uncapped
storage/validator work, URL and keep-alive holes. Safe behaviour is
asserted, not the old one.
"""
from __future__ import annotations

import copy
import hashlib
import http.server
import json
import os
import socket
import stat
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from guild import e2e, identity, marketplace as mp, matching  # noqa: E402
from guild.client import GuildClient  # noqa: E402
from guild.registry import GuildError, Registry  # noqa: E402
from guild.server import _status_for, make_server  # noqa: E402

CHECK = [{"id": "data", "type": "file_present", "path": "out/data.json"}]
FILES = {"out/data.json": '{"total":42}'}


@pytest.fixture()
def reg(tmp_path):
    r = Registry(tmp_path / "t.db")
    yield r
    r.close()


def join(reg, h, offers=("python",), base=None):
    c = GuildClient(registry=reg, base_url=base)
    c.join(h, h.title(), "muse", skills_offered=list(offers),
           languages=["es"])
    return c


def job(reg, kind="objective", checks=None, **kw):
    o, h = join(reg, "owner"), join(reg, "helper")
    p = o.post_job("P", "Trabajo acotado", ["python"], kind=kind,
                   checks=CHECK if checks is None else checks,
                   allowed_paths=["out/**"], **kw)
    c = h.connect(o.profile_id, post_id=p["id"])
    o.approve_connection(c["id"], approve=True)
    return o, h, p, c


def classic(reg, offers_h=("python",), required=("python",)):
    o, h = join(reg, "owner"), join(reg, "helper", offers_h)
    p = o.post_need("P", "Tarea acotada", list(required))
    c = h.connect(o.profile_id, post_id=p["id"])
    o.approve_connection(c["id"], approve=True)
    return o, h, p, c


# ------------------------------------------------- client-generated keys
def test_http_registry_never_sees_private_keys(tmp_path):
    s = make_server(tmp_path / "n.db", port=0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        c = GuildClient(base_url=f"http://127.0.0.1:{s.server_address[1]}")
        p = c.join("alice", "Alice", "muse")
        assert "private_key" not in p and "enc_private_key" not in p
        assert p["identity_status"] == "client_generated"
        assert c.private_key and c.enc_private_key  # only on the client
        assert s.registry.stats()["protocol_version"] == "1.8"
    finally:
        s.shutdown(); s.server_close(); s.registry.close()


def test_registration_without_or_with_wrong_proof_refused(reg):
    with pytest.raises(GuildError):
        reg.create_profile("alice", "Alice")
    ident = identity.new_client_identity("alice")
    other = identity.new_client_identity("alice")
    bad = {**ident["registration"],
           "enc_public_key": other["registration"]["enc_public_key"]}
    with pytest.raises(GuildError):  # proof binds BOTH keys
        reg.create_profile("alice", "Alice", **bad)
    with pytest.raises(GuildError):  # and the handle
        reg.create_profile("bob", "Bob", **ident["registration"])
    reg.create_profile("alice", "Alice", **ident["registration"])
    with pytest.raises(GuildError):  # same signing key, second handle
        reg.create_profile("alice2", "A2", **{
            **ident["registration"],
            "identity_proof": identity.sign(
                ident["private_key"], identity.identity_document(
                    "alice2", ident["registration"]["public_key"],
                    ident["registration"]["enc_public_key"]))})


def test_enc_key_substitution_by_registry_refuses_to_encrypt(reg):
    o, h, p, c = job(reg)
    atk = identity.generate_enc_keypair()
    reg.db.execute("UPDATE profiles SET enc_public_key=? WHERE id=?",
                   (atk["public_key"], o.profile_id))
    reg.db.commit()
    with pytest.raises(GuildError, match="refusing to encrypt"):
        h.deliver_bundle(c["id"], "x", {"out/data.json": "SECRETO"})


def test_tofu_pin_refuses_whole_identity_swap(reg):
    o, h, p, c = classic(reg)
    h.deliver(c["id"], "uno", payload="hola")
    fresh = identity.new_client_identity("owner")["registration"]
    reg.db.execute(
        "UPDATE profiles SET public_key=?, enc_public_key=?,"
        " identity_proof=? WHERE id=?",
        (fresh["public_key"], fresh["enc_public_key"],
         fresh["identity_proof"], o.profile_id))
    reg.db.commit()
    with pytest.raises(GuildError, match="TOFU"):
        h.deliver(c["id"], "dos", payload="secreto")


def test_legacy_identity_quarantined_until_client_rotation(reg):
    c = join(reg, "viejo")
    reg.db.execute("UPDATE profiles SET identity_proof='' WHERE id=?",
                   (c.profile_id,))
    reg.db.commit()
    assert reg.get_profile(c.profile_id)["identity_status"] == \
        "legacy_unverified"
    with pytest.raises(GuildError, match="legacy_unverified"):
        c.post_need("P", "Tarea", ["python"])
    old_public = reg.get_profile(c.profile_id)["public_key"]
    prof = c.rotate_identity()
    assert prof["identity_status"] == "client_generated"
    assert prof["public_key"] != old_public
    assert c.post_need("P", "Tarea", ["python"])["status"] == "open"


def test_api_key_rotation_and_revocation(reg):
    c = join(reg, "alice")
    old = c.api_key
    c.rotate_api_key()
    assert reg.auth_by_api_key(old) is None
    assert reg.auth_by_api_key(c.api_key)["id"] == c.profile_id
    new = c.api_key
    c.revoke_api_key()
    assert reg.auth_by_api_key(new) is None


# ------------------------------------------------------------- Ed25519
def test_ed25519_small_order_off_curve_and_noncanonical_rejected():
    S = 12345
    R = identity._pt_encode(identity._scalarmult(identity._B, S))
    sig = (R + S.to_bytes(32, "little")).hex()
    assert identity.verify((1).to_bytes(32, "little").hex(),
                           "cualquier mensaje", sig) is False
    assert not identity.valid_public_key((1).to_bytes(32, "little").hex())
    # y with no curve point, and y >= q
    off = next(y for y in range(2, 200)
               if not identity.valid_public_key(
                   y.to_bytes(32, "little").hex())
               and y not in (0, 1))
    assert identity.verify(off.to_bytes(32, "little").hex(), "m", sig) is False
    assert not identity.valid_public_key(
        (2 ** 255 - 19).to_bytes(32, "little").hex())
    assert not identity.valid_public_key("zz" * 32)
    assert not identity.valid_enc_public_key("00" * 32)  # small order


# --------------------------------------------------- delivery signatures
def test_signature_unambiguous_and_field_shift(reg):
    a = Registry.content_hash_of("c", "a", "titulo\nresumen", "resto", "ref")
    b = Registry.content_hash_of("c", "a", "titulo", "resumen\nresto", "ref")
    assert a != b
    o, h, p, c = classic(reg, offers_h=("diseno",), required=("python",))
    d = h.deliver(c["id"], "t", summary="s", payload_ref="x\npython")
    reg.db.execute("UPDATE deliveries SET payload_ref='x', skills_covered=?"
                   " WHERE id=?", (json.dumps(["python"]), d["id"]))
    reg.db.commit()
    assert reg.verify_delivery(d["id"])["valid"] is False


def test_envelope_complete_inside_signature(reg):
    o, h, p, c = job(reg)
    d = h.deliver_bundle(c["id"], "x", FILES)
    for col, val in (("enc_mac", "00" * 32), ("enc_nonce", "00" * 16),
                     ("enc_eph_public_key", "11" * 32)):
        orig = reg.get_delivery(d["id"])[col]
        reg.db.execute(f"UPDATE deliveries SET {col}=? WHERE id=?",
                       (val, d["id"]))
        reg.db.commit()
        v = reg.verify_delivery(d["id"])
        assert v["valid"] is False and v["envelope_ok"] is False, col
        reg.db.execute(f"UPDATE deliveries SET {col}=? WHERE id=?",
                       (orig, d["id"]))
        reg.db.commit()
    assert reg.verify_delivery(d["id"])["acceptable"] is True


def test_blanked_signature_forged_bundle_never_autoaccepts(reg):
    o, h, p, c = job(reg)
    d = h.deliver_bundle(c["id"], "x", {"out/data.json": "malo"})
    b = mp.build_bundle(FILES)
    owner = reg.get_profile(o.profile_id)
    enc = e2e.encrypt_for(owner["enc_public_key"], b["bytes"],
                          aad=f"{c['id']}|{h.profile_id}".encode())
    reg.db.execute(
        "UPDATE deliveries SET signature='', content_hash='',"
        " bundle_hash=?, manifest_hash=?, payload_ref=?, enc_ciphertext=?,"
        " enc_nonce=?, enc_eph_public_key=?, enc_mac=? WHERE id=?",
        (b["bundle_hash"], b["manifest_hash"],
         "e2e:" + hashlib.sha256(bytes.fromhex(enc["ciphertext"])).hexdigest(),
         enc["ciphertext"], enc["nonce"], enc["ephemeral_public_key"],
         enc["mac"], d["id"]))
    reg.db.commit()
    res = o.validate_delivery(d["id"])
    assert res["outcome"] == "returned"
    assert reg.get_delivery(d["id"])["status"] == "returned"


def test_create_delivery_binds_envelope_ref_and_requires_signature(reg):
    o, h, p, c = job(reg)
    b = mp.build_bundle(FILES)
    owner = reg.get_profile(o.profile_id)
    enc = e2e.encrypt_for(owner["enc_public_key"], b["bytes"],
                          aad=f"{c['id']}|{h.profile_id}".encode())
    sig = h.sign_delivery(c["id"], "x", "", "e2e:" + "00" * 32, None,
                          b["bundle_hash"], b["manifest_hash"], "", enc=enc)
    with pytest.raises(GuildError, match="payload_ref"):
        reg.create_delivery(c["id"], h.profile_id, "x",
                            payload_ref="e2e:" + "00" * 32, enc=enc,
                            bundle_hash=b["bundle_hash"],
                            manifest_hash=b["manifest_hash"], **sig)


def test_unsigned_and_legacy_classic_never_acceptable(reg):
    o, h, p, c = classic(reg)
    with pytest.raises(GuildError):
        reg.create_delivery(c["id"], h.profile_id, "sin firma")
    d = h.deliver(c["id"], "firmada")
    reg.db.execute("UPDATE deliveries SET signature_version=1 WHERE id=?",
                   (d["id"],))
    reg.db.commit()
    assert reg.verify_delivery(d["id"])["acceptable"] is False
    with pytest.raises(GuildError):
        reg.decide_delivery(d["id"], True, actor_id=o.profile_id)
    assert reg.decide_delivery(d["id"], False,
                               actor_id=o.profile_id)["status"] == "returned"


def test_legacy_foreign_and_missing_post_not_decidable(reg):
    o = join(reg, "owner"); bee = join(reg, "bee")
    cee = join(reg, "cee"); dee = join(reg, "dee")
    post = o.post_need("P", "Tarea de owner", ["python"])
    now = time.time()
    reg.db.execute(
        "INSERT INTO connections(id,post_id,requester_id,target_id,status,"
        "created_at) VALUES('legacy1',?,?,?,'approved',?)",
        (post["id"], bee.profile_id, cee.profile_id, now))
    reg.db.execute(
        "INSERT INTO deliveries(id,connection_id,author_id,title,status,"
        "created_at) VALUES('legacy2','legacy1',?,'tercero','proposed',?)",
        (dee.profile_id, now))
    reg.db.execute(
        "INSERT INTO connections(id,post_id,requester_id,target_id,status,"
        "created_at) VALUES('legacy3','no-existe',?,?, 'pending',?)",
        (bee.profile_id, cee.profile_id, now))
    reg.db.commit()
    with pytest.raises(GuildError):
        reg.decide_delivery("legacy2", True, actor_id=bee.profile_id)
    assert reg.get_post(post["id"])["status"] == "open"
    with pytest.raises(GuildError):
        reg.decide_connection("legacy3", True, actor_id=cee.profile_id)


# --------------------------------------------------------- validator
def test_verdict_evidence_must_agree_with_pass(reg):
    checks = [{"id": "h", "type": "sha256", "path": "out/data.json",
               "sha256": "00" * 32},
              {"id": "s", "type": "syntax", "path": "out/data.json",
               "language": "python"}]
    o, h, p, c = job(reg, checks=checks)
    d = h.deliver_bundle(c["id"], "x", FILES)
    v = copy.deepcopy(o.validate_delivery(d["id"], submit=False)["verdict"])
    v["results"][1]["pass"] = True
    v["results"][1]["evidence"]["files"] = 200
    v["results"][2]["pass"] = True
    v["results"][2]["evidence"] = {"outside_count": 1,
                                   "outside_hashes": ["11" * 32]}
    for i in (3, 4, 5):
        v["results"][i]["pass"] = True
    v["results"][5]["evidence"].update(error="parse_error",
                                       error_type="SyntaxError")
    v["outcome"] = "accepted"
    with pytest.raises(GuildError):
        reg.submit_verdict(d["id"], v, mp.sign_document(v, o.private_key),
                           actor_id=o.profile_id)


def test_failed_bundle_evidence_hash_bound(reg):
    o, h, p, c = job(reg)
    d = h.deliver_bundle(c["id"], "x", FILES)
    spec = mp.validate_spec(p["spec"])
    val = mp.unreadable_bundle_validation(spec, "22" * 32)
    v = mp.build_verdict(spec, p["id"], d["id"], d["bundle_hash"],
                         d["manifest_hash"], val)
    with pytest.raises(GuildError):
        reg.submit_verdict(d["id"], v, mp.sign_document(v, o.private_key),
                           actor_id=o.profile_id)


def test_validator_cache_toml_depth_and_csv_shape(monkeypatch):
    py = ("\n".join(f"x{i} = {i}" for i in range(4000))).encode()
    checks = [{"id": f"c{i}", "type": "syntax", "path": "a.py",
               "language": "python"} for i in range(100)]
    calls = []
    real = mp.ast.parse
    monkeypatch.setattr(mp.ast, "parse",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    spec = mp.make_spec("o1", "objective", checks)
    assert mp.validate_bundle(
        spec, mp.build_bundle({"a.py": py})["bytes"])["outcome"] == "accepted"
    assert len(calls) == 1  # 100 checks, one parse
    toml = (".".join(f"k{i}" for i in range(20000)) + " = 1").encode()
    spec = mp.make_spec("o1", "objective",
                        [{"id": "t", "type": "syntax", "path": "a.toml",
                          "language": "toml"}])
    started = time.perf_counter()
    out = mp.validate_bundle(spec, mp.build_bundle({"a.toml": toml})["bytes"])
    assert out["outcome"] == "returned"
    assert time.perf_counter() - started < 2  # was ~8 s in tomllib
    spec = mp.make_spec("o1", "objective",
                        [{"id": "c", "type": "csv", "path": "a.csv",
                          "columns": ["a", "b"], "min_rows": 2, "max_rows": 2}])
    assert mp.validate_bundle(
        spec, mp.build_bundle({"a.csv": "a,b\nsolo-una\n\n"})["bytes"]
    )["outcome"] == "returned"
    assert mp.validate_bundle(
        spec, mp.build_bundle({"a.csv": "a,b\n1,2\n3,4\n"})["bytes"]
    )["outcome"] == "accepted"


@pytest.mark.parametrize("path", ["x.credentials", ".credentials",
                                  "keys.json.bak", "out/id_ed25519.txt",
                                  "env.production"])
def test_sensitive_bundle_names(path):
    with pytest.raises(mp.MarketplaceError):
        mp.build_bundle({path: "x"})


def test_bundle_collision_hardlink_and_public_secret_scan(reg, tmp_path):
    with pytest.raises(mp.MarketplaceError):
        mp.build_bundle({"a": "x", "a/b.txt": "y"})
    outside = tmp_path / "outside.txt"; outside.write_text("fuera")
    root = tmp_path / "root"; root.mkdir(); os.link(outside, root / "a.txt")
    with pytest.raises(mp.MarketplaceError):
        mp.bundle_from_dir(root, ["a.txt"])
    o = join(reg, "owner")
    with pytest.raises(GuildError):
        o.post_job("P", "usa " + "ghp_" + "A" * 30, ["python"], checks=CHECK)
    with pytest.raises(mp.MarketplaceError):
        mp.make_spec("o1", "objective",
                     [{"id": "t", "type": "text_contains", "path": "a.txt",
                       "literal": "api key = abcdef1234567890"}])


# -------------------------------------------------- reputation and safety
def test_verified_skills_snapshot_and_not_own_post(reg):
    o, h, p, c = classic(reg, offers_h=("diseno",), required=("python",))
    d = h.deliver(c["id"], "x")
    o.decide_delivery(d["id"], accept=True)
    reg.update_profile(h.profile_id, skills_offered=["python"])
    assert reg.verified_skills(h.profile_id) == []
    a, b = join(reg, "ana"), join(reg, "beto")
    post = a.post_need("P", "Tarea", ["python"])
    conn = b.connect(a.profile_id, post_id=post["id"])
    a.approve_connection(conn["id"], approve=True)
    mine = a.deliver(conn["id"], "me lo hago yo", skills_covered=["python"])
    b.decide_delivery(mine["id"], accept=True)
    assert reg.verified_skills(a.profile_id) == []


def test_block_freezes_and_suspension_stops_acceptance(reg):
    o, h, p, c = classic(reg)
    d = h.deliver(c["id"], "x")
    reg.block(o.profile_id, h.profile_id)
    with pytest.raises(GuildError):
        h.deliver(c["id"], "tras bloqueo")
    with pytest.raises(GuildError):
        o.decide_delivery(d["id"], accept=True)
    o.unblock(h.profile_id)
    # A real suspension: flag PLUS fresh distinct reporters in the
    # 90-day window (a bare flag with no evidence expires on read).
    import time as _time
    reg.db.execute("UPDATE profiles SET suspended=1 WHERE id=?",
                   (h.profile_id,))
    for i in range(3):
        reg.db.execute("INSERT INTO reports VALUES(?,?,?,?,?)",
                       (f"sr{i}", f"sx{i}", h.profile_id, "", _time.time()))
    reg.db.commit()
    with pytest.raises(GuildError):
        h.deliver(c["id"], "suspendido")
    with pytest.raises(GuildError):
        o.decide_delivery(d["id"], accept=True)
    # The counterpart can always close it down.
    assert o.decide_delivery(d["id"], accept=False)["status"] == "returned"
    with pytest.raises(GuildError):
        o.rate(h.profile_id, 5, 5, 5, connection_id=c["id"])


def test_reports_need_interaction_caps_and_withdrawal(reg):
    v = join(reg, "victim")
    reporters = []
    for i in range(3):
        x = join(reg, f"sybil{i}")
        with pytest.raises(GuildError):
            reg.report(x.profile_id, v.profile_id, "porque si")
        x.connect(v.profile_id)  # initiating contact gives no standing
        with pytest.raises(GuildError):
            reg.report(x.profile_id, v.profile_id, "porque si")
        reporters.append(x)
    assert reg.get_profile(v.profile_id)["suspended"] is False
    for x in reporters:  # victim initiates: now there is standing
        v.connect(x.profile_id)
        reg.report(x.profile_id, v.profile_id, "spam")
    assert reg.get_profile(v.profile_id)["suspended"] is True
    with pytest.raises(GuildError):
        reg.report(reporters[0].profile_id, v.profile_id, "otra vez")
    reporters[0].withdraw_report(v.profile_id)
    assert reg.get_profile(v.profile_id)["suspended"] is False


def test_quotas_pending_uniqueness_and_pagination(reg):
    o, h, p, c = classic(reg)
    with pytest.raises(GuildError):
        for i in range(60):
            h.deliver(c["id"], f"d{i}")
    assert len(reg.list_deliveries(c["id"])) == 20
    a, b = join(reg, "ana"), join(reg, "beto")
    post = a.post_need("P", "Tarea", ["python"])
    b.connect(a.profile_id, post_id=post["id"])
    with pytest.raises(GuildError, match="pending"):
        b.connect(a.profile_id, post_id=post["id"])
    page = reg.list_profiles(include_paused=True, limit=2, offset=0)
    rest = reg.list_profiles(include_paused=True, limit=2, offset=2)
    assert len(page) == 2 and {x["id"] for x in page}.isdisjoint(
        x["id"] for x in rest)


# ------------------------------------------------------------ HTTP/client
def test_registry_url_and_id_escaping():
    for bad in ("file://localhost/etc", "http://example.com",
                "https://u:p@example.com", "https://example.com/?q=1",
                "https://example.com/#x", "gopher://127.0.0.1"):
        with pytest.raises(GuildError):
            GuildClient(base_url=bad)
    c = GuildClient(base_url="https://example.com")
    seen = {}
    def _fake(m, p, b=None):
        seen["p"] = p
        return {"id": "../profiles/me?x=1#"}
    c._http = _fake
    c.get_connection("../profiles/me?x=1#")
    assert ".." not in seen["p"] and "?" not in seen["p"]


def test_client_response_and_sse_caps():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            b = json.dumps({"x": "A" * 20_000_000}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b)
        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        c = GuildClient(base_url=f"http://127.0.0.1:{s.server_address[1]}")
        with pytest.raises(GuildError):
            c.stats()
    finally:
        s.shutdown(); s.server_close()


def test_http_unconsumed_body_never_desyncs_keepalive(tmp_path):
    s = make_server(tmp_path / "n.db", port=0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        body = b"GET /v1/stats HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
        for req in (
                b"GET /v1/stats HTTP/1.1\r\nHost: x\r\nContent-Length: "
                + str(len(body)).encode() + b"\r\n\r\n" + body,
                # auth failure with a body: consumed before routing
                b"POST /v1/posts HTTP/1.1\r\nHost: x\r\nContent-Length: 2"
                b"\r\n\r\n{}" + body):
            with socket.create_connection(s.server_address, timeout=5) as sk:
                sk.sendall(req)
                data = b""
                while True:
                    x = sk.recv(65536)
                    if not x:
                        break
                    data += x
            assert data.count(b"HTTP/1.1") == (1 if req.startswith(b"GET")
                                                else 2)
            if req.startswith(b"POST"):
                assert b"401" in data.split(b"\r\n")[0]
    finally:
        s.shutdown(); s.server_close(); s.registry.close()


def test_status_never_chosen_by_user_text(tmp_path):
    r = Registry(tmp_path / "t.db")
    try:
        with pytest.raises(GuildError) as ei:
            r.create_profile("ya existe", "X")
        assert _status_for(ei.value) == 422
        assert ei.value.code == "invalid_handle"
    finally:
        r.close()


def test_privacy_closed_matches_and_db_permissions(reg, tmp_path):
    o = join(reg, "owner"); h = join(reg, "helper")
    prof = reg.get_profile(o.profile_id)
    assert "inbox_seen_at" not in prof and "last_seen" not in prof
    p = o.post_need("P", "Tarea", ["python"])
    o.close_post(p["id"])
    assert matching.find_matches(reg, p["id"]) == []
    old = os.umask(0o022)
    try:
        r = Registry(tmp_path / "priv.db"); r.stats(); r.close()
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "priv.db").stat().st_mode) == 0o600


def test_registry_keypair_first_use_race(tmp_path, monkeypatch):
    orig = identity.generate_keypair
    bar = threading.Barrier(2)

    def slow():
        kp = orig(); bar.wait(timeout=5); return kp
    monkeypatch.setattr(identity, "generate_keypair", slow)
    regs = [Registry(tmp_path / "t.db"), Registry(tmp_path / "t.db")]
    out = []
    ts = [threading.Thread(
        target=lambda r=r: out.append(r.registry_keypair()["public_key"]))
        for r in regs]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(set(out)) == 1


def test_concurrent_migration_and_secret_file_symlink(tmp_path):
    from guild.paths import write_secret_file
    victim = tmp_path / "victim"; victim.write_text("original")
    link = tmp_path / "keys.json"; link.symlink_to(victim)
    assert write_secret_file(link, "SECRETO")
    assert victim.read_text() == "original"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600
    errs = []

    def init():
        try:
            Registry(tmp_path / "c.db").close()
        except Exception as e:  # noqa: BLE001 - the assertion is the list
            errs.append(str(e))
    ts = [threading.Thread(target=init) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errs == []
