"""Ataques de la verificación independiente de v0.9 (17/12/2026).

Cada test reproduce un defecto que bloqueaba publicar: validador que
lanzaba ante contenido hostil, evidencia en claro, spec pública sin
declarar, SQLite compartida entre hilos, HTTP que filtraba
excepciones, spec corrupta degradada a clásica, decisión manual
saltando la puerta, servidor v0.8.1 degradando en silencio, opt-in
sobreafirmado, farming de ratings y bundle con huecos.
"""
from __future__ import annotations

import concurrent.futures
import http.server as http_server
import json
import socket
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from guild import marketplace as mp  # noqa: E402
from guild.client import GuildClient  # noqa: E402
from guild.registry import GuildError, Registry  # noqa: E402
from guild.server import make_server  # noqa: E402

CHECK = [{"id": "data", "type": "file_present", "path": "out/data.json"}]
FILES = {"out/data.json": '{"total": 42}'}


@pytest.fixture()
def reg(tmp_path):
    r = Registry(tmp_path / "t.db")
    yield r
    r.close()


@pytest.fixture()
def http(tmp_path):
    server = make_server(tmp_path / "net.db", port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", server.server_address[1]
    server.shutdown(); server.server_close(); server.registry.close()


def _join(reg, handle, base_url=None):
    c = GuildClient(registry=reg, base_url=base_url)
    c.join(handle, handle.title(), "muse", skills_offered=["python"],
           languages=["es"], timezone="Europe/Madrid")
    return c


def _job(reg, kind="objective", checks=None, owner=None, helper=None):
    owner = owner or _join(reg, "owner")
    helper = helper or _join(reg, "helper")
    post = owner.post_job("P", "Trabajo acotado", ["python"], kind=kind,
                          checks=CHECK if checks is None else checks,
                          allowed_paths=["out/**"])
    conn = helper.connect(owner.profile_id, post_id=post["id"])
    owner.approve_connection(conn["id"], approve=True)
    return owner, helper, post, conn


def _validate(checks, files):
    spec = mp.make_spec("owner1", "objective", checks)
    return mp.validate_bundle(spec, mp.build_bundle(files)["bytes"])


# ------------------------------------------------------- 1. validador total
@pytest.mark.parametrize("content", [
    '{"x": NaN}', '{"x": Infinity}', '{"x": -Infinity}', '{"x": 1e999}',
    '{"x": ' + "9" * 5000 + "}",
    "[" * 500 + "]" * 500,
    '{"x": }', "\x00\x01",
])
def test_hostile_json_is_a_bounded_verdict_never_an_exception(content):
    for checks in (
            [{"id": "j", "type": "syntax", "path": "a.json", "language": "json"}],
            [{"id": "j", "type": "json_pointer_range", "path": "a.json",
              "pointer": "/x", "min": 0, "max": 10}],
            [{"id": "j", "type": "json_pointer_equals", "path": "a.json",
              "pointer": "/x", "value": 1}]):
        res = _validate(checks, {"a.json": content})
        assert res["outcome"] == "returned"
        assert len(mp.canonical_json(res)) < 4000


def test_hostile_toml_python_csv_and_bundle_are_bounded():
    deep_toml = "a = " + "[" * 400 + "]" * 400
    deep_py = "x = " + "(" * 5000 + "1" + ")" * 5000
    for checks, files in (
            ([{"id": "t", "type": "syntax", "path": "a.toml",
               "language": "toml"}], {"a.toml": deep_toml}),
            ([{"id": "t", "type": "syntax", "path": "a.py",
               "language": "python"}], {"a.py": deep_py}),
            ([{"id": "t", "type": "syntax", "path": "a.py",
               "language": "python"}], {"a.py": "x = 1\x00"}),
            ([{"id": "t", "type": "csv", "path": "a.csv", "min_rows": 1}],
             {"a.csv": "h\n" + "x" * 200_000 + "\n"}),
            ([{"id": "t", "type": "csv", "path": "a.csv", "min_rows": 1}],
             {"a.csv": b"h\x00\n1\n"})):
        assert _validate(checks, files)["outcome"] == "returned"
    spec = mp.make_spec("owner1", "objective", CHECK)
    for raw in (b"", b"[" * 5000, b'{"x": NaN}', "texto", None, 42,
                b"x" * 5_000_000):
        res = mp.validate_bundle(spec, raw)
        assert res["outcome"] == "returned"
        assert res["results"][0]["evidence"]["error"] == "invalid_bundle"


def test_deep_spec_and_huge_numbers_are_marketplace_errors():
    deep = cur = []
    for _ in range(300):
        nxt = []
        cur.append(nxt); cur = nxt
    with pytest.raises(mp.MarketplaceError):
        mp.make_spec("o", "objective", [
            {"id": "j", "type": "json_pointer_equals", "path": "a.json",
             "pointer": "/x", "value": deep}])
    with pytest.raises(mp.MarketplaceError):
        mp.make_spec("o", "objective", [
            {"id": "j", "type": "json_pointer_range", "path": "a.json",
             "pointer": "/x", "min": 10 ** 5000}])


# ------------------------------------------------- 2. evidencia sin contenido
def test_evidence_never_carries_plaintext_scalars_headers_or_paths():
    marca = "MARCA-PRIVADA-987654"
    checks = [
        {"id": "n", "type": "json_pointer_range", "path": "a.json",
         "pointer": "/n", "min": 0, "max": 10},
        {"id": "s", "type": "json_pointer_equals", "path": "a.json",
         "pointer": "/s", "value": "otra"},
        {"id": "c", "type": "csv", "path": "a.csv", "columns": ["x"]},
        {"id": "p", "type": "syntax", "path": "a.py", "language": "python"},
    ]
    spec = mp.make_spec("owner1", "objective", checks,
                        allowed_paths=["a.json", "a.csv", "a.py"])
    bundle = mp.build_bundle({
        "a.json": json.dumps({"n": 987654321, "s": marca}),
        "a.csv": f"{marca},otra\n1,2\n",
        "a.py": f"def roto(:  # {marca}\n",
        f"fuera-{marca}/x.txt": "x"})
    res = mp.validate_bundle(spec, bundle["bytes"])
    texto = mp.canonical_json(res)
    assert marca not in texto and "987654321" not in texto
    by_id = {r["id"]: r for r in res["results"]}
    assert by_id["c"]["evidence"]["column_count"] == 2
    assert by_id["n"]["evidence"]["actual"]["redacted"] is True


def test_verdict_evidence_allowlist_rejects_plaintext_and_depth():
    spec = mp.make_spec("owner1", "objective", CHECK)
    res = mp.validate_bundle(spec, mp.build_bundle(FILES)["bytes"])
    verdict = mp.build_verdict(spec, "p", "d", "0" * 64, "1" * 64, res)
    assert mp.validate_verdict_shape(verdict)
    for evidence in ({"actual": "contenido en claro"},
                     {"nota": "libre"},
                     {"error": "contenido en claro con espacios"},
                     {"actual": {"redacted": True, "type": "str",
                                 "size_bytes": 3, "sha256": "x"}},
                     {"outside_hashes": ["ruta/en/claro.txt"]}):
        bad = json.loads(mp.canonical_json(verdict))
        bad["results"][0]["evidence"] = evidence
        with pytest.raises(mp.MarketplaceError, match="evidence"):
            mp.validate_verdict_shape(bad)
    deep = json.loads(mp.canonical_json(verdict))
    cur = deep["results"][0]["evidence"] = {}
    for _ in range(200):
        cur["actual"] = {}
        cur = cur["actual"]
    with pytest.raises(mp.MarketplaceError):
        mp.validate_verdict_shape(deep)


# ------------------------------------------------------------ 3. spec pública
def test_spec_is_declared_public_and_credential_literals_refused(reg):
    owner, _h, post, _c = _job(reg)
    assert post["spec_visibility"] == "public"
    assert reg.list_posts()[0]["spec_visibility"] == "public"
    for checks in (
            [{"id": "a", "type": "text_contains", "path": "a.txt",
              "literal": "api_key=valor-privado"}],
            [{"id": "a", "type": "text_contains", "path": "a.txt",
              "literal": "ghp_" + "A" * 30}],
            [{"id": "a", "type": "json_pointer_equals", "path": "a.json",
              "pointer": "/password", "value": "x"}],
            [{"id": "a", "type": "json_pointer_equals", "path": "a.json",
              "pointer": "/x", "value": {"token": "abc"}}]):
        with pytest.raises(mp.MarketplaceError, match="PUBLIC"):
            mp.make_spec("o", "objective", checks)


# ---------------------------------------------------------- 4. concurrencia
def test_http_concurrent_writers_and_readers(http):
    base, _port = http

    def work(i):
        c = _join(None, f"user{i}", base_url=base)
        post = c.post_job("P", f"Trabajo {i}", ["python"], checks=CHECK)
        c.heartbeat()
        return post["id"], c.stats()["protocol_version"], c.get_post(post["id"])["id"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(work, range(12)))
    assert len({r[0] for r in results}) == 12
    assert all(r[1] == "1.7" and r[0] == r[2] for r in results)


# ------------------------------------------------------------------ 5. HTTP
def _raw(port, request: bytes) -> tuple[int, str]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(request)
        s.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = s.recv(65536)
            if not data:
                break
            chunks.append(data)
    text = b"".join(chunks).decode(errors="replace")
    return int(text.split(" ", 2)[1]), text


@pytest.mark.parametrize("length", ["abc", "-5", "1e9", "99999999999", "+3"])
def test_http_bad_content_length_is_4xx_without_exception_leak(http, length):
    _base, port = http
    code, text = _raw(port, (
        f"POST /v1/profiles HTTP/1.1\r\nHost: x\r\n"
        f"Content-Length: {length}\r\nConnection: close\r\n\r\n").encode())
    assert 400 <= code < 500
    assert "ValueError" not in text and "Traceback" not in text


def test_http_body_must_be_bounded_strict_json_object(http):
    _base, port = http
    for body, expected in ((b"[1,2]", 422), (b'"texto"', 422),
                           (b'{"x": NaN}', 400), (b"{", 400),
                           (b"[" * 500 + b"]" * 500, 400)):
        code, text = _raw(port, (
            b"POST /v1/profiles HTTP/1.1\r\nHost: x\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body))
        assert code == expected, text
        assert "Error:" not in text and "Traceback" not in text
    code, text = _raw(port, b"GET /v1/posts/x/matches?limit=abc HTTP/1.1\r\n"
                            b"Host: x\r\nConnection: close\r\n\r\n")
    assert code == 422 and "ValueError" not in text
    code, _t = _raw(port, b"POST /v1/profiles HTTP/1.1\r\nHost: x\r\n"
                          b"Content-Length: 10000001\r\nConnection: close\r\n\r\n")
    assert code == 413


def test_delivery_caps_title_summary_and_envelope(reg):
    owner = _join(reg, "owner"); helper = _join(reg, "helper")
    conn = helper.connect(owner.profile_id)
    owner.approve_connection(conn["id"], approve=True)
    for kw in ({"title": "x" * 201}, {"title": "ok", "summary": "x" * 2001},
               {"title": "ok", "payload_ref": "x" * 513}, {"title": "  "}):
        with pytest.raises(GuildError, match="invalid"):
            reg.create_delivery(conn["id"], helper.profile_id, **kw)
    enc = {"ciphertext": "aa", "nonce": "bb" * 16,
           "ephemeral_public_key": "cc" * 32, "mac": "dd" * 32}
    for bad in (dict(enc, nonce="bb"), dict(enc, mac="dd" * 31),
                dict(enc, extra="x"),
                dict(enc, ciphertext="aa" * 4_000_001)):
        with pytest.raises(GuildError):
            reg.create_delivery(conn["id"], helper.profile_id, "T", enc=bad)


# ------------------------------------------------------ 6. spec corrupta dura
@pytest.mark.parametrize("spec_json", ["", "{corrupto", "[1,2]", '{"x": NaN}'])
def test_corrupt_or_missing_spec_json_is_hard_rejection(reg, spec_json):
    owner, helper, post, conn = _job(reg)
    otro = _join(reg, "otro")
    reg.db.execute("UPDATE posts SET spec_json=? WHERE id=?",
                   (spec_json, post["id"]))
    reg.db.commit()
    visto = reg.get_post(post["id"])
    assert visto["spec_present"] and visto["spec_error"]
    with pytest.raises(GuildError, match="invalid_spec"):
        helper.deliver_bundle(conn["id"], "Informe", FILES)
    with pytest.raises(GuildError, match="invalid_spec"):
        otro.connect(owner.profile_id, post_id=post["id"])


# ------------------------------------------------- 7. puertas y paralelismo
def test_manual_decision_never_skips_the_locked_gate(reg):
    owner, helper, _p, conn = _job(reg)
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    for accept in (True, False):     # objetivo: ni aceptar ni devolver a mano
        with pytest.raises(GuildError, match="only by its signed"):
            owner.decide_delivery(d["id"], accept=accept)
    assert owner.validate_delivery(d["id"])["outcome"] == "accepted"

    owner2 = _join(reg, "owner2")
    _o, _h, _p2, conn2 = _job(reg, kind="code_needs_sandbox",
                              owner=owner2, helper=helper)
    d2 = helper.deliver_bundle(conn2["id"], "Código", FILES)
    with pytest.raises(GuildError, match="no sandbox"):
        owner2.decide_delivery(d2["id"], accept=True)
    assert owner2.decide_delivery(d2["id"], accept=False)["status"] == "returned"


def test_parallel_helpers_first_acceptance_wins_then_closed(reg):
    owner, helper, post, conn = _job(reg)
    helper2 = _join(reg, "helper2")
    conn2 = helper2.connect(owner.profile_id, post_id=post["id"])
    owner.approve_connection(conn2["id"], approve=True)
    pendiente = _join(reg, "pendiente")
    conn3 = pendiente.connect(owner.profile_id, post_id=post["id"])
    d1 = helper.deliver_bundle(conn["id"], "Uno", FILES)
    d2 = helper2.deliver_bundle(conn2["id"], "Dos", FILES)  # paralelo, abierto
    assert owner.validate_delivery(d1["id"])["outcome"] == "accepted"
    with pytest.raises(GuildError, match="conflict"):       # no segunda aceptación
        owner.validate_delivery(d2["id"])
    with pytest.raises(GuildError, match="conflict"):       # ni entregas nuevas
        helper2.deliver_bundle(conn2["id"], "Tarde", FILES)
    with pytest.raises(GuildError, match="conflict"):       # ni aprobar pendiente
        owner.approve_connection(conn3["id"], approve=True)
    with pytest.raises(GuildError, match="conflict"):       # ni conectar
        _join(reg, "tarde").connect(owner.profile_id, post_id=post["id"])


def test_closed_job_takes_no_deliveries(reg):
    owner, helper, post, conn = _job(reg)
    owner.close_post(post["id"])
    with pytest.raises(GuildError, match="conflict"):
        helper.deliver_bundle(conn["id"], "Tarde", FILES)


# ---------------------------------------------------- 8. servidor v0.8.1
def test_new_client_against_v081_server_fails_clear_never_degrades():
    seen = []

    class Old(http_server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)

        def do_GET(self):
            if self.path == "/v1/stats":   # v0.8.1: sin versión ni capacidades
                return self._send(200, {"profiles": 1, "posts_open": 1})
            if self.path == "/v1/posts":
                return self._send(200, [{"id": "abierto1", "status": "open"}])
            return self._send(404, {"error": "ruta no encontrada"})

        def do_POST(self):
            seen.append(self.path)
            return self._send(201, {"id": "clasico", "status": "open"})

    server = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Old)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        from guild import identity
        c = GuildClient(base_url=f"http://127.0.0.1:{server.server_address[1]}",
                        profile_id="owner1",
                        private_key=identity.generate_keypair()["private_key"])
        with pytest.raises(GuildError, match="unsupported_server"):
            c.post_job("P", "Trabajo", ["python"], checks=CHECK)
        assert seen == []                    # nada salió: no degradó a clásica
        assert c.get_post("abierto1")["id"] == "abierto1"   # tablón, como antes
        with pytest.raises(GuildError, match="unsupported_server"):
            c.get_post("cerrado1")           # error claro, no un None falso
    finally:
        server.shutdown(); server.server_close()


# ------------------------------------------------------------- 9. opt-in
def test_stuck_gate_is_caller_asserted_not_verified_consent(reg):
    owner = _join(reg, "owner")
    for falso in (False, "yes", 1, None):
        with pytest.raises(GuildError, match="stuck_signal_off"):
            owner.stuck_draft(opt_in=falso, project="X", task="atascado",
                              required_skills=[])
    draft = owner.stuck_draft(opt_in=True, preauthorized_metadata="yes",
                              project="X", task="atascado",
                              required_skills=[], checks=CHECK)
    assert draft["consent"] == {"source": "caller_asserted_api_gate",
                                "verified": False, "opt_in_asserted": True,
                                "preauthorized_metadata_asserted": False}
    assert draft["preauthorized_metadata"] is False


# ------------------------------------------------------------ 10. ratings
def test_rating_farming_pair_limit(reg):
    owner = _join(reg, "owner"); helper = _join(reg, "helper")
    for i in range(4):
        conn = helper.connect(owner.profile_id, message=f"vez {i}")
        owner.approve_connection(conn["id"], approve=True)
        d = helper.deliver(conn["id"], f"Trabajo {i}", "ok")
        owner.decide_delivery(d["id"], accept=True)
        if i < 3:
            owner.rate(helper.profile_id, 5, 5, 5, connection_id=conn["id"])
        else:
            with pytest.raises(GuildError, match="rating limit"):
                owner.rate(helper.profile_id, 5, 5, 5, connection_id=conn["id"])
    with pytest.raises(GuildError):          # tipos, no excepciones crudas
        owner.rate(helper.profile_id, "5", 5, 5, connection_id=conn["id"])


# ------------------------------------------------------------- 11. bundle
@pytest.mark.parametrize("path", [
    ".ssh/config", "a/.ssh/known_hosts", ".envrc", "credentials.txt",
    "a/credentials-old.json", "secret.txt", "secrets_backup/x.txt",
    "a/secret.json", ".aws/config", "SECRET.TXT",
])
def test_bundle_refuses_sensitive_names(path):
    with pytest.raises(mp.MarketplaceError):
        mp.build_bundle({path: "x"})


def test_bundle_case_duplicates_and_bounded_reads(tmp_path):
    with pytest.raises(mp.MarketplaceError, match="duplicate"):
        mp.build_bundle({"A.txt": "1", "a.txt": "2"})
    doc = json.loads(mp.build_bundle({"A.txt": "1"})["bytes"])
    doc["files"].append({"path": "a.txt",
                         "content_b64": doc["files"][0]["content_b64"]})
    with pytest.raises(mp.MarketplaceError, match="duplicate"):
        mp.parse_bundle(mp.canonical_json(doc).encode())
    doc = json.loads(mp.build_bundle({"A.txt": "1"})["bytes"])
    doc["files"][0]["content_b64"] = "eA==" * 300_000   # tope antes de decodificar
    with pytest.raises(mp.MarketplaceError, match="caps"):
        mp.parse_bundle(mp.canonical_json(doc).encode())
    root = tmp_path / "proj"; root.mkdir()
    (root / "grande.bin").write_bytes(b"x" * (mp.MAX_FILE_BYTES + 1))
    with pytest.raises(mp.MarketplaceError, match="caps"):
        mp.bundle_from_dir(root, ["grande.bin"])
    with pytest.raises(mp.MarketplaceError):
        mp.bundle_from_dir(root, [f"f{i}.txt" for i in range(mp.MAX_FILES + 1)])


# ----------------------------------------------------------- 12. migración
def test_supabase_migration_is_idempotent_and_duplicate_safe():
    sql = (ROOT / "supabase" / "schema.sql").read_text().lower()
    for col in ("spec_json", "spec_id", "spec_hash", "spec_signature",
                "bundle_hash", "manifest_hash", "base_manifest_hash"):
        assert f"add column if not exists {col}" in sql
    assert "having count(*) > 1" in sql      # duplicados históricos no rompen
    assert "solo metadatos" not in sql
