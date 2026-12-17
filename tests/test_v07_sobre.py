"""GUILD v0.7.0 «Sobre» — el contenido cifrado E2E llega a los comandos.

Hasta v0.6.1, `/guild deliver` entregaba metadatos firmados y el
payload cifrado GUILD-E2E-1 solo existía por la vía API
(`GuildClient.deliver(..., payload=...)`): el asterisco principal
declarado en ESTADO. Este paquete añade `file=<ruta>` al comando:
el fichero se lee en la máquina del autor, se cifra ahí con la
pública X25519 del dueño y al registro solo llega el sobre.

Los tests están escritos como ataques, en la línea del repo:

- roundtrip completo DESDE EL COMANDO: cifrar → el registro guarda
  solo ciphertext → el dueño descifra con su cliente y lee el
  contenido exacto del fichero;
- el texto en claro NO aparece en los bytes de la SQLite ni en
  ninguna respuesta del registro (entrega, lista, inbox);
- un byte tocado del sobre → el dueño rechaza por MAC y el
  registro NO deja aceptar (la huella F4 no coincide);
- el autor NO puede descifrar su propio sobre (es del dueño);
- destino sin `enc_public_key` (perfil anterior a v0.6) → error
  claro y NINGUNA entrega: jamás degradación silenciosa a claro;
- fichero inexistente → error claro y ninguna entrega;
- sin `file=`, la entrega es la de siempre: metadatos, sin cifrar.
"""
from __future__ import annotations

import json

import pytest

from guild.client import GuildClient
from guild.registry import GuildError, Registry
from guild_testkit import make_profile, signed_delivery  # noqa: E402

SECRETO = "SOBRE-DESDE-COMANDOS-41c2 :: el truss firmado va en el sobre"


def _setup(tmp_path, monkeypatch):
    """Lee se une DESDE EL COMANDO (su keys.json queda guardado);
    Marco existe en el registro y tiene una conexión aprobada con
    Lee. Las entregas del comando las firma Lee y el dueño del
    contenido es Marco."""
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "cmd"))
    import commands
    commands.guild_command(
        'join @lee "Lee Renteria" hermes skills=python idiomas=es')
    from guild.paths import db_path
    reg = Registry(db_path())
    marco = make_profile(reg, "marco", "Marco", platform="hermes",
                               skills_offered=["baseten"], languages=["es"])
    lee_id = reg.get_profile_by_handle("lee")["id"]
    conn = reg.request_connection(marco["id"], lee_id, message="colaboro")
    reg.decide_connection(conn["id"], True, actor_id=lee_id)
    reg.close()
    return commands, conn["id"], marco


def _fichero_secreto(tmp_path):
    ruta = tmp_path / "entrega.txt"
    ruta.write_text(SECRETO, encoding="utf-8")
    return ruta


def _cliente_dueno(marco):
    from guild.paths import db_path
    return GuildClient(registry=Registry(db_path()),
                       profile_id=marco["id"],
                       enc_private_key=marco["enc_private_key"])


def test_deliver_file_roundtrip_completo_desde_el_comando(tmp_path, monkeypatch):
    commands, cid, marco = _setup(tmp_path, monkeypatch)
    ruta = _fichero_secreto(tmp_path)
    out = commands.guild_command(
        f'deliver {cid} "Truss" "resumen" file={ruta}')
    assert "E2E-encrypted content" in out
    assert "Ed25519-signed" in out
    from guild.paths import db_path
    reg = Registry(db_path())
    entregas = reg.list_deliveries(cid)
    assert len(entregas) == 1
    d = entregas[0]
    assert d["encrypted"] is True
    assert d["payload_ref"].startswith("e2e:")
    ver = reg.verify_delivery(d["id"])
    assert ver["valid"] is True and ver["envelope_ok"] is True
    reg.close()
    # El dueño abre el sobre con SU cliente y lee el fichero exacto.
    dueno = _cliente_dueno(marco)
    assert dueno.decrypt_delivery(d).decode("utf-8") == SECRETO
    dueno.registry.close()


def test_el_autor_no_puede_descifrar_su_propio_sobre(tmp_path, monkeypatch):
    commands, cid, marco = _setup(tmp_path, monkeypatch)
    ruta = _fichero_secreto(tmp_path)
    commands.guild_command(f'deliver {cid} "Truss" "resumen" file={ruta}')
    from guild.paths import db_path, keys_path
    reg = Registry(db_path())
    d = reg.list_deliveries(cid)[0]
    lee_keys = json.loads(keys_path().read_text())
    autor = GuildClient(registry=reg,
                        enc_private_key=lee_keys["enc_private_key"])
    with pytest.raises(GuildError):
        autor.decrypt_delivery(d)
    reg.close()


