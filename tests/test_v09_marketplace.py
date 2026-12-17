"""Tests de v0.9 «Marketplace» (protocolo v1.7) — piloto seguro.

Spec bloqueada y firmada por el dueño, bundle aislado cifrado E2E,
validador declarativo PURO en el cliente del dueño (nada se ejecuta),
veredicto firmado que el registro re-verifica y transacciona, y el
cierre de los fallos de autorización demostrados en la auditoría del
17/12/2026: post ajeno/inexistente, tercero entregando, decisiones
sin actor y auto-rating repetido. Son tests de ataque, no de trámite.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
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


@pytest.fixture()
def reg(tmp_path):
    r = Registry(tmp_path / "t.db")
    yield r
    r.close()


@pytest.fixture()
def http(tmp_path):
    server = make_server(tmp_path / "net.db", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()
    server.registry.close()


def _join(reg, handle, offers=("python",), base_url=None):
    c = GuildClient(registry=reg, base_url=base_url)
    c.join(handle, handle.title(), "muse", skills_offered=list(offers),
           languages=["es"], timezone="Europe/Madrid")
    return c


FILES = {
    "out/data.json": json.dumps({"total": 42, "name": "rueda"}),
    "out/report.csv": "city,orders\nmostoles,3\nmadrid,5\n",
    "out/notes.md": "Informe listo. Sin secretos.\n",
    "out/app.py": "def total():\n    return 42\n",
    "out/config.toml": "[app]\nname = 'rueda'\n",
}
CHECKS = [
    {"id": "data", "type": "file_present", "path": "out/data.json"},
    {"id": "no-junk", "type": "file_absent", "path": "out/junk.tmp"},
    {"id": "notes-hash", "type": "sha256", "path": "out/notes.md",
     "sha256": hashlib.sha256(FILES["out/notes.md"].encode()).hexdigest()},
    {"id": "data-size", "type": "size", "path": "out/data.json",
     "min_bytes": 5, "max_bytes": 500},
    {"id": "name", "type": "json_pointer_equals", "path": "out/data.json",
     "pointer": "/name", "value": "rueda"},
    {"id": "total", "type": "json_pointer_range", "path": "out/data.json",
     "pointer": "/total", "min": 40, "max": 50},
    {"id": "csv", "type": "csv", "path": "out/report.csv",
     "columns": ["city", "orders"], "min_rows": 2, "max_rows": 10},
    {"id": "literal", "type": "text_contains", "path": "out/notes.md",
     "literal": "Informe listo"},
    {"id": "no-todo", "type": "text_not_contains", "path": "out/notes.md",
     "literal": "TODO"},
    {"id": "py", "type": "syntax", "path": "out/app.py", "language": "python"},
    {"id": "toml", "type": "syntax", "path": "out/config.toml", "language": "toml"},
    {"id": "json", "type": "syntax", "path": "out/data.json", "language": "json"},
]


def _job(reg, kind="objective", checks=None, base_url=None, **kw):
    owner = _join(reg, "owner", base_url=base_url)
    helper = _join(reg, "helper", base_url=base_url)
    post = owner.post_job("Proyecto", "Informe acotado con datos", ["python"],
                          kind=kind, checks=CHECKS if checks is None else checks,
                          allowed_paths=["out/**"], **kw)
    conn = helper.connect(owner.profile_id, post_id=post["id"], message="lo hago")
    owner.approve_connection(conn["id"], approve=True)
    return owner, helper, post, conn


# ------------------------------------------------------------- flujo feliz
def test_objective_job_auto_accepts_but_never_applies(reg):
    owner, helper, post, conn = _job(reg)
    assert post["spec"]["kind"] == "objective" and post["spec_hash"]
    assert post["spec_signature"]
    d = helper.deliver_bundle(conn["id"], "Informe", FILES,
                              skills_covered=["python"])
    assert d["encrypted"] and d["bundle_hash"] and d["manifest_hash"]
    assert reg.verify_delivery(d["id"])["valid"] is True
    res = owner.validate_delivery(d["id"])
    assert res["outcome"] == "accepted"
    assert all(r["pass"] for r in res["verdict"]["results"])
    assert res["delivery"]["status"] == "accepted"
    assert res["delivery"]["applied"] is False          # aceptada ≠ aplicada
    assert reg.get_post(post["id"])["status"] == "resolved"
    assert reg.get_verdict(d["id"])["outcome"] == "accepted"
    with pytest.raises(GuildError, match="forbidden"):
        helper.mark_applied(d["id"])
    assert owner.mark_applied(d["id"])["applied"] is True
    assert owner.mark_applied(d["id"])["applied"] is True   # idempotente


def test_objective_failure_returns_with_evidence(reg):
    owner, helper, _post, conn = _job(reg)
    bad = dict(FILES, **{"out/data.json": json.dumps({"total": 1, "name": "x"})})
    d = helper.deliver_bundle(conn["id"], "Informe mal", bad)
    res = owner.validate_delivery(d["id"])
    assert res["outcome"] == "returned"
    assert res["delivery"]["status"] == "returned"
    failed = {r["id"]: r for r in res["verdict"]["results"] if not r["pass"]}
    assert {"name", "total"} <= set(failed)
    # Ni un escalar en claro: tipo+tamaño+huella.
    assert failed["total"]["evidence"]["actual"]["redacted"] is True
    assert failed["total"]["evidence"]["actual"]["type"] == "int"


def test_subjective_and_code_never_auto_decide(reg, tmp_path):
    owner, helper, _p, conn = _job(reg, kind="subjective", checks=[])
    d = helper.deliver_bundle(conn["id"], "Diseño", {"out/notes.md": "bonito"})
    res = owner.validate_delivery(d["id"])
    assert res["outcome"] == "needs_owner"
    assert res["delivery"]["status"] == "proposed"      # manda el dueño
    assert owner.decide_delivery(d["id"], accept=True)["status"] == "accepted"

    # Código funcional: ni se ejecuta ni se auto-aprueba. El fichero
    # escribiría en disco si alguien lo corriera; el validador solo parsea.
    marca = tmp_path / "ejecutado.txt"
    owner2 = _join(reg, "owner2")
    post = owner2.post_job(
        "X", "Función que suma", ["python"], kind="code_needs_sandbox",
        checks=[{"id": "py", "type": "syntax", "path": "out/app.py",
                 "language": "python"}], allowed_paths=["out/**"])
    conn2 = helper.connect(owner2.profile_id, post_id=post["id"])
    owner2.approve_connection(conn2["id"], approve=True)
    codigo = f"open({str(marca)!r}, 'w').write('pwned')\n"
    d2 = helper.deliver_bundle(conn2["id"], "Código", {"out/app.py": codigo})
    res2 = owner2.validate_delivery(d2["id"])
    assert res2["outcome"] == "needs_sandbox"
    assert res2["delivery"]["status"] == "proposed"
    assert not marca.exists()


def test_verdict_idempotent_same_conflict_different(reg):
    owner, helper, _p, conn = _job(reg)
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    first = owner.validate_delivery(d["id"])
    again = owner.validate_delivery(d["id"])
    assert first["outcome"] == again["outcome"] == "accepted"
    assert again["idempotent"] is True


# ------------------------------------------------------------------- spec
def test_spec_allowlist_signature_and_replay(reg):
    owner = _join(reg, "owner")
    otro = _join(reg, "otro")
    with pytest.raises(GuildError, match="invalid_spec"):
        owner.post_job("X", "tarea", [], checks=[
            {"id": "sh", "type": "shell", "path": "a.txt", "cmd": "pytest"}])
    with pytest.raises(GuildError, match="invalid_spec"):
        owner.post_job("X", "tarea", [], kind="objective", checks=[])
    spec = mp.make_spec(owner.profile_id, "objective", CHECKS[:1])
    with pytest.raises(GuildError, match="forbidden"):   # firma de otro
        owner.post_need("X", "tarea", [], spec=spec,
                        spec_signature=mp.sign_document(spec, otro.private_key))
    firma = mp.sign_document(spec, owner.private_key)
    owner.post_need("X", "tarea", [], spec=spec, spec_signature=firma)
    with pytest.raises(GuildError, match="conflict"):    # replay de spec
        owner.post_need("Y", "otra", [], spec=spec, spec_signature=firma)


def test_tampered_spec_in_db_is_refused(reg):
    owner, helper, post, conn = _job(reg)
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    spec = dict(post["spec"], kind="subjective")
    reg.db.execute("UPDATE posts SET spec_json=? WHERE id=?",
                   (mp.canonical_json(spec), post["id"]))
    reg.db.commit()
    with pytest.raises(GuildError, match="tampered"):
        owner.validate_delivery(d["id"])
    assert reg.get_delivery(d["id"])["status"] == "proposed"


# ------------------------------------------------------------ autorización
def test_post_must_exist_be_open_and_belong_to_a_party(reg):
    owner, helper, post, _conn = _job(reg)
    tercero = _join(reg, "tercero")
    with pytest.raises(GuildError):                      # inexistente
        helper.connect(owner.profile_id, post_id="no-existe")
    with pytest.raises(GuildError, match="forbidden"):   # ajeno a ambos
        helper.connect(tercero.profile_id, post_id=post["id"])
    owner.close_post(post["id"])
    with pytest.raises(GuildError, match="conflict"):    # cerrado
        tercero.connect(owner.profile_id, post_id=post["id"])


def test_third_party_cannot_deliver_and_owner_cannot_deliver_job(reg):
    owner, helper, _p, conn = _job(reg)
    tercero = _join(reg, "tercero")
    with pytest.raises(GuildError, match="forbidden"):
        reg.create_delivery(conn["id"], tercero.profile_id, "Cuelo", "x")
    with pytest.raises(GuildError, match="forbidden"):   # solo el ayudante
        owner.deliver_bundle(conn["id"], "Yo mismo", FILES)
    with pytest.raises(GuildError, match="invalid_bundle"):
        helper.deliver(conn["id"], "Solo metadatos", "sin bundle")


def test_decisions_require_the_right_actor(reg):
    owner = _join(reg, "owner")
    helper = _join(reg, "helper")
    conn = helper.connect(owner.profile_id)
    with pytest.raises(GuildError, match="actor"):
        reg.decide_connection(conn["id"], approve=True)
    with pytest.raises(GuildError, match="forbidden"):
        reg.decide_connection(conn["id"], approve=True,
                              actor_id=helper.profile_id)
    owner.approve_connection(conn["id"], approve=True)
    d = helper.deliver(conn["id"], "Trabajo", "ok")
    with pytest.raises(GuildError, match="actor"):
        reg.decide_delivery(d["id"], accept=True)
    with pytest.raises(GuildError, match="forbidden"):
        reg.decide_delivery(d["id"], accept=True, actor_id=helper.profile_id)


def test_ratings_only_real_work_once(reg):
    owner, helper, _p, conn = _job(reg)
    tercero = _join(reg, "tercero")
    with pytest.raises(GuildError):                      # sin conexión
        owner.rate(helper.profile_id, 5, 5, 5)
    with pytest.raises(GuildError, match="conflict"):    # sin entrega decidida
        owner.rate(helper.profile_id, 5, 5, 5, connection_id=conn["id"])
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    owner.validate_delivery(d["id"])
    with pytest.raises(GuildError, match="forbidden"):   # auto-rating
        owner.rate(owner.profile_id, 5, 5, 5, connection_id=conn["id"])
    with pytest.raises(GuildError, match="forbidden"):   # tercero
        tercero.rate(helper.profile_id, 5, 5, 5, connection_id=conn["id"])
    assert owner.rate(helper.profile_id, 5, 5, 5,
                      connection_id=conn["id"])["ratings_count"] == 1
    with pytest.raises(GuildError, match="conflict"):    # repetido
        owner.rate(helper.profile_id, 5, 5, 5, connection_id=conn["id"])


# ----------------------------------------------------------------- bundle
def test_bundle_refuses_traversal_env_secret_oversize_and_symlink(tmp_path):
    for files in ({"../fuera.txt": "x"}, {"/abs.txt": "x"},
                  {"a/../../b.txt": "x"}, {".env": "x"}, {".git/config": "x"},
                  {"keys.json": "x"}, {"cert.pem": "x"},
                  {"a.txt": "token " + "ghp_" + "A" * 30},
                  {"big.bin": b"x" * (mp.MAX_FILE_BYTES + 1)}):
        with pytest.raises(mp.MarketplaceError):
            mp.build_bundle(files)
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "fuera.txt").write_text("secreto de fuera")
    (root / "link.txt").symlink_to(tmp_path / "fuera.txt")
    with pytest.raises(mp.MarketplaceError, match="symlink"):
        mp.bundle_from_dir(root, ["link.txt"])


def test_bundle_deterministic_and_manifest_tamper_fails():
    a = mp.build_bundle(FILES)
    b = mp.build_bundle(dict(reversed(list(FILES.items()))))
    assert a["bytes"] == b["bytes"] and a["bundle_hash"] == b["bundle_hash"]
    doc = json.loads(a["bytes"])
    doc["manifest"]["files"][0]["size"] += 1
    with pytest.raises(mp.MarketplaceError, match="manifest"):
        mp.parse_bundle(mp.canonical_json(doc).encode())
    doc = json.loads(a["bytes"])
    doc["files"].append(doc["files"][0])                 # duplicado
    with pytest.raises(mp.MarketplaceError, match="duplicate"):
        mp.parse_bundle(mp.canonical_json(doc).encode())


def test_validator_limits_and_path_rules_are_evidence():
    spec = mp.make_spec("owner1", "objective", CHECKS[:1],
                        limits={"max_files": 1},
                        allowed_paths=["out/**"],
                        forbidden_paths=["out/notes.md"])
    bundle = mp.build_bundle(FILES | {"otra/x.txt": "x"})
    res = mp.validate_bundle(spec, bundle["bytes"])
    by_id = {r["id"]: r for r in res["results"]}
    assert res["outcome"] == "returned"
    assert by_id["limits"]["pass"] is False
    assert by_id["allowed_paths"]["evidence"]["outside_count"] == 1
    assert by_id["allowed_paths"]["evidence"]["outside_hashes"] == [
        hashlib.sha256(b"otra/x.txt").hexdigest()]
    assert by_id["forbidden_paths"]["evidence"]["present_count"] == 1
    assert "otra/x.txt" not in json.dumps(res)


def test_base_manifest_hash_is_bound(reg):
    base = mp.build_bundle({"src/a.py": "x = 1\n"})["manifest_hash"]
    owner, helper, _p, conn = _job(reg, base_manifest_hash=base)
    with pytest.raises(GuildError, match="base_manifest_hash"):
        helper.deliver_bundle(conn["id"], "Sin base", FILES)
    d = helper.deliver_bundle(conn["id"], "Con base", FILES,
                              base_manifest_hash=base)
    assert owner.validate_delivery(d["id"])["outcome"] == "accepted"


# -------------------------------------------------------------- veredictos
def test_verdict_attacks_other_hash_signer_and_outcome_lie(reg):
    owner, helper, _p, conn = _job(reg)
    bad = dict(FILES, **{"out/data.json": json.dumps({"total": 1, "name": "x"})})
    d = helper.deliver_bundle(conn["id"], "Mal", bad)
    preview = owner.validate_delivery(d["id"], submit=False)
    verdict = preview["verdict"]
    assert verdict["outcome"] == "returned"

    def submit(v, key=owner.private_key, actor=owner.profile_id):
        return reg.submit_verdict(d["id"], v, mp.sign_document(v, key),
                                  actor_id=actor)

    with pytest.raises(GuildError, match="invalid_verdict"):
        submit(dict(verdict, delivery_hash="0" * 64))    # otro hash
    with pytest.raises(GuildError, match="forbidden"):
        submit(verdict, key=helper.private_key)          # otro firmante
    with pytest.raises(GuildError, match="invalid_verdict"):
        submit(dict(verdict, outcome="accepted"))        # mentira de outcome
    with pytest.raises(GuildError, match="invalid_verdict"):
        submit(dict(verdict, results=verdict["results"][:-1]))  # checks de menos
    with pytest.raises(GuildError, match="forbidden"):
        submit(verdict, actor=helper.profile_id)         # no es el dueño
    assert reg.get_delivery(d["id"])["status"] == "proposed"
    assert submit(verdict)["outcome"] == "returned"


# ------------------------------------------------------------ señal atasco
def test_stuck_draft_rules(reg, tmp_path):
    owner = _join(reg, "owner")
    with pytest.raises(GuildError, match="stuck_signal_off"):
        owner.stuck_draft(opt_in=False, project="X", task="atascado",
                          required_skills=[])
    draft = owner.stuck_draft(opt_in=True, project="X", task="Informe atascado",
                              required_skills=["python"], checks=CHECKS[:1],
                              snapshot_paths=["src/a.py"])
    assert reg.stats()["posts_open"] == 0                # borrador: nada sale
    with pytest.raises(GuildError, match="metadata_not_approved"):
        owner.publish_stuck_draft(draft)
    with pytest.raises(GuildError, match="snapshot_not_approved"):
        owner.publish_stuck_draft(draft, approve_metadata=True)
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("MARCA_PRIVADA = 1\n")
    post = owner.publish_stuck_draft(
        draft, approve_metadata=True,
        approved_snapshot_paths=["src/a.py"], snapshot_root=root)
    assert post["spec"]["base_manifest_hash"]             # solo la huella
    assert b"MARCA_PRIVADA" not in (tmp_path / "t.db").read_bytes()
    # Metadatos preautorizados: publica sin pregunta, sin snapshot.
    draft2 = owner.stuck_draft(opt_in=True, preauthorized_metadata=True,
                               project="X", task="Otro informe",
                               required_skills=[], checks=CHECKS[:1])
    assert owner.publish_stuck_draft(draft2)["status"] == "open"


# -------------------------------------------------------------------- HTTP
def test_http_marketplace_flow_and_third_party_403(http):
    owner, helper, post, conn = _job(None, base_url=http)
    tercero = _join(None, "tercero", base_url=http)
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    with pytest.raises(GuildError, match="403"):
        tercero.get_delivery(d["id"])
    with pytest.raises(GuildError, match="403"):
        tercero.deliver_bundle(conn["id"], "Cuelo", FILES)
    res = owner.validate_delivery(d["id"])
    assert res["outcome"] == "accepted"
    assert res["delivery"]["applied"] is False
    assert owner.get_post(post["id"])["status"] == "resolved"
    assert owner.mark_applied(d["id"])["applied"] is True
    with pytest.raises(GuildError, match="409"):         # post ya resuelto
        tercero.connect(owner.profile_id, post_id=post["id"])


def test_http_invalid_spec_is_422(http):
    owner = _join(None, "owner", base_url=http)
    spec = {"format": mp.SPEC_FORMAT, "spec_id": "abc123", "owner_id": owner.profile_id,
            "kind": "objective",
            "checks": [{"id": "sh", "type": "shell", "path": "a.txt"}]}
    with pytest.raises(GuildError, match="422"):
        owner.post_need("X", "tarea", [], spec=spec, spec_signature="00")


# --------------------------------------------------------------- migración
def test_old_db_migrates_without_deleting_duplicate_ratings(tmp_path):
    db = tmp_path / "old.db"
    raw = sqlite3.connect(db)
    raw.executescript("""
    CREATE TABLE posts(id TEXT PRIMARY KEY, author_id TEXT NOT NULL,
      project TEXT NOT NULL, task TEXT NOT NULL,
      required_skills TEXT NOT NULL DEFAULT '[]',
      offer_type TEXT NOT NULL DEFAULT 'reputacion', offer_detail TEXT DEFAULT '',
      need_type TEXT NOT NULL DEFAULT 'capacidad',
      status TEXT NOT NULL DEFAULT 'open', created_at REAL NOT NULL);
    CREATE TABLE deliveries(id TEXT PRIMARY KEY, connection_id TEXT NOT NULL,
      author_id TEXT NOT NULL, title TEXT NOT NULL, summary TEXT DEFAULT '',
      payload_ref TEXT DEFAULT '', content_hash TEXT DEFAULT '',
      signature TEXT DEFAULT '', skills_covered TEXT NOT NULL DEFAULT '',
      enc_ciphertext TEXT DEFAULT '', enc_nonce TEXT DEFAULT '',
      enc_eph_public_key TEXT DEFAULT '', enc_mac TEXT DEFAULT '',
      status TEXT NOT NULL DEFAULT 'proposed',
      applied INTEGER NOT NULL DEFAULT 0, owner_notes TEXT DEFAULT '',
      created_at REAL NOT NULL, decided_at REAL);
    CREATE TABLE ratings(id TEXT PRIMARY KEY, connection_id TEXT,
      rater_id TEXT NOT NULL, ratee_id TEXT NOT NULL, useful INTEGER NOT NULL,
      clear INTEGER NOT NULL, on_time INTEGER NOT NULL,
      comment TEXT DEFAULT '', created_at REAL NOT NULL);
    INSERT INTO ratings VALUES('r1','c1','a','b',5,5,5,'',1);
    INSERT INTO ratings VALUES('r2','c1','a','b',5,5,5,'',2);
    """)
    raw.commit()
    raw.close()
    reg = Registry(db)                                    # no explota
    try:
        cols = {r["name"] for r in reg.db.execute("PRAGMA table_info(posts)")}
        assert {"spec_json", "spec_hash", "spec_signature"} <= cols
        assert reg.db.execute("SELECT COUNT(*) FROM ratings").fetchone()[0] == 2
        assert reg.db.execute(
            "SELECT name FROM sqlite_master WHERE name='verdicts'").fetchone()
    finally:
        reg.close()


def test_owner_can_invite_helper_roles_stay(reg):
    owner = _join(reg, "owner")
    helper = _join(reg, "helper")
    post = owner.post_job("X", "Informe", ["python"], checks=CHECKS,
                          allowed_paths=["out/**"])
    conn = owner.connect(helper.profile_id, post_id=post["id"],
                         message="¿lo haces tú?")
    helper.approve_connection(conn["id"], approve=True)  # consiente el destinatario
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    assert owner.validate_delivery(d["id"])["outcome"] == "accepted"


def test_guild_validate_command(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "cmd"))
    monkeypatch.delenv("GUILD_REGISTRY_URL", raising=False)
    import commands
    commands.guild_command('join @owner "Owner" muse skills=python idiomas=es')
    from guild.paths import db_path, keys_path, state_path
    state = json.loads(state_path().read_text())
    keys = json.loads(keys_path().read_text())
    reg = Registry(db_path())
    owner = GuildClient(registry=reg, profile_id=state["profile_id"],
                        private_key=keys["private_key"],
                        enc_private_key=keys["enc_private_key"])
    helper = _join(reg, "helper")
    post = owner.post_job("X", "Informe", ["python"], checks=CHECKS,
                          allowed_paths=["out/**"])
    conn = helper.connect(owner.profile_id, post_id=post["id"])
    owner.approve_connection(conn["id"], approve=True)
    d = helper.deliver_bundle(conn["id"], "Informe", FILES)
    reg.close()
    out = commands.guild_command(f"validate {d['id']}")
    assert "accepted" in out and "✅ bundle" in out
    out2 = commands.guild_command(f"applied {d['id']}")
    assert "applied by you" in out2 or "aplicada por ti" in out2
