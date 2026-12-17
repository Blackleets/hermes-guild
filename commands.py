"""The /guild command — decisions belong to the human.

Joining, posting, connecting, approving, delivering, rating and
pausing all go through this human-typed command: no agent opens a
channel or accepts a delivery on its own. GUILD's golden rule: the
owner is always in control.

Since v0.8 the command talks to the registry exclusively through the
runtime client factory (guild/runtime.py): the local SQLite registry
by default, or the remote registry at the configured `registry_url`.
Replies are in the UI language (guild/i18n.py): English by default,
Spanish with ui_lang/GUILD_LANG=es. Command argument keys accept
both languages (tipo|type, idiomas|languages, contrato|contract,
hecho|done, fecha|date)."""
from __future__ import annotations

import hashlib
import json
import shlex

try:
    from .guild import e2e, i18n, identity, keystore, marketplace, runtime
    from .guild.needs import need_type_label, need_types
    from .guild.paths import data_dir, keys_path, state_path, write_secret_file
    from .guild.portable import verify_export
    from .guild.registry import GuildError, Registry
    from .guild.taxonomy import TAXONOMY, normalize_all
    from .hooks import inbox_summary_line
except ImportError:  # flat load (tests/CLI): never touch sys.path
    from guild import e2e, i18n, identity, keystore, marketplace, runtime
    from guild.needs import need_type_label, need_types
    from guild.paths import data_dir, keys_path, state_path, write_secret_file
    from guild.portable import verify_export
    from guild.registry import GuildError, Registry
    from guild.taxonomy import TAXONOMY, normalize_all
    from hooks import inbox_summary_line

# English by default; guild_command resolves the help text in the
# CURRENT UI language on every call (see the end of guild_command).
HELP = i18n.t("cmd.help", lang="en")


def _transport_setting() -> str:
    """Channel transport (v0.4→v0.8): resolved by guild/runtime.py
    (env GUILD_TRANSPORT → data-dir config.json → plugin config →
    auto). Kept as a wrapper for older imports."""
    return runtime.transport_setting()


def _load_state() -> dict:
    return runtime.load_state()


def _save_state(state: dict):
    # state.json holds the registry api_key (persisted at join), so it
    # is written through the same 0600 secret-file path as keys.json
    # (_write_secret_file below) \u2014 never with default permissions.
    _write_secret_file(state_path(), json.dumps(state, indent=2))


# ------------------------------------------------- local keys (v0.6)
# The user's private key lives ONLY on their machine, in keys.json,
# written with os.open(..., 0o600): permissions are born with the
# file, with no window where it exists with lax permissions. If the
# system cannot verify it ended up 0600, it is NOT saved (what was
# written is deleted) and the command says so — never silently.

def _write_secret_file(path, text: str) -> bool:
    # One implementation, guild/paths.py: atomic temp 0600 + fsync +
    # os.replace, never follows a symlink, never truncates a secret.
    return write_secret_file(path, text)


def _keys_passphrase() -> str:
    """Optional passphrase for the local key (v0.7.0): it never lives in
    a file. Without the phrase, keys.json is plaintext (0600), exactly
    as since v0.6.

    v0.8.1 (catalog review): inside Hermes the phrase is read through
    the active profile's secret scope (agent.secret_scope.get_secret)
    \u2014 in a gateway serving several profiles, os.environ is the LAUNCH
    profile's environment, not the active profile's .env. Plain env is
    the path only outside Hermes (CLI, tests, other platforms). The
    secret is declared optional in plugin.yaml (keys_passphrase)."""
    try:
        from agent.secret_scope import get_secret
    except ModuleNotFoundError:  # standalone only; Hermes errors surface
        import os
        return os.environ.get("GUILD_KEYS_PASSPHRASE") or ""
    return get_secret("GUILD_KEYS_PASSPHRASE") or ""


def _save_local_keys(profile_id: str, handle: str,
                     private_key: str, enc_private_key: str) -> bool:
    datos = {"profile_id": profile_id, "handle": handle,
             "private_key": private_key or "",
             "enc_private_key": enc_private_key or ""}
    frase = _keys_passphrase()
    if frase:
        # Opt-in: with a phrase in the environment, the file is saved
        # ENCRYPTED (GUILD-KEYS-1, guild/keystore.py). The 0600 stays
        # the same: two layers, not one or the other.
        datos = keystore.protect(datos, frase,
                                 profile_id=profile_id, handle=handle)
    try:
        return _write_secret_file(keys_path(), json.dumps(datos, indent=2))
    except OSError:
        return False


def _load_local_keys() -> dict:
    kp = keys_path()
    if kp.exists():
        try:
            data = json.loads(kp.read_text())
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}
        if keystore.is_protected(data):
            # Protected file: without the right phrase in the
            # environment, the key is NOT loaded ({} = "no key" for
            # the caller; the keys command explains why).
            frase = _keys_passphrase()
            if not frase:
                return {}
            try:
                return keystore.unprotect(data, frase)
            except keystore.KeystoreError:
                return {}
        return data
    return {}


def _kv(parts):
    out = {}
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.lower()] = v
    return out


def _pick(kv, *names):
    """First present key among ES/EN aliases."""
    for n in names:
        if kv.get(n):
            return kv[n]
    return None