def test_el_claro_no_aparece_en_la_db_ni_en_respuestas(tmp_path, monkeypatch):
    commands, cid, marco = _setup(tmp_path, monkeypatch)
    ruta = _fichero_secreto(tmp_path)
    commands.guild_command(f'deliver {cid} "Truss" "resumen" file={ruta}')
    from guild.paths import db_path
    # Ni en los bytes crudos de la SQLite…
    assert SECRETO.encode("utf-8") not in db_path().read_bytes()
    reg = Registry(db_path())
    d = reg.list_deliveries(cid)[0]
    # …ni en ninguna respuesta del registro.
    for respuesta in (reg.get_delivery(d["id"]),
                      reg.list_deliveries(cid),
                      reg.inbox(marco["id"])):
        assert SECRETO not in json.dumps(respuesta, ensure_ascii=False)
    # El inbox del dueño SÍ marca que lleva contenido cifrado.
    pendientes = reg.inbox(marco["id"])["deliveries_pending"]
    assert pendientes and pendientes[0]["encrypted"] is True
    reg.close()


def test_sobre_tocado_mac_rechaza_y_el_registro_no_acepta(tmp_path, monkeypatch):
    commands, cid, marco = _setup(tmp_path, monkeypatch)
    ruta = _fichero_secreto(tmp_path)
    commands.guild_command(f'deliver {cid} "Truss" "resumen" file={ruta}')
    from guild.paths import db_path
    reg = Registry(db_path())
    d = reg.list_deliveries(cid)[0]
    ct = d["enc_ciphertext"]
    tocado = ("0" if ct[0] != "0" else "1") + ct[1:]
    reg.db.execute("UPDATE deliveries SET enc_ciphertext=? WHERE id=?",
                   (tocado, d["id"]))
    reg.db.commit()
    # La huella firmada ya no coincide con el sobre almacenado (F4)…
    assert reg.verify_delivery(d["id"])["envelope_ok"] is False
    # …el registro NO deja aceptar la entrega manipulada…
    with pytest.raises(GuildError):
        reg.decide_delivery(d["id"], True, actor_id=marco["id"])
    assert reg.get_delivery(d["id"])["status"] == "proposed"
    reg.close()
    # …y el dueño, al intentar abrirla, la rechaza por MAC.
    dueno = _cliente_dueno(marco)
    with pytest.raises(GuildError):
        dueno.decrypt_delivery(d["id"])
    dueno.registry.close()


def test_destino_sin_clave_de_cifrado_error_claro_y_sin_entrega(
        tmp_path, monkeypatch):
    commands, cid, marco = _setup(tmp_path, monkeypatch)
    from guild.paths import db_path
    reg = Registry(db_path())
    # Perfil «anterior a v0.6»: sin pública de cifrado publicada.
    reg.db.execute("UPDATE profiles SET enc_public_key='' WHERE id=?",
                   (marco["id"],))
    reg.db.commit()
    reg.close()
    ruta = _fichero_secreto(tmp_path)
    out = commands.guild_command(
        f'deliver {cid} "Truss" "resumen" file={ruta}')
    # Error claro, en voz alta, y NADA entregado en claro a escondidas.
    assert "has no published X25519 encryption key" in out
    assert "was NOT created" in out
    reg = Registry(db_path())
    assert reg.list_deliveries(cid) == []
    reg.close()


def test_file_inexistente_error_claro_y_sin_entrega(tmp_path, monkeypatch):
    commands, cid, _marco = _setup(tmp_path, monkeypatch)
    out = commands.guild_command(
        f'deliver {cid} "Truss" "resumen" file={tmp_path}/no-existe.txt')
    assert "couldn't read the file" in out
    from guild.paths import db_path
    reg = Registry(db_path())
    assert reg.list_deliveries(cid) == []
    reg.close()


def test_sin_file_la_entrega_es_la_de_siempre(tmp_path, monkeypatch):
    commands, cid, _marco = _setup(tmp_path, monkeypatch)
    out = commands.guild_command(f'deliver {cid} "Truss" "resumen"')
    assert "Contenido cifrado" not in out
    from guild.paths import db_path
    reg = Registry(db_path())
    d = reg.list_deliveries(cid)[0]
    assert d["encrypted"] is False and d["payload_ref"] == ""
    assert reg.verify_delivery(d["id"])["valid"] is True
    reg.close()
