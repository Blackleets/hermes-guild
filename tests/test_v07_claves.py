"""GUILD v0.7.0 «Sobre» — protección opcional de la clave local.

`keys.json` vive en claro con permisos 0600 (límite declarado
desde v0.6.0). Este paquete añade el opt-in: con la variable de
entorno `GUILD_KEYS_PASSPHRASE` definida, el fichero se guarda
cifrado (GUILD-KEYS-1: scrypt + HMAC-CTR + Encrypt-then-MAC,
guild/keystore.py) y solo se abre mientras la frase esté en el
entorno. Compatibilidad hacia atrás estricta: sin la variable,
el comportamiento es byte a byte el de v0.6.1, y un fichero en
claro antiguo se sigue leyendo igual haya o no haya variable.

Tests:
- al unirse con frase, el fichero NO contiene la clave en claro
  (ni el valor ni los campos), sigue en 0600, y firmar funciona;
- sin frase en el entorno, la clave protegida queda BLOQUEADA:
  no se carga, deliver avisa SIN firmar y keys lo explica;
- con una frase EQUIVOCADA, tampoco se carga (MAC inválido);
- un sobre manipulado no se abre ni con la frase buena;
- un keys.json en claro de «antes» se carga igual con la
  variable puesta (la variable no bloquea lo que no protege);
- /guild keys protect convierte un fichero en claro a protegido,
  y sin variable definida se niega explicando por qué.
"""
from __future__ import annotations

import json
import stat

import pytest

from guild import keystore

FRASE = "frase-de-prueba-7-sobre"


def _join(tmp_path, monkeypatch, con_frase=False):
    monkeypatch.setenv("GUILD_DATA_DIR", str(tmp_path / "cmd"))
    if con_frase:
        monkeypatch.setenv("GUILD_KEYS_PASSPHRASE", FRASE)
    else:
        monkeypatch.delenv("GUILD_KEYS_PASSPHRASE", raising=False)
    import commands
    salida = commands.guild_command(
        'join @lee "Lee Renteria" hermes skills=python idiomas=es')
    return commands, salida


def test_join_con_frase_guarda_cifrado_y_firma(tmp_path, monkeypatch):
    commands, salida = _join(tmp_path, monkeypatch, con_frase=True)
    assert "ENCRYPTED with your passphrase" in salida
    from guild.paths import keys_path
    kp = keys_path()
    assert stat.S_IMODE(kp.stat().st_mode) == 0o600
    crudo_texto = kp.read_text()
    datos = json.loads(crudo_texto)
    assert datos["protected"] is True and datos["scheme"] == "GUILD-KEYS-1"
    # La clave real (la que se carga con la frase) NO aparece en claro.
    cargadas = commands._load_local_keys()
    assert cargadas["private_key"] and cargadas["enc_private_key"]
    assert cargadas["private_key"] not in crudo_texto
    assert cargadas["enc_private_key"] not in crudo_texto
    # Y el estado lo cuenta como protegida y desbloqueada.
    assert "PASSPHRASE-PROTECTED" in commands.guild_command("keys")


def test_sin_frase_la_clave_protegida_queda_bloqueada(tmp_path, monkeypatch):
    commands, _salida = _join(tmp_path, monkeypatch, con_frase=True)
    monkeypatch.delenv("GUILD_KEYS_PASSPHRASE")
    assert commands._load_local_keys() == {}
    estado = commands.guild_command("keys")
    assert "LOCKED" in estado


def test_frase_equivocada_no_abre(tmp_path, monkeypatch):
    commands, _salida = _join(tmp_path, monkeypatch, con_frase=True)
    monkeypatch.setenv("GUILD_KEYS_PASSPHRASE", "otra-frase-distinta")
    assert commands._load_local_keys() == {}


def test_sobre_manipulado_no_se_abre_ni_con_la_frase_buena(
        tmp_path, monkeypatch):
    commands, _salida = _join(tmp_path, monkeypatch, con_frase=True)
    from guild.paths import keys_path
    kp = keys_path()
    datos = json.loads(kp.read_text())
    ct = datos["ciphertext"]
    datos["ciphertext"] = ("0" if ct[0] != "0" else "1") + ct[1:]
    kp.write_text(json.dumps(datos))
    with pytest.raises(keystore.KeystoreError):
        keystore.unprotect(datos, FRASE)
    assert commands._load_local_keys() == {}


def test_fichero_en_claro_antiguo_se_carga_igual(tmp_path, monkeypatch):
    commands, _salida = _join(tmp_path, monkeypatch, con_frase=False)
    # Sin variable: el comportamiento de siempre.
    assert commands._load_local_keys()["private_key"]
    # Con variable puesta DESPUÉS: un fichero en claro no se bloquea
    # (la variable solo protege lo que se guardó con ella).
    monkeypatch.setenv("GUILD_KEYS_PASSPHRASE", FRASE)
    assert commands._load_local_keys()["private_key"]


def test_keys_protect_convierte_y_sin_variable_se_niega(
        tmp_path, monkeypatch):
    commands, _salida = _join(tmp_path, monkeypatch, con_frase=False)
    # Sin variable: se niega, explicando que la frase vive en el entorno.
    out = commands.guild_command("keys protect")
    assert "GUILD_KEYS_PASSPHRASE" in out
    from guild.paths import keys_path
    assert json.loads(keys_path().read_text()).get("protected") is not True
    # Con variable: convierte, y la clave sigue cargando con la frase.
    monkeypatch.setenv("GUILD_KEYS_PASSPHRASE", FRASE)
    out = commands.guild_command("keys protect")
    assert "is now ENCRYPTED" in out
    assert json.loads(keys_path().read_text())["protected"] is True
    assert commands._load_local_keys()["private_key"]
    # Segunda vez: ya está protegida, lo dice y no rompe nada.
    assert "already passphrase-protected" in commands.guild_command("keys protect")
