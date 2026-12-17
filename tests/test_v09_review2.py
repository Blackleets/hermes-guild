"""Segunda verificación independiente de v0.9 (17/12/2026).

P1 reproducidos por el revisor: carreras entre hilos (doble
aceptación subjetiva, accept+return de la misma entrega, ratings
6 sobre tope 3, posts 7 sobre 5), conexiones SQLite retenidas para
siempre, objetivo atascado (sobre indescifrable; spec ~64 KB con
veredicto > tope) y evidencia path/pointer en texto libre firmada.
Más los P2/P3 razonables: cierres clásicos, bool/tipos/topes HTTP,
surrogates, GET con Content-Length, timeout, escaneo básico
ampliado, sintaxis objetiva declarada, claves duplicadas, puntero
/01, rutas NFC/Windows/control, caché de versión y verify ajeno.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import socket
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from guild import marketplace as mp  # noqa: E402
from guild import server as server_mod  # noqa: E402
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
    yield f"http://127.0.0.1:{server.server_address[1]}", server
    server.shutdown(); server.server_close(); server.registry.close()


def _join(reg, handle, base_url=None):
    c = GuildClient(registry=reg, base_url=base_url)
    c.join(handle, handle.title(), "muse", skills_offered=["python"],
           languages=["es"], timezone="Europe/Madrid")
    return c


def _race(fn, args):
    """Todos a la vez; devuelve (éxitos, errores GuildError)."""
    barrier = threading.Barrier(len(args))

    def run(a):
        barrier.wait(timeout=10)
        try:
            return ("ok", fn(a))
        except GuildError as exc:
            return ("err", str(exc))

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(args)) as pool:
        out = list(pool.map(run, args))
    return ([v for k, v in out if k == "ok"],
            [v for k, v in out if k == "err"])


def _job(reg, kind="objective", helpers=1):
    owner = _join(reg, "owner")
    post = owner.post_job("P", "Trabajo acotado", ["python"], kind=kind,
                          checks=CHECK, allowed_paths=["out/**"])
    people = []
    for i in range(helpers):
        h = _join(reg, f"helper{i}")
        conn = h.connect(owner.profile_id, post_id=post["id"])
        owner.approve_connection(conn["id"], approve=True)
        people.append((h, conn))
    return owner, post, people


# --------------------------------------------------------------- P1 carreras
def test_subjective_parallel_acceptances_exactly_one_wins(reg):
    owner, post, people = _job(reg, kind="subjective", helpers=2)
    ds = [h.deliver_bundle(c["id"], "Diseño", FILES) for h, c in people]
    ok, err = _race(lambda d: owner.decide_delivery(d["id"], accept=True), ds)
    assert len(ok) == 1 and len(err) == 1
    assert [reg.get_delivery(d["id"])["status"] for d in ds].count("accepted") == 1
    assert reg.get_post(post["id"])["status"] == "resolved"


def test_same_delivery_accept_and_return_exactly_one(reg):
    owner, _p, people = _job(reg, kind="subjective")
    h, conn = people[0]
    d = h.deliver_bundle(conn["id"], "Diseño", FILES)
    ok, err = _race(lambda a: owner.decide_delivery(d["id"], accept=a),
                    [True, False, True, False])
    assert len(ok) == 1 and len(err) == 3
    assert reg.get_delivery(d["id"])["status"] in ("accepted", "returned")


def test_ratings_pair_cap_under_threads(reg):
    owner, helper = _join(reg, "owner"), _join(reg, "helper")
    conns = []
    for i in range(6):
        conn = helper.connect(owner.profile_id, message=f"v{i}")
        owner.approve_connection(conn["id"], approve=True)
        d = helper.deliver(conn["id"], f"T{i}", "ok")
        owner.decide_delivery(d["id"], accept=True)
        conns.append(conn)
    ok, err = _race(lambda c: owner.rate(helper.profile_id, 5, 5, 5,
                                         connection_id=c["id"]), conns)
    assert len(ok) == 3 and len(err) == 3          # no 6 sobre tope 3
    assert len(reg.list_ratings(helper.profile_id)) == 3


def test_antispam_posts_and_connections_under_threads(tmp_path):
    reg = Registry(tmp_path / "lim.db",
                   limits={"max_connection_requests_day": 3})
    try:
        owner, helper = _join(reg, "owner"), _join(reg, "helper")
        ok, err = _race(lambda i: owner.post_need(
            "P", f"Tarea {i}", ["python"], need_type="capacidad"), range(7))
        assert len(ok) == 5 and len(err) == 2      # no 7 sobre 5
        # v0.10: one pending per pair, so the daily cap is raced
        # against distinct targets.
        targets = [_join(reg, f"t{i}") for i in range(6)]
        ok, err = _race(lambda i: helper.connect(targets[i].profile_id,
                                                 message=f"m{i}"), range(6))
        assert len(ok) == 3 and len(err) == 3
        conn = ok[0]
        decider = next(t for t in targets
                       if t.profile_id == conn["target_id"])
        ok, err = _race(lambda a: decider.approve_connection(conn["id"],
                                                            approve=a),
                        [True, False, True, False])
        assert len(ok) == 1 and len(err) == 3
    finally:
        reg.close()


def test_parallel_same_verdict_is_one_verdict(reg):
    owner, _p, people = _job(reg)
    h, conn = people[0]
    d = h.deliver_bundle(conn["id"], "Informe", FILES)
    ok, err = _race(lambda _i: owner.validate_delivery(d["id"]), range(4))
    assert err == [] and len(ok) == 4
    assert sum(1 for r in ok if not r["idempotent"]) == 1
    assert reg.get_delivery(d["id"])["status"] == "accepted"


# ----------------------------------------------------------- P1 fuga SQLite
def test_sqlite_connections_do_not_outlive_threads(reg, http):
    def use():
        reg.db.execute("SELECT 1").fetchone()
    threads = [threading.Thread(target=use) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    t = threading.Thread(target=use); t.start(); t.join()
    # Al nacer la última se cerraron las de hilos muertos: queda la
    # del hilo principal como mucho.
    assert len(reg._connections) <= 2
    base, server = http
    c = _join(None, "web", base_url=base)
    for _ in range(8):
        c.stats()
    assert server.registry._connections == {} or all(
        ident in {t.ident for t in threading.enumerate()}
        for ident in server.registry._connections)


# -------------------------------------------------------- P1 objetivo atascado
def test_undecryptable_signed_envelope_gets_returned_verdict(reg):
    owner, _p, people = _job(reg)
    h, conn = people[0]
    ciphertext = bytes(range(64))
    ref = "e2e:" + hashlib.sha256(ciphertext).hexdigest()
    sobre = {"ciphertext": ciphertext.hex(), "nonce": "11" * 16,
             "ephemeral_public_key": "22" * 32, "mac": "33" * 32}
    firmado = h.sign_delivery(conn["id"], "Basura", "", ref,
                              bundle_hash="a" * 64, manifest_hash="b" * 64,
                              enc=sobre)
    d = reg.create_delivery(
        conn["id"], h.profile_id, "Basura", payload_ref=ref, **firmado,
        enc=sobre,
        bundle_hash="a" * 64, manifest_hash="b" * 64)
    clave = owner.enc_private_key
    owner.enc_private_key = None        # sin MI clave no se inventa veredicto
    with pytest.raises(GuildError):
        owner.validate_delivery(d["id"])
    assert reg.get_delivery(d["id"])["status"] == "proposed"
    owner.enc_private_key = clave
    res = owner.validate_delivery(d["id"])
    assert res["outcome"] == "returned"
    assert res["verdict"]["results"][0]["evidence"]["error"] == "invalid_bundle"
    assert reg.get_delivery(d["id"])["status"] == "returned"


def test_near_cap_spec_always_has_a_bounded_verdict(reg):
    checks = [{"id": f"c{i:03d}", "type": "json_pointer_range",
               "path": "out/" + "a" * 195 + ".json",
               "pointer": "/" + "/".join(["x" * 20] * 17), "min": 0}
              for i in range(100)]
    spec = mp.make_spec("owner1", "objective", checks)
    assert len(mp.canonical_json(spec).encode()) > 63_000
    assert mp._worst_verdict_bytes(spec) <= mp.MAX_VERDICT_BYTES
    res = mp.validate_bundle(spec, mp.build_bundle(FILES)["bytes"])
    verdict = mp.build_verdict(spec, "p" * 16, "d" * 16, "0" * 64,
                               "1" * 64, res)
    assert len(mp.canonical_json(verdict).encode()) <= mp.MAX_VERDICT_BYTES
    assert "a" * 100 not in mp.canonical_json(verdict)   # sin rutas en claro


# ------------------------------------------------------------- P1 evidencia
def test_signed_evidence_must_be_exactly_the_locked_check(reg):
    owner = _join(reg, "owner")
    checks = [{"id": "t", "type": "text_contains", "path": "out/a.txt",
               "literal": "hola"}]
    post = owner.post_job("P", "Texto", ["python"], checks=checks)
    h = _join(reg, "helper")
    conn = h.connect(owner.profile_id, post_id=post["id"])
    owner.approve_connection(conn["id"], approve=True)
    d = h.deliver_bundle(conn["id"], "T", {"out/a.txt": "hola"})
    bueno = owner.validate_delivery(d["id"], submit=False)["verdict"]
    ataques = []
    for mutar in (
            lambda v: v["results"][4]["evidence"].update(path="texto libre"),
            lambda v: v["results"][4]["evidence"].update(pointer="/libre"),
            lambda v: v["results"][4]["evidence"].update(path_sha256="0" * 64),
            lambda v: v["results"][4]["evidence"].update(
                literal_sha256="0" * 64),
            lambda v: v["results"][1]["evidence"].update(max_files=999),
            lambda v: v["results"][4]["evidence"].update(error="texto_libre"),
            lambda v: v["results"][0]["evidence"].update(bundle_hash="0" * 64),
            lambda v: v["results"][4].update(
                evidence={"path_sha256": v["results"][4]["evidence"]["path_sha256"],
                          "size": 4}),
    ):
        v = json.loads(mp.canonical_json(bueno)); mutar(v); ataques.append(v)
    for v in ataques:
        firma = mp.sign_document(v, owner.private_key)   # firmado y todo
        with pytest.raises(GuildError, match="invalid"):
            reg.submit_verdict(d["id"], v, firma, actor_id=owner.profile_id)
    assert owner.validate_delivery(d["id"])["outcome"] == "accepted"


# ------------------------------------------------------------------ P2 clásico
def test_classic_closures_resolved_parts_closed_manual_gate(reg):
    owner, h1, h2 = _join(reg, "owner"), _join(reg, "h1"), _join(reg, "h2")
    post = owner.post_need("Web", "Dos partes", ["python"],
                           need_type="capacidad")
    ds = []
    for h in (h1, h2):
        conn = h.connect(owner.profile_id, post_id=post["id"])
        owner.approve_connection(conn["id"], approve=True)
        ds.append(h.deliver(conn["id"], "Parte", "ok"))
    owner.decide_delivery(ds[0]["id"], accept=True)     # resuelve el post
    assert reg.get_post(post["id"])["status"] == "resolved"
    # Declarado: la otra parte YA propuesta sí se puede aceptar.
    assert owner.decide_delivery(ds[1]["id"], accept=True)["status"] == "accepted"

    post2 = owner.post_need("Web", "Otra", ["python"], need_type="capacidad")
    conn = h1.connect(owner.profile_id, post_id=post2["id"])
    owner.approve_connection(conn["id"], approve=True)
    d = h1.deliver(conn["id"], "Tarde", "ok")
    owner.close_post(post2["id"])                       # cierre MANUAL
    with pytest.raises(GuildError, match="conflict"):
        owner.decide_delivery(d["id"], accept=True)
    assert owner.decide_delivery(d["id"], accept=False)["status"] == "returned"


# --------------------------------------------------------------------- P2 HTTP
def _raw(port, request: bytes) -> tuple[int, str]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(request); s.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = s.recv(65536)
            if not data:
                break
            chunks.append(data)
    text = b"".join(chunks).decode(errors="replace")
    return int(text.split(" ", 2)[1]), text


def test_http_strict_bools_types_caps_and_third_party_verify(http):
    base, _server = http
    owner = _join(None, "owner", base_url=base)
    helper = _join(None, "helper", base_url=base)
    tercero = _join(None, "tercero", base_url=base)
    post = owner.post_need("P", "Tarea", ["python"], need_type="capacidad")
    conn = helper.connect(owner.profile_id, post_id=post["id"])
    for malo in ("false", "true", 1, 0, None):
        with pytest.raises(GuildError, match="422"):
            owner._http("POST", f"/v1/connections/{conn['id']}/decide",
                        {"approve": malo})
    with pytest.raises(GuildError, match="422"):        # ausente tampoco
        owner._http("POST", f"/v1/connections/{conn['id']}/decide", {})
    owner.approve_connection(conn["id"], approve=True)
    d = helper.deliver(conn["id"], "T", "ok")
    with pytest.raises(GuildError, match="422"):
        owner._http("POST", f"/v1/deliveries/{d['id']}/decide",
                    {"accept": "false"})                # jamás acepta
    assert owner.get_delivery(d["id"])["status"] == "proposed"
    with pytest.raises(GuildError, match="403"):
        tercero.verify_delivery(d["id"])
    assert owner.verify_delivery(d["id"])["exists"] is True
    for method, path, body in (
            ("POST", "/v1/profiles", {"handle": {"x": 1}, "display_name": "X"}),
            ("POST", "/v1/profiles", {"handle": "nuevo", "display_name": "X",
                                      "bio": "x" * 2001}),
            ("POST", "/v1/profiles", {"handle": "nuevo", "display_name": "X",
                                      "skills_offered": {"a": 1}}),
            ("PATCH", "/v1/profiles/me", {"paused": "false"}),
            ("PATCH", "/v1/profiles/me", {"admin": True}),
            ("POST", "/v1/posts", {"project": "P", "task": {"x": 1},
                                   "need_type": "capacidad"}),
            ("POST", "/v1/posts", {"project": "P", "task": "x" * 5001,
                                   "need_type": "capacidad"}),
            ("POST", "/v1/connections", {"target_id": ["x"]}),
            ("POST", "/v1/connections", {"target_id": helper.profile_id,
                                         "message": "x" * 2001}),
            ("POST", "/v1/blocks", {"blocked_id": helper.profile_id,
                                    "reason": "x" * 501}),
            ("POST", f"/v1/posts/{post['id']}/close", {"resolved": "true"}),
    ):
        with pytest.raises(GuildError, match="4(00|03|09|22)"):
            owner._http(method, path, body)


def test_http_surrogate_duplicate_keys_get_length_and_timeout(http, tmp_path):
    base, server = http
    port = server.server_address[1]
    for body in (rb'{"handle":"\ud800","display_name":"X"}',
                 b'{"handle":"a","handle":"b","display_name":"X"}'):
        code, text = _raw(port, b"POST /v1/profiles HTTP/1.1\r\nHost: x\r\n"
                          b"Content-Length: " + str(len(body)).encode()
                          + b"\r\nConnection: close\r\n\r\n" + body)
        assert code == 400 and "Traceback" not in text
    for req in (b"GET /v1/stats HTTP/1.1\r\nHost: x\r\nContent-Length: abc\r\nConnection: close\r\n\r\n",
                b"GET /v1/stats HTTP/1.1\r\nHost: x\r\nContent-Length: 3\r\nConnection: close\r\n\r\nabc",
                b"GET /v1/events/list?after=abc HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"):
        code, _t = _raw(port, req)
        assert 400 <= code < 500
    assert _join(None, "vivo", base_url=base).stats()["protocol_version"] == "1.8"
    # Timeout: cuerpo a medio enviar no retiene el hilo ni da un 500.
    viejo = server_mod._Handler.timeout
    server_mod._Handler.timeout = 0.3
    lento = make_server(tmp_path / "slow.db", port=0)
    threading.Thread(target=lento.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(
                ("127.0.0.1", lento.server_address[1]), timeout=5) as s:
            s.sendall(b"POST /v1/profiles HTTP/1.1\r\nHost: x\r\n"
                      b"Content-Length: 100\r\n\r\n{")
            assert s.recv(4096) == b""      # cierre limpio tras el timeout
    finally:
        server_mod._Handler.timeout = viejo
        lento.shutdown(); lento.server_close(); lento.registry.close()


# ------------------------------------------------------- P2 escaneo y sintaxis
@pytest.mark.parametrize("content", [
    b'password = "hunter2x"', b"API_KEY=abcdefghij1234",
    b"sk_live_" + b"a" * 20, b"glpat-" + b"a" * 20,
    b"npm_" + b"a" * 24, b"eyJabcdefgh.abcdefgh.abcdefgh",
    b"Authorization: Bearer abcdefghijklmnop",
    b"client_secret: abcdefghij1234", b"ASIA" + b"A" * 16,
])
def test_basic_secret_scan_wider_but_still_basic(content):
    assert mp.scan_secrets("a.txt", content)
    with pytest.raises(mp.MarketplaceError):
        mp.build_bundle({"a.txt": content})


def test_secret_scan_names_spec_and_no_obvious_false_positives():
    for path in ("token.txt", "a/password.txt", "api_key.json", "kubeconfig",
                 ".git-credentials", "x.ppk", "id_rsa.pub", "wallet.dat"):
        with pytest.raises(mp.MarketplaceError):
            mp.build_bundle({path: "x"})
    assert mp.build_bundle({"auth.py": "import os\n"
                            "password = os.environ['X']\n"
                            "private_key = private_key\n"})
    for checks in (
            [{"id": "a", "type": "json_pointer_equals", "path": "a.json",
              "pointer": "/user/apiToken", "value": 1}],
            [{"id": "a", "type": "csv", "path": "a.csv",
              "columns": ["id", "password"]}],
            [{"id": "a", "type": "text_contains", "path": "a.txt",
              "literal": "sk_live_" + "a" * 20}]):
        with pytest.raises(mp.MarketplaceError, match="PUBLIC"):
            mp.make_spec("o", "objective", checks)


def test_objective_syntax_only_proves_it_parses_never_runs(tmp_path):
    # Declarado en PROTOCOL/ESTADO/plugin: objective+syntax puede
    # auto-aceptar que el código PARSEA; no prueba comportamiento ni
    # seguridad (eso es code_needs_sandbox) y jamás se ejecuta.
    marca = tmp_path / "ejecutado.txt"
    spec = mp.make_spec("o", "objective", [
        {"id": "s", "type": "syntax", "path": "a.py", "language": "python"}])
    bundle = mp.build_bundle({"a.py": f"open({str(marca)!r}, 'w').write('x')\n"})
    assert mp.validate_bundle(spec, bundle["bytes"])["outcome"] == "accepted"
    assert not marca.exists()


# ----------------------------------------------------------------------- P3
def test_p3_json_pointer_paths_and_version_cache():
    with pytest.raises(ValueError):
        mp.strict_json_loads('{"x": 1, "x": 2}')
    with pytest.raises(ValueError):
        mp.strict_json_loads(r'"\ud800"')
    spec = mp.make_spec("o", "objective", [
        {"id": "j", "type": "json_pointer_range", "path": "a.json",
         "pointer": "/01", "min": 0}])
    res = mp.validate_bundle(spec, mp.build_bundle({"a.json": "[1, 2]"})["bytes"])
    assert res["outcome"] == "returned"      # /01 no es el índice 1
    spec = mp.make_spec("o", "objective", [
        {"id": "j", "type": "json_pointer_range", "path": "a.json",
         "pointer": "/01", "min": 0}])
    res = mp.validate_bundle(
        spec, mp.build_bundle({"a.json": '{"01": 5}'})["bytes"])
    assert res["outcome"] == "accepted"      # como clave de objeto, sí
    for path in ("CON", "a/com1.txt", "a/b.", "a/b ", "a/b:c", "a/\x01b",
                 "a/<b>", "a/b\u202ec"):
        with pytest.raises(mp.MarketplaceError):
            mp.normalize_path(path)
    assert mp.normalize_path("cafe\u0301.txt") == "caf\u00e9.txt"   # NFC
    with pytest.raises(mp.MarketplaceError, match="duplicate"):
        mp.build_bundle({"caf\u00e9.txt": "1", "cafe\u0301.txt": "2"})
    c = GuildClient(base_url="http://127.0.0.1:9")
    llamadas = []

    def falso(method, path, body=None):
        llamadas.append(1)
        if len(llamadas) == 1:
            raise GuildError("HTTP 503: caído")
        return {"protocol_version": "1.7", "capabilities": ["locked_spec"]}

    c._http = falso
    with pytest.raises(GuildError, match="503"):
        c._capabilities()
    assert c._capabilities() == {"locked_spec"}   # el fallo no se cacheó
