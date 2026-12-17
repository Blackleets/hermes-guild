"""Servidor del registro GUILD — REST real con la stdlib (http.server).

Implementa los endpoints del protocolo (PROTOCOL.md 1.8) sobre el
Registry SQLite: sin frameworks externos. Pensado para ejecutarse como
el registro central de una comunidad (o en local para desarrollo):

    python3 -m guild.server --db ~/.guild/registry.db --port 8787
    GUILD_DB=... GUILD_PORT=8787 python3 -m guild.server

Autenticación: `Authorization: Bearer <api_key>` en todo excepto el
alta de perfil, el tablón, los matches, el perfil público y las stats
(lecturas públicas de la red). Las decisiones (aprobar conexión,
aceptar entrega) exigen ser parte de la conexión — y el autor de una
entrega nunca puede aceptarla él mismo.

Códigos de error del protocolo: 201 creado · 401 sin API key válida ·
403 sin canal / parte no autorizada / bloqueado / suspendido · 404 no
existe · 409 conflicto (handle duplicado, decisión ya tomada) · 422
datos inválidos (tarea vacía, valoración fuera de rango, límites).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import marketplace, matching
from .profile_page import render_not_found, render_profile_page
from .registry import GuildError, Registry


MAX_BODY_BYTES = 10_000_000


class _HttpError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _status_for(exc: GuildError) -> int:
    """The error's OWN stable status (v0.10). Never the message: it can
    quote user text, and a handle called "ya existe" must not choose
    its own HTTP status. Uncoded errors are 400."""
    return exc.status or 400


class GuildHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, registry: Registry):
        super().__init__(address, _Handler)
        self.registry = registry
        self.join_times = {}   # ip -> [timestamps], registration quota
        self.join_lock = threading.Lock()


def make_server(db_path, host="127.0.0.1", port=8787, limits=None) -> GuildHTTPServer:
    server = GuildHTTPServer((host, port), Registry(db_path, limits=limits))
    server.db_path = str(db_path)  # el stream SSE abre su propia conexión
    return server


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 15   # una petición a medio enviar no retiene el hilo

    def handle(self):
        try:
            super().handle()
        except (TimeoutError, ConnectionError):
            pass   # cliente lento o ido: fin limpio, sin traceback

    # -- utilidades -----------------------------------------------------
    @property
    def reg(self) -> Registry:
        return self.server.registry  # type: ignore[attr-defined]

    def log_message(self, *args):  # servidor silencioso (logs fuera)
        pass

    def _send(self, code: int, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code: int, text: str):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _profile_page(self, handle: str):
        """GET /b/<handle> — página web pública del perfil (v0.5).

        Solo datos públicos (el mismo dict que GET /v1/profiles/:handle);
        404 con página propia si el handle no existe."""
        prof = self.reg.get_profile_by_handle(handle)
        if not prof:
            return self._send_html(404, render_not_found(handle))
        return self._send_html(
            200, render_profile_page(
                prof, self.reg.registry_keypair()["public_key"]))

    def _stream_events(self, me_id: str, query: dict):
        """GET /v1/events — stream SSE de eventos en vivo (v0.5).

        Emite los eventos relevantes para el perfil autenticado en
        cuanto ocurren (fuente: la tabla events, con cursor = rowid)
        más los match_new que aparecen durante la escucha (los matches
        se calculan, no se almacenan: se siembran los pares actuales
        y solo se emite la diferencia). Cuerpo delimitado por cierre
        de conexión (sin Content-Length a propósito): el cliente
        reconecta con ?after=<cursor> al llegar a `duration`.
        """
        reg = self.reg
        if not re.fullmatch(r"[0-9]{1,12}", query.get("after", ["0"])[0] or "0"):
            raise _HttpError(422, "after must be an integer cursor")
        after = int(query.get("after", ["0"])[0] or 0)
        try:
            duration = float(query.get("duration", ["120"])[0] or 120)
        except ValueError:
            raise _HttpError(422, "duration must be a number")
        if not math.isfinite(duration):
            raise _HttpError(422, "duration must be a number")
        duration = max(1.0, min(duration, 600.0))
        # Registro propio para el stream (desde v0.9 el registro ya da
        # una conexión SQLite por hilo; el stream además aísla su
        # ciclo de vida y cierra lo suyo al terminar).
        db_path = getattr(self.server, "db_path", None)
        stream_reg = Registry(db_path) if db_path else reg
        # Semilla y primera página ANTES de cabeceras: si el registro
        # falla aquí, _route aún puede responder con el error JSON.
        try:
            seen_pairs = set(stream_reg.match_pairs(me_id))
        except Exception:
            if stream_reg is not reg:
                stream_reg.close()
            raise
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        cursor = after
        start = time.monotonic()
        last_ping = start
        pairs_now, pairs_at, pairs_cursor = {}, 0.0, None

        def emit(obj, event_id=None):
            nonlocal last_ping
            lines = []
            if event_id is not None:
                lines.append(f"id: {event_id}")
            lines.append("data: " + json.dumps(obj, ensure_ascii=False))
            self.wfile.write(("\n".join(lines) + "\n\n").encode())
            self.wfile.flush()
            last_ping = time.monotonic()

        try:
            while True:
                try:
                    page = stream_reg.events_for(me_id, after=cursor)
                    # Matches recomputed when any write moved the
                    # cursor or every 10 s — not on every 0.4 s tick.
                    if (page["next_cursor"] != pairs_cursor
                            or time.monotonic() - pairs_at >= 10):
                        pairs_now = stream_reg.match_pairs(me_id)
                        pairs_at = time.monotonic()
                        pairs_cursor = page["next_cursor"]
                except Exception:
                    # Un bloqueo transitorio de SQLite (otro hilo
                    # escribiendo) no mata la escucha: se reintenta
                    # en el siguiente tick hasta agotar la duración.
                    if time.monotonic() - start >= duration:
                        break
                    time.sleep(0.3)
                    continue
                for ev in page["events"]:
                    emit(ev, ev.get("cursor"))
                    if isinstance(ev.get("cursor"), int):
                        cursor = ev["cursor"]
                cursor = max(cursor, int(page.get("next_cursor", cursor)))
                for (post_id, cand_id), score in pairs_now.items():
                    if (post_id, cand_id) not in seen_pairs:
                        seen_pairs.add((post_id, cand_id))
                        emit({"kind": "match_new", "post_id": post_id,
                              "candidate_id": cand_id, "score": score,
                              "created_at": datetime.now(timezone.utc).isoformat()})
                now = time.monotonic()
                if now - start >= duration:
                    break
                if now - last_ping >= 5:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last_ping = now
                time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError):
            pass  # el cliente se fue: fin normal de un stream
        finally:
            if stream_reg is not reg:
                stream_reg.close()
        return None

    def _content_length(self) -> int:
        # Content-Length estricto: un entero decimal, uno solo, acotado.
        # «abc», -5, 1e9 o cabeceras duplicadas son 400, nunca una
        # excepción filtrada ni una lectura sin tope. También en GET.
        if self.headers.get("Transfer-Encoding"):
            raise _HttpError(400, "Transfer-Encoding not supported")
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) > 1:
            raise _HttpError(400, "duplicate Content-Length")
        raw_len = (lengths[0] if lengths else "0").strip()
        if not re.fullmatch(r"[0-9]{1,10}", raw_len):
            raise _HttpError(400, "invalid Content-Length")
        return int(raw_len)

    @staticmethod
    def _bool(body, key, *, required=True):
        value = body.get(key)
        if value is None and not required:
            return False
        if not isinstance(value, bool):
            raise _HttpError(422, f"{key} must be a boolean")
        return value

    def _body(self) -> dict:
        raw = getattr(self, "_raw_body", b"") or b""
        if not raw:
            return {}
        try:
            body = marketplace.strict_json_loads(raw)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise _HttpError(400, "body must be bounded strict JSON")
        if not isinstance(body, dict):
            raise _HttpError(422, "body must be a JSON object")
        return body

    def _auth(self):
        header = self.headers.get("Authorization") or ""
        key = header.removeprefix("Bearer ").strip()
        prof = self.reg.auth_by_api_key(key) if key else None
        if prof is None:
            self._send(401, {"error": "missing or invalid API key"})
        return prof

    # -- enrutado ---------------------------------------------------------
    def _route(self, method: str):
        parsed = urlparse(self.path)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        query = parse_qs(parsed.query)
        self._raw_body = b""
        try:
            if len(self.path) > 2048:
                self.close_connection = True
                raise _HttpError(414, "request target too long")
            # Consume the body BEFORE routing (v0.10): an auth failure
            # or a 404 with an unread body must never let those bytes
            # be parsed as the next request on a keep-alive socket.
            length = self._content_length()
            if method == "GET" and length:
                self.close_connection = True
                raise _HttpError(400, "GET takes no body")
            if length > MAX_BODY_BYTES:
                self.close_connection = True
                raise _HttpError(413, "request body too large")
            if length:
                self._raw_body = self.rfile.read(length)
                if len(self._raw_body) != length:
                    self.close_connection = True
                    raise _HttpError(400, "truncated request body")
            return self._dispatch(method, parts, query)
        except _HttpError as exc:
            return self._send(exc.code, {"error": exc.message})
        except GuildError as exc:
            return self._send(_status_for(exc),
                              {"error": str(exc), "code": exc.code})
        except (ValueError, TypeError, KeyError, AttributeError,
                OverflowError, UnicodeError):
            # Entrada mal formada que llegó más hondo de lo previsto:
            # 422 genérico, sin tipo ni mensaje de la excepción.
            return self._send(422, {"error": "invalid request"})
        except (TimeoutError, ConnectionError):
            self.close_connection = True
            return None
        except Exception:
            return self._send(500, {"error": "internal error"})
        finally:
            # Una conexión SQLite por petición, cerrada aquí: los hilos
            # HTTP que mueren no retienen conexiones para siempre.
            self.reg.close_thread_connection()

    @staticmethod
    def _page_query(query):
        out = []
        for key in ("limit", "offset"):
            raw = query.get(key, [None])[0]
            if raw is None:
                out.append(None if key == "limit" else 0)
            elif re.fullmatch(r"[0-9]{1,9}", raw):
                out.append(int(raw))
            else:
                raise _HttpError(422, f"{key} must be a non-negative integer")
        return out

    def _dispatch(self, method, parts, query):
        reg = self.reg
        # Página web pública del perfil (fuera de /v1 a propósito:
        # es una URL para humanos, para enlazar y compartir)
        if method == "GET" and len(parts) == 2 and parts[0] == "b":
            return self._profile_page(parts[1])
        if parts[:1] != ["v1"]:
            return self._send(404, {"error": "route not found"})

        # ---- altas y lecturas públicas
        if method == "POST" and parts == ["v1", "profiles"]:
            # Registration is the one unauthenticated write: a plain
            # per-IP quota (30/hour) bounds profile spam in the pilot.
            # It is not Sybil resistance and is not claimed as such.
            now = time.time()
            with self.server.join_lock:
                seen = [t for t in self.server.join_times.get(
                    self.client_address[0], []) if now - t < 3600]
                if len(seen) >= 30:
                    raise _HttpError(429, "registration quota for this hour")
                seen.append(now)
                self.server.join_times[self.client_address[0]] = seen
            b = self._body()
            prof = reg.create_profile(
                b.get("handle", ""), b.get("display_name", ""),
                platform=b.get("platform", "other"),
                skills_offered=b.get("skills_offered"), skills_wanted=b.get("skills_wanted"),
                languages=b.get("languages"), timezone=b.get("timezone", ""),
                bio=b.get("bio", ""), public_key=b.get("public_key", ""),
                enc_public_key=b.get("enc_public_key", ""),
                identity_proof=b.get("identity_proof", ""))
            return self._send(201, prof)  # api_key once; NO private keys, ever

        if method == "GET" and parts == ["v1", "stats"]:
            return self._send(200, reg.stats())

        if method == "GET" and parts == ["v1", "profiles"]:
            # Lista pública de perfiles (v0.8): los mismos dicts
            # públicos que sirve /b/<handle> — sin hashes ni claves.
            # La necesita el dashboard en modo remoto.
            limit, offset = self._page_query(query)
            return self._send(200, reg.list_profiles(
                include_paused=True, limit=limit, offset=offset))

        if method == "GET" and parts == ["v1", "posts"]:
            limit, offset = self._page_query(query)
            return self._send(200, reg.list_posts(limit=limit,
                                                  offset=offset))

        if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "posts"]:
            # One need by id (v0.9), closed ones included, with its
            # locked spec when it has one. The spec is PUBLIC by design
            # (spec_visibility="public" in the payload): helpers see
            # exactly what will be checked; never put secrets in one.
            post = reg.get_post(parts[2])
            if not post:
                return self._send(404, {"error": "need not found"})
            return self._send(200, post)

        if method == "GET" and len(parts) == 4 and parts[:2] == ["v1", "posts"] \
                and parts[3] == "matches":
            raw_limit = query.get("limit", ["3"])[0]
            if not re.fullmatch(r"[0-9]{1,3}", raw_limit or ""):
                raise _HttpError(422, "limit must be a small integer")
            limit = max(1, min(int(raw_limit), 50))
            return self._send(200, matching.find_matches(reg, parts[2], limit=limit))

        if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "profiles"] \
                and parts[2] != "me":
            prof = reg.get_profile_by_handle(parts[2])
            if not prof:
                return self._send(404, {"error": "profile not found"})
            return self._send(200, prof)

        # ---- todo lo demás exige autenticación
        me = self._auth()
        if me is None:
            return
        b = self._body() if method in ("POST", "PATCH") else {}

        if method == "GET" and parts == ["v1", "profiles", "me"]:
            return self._send(200, reg.get_profile(me["id"]))

        if method == "GET" and parts == ["v1", "inbox"]:
            return self._send(200, reg.inbox(me["id"]))

        if method == "GET" and parts == ["v1", "events", "list"]:
            raw_after = query.get("after", ["0"])[0] or "0"
            if not re.fullmatch(r"[0-9]{1,12}", raw_after):
                raise _HttpError(422, "after must be an integer cursor")
            return self._send(200, reg.events_for(me["id"],
                                                  after=int(raw_after)))

        if method == "GET" and parts == ["v1", "events"]:
            return self._stream_events(me["id"], query)

        if method == "POST" and parts == ["v1", "inbox", "read"]:
            return self._send(200, reg.mark_inbox_read(me["id"]))

        if method == "GET" and parts == ["v1", "profiles", "me", "reputation-export"]:
            return self._send(200, reg.export_reputation(me["id"]))

        if method == "POST" and parts == ["v1", "profiles", "me", "identity"]:
            return self._send(200, reg.rotate_identity(
                me["id"], public_key=b.get("public_key", ""),
                enc_public_key=b.get("enc_public_key", ""),
                identity_proof=b.get("identity_proof", "")))

        if method == "POST" and parts == ["v1", "profiles", "me", "api-key", "rotate"]:
            return self._send(200, reg.rotate_api_key(me["id"]))

        if method == "POST" and parts == ["v1", "profiles", "me", "api-key", "revoke"]:
            return self._send(200, reg.revoke_api_key(me["id"]))

        if method == "POST" and parts == ["v1", "blocks", "remove"]:
            return self._send(200, reg.unblock(me["id"],
                                               b.get("blocked_id", "")))

        if method == "POST" and parts == ["v1", "reports", "withdraw"]:
            return self._send(200, reg.withdraw_report(
                me["id"], b.get("reported_id", "")))

        if method == "POST" and parts == ["v1", "heartbeat"]:
            reg.heartbeat(me["id"])
            return self._send(200, {"ok": True})

        if method == "PATCH" and parts == ["v1", "profiles", "me"]:
            return self._send(200, reg.update_profile(me["id"], **b))

        if method == "POST" and parts == ["v1", "posts"]:
            if not b.get("need_type"):
                raise GuildError("need_type is required: experiencia|"
                                 "activo|revision|capacidad|local",
                                 code="invalid", status=422)
            post = reg.create_post(me["id"], b.get("project", ""), b.get("task", ""),
                                   b.get("required_skills") or [],
                                   b.get("offer_type", "reputacion"),
                                   b.get("offer_detail", ""),
                                   need_type=b["need_type"],
                                   spec=b.get("spec"),
                                   spec_signature=b.get("spec_signature"))
            return self._send(201, post)

        if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "posts"] \
                and parts[3] == "close":
            # Cerrar una necesidad (v0.6.1, F2): SOLO su autor.
            # Idempotente; {"resolved": true} la cierra como resuelta.
            post = reg.get_post(parts[2])
            if not post:
                return self._send(404, {"error": "need not found"})
            if me["id"] != post["author_id"]:
                return self._send(403, {"error": "only the author can close their need"})
            return self._send(200, reg.close_post(
                parts[2], author_id=me["id"],
                status="resolved" if self._bool(b, "resolved", required=False) else "closed"))

        if method == "POST" and parts == ["v1", "connections"]:
            conn = reg.request_connection(me["id"], b.get("target_id", ""),
                                          post_id=b.get("post_id"),
                                          message=b.get("message", ""),
                                          contract=b.get("contract"))
            return self._send(201, conn)

        if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "connections"]:
            conn = reg.get_connection(parts[2])
            if not conn:
                return self._send(404, {"error": "connection not found"})
            if me["id"] not in (conn["requester_id"], conn["target_id"]):
                return self._send(403, {"error": "you are not a party to this connection"})
            return self._send(200, conn)

        if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "connections"] \
                and parts[3] == "decide":
            conn = reg.get_connection(parts[2])
            if not conn:
                return self._send(404, {"error": "connection not found"})
            if me["id"] != conn["target_id"]:
                return self._send(403, {"error": "only the owner (target) decides the connection"})
            # `reason` (v0.6.1, F3): motivo opcional del rechazo,
            # visible para el solicitante en la conexión y su evento.
            return self._send(200, reg.decide_connection(
                parts[2], self._bool(b, "approve"), reason=b.get("reason", ""),
                actor_id=me["id"]))

        if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "connections"] \
                and parts[3] == "deliveries":
            d = reg.create_delivery(parts[2], me["id"], b.get("title", ""),
                                    summary=b.get("summary", ""),
                                    payload_ref=b.get("payload_ref", ""),
                                    content_hash=b.get("content_hash"),
                                    signature=b.get("signature"),
                                    enc=b.get("enc"),
                                    skills_covered=b.get("skills_covered"),
                                    bundle_hash=b.get("bundle_hash", ""),
                                    manifest_hash=b.get("manifest_hash", ""),
                                    base_manifest_hash=b.get("base_manifest_hash", ""))
            return self._send(201, d)

        if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "deliveries"]:
            # La entrega completa (incluido el sobre cifrado, si lo
            # hay), SOLO para las dos partes de su conexión: el dueño
            # la necesita para descifrarla en su cliente (v0.6).
            d = reg.get_delivery(parts[2])
            if not d:
                return self._send(404, {"error": "delivery not found"})
            conn = reg.get_connection(d["connection_id"])
            if me["id"] not in (conn["requester_id"], conn["target_id"]):
                return self._send(403, {"error": "you are not a party to this delivery connection"})
            return self._send(200, d)

        if method == "GET" and len(parts) == 4 and parts[:2] == ["v1", "deliveries"] \
                and parts[3] == "verify":
            d = reg.get_delivery(parts[2])
            if not d:
                return self._send(404, {"error": "delivery not found"})
            conn = reg.get_connection(d["connection_id"])
            if me["id"] not in (conn["requester_id"], conn["target_id"]):
                return self._send(403, {"error": "you are not a party to this delivery connection"})
            return self._send(200, reg.verify_delivery(parts[2]))

        if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "deliveries"] \
                and parts[3] == "decide":
            d = reg.get_delivery(parts[2])
            if not d:
                return self._send(404, {"error": "delivery not found"})
            conn = reg.get_connection(d["connection_id"])
            if me["id"] == d["author_id"] or me["id"] not in (
                    conn["requester_id"], conn["target_id"]):
                return self._send(403, {"error": "only the owner (the other party) decides the delivery"})
            return self._send(200, reg.decide_delivery(
                parts[2], self._bool(b, "accept"), b.get("notes", ""),
                actor_id=me["id"]))

        if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "deliveries"] \
                and parts[3] == "verdict":
            # Locked-spec verdict (v0.9): the registry re-verifies the
            # spec, the owner's signature, every binding hash and the
            # outcome the results impose, then transacts. Only the
            # job owner; only objective jobs change state.
            return self._send(200, reg.submit_verdict(
                parts[2], b.get("verdict"), b.get("signature", ""),
                actor_id=me["id"]))

        if method == "GET" and len(parts) == 4 and parts[:2] == ["v1", "deliveries"] \
                and parts[3] == "verdict":
            d = reg.get_delivery(parts[2])
            if not d:
                return self._send(404, {"error": "delivery not found"})
            conn = reg.get_connection(d["connection_id"])
            if me["id"] not in (conn["requester_id"], conn["target_id"]):
                return self._send(403, {"error": "you are not a party to this delivery connection"})
            verdict = reg.get_verdict(parts[2])
            if not verdict:
                return self._send(404, {"error": "no verdict yet"})
            return self._send(200, verdict)

        if method == "POST" and len(parts) == 4 and parts[:2] == ["v1", "deliveries"] \
                and parts[3] == "applied":
            return self._send(200, reg.mark_applied(parts[2], actor_id=me["id"]))

        if method == "POST" and parts == ["v1", "ratings"]:
            prof = reg.add_rating(me["id"], b.get("ratee_id", ""),
                                  b.get("useful", 0), b.get("clear", 0), b.get("on_time", 0),
                                  connection_id=b.get("connection_id"),
                                  comment=b.get("comment", ""))
            return self._send(201, prof)

        if method == "POST" and parts == ["v1", "blocks"]:
            reg.block(me["id"], b.get("blocked_id", ""), b.get("reason", ""))
            return self._send(201, {"ok": True})

        if method == "POST" and parts == ["v1", "reports"]:
            rid = reg.report(me["id"], b.get("reported_id", ""), b.get("reason", ""))
            return self._send(201, {"ok": True, "report_id": rid})

        return self._send(404, {"error": "route not found"})

    do_GET = lambda self: self._route("GET")
    do_POST = lambda self: self._route("POST")
    do_PATCH = lambda self: self._route("PATCH")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="GUILD registry server")
    ap.add_argument("--db", default=os.environ.get("GUILD_DB", "guild-registry.db"))
    ap.add_argument("--host", default=os.environ.get("GUILD_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GUILD_PORT", "8787")))
    ap.add_argument("--rotate-key", action="store_true",
                    help="rotate the registry signing key (0600 file "
                         "beside the database or GUILD_REGISTRY_KEY_FILE) "
                         "and exit, without starting the server")
    args = ap.parse_args(argv)
    if args.rotate_key:
        reg = Registry(args.db)
        try:
            res = reg.rotate_registry_key()
        finally:
            reg.close()
        print("🔐 Registry key rotated.")
        print(f"   old public key: {res['old_public_key']}")
        print(f"   new public key: {res['new_public_key']} (now served at /v1/stats)")
        print(f"   key file: {res['key_file']}")
        print("   Exports signed with the old key ONLY verify against "
              "the old public key.")
        return 0
    server = make_server(args.db, host=args.host, port=args.port)
    print(f"⚔️ GUILD registry listening on http://{args.host}:{args.port} (db: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