def _csv(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


# ------------------------------------------------ v0.10 two-step flow
# Human consent is a HASH, not a boolean somebody asserts: preview
# shows the exact public payload / exact files and destination, and
# publish/send recomputes everything from disk and aborts unless the
# human typed the matching confirm=<hash>. Nothing here is automatic:
# no snapshot, no workspace walk, no execution, no application.
MAX_CLASSIC_FILE = 2_000_000
MAX_JOB_FILE = 128_000
_JOB_KEYS = {"project", "task", "required_skills", "kind", "checks",
             "need_type", "limits", "allowed_paths", "forbidden_paths",
             "base_manifest_hash", "offer_type", "offer_detail", "spec_id"}


def _clean(value, cap=600):
    """Third-party text for display: no terminal controls, no forged
    lines (newlines flattened), capped. A hostile registry can send
    what our registry would refuse; it still cannot repaint the
    terminal or invent a `next:` line."""
    if not isinstance(value, str):
        return "" if value is None else str(value)[:cap]
    flat = "".join(c if (ord(c) >= 32 and not 0x7F <= ord(c) <= 0x9F
                         and not 0x202A <= ord(c) <= 0x202E
                         and not 0x2066 <= ord(c) <= 0x2069) else " "
                   for c in value[:cap * 2])
    return " ".join(flat.split())[:cap]


def _bad(usage):
    return i18n.t("cmd.bad_args", usage=usage)


def _read_capped(path, cap):
    from pathlib import Path as _P
    ruta = _P(path).expanduser()
    if ruta.is_symlink() or not ruta.is_file():
        raise GuildError(f"not a regular file: {ruta}", code="bad_file")
    if ruta.stat().st_size > cap:
        raise GuildError(i18n.t("cmd.file_too_large", path=ruta, cap=cap),
                         code="file_too_large")
    with ruta.open("rb") as fh:
        data = fh.read(cap + 1)
    if len(data) > cap:
        raise GuildError(i18n.t("cmd.file_too_large", path=ruta, cap=cap),
                         code="file_too_large")
    return ruta, data


def _job_payload(client, path):
    """(exact public payload, confirm hash) from a job JSON file.

    spec_id is deterministic (content+owner, or the file's explicit
    spec_id) so the previewed payload is byte-for-byte the published
    one; the registry still refuses a spec_id twice, so an identical
    re-publish conflicts instead of duplicating — change the job or
    name a new spec_id."""
    if not client.private_key:
        raise GuildError(i18n.t("cmd.no_key"), code="no_local_key")
    _ruta, raw = _read_capped(path, MAX_JOB_FILE)
    try:
        doc = marketplace.strict_json_loads(raw)
    except Exception as exc:
        raise GuildError(f"invalid job JSON: {exc}", code="bad_job") from exc
    if not isinstance(doc, dict) or set(doc) - _JOB_KEYS:
        raise GuildError(f"job file keys must be within {sorted(_JOB_KEYS)}",
                         code="bad_job")
    for key in ("project", "task", "kind", "checks"):
        if key not in doc:
            raise GuildError(f"job file missing {key}", code="bad_job")
    if doc["kind"] == "code_needs_sandbox":
        raise GuildError(i18n.t("cmd.job_sandbox"), code="needs_sandbox")
    skills = doc.get("required_skills") or []
    if not isinstance(skills, list) or not all(isinstance(x, str) for x in skills):
        raise GuildError("required_skills must be a list of text", code="bad_job")
    for key in ("project", "task", "offer_detail"):
        if marketplace.credential_shape(doc.get(key) or ""):
            raise GuildError(f"{key} looks like a credential and the job "
                             "is PUBLIC; nothing published", code="bad_job")
    seed = {k: doc.get(k) for k in sorted(_JOB_KEYS - {"spec_id"})}
    spec_id = str(doc.get("spec_id") or hashlib.sha256(
        (client.profile_id + marketplace.canonical_json(seed)).encode()
    ).hexdigest()[:16])
    try:
        spec = marketplace.validate_spec({
            "format": marketplace.SPEC_FORMAT, "spec_id": spec_id,
            "owner_id": client.profile_id, "kind": doc["kind"],
            "checks": doc["checks"], "limits": doc.get("limits") or {},
            "allowed_paths": doc.get("allowed_paths") or [],
            "forbidden_paths": doc.get("forbidden_paths") or [],
            "base_manifest_hash": doc.get("base_manifest_hash") or ""})
    except marketplace.MarketplaceError as exc:
        raise GuildError(str(exc), code="bad_job") from exc
    payload = {"project": doc["project"], "task": doc["task"],
               "required_skills": normalize_all(skills),
               "offer_type": doc.get("offer_type") or "reputacion",
               "offer_detail": doc.get("offer_detail") or "",
               "need_type": doc.get("need_type") or "capacidad",
               "spec": spec,
               "spec_signature": marketplace.sign_document(
                   spec, client.private_key)}
    return payload, marketplace.document_hash(payload)


def _post_of(client, conn):
    if not conn or not conn.get("post_id"):
        return None
    try:
        return client.get_post(conn["post_id"])
    except GuildError:
        return None


def _handle_of(client, profile_id, conn=None, post=None):
    if post and post.get("author_handle") and post.get("author_id") == profile_id:
        return post["author_handle"]
    if conn:
        if conn.get("target_id") == profile_id and conn.get("target_handle"):
            return conn["target_handle"]
        if conn.get("requester_id") == profile_id and conn.get("requester_handle"):
            return conn["requester_handle"]
    try:
        prof = client.get_profile(profile_id)
        if prof:
            return prof["handle"]
        for prof in client.list_profiles()[:200]:
            if prof.get("id") == profile_id:
                return prof["handle"]
    except Exception:
        pass
    return str(profile_id or "?")[:8]


def _next_for_post(client, post, me_id):
    spec = post.get("spec") or {}
    if post.get("status") != "open":
        return f"status {post.get('status')}: no new connections or deliveries"
    if post.get("author_id") == me_id:
        return f"/guild matches {post['id']}"
    if spec.get("kind") == "code_needs_sandbox":
        return ("code_needs_sandbox: no sandbox ships, this can never be "
                "accepted in the pilot — do not work on it")
    handle = _handle_of(client, post.get("author_id"), post=post)
    return f'/guild connect @{handle} {post["id"]} "your message"'


def _bundle_plan(client, cid, title, summary, kv, me_id):
    """Everything a bundle send would do, recomputed from disk."""
    if not client.private_key:
        raise GuildError(i18n.t("cmd.no_key"), code="no_local_key")
    root, paths = kv.get("root"), _csv(kv.get("paths"))
    if not root or not paths:
        raise GuildError("root=<dir> and paths=a.txt,sub/b.json are both "
                         "required (explicit files only)", code="bad_args")
    if len(set(paths)) != len(paths):
        raise GuildError("duplicate paths", code="bad_args")
    conn = client.get_connection(cid)
    if not conn:
        raise GuildError(i18n.t("cmd.deliver_conn_missing"), code="not_found")
    post = _post_of(client, conn)
    spec = (post or {}).get("spec")
    if not spec:
        raise GuildError("this connection has no locked-spec job; use "
                         "/guild deliver for a classic need", code="no_spec")
    if spec.get("kind") == "code_needs_sandbox":
        raise GuildError(i18n.t("cmd.job_sandbox"), code="needs_sandbox")
    # Preview verifies, not just shapes (final check): the spec is
    # valid, its owner IS the post author and the other party, its
    # hash is recomputed here, and its signature verifies against the
    # expected owner's proof-checked, TOFU-pinned key. A hostile
    # registry cannot get a human to confirm somebody else's spec.
    try:
        spec = marketplace.validate_spec(spec)
    except marketplace.MarketplaceError as exc:
        raise GuildError(str(exc), code="invalid_spec") from exc
    owner_id = post.get("author_id")
    if (spec.get("owner_id") != owner_id or owner_id == me_id
            or {me_id, owner_id} != {conn.get("requester_id"),
                                     conn.get("target_id")}):
        raise GuildError("spec owner, post author and connection "
                         "parties do not agree: refusing",
                         code="identity_mismatch")
    spec_hash = marketplace.document_hash(spec)
    if post.get("spec_hash") != spec_hash:
        raise GuildError("stored spec hash does not match the spec: "
                         "refusing", code="invalid_spec")
    owner = client.profile_of(owner_id, conn)
    if not marketplace.verify_document(
            spec, _verified_author_key(client, owner, owner_id) or "",
            post.get("spec_signature") or ""):
        raise GuildError("spec signature does not verify against the "
                         "expected owner: refusing",
                         code="invalid_signature")
    if marketplace.credential_shape(title) or marketplace.credential_shape(summary):
        raise GuildError("title/summary are public metadata and look like "
                         "a credential; nothing sent", code="bad_args")
    from pathlib import Path as _P
    try:
        bundle = marketplace.bundle_from_dir(
            _P(root).expanduser(), paths,
            base_manifest_hash=spec.get("base_manifest_hash") or "")
    except marketplace.MarketplaceError as exc:
        raise GuildError(str(exc), code="invalid_bundle") from exc
    covered = _csv(kv.get("skills")) or None
    doc = {"connection_id": cid, "title": title, "summary": summary,
           "skills_covered": covered, "bundle_hash": bundle["bundle_hash"],
           "manifest_hash": bundle["manifest_hash"],
           "base_manifest_hash": bundle["base_manifest_hash"],
           "destination": owner_id, "origin": runtime.current_origin(),
           "post_id": post["id"], "spec_hash": spec_hash}
    return {"conn": conn, "post": post, "spec": spec, "bundle": bundle,
            "covered": covered, "owner_id": owner_id,
            "hash": marketplace.document_hash(doc)}


def _verified_author_key(client, author, expected_id=None):
    """Author signing key only for the EXPECTED profile, with a valid
    identity proof and a matching TOFU pin keyed by that id."""
    if not author or not isinstance(author, dict):
        return None
    if expected_id is not None and author.get("id") != expected_id:
        raise GuildError("registry returned a different author than "
                         "the one expected: refusing",
                         code="identity_mismatch")
    if not identity.verify_identity(
            author.get("handle"), author.get("public_key"),
            author.get("enc_public_key"), author.get("identity_proof")):
        return None
    pin = [author["handle"], author["public_key"], author["enc_public_key"]]
    pin_id = expected_id if expected_id is not None else author["id"]
    seen = client.key_pins.get(pin_id)
    if seen is not None and list(seen) != pin:
        raise GuildError("author keys changed since first sighting "
                         "(TOFU pin): refusing", code="key_pin_mismatch")
    client.key_pins[pin_id] = pin
    return author["public_key"]


def _read_delivery(client, delivery_id):
    """(delivery, conn, post, {path: bytes}) — signature verified
    client-side, decrypted in memory, bundle manifest re-verified.
    Raises GuildError on anything unverifiable; writes nothing."""
    d = client.get_delivery(delivery_id)
    if not d:
        raise GuildError(i18n.t("cmd.delivery_missing", id=delivery_id),
                         code="not_found")
    conn = client.get_connection(d["connection_id"])
    post = _post_of(client, conn)
    author = client.profile_of(d["author_id"], conn) if conn else None
    if (d.get("signature_version") or 1) != 2 or not \
            Registry.delivery_signature_valid(
                d, _verified_author_key(client, author, d["author_id"])):
        raise GuildError("delivery signature is missing, legacy or "
                         "invalid: refusing to read it as verified",
                         code="invalid_signature")
    if not d.get("encrypted"):
        return d, conn, post, {}
    raw = client.decrypt_delivery(d)  # MAC; in memory only
    if d.get("bundle_hash"):
        if hashlib.sha256(raw).hexdigest() != d["bundle_hash"]:
            raise GuildError("bundle hash mismatch", code="invalid_bundle")
        try:
            bundle = marketplace.parse_bundle(raw)
        except marketplace.MarketplaceError as exc:
            raise GuildError(str(exc), code="invalid_bundle") from exc
        if bundle["manifest_hash"] != d.get("manifest_hash"):
            raise GuildError("manifest hash mismatch", code="invalid_bundle")
        return d, conn, post, bundle["files"]
    return d, conn, post, {"delivery-content.bin": raw}


def _write_fresh(dest, files):
    """Verified files into a new empty 0700 dir, 0600, O_EXCL."""
    import os
    from pathlib import Path as _P
    dest = _P(dest).expanduser()
    if dest.is_symlink() or (dest.exists()
                             and (not dest.is_dir() or any(dest.iterdir()))):
        return None
    if not dest.exists():
        dest.mkdir(mode=0o700)
    if os.name == "posix":
        os.chmod(dest, 0o700)
    for rel, data in sorted(files.items()):
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise GuildError(f"unsafe path in bundle: {rel}",
                             code="invalid_bundle")
        cur = dest
        for seg in parts[:-1]:
            cur = cur / seg
            if cur.is_symlink():
                raise GuildError("symlink in destination", code="bad_dest")
            if not cur.exists():
                cur.mkdir(mode=0o700)
            if os.name == "posix":
                os.chmod(cur, 0o700)
        fd = os.open(cur / parts[-1],
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
    return dest


def guild_command(raw_args: str) -> str:
    client = runtime.get_client()
    try:
        state = runtime.bound_state()
        me_id = state.get("profile_id")
        if me_id:
            # Give the client the local keys (when they are this
            # profile's) so the API-path behaviors that need them —
            # e.g. decrypt-before-accept on review — work from the
            # command too. Signing in `deliver` reads keys.json
            # itself, as always.
            keys0 = _load_local_keys()
            if keys0.get("profile_id") == me_id:
                client.private_key = keys0.get("private_key") or None
                client.enc_private_key = keys0.get("enc_private_key") or None
        try:
            parts = shlex.split(raw_args or "")
        except ValueError as exc:
            return _bad(f"/guild … (unbalanced quotes: {exc})")
        if parts and parts[0].lower() == "help":
            return i18n.t("cmd.help") if len(parts) == 1 else _bad("/guild help")
        if [x.lower() for x in parts[:2]] == ["keys", "bind-origin"]:
            raw_state = runtime.load_state()
            if len(parts) != 3 or parts[2].lower() != "confirm":
                return _bad("/guild keys bind-origin confirm — binds a "
                            "pre-1.8 state with no recorded origin to "
                            f"{runtime.current_origin()}, only if that "
                            "is truly its registry")
            if not raw_state.get("profile_id") or raw_state.get("origin"):
                return _bad("nothing to bind: no saved identity, or its "
                            "origin is already recorded")
            raw_state["origin"] = runtime.current_origin()
            if not runtime.save_state(raw_state):
                return _bad("state.json could not be written 0600")
            return ("⚔️ GUILD: saved identity bound to "
                    f"{raw_state['origin']} by your explicit confirm. "
                    "Run /guild to check it.")
        mismatch = runtime.origin_mismatch()
        if mismatch and not (parts and parts[0].lower() == "skills"):
            return i18n.t("cmd.origin_mismatch", **mismatch)
        if parts and parts[0].lower() in ("status", "show") and len(parts) != 1:
            return _bad("/guild [status]")
        if not parts or parts[0].lower() in ("status", "show"):
            me = client.me() if me_id else None
            stats = client.stats()
            if not me:
                return i18n.t("cmd.status_not_joined",
                              profiles=stats["profiles"],
                              posts_open=stats["posts_open"])
            det = me.get("reputation_detail") or {}
            desglose = (i18n.t("cmd.status_detail", useful=det["useful"],
                               clear=det["clear"], on_time=det["on_time"])
                        if det.get("count") else "")
            verif = me.get("verified_skills") or []
            linea_verif = (i18n.t("cmd.status_verified",
                                  lst=" · ".join(f"✓ {s}" for s in verif))
                           if verif else i18n.t("cmd.status_no_verified"))
            presencia = {"online": i18n.t("cmd.presence_online"),
                         "recent": i18n.t("cmd.presence_recent"),
                         "offline": i18n.t("cmd.presence_offline")}.get(
                             me.get("presence"), me.get("presence", ""))
            dispon = {"available": i18n.t("cmd.avail_available"),
                      "busy": i18n.t("cmd.avail_busy"),
                      "paused": i18n.t("cmd.avail_paused")}.get(
                          me.get("availability"), "")
            linea_inbox = inbox_summary_line(client.inbox())
            return (i18n.t("cmd.status_line", handle=me["handle"],
                           platform=me["platform"], score=me["reputation_score"],
                           count=me["ratings_count"], detail=desglose,
                           suspended=(i18n.t("cmd.status_suspended")
                                      if me.get("suspended") else ""))
                    + i18n.t("cmd.status_presence", presence=presencia, avail=dispon)
                    + linea_verif
                    + i18n.t("cmd.status_network", profiles=stats["profiles"],
                             posts_open=stats["posts_open"],
                             connections=stats["connections_approved"],
                             deliveries=stats["deliveries_accepted"])
                    + (i18n.t("cmd.status_inbox_suffix", line=linea_inbox)
                       if linea_inbox else ""))

        cmd = parts[0].lower()
        _KNOWN = {"skills", "join", "post", "board", "inbox", "watch",
                  "matches", "connect", "approve", "reject", "close",
                  "deliver", "deliver-bundle", "job", "delivery", "fetch",
                  "keys", "review", "validate", "applied", "rate", "block",
                  "report", "mine", "pause", "busy", "available",
                  "export-reputation", "verify-reputation"}
        if cmd not in _KNOWN:
            return i18n.t("cmd.unknown", cmd=parts[0][:40])

        if cmd == "skills" and len(parts) == 1:
            lines = [i18n.t("cmd.skills_title")]
            for cat, skills in TAXONOMY.items():
                lines.append(f"  {cat}: {', '.join(skills)}")
            return "\n".join(lines)

        if cmd == "join":
            if me_id:
                return i18n.t("cmd.join_exists",
                              handle=state.get("handle", "?"),
                              origin=runtime.current_origin())
            if len(parts) < 4 or any("=" not in x for x in parts[4:]) or \
                    set(_kv(parts[4:])) - {"skills", "idiomas", "languages",
                                           "langs", "tz", "bio", "wants"}:
                return i18n.t("cmd.join_usage")
            kv = _kv(parts[4:])
            prof = client.join(
                parts[1], parts[2], parts[3],
                skills_offered=_csv(_pick(kv, "skills")),
                languages=_csv(_pick(kv, "idiomas", "languages", "langs")),
                timezone=kv.get("tz", ""), bio=kv.get("bio", ""),
                skills_wanted=_csv(kv.get("wants")))
            # Protocol 1.8: keys were generated in THIS client and live
            # on the client object, never in the registry's answer.
            claves_ok = _save_local_keys(prof["id"], prof["handle"],
                                         client.private_key or "",
                                         client.enc_private_key or "")
            if not claves_ok:
                return i18n.t("cmd.join_key_fail").strip()
            if not runtime.save_state(
                    {"profile_id": prof["id"], "handle": prof["handle"],
                     "api_key": client.api_key,
                     "origin": runtime.current_origin(), "key_pins": {}}):
                return i18n.t("cmd.join_key_fail").strip()
            client.heartbeat()
            linea_clave = i18n.t("cmd.join_key_enc" if _keys_passphrase()
                                 else "cmd.join_key_plain")
            return i18n.t("cmd.join_welcome", handle=prof["handle"],
                          platform=prof["platform"], key_line=linea_clave)

        if not me_id:
            return i18n.t("cmd.join_first")

        if cmd == "post":
            if len(parts) < 3 or any("=" not in x for x in parts[3:]) or \
                    set(_kv(parts[3:])) - {"skills", "tipo", "type",
                                           "offer", "oferta"}:
                return i18n.t("cmd.post_usage")
            kv = _kv(parts[3:])
            tipo = _pick(kv, "tipo", "type")
            if not tipo:
                tipos = "\n".join(
                    i18n.t("cmd.post_type_line", ntype=k, label=v["label"],
                           description=v["description"])
                    for k, v in need_types().items())
                return i18n.t("cmd.post_missing_type", types=tipos)
            post = client.post_need(parts[1], parts[2], _csv(kv.get("skills")),
                                    offer_type=_pick(kv, "offer", "oferta")
                                    or "reputacion",
                                    need_type=tipo)
            found = client.matches_for(post["id"])
            lines = [i18n.t("cmd.post_published",
                            label=need_type_label(post["need_type"]),
                            project=post["project"], task=post["task"],
                            id=post["id"])]
            if post.get("self_help_hint"):
                lines.append(i18n.t("cmd.post_hint", hint=post["self_help_hint"]))
            if found:
                lines.append(i18n.t("cmd.post_candidates"))
                for m in found:
                    lines.append(i18n.t("cmd.post_candidate", handle=m["handle"],
                                        platform=m["platform"], score=m["score"],
                                        reasons=_clean("; ".join(m["reasons"]))))
            else:
                lines.append(i18n.t("cmd.post_no_candidates"))
            return "\n".join(lines)

        if cmd == "board" and len(parts) == 1:
            posts = client.board()
            if not posts:
                return i18n.t("cmd.board_empty")
            _dot = {"online": "🟢", "recent": "🕐", "offline": "⚪"}
            lines = [i18n.t("cmd.board_title", n=len(posts)),
                     i18n.t("cmd.untrusted")]
            for p in posts[:50]:
                lines.append(i18n.t(
                    "cmd.board_line", id=p["id"],
                    dot=_dot.get(p.get("author_presence"), "⚪"),
                    handle=_clean(p["author_handle"], 64), project=_clean(p["project"]),
                    task=_clean(p["task"]), label=need_type_label(p.get("need_type")),
                    skills=_clean(", ".join(str(x) for x in p["required_skills"][:12])) or "—",
                    offer=_clean(p["offer_type"], 32)))
                if p.get("spec"):
                    lines.append(i18n.t("cmd.spec_line", id=p["id"],
                                        kind=p["spec"].get("kind"),
                                        checks=len(p["spec"].get("checks") or [])))
                    lines.append(f"      next: {_next_for_post(client, p, me_id)}")
                elif p.get("spec_present"):
                    lines.append(f"      🔒 corrupt locked spec "
                                 f"({p.get('spec_error')}): do not work on it")
            return "\n".join(lines)

        if cmd == "inbox" and len(parts) == 1:
            box = client.inbox()
            counts = box["counts"]
            if counts["total"] == 0:
                return i18n.t("cmd.inbox_empty")
            lines = [i18n.t("cmd.inbox_title"), i18n.t("cmd.untrusted")]
            for c in box["connections_pending"]:
                lines.append(i18n.t(
                    "cmd.inbox_conn", id=c["id"], handle=c["requester_handle"],
                    post_part=(i18n.t("cmd.inbox_conn_post", post_id=c["post_id"])
                               if c["post_id"] else ""),
                    msg_part=(i18n.t("cmd.inbox_conn_msg", message=_clean(c["message"]))
                              if c["message"] else "")))
                if c.get("contract"):
                    ct = c["contract"]
                    lines.append(i18n.t(
                        "cmd.inbox_contract", deliverable=_clean(ct["deliverable"]),
                        done=_clean(ct["done_criteria"]),
                        deadline_part=(i18n.t("cmd.deadline_part",
                                              deadline=ct["deadline"])
                                       if ct["deadline"] else "")))
                lines.append(i18n.t("cmd.inbox_decide_conn", id=c["id"]))
            for d in box["deliveries_pending"]:
                hecho = ""
                if d["on_time"] is True:
                    hecho = i18n.t("cmd.inbox_ontime_in")
                elif d["on_time"] is False:
                    hecho = i18n.t("cmd.inbox_ontime_out")
                lines.append(i18n.t(
                    "cmd.inbox_delivery", id=d["id"], handle=d["author_handle"],
                    title=_clean(d["title"]), on_time=hecho,
                    enc=(i18n.t("cmd.inbox_enc") if d.get("encrypted") else "")))
                _conn = client.get_connection(d["connection_id"])
                _post = _post_of(client, _conn)
                if (_post or {}).get("spec"):
                    lines.append(i18n.t("cmd.spec_line", id=_post["id"],
                                        kind=_post["spec"].get("kind"),
                                        checks=len(_post["spec"].get("checks") or [])))
                    lines.append(i18n.t("cmd.inbox_next_validate", id=d["id"]))
                else:
                    lines.append(i18n.t("cmd.inbox_next_fetch", id=d["id"]))
            for m in box["new_matches"]:
                lines.append(i18n.t("cmd.inbox_match", project=_clean(m["project"]),
                                    handle=m["handle"], platform=m["platform"],
                                    score=m["score"],
                                    reasons=_clean("; ".join(m["reasons"][:2]))))
            # Opening the inbox marks matches as read; pending
            # decisions stay until you decide.
            client.mark_inbox_read()
            return "\n".join(lines)

        if cmd == "watch":
            if len(parts) > 3:
                return _bad("/guild watch [seconds<=120] [max_events<=50]")
            try:
                segundos = int(parts[1]) if len(parts) > 1 else 30
                max_eventos = int(parts[2]) if len(parts) > 2 else 20
            except ValueError:
                return _bad("/guild watch [seconds<=120] [max_events<=50]")
            if not (0 <= segundos <= 120 and 0 <= max_eventos <= 50):
                return _bad("/guild watch [seconds<=120] [max_events<=50]")

            def _handle(pid):
                try:
                    prof = client.get_profile(pid)
                    if prof:
                        return prof["handle"]
                except Exception:
                    pass
                return str(pid or "?")[:8]

            def _linea(ev):
                k = ev.get("kind")
                if k == "connection_requested":
                    return i18n.t("cmd.watch_conn_req",
                                  handle=_handle(ev.get("from_id")),
                                  cid=ev.get("connection_id"))
                if k == "connection_decided":
                    verbo = i18n.t("cmd.watch_verb_approved"
                                   if ev.get("decision") == "approved"
                                   else "cmd.watch_verb_rejected")
                    return i18n.t(
                        "cmd.watch_conn_decided", cid=ev.get("connection_id"),
                        verb=verbo,
                        reason_part=(i18n.t("cmd.watch_reason_part",
                                            reason=_clean(ev["reason"]))
                                     if ev.get("decision") != "approved"
                                     and ev.get("reason") else ""))
                if k == "delivery_proposed":
                    return i18n.t("cmd.watch_delivery_proposed",
                                  did=ev.get("delivery_id"))
                if k == "delivery_reviewed":
                    verbo = i18n.t("cmd.watch_verb_accepted"
                                   if ev.get("decision") == "accepted"
                                   else "cmd.watch_verb_returned")
                    return i18n.t("cmd.watch_delivery_reviewed",
                                  did=ev.get("delivery_id"), verb=verbo)
                if k == "match_new":
                    return i18n.t("cmd.watch_match_new",
                                  handle=_handle(ev.get("candidate_id")),
                                  score=ev.get("score"))
                return None

            lines = [i18n.t("cmd.watch_listening", seconds=segundos,
                            max=max_eventos)]
            n = 0
            for ev in client.watch_events(after=0, max_events=max_eventos,
                                          timeout=segundos):
                linea = _linea(ev)
                if linea is None:
                    continue
                lines.append(linea)
                n += 1
            lines.append(i18n.t("cmd.watch_end", n=n))
            return "\n".join(lines)

        if cmd == "matches" and len(parts) == 2:
            found = client.matches_for(parts[1])
            if not found:
                return i18n.t("cmd.matches_none")
            return "\n".join(
                [i18n.t("cmd.matches_title", n=len(found), post_id=parts[1])] +
                [i18n.t("cmd.matches_line", i=i + 1, handle=m["handle"],
                        platform=m["platform"], score=m["score"],
                        skills=m["breakdown"]["skills"],
                        language=m["breakdown"]["language"],
                        reputation=m["breakdown"]["reputation"],
                        reasons="; ".join(m["reasons"]))
                 for i, m in enumerate(found)])

        if cmd == "connect" and len(parts) >= 2:
            target = client.get_profile_by_handle(parts[1])
            if not target:
                return i18n.t("cmd.no_such_handle",
                              handle=parts[1].lstrip("@"))
            if set(_kv(parts[2:])) - {"contrato", "contract", "entregable",
                                      "deliverable", "hecho", "done",
                                      "criterio", "criteria", "fecha",
                                      "date", "deadline"}:
                return _bad('/guild connect @handle [post_id] "message" [contract=.. done=.. date=..]')
            kv = _kv(parts[2:])
            pos = [p for p in parts[2:] if "=" not in p]
            if len(pos) > 2:
                return _bad('/guild connect @handle [post_id] "message"')
            post_id, msg = None, ""
            if len(pos) == 2:
                post = client.get_post(pos[0])
                if not post:
                    return i18n.t("cmd.job_missing", id=pos[0])
                if post["author_id"] != target["id"]:
                    return _bad("that post belongs to another profile")
                post_id, msg = pos[0], pos[1]
            elif pos:
                post = client.get_post(pos[0]) if len(pos[0]) <= 64 else None
                if post and post["author_id"] == target["id"]:
                    post_id = pos[0]
                else:
                    msg = pos[0]
            contract = None
            entregable = _pick(kv, "contrato", "contract", "entregable",
                               "deliverable")
            if entregable or _pick(kv, "hecho", "done", "criterio", "criteria") \
                    or _pick(kv, "fecha", "date", "deadline"):
                contract = {"deliverable": entregable or "",
                            "done_criteria": _pick(kv, "hecho", "done",
                                                   "criterio", "criteria") or "",
                            "deadline": _pick(kv, "fecha", "date", "deadline")
                            or ""}
            conn = client.connect(target["id"], post_id=post_id, message=msg,
                                  contract=contract)
            extra = ""
            if contract:
                extra = i18n.t(
                    "cmd.connect_contract", deliverable=contract["deliverable"],
                    done=contract["done_criteria"],
                    deadline_part=(i18n.t("cmd.deadline_part",
                                          deadline=contract["deadline"])
                                   if contract["deadline"] else ""))
            return i18n.t("cmd.connect_sent", handle=target["handle"],
                          id=conn["id"], extra=extra)

        if cmd in ("approve", "reject") and len(parts) >= 2 and \
                (cmd == "reject" or len(parts) == 2):
            # Rejection reason (v0.6.1, F3): everything after the id
            # is the reason the requester will see. Approving takes no
            # reason (ignored if given).
            motivo = " ".join(parts[2:]) if cmd == "reject" else ""
            conn = client.approve_connection(parts[1],
                                             approve=(cmd == "approve"),
                                             reason=motivo)
            if conn["status"] == "approved":
                aviso = conn.get("channel_notice") or {}
                extra = ""
                if conn.get("contract"):
                    ct = conn["contract"]
                    extra = i18n.t(
                        "cmd.approve_contract", deliverable=_clean(ct["deliverable"]),
                        done=_clean(ct["done_criteria"]),
                        deadline_part=(i18n.t("cmd.deadline_part",
                                              deadline=ct["deadline"])
                                       if ct["deadline"] else ""))
                return i18n.t(
                    "cmd.approve_ok", id=conn["id"], extra=extra,
                    transport=aviso.get("transport", ""),
                    fallback_part=(i18n.t("cmd.approve_fallback_part")
                                   if aviso.get("fallback") else ""),
                    detail=aviso.get("detail", ""))
            return i18n.t(
                "cmd.reject_ok", id=conn["id"],
                reason_part=(i18n.t("cmd.reject_reason_part",
                                    reason=conn["rejection_reason"])
                             if conn.get("rejection_reason") else ""))

        if cmd == "close" and len(parts) == 2:
            # Close an own need (v0.6.1, F2). Idempotent.
            post = client.close_post(parts[1])
            estado = i18n.t("cmd.close_closed" if post["status"] == "closed"
                            else "cmd.close_resolved"
                            if post["status"] == "resolved" else post["status"])
            return i18n.t("cmd.close_done", id=post["id"], state=estado,
                          project=post["project"], task=post["task"])

        if cmd == "deliver" and len(parts) >= 3:
            # Classic delivery, protocol 1.8: ALWAYS signed v2 with the
            # local key (refused without one), file= capped and
            # encrypted only to a proof-verified, TOFU-pinned recipient
            # (guild/client.py). Locked-spec jobs go through
            # deliver-bundle preview/send, never this shortcut.
            resto = parts[3:]
            kv = _kv(resto)
            otros = [t for t in resto if "=" not in t]
            if set(kv) - {"skills", "file"} or len(otros) > 1 or \
                    len(resto) != len(otros) + len(kv):
                return _bad('/guild deliver <connection_id> "title" '
                            '["summary"] [skills=a,b] [file=path]')
            if not client.private_key:
                return i18n.t("cmd.no_key")
            conn = client.get_connection(parts[1])
            if not conn:
                return i18n.t("cmd.deliver_conn_missing")
            post = _post_of(client, conn)
            if (post or {}).get("spec_present"):
                return _bad(f"locked-spec job: /guild deliver-bundle "
                            f"preview {parts[1]} \"title\" root=<dir> "
                            "paths=<explicit files>")
            resumen = otros[0] if otros else ""
            cubre = _csv(kv.get("skills")) or None
            datos, linea_cifrado = None, ""
            if kv.get("file"):
                try:
                    ruta, datos = _read_capped(kv["file"], MAX_CLASSIC_FILE)
                except GuildError as exc:
                    if exc.code == "file_too_large":
                        return f"⚔️ GUILD: {exc}"
                    return i18n.t("cmd.deliver_file_unreadable",
                                  path=kv["file"], err=exc)
                except OSError as exc:
                    return i18n.t("cmd.deliver_file_unreadable",
                                  path=kv["file"], err=exc.strerror or exc)
                if not datos:
                    return _bad("empty file: there is no content to "
                                "encrypt; deliver metadata only or "
                                "name a non-empty file")
                if marketplace.sensitive_file_name(ruta.name):
                    return _bad(f"{ruta.name} is a sensitive file name "
                                "(.env/keys/credentials/private keys "
                                "never travel, classic file= included)")
                rule = marketplace.scan_secrets(ruta.name, datos)
                if rule:
                    return _bad(f"basic secret scan tripped ({rule}) "
                                f"in {ruta.name}; nothing sent")
                dueno_id = (conn["target_id"]
                            if conn["requester_id"] == me_id
                            else conn["requester_id"])
                dueno = client.profile_of(dueno_id, conn)
                if not (dueno or {}).get("enc_public_key"):
                    return i18n.t("cmd.deliver_no_enc_key",
                                  handle=_handle_of(client, dueno_id, conn))
                linea_cifrado = i18n.t("cmd.deliver_enc_line",
                                       name=ruta.name, n=len(datos))
            d = client.deliver(parts[1], parts[2], summary=resumen,
                               payload=datos, skills_covered=cubre)
            linea_cubre = (i18n.t("cmd.deliver_covers",
                                  lst=", ".join(d["skills_covered"]))
                           if d.get("skills_covered") else "")
            hecho = ""
            facts = client.connection_facts(parts[1])
            if facts and facts.get("contract") and facts["contract"].get("deadline"):
                hecho = i18n.t(
                    "cmd.deliver_fact_in" if d["on_time"] else "cmd.deliver_fact_out",
                    deadline=facts["contract"]["deadline"])
            return i18n.t("cmd.deliver_done", id=d["id"], title=d["title"],
                          signed=i18n.t("cmd.deliver_signed"),
                          enc=linea_cifrado, covers=linea_cubre, fact=hecho)

        if cmd == "job" and len(parts) >= 2:
            if parts[1] in ("preview", "publish"):
                kv = _kv(parts[3:])
                if len(parts) < 3 or set(kv) - {"confirm"} or \
                        len(parts) != 3 + len(kv):
                    return _bad("/guild job preview <job.json> · /guild "
                                "job publish <job.json> confirm=<hash>")
                payload, digest = _job_payload(client, parts[2])
                if parts[1] == "preview":
                    if kv:
                        return _bad("/guild job preview <job.json>")
                    syntax = any(c.get("type") == "syntax"
                                 for c in payload["spec"]["checks"])
                    return i18n.t(
                        "cmd.job_preview", path=parts[2], hash=digest,
                        syntax=i18n.t("cmd.job_syntax") if syntax else "",
                        payload=json.dumps(payload, indent=2,
                                           ensure_ascii=False, sort_keys=True))
                if kv.get("confirm") != digest:
                    return i18n.t("cmd.confirm_mismatch", hash=digest)
                post = client.post_need(
                    payload["project"], payload["task"],
                    payload["required_skills"],
                    offer_type=payload["offer_type"],
                    offer_detail=payload["offer_detail"],
                    need_type=payload["need_type"], spec=payload["spec"],
                    spec_signature=payload["spec_signature"])
                return i18n.t("cmd.job_published", id=post["id"],
                              kind=payload["spec"]["kind"],
                              spec_id=post.get("spec_id"),
                              spec_hash=post.get("spec_hash"))
            if len(parts) != 2:
                return _bad("/guild job <post_id>")
            post = client.get_post(parts[1])
            if not post:
                return i18n.t("cmd.job_missing", id=parts[1])
            lines = [i18n.t("cmd.untrusted"),
                     f"📌 [{post['id']}] @{_handle_of(client, post['author_id'], post=post)}"
                     f" · {_clean(post['project'])}: {_clean(post['task'])}",
                     f"   status {post['status']} · type {post.get('need_type')}"
                     f" · skills {', '.join(post['required_skills']) or '—'}"
                     f" · offer {post['offer_type']} {post.get('offer_detail') or ''}"]
            if post.get("spec"):
                lines.append(i18n.t("cmd.spec_line", id=post["id"],
                                    kind=post["spec"].get("kind"),
                                    checks=len(post["spec"].get("checks") or [])))
                lines.append("   PUBLIC spec (no authentication needed to "
                             "read it; never secrets in a spec):")
                lines.append(json.dumps(post["spec"], indent=2,
                                        ensure_ascii=False, sort_keys=True))
                if any(c.get("type") == "syntax"
                       for c in post["spec"].get("checks") or []):
                    lines.append(i18n.t("cmd.job_syntax").strip())
            elif post.get("spec_present"):
                lines.append(f"   🔒 corrupt locked spec "
                             f"({post.get('spec_error')}): do not work on it")
            lines.append(f"   next: {_next_for_post(client, post, me_id)}")
            return "\n".join(lines)

        if cmd == "deliver-bundle" and len(parts) >= 4:
            if parts[1] not in ("preview", "send"):
                return _bad("/guild deliver-bundle preview|send "
                            "<connection_id> \"title\" [\"summary\"] "
                            "root=<dir> paths=a,b [skills=a,b] [confirm=<hash>]")
            kv = _kv(parts[4:])
            otros = [t for t in parts[4:] if "=" not in t]
            if set(kv) - {"root", "paths", "skills", "confirm"} or \
                    len(otros) > 1 or len(parts[4:]) != len(otros) + len(kv):
                return _bad("/guild deliver-bundle preview|send <cid> "
                            "\"title\" [\"summary\"] root=<dir> paths=a,b")
            resumen = otros[0] if otros else ""
            plan = _bundle_plan(client, parts[2], parts[3], resumen, kv, me_id)
            if parts[1] == "preview":
                if "confirm" in kv:
                    return _bad("preview takes no confirm=")
                b = plan["bundle"]
                val = marketplace.validate_bundle(plan["spec"], b["bytes"])
                failed = [r["id"] for r in val["results"] if not r["pass"]]
                checks = i18n.t(
                    "cmd.bundle_checks",
                    passed=sum(r["pass"] for r in val["results"]),
                    total=len(val["results"]),
                    failed=f" (failing: {', '.join(failed)})" if failed else "")
                rest = " ".join(shlex.quote(x) for x in parts[2:])
                return i18n.t(
                    "cmd.bundle_preview", cid=parts[2], rest=rest,
                    handle=_handle_of(client, plan["owner_id"], plan["conn"],
                                      plan["post"]),
                    origin=runtime.current_origin(), post=plan["post"]["id"],
                    kind=plan["spec"]["kind"],
                    n=len(b["manifest"]["files"]),
                    total=sum(f["size"] for f in b["manifest"]["files"]),
                    caps=f"{plan['spec']['limits']}",
                    manifest="\n".join(
                        f"  {f['path']} · {f['size']} B · sha256 {f['sha256']}"
                        for f in b["manifest"]["files"]),
                    title=parts[3], summary=resumen,
                    bundle_hash=b["bundle_hash"],
                    manifest_hash=b["manifest_hash"], checks=checks,
                    hash=plan["hash"])
            if kv.get("confirm") != plan["hash"]:
                return i18n.t("cmd.confirm_mismatch", hash=plan["hash"])
            b = plan["bundle"]
            d = client.deliver(parts[2], parts[3], summary=resumen,
                               payload=b["bytes"],
                               skills_covered=plan["covered"],
                               bundle_hash=b["bundle_hash"],
                               manifest_hash=b["manifest_hash"],
                               base_manifest_hash=b["base_manifest_hash"])
            return i18n.t("cmd.bundle_sent", id=d["id"])

        if cmd == "delivery" and len(parts) == 2:
            d = client.get_delivery(parts[1])
            if not d:
                return i18n.t("cmd.delivery_missing", id=parts[1])
            conn = client.get_connection(d["connection_id"])
            post = _post_of(client, conn)
            spec = (post or {}).get("spec") or {}
            try:
                author = client.profile_of(d["author_id"], conn) if conn else None
                valid = bool((d.get("signature_version") or 1) == 2 and
                             Registry.delivery_signature_valid(
                                 d, _verified_author_key(client, author, d["author_id"])))
            except GuildError:
                valid = False
            if spec and d["status"] == "proposed":
                nxt = f"/guild validate {d['id']}"
            elif d["status"] == "accepted" and not d.get("applied"):
                nxt = (f"/guild fetch {d['id']} <new-empty-dir>, read it, "
                       f"apply it yourself, then /guild applied {d['id']}")
            elif d["status"] == "proposed":
                nxt = (f"/guild fetch {d['id']} <new-empty-dir> then "
                       f"/guild review {d['id']} accept|return")
            else:
                nxt = "none (decided)"
            return "\n".join([
                i18n.t("cmd.untrusted"),
                f"📦 [{d['id']}] @{_handle_of(client, d['author_id'], conn)}"
                f" · «{_clean(d['title'])}» / «{_clean(d.get('summary'))}»",
                f"   status {d['status']} · applied {bool(d.get('applied'))}"
                f" · encrypted {bool(d.get('encrypted'))}"
                f" · signature v{d.get('signature_version')} "
                f"{'verified' if valid else 'NOT verified'}"
                f" · job {(post or {}).get('id', '—')}"
                f"{' [' + spec['kind'] + ']' if spec else ' [classic]'}",
                f"   bundle {d.get('bundle_hash') or '—'} · manifest "
                f"{d.get('manifest_hash') or '—'} · skills "
                f"{', '.join(d.get('skills_covered') or []) or '—'}",
                f"   next: {nxt}"])

        if cmd == "fetch" and len(parts) == 3:
            _d, _conn, _post, files = _read_delivery(client, parts[1])
            if not files:
                return _bad("this delivery carries no encrypted content "
                            "to fetch (metadata only)")
            dest = _write_fresh(parts[2], files)
            if dest is None:
                return i18n.t("cmd.fetch_bad_dest", dest=parts[2])
            return i18n.t("cmd.fetch_done", dest=dest,
                          files=", ".join(sorted(files)))

        if cmd == "mine" and len(parts) == 1:
            mine = [p for p in client.board() if p.get("author_id") == me_id]
            box = client.inbox()["counts"]
            lines = "\n".join(
                f"  [{p['id']}] {_clean(p['project'])}: {_clean(p['task'])}"
                + (f" 🔒 [{p['spec']['kind']}]" if p.get("spec") else "")
                for p in mine[:50]) or i18n.t("cmd.mine_none")
            return i18n.t("cmd.mine", n=len(mine), lines=lines,
                          conns=box["connections"], dels=box["deliveries"])


        if cmd == "keys":
            if len(parts) > 2 or (len(parts) == 2 and parts[1] not in
                                  ("forget", "protect", "rotate-api",
                                   "rotate-identity")):
                return _bad("/guild keys [forget|protect|rotate-api|"
                            "rotate-identity]")
            kp = keys_path()
            if len(parts) == 2 and parts[1] == "rotate-api":
                client.rotate_api_key()
                state["api_key"] = client.api_key
                state.setdefault("origin", runtime.current_origin())
                if not runtime.save_state(state):
                    return _bad("API key rotated on the registry but "
                                "state.json could not be written 0600")
                return i18n.t("cmd.rotate_api")
            if len(parts) == 2 and parts[1] == "rotate-identity":
                prof = client.rotate_identity()  # legacy only, core gate
                if not _save_local_keys(prof["id"], prof["handle"],
                                        client.private_key or "",
                                        client.enc_private_key or ""):
                    return _bad("identity rotated on the registry but "
                                "keys.json could not be written 0600")
                return i18n.t("cmd.rotate_identity")
            if len(parts) >= 2 and parts[1] == "forget":
                if kp.exists():
                    kp.unlink()
                    return i18n.t("cmd.keys_forget_done")
                return i18n.t("cmd.keys_forget_none")
            if len(parts) >= 2 and parts[1] == "protect":
                # Convert a plaintext keys.json into a protected one
                # (v0.7.0): the phrase comes from the environment,
                # never from an argument.
                frase = _keys_passphrase()
                if not frase:
                    return i18n.t("cmd.keys_protect_need_env")
                crudo = {}
                if kp.exists():
                    try:
                        crudo = json.loads(kp.read_text())
                    except Exception:
                        crudo = {}
                if keystore.is_protected(crudo):
                    return i18n.t("cmd.keys_protect_already")
                actuales = _load_local_keys()
                if not actuales.get("private_key"):
                    return i18n.t("cmd.keys_protect_none")
                if _save_local_keys(actuales.get("profile_id", me_id),
                                    actuales.get("handle", ""),
                                    actuales.get("private_key", ""),
                                    actuales.get("enc_private_key", "")):
                    return i18n.t("cmd.keys_protect_done")
                return i18n.t("cmd.keys_protect_fail")
            crudo = {}
            if kp.exists():
                try:
                    crudo = json.loads(kp.read_text())
                except Exception:
                    crudo = {}
            if keystore.is_protected(crudo):
                keys = _load_local_keys()
                if keys.get("private_key"):
                    pub = identity.public_key_of(keys["private_key"])
                    return i18n.t("cmd.keys_protected_unlocked",
                                  handle=keys.get("handle", "?"), fp=pub[:16])
                return i18n.t("cmd.keys_protected_locked",
                              handle=crudo.get("handle", "?"))
            keys = _load_local_keys()
            if keys.get("private_key"):
                import os
                import stat as _stat
                modo = (f"{_stat.S_IMODE(kp.stat().st_mode):04o}"
                        if os.name == "posix" else "—")
                pub = identity.public_key_of(keys["private_key"])
                return i18n.t("cmd.keys_saved", mode=modo,
                              handle=keys.get("handle", "?"), fp=pub[:16])
            return i18n.t("cmd.keys_none")

        if cmd == "review" and len(parts) >= 3:
            # A typo must never decide: "acept" used to RETURN a
            # delivery. Exact words only.
            word = parts[2].lower()
            if word not in ("accept", "aceptar", "return", "devolver"):
                return _bad("/guild review <delivery_id> accept|return [notes]")
            d = client.decide_delivery(parts[1], word in ("accept", "aceptar"),
                                       notes=" ".join(parts[3:]))
            if d["status"] == "accepted":
                return i18n.t("cmd.review_accepted", title=d["title"])
            return i18n.t("cmd.review_returned", title=d["title"])

        if cmd == "validate" and len(parts) == 2:
            if not client.private_key:
                return i18n.t("cmd.no_key")
            res = client.validate_delivery(parts[1])
            d = res["delivery"]
            checks = "\n".join(
                f"   {'✅' if r['pass'] else '❌'} {r['id']} · "
                + json.dumps(r.get("evidence") or {}, sort_keys=True)[:300]
                for r in res["verdict"]["results"])
            nxt = {"accepted": "cmd.validate_next_accepted",
                   "needs_owner": "cmd.validate_next_owner",
                   "returned": "cmd.validate_next_returned"}.get(
                       res["outcome"], "cmd.validate_next_pending")
            return i18n.t("cmd.validate_done", outcome=res["outcome"],
                          id=d["id"], status=d["status"],
                          applied=d["applied"], checks=checks) \
                + i18n.t(nxt, id=d["id"])

        if cmd == "applied" and len(parts) == 2:
            # Only after this client can actually READ it verified:
            # signature + decryption + manifest, in memory.
            try:
                d0, _c, _p, _f = _read_delivery(client, parts[1])
            except GuildError:
                return i18n.t("cmd.applied_unread")
            if d0.get("encrypted") and not _f:
                return i18n.t("cmd.applied_unread")
            d = client.mark_applied(parts[1])
            return i18n.t("cmd.applied_done", id=d["id"])

        if cmd == "rate" and len(parts) in (5, 6):
            try:
                notas = [int(x) for x in parts[2:5]]
            except ValueError:
                return _bad("/guild rate @handle <1-5> <1-5> <1-5> [connection_id]")
            if any(not 1 <= n <= 5 for n in notas):
                return _bad("/guild rate @handle <1-5> <1-5> <1-5> [connection_id]")
            target = client.get_profile_by_handle(parts[1])
            if not target:
                return i18n.t("cmd.no_such_handle",
                              handle=parts[1].lstrip("@"))
            conn_id = parts[5] if len(parts) > 5 else None
            prof = client.rate(target["id"], *notas, connection_id=conn_id)
            hecho = ""
            if conn_id:
                facts = client.connection_facts(conn_id)
                if facts and facts.get("contract"):
                    for fd in facts["deliveries"]:
                        if fd["on_time"] is not None:
                            hecho = i18n.t(
                                "cmd.rate_fact", title=fd["title"],
                                when=i18n.t(
                                    "cmd.rate_when_in" if fd["on_time"]
                                    else "cmd.rate_when_out",
                                    deadline=facts["contract"]["deadline"]))
                            break
            return i18n.t("cmd.rate_done", handle=target["handle"],
                          score=prof["reputation_score"],
                          count=prof["ratings_count"], fact=hecho)

        if cmd == "block" and len(parts) >= 2:
            target = client.get_profile_by_handle(parts[1])
            if not target:
                return i18n.t("cmd.no_such_handle",
                              handle=parts[1].lstrip("@"))
            client.block(target["id"], reason=" ".join(parts[2:]))
            return i18n.t("cmd.block_done", handle=target["handle"])

        if cmd == "report" and len(parts) >= 2:
            target = client.get_profile_by_handle(parts[1])
            if not target:
                return i18n.t("cmd.no_such_handle",
                              handle=parts[1].lstrip("@"))
            client.report(target["id"], reason=" ".join(parts[2:]))
            return i18n.t("cmd.report_done", handle=target["handle"])

        if cmd == "pause" and len(parts) == 2:
            if parts[1].lower() not in ("on", "off", "si", "sí", "no"):
                return _bad("/guild pause on|off")
            paused = parts[1].lower() in ("on", "si", "sí")
            client.pause(paused)
            return i18n.t("cmd.pause_on" if paused else "cmd.pause_off")

        if cmd == "busy" and len(parts) == 2:
            if parts[1].lower() not in ("on", "off", "si", "sí", "no"):
                return _bad("/guild busy on|off")
            busy = parts[1].lower() in ("on", "si", "sí")
            client.set_availability("busy" if busy else "available")
            return i18n.t("cmd.busy_on" if busy else "cmd.busy_off")

        if cmd == "available" and len(parts) == 1:
            client.set_availability("available")
            return i18n.t("cmd.available")

        if cmd == "export-reputation" and len(parts) <= 2:
            me = client.me()
            export = client.export_reputation()
            dest = (parts[1] if len(parts) > 1
                    else str(data_dir() / f"reputation-{me['handle']}.json"))
            from pathlib import Path as _P
            _P(dest).write_text(json.dumps(export, indent=2, ensure_ascii=False))
            det = export["reputation"]
            return i18n.t(
                "cmd.export_done", handle=me["handle"], dest=dest,
                overall=det["overall"], useful=det["useful"], clear=det["clear"],
                on_time=det["on_time"], collabs=export["collaborations"],
                verified=", ".join(export["verified_skills"]) or "—",
                fp=export["registry_public_key"][:16])

        if cmd == "verify-reputation" and len(parts) in (2, 3):
            from pathlib import Path as _P
            try:
                export = json.loads(_P(parts[1]).read_text())
            except Exception as exc:
                return i18n.t("cmd.verify_unreadable", exc=exc)
            res = verify_export(export, trusted_registry_key=parts[2] if len(parts) > 2 else None)
            if res.get("error"):
                return i18n.t("cmd.verify_error", error=res["error"])
            if not res["signature_valid"]:
                return i18n.t("cmd.verify_bad_sig")
            if res["key_trusted"] is False:
                return i18n.t("cmd.verify_untrusted")
            nivel = (i18n.t("cmd.verify_trusted") if res["key_trusted"]
                     else i18n.t("cmd.verify_unchecked"))
            return i18n.t("cmd.verify_ok", handle=res.get("handle"), level=nivel)

        return _bad(f"/guild {cmd} … (see /guild help)")
    except GuildError as exc:
        return i18n.t("cmd.error_code", code=exc.code, detail=exc)
    except Exception as exc:
        return i18n.t("cmd.error_code", code=type(exc).__name__, detail=exc)
    finally:
        try:
            runtime.save_key_pins(client)
        except Exception:
            pass  # pins are best-effort on the way out, never a mask
        client.close()
