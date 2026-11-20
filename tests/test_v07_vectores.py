"""GUILD v0.7.0 «Sobre» — vectores oficiales completos (mejora 6).

Cierra el matiz de validación declarado desde v0.6.0: entonces se
validó X25519 contra la clave pública de Alice de RFC 7748 §6.1,
pero el secreto compartido de ese ejemplo y los vectores de HKDF
de RFC 5869 «no se reprodujeron con certeza» y NO se fingieron.

En este paquete se han contrastado contra el texto de los RFC
(valores tomados del propio RFC, no de memoria):

- **RFC 7748 §6.1 COMPLETO**: las claves públicas de Alice y de
  Bob desde sus privadas, y el secreto compartido K calculado
  desde AMBOS lados — byte a byte.
- **RFC 5869, Appendix A, casos 1–3 (SHA-256)**: PRK y OKM byte
  a byte. El PRK se comprueba con el paso Extract de la RFC
  (HMAC-SHA256 con la sal como clave) y el OKM con la función
  `hkdf_sha256` del proyecto, que es la que usa GUILD-E2E-1.
  (Los casos 4–7 del apéndice son SHA-1: la implementación es
  solo SHA-256 y no aplican.)

Resultado: la implementación casa con todos los vectores. Estos
tests quedan como regresión permanente: si alguien toca la
escalera de Montgomery o el HKDF, esto salta.
"""
from __future__ import annotations

import hashlib
import hmac as _hmac

from guild import identity
from guild.e2e import hkdf_sha256

# ------------------------------------------------------ RFC 7748 §6.1
ALICE_PRIV = "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a"
ALICE_PUB = "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
BOB_PRIV = "5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb"
BOB_PUB = "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"
SHARED_K = "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"


def test_rfc7748_61_publica_de_alice():
    assert identity.enc_public_of(ALICE_PRIV) == ALICE_PUB


def test_rfc7748_61_publica_de_bob():
    assert identity.enc_public_of(BOB_PRIV) == BOB_PUB


def test_rfc7748_61_secreto_compartido_desde_ambos_lados():
    """EL vector que faltaba: K = X25519(a, K_B) = X25519(b, K_A)."""
    assert identity.x25519_shared(ALICE_PRIV, BOB_PUB).hex() == SHARED_K
    assert identity.x25519_shared(BOB_PRIV, ALICE_PUB).hex() == SHARED_K


# ------------------------------------------------- RFC 5869, casos 1–3
def _prk_rfc(ikm: bytes, salt: bytes) -> str:
    """HKDF-Extract de la RFC: PRK = HMAC-Hash(salt, IKM); sin sal,
    HashLen bytes a cero."""
    if not salt:
        salt = b"\x00" * hashlib.sha256().digest_size
    return _hmac.new(salt, ikm, hashlib.sha256).hexdigest()


_CASOS_HKDF = [
    # (IKM, sal, info, L, PRK, OKM) — RFC 5869, Appendix A.1–A.3
    (bytes.fromhex("0b" * 22), bytes(range(0x00, 0x0D)),
     bytes(range(0xF0, 0xFA)), 42,
     "077709362c2e32df0ddc3f0dc47bba6390b6c73bb50f9c3122ec844ad7c2b3e5",
     "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
     "34007208d5b887185865"),
    (bytes(range(0x00, 0x50)), bytes(range(0x60, 0xB0)),
     bytes(range(0xB0, 0x100)), 82,
     "06a6b88c5853361a06104c9ceb35b45cef760014904671014a193f40c15fc244",
     "b11e398dc80327a1c8e7f78c596a49344f012eda2d4efad8a050cc4c19afa97c"
     "59045a99cac7827271cb41c65e590e09da3275600c2f09b8367793a9aca3db71"
     "cc30c58179ec3e87c14c01d5c1f3434f1d87"),
    (bytes.fromhex("0b" * 22), b"", b"", 42,
     "19ef24a32c717b167f33a91d6f648bdf96596776afdb6377ac434c1c293ccb04",
     "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d"
     "9d201395faa4b61a96c8"),
]


def test_rfc5869_caso_1_sha256():
    ikm, salt, info, largo, prk, okm = _CASOS_HKDF[0]
    assert _prk_rfc(ikm, salt) == prk
    assert hkdf_sha256(ikm, salt, info, largo).hex() == okm


def test_rfc5869_caso_2_sha256_entradas_largas():
    ikm, salt, info, largo, prk, okm = _CASOS_HKDF[1]
    assert _prk_rfc(ikm, salt) == prk
    assert hkdf_sha256(ikm, salt, info, largo).hex() == okm


def test_rfc5869_caso_3_sha256_sin_sal_ni_info():
    ikm, salt, info, largo, prk, okm = _CASOS_HKDF[2]
    assert _prk_rfc(ikm, salt) == prk
    # Sin sal: la implementación usa HashLen ceros (None), como la RFC.
    assert hkdf_sha256(ikm, None, info, largo).hex() == okm
