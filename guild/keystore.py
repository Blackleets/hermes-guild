"""Protección opcional de la clave local con frase de paso (v0.7.0).

`keys.json` guarda las claves privadas del usuario SOLO en su
máquina, con permisos 0600 — ese sigue siendo el comportamiento
por defecto y no cambia. Lo nuevo es una opción (opt-in): si el
usuario define la variable de entorno `GUILD_KEYS_PASSPHRASE`,
el fichero se guarda CIFRADO con esa frase, y solo se abre
mientras la frase esté en el entorno. Sin la variable, todo es
exactamente como antes (compatibilidad hacia atrás total: un
fichero en claro de v0.6 se sigue leyendo igual).

Construcción (solo stdlib, en la misma familia honesta que
GUILD-E2E-1 — no es una librería auditada y se presenta con su
nombre):

    **GUILD-KEYS-1 = scrypt + HMAC-CTR + Encrypt-then-MAC**

1. De la frase se derivan 64 bytes con **scrypt** (RFC 7914,
   `hashlib.scrypt`: sal aleatoria de 16 bytes, n=2^14, r=8,
   p=1): 32 para el flujo y 32 para el MAC.
2. El cifrado es **HMAC-CTR**, el mismo flujo de GUILD-E2E-1
   (`guild.e2e._keystream`), con nonce aleatorio de 16 bytes.
3. **Encrypt-then-MAC**: `MAC = HMAC-SHA256(clave_mac, dominio ‖
   sal ‖ nonce ‖ ciphertext)`, verificado en tiempo constante
   ANTES de descifrar. Una frase equivocada y un fichero
   manipulado son indistinguibles: ambos dan MAC inválido y no
   se devuelve ni un byte.

El sobre guarda en claro solo `profile_id` y `handle` (no son
secretos: el perfil es público) para que el comando `keys`
pueda decir de quién es la clave bloqueada sin abrirla.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets

_DOMAIN = b"guild-keys-1/mac"
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}
_SALT_LEN = 16
_NONCE_LEN = 16


class KeystoreError(Exception):
    """El sobre protegido no verifica o está incompleto."""


def _derive(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    km = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt,
                        dklen=64, **_SCRYPT)
    return km[:32], km[32:]


def is_protected(data) -> bool:
    return isinstance(data, dict) and data.get("protected") is True


def protect(payload: dict, passphrase: str,
            profile_id: str = "", handle: str = "") -> dict:
    """Cifra el dict de claves con la frase. Devuelve el sobre
    listo para guardar como JSON (0600 lo pone quien escribe)."""
    from .e2e import _keystream  # el flujo HMAC-CTR de GUILD-E2E-1
    salt = secrets.token_bytes(_SALT_LEN)
    nonce = secrets.token_bytes(_NONCE_LEN)
    enc_key, mac_key = _derive(passphrase, salt)
    claro = json.dumps(payload).encode("utf-8")
    stream = _keystream(enc_key, nonce, len(claro))
    ciphertext = bytes(a ^ b for a, b in zip(claro, stream))
    mac = hmac.new(mac_key, _DOMAIN + salt + nonce + ciphertext,
                   hashlib.sha256).hexdigest()
    return {"protected": True, "scheme": "GUILD-KEYS-1",
            "kdf": "scrypt", "salt": salt.hex(), "nonce": nonce.hex(),
            "ciphertext": ciphertext.hex(), "mac": mac,
            "profile_id": profile_id, "handle": handle}


def unprotect(envelope: dict, passphrase: str) -> dict:
    """Abre un sobre de `protect`. Lanza KeystoreError si el MAC
    no verifica (frase equivocada o fichero manipulado: no se
    distingue, a propósito) o si el sobre está incompleto."""
    from .e2e import _keystream
    try:
        salt = bytes.fromhex(envelope["salt"])
        nonce = bytes.fromhex(envelope["nonce"])
        ciphertext = bytes.fromhex(envelope["ciphertext"])
        mac_hex = str(envelope["mac"])
    except (KeyError, TypeError, ValueError) as exc:
        raise KeystoreError(f"sobre protegido incompleto o corrupto: {exc}") from exc
    enc_key, mac_key = _derive(passphrase, salt)
    expected = hmac.new(mac_key, _DOMAIN + salt + nonce + ciphertext,
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, mac_hex):
        raise KeystoreError("MAC inválido: la frase no abre este "
                            "fichero o el fichero fue manipulado")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    claro = bytes(a ^ b for a, b in zip(ciphertext, stream))
    try:
        datos = json.loads(claro.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise KeystoreError(f"contenido protegido ilegible: {exc}") from exc
    if not isinstance(datos, dict):
        raise KeystoreError("contenido protegido ilegible: no es un objeto")
    return datos
