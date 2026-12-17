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
    from .guild import e2e, i18n, identity, keystore, runtime
    from .guild.needs import need_type_label, need_types
    from .guild.paths import data_dir, keys_path, state_path
    from .guild.portable import verify_export
    from .guild.registry import GuildError, Registry
    from .guild.taxonomy import TAXONOMY
    from .hooks import inbox_summary_line
except ImportError:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    from guild import e2e, i18n, identity, keystore, runtime
    from guild.needs import need_type_label, need_types
    from guild.paths import data_dir, keys_path, state_path
    from guild.portable import verify_export
    from guild.registry import GuildError, Registry
    from guild.taxonomy import TAXONOMY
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
    import os
    import stat as _stat
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode())
    finally:
        os.close(fd)
    if os.name == "posix":
        os.chmod(path, 0o600)
        if _stat.S_IMODE(path.stat().st_mode) != 0o600:
            try:
                path.unlink()
            except OSError:
                pass
            return False
    return True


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
    except Exception:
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


def guild_command(raw_args: str) -> str:
    client = runtime.get_client()
    try:
        state = _load_state()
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
        except ValueError:
            parts = (raw_args or "").split()
        if not parts or parts[0] in ("status", "show"):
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

        if cmd == "skills":
            lines = [i18n.t("cmd.skills_title")]
            for cat, skills in TAXONOMY.items():
                lines.append(f"  {cat}: {', '.join(skills)}")
            return "\n".join(lines)

        if cmd == "join":
            if len(parts) < 4:
                return i18n.t("cmd.join_usage")
            kv = _kv(parts[4:])
            prof = client.join(
                parts[1], parts[2], parts[3],
                skills_offered=_csv(_pick(kv, "skills")),
                languages=_csv(_pick(kv, "idiomas", "languages", "langs")),
                timezone=kv.get("tz", ""), bio=kv.get("bio", ""))
            _save_state({"profile_id": prof["id"], "handle": prof["handle"],
                         "api_key": prof["api_key"]})
            client.heartbeat()
            claves_ok = _save_local_keys(prof["id"], prof["handle"],
                                         prof.get("private_key", ""),
                                         prof.get("enc_private_key", ""))
            if claves_ok and _keys_passphrase():
                linea_clave = i18n.t("cmd.join_key_enc")
            elif claves_ok:
                linea_clave = i18n.t("cmd.join_key_plain")
            else:
                linea_clave = i18n.t("cmd.join_key_fail")
            return i18n.t("cmd.join_welcome", handle=prof["handle"],
                          platform=prof["platform"], api_key=prof["api_key"],
                          key_line=linea_clave)

        if not me_id:
            return i18n.t("cmd.join_first")

        if cmd == "post":
            if len(parts) < 3:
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
                                        reasons="; ".join(m["reasons"])))
            else:
                lines.append(i18n.t("cmd.post_no_candidates"))
            return "\n".join(lines)

        if cmd == "board":
            posts = client.board()
            if not posts:
                return i18n.t("cmd.board_empty")
            _dot = {"online": "🟢", "recent": "🕐", "offline": "⚪"}
            return "\n".join(
                [i18n.t("cmd.board_title", n=len(posts))] +
                [i18n.t("cmd.board_line", id=p["id"],
                        dot=_dot.get(p.get("author_presence"), "⚪"),
                        handle=p["author_handle"], project=p["project"],
                        task=p["task"],
                        label=need_type_label(p.get("need_type")),
                        skills=", ".join(p["required_skills"]) or "—",
                        offer=p["offer_type"])
                 for p in posts])

        if cmd == "inbox":
            box = client.inbox()
            counts = box["counts"]
            if counts["total"] == 0:
                return i18n.t("cmd.inbox_empty")
            lines = [i18n.t("cmd.inbox_title")]
            for c in box["connections_pending"]:
                lines.append(i18n.t(
                    "cmd.inbox_conn", id=c["id"], handle=c["requester_handle"],
                    post_part=(i18n.t("cmd.inbox_conn_post", post_id=c["post_id"])
                               if c["post_id"] else ""),
                    msg_part=(i18n.t("cmd.inbox_conn_msg", message=c["message"])
                              if c["message"] else "")))
                if c.get("contract"):
                    ct = c["contract"]
                    lines.append(i18n.t(
                        "cmd.inbox_contract", deliverable=ct["deliverable"],
                        done=ct["done_criteria"],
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
                    title=d["title"], on_time=hecho,
                    enc=(i18n.t("cmd.inbox_enc") if d.get("encrypted") else "")))
                lines.append(i18n.t("cmd.inbox_decide_delivery", id=d["id"]))
            for m in box["new_matches"]:
                lines.append(i18n.t("cmd.inbox_match", project=m["project"],
                                    handle=m["handle"], platform=m["platform"],
                                    score=m["score"],
                                    reasons="; ".join(m["reasons"][:2])))
            # Opening the inbox marks matches as read; pending
            # decisions stay until you decide.
            client.mark_inbox_read()
            return "\n".join(lines)

        if cmd == "watch":
            def _num(idx, defecto):
                if len(parts) > idx:
                    try:
                        return int(float(parts[idx]))
                    except ValueError:
                        return defecto
                return defecto

            segundos = max(0, _num(1, 30))
            max_eventos = max(0, _num(2, 20))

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
                                            reason=ev["reason"])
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
            kv = _kv(parts[2:])
            pos = [p for p in parts[2:] if "=" not in p]
            post_id = pos[0] if pos and client.get_post(pos[0]) else None
            msg = pos[-1] if pos and pos[-1] != post_id else ""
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

        if cmd in ("approve", "reject") and len(parts) >= 2:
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
                        "cmd.approve_contract", deliverable=ct["deliverable"],
                        done=ct["done_criteria"],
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
            titulo = parts[2]
            # Coverage declaration (v0.6.1, F1): a skills=a,b token
            # among the arguments declares which of the post's skills
            # the delivery covers; the first token that isn't one is
            # the summary, as always.
            resto = parts[3:]
            tok_skills = [t for t in resto if t.startswith("skills=")]
            tok_file = [t for t in resto if t.startswith("file=")]
            otros = [t for t in resto
                     if not t.startswith("skills=") and not t.startswith("file=")]
            resumen = otros[0] if otros else ""
            cubre = _csv(tok_skills[0].split("=", 1)[1]) if tok_skills else None
            # E2E-encrypted content from the command (v0.7.0): a
            # file=<path> token attaches a local file's content. It is
            # read HERE and encrypted on this machine with the owner's
            # X25519 public key (the same GUILD-E2E-1 construction as
            # the API path); only the envelope reaches the registry —
            # plaintext never leaves the client. Without file=, the
            # delivery is the usual metadata-only one.
            enc = None
            payload_ref = ""
            linea_cifrado = ""
            if tok_file:
                from pathlib import Path as _P
                ruta = _P(tok_file[0].split("=", 1)[1]).expanduser()
                try:
                    datos = ruta.read_bytes()
                except OSError as exc:
                    return i18n.t("cmd.deliver_file_unreadable", path=ruta,
                                  err=exc.strerror or exc)
                conn = client.get_connection(parts[1])
                if not conn:
                    return i18n.t("cmd.deliver_conn_missing")
                dueno_id = (conn["target_id"]
                            if conn["requester_id"] == me_id
                            else conn["requester_id"])
                dueno = client.profile_of(dueno_id, conn)
                enc_pub = (dueno or {}).get("enc_public_key") or ""
                if not enc_pub:
                    return i18n.t(
                        "cmd.deliver_no_enc_key",
                        handle=(conn["target_handle"]
                                if dueno_id == conn["target_id"]
                                else conn["requester_handle"]))
                aad = f"{parts[1]}|{me_id}".encode()
                try:
                    enc = e2e.encrypt_for(enc_pub, datos, aad=aad)
                except e2e.E2EError as exc:
                    return i18n.t("cmd.deliver_encrypt_fail", exc=exc)
                payload_ref = "e2e:" + hashlib.sha256(
                    bytes.fromhex(enc["ciphertext"])).hexdigest()
                linea_cifrado = i18n.t("cmd.deliver_enc_line", name=ruta.name,
                                       n=len(datos))
            # Real signing from the command (v0.6): if this profile's
            # local private key exists, the delivery is born signed
            # and the registry verifies it like the API path's. With
            # no key, it is delivered anyway but SAYING it is unsigned.
            # With an encrypted envelope, the signature covers the
            # envelope's fingerprint (payload_ref e2e:<sha256>), same
            # as the API path.
            keys = _load_local_keys()
            firma = {"content_hash": None, "signature": None}
            if keys.get("private_key") and keys.get("profile_id") == me_id:
                ch = Registry.content_hash_of(parts[1], me_id, titulo, resumen,
                                              payload_ref, cubre)
                firma = {"content_hash": ch,
                         "signature": identity.sign(keys["private_key"], ch)}
            d = client.create_delivery_raw(
                parts[1], titulo, summary=resumen, payload_ref=payload_ref,
                skills_covered=cubre, enc=enc, **firma)
            linea_cubre = (i18n.t("cmd.deliver_covers",
                                  lst=", ".join(d["skills_covered"]))
                           if d.get("skills_covered") else "")
            linea_firma = (i18n.t("cmd.deliver_signed") if firma["signature"]
                           else i18n.t("cmd.deliver_unsigned"))
            hecho = ""
            facts = client.connection_facts(parts[1])
            if facts and facts.get("contract") and facts["contract"].get("deadline"):
                hecho = i18n.t(
                    "cmd.deliver_fact_in" if d["on_time"] else "cmd.deliver_fact_out",
                    deadline=facts["contract"]["deadline"])
            return i18n.t("cmd.deliver_done", id=d["id"], title=d["title"],
                          signed=linea_firma, enc=linea_cifrado,
                          covers=linea_cubre, fact=hecho)

        if cmd == "keys":
            kp = keys_path()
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
            accept = parts[2].lower() in ("accept", "aceptar", "ok")
            d = client.decide_delivery(parts[1], accept,
                                       notes=" ".join(parts[3:]))
            if d["status"] == "accepted":
                return i18n.t("cmd.review_accepted", title=d["title"])
            return i18n.t("cmd.review_returned", title=d["title"])

        if cmd == "validate" and len(parts) >= 2:
            # Locked-spec validation (v0.9): runs in THIS client,
            # declaratively, executing nothing. Objective all-pass
            # accepts (never applies); subjective/code stay pending.
            res = client.validate_delivery(parts[1])
            d = res["delivery"]
            checks = "\n".join(
                f"   {'✅' if r['pass'] else '❌'} {r['id']}"
                for r in res["verdict"]["results"])
            return i18n.t("cmd.validate_done", outcome=res["outcome"],
                          id=d["id"], status=d["status"],
                          applied=d["applied"], checks=checks)

        if cmd == "applied" and len(parts) >= 2:
            d = client.mark_applied(parts[1])
            return i18n.t("cmd.applied_done", id=d["id"])

        if cmd == "rate" and len(parts) >= 5:
            target = client.get_profile_by_handle(parts[1])
            if not target:
                return i18n.t("cmd.no_such_handle",
                              handle=parts[1].lstrip("@"))
            conn_id = parts[5] if len(parts) > 5 else None
            prof = client.rate(target["id"], int(parts[2]), int(parts[3]),
                               int(parts[4]), connection_id=conn_id)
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

        if cmd == "pause" and len(parts) == 2:
            paused = parts[1].lower() in ("on", "si", "sí", "true", "yes")
            client.pause(paused)
            return i18n.t("cmd.pause_on" if paused else "cmd.pause_off")

        if cmd == "busy" and len(parts) == 2:
            busy = parts[1].lower() in ("on", "si", "sí", "true", "yes")
            client.set_availability("busy" if busy else "available")
            return i18n.t("cmd.busy_on" if busy else "cmd.busy_off")

        if cmd == "available" and len(parts) == 1:
            client.set_availability("available")
            return i18n.t("cmd.available")

        if cmd == "export-reputation":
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

        if cmd == "verify-reputation" and len(parts) >= 2:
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

        return i18n.t("cmd.help")
    except GuildError as exc:
        return f"⚔️ GUILD: {exc}"
    except Exception as exc:
        return f"⚔️ GUILD command failed: {type(exc).__name__}: {exc}"
    finally:
        client.close()
