"""Client-side test helpers for protocol 1.8.

The registry no longer generates keys or accepts unsigned deliveries,
so tests that talk to it directly must do what a real client does:
generate the identity locally, send public keys + proof, and sign
deliveries with the local private key. Private keys kept here are
test fixtures only.
"""
from guild import identity
from guild.registry import Registry

_KEYS = {}


def make_profile(reg, handle, *args, **kwargs):
    ident = identity.new_client_identity(handle)
    prof = reg.create_profile(handle, *args, **kwargs,
                              **ident["registration"])
    prof["private_key"] = ident["private_key"]
    prof["enc_private_key"] = ident["enc_private_key"]
    _KEYS[prof["id"]] = ident
    return prof


def signed_delivery(reg, connection_id, author_id, title, summary="",
                    payload_ref="", **kwargs):
    ident = _KEYS[author_id]
    content_hash = Registry.content_hash_of(
        connection_id, author_id, title, summary, payload_ref,
        kwargs.get("skills_covered"), kwargs.get("bundle_hash", ""),
        kwargs.get("manifest_hash", ""),
        kwargs.get("base_manifest_hash", ""), enc=kwargs.get("enc"))
    return reg.create_delivery(
        connection_id, author_id, title, summary, payload_ref,
        content_hash=content_hash,
        signature=identity.sign(ident["private_key"], content_hash),
        **kwargs)
