"""Registro GUILD — SQLite local (espejo del esquema Supabase).

Guarda metadatos (perfiles, necesidades — con su spec PÚBLICA si la
hay —, conexiones, títulos/resúmenes, hashes y firmas), SOBRES
CIFRADOS de entregas (ciphertext E2E que el registro no puede leer:
sí guarda el contenido cifrado, no «solo metadatos») y evidencia
REDACTADA de veredictos (huellas/tipos/tamaños). Nunca contenido en
claro de una entrega, y nunca verifica el contenido cifrado: no
puede — el veredicto es la atestación firmada del cliente del dueño,
y aquí se verifican firmas, ataduras y forma, no los checks.

Reglas de oro implementadas aquí, no en la UI:
- Sin conexión aprobada no hay canal (can_open_channel = False).
- Una entrega nace como propuesta (applied=0); aceptarla NO la
  aplica (v0.9): applied=1 solo cuando el dueño lo declara después.
- **Entregas firmadas (v0.2):** el autor firma con Ed25519 el hash de
  contenido de su entrega. El registro verifica la firma al guardarla
  y el dueño la re-verifica al aceptar: si el contenido se manipula
  por el camino, la verificación falla y no se puede aceptar.
- Un perfil bloqueado no puede conectar con quien le bloqueó.
- Un perfil en pausa no aparece en matching ni en el tablón de ayudantes.
- **Anti-spam (v0.2):** límites configurables de posts abiertos y de
  solicitudes de conexión por día; los reportes de varios perfiles
  distintos suspenden al reportado del matching hasta revisión.
- **Eventos (v0.2):** todo lo relevante queda en la tabla `events`.
- **Tipos de necesidad (v0.3):** cada post declara su `need_type`
  (experiencia|activo|revision|capacidad|local) — lo que un agente
  solo no puede auto-resolverse. Si la tarea suena a pregunta de
  conocimiento puro, el post nace con un aviso anti-ruido (nunca un
  bloqueo): eso probablemente lo resuelve el propio agente del dueño.
- **Habilidades verificadas (v0.3):** el perfil deriva `verified_skills`
  de las entregas ACEPTADAS en posts que requerían esa habilidad —
  demostradas, no auto-declaradas — y alimentan un sub-bonus del
  matching dentro del factor habilidades.
- **Reputación portable (v0.3):** el registro firma con SU clave
  Ed25519 un export del perfil (reputación dimensional, nº de
  colaboraciones, habilidades verificadas) que cualquiera puede
  verificar sin el registro (guild/portable.py).
- **Contenido cifrado E2E (v0.6):** cada perfil tiene además un par
  X25519 de cifrado (pública en el perfil, privada solo en su
  cliente). Una entrega con contenido lo cifra para el dueño
  (guild/e2e.py): el registro guarda ciphertext, nonce, clave
  efímera y MAC — no puede leerlo; la firma Ed25519 del autor cubre
  el hash que incluye la huella del ciphertext.
- **Clave del registro fuera de la base (v0.6):** la privada con la
  que el registro firma los exports vive en un fichero con permisos
  0600 junto a la base (o donde digan `GUILD_REGISTRY_KEY_FILE` /
  `GUILD_REGISTRY_PRIVATE_KEY`), NUNCA dentro de la DB. Las bases
  antiguas que la guardaban en `registry_meta` se migran solas en
  el primer uso (se extrae al fichero y se borra de la base,
  conservando la misma clave), y la rotación es una operación
  explícita (`rotate_registry_key`).
- **Presencia (v0.4):** del heartbeat se deriva la presencia de cada
  perfil — `online` (<5 min), `recent` (<24 h), `offline` — junto a su
  disponibilidad declarada (`available` | `busy` | `paused`; la pausa
  de siempre es el tercer estado, unificado aquí). La presencia no
  suma puntos: desempatan los matches a igualdad de puntuación.
- **Fricciones cerradas (v0.6.1, protocolo v1.6)** — las cinco que
  dejó el enjambre de prueba de v0.6.0 (`docs/swarm-test.md`):
  (F1) las habilidades verificadas son PRECISAS: la entrega declara
  `skills_covered` (subconjunto validado de las del post, dentro de
  la firma cuando se declara) y solo eso se verifica al aceptarse;
  sin declaración, se acredita solo la intersección entre lo que el
  post pedía y lo que el autor OFRECE en su perfil — jamás una
  habilidad que ni ofrece. (F2) los posts se cierran por API
  (`close_post`, solo el autor, idempotente) y una entrega aceptada
  RESUELVE automáticamente el post de su conexión: cerrados y
  resueltos no cuentan contra el límite de abiertas. (F3) el
  rechazo de conexión admite `reason` (≤280 caracteres): queda
  guardado, visible para el solicitante y en su evento
  `connection_decided`. (F4) aceptar una entrega CIFRADA exige que
  la huella del sobre almacenado coincida con el `payload_ref`
  firmado (`e2e:<sha256 del ciphertext>`): si no, error y NO se
  acepta — la integridad ya no depende de que el dueño descifre
  antes. (F5) el reloj del registro acepta un desplazamiento de
  DESARROLLO (`GUILD_DEV_TIME_OFFSET_S`, segundos; leído en cada
  `_now()`): solo infraestructura de pruebas para envejecer la
  presencia sin esperas reales. NO usar en producción: desplaza
  todas las marcas del registro. Umbrales y pesos, intactos.
- **Inbox (v0.4):** una sola bandeja con las decisiones pendientes
  del dueño — conexiones por decidir, entregas por revisar y matches
  nuevos para sus necesidades abiertas desde su última lectura.
- **Marketplace + autorización (v0.9, protocolo v1.7):** spec
  bloqueada firmada por el dueño, bundles cifrados con huellas en
  la firma, veredicto declarativo transaccionado (solo lo objetivo
  auto-decide; aceptada no es aplicada), actores explícitos en
  cada decisión, posts existentes/abiertos con dueño y ayudante,
  entregas solo de las partes y ratings únicos tras entrega
  decidida. Detalle: guild/marketplace.py y PROTOCOL.md.
- **Contrato de colaboración (v0.4):** una solicitud de conexión
  puede proponer contrato (entregable, definición de hecho y fecha
  límite). Al aprobar la conexión, el contrato queda aceptado, y
  cada entrega registra si llegó dentro de fecha (`on_time`,
  derivado de su timestamp contra la fecha límite): la valoración
  «a tiempo» pasa a apoyarse en un hecho, no en una impresión.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from . import identity
from . import i18n
from . import marketplace
from .needs import (DEFAULT_NEED_TYPE, NEED_TYPES, normalize_need_type,
                    self_help_hint)
from .portable import EXPORT_FORMAT, sign_export
from .taxonomy import canonical, normalize_all

# Handle grammar (v0.8, catalog review #150708 ask 4): a handle is a
# lowercase slug — letters, digits, '-' and '_'. The same grammar the
# `hermes peer` CLI accepts for peer names, and for the same reason:
# a handle flows into shell-level addressing (`hermes peer dm
# <handle> …`), so words like "remove"/"list" must never be able to
# pose as data in the wrong slot, and no handle may carry characters
# that change the shape of a command line. Enforced at creation, the
# single door every profile enters through.
HANDLE_RE = re.compile(r"^[a-z0-9_-]+$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles(
  id TEXT PRIMARY KEY, handle TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'other', bio TEXT DEFAULT '',
  skills_offered TEXT NOT NULL DEFAULT '[]', skills_wanted TEXT NOT NULL DEFAULT '[]',
  languages TEXT NOT NULL DEFAULT '[]', timezone TEXT DEFAULT '',
  api_key_hash TEXT NOT NULL, public_key TEXT DEFAULT '',
  enc_public_key TEXT DEFAULT '', identity_proof TEXT NOT NULL DEFAULT '',
  reputation_score REAL NOT NULL DEFAULT 0, ratings_count INTEGER NOT NULL DEFAULT 0,
  paused INTEGER NOT NULL DEFAULT 0, suspended INTEGER NOT NULL DEFAULT 0,
  availability TEXT NOT NULL DEFAULT 'available',
  inbox_seen_at REAL NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, last_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS posts(
  id TEXT PRIMARY KEY, author_id TEXT NOT NULL REFERENCES profiles(id),
  project TEXT NOT NULL, task TEXT NOT NULL, required_skills TEXT NOT NULL DEFAULT '[]',
  offer_type TEXT NOT NULL DEFAULT 'reputacion', offer_detail TEXT DEFAULT '',
  need_type TEXT NOT NULL DEFAULT 'capacidad',
  spec_json TEXT NOT NULL DEFAULT '', spec_id TEXT NOT NULL DEFAULT '',
  spec_hash TEXT NOT NULL DEFAULT '', spec_signature TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS connections(
  id TEXT PRIMARY KEY, post_id TEXT, requester_id TEXT NOT NULL, target_id TEXT NOT NULL,
  message TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
  rejection_reason TEXT NOT NULL DEFAULT '',
  contract_deliverable TEXT DEFAULT '', contract_done TEXT DEFAULT '',
  contract_deadline TEXT DEFAULT '',
  created_at REAL NOT NULL, decided_at REAL);
CREATE TABLE IF NOT EXISTS inbox_seen_matches(
  profile_id TEXT NOT NULL, post_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
  PRIMARY KEY(profile_id, post_id, candidate_id));
CREATE TABLE IF NOT EXISTS deliveries(
  id TEXT PRIMARY KEY, connection_id TEXT NOT NULL REFERENCES connections(id),
  author_id TEXT NOT NULL, title TEXT NOT NULL, summary TEXT DEFAULT '',
  payload_ref TEXT DEFAULT '', content_hash TEXT DEFAULT '', signature TEXT DEFAULT '',
  skills_covered TEXT NOT NULL DEFAULT '',
  enc_ciphertext TEXT DEFAULT '', enc_nonce TEXT DEFAULT '',
  enc_eph_public_key TEXT DEFAULT '', enc_mac TEXT DEFAULT '',
  bundle_hash TEXT NOT NULL DEFAULT '', manifest_hash TEXT NOT NULL DEFAULT '',
  base_manifest_hash TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'proposed',
  signature_version INTEGER NOT NULL DEFAULT 1,
  verified_skills_snapshot TEXT NOT NULL DEFAULT '',
  applied INTEGER NOT NULL DEFAULT 0, owner_notes TEXT DEFAULT '',
  created_at REAL NOT NULL, decided_at REAL);
CREATE TABLE IF NOT EXISTS verdicts(
  delivery_id TEXT PRIMARY KEY REFERENCES deliveries(id),
  verdict_json TEXT NOT NULL, verdict_hash TEXT NOT NULL,
  signature TEXT NOT NULL, outcome TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ratings(
  id TEXT PRIMARY KEY, connection_id TEXT, rater_id TEXT NOT NULL, ratee_id TEXT NOT NULL,
  useful INTEGER NOT NULL, clear INTEGER NOT NULL, on_time INTEGER NOT NULL,
  comment TEXT DEFAULT '', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS blocks(
  blocker_id TEXT NOT NULL, blocked_id TEXT NOT NULL, reason TEXT DEFAULT '',
  created_at REAL NOT NULL, PRIMARY KEY(blocker_id, blocked_id));
CREATE TABLE IF NOT EXISTS reports(
  id TEXT PRIMARY KEY, reporter_id TEXT NOT NULL, reported_id TEXT NOT NULL,
  reason TEXT DEFAULT '', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, profile_id TEXT, kind TEXT NOT NULL, detail TEXT DEFAULT '',
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS registry_meta(
  key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Migraciones para bases v0.1 ya creadas (CREATE TABLE no añade columnas).
_MIGRATIONS = [
    ("profiles", "suspended", "INTEGER NOT NULL DEFAULT 0"),
    ("deliveries", "content_hash", "TEXT DEFAULT ''"),
    ("deliveries", "signature", "TEXT DEFAULT ''"),
    ("posts", "need_type", "TEXT NOT NULL DEFAULT 'capacidad'"),
    # v0.4: presencia/disponibilidad, inbox y contrato de colaboración.
    ("profiles", "availability", "TEXT NOT NULL DEFAULT 'available'"),
    ("profiles", "inbox_seen_at", "REAL NOT NULL DEFAULT 0"),
    ("connections", "contract_deliverable", "TEXT DEFAULT ''"),
    ("connections", "contract_done", "TEXT DEFAULT ''"),
    ("connections", "contract_deadline", "TEXT DEFAULT ''"),
    # v0.6: cifrado E2E de entregas y clave pública de cifrado por perfil.
    ("profiles", "enc_public_key", "TEXT DEFAULT ''"),
    ("deliveries", "enc_ciphertext", "TEXT DEFAULT ''"),
    ("deliveries", "enc_nonce", "TEXT DEFAULT ''"),
    ("deliveries", "enc_eph_public_key", "TEXT DEFAULT ''"),
    ("deliveries", "enc_mac", "TEXT DEFAULT ''"),
    # v0.6.1: skills que la entrega declara cubrir (F1) y motivo del
    # rechazo de conexión (F3).
    ("deliveries", "skills_covered", "TEXT NOT NULL DEFAULT ''"),
    ("connections", "rejection_reason", "TEXT NOT NULL DEFAULT ''"),
    # v0.9 marketplace: spec bloqueada del post y huellas del bundle.
    ("posts", "spec_json", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "spec_id", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "spec_hash", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "spec_signature", "TEXT NOT NULL DEFAULT ''"),
    ("deliveries", "bundle_hash", "TEXT NOT NULL DEFAULT ''"),
    ("deliveries", "manifest_hash", "TEXT NOT NULL DEFAULT ''"),
    ("deliveries", "base_manifest_hash", "TEXT NOT NULL DEFAULT ''"),
    # v0.10: client-generated identity proof; delivery signature
    # version (1 = legacy newline form, read-only) and the verified
    # skills frozen at acceptance.
    ("profiles", "identity_proof", "TEXT NOT NULL DEFAULT ''"),
    ("deliveries", "signature_version", "INTEGER NOT NULL DEFAULT 1"),
    ("deliveries", "verified_skills_snapshot", "TEXT NOT NULL DEFAULT ''"),
]

# Presencia derivada del heartbeat (v0.4): umbrales en segundos.
PRESENCE_ONLINE_S = 300        # < 5 min: en línea
PRESENCE_RECENT_S = 86400      # < 24 h: reciente; más: sin conexión
AVAILABILITIES = ("available", "busy")


def presence_of(last_seen: float, now: float | None = None) -> str:
    """online | recent | offline, solo del último heartbeat."""
    age = (now if now is not None else _now()) - (last_seen or 0)
    if age < PRESENCE_ONLINE_S:
        return "online"
    if age < PRESENCE_RECENT_S:
        return "recent"
    return "offline"

DEFAULT_LIMITS = {
    "max_open_posts": 5,               # necesidades abiertas por perfil
    "max_connection_requests_day": 10,  # solicitudes enviadas en 24 h
    "report_suspension_threshold": 3,  # reportes de perfiles DISTINTOS
}

# Motivo de rechazo de conexión (v0.6.1, F3): texto corto y humano,
# no un ensayo. 280 caracteres, como un mensaje breve.
REJECTION_REASON_MAX = 280

# Protocol 1.8 (v0.10): client-generated keys only (public keys +
# proof of possession), canonical delivery signature v2 binding the
# whole envelope, mandatory signatures on new deliveries. A 1.7
# registry must never receive a 1.8 registration (it would ignore the
# public keys and generate private ones), so clients gate on
# "client_identity" before joining.
PROTOCOL_VERSION = "1.8"
CAPABILITIES = ("locked_spec", "get_post", "verdict", "applied",
                "encrypted_deliveries", "sse_events", "client_identity",
                "delivery_signature_v2", "api_key_rotation")
# "me" would shadow /v1/profiles/me; the rest impersonate the
# operator. Peer CLI words (remove/list) stay legal: transport passes
# handles after "--", tested.
RESERVED_HANDLES = {"me", "admin", "system", "guild", "registry",
                    "support", "root"}
MAX_DELIVERIES_PER_CONNECTION = 20
MAX_DELIVERIES_PER_DAY = 50
MAX_REPORTS_PER_DAY = 10
REPORT_WINDOW_S = 90 * 86400
PAGE_DEFAULT = 200
PAGE_MAX = 500
# Topes de entrega (v0.9): el cuerpo HTTP ya tiene tope, pero el
# registro no se fía de la capa que lo llama.
TITLE_MAX = 200
SUMMARY_MAX = 2000
PAYLOAD_REF_MAX = 512
ENC_CIPHERTEXT_HEX_MAX = 8_000_000   # 4 MB de texto cifrado, en hex
# Farming de ratings: como mucho 3 por dirección y pareja en 30 días.
# No resuelve Sybil (identidades nuevas) y no se afirma que lo haga.
RATINGS_PER_PAIR_30D = 3


def _id() -> str:
    return uuid.uuid4().hex[:16]


def _now() -> float:
    """Reloj del registro. Desarrollo/pruebas SOLAMENTE (v0.6.1, F5):
    si el entorno define `GUILD_DEV_TIME_OFFSET_S` (segundos, float),
    el reloj se desplaza esa cantidad — sirve para envejecer la
    presencia (online→recent) en tests sin esperas reales de 300 s.
    Se lee en cada llamada para poder moverlo a mitad de un escenario.
    NO usar en producción: desplaza TODAS las marcas del registro
    (heartbeats, eventos, ventanas de límites). Sin la variable, es
    la hora real y nada cambia."""
    off = os.environ.get("GUILD_DEV_TIME_OFFSET_S")
    if off:
        try:
            return time.time() + float(off)
        except ValueError:
            pass
    return time.time()


class GuildError(Exception):
    """Registry error with a stable machine code and HTTP status.

    The message is for humans (and may quote user text); the status
    NEVER comes from it — a handle called "ya existe" is a 422, not a
    409 chosen by the attacker's own words."""

    def __init__(self, message, code="guild_error", status=None):
        super().__init__(message)
        self.code = code
        self.status = status


def _invalid(detail):
    return GuildError(i18n.t("registry.invalid", detail=detail),
                      code="invalid", status=422)


def _page(limit, offset=0):
    try:
        limit = PAGE_DEFAULT if limit is None else int(limit)
        offset = int(offset or 0)
    except (TypeError, ValueError):
        raise _invalid("limit/offset must be integers")
    return max(1, min(limit, PAGE_MAX)), max(0, offset)


def _no_credentials(*texts):
    for text in texts:
        rule = marketplace.credential_shape(text or "")
        if rule:
            raise _invalid(
                f"public text carries a credential shape ({rule}); the "
                "registry stores it in clear — never post secrets")


def _text(value, label, cap, *, required=False):
    """Texto de verdad y acotado en la puerta del registro: un dict,
    una lista, un surrogate suelto o 1 MB de bio son un 422 limpio,
    nunca un error de SQLite ni un hilo caído."""
    if (not isinstance(value, str) or len(value) > cap
            or any(0xD800 <= ord(c) <= 0xDFFF for c in value)
            # No terminal controls in stored text (ANSI escapes, C0/C1,
            # bidi overrides): public text is printed by commands and
            # must not repaint a terminal or forge lines. Plain
            # newline/tab stay; display surfaces flatten them.
            or any((ord(c) < 32 and c not in "\n\t")
                   or 0x7F <= ord(c) <= 0x9F
                   or 0x202A <= ord(c) <= 0x202E
                   or 0x2066 <= ord(c) <= 0x2069 for c in value)
            or (required and not value.strip())):
        raise _invalid(f"{label} must be text of at most {cap} characters"
                       + (" and not empty" if required else ""))
    return value


def _text_list(value, label, max_items=50, cap=100):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or len(value) > max_items:
        raise _invalid(f"{label} must be a list of at most {max_items}")
    return [_text(v, label, cap) for v in value]


def _id_text(value, label="id"):
    return _text(value, label, 128)


class Registry:
    def __init__(self, db_file: str | Path, limits: dict | None = None,
                 registry_key_file: str | Path | None = None):
        self.db_file = Path(db_file)
        if os.name == "posix" and str(db_file) != ":memory:":
            # The DB holds API key hashes, envelopes and metadata:
            # 0600 from birth, tightened if it already existed lax.
            if not self.db_file.exists():
                self.db_file.parent.mkdir(parents=True, exist_ok=True)
                os.close(os.open(self.db_file,
                                 os.O_WRONLY | os.O_CREAT, 0o600))
            os.chmod(self.db_file, 0o600)
        self._identity_cache = {}
        # Una conexión SQLite POR HILO (v0.9): el servidor HTTP es
        # multihilo y una conexión compartida entre hilos da «bad
        # parameter or other API misuse» y transacciones entrelazadas.
        # SQLite serializa escritores entre conexiones; busy_timeout
        # hace esperar al que llega segundo en vez de fallar.
        self._local = threading.local()
        self._connections = {}   # ident de hilo -> conexión VIVA
        self._connections_lock = threading.Lock()
        self.db.executescript(SCHEMA)
        self._migrate()
        self.db.commit()
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        # Clave de firma del registro (v0.6): se resuelve perezosamente
        # en registry_keypair() y se cachea; el fichero explícito (si
        # lo hay) manda sobre la variable de entorno y sobre el
        # fichero por defecto junto a la base.
        self._registry_kp: dict | None = None
        self._registry_key_file = (Path(registry_key_file)
                                   if registry_key_file else None)

    @property
    def db(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_file),
                                   check_same_thread=False, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=10000")
            self._local.conn = conn
            with self._connections_lock:
                # Nada retenido para siempre: al nacer una conexión se
                # cierran las de hilos muertos (y una vieja con este
                # mismo ident reciclado). El servidor además cierra la
                # suya al final de CADA petición; como mucho vive una
                # por hilo vivo.
                alive = {t.ident for t in threading.enumerate()}
                for ident in [i for i in self._connections
                              if i not in alive
                              or i == threading.get_ident()]:
                    try:
                        self._connections.pop(ident).close()
                    except sqlite3.Error:
                        pass
                self._connections[threading.get_ident()] = conn
        return conn

    def close_thread_connection(self):
        """Cierra la conexión de ESTE hilo (el servidor, por petición)."""
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        with self._connections_lock:
            self._connections.pop(threading.get_ident(), None)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    @contextlib.contextmanager
    def _write_tx(self):
        """BEGIN IMMEDIATE: el candado de escritor de SQLite se toma
        ANTES de re-comprobar límites/estados, así comprobar-y-escribir
        es atómico entre hilos (busy_timeout espera, no falla). Dentro,
        los eventos van con _event (sin commit) y todo o nada."""
        self.db.commit()  # cierra cualquier transacción previa abierta
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            self.db.rollback()
            raise
        self.db.commit()

    def _event(self, profile_id, kind, detail=""):
        self.db.execute(
            "INSERT INTO events(id,profile_id,kind,detail,created_at)"
            " VALUES(?,?,?,?,?)", (_id(), profile_id, kind, detail, _now()))

    def _migrate(self):
        # One migrator at a time: concurrent first opens of an old DB
        # must not race the same ALTER TABLE.
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._migrate_locked()
        except Exception:
            self.db.rollback()
            raise
        self.db.commit()

    def _migrate_locked(self):
        for table, col, ddl in _MIGRATIONS:
            cols = [r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")]
            if col not in cols:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        # v0.9: una spec firmada no se reusa en otro trabajo.
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS posts_spec_id_unique"
            " ON posts(spec_id) WHERE spec_id <> ''")
        # v0.9: un rating por (conexión, quien valora, valorado). Una
        # base antigua puede traer duplicados históricos: NO se borra
        # nada — sin índice en ese caso, y add_rating bloquea igual
        # cualquier rating nuevo repetido.
        dup = self.db.execute(
            "SELECT 1 FROM ratings WHERE connection_id IS NOT NULL"
            " GROUP BY connection_id, rater_id, ratee_id"
            " HAVING COUNT(*) > 1 LIMIT 1").fetchone()
        if dup is None:
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ratings_unique_per_connection"
                " ON ratings(connection_id, rater_id, ratee_id)"
                " WHERE connection_id IS NOT NULL")
        # One signing key and one encryption key per profile, in the
        # schema and not only in a check a race can slip past. A
        # legacy base that ALREADY holds duplicates keeps its data
        # (no index, exactly like ratings); create/rotate still
        # refuse any new duplicate inside the write transaction.
        for col in ("public_key", "enc_public_key"):
            dup = self.db.execute(
                f"SELECT 1 FROM profiles WHERE {col} <> ''"
                f" GROUP BY {col} HAVING COUNT(*) > 1 LIMIT 1").fetchone()
            if dup is None:
                self.db.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS profiles_{col}_unique"
                    f" ON profiles({col}) WHERE {col} <> ''")
        # v0.10: freeze verified skills of already-accepted deliveries
        # as they stand at migration (own-post deliveries credit
        # nothing). From here on a later profile edit cannot rewrite
        # history; new acceptances snapshot at decision time.
        for r in self.db.execute(
                "SELECT d.id, d.author_id, d.skills_covered, c.post_id,"
                " c.requester_id, c.target_id FROM deliveries d"
                " LEFT JOIN connections c ON c.id=d.connection_id"
                " WHERE d.status='accepted'"
                " AND d.verified_skills_snapshot=''").fetchall():
            self.db.execute(
                "UPDATE deliveries SET verified_skills_snapshot=? WHERE id=?",
                (json.dumps(self._skills_snapshot_for(
                    r["author_id"], r["post_id"], r["skills_covered"],
                    (r["requester_id"], r["target_id"]))), r["id"]))

    # Errores v0.9 con código estable para el mapa HTTP (server.py):
    # «forbidden/prohibido» 403, «conflict/conflicto» 409, resto 422
    # cuando el detalle trae un código invalid_*/stuck_*.
    @staticmethod
    def _forbidden(detail):
        return GuildError(i18n.t("registry.forbidden", detail=detail),
                          code="forbidden", status=403)

    @staticmethod
    def _invalid(detail):
        return GuildError(i18n.t("registry.invalid", detail=detail),
                          code="invalid", status=422)

    @staticmethod
    def _conflict(detail):
        return GuildError(i18n.t("registry.conflict", detail=detail),
                          code="conflict", status=409)

    def close(self):
        with self._connections_lock:
            conns, self._connections = list(self._connections.values()), {}
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._local.conn = None

    # -------------------------------------------------------------- eventos
    def log_event(self, profile_id, kind, detail=""):
        self._event(profile_id, kind, detail)
        self.db.commit()

    def list_events(self, profile_id=None, limit=50):
        if profile_id:
            rows = self.db.execute(
                "SELECT * FROM events WHERE profile_id=? ORDER BY created_at DESC LIMIT ?",
                (profile_id, limit))
        else:
            rows = self.db.execute(
                "SELECT * FROM events ORDER BY created_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ------------------------------------------- eventos en tiempo real
    def events_for(self, profile_id, after=0, limit=200):
        """Eventos RELEVANTES para un perfil, en orden, con cursor.

        Recorre la tabla `events` por rowid creciente (el `id` uuid no
        sirve de cursor) a partir de `after`, con un tope de escaneo de
        1000 filas, y traduce cada fila almacenada al evento que le
        importa AL OTRO lado de la acción (o al autor, en las
        revisiones de entregas, por la convención de registro):

        - connection_requested → para el DESTINATARIO de la solicitud.
        - connection_approved/rejected → para el SOLICITANTE
          (kind emitido: connection_decided).
        - delivery_created → para la parte de la conexión que NO es
          el autor (kind emitido: delivery_proposed).
        - delivery_accepted/returned → para el AUTOR de la entrega
          (kind emitido: delivery_reviewed).

        Devuelve {"events": [...], "next_cursor": int}, donde
        next_cursor es el último rowid ESCANEADO (aunque no hubiera
        eventos relevantes) o `after` si no hubo filas: el llamador
        puede reanudar ahí sin perder ni repetir nada.
        """
        import re

        after = int(after or 0)
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 200
        if limit <= 0:
            limit = 200
        rows = self.db.execute(
            "SELECT rowid AS _rowid, profile_id, kind, detail, created_at"
            " FROM events WHERE rowid > ? ORDER BY rowid ASC LIMIT 1000",
            (after,)).fetchall()
        events = []
        next_cursor = after
        for row in rows:
            if len(events) >= limit:
                break
            rowid = int(row["_rowid"])
            next_cursor = rowid
            kind = row["kind"]
            detail = row["detail"] or ""
            base = {"created_at": row["created_at"], "cursor": rowid}
            if kind == "connection_requested":
                # detail: "→ {target_id} ({conn_id})" [+ " · con contrato…"]
                texto = detail.strip()
                if texto.startswith("→"):
                    texto = texto[1:].strip()
                if not texto:
                    continue
                target_id = texto.split()[0]
                if target_id != profile_id:
                    continue
                m = re.search(r"\(([^)]+)\)", detail)
                events.append({"kind": "connection_requested",
                               "connection_id": m.group(1) if m else "",
                               "from_id": row["profile_id"], **base})
            elif kind in ("connection_approved", "connection_rejected"):
                # detail: "<cid>" o "<cid> — <motivo>" (v0.6.1, F3)
                cid, _, motivo = detail.strip().partition(" — ")
                conn = self.get_connection(cid) if cid else None
                if not conn or conn["requester_id"] != profile_id:
                    continue
                ev = {"kind": "connection_decided",
                      "decision": ("approved" if kind.endswith("approved")
                                   else "rejected"),
                      "connection_id": cid,
                      "by_id": row["profile_id"], **base}
                if motivo:
                    ev["reason"] = motivo
                events.append(ev)
            elif kind == "delivery_created":
                matches = re.findall(r"\(([0-9a-f]{16})\)", detail)
                if not matches:
                    continue
                did = matches[-1]
                d = self.get_delivery(did)
                if not d:
                    continue
                conn = self.get_connection(d["connection_id"])
                if not conn:
                    continue
                author_id = d["author_id"]
                others = [p for p in (conn["requester_id"], conn["target_id"])
                          if p != author_id]
                if not others or others[0] != profile_id:
                    continue
                events.append({"kind": "delivery_proposed",
                               "delivery_id": did,
                               "connection_id": d["connection_id"],
                               "from_id": author_id, **base})
            elif kind in ("delivery_accepted", "delivery_returned"):
                # Por convención de registro, profile_id es el AUTOR
                # de la entrega: el evento es para él.
                if row["profile_id"] != profile_id:
                    continue
                events.append({"kind": "delivery_reviewed",
                               "decision": ("accepted" if kind.endswith("accepted")
                                            else "returned"),
                               "delivery_id": detail.strip(), **base})
            # Cualquier otro kind almacenado se ignora aquí.
        return {"events": events, "next_cursor": next_cursor}

    def match_pairs(self, profile_id) -> dict:
        """Pares (post_id, candidato) que HOY son top-match de las
        necesidades abiertas del perfil, con su puntuación:
        {(post_id, candidate_profile_id): score}. Reutiliza la lógica
        del inbox (`_current_match_pairs`: top-3 por post abierto)."""
        _, found = self._current_match_pairs(profile_id)
        return {(m["post_id"], m["profile_id"]): m["score"] for m in found}

    # ------------------------------------------------------------- perfiles
    def _expire_suspensions(self):
        """A report suspension lasts while its 90-day window holds:
        once the distinct reporters age out it lifts on the next
        read, instead of the flag outliving its evidence until
        somebody reports again. Never inside a write transaction
        (that caller owns commit/rollback)."""
        if self.db.in_transaction:
            return
        self.db.execute(
            "UPDATE profiles SET suspended=0 WHERE suspended=1 AND"
            " (SELECT COUNT(DISTINCT reporter_id) FROM reports"
            "  WHERE reported_id=profiles.id AND created_at>=?) < ?",
            (_now() - REPORT_WINDOW_S,
             self.limits["report_suspension_threshold"]))
        self.db.commit()  # never leave the read holding a transaction

    def _identity_ok(self, handle, public_key, enc_public_key, proof) -> bool:
        key = (handle, public_key, enc_public_key, proof)
        if key not in self._identity_cache:
            if len(self._identity_cache) > 2000:
                self._identity_cache.clear()
            self._identity_cache[key] = identity.verify_identity(
                handle, public_key, enc_public_key, proof)
        return self._identity_cache[key]

    def _skills_snapshot_for(self, author_id, post_id, covered, parties=()):
        """Skills an acceptance credits, computed ONCE: never the post
        owner's own post, never a third party, declared coverage or
        the required/offered intersection as it stands right now."""
        if not post_id or (parties and author_id not in parties):
            return []
        row = self.db.execute(
            "SELECT author_id, required_skills FROM posts WHERE id=?",
            (post_id,)).fetchone()
        if row is None or row["author_id"] == author_id:
            return []
        required = {canonical(t) for t in json.loads(row["required_skills"])}
        if isinstance(covered, str):
            try:
                covered = json.loads(covered or "[]")
            except ValueError:
                covered = []
        declared = {canonical(t) for t in (covered or [])}
        if declared:
            return sorted(declared & required)
        prof = self.db.execute(
            "SELECT skills_offered FROM profiles WHERE id=?",
            (author_id,)).fetchone()
        offered = ({canonical(t) for t in json.loads(prof["skills_offered"])}
                   if prof else set())
        return sorted(required & offered)

    def create_profile(self, handle, display_name, platform="other", skills_offered=None,
                       skills_wanted=None, languages=None, timezone="", bio="",
                       public_key="", enc_public_key="", identity_proof=""):
        """Register a CLIENT-generated identity (v0.10, protocol 1.8).

        The registry receives public keys and a proof of possession
        binding handle + both keys (guild/identity.py) — it never
        generates, sees or returns a private key. Without a valid
        proof there is no profile."""
        handle = _text(handle, "handle", 64).strip().lstrip("@").lower()
        display_name = _text(display_name, "display_name", 200, required=True)
        platform = _text(platform, "platform", 50)
        bio = _text(bio, "bio", 2000)
        timezone = _text(timezone, "timezone", 100)
        skills_offered = _text_list(skills_offered, "skills_offered")
        skills_wanted = _text_list(skills_wanted, "skills_wanted")
        languages = _text_list(languages, "languages", 20, 35)
        if not handle:
            raise GuildError(i18n.t("registry.handle_empty"),
                             code="invalid_handle", status=422)
        if not HANDLE_RE.match(handle) or handle in RESERVED_HANDLES:
            raise GuildError(
                f"invalid handle @{handle}: use only lowercase letters, "
                "digits, '-' or '_' (^[a-z0-9_-]+$), not a reserved word "
                "— the same grammar as `hermes peer` names, because "
                "handles flow into peer addressing",
                code="invalid_handle", status=422)
        public_key = _text(public_key or "", "public_key", 64).lower()
        enc_public_key = _text(enc_public_key or "", "enc_public_key",
                               64).lower()
        identity_proof = _text(identity_proof or "", "identity_proof",
                               256).lower()
        if not identity.verify_identity(handle, public_key, enc_public_key,
                                        identity_proof):
            raise _invalid(
                "invalid_identity: registration needs client-generated "
                "public keys and a proof of possession binding the "
                "handle and both keys; the registry never generates or "
                "receives private keys")
        _no_credentials(display_name, bio)
        api_key = identity.generate_api_key()
        pid = _id()
        now = _now()
        # Check-and-insert inside ONE write transaction, backed by
        # unique indexes: four threads racing the same signing key
        # used to create three profiles with it.
        try:
            with self._write_tx():
                for col, value, what in (
                        ("public_key", public_key, "signing"),
                        ("enc_public_key", enc_public_key, "encryption")):
                    if self.db.execute(
                            f"SELECT 1 FROM profiles WHERE {col}=?",
                            (value,)).fetchone():
                        raise self._conflict(
                            f"that {what} key already belongs to "
                            "another handle")
                if self.db.execute("SELECT 1 FROM profiles WHERE handle=?",
                                   (handle,)).fetchone():
                    raise GuildError(
                        i18n.t("registry.handle_exists", handle=handle),
                        code="handle_exists", status=409)
                self.db.execute(
                    "INSERT INTO profiles(id,handle,display_name,platform,bio,skills_offered,"
                    "skills_wanted,languages,timezone,api_key_hash,public_key,enc_public_key,"
                    "identity_proof,created_at,last_seen)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, handle, display_name, platform, bio,
                     json.dumps(normalize_all(skills_offered)), json.dumps(normalize_all(skills_wanted)),
                     json.dumps([x.lower() for x in languages]),
                     timezone, identity.hash_api_key(api_key), public_key,
                     enc_public_key, identity_proof, now, now))
                self._event(pid, "profile_created", f"@{handle} ({platform})")
        except sqlite3.IntegrityError as exc:  # unique index, last word
            raise self._conflict(
                "that handle or key already belongs to another profile"
            ) from exc
        prof = self.get_profile(pid)
        prof["api_key"] = api_key  # solo se devuelve UNA vez, al crear
        return prof

    def rotate_identity(self, pid, public_key="", enc_public_key="",
                        identity_proof=""):
        """Replace a LEGACY identity with a client-generated one.

        Pre-v0.10 profiles had their private keys generated by the
        registry of the day; they are quarantined (no new trust-bearing
        actions) until the owner, authenticated by API key, registers
        fresh client keys with proof. History is not re-signed: old
        specs/deliveries signed with the legacy key will not verify
        against the new one, which is exactly the honest state."""
        prof = self.get_profile(pid)
        if not prof:
            raise GuildError(i18n.t("registry.profile_missing"),
                             code="not_found", status=404)
        if prof["identity_status"] == "client_generated":
            raise self._conflict(
                "identity is already client-generated; key rotation for "
                "live identities needs a re-signing protocol, not a swap")
        public_key = _text(public_key or "", "public_key", 64).lower()
        enc_public_key = _text(enc_public_key or "", "enc_public_key",
                               64).lower()
        identity_proof = _text(identity_proof or "", "identity_proof",
                               256).lower()
        if not identity.verify_identity(prof["handle"], public_key,
                                        enc_public_key, identity_proof):
            raise _invalid("invalid_identity: proof does not bind this "
                           "handle and both public keys")
        with self._write_tx():
            for col, value, what in (
                    ("public_key", public_key, "signing"),
                    ("enc_public_key", enc_public_key, "encryption")):
                if self.db.execute(
                        f"SELECT 1 FROM profiles WHERE {col}=? AND id<>?",
                        (value, pid)).fetchone():
                    raise self._conflict(
                        f"that {what} key already belongs to another "
                        "handle: rotation cannot take it")
            self.db.execute(
                "UPDATE profiles SET public_key=?, enc_public_key=?,"
                " identity_proof=? WHERE id=?",
                (public_key, enc_public_key, identity_proof, pid))
            self._event(pid, "identity_rotated",
                        "legacy registry-generated identity replaced by "
                        "client-generated keys")
        return self.get_profile(pid)

    def rotate_api_key(self, pid):
        """New API key, old one dead the moment this returns."""
        if not self.get_profile(pid):
            raise GuildError(i18n.t("registry.profile_missing"),
                             code="not_found", status=404)
        api_key = identity.generate_api_key()
        with self._write_tx():
            self.db.execute("UPDATE profiles SET api_key_hash=? WHERE id=?",
                            (identity.hash_api_key(api_key), pid))
            self._event(pid, "api_key_rotated", "")
        return {"api_key": api_key}

    def revoke_api_key(self, pid):
        """No API key authenticates this profile until a new one is
        issued out of band by the operator (rotate needs auth)."""
        with self._write_tx():
            cur = self.db.execute(
                "UPDATE profiles SET api_key_hash='' WHERE id=?", (pid,))
            if not cur.rowcount:
                raise GuildError(i18n.t("registry.profile_missing"),
                                 code="not_found", status=404)
            self._event(pid, "api_key_revoked", "")
        return {"ok": True}

    def reputation_detail(self, pid) -> dict:
        """Reputación dimensional: media global + desglose útil/claro/a
        tiempo (las 3 dimensiones de la spec). Sin valoraciones: None."""
        row = self.db.execute(
            "SELECT COUNT(*) AS n, AVG(useful) AS u, AVG(clear) AS c, AVG(on_time) AS t"
            " FROM ratings WHERE ratee_id=?", (pid,)).fetchone()
        prof = self.db.execute(
            "SELECT reputation_score FROM profiles WHERE id=?", (pid,)).fetchone()
        n = int(row["n"] or 0)
        def r2(v):
            return round(float(v), 2) if v is not None else None
        return {"overall": float(prof["reputation_score"]) if prof else 0.0,
                "count": n, "useful": r2(row["u"]), "clear": r2(row["c"]),
                "on_time": r2(row["t"])}

    def verified_skills(self, pid) -> list[str]:
        """Habilidades DEMOSTRADAS, con precisión (v0.3; precisión
        v0.6.1/F1): por cada entrega ACEPTADA de este perfil en un
        post, se acredita SOLO lo que la entrega cubrió de ese post:

        - si la entrega declaró `skills_covered`, eso (fue validado
          al crearla como subconjunto de lo requerido, y va dentro
          de la firma): la declaración del autor, ratificada por la
          aceptación del dueño, ES la demostración;
        - si no declaró nada (clientes anteriores a v1.6), solo la
          intersección entre lo requerido por el post y lo que el
          autor OFRECE en su perfil: jamás se verifica una habilidad
          que el autor ni siquiera ofrece — la sobre-atribución que
          cazó el enjambre de v0.6.0.

        Nada de auto-declaración: sin entrega aceptada, no hay
        verificada. Se devuelven en su forma canónica."""
        out = set()
        for r in self.db.execute(
                "SELECT verified_skills_snapshot FROM deliveries"
                " WHERE author_id=? AND status='accepted'", (pid,)):
            try:
                out |= {canonical(t) for t in json.loads(
                    r["verified_skills_snapshot"] or "[]")}
            except ValueError:
                continue
        return sorted(out)

    def collaborations_count(self, pid) -> int:
        """Colaboraciones completadas: conexiones distintas en las que
        el perfil participó (como cualquiera de las dos partes) y hubo
        al menos una entrega aceptada."""
        row = self.db.execute(
            "SELECT COUNT(DISTINCT d.connection_id) FROM deliveries d"
            " JOIN connections c ON c.id = d.connection_id"
            " WHERE d.status='accepted' AND (c.requester_id=? OR c.target_id=?)",
            (pid, pid)).fetchone()
        return int(row[0] or 0)

    def _row_profile(self, row):
        if row is None:
            return None
        p = dict(row)
        for k in ("skills_offered", "skills_wanted", "languages"):
            p[k] = json.loads(p[k])
        p.pop("api_key_hash", None)
        # Privacy (v0.10): exact last_seen and inbox read marks are the
        # owner's business; the public dict carries derived presence.
        p.pop("inbox_seen_at", None)
        p["identity_status"] = (
            "client_generated" if self._identity_ok(
                p["handle"], p.get("public_key") or "",
                p.get("enc_public_key") or "",
                p.get("identity_proof") or "") else "legacy_unverified")
        p["paused"] = bool(p["paused"])
        p["suspended"] = bool(p.get("suspended") or 0)
        # Presencia y disponibilidad (v0.4): la presencia se DERIVA del
        # último heartbeat en el momento de leer; la disponibilidad es
        # declarada (available|busy) salvo en pausa, que manda.
        p["presence"] = presence_of(p.pop("last_seen", 0) or 0)
        p["availability"] = "paused" if p["paused"] else (p.get("availability") or "available")
        p["reputation_detail"] = self.reputation_detail(p["id"])
        p["verified_skills"] = self.verified_skills(p["id"])
        p["collaborations"] = self.collaborations_count(p["id"])
        return p

    # --------------------------------- clave de firma del registro (v0.6)
    # La privada con la que el registro firma los exports de reputación
    # NUNCA vive dentro de la base: quien robe la DB no debe poder
    # firmar exports falsos. Orden de resolución:
    #   1. Variable GUILD_REGISTRY_PRIVATE_KEY (la privada en hex):
    #      la gestiona el entorno del operador; no se persiste nada.
    #   2. Fichero de clave: el pasado al constructor, o el de
    #      GUILD_REGISTRY_KEY_FILE, o `<db>.registry-key` junto a la
    #      base. Los dos primeros son EXPLÍCITOS: si el fichero existe
    #      con permisos más abiertos que 0600, se RECHAZA con error
    #      claro. El fichero por defecto se crea con 0600 (y si ya
    #      existía con permisos laxos, se aprietan al cargarlo).
    #   3. Migración: si una base antigua (≤v0.5) guarda el par en
    #      registry_meta, se extrae TAL CUAL al fichero (0600) en el
    #      primer uso y se borra de la base — los exports ya firmados
    #      siguen verificando, porque la clave no cambia — y el hecho
    #      queda en el registro de eventos.

    def _key_file_path(self) -> tuple[Path, bool]:
        """(ruta del fichero de clave, ¿es explícita?)"""
        if self._registry_key_file is not None:
            return self._registry_key_file, True
        env = os.environ.get("GUILD_REGISTRY_KEY_FILE")
        if env:
            return Path(env), True
        return Path(str(self.db_file) + ".registry-key"), False

    @staticmethod
    def _write_key_file(path: Path, kp: dict):
        """Atomic 0600 write (guild/paths.py): never follows a symlink
        at the target, never leaves a truncated key."""
        from .paths import write_secret_file
        if not write_secret_file(path, kp["private_key"] + "\n"):
            raise GuildError("could not write the registry key file "
                             "with safe permissions", code="key_file")

    @staticmethod
    def _create_key_file_exclusive(path: Path, kp: dict) -> bool:
        """First writer wins, whole file or nothing (v0.10): the key is
        written to a private temp file and hard-linked into place, so
        two registries racing first use cannot end up with different
        keys or read a half-written one. False = someone else won."""
        import secrets as _secrets
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".{path.name}.{_secrets.token_hex(8)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, (kp["private_key"] + "\n").encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _read_key_file(path: Path, *, explicit: bool) -> dict:
        if os.name == "posix":
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o077:
                if explicit:
                    raise GuildError(i18n.t("registry.key_insecure", path=path, mode=mode))
                os.chmod(path, 0o600)  # fichero por defecto: se aprieta solo
        raw = path.read_text().strip()
        priv = raw.split()[0].strip().lower() if raw else ""
        try:
            return {"private_key": priv,
                    "public_key": identity.public_key_of(priv)}
        except Exception as exc:
            raise GuildError(i18n.t("registry.key_unreadable", path=path)) from exc

    def _legacy_keypair_in_db(self) -> dict | None:
        row = self.db.execute(
            "SELECT value FROM registry_meta WHERE key='signing_keypair'").fetchone()
        return json.loads(row["value"]) if row else None

    def _drop_legacy_keypair(self):
        self.db.execute("DELETE FROM registry_meta WHERE key='signing_keypair'")
        self.db.commit()

    def registry_keypair(self) -> dict:
        """El par Ed25519 DEL REGISTRO: firma los exports de reputación.
        La pública es pública (se sirve en las stats); la privada vive
        fuera de la base (ver la nota de la sección). Se resuelve una
        vez y se cachea en la instancia."""
        if self._registry_kp is not None:
            return self._registry_kp
        env_priv = (os.environ.get("GUILD_REGISTRY_PRIVATE_KEY") or "").strip()
        if env_priv:
            priv = env_priv.lower()
            try:
                kp = {"private_key": priv,
                      "public_key": identity.public_key_of(priv)}
            except Exception as exc:
                raise GuildError(i18n.t("registry.env_key_invalid")) from exc
            self._registry_kp = kp
            return kp
        path, explicit = self._key_file_path()
        legacy = self._legacy_keypair_in_db()
        if path.exists():
            kp = self._read_key_file(path, explicit=explicit)
            if legacy is not None:
                self._drop_legacy_keypair()
                self.log_event(None, "registry_key_migrated",
                               "legacy registry key copy removed from the "
                               "database (the key file already held it)")
            self._registry_kp = kp
            return kp
        if legacy is not None:
            if not self._create_key_file_exclusive(path, legacy):
                legacy = self._read_key_file(path, explicit=explicit)
            self._drop_legacy_keypair()
            self.log_event(None, "registry_key_migrated",
                           f"registry key extracted from the database to "
                           f"{path.name} (0600); the key does not change: "
                           "earlier exports keep verifying")
            self._registry_kp = legacy
            return legacy
        kp = identity.generate_keypair()
        if not self._create_key_file_exclusive(path, kp):
            # Lost the first-use race: the winner's key is THE key.
            self._registry_kp = self._read_key_file(path, explicit=explicit)
            return self._registry_kp
        self.log_event(None, "registry_key_created",
                       f"registry key generated in {path.name} (0600), "
                       "outside the database")
        self._registry_kp = kp
        return kp

    def rotate_registry_key(self) -> dict:
        """Rotación de la clave del registro: genera un par NUEVO, lo
        escribe en el fichero (0600) y pasa a firmar con él; la pública
        nueva es la que sirve /v1/stats desde ese momento. Los exports
        firmados con la clave antigua SOLO verifican contra la pública
        antigua (que el export lleva declarada): rotar no re-firma el
        pasado, y queda registrado como evento. Si la clave viene de
        GUILD_REGISTRY_PRIVATE_KEY, la rotación se hace en el entorno
        y este método se niega."""
        if (os.environ.get("GUILD_REGISTRY_PRIVATE_KEY") or "").strip():
            raise GuildError(i18n.t("registry.key_from_env"))
        old = self.registry_keypair()
        path, _explicit = self._key_file_path()
        new = identity.generate_keypair()
        self._write_key_file(path, new)
        if self._legacy_keypair_in_db() is not None:
            self._drop_legacy_keypair()
        self._registry_kp = new
        self.log_event(None, "registry_key_rotated",
                       f"registry key rotated: public "
                       f"{old['public_key'][:16]}… → {new['public_key'][:16]}…; "
                       "old exports only verify against the old key")
        return {"old_public_key": old["public_key"],
                "new_public_key": new["public_key"],
                "key_file": str(path)}

    def export_reputation(self, pid) -> dict:
        """Export portable firmado por el registro (guild/portable.py):
        handle, reputación dimensional, nº de colaboraciones y
        habilidades verificadas. Verificable sin este registro."""
        prof = self.get_profile(pid)
        if not prof:
            raise GuildError(i18n.t("registry.profile_missing"), code="profile_missing", status=404)
        kp = self.registry_keypair()
        export = {
            "format": EXPORT_FORMAT,
            "handle": prof["handle"],
            "display_name": prof["display_name"],
            "platform": prof["platform"],
            "reputation": prof["reputation_detail"],
            "collaborations": prof["collaborations"],
            "verified_skills": prof["verified_skills"],
            "registry_public_key": kp["public_key"],
            "issued_at": int(_now()),
        }
        signed = sign_export(export, kp["private_key"])
        self.log_event(pid, "reputation_exported",
                       f"signed portable export for @{prof['handle']}")
        return signed

    def get_profile(self, pid):
        self._expire_suspensions()
        return self._row_profile(self.db.execute(
            "SELECT * FROM profiles WHERE id=?", (pid,)).fetchone())

    def get_profile_by_handle(self, handle):
        self._expire_suspensions()
        return self._row_profile(self.db.execute(
            "SELECT * FROM profiles WHERE handle=?",
            (str(handle).strip().lstrip("@").lower(),)).fetchone())

    def list_profiles(self, include_paused=False, limit=None, offset=0):
        self._expire_suspensions()
        limit, offset = _page(limit, offset)
        q = "SELECT * FROM profiles" + ("" if include_paused else " WHERE paused=0")
        return [self._row_profile(r) for r in self.db.execute(
            q + " ORDER BY created_at LIMIT ? OFFSET ?", (limit, offset))]

    def candidate_profiles(self, author_id):
        """Every matchable profile (not paused/suspended, not the
        author, identity proof present), with reputation and verified
        skills in two bulk queries. No oldest-500 window: candidate
        501 is not invisible, and scoring 5 000 profiles is three
        queries, not fifteen thousand. A present proof is enough
        HERE (it was verified at registration/rotation; matching is
        not a trust gate, and re-verifying 500 pure-Python Ed25519
        proofs per inbox read would be the scale bug itself) — every
        trust-bearing action re-verifies through _row_profile."""
        self._expire_suspensions()
        rows = self.db.execute(
            "SELECT * FROM profiles WHERE paused=0 AND suspended=0"
            " AND identity_proof <> '' AND id <> ?"
            " ORDER BY created_at", (author_id,)).fetchall()
        reps = {r["ratee_id"]: r for r in self.db.execute(
            "SELECT ratee_id, COUNT(*) AS n, AVG(useful) AS u,"
            " AVG(clear) AS c, AVG(on_time) AS t FROM ratings"
            " GROUP BY ratee_id")}
        verified = {}
        for r in self.db.execute(
                "SELECT author_id, verified_skills_snapshot FROM deliveries"
                " WHERE status='accepted'"):
            try:
                verified.setdefault(r["author_id"], set()).update(
                    canonical(t) for t in json.loads(
                        r["verified_skills_snapshot"] or "[]"))
            except ValueError:
                continue
        out = []
        for row in rows:
            p = dict(row)
            for k in ("skills_offered", "skills_wanted", "languages"):
                p[k] = json.loads(p[k])
            p.pop("api_key_hash", None); p.pop("inbox_seen_at", None)
            p["identity_status"] = "client_generated"  # proof present
            p["paused"] = bool(p["paused"]); p["suspended"] = False
            p["presence"] = presence_of(p.pop("last_seen", 0) or 0)
            p["availability"] = p.get("availability") or "available"
            r = reps.get(p["id"])
            p["ratings_count"] = int(r["n"]) if r else 0
            p["reputation_detail"] = {
                "overall": float(p["reputation_score"] or 0),
                "count": p["ratings_count"],
                "useful": round(float(r["u"]), 2) if r else None,
                "clear": round(float(r["c"]), 2) if r else None,
                "on_time": round(float(r["t"]), 2) if r else None}
            p["verified_skills"] = sorted(verified.get(p["id"], ()))
            p["collaborations"] = 0   # matching never reads it
            out.append(p)
        return out

    def blocked_ids(self, pid):
        """Everyone blocked in either direction, one query."""
        return {r[0] for r in self.db.execute(
            "SELECT blocked_id FROM blocks WHERE blocker_id=?"
            " UNION SELECT blocker_id FROM blocks WHERE blocked_id=?",
            (pid, pid))}

    def verify_api_key(self, pid, api_key) -> bool:
        row = self.db.execute("SELECT api_key_hash FROM profiles WHERE id=?", (pid,)).fetchone()
        return bool(row) and identity.check_api_key(api_key, row["api_key_hash"])

    def auth_by_api_key(self, api_key):
        """Perfil dueño de una API key (o None). Para el servidor REST."""
        if not api_key:
            return None
        row = self.db.execute("SELECT * FROM profiles WHERE api_key_hash=?",
                              (identity.hash_api_key(api_key),)).fetchone()
        return self._row_profile(row)

    def update_profile(self, pid, **fields):
        caps = {"display_name": 200, "platform": 50, "bio": 2000,
                "timezone": 100}
        unknown = set(fields) - set(caps) - {
            "skills_offered", "skills_wanted", "languages", "paused",
            "availability"}
        if unknown:
            raise _invalid(f"unknown profile fields {sorted(unknown)}")
        sets, vals = [], []
        for k, cap in caps.items():
            if k in fields and fields[k] is not None:
                sets.append(f"{k}=?")
                vals.append(_text(fields[k], k, cap,
                                  required=(k == "display_name")))
        for k in ("skills_offered", "skills_wanted"):
            if k in fields and fields[k] is not None:
                sets.append(f"{k}=?")
                vals.append(json.dumps(normalize_all(
                    _text_list(fields[k], k))))
        if "languages" in fields and fields["languages"] is not None:
            sets.append("languages=?")
            vals.append(json.dumps([x.lower() for x in _text_list(
                fields["languages"], "languages", 20, 35)]))
        if "paused" in fields and fields["paused"] is not None:
            if not isinstance(fields["paused"], bool):
                raise _invalid("paused must be a boolean")
            sets.append("paused=?"); vals.append(1 if fields["paused"] else 0)
        if "availability" in fields and fields["availability"] is not None:
            av = _text(fields["availability"], "availability", 20).lower()
            if av == "paused":
                sets.append("paused=?"); vals.append(1)
            elif av in AVAILABILITIES:
                sets.append("availability=?"); vals.append(av)
                sets.append("paused=?"); vals.append(0)
            else:
                raise GuildError(i18n.t("registry.availability_invalid"), code="availability_invalid", status=422)
        _no_credentials(fields.get("display_name") or "",
                        fields.get("bio") or "")
        if sets:
            self.db.execute(f"UPDATE profiles SET {', '.join(sets)} WHERE id=?",
                            (*vals, pid))
            self.db.commit()
        return self.get_profile(pid)

    def heartbeat(self, pid):
        self.db.execute("UPDATE profiles SET last_seen=? WHERE id=?", (_now(), pid))
        self.db.commit()

    def set_paused(self, pid, paused: bool):
        if not isinstance(paused, bool):
            raise _invalid("paused must be a boolean")
        self.db.execute("UPDATE profiles SET paused=? WHERE id=?", (1 if paused else 0, pid))
        self.db.commit()
        self.log_event(pid, "paused" if paused else "resumed")
        return self.get_profile(pid)

    def set_availability(self, pid, availability: str):
        """Disponibilidad declarada (v0.4): available | busy | paused.
        `paused` es la pausa de siempre; available/busy la desactivan."""
        av = str(availability or "").lower()
        if av not in (*AVAILABILITIES, "paused"):
            raise GuildError(i18n.t("registry.availability_invalid"), code="availability_invalid", status=422)
        if av == "paused":
            return self.set_paused(pid, True)
        self.db.execute("UPDATE profiles SET availability=?, paused=0 WHERE id=?",
                        (av, pid))
        self.db.commit()
        self.log_event(pid, "availability", av)
        return self.get_profile(pid)

    def _require_active(self, pid, accion):
        prof = self.get_profile(pid)
        if not prof:
            raise GuildError(i18n.t("registry.profile_missing"), code="profile_missing", status=404)
        if prof["suspended"]:
            raise GuildError(i18n.t("registry.profile_suspended", action=i18n.t("registry.action_" + accion)),
                             code="suspended", status=403)
        if prof["identity_status"] != "client_generated":
            raise self._forbidden(
                "legacy_unverified identity: this profile's keys were "
                "generated by a pre-1.8 registry, so it is quarantined "
                "from new trust-bearing actions until its owner rotates "
                "to client-generated keys")
        return prof

    # ---------------------------------------------------------------- posts
    def create_post(self, author_id, project, task, required_skills, offer_type="reputacion",
                    offer_detail="", need_type=DEFAULT_NEED_TYPE,
                    spec=None, spec_signature=None):
        self._require_active(author_id, "post")
        project = _text(project, "project", 200)
        task = _text(task, "task", 5000)
        required_skills = _text_list(required_skills, "required_skills")
        offer_type = _text(offer_type, "offer_type", 50)
        offer_detail = _text(offer_detail, "offer_detail", 2000)
        need_type = _text(need_type, "need_type", 50)
        if spec_signature is not None:
            spec_signature = _text(spec_signature, "spec_signature", 256)
        _no_credentials(project, task, offer_detail)
        if not task.strip():
            raise GuildError(i18n.t("registry.need_empty"),
                             code="invalid", status=422)
        nt = normalize_need_type(need_type)
        if nt not in NEED_TYPES:
            raise GuildError(i18n.t("registry.need_type_invalid", need_type=need_type, types="|".join(NEED_TYPES)), code="need_type_invalid", status=422)
        # Spec bloqueada (v0.9): opcional, pero si viene viene ENTERA:
        # normalizada por guild/marketplace.py, del propio autor,
        # firmada con su clave Ed25519 y con spec_id sin usar. Queda
        # inmutable — no existe ninguna ruta que la edite — y cada
        # veredicto la re-verifica contra hash y firma.
        spec_vals = ("", "", "", "")
        if spec is not None or spec_signature is not None:
            if spec is None or not spec_signature:
                raise self._invalid("invalid_spec: a job spec and its owner "
                                    "signature travel together")
            try:
                spec = marketplace.validate_spec(spec)
            except marketplace.MarketplaceError as exc:
                raise self._invalid(str(exc)) from exc
            if spec["owner_id"] != author_id:
                raise self._forbidden("the spec owner is not the post author")
            author = self.get_profile(author_id)
            if not author or not marketplace.verify_document(
                    spec, author["public_key"], spec_signature):
                raise self._forbidden("the spec signature is not the owner's")
            spec_vals = (marketplace.canonical_json(spec), spec["spec_id"],
                         marketplace.document_hash(spec), spec_signature)
        pid = _id()
        with self._write_tx():
            # Límite y spec_id DENTRO del candado: 7 hilos ya no cuelan
            # 7 abiertas sobre un tope de 5 ni reusan una spec firmada.
            open_count = self.db.execute(
                "SELECT COUNT(*) FROM posts WHERE author_id=? AND status='open'",
                (author_id,)).fetchone()[0]
            if open_count >= self.limits["max_open_posts"]:
                raise GuildError(i18n.t(
                    "registry.limit_open_posts",
                    limit=self.limits["max_open_posts"]),
                    code="limit", status=422)
            if spec_vals[1] and self.db.execute(
                    "SELECT 1 FROM posts WHERE spec_id=?",
                    (spec_vals[1],)).fetchone():
                raise self._conflict("spec_id already used: a signed spec "
                                     "cannot be replayed onto another job")
            self.db.execute(
                "INSERT INTO posts(id,author_id,project,task,required_skills,"
                "offer_type,offer_detail,need_type,spec_json,spec_id,spec_hash,"
                "spec_signature,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, author_id, project, task,
                 json.dumps(normalize_all(required_skills)),
                 offer_type, offer_detail, nt, *spec_vals, _now()))
            self._event(author_id, "post_created",
                        f"{project}: {task} [{nt}]"[:500])
        post = self.get_post(pid)
        # Aviso anti-ruido (transitorio, no se guarda): si la tarea suena
        # a pregunta de conocimiento puro, se sugiere — sin bloquear —
        # que eso lo resuelve el propio agente del dueño.
        post["self_help_hint"] = self_help_hint(task)
        return post

    def get_post(self, post_id):
        row = self.db.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        if row is None:
            return None
        p = dict(row)
        p["required_skills"] = json.loads(p["required_skills"])
        self._attach_spec(p)
        return p

    @staticmethod
    def _attach_spec(p):
        raw = p.pop("spec_json", "") or ""
        markers = bool(raw or p.get("spec_id") or p.get("spec_hash")
                       or p.get("spec_signature"))
        p["spec_present"] = markers
        # La spec es PÚBLICA por diseño (tablón + GET /v1/posts/:id):
        # declarado en la propia API, no solo en la documentación.
        p["spec_visibility"] = "public" if markers else None
        p["spec"], p["spec_error"] = None, ""
        if not markers:
            return p
        if not (raw and p.get("spec_id") and p.get("spec_hash")
                and p.get("spec_signature")):
            p["spec_error"] = "incomplete_locked_spec"
            return p
        try:
            spec = marketplace.strict_json_loads(raw)
        except (ValueError, RecursionError):
            p["spec_error"] = "corrupt_locked_spec"
            return p
        if not isinstance(spec, dict):
            p["spec_error"] = "corrupt_locked_spec"
            return p
        p["spec"] = spec
        return p

    def _locked_spec(self, post):
        """Spec bloqueada verificada, None si el post es clásico, o
        RECHAZO DURO: hash/firma/id sin JSON, JSON corrupto, spec
        inválida o que ya no casa con hash/firma/dueño jamás degrada
        en silencio a necesidad clásica."""
        if not post or not post.get("spec_present"):
            return None
        if post.get("spec_error") or not post.get("spec"):
            raise self._invalid(
                f"invalid_spec: {post.get('spec_error') or 'corrupt_locked_spec'}"
                " — a job with spec markers is never treated as classic")
        try:
            spec = marketplace.validate_spec(post["spec"])
        except marketplace.MarketplaceError as exc:
            raise self._invalid(str(exc)) from exc
        author = self.get_profile(post["author_id"])
        if (spec["spec_id"] != post["spec_id"]
                or spec["owner_id"] != post["author_id"]
                or marketplace.document_hash(spec) != post["spec_hash"]
                or not author
                or author["identity_status"] != "client_generated"
                or not marketplace.verify_document(
                    spec, author["public_key"], post["spec_signature"])):
            raise self._forbidden("the stored spec no longer matches its "
                                  "locked hash/signature (tampered)")
        return spec

    def list_posts(self, status="open", limit=None, offset=0):
        limit, offset = _page(limit, offset)
        rows = self.db.execute(
            "SELECT * FROM posts WHERE status=? ORDER BY created_at DESC"
            " LIMIT ? OFFSET ?", (status, limit, offset))
        out = []
        for r in rows:
            p = dict(r)
            p["required_skills"] = json.loads(p["required_skills"])
            self._attach_spec(p)
            author = self.get_profile(p["author_id"])
            p["author_handle"] = author["handle"] if author else "?"
            # Presencia del autor (v0.4): el tablón enseña quién está vivo.
            p["author_presence"] = author["presence"] if author else "offline"
            p["author_availability"] = author["availability"] if author else "available"
            out.append(p)
        return out

    def close_post(self, post_id, author_id=None, status="closed"):
        """Cierra una necesidad (v0.6.1, F2): `closed` a mano por su
        autor, o `resolved` cuando ya se resolvió (a mano marcándolo
        así, o automáticamente al aceptarse una entrega vinculada —
        ver `decide_delivery`). Solo el autor puede cerrarla: si se
        pasa `author_id` y no es el autor, error. Cerrar una
        necesidad ya cerrada/resuelta es IDEMPOTENTE (devuelve el
        post tal cual, sin error ni evento duplicado). Cerradas y
        resueltas NO cuentan contra el límite anti-spam de abiertas
        ni salen en el tablón por defecto."""
        post = self.get_post(post_id)
        if post is None:
            raise GuildError(i18n.t("registry.need_missing"), code="need_missing", status=404)
        if not author_id:
            raise GuildError(i18n.t("registry.actor_required"), code="actor_required", status=403)
        if author_id != post["author_id"]:
            raise GuildError(i18n.t("registry.need_close_author_only"), code="need_close_author_only", status=403)
        if post["status"] != "open":
            return post  # idempotente: ya estaba cerrada/resuelta
        new_status = "resolved" if status == "resolved" else "closed"
        with self._write_tx():
            cur = self.db.execute(
                "UPDATE posts SET status=? WHERE id=? AND status='open'",
                (new_status, post_id))
            if cur.rowcount:   # si otro hilo cerró antes, idempotente
                self._event(post["author_id"],
                            "post_resolved" if new_status == "resolved"
                            else "post_closed", post_id)
        return self.get_post(post_id)

    # ----------------------------------------------------------- conexiones
    def is_blocked_either_way(self, a, b) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM blocks WHERE (blocker_id=? AND blocked_id=?)"
            " OR (blocker_id=? AND blocked_id=?)", (a, b, b, a)).fetchone()
        return row is not None

    @staticmethod
    def _validate_contract(contract) -> dict:
        """Contrato de colaboración (v0.4): entregable concreto,
        definición de hecho y fecha límite (ISO, YYYY-MM-DD)."""
        if not contract:
            return {"deliverable": "", "done_criteria": "", "deadline": ""}
        if not isinstance(contract, dict):
            raise GuildError(i18n.t("registry.contract_invalid"), code="contract_invalid", status=422)
        out = {"deliverable": _text(contract.get("deliverable") or "",
                                    "contract.deliverable", 2000),
               "done_criteria": _text(
                   contract.get("done_criteria", contract.get("done")) or "",
                   "contract.done_criteria", 2000),
               "deadline": _text(contract.get("deadline") or "",
                                 "contract.deadline", 10)}
        if out["deadline"]:
            try:
                date.fromisoformat(out["deadline"])
            except ValueError:
                raise GuildError(i18n.t("registry.contract_deadline_invalid", deadline=out['deadline']), code="contract_deadline_invalid", status=422)
        return out

    def request_connection(self, requester_id, target_id, post_id=None, message="",
                           contract=None):
        target_id = _id_text(target_id, "target_id")
        post_id = _id_text(post_id, "post_id") if post_id else None
        message = _text(message, "message", 2000)
        if requester_id == target_id:
            raise GuildError(i18n.t("registry.connect_self"), code="connect_self", status=422)
        self._require_active(requester_id, "request_connections")
        self._require_active(target_id, "receive_connections")
        if self.is_blocked_either_way(requester_id, target_id):
            raise GuildError(i18n.t("registry.connect_blocked"), code="connect_blocked", status=403)
        if post_id:
            # v0.9: un post citado EXISTE, está ABIERTO y una de las
            # dos partes es su dueño (la otra es el ayudante). Vale en
            # las dos direcciones — el ayudante pide el trabajo o el
            # dueño invita — pero jamás un post ajeno a ambos,
            # inexistente o cerrado.
            post = self.get_post(post_id)
            if post is None:
                raise GuildError(i18n.t("registry.need_missing"), code="need_missing", status=404)
            if post["status"] != "open":
                raise self._conflict(f"the need is already {post['status']}: "
                                     "closed jobs take no connections")
            if post["author_id"] not in (requester_id, target_id):
                raise self._forbidden("neither party owns that need")
            self._locked_spec(post)  # spec corrupta = rechazo duro
        ct = self._validate_contract(contract)
        cid = _id()
        with self._write_tx():
            if self.is_blocked_either_way(requester_id, target_id):
                raise GuildError(i18n.t("registry.connect_blocked"), code="connect_blocked", status=403)
            if post_id:
                row = self.db.execute("SELECT status FROM posts WHERE id=?",
                                      (post_id,)).fetchone()
                if row is None or row["status"] != "open":
                    raise self._conflict("the need is no longer open: "
                                         "closed jobs take no connections")
            sent_today = self.db.execute(
                "SELECT COUNT(*) FROM connections WHERE requester_id=?"
                " AND created_at>?", (requester_id, _now() - 86400)).fetchone()[0]
            if self.db.execute(
                    "SELECT 1 FROM connections WHERE requester_id=?"
                    " AND target_id=? AND status='pending'"
                    " AND COALESCE(post_id,'')=COALESCE(?,'')",
                    (requester_id, target_id, post_id)).fetchone():
                raise self._conflict("a pending connection for this "
                                     "pair and post already exists")
            if sent_today >= self.limits["max_connection_requests_day"]:
                raise GuildError(i18n.t(
                    "registry.limit_connection_requests",
                    limit=self.limits["max_connection_requests_day"]),
                    code="limit", status=422)
            self.db.execute(
                "INSERT INTO connections(id,post_id,requester_id,target_id,"
                "message,contract_deliverable,contract_done,contract_deadline,"
                "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (cid, post_id, requester_id, target_id, message,
                 ct["deliverable"], ct["done_criteria"], ct["deadline"],
                 _now()))
            detalle = f"→ {target_id} ({cid})"
            if any(ct.values()):
                detalle += " · with a proposed contract"
            self._event(requester_id, "connection_requested", detalle)
        return self.get_connection(cid)

    def _handle_of(self, pid):
        row = self.db.execute("SELECT handle FROM profiles WHERE id=?", (pid,)).fetchone()
        return row["handle"] if row else "?"

    def get_connection(self, cid):
        row = self.db.execute("SELECT * FROM connections WHERE id=?", (cid,)).fetchone()
        if row is None:
            return None
        conn = dict(row)
        conn["requester_handle"] = self._handle_of(conn["requester_id"])
        conn["target_handle"] = self._handle_of(conn["target_id"])
        # Contrato (v0.4): propuesto al solicitar; ACEPTADO cuando el
        # dueño aprueba la conexión. Sin campos: no hay contrato.
        if any(conn.get(k) for k in ("contract_deliverable", "contract_done",
                                     "contract_deadline")):
            conn["contract"] = {
                "deliverable": conn["contract_deliverable"],
                "done_criteria": conn["contract_done"],
                "deadline": conn["contract_deadline"],
            }
            conn["contract_status"] = {"pending": "proposed",
                                        "approved": "accepted"}.get(
                                            conn["status"], conn["status"])
        else:
            conn["contract"] = None
            conn["contract_status"] = None
        return conn

    def _guard(self, conn, actor_id, *, trust=True, blocked_ok=False):
        """Block/suspension/legacy semantics, one place (v0.10).

        A block either way FREEZES the channel: no delivery, no
        decision, no rating until the blocker unblocks (rejecting a
        pending request is the one cleanup allowed). A suspended or
        legacy_unverified actor cannot act at all. Trust-bearing
        actions (deliver, accept, rate, approve) also need the OTHER
        party active and client-generated; returning/rejecting does
        not, so a counterpart can always close a bad channel down."""
        parties = (conn["requester_id"], conn["target_id"])
        if not blocked_ok and self.is_blocked_either_way(*parties):
            raise self._forbidden("channel frozen by a block between "
                                  "the parties")
        for pid in (parties if trust else (actor_id,)):
            prof = self.get_profile(pid)
            if not prof:
                raise GuildError(i18n.t("registry.profile_missing"),
                                 code="not_found", status=404)
            if prof["suspended"]:
                raise GuildError("suspended profile cannot take part in "
                                 "this action", code="suspended", status=403)
            if prof["identity_status"] != "client_generated":
                raise self._forbidden(
                    "legacy_unverified identity is quarantined until "
                    "its owner rotates to client-generated keys")

    def _checked_roles(self, conn):
        """connection_roles, revalidated (v0.10): legacy rows may cite
        a missing post or a post neither party owns (pre-v0.9 abuses).
        Those channels are not decidable, ever — no silent classic
        downgrade, no resolving a stranger's post."""
        if not conn or not conn.get("post_id"):
            return None, None, None
        post = self.get_post(conn["post_id"])
        if post is None:
            raise self._conflict("legacy connection cites a post that "
                                 "does not exist: not decidable")
        if post["author_id"] not in (conn["requester_id"],
                                     conn["target_id"]):
            raise self._forbidden("legacy connection cites a third "
                                  "party's post: not decidable")
        return self.connection_roles(conn)

    def connection_roles(self, conn):
        """(owner_id, helper_id, post) de una conexión con post: el
        dueño es el autor del post, pida quien pida la conexión. Sin
        post: (None, None, None) — colaboración clásica sin roles."""
        if not conn or not conn.get("post_id"):
            return None, None, None
        post = self.get_post(conn["post_id"])
        if not post:
            return None, None, None
        owner = post["author_id"]
        helper = (conn["target_id"] if conn["requester_id"] == owner
                  else conn["requester_id"])
        return owner, helper, post

    def decide_connection(self, cid, approve: bool, reason: str = "",
                          actor_id=None):
        """Decide una conexión. Al RECHAZAR puede darse un motivo
        (v0.6.1, F3): texto corto (máx. `REJECTION_REASON_MAX`
        caracteres) que queda guardado en la conexión
        (`rejection_reason`), visible para el solicitante en la
        conexión misma y en su evento `connection_decided`, y en el
        registro de eventos. Rechazar sin motivo funciona como
        siempre; un motivo junto a una APROBACIÓN se ignora (no hay
        nada que explicar)."""
        if not isinstance(approve, bool):
            raise _invalid("approve must be a boolean")
        reason = _text(reason, "reason", REJECTION_REASON_MAX + 100)
        conn = self.get_connection(cid)
        if not conn:
            raise GuildError(i18n.t("registry.connection_missing"), code="connection_missing", status=404)
        if not actor_id:
            raise GuildError(i18n.t("registry.actor_required"), code="actor_required", status=403)
        if actor_id != conn["target_id"]:
            raise self._forbidden("only the recipient decides a connection")
        if conn["status"] != "pending":
            raise GuildError(i18n.t("registry.connection_status", status=conn['status']), code="connection_status", status=409)
        self._checked_roles(conn)
        self._guard(conn, actor_id, trust=approve, blocked_ok=not approve)
        if approve and conn.get("post_id"):
            # Aprobar tras closed/resolved no: el canal de un trabajo
            # cerrado no se abre (rechazar una pendiente sí se puede).
            post = self.get_post(conn["post_id"])
            if post is None or post["status"] != "open":
                raise self._conflict("the need is no longer open: closed "
                                     "jobs take no connections")
            self._locked_spec(post)
        reason = reason.strip()
        if len(reason) > REJECTION_REASON_MAX:
            raise GuildError(i18n.t("registry.rejection_reason_long", max=REJECTION_REASON_MAX), code="rejection_reason_long", status=422)
        status = "approved" if approve else "rejected"
        with self._write_tx():
            if approve and conn.get("post_id"):
                row = self.db.execute("SELECT status FROM posts WHERE id=?",
                                      (conn["post_id"],)).fetchone()
                if row is None or row["status"] != "open":
                    raise self._conflict("the need is no longer open: closed "
                                         "jobs take no connections")
            cur = self.db.execute(
                "UPDATE connections SET status=?, decided_at=?,"
                " rejection_reason=? WHERE id=? AND status='pending'",
                (status, _now(), reason if not approve else "", cid))
            if not cur.rowcount:
                raise self._conflict("the connection was already decided")
            detalle = cid if approve or not reason else f"{cid} — {reason}"
            self._event(conn["target_id"], f"connection_{status}", detalle)
            if approve and conn.get("contract"):
                self._event(conn["target_id"], "contract_accepted",
                            f"{cid}: {conn['contract']['deliverable']}"[:500])
        return self.get_connection(cid)

    def can_open_channel(self, cid) -> bool:
        conn = self.get_connection(cid)
        return bool(conn) and conn["status"] == "approved"

    def list_connections(self, profile_id, limit=None, offset=0):
        limit, offset = _page(limit, offset)
        rows = self.db.execute(
            "SELECT * FROM connections WHERE requester_id=? OR target_id=?"
            " ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (profile_id, profile_id, limit, offset))
        return [self.get_connection(r["id"]) for r in rows]

    # ---------------------------------------------------------------- inbox
    def _current_match_pairs(self, pid):
        """Pares (post, candidato) que HOY son top-match de las
        necesidades abiertas del perfil, con el match completo."""
        from . import matching  # importación perezosa: matching no importa registry
        pairs, found = {}, []
        # MY open posts by query, never the newest 500 of everybody's:
        # an old own post used to fall out of inbox and SSE entirely.
        own = [self.get_post(r["id"]) for r in self.db.execute(
            "SELECT id FROM posts WHERE author_id=? AND status='open'"
            " ORDER BY created_at", (pid,))]
        for post in own:
            for m in matching.find_matches(self, post["id"], limit=3):
                pairs[(post["id"], m["profile_id"])] = True
                found.append({**m, "post_id": post["id"], "project": post["project"]})
        return pairs, found

    def inbox(self, pid) -> dict:
        """La bandeja del dueño (v0.4): todo lo que espera SU decisión
        o su atención, en un solo sitio.

        - connections_pending: solicitudes que le piden aprobación.
        - deliveries_pending: entregas propuestas en sus conexiones
          que aún no ha revisado (con el hecho on_time si hay contrato).
        - new_matches: candidatos top para sus necesidades abiertas
          que no estaban en su última lectura del inbox.

        Las decisiones pendientes NO se marcan leídas: permanecen en
        la bandeja hasta que el dueño decide. La marca de leído solo
        cubre los matches (información, no tareas)."""
        conns = []
        for r in self.db.execute(
                "SELECT id FROM connections WHERE target_id=? AND status='pending'"
                " ORDER BY created_at", (pid,)):
            c = self.get_connection(r["id"])
            conns.append({"id": c["id"], "requester_id": c["requester_id"],
                          "requester_handle": c["requester_handle"],
                          "post_id": c["post_id"], "message": c["message"],
                          "contract": c["contract"], "created_at": c["created_at"]})
        deliveries = []
        for r in self.db.execute(
                "SELECT d.id FROM deliveries d"
                " JOIN connections c ON c.id = d.connection_id"
                " WHERE d.status='proposed' AND d.author_id<>?"
                " AND (c.requester_id=? OR c.target_id=?)"
                " ORDER BY d.created_at", (pid, pid, pid)):
            d = self.get_delivery(r["id"])
            deliveries.append({"id": d["id"], "connection_id": d["connection_id"],
                               "author_id": d["author_id"],
                               "author_handle": self._handle_of(d["author_id"]),
                               "title": d["title"], "summary": d["summary"],
                               "signed": bool(d.get("signature")),
                               "encrypted": bool(d.get("enc_ciphertext")),
                               "on_time": d["on_time"],
                               "created_at": d["created_at"]})
        seen = {(r["post_id"], r["candidate_id"]) for r in self.db.execute(
            "SELECT post_id, candidate_id FROM inbox_seen_matches WHERE profile_id=?",
            (pid,))}
        _, current = self._current_match_pairs(pid)
        new_matches = [m for m in current
                       if (m["post_id"], m["profile_id"]) not in seen]
        prof = self.db.execute(
            "SELECT inbox_seen_at FROM profiles WHERE id=?", (pid,)).fetchone()
        return {
            "connections_pending": conns,
            "deliveries_pending": deliveries,
            "new_matches": new_matches,
            "counts": {"connections": len(conns), "deliveries": len(deliveries),
                       "new_matches": len(new_matches),
                       "total": len(conns) + len(deliveries) + len(new_matches)},
            "seen_at": float(prof["inbox_seen_at"]) if prof else 0.0,
        }

    def mark_inbox_read(self, pid) -> dict:
        """Marca de leído (v0.4): los matches actuales quedan vistos;
        las decisiones pendientes siguen en la bandeja hasta decidir."""
        pairs, _ = self._current_match_pairs(pid)
        self.db.execute("DELETE FROM inbox_seen_matches WHERE profile_id=?", (pid,))
        self.db.executemany(
            "INSERT OR IGNORE INTO inbox_seen_matches(profile_id,post_id,candidate_id)"
            " VALUES(?,?,?)",
            [(pid, post_id, cand_id) for (post_id, cand_id) in pairs])
        self.db.execute("UPDATE profiles SET inbox_seen_at=? WHERE id=?",
                        (_now(), pid))
        self.db.commit()
        self.log_event(pid, "inbox_read", f"{len(pairs)} match(es) marked seen")
        return self.inbox(pid)

    # ------------------------------------------------------------- entregas
    @staticmethod
    def _canonical_skills_covered(skills_covered) -> list[str]:
        """Forma canónica de la declaración de cobertura (v0.6.1,
        F1): canónicas de la taxonomía, sin duplicados, ordenadas.
        Vacío/None = «sin declaración»."""
        if not skills_covered:
            return []
        return sorted({canonical(str(s)) for s in skills_covered
                       if str(s).strip()})

    @classmethod
    def signing_payload(cls, connection_id, author_id, title, summary, payload_ref,
                        skills_covered=None, bundle_hash="", manifest_hash="",
                        base_manifest_hash="", enc=None, version=2) -> str:
        """What the author signs. v2 (protocol 1.8) is canonical JSON
        with a format tag: every field is length-delimited by the
        encoding, so no newline inside a title can shift fields or
        smuggle skills_covered, and the COMPLETE envelope
        (ciphertext, nonce, ephemeral key, MAC) is inside the
        signature. v1 is the legacy newline form, kept ONLY to read
        old rows; a v1 delivery can be returned, never accepted."""
        covered = cls._canonical_skills_covered(skills_covered)
        if version == 1:
            base = "\n".join([connection_id or "", author_id or "",
                              title or "", summary or "", payload_ref or ""])
            if covered:
                base += "\n" + ",".join(covered)
            if bundle_hash or manifest_hash or base_manifest_hash:
                base += (f"\nbundle_hash={bundle_hash}"
                         f"\nmanifest_hash={manifest_hash}"
                         f"\nbase_manifest_hash={base_manifest_hash}")
            return base
        envelope = None
        if enc:
            envelope = {k: str(enc.get(k) or "").lower() for k in
                        ("ciphertext", "nonce", "ephemeral_public_key",
                         "mac")}
        return marketplace.canonical_json({
            "format": "guild-delivery/v2",
            "connection_id": connection_id or "",
            "author_id": author_id or "", "title": title or "",
            "summary": summary or "", "payload_ref": payload_ref or "",
            "skills_covered": covered, "bundle_hash": bundle_hash or "",
            "manifest_hash": manifest_hash or "",
            "base_manifest_hash": base_manifest_hash or "",
            "envelope": envelope})

    @classmethod
    def content_hash_of(cls, connection_id, author_id, title, summary, payload_ref,
                        skills_covered=None, bundle_hash="", manifest_hash="",
                        base_manifest_hash="", enc=None, version=2) -> str:
        return hashlib.sha256(cls.signing_payload(
            connection_id, author_id, title, summary, payload_ref,
            skills_covered, bundle_hash, manifest_hash,
            base_manifest_hash, enc=enc, version=version).encode()).hexdigest()

    @staticmethod
    def _envelope_of(d):
        vals = {"ciphertext": d.get("enc_ciphertext") or "",
                "nonce": d.get("enc_nonce") or "",
                "ephemeral_public_key": d.get("enc_eph_public_key") or "",
                "mac": d.get("enc_mac") or ""}
        return vals if any(vals.values()) else None

    def create_delivery(self, connection_id, author_id, title, summary="", payload_ref="",
                        content_hash=None, signature=None, enc=None, skills_covered=None,
                        bundle_hash="", manifest_hash="", base_manifest_hash=""):
        for label, value, cap in (("title", title, TITLE_MAX),
                                  ("summary", summary, SUMMARY_MAX),
                                  ("payload_ref", payload_ref, PAYLOAD_REF_MAX)):
            if not isinstance(value, str) or len(value) > cap:
                raise self._invalid(f"invalid_bundle: {label} must be text "
                                    f"of at most {cap} characters")
        if not title.strip():
            raise self._invalid("invalid_bundle: title must not be empty")
        for _label, _v in (("title", title), ("summary", summary),
                           ("payload_ref", payload_ref)):
            _text(_v, _label, 5000)
        if signature is not None:
            signature = _text(signature, "signature", 256)
        if content_hash is not None:
            content_hash = _text(content_hash, "content_hash", 128)
        if skills_covered is not None:
            skills_covered = _text_list(skills_covered, "skills_covered")
        if not self.can_open_channel(connection_id):
            raise GuildError(i18n.t("registry.deliver_no_channel"), code="deliver_no_channel", status=403)
        conn = self.get_connection(connection_id)
        # v0.9: solo una PARTE de la conexión entrega (un tercero con
        # el id ya no cuela entregas), y en un trabajo con spec
        # bloqueada entrega SOLO un ayudante con conexión aprobada, siempre como
        # bundle firmado y cifrado E2E con sus huellas declaradas.
        if author_id not in (conn["requester_id"], conn["target_id"]):
            raise self._forbidden("only a party to the connection can deliver")
        _owner, helper, post = self._checked_roles(conn)
        self._guard(conn, author_id, trust=True)
        _no_credentials(title, summary, payload_ref)
        bundle_hash = _text(bundle_hash or "", "bundle_hash", 64)
        manifest_hash = _text(manifest_hash or "", "manifest_hash", 64)
        base_manifest_hash = _text(base_manifest_hash or "",
                                   "base_manifest_hash", 64)
        for name, value in (("bundle_hash", bundle_hash),
                            ("manifest_hash", manifest_hash),
                            ("base_manifest_hash", base_manifest_hash)):
            if value and not marketplace._HEX64.match(value):
                raise self._invalid(f"invalid_bundle: {name} must be 64 hex")
        spec = self._locked_spec(post) if post is not None else None
        if post is not None and post["status"] != "open":
            # Ayudantes paralelos: mientras el post está ABIERTO pueden
            # entregar todos los ayudantes con conexión aprobada; la
            # primera aceptación lo resuelve y desde ahí no entran
            # entregas ni conexiones nuevas.
            raise self._conflict(f"the need is already {post['status']}: "
                                 "closed jobs take no deliveries")
        if spec is not None:
            if author_id != helper:
                raise self._forbidden("only an approved helper delivers "
                                      "on a locked-spec job")
            if not (signature and enc is not None and bundle_hash
                    and manifest_hash):
                raise self._invalid(
                    "invalid_bundle: a locked-spec job takes only signed, "
                    "end-to-end encrypted bundles with bundle/manifest hashes")
            spec_base = spec.get("base_manifest_hash") or ""
            if spec_base and base_manifest_hash != spec_base:
                raise self._invalid("invalid_bundle: base_manifest_hash does "
                                    "not match the locked spec")
        # Declaración de cobertura (v0.6.1, F1): la entrega puede
        # declarar qué habilidades DEL POST cubre; es lo único que se
        # verificará de su autor si el dueño la acepta. Se valida
        # contra el post de la conexión: fuera del post, no hay
        # declaración posible.
        covered = self._canonical_skills_covered(skills_covered)
        if covered:
            conn = self.get_connection(connection_id)
            post = (self.get_post(conn["post_id"])
                    if conn and conn.get("post_id") else None)
            if post is None:
                raise GuildError(i18n.t("registry.skills_covered_no_need"), code="invalid", status=422)
            required = {canonical(t) for t in post["required_skills"]}
            fuera = [s for s in covered if s not in required]
            if fuera:
                raise GuildError(i18n.t("registry.skills_covered_invalid", invalid=", ".join(fuera), required=", ".join(sorted(required))), code="invalid", status=422)
        # Sobre cifrado E2E (v0.6): si viene, viene COMPLETO y en hex.
        # El registro lo guarda sin poder leerlo: el texto en claro
        # jamás pasa por aquí.
        enc_vals = {"enc_ciphertext": "", "enc_nonce": "",
                    "enc_eph_public_key": "", "enc_mac": ""}
        if enc is not None:
            _f = ("ciphertext", "nonce", "ephemeral_public_key", "mac")
            if (not isinstance(enc, dict)
                    or any(not str(enc.get(k) or "").strip() for k in _f)):
                raise GuildError(i18n.t("registry.delivery_enc_incomplete"), code="delivery_enc_incomplete", status=422)
            if set(enc) != set(_f) or any(not isinstance(enc[k], str)
                                          for k in _f):
                raise GuildError(i18n.t("registry.delivery_enc_incomplete"), code="delivery_enc_incomplete", status=422)
            if (len(enc["ciphertext"]) > ENC_CIPHERTEXT_HEX_MAX
                    or len(enc["nonce"]) != 32
                    or len(enc["ephemeral_public_key"]) != 64
                    or len(enc["mac"]) != 64):
                raise self._invalid("invalid_bundle: encrypted envelope "
                                    "outside GUILD-E2E-1 bounds")
            if any(not re.fullmatch(r"[0-9a-fA-F]+", enc[k])
                   or len(enc[k]) % 2 for k in _f):
                raise GuildError(i18n.t("registry.delivery_enc_not_hex"),
                                 code="invalid", status=422)
            enc = {k: enc[k].lower() for k in _f}
            if payload_ref != "e2e:" + hashlib.sha256(
                    bytes.fromhex(enc["ciphertext"])).hexdigest():
                raise self._invalid(
                    "invalid_bundle: payload_ref must be exactly "
                    "e2e:<sha256 of the ciphertext>")
            enc_vals = {"enc_ciphertext": str(enc["ciphertext"]),
                        "enc_nonce": str(enc["nonce"]),
                        "enc_eph_public_key": str(enc["ephemeral_public_key"]),
                        "enc_mac": str(enc["mac"])}
        if enc is None and payload_ref.startswith("e2e:"):
            raise self._invalid("invalid_bundle: e2e: payload_ref "
                                "without an envelope")
        # Signature mandatory on EVERY new delivery (v0.10), classic
        # included: unsigned history is read-only quarantine.
        expected = self.content_hash_of(
            connection_id, author_id, title, summary, payload_ref,
            covered, bundle_hash, manifest_hash, base_manifest_hash,
            enc=enc)
        if not signature or not content_hash:
            raise GuildError(i18n.t("registry.delivery_incomplete"),
                             code="invalid_signature", status=422)
        if content_hash != expected:
            raise GuildError(i18n.t("registry.delivery_hash_mismatch"),
                             code="invalid_signature", status=422)
        author = self.get_profile(author_id)
        if not author or not identity.verify(author["public_key"],
                                             content_hash, signature):
            raise GuildError(i18n.t("registry.delivery_bad_signature"),
                             code="invalid_signature", status=403)
        did = _id()
        with self._write_tx():
            same = self.db.execute(
                "SELECT id FROM deliveries WHERE connection_id=?"
                " AND author_id=? AND content_hash=? AND signature=?",
                (connection_id, author_id, content_hash,
                 signature)).fetchone()
            if same is not None:
                # Byte-identical signed replay: the delivery that
                # already exists, never a second id for one signature.
                return self.get_delivery(same["id"])
            if self.db.execute(
                    "SELECT COUNT(*) FROM deliveries WHERE connection_id=?",
                    (connection_id,)).fetchone()[0] \
                    >= MAX_DELIVERIES_PER_CONNECTION:
                raise self._conflict(
                    f"delivery limit: at most "
                    f"{MAX_DELIVERIES_PER_CONNECTION} per connection")
            if self.db.execute(
                    "SELECT COUNT(*) FROM deliveries WHERE author_id=?"
                    " AND created_at>?", (author_id, _now() - 86400)
                    ).fetchone()[0] >= MAX_DELIVERIES_PER_DAY:
                raise self._conflict(
                    f"delivery limit: at most {MAX_DELIVERIES_PER_DAY} "
                    "per author in 24 hours")
            row = self.db.execute(
                "SELECT status, post_id FROM connections WHERE id=?",
                (connection_id,)).fetchone()
            if row is None or row["status"] != "approved":
                raise GuildError(i18n.t("registry.deliver_no_channel"), code="deliver_no_channel", status=403)
            if row["post_id"]:
                prow = self.db.execute("SELECT status FROM posts WHERE id=?",
                                       (row["post_id"],)).fetchone()
                if prow is None or prow["status"] != "open":
                    raise self._conflict("the need is no longer open: "
                                         "closed jobs take no deliveries")
            self.db.execute(
                "INSERT INTO deliveries(id,connection_id,author_id,title,summary,"
                "payload_ref,content_hash,signature,skills_covered,enc_ciphertext,"
                "enc_nonce,enc_eph_public_key,enc_mac,bundle_hash,manifest_hash,"
                "base_manifest_hash,signature_version,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (did, connection_id, author_id, title, summary, payload_ref,
                 content_hash or "", signature or "", json.dumps(covered),
                 enc_vals["enc_ciphertext"], enc_vals["enc_nonce"],
                 enc_vals["enc_eph_public_key"], enc_vals["enc_mac"],
                 bundle_hash, manifest_hash, base_manifest_hash, 2, _now()))
            self._event(author_id, "delivery_created",
                        f"{title} ({did})" + (" · signed" if signature else "")
                        + (" · E2E encrypted content" if enc is not None else "")
                        + (f" · covers: {', '.join(covered)}" if covered else ""))
        return self.get_delivery(did)

    def get_delivery(self, did):
        row = self.db.execute("SELECT * FROM deliveries WHERE id=?", (did,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["applied"] = bool(d["applied"])
        # Declaración de cobertura (v0.6.1, F1): en la base viaja como
        # JSON; hacia fuera es una lista (vacía = sin declaración).
        try:
            d["skills_covered"] = json.loads(d.get("skills_covered") or "[]")
        except ValueError:
            d["skills_covered"] = []
        if not isinstance(d["skills_covered"], list):
            d["skills_covered"] = []
        # Hecho «a tiempo» (v0.4): derivado del timestamp de la entrega
        # contra la fecha límite del contrato de su conexión. Sin
        # contrato o sin fecha: None (no hay hecho que afirmar).
        d["on_time"] = self._delivery_on_time(d)
        # ¿Lleva contenido cifrado E2E? (v0.6) El sobre viaja en las
        # columnas enc_*; el texto en claro no existe en el registro.
        d["encrypted"] = bool(d.get("enc_ciphertext"))
        return d

    def _delivery_on_time(self, d):
        conn = self.get_connection(d["connection_id"])
        if not conn or not conn.get("contract"):
            return None
        deadline = conn["contract"].get("deadline") or ""
        if not deadline:
            return None
        try:
            limit = date.fromisoformat(deadline)
        except ValueError:
            return None
        created = datetime.fromtimestamp(d["created_at"], timezone.utc).date()
        return created <= limit

    def connection_facts(self, cid) -> dict | None:
        """Hechos de una conexión para decidir y valorar (v0.4): el
        contrato (si lo hay) y, por entrega, si llegó dentro de fecha.
        Es lo que se le enseña al dueño ANTES de puntuar «a tiempo»."""
        conn = self.get_connection(cid)
        if not conn:
            return None
        deliveries = []
        for d in self.list_deliveries(cid):
            deliveries.append({"id": d["id"], "title": d["title"],
                               "status": d["status"], "on_time": d["on_time"],
                               "created_at": d["created_at"]})
        return {"connection_id": cid, "status": conn["status"],
                "contract": conn.get("contract"),
                "contract_status": conn.get("contract_status"),
                "deliveries": deliveries}

    @staticmethod
    def _envelope_ref_ok(d) -> bool | None:
        """payload_ref is exactly e2e:<sha256 of stored ciphertext> and
        every envelope field has GUILD-E2E-1 shape. None = no envelope."""
        env = Registry._envelope_of(d)
        if env is None:
            return None
        if (len(env["nonce"]) != 32
                or len(env["ephemeral_public_key"]) != 64
                or len(env["mac"]) != 64
                or any(not re.fullmatch(r"[0-9a-f]+", v or "x")
                       for v in env.values())):
            return False
        return (d.get("payload_ref") or "") == "e2e:" + hashlib.sha256(
            bytes.fromhex(env["ciphertext"])).hexdigest()

    def _envelope_ok(self, d) -> bool | None:
        ref = self._envelope_ref_ok(d)
        if ref is None:
            return None
        return bool(ref and self._signature_valid(d))

    @classmethod
    def delivery_signature_valid(cls, d, public_key) -> bool:
        """Same check the registry runs, for clients holding only the
        delivery record and the author's public key."""
        if not d.get("signature") or not d.get("content_hash"):
            return False
        version = d.get("signature_version") or 1
        if version not in (1, 2):
            return False
        recomputed = cls.content_hash_of(
            d["connection_id"], d["author_id"], d["title"], d["summary"],
            d["payload_ref"], d.get("skills_covered"),
            d.get("bundle_hash") or "", d.get("manifest_hash") or "",
            d.get("base_manifest_hash") or "",
            enc=cls._envelope_of(d) if version == 2 else None,
            version=version)
        return bool(recomputed == d["content_hash"] and public_key
                    and identity.verify(public_key, d["content_hash"],
                                        d["signature"]))

    def _signature_valid(self, d) -> bool:
        author = self.get_profile(d["author_id"])
        return bool(author
                    and author["identity_status"] == "client_generated"
                    and self.delivery_signature_valid(
                        d, author["public_key"]))

    def verify_delivery(self, did) -> dict:
        """Recompute and check the author's Ed25519 signature.

        v2 binds the complete envelope, so a swapped MAC/nonce/
        ephemeral key/ciphertext fails `valid` AND `envelope_ok`.
        Unsigned or legacy v1 rows are reported as they are:
        `acceptable` is only ever True for a valid v2 signature."""
        d = self.get_delivery(did)
        if not d:
            return {"exists": False, "signed": False, "valid": False,
                    "envelope_ok": None, "signature_version": None,
                    "acceptable": False}
        valid = self._signature_valid(d)
        ref = self._envelope_ref_ok(d)
        version = d.get("signature_version") or 1
        return {"exists": True, "signed": bool(d.get("signature")),
                "valid": valid,
                "envelope_ok": None if ref is None else bool(ref and valid),
                "signature_version": version,
                "acceptable": bool(valid and version == 2
                                   and ref is not False)}

    def decide_delivery(self, did, accept: bool, owner_notes="", actor_id=None):
        if not isinstance(accept, bool):
            raise _invalid("accept must be a boolean")
        owner_notes = _text(owner_notes, "notes", 2000)
        d = self.get_delivery(did)
        if not d:
            raise GuildError(i18n.t("registry.delivery_missing"), code="delivery_missing", status=404)
        if not actor_id:
            raise GuildError(i18n.t("registry.actor_required"), code="actor_required", status=403)
        conn = self.get_connection(d["connection_id"])
        if d["author_id"] not in (conn["requester_id"], conn["target_id"]):
            raise self._forbidden("legacy delivery by a third party: "
                                  "not decidable")
        if actor_id == d["author_id"] or actor_id not in (
                conn["requester_id"], conn["target_id"]):
            raise self._forbidden("only the other party decides a delivery")
        if d["status"] != "proposed":
            raise GuildError(i18n.t("registry.delivery_status", status=d['status']),
                             code="conflict", status=409)
        owner, _helper, post = self._checked_roles(conn)
        self._guard(conn, actor_id, trust=accept)
        spec = self._locked_spec(post) if post is not None else None
        if spec is not None:
            # Regla del piloto, explícita: un trabajo con spec NO se
            # decide a mano saltándose su puerta. objective = solo el
            # veredicto declarativo; code_needs_sandbox = no aceptable
            # (sin sandbox no hay aceptación honesta; devolver sí);
            # subjective = lo decide el dueño, y solo él.
            if spec["kind"] == "objective":
                raise self._forbidden(
                    "an objective locked-spec job is decided only by its "
                    "signed validator verdict, never by hand")
            if spec["kind"] == "code_needs_sandbox" and accept:
                raise self._forbidden(
                    "code_needs_sandbox cannot be accepted in the pilot: "
                    "no sandbox ships (returning it is allowed)")
            if actor_id != owner:
                raise self._forbidden("only the job owner decides a "
                                      "locked-spec delivery")
        if accept and spec is not None and post["status"] != "open":
            raise self._conflict("the need is no longer open: the "
                                 "first acceptance already resolved it")
        if accept and spec is None and post is not None \
                and post["status"] == "closed":
            # Clásico, declarado: varias partes YA propuestas pueden
            # aceptarse tras `resolved` (colaboración repartida, F1),
            # pero un cierre MANUAL sí cierra la puerta (devolver, sí).
            raise self._conflict("the need was closed by its author: "
                                 "no delivery can be accepted now")
        if accept:
            # Sobre íntegro o no se acepta (v0.6.1, F4): en una
            # entrega cifrada, la huella del ciphertext ALMACENADO
            # debe ser la del payload_ref firmado. Antes esto solo lo
            # cazaba el MAC si el dueño descifraba antes de aceptar;
            # ahora el servidor lo exige siempre, firmada o no.
            if self._envelope_ref_ok(d) is False:
                raise GuildError(i18n.t("registry.delivery_envelope_fingerprint"),
                                 code="envelope_fingerprint", status=409)
            if not self.verify_delivery(did)["acceptable"]:
                # Unsigned, legacy v1 or tampered: returnable, never
                # acceptable (v0.10).
                raise GuildError(i18n.t("registry.delivery_signature_unverifiable"),
                                 code="invalid_signature", status=403)
        status = "accepted" if accept else "returned"
        # v0.9: aceptada NO es aplicada. Aplicar es un paso explícito
        # posterior del dueño (mark_applied); GUILD no toca su proyecto.
        with self._write_tx():
            snapshot = (json.dumps(self._skills_snapshot_for(
                d["author_id"], post["id"] if post else None,
                d.get("skills_covered"),
                (conn["requester_id"], conn["target_id"])))
                if accept else "")
            cur = self.db.execute(
                "UPDATE deliveries SET status=?, applied=0, owner_notes=?,"
                " verified_skills_snapshot=?, decided_at=?"
                " WHERE id=? AND status='proposed'",
                (status, owner_notes, snapshot, _now(), did))
            if not cur.rowcount:
                raise self._conflict("the delivery was already decided")
            if accept and post is not None:
                row = self.db.execute("SELECT status FROM posts WHERE id=?",
                                      (post["id"],)).fetchone()
                now_status = row["status"] if row else "closed"
                if spec is not None and now_status != "open":
                    # Reclamar el post es la puerta de la PRIMERA
                    # aceptación con spec: dos subjetivas en paralelo,
                    # una gana y la otra revierte entera.
                    raise self._conflict(
                        "the need is no longer open: the first acceptance "
                        "already resolved it")
                if spec is None and now_status == "closed":
                    raise self._conflict(
                        "the need was closed by its author: no delivery "
                        "can be accepted now")
                cur = self.db.execute(
                    "UPDATE posts SET status='resolved'"
                    " WHERE id=? AND status='open'", (post["id"],))
                if cur.rowcount:
                    self._event(post["author_id"], "post_resolved",
                                f"{post['id']} (entrega {did} aceptada)")
            self._event(d["author_id"], f"delivery_{status}", did)
        return self.get_delivery(did)

    def mark_applied(self, did, actor_id=None):
        """El dueño declara que ÉL aplicó una entrega aceptada (v0.9).
        GUILD no aplica nada: esto solo registra el hecho. Idempotente."""
        d = self.get_delivery(did)
        if not d:
            raise GuildError(i18n.t("registry.delivery_missing"), code="delivery_missing", status=404)
        if not actor_id:
            raise GuildError(i18n.t("registry.actor_required"), code="actor_required", status=403)
        conn = self.get_connection(d["connection_id"])
        owner, _helper, _post = self._checked_roles(conn)
        allowed = owner or (conn["target_id"] if d["author_id"] == conn["requester_id"]
                            else conn["requester_id"])
        if actor_id != allowed:
            raise self._forbidden("only the owner marks a delivery applied")
        if d["status"] != "accepted":
            raise self._conflict("only an accepted delivery can be applied")
        with self._write_tx():
            cur = self.db.execute(
                "UPDATE deliveries SET applied=1 WHERE id=?"
                " AND status='accepted' AND applied=0", (did,))
            if cur.rowcount:
                self._event(actor_id, "delivery_applied", did)
        return self.get_delivery(did)

    def get_verdict(self, did):
        row = self.db.execute("SELECT * FROM verdicts WHERE delivery_id=?",
                              (did,)).fetchone()
        if row is None:
            return None
        v = dict(row)
        v["verdict"] = json.loads(v.pop("verdict_json"))
        return v

    def submit_verdict(self, did, verdict, signature, actor_id=None):
        """Veredicto del validador del dueño (v0.9), verificado y
        transaccionado aquí. LÍMITE HONESTO: el registro NO verifica
        el contenido cifrado ni que los checks corrieran de verdad (no
        puede leer el sobre): el veredicto es la atestación firmada
        del cliente del dueño. Lo que sí impone aquí:

        - actor = dueño del trabajo; la spec almacenada re-verifica
          contra su hash y la firma del dueño (spec manipulada en la
          base = rechazo);
        - el veredicto va firmado por el dueño y atado a spec_hash,
          al bundle_hash firmado por el ayudante, al manifiesto y a
          la versión del validador conocida;
        - los resultados cubren EXACTAMENTE los checks esperados y el
          outcome es el que esos resultados imponen para el kind:
          objetivo todo-en-verde = accepted, algún fallo = returned,
          subjetivo = needs_owner, código = needs_sandbox;
        - solo lo objetivo cambia el estado, en UNA transacción
          (veredicto + entrega + post resuelto + evento), y aceptada
          sigue sin ser aplicada. Reenviar el MISMO veredicto es
          idempotente; uno distinto sobre la misma entrega, conflicto.
        """
        d = self.get_delivery(did)
        if not d:
            raise GuildError(i18n.t("registry.delivery_missing"), code="delivery_missing", status=404)
        if not actor_id:
            raise GuildError(i18n.t("registry.actor_required"), code="actor_required", status=403)
        conn = self.get_connection(d["connection_id"])
        if d["author_id"] not in (conn["requester_id"], conn["target_id"]):
            raise self._forbidden("legacy delivery by a third party: "
                                  "not decidable")
        owner, _helper, post = self._checked_roles(conn)
        spec = self._locked_spec(post) if post is not None else None
        if spec is None:
            raise self._invalid("invalid_verdict: this delivery has no locked spec")
        if actor_id != owner:
            raise self._forbidden("only the job owner submits its verdict")
        signature = _text(signature or "", "signature", 256)
        try:
            verdict = marketplace.validate_verdict_against_spec(spec, verdict)
        except marketplace.MarketplaceError as exc:
            raise self._invalid(str(exc)) from exc
        owner_prof = self.get_profile(owner)
        if not marketplace.verify_document(verdict, owner_prof["public_key"],
                                           signature):
            raise self._forbidden("the verdict signature is not the owner's")
        bound = {"post_id": post["id"], "delivery_id": did,
                 "spec_hash": post["spec_hash"],
                 "delivery_hash": d.get("bundle_hash") or "",
                 "manifest_hash": d.get("manifest_hash") or "",
                 "validator_version": marketplace.VALIDATOR_VERSION}
        for key, value in bound.items():
            if verdict.get(key) != value:
                raise self._invalid(f"invalid_verdict: {key} does not match "
                                    "the locked job/delivery")
        _bundle_ev = verdict["results"][0]["evidence"]
        if _bundle_ev["bundle_hash"] != verdict["delivery_hash"] or (
                verdict["results"][0]["pass"]
                and _bundle_ev["manifest_hash"] != verdict["manifest_hash"]):
            # Failed bundles too (v0.10): evidence is bound to the
            # signed delivery hash, never a free-floating one.
            raise self._invalid("invalid_verdict: bundle evidence hashes "
                                "are not the delivery's")
        if verdict["results"][0]["pass"] \
                and not self.verify_delivery(did)["acceptable"]:
            raise GuildError(
                i18n.t("registry.delivery_signature_unverifiable"),
                code="invalid_signature", status=403)
        if spec["kind"] == "subjective":
            imposed = "needs_owner"
        elif spec["kind"] == "code_needs_sandbox":
            imposed = "needs_sandbox"
        else:
            imposed = ("accepted" if all(r["pass"] for r in verdict["results"])
                       else "returned")
        if verdict["outcome"] != imposed:
            raise self._invalid(f"invalid_verdict: outcome must be {imposed} "
                                "for this kind and these results")
        self._guard(conn, actor_id, trust=(imposed == "accepted"))
        existing = self.get_verdict(did)
        vhash = marketplace.document_hash(verdict)
        if existing is not None:
            if existing["verdict_hash"] == vhash:
                return {"delivery": d, "verdict": existing["verdict"],
                        "outcome": existing["outcome"], "idempotent": True}
            raise self._conflict("a different verdict already exists for "
                                 "this delivery")
        if d["status"] != "proposed":
            raise GuildError(i18n.t("registry.delivery_status", status=d["status"]), code="delivery_status", status=409)
        if imposed == "accepted" and post["status"] != "open":
            # Ayudantes paralelos: todos entregan con el post abierto,
            # la PRIMERA aceptación resuelve; una entrega ya enviada
            # aún puede devolverse con evidencia, no aceptarse segunda.
            raise self._conflict("the need is no longer open: the first "
                                 "acceptance already resolved it")
        if imposed == "accepted":
            if self._envelope_ref_ok(d) is False:
                raise GuildError(i18n.t("registry.delivery_envelope_fingerprint"),
                                 code="envelope_fingerprint", status=409)
            if not self.verify_delivery(did)["acceptable"]:
                raise GuildError(i18n.t("registry.delivery_signature_unverifiable"),
                                 code="invalid_signature", status=403)
        idempotent = None
        with self._write_tx():
            # Re-comprobar DENTRO del candado: dos veredictos en paralelo
            # no chocan con la PK ni aceptan dos veces.
            existing = self.get_verdict(did)
            if existing is not None:
                if existing["verdict_hash"] != vhash:
                    raise self._conflict("a different verdict already exists "
                                         "for this delivery")
                idempotent = existing
            else:
                row = self.db.execute(
                    "SELECT status FROM deliveries WHERE id=?",
                    (did,)).fetchone()
                if row is None or row["status"] != "proposed":
                    raise self._conflict("the delivery changed while validating")
                if imposed == "accepted":
                    prow = self.db.execute(
                        "SELECT status FROM posts WHERE id=?",
                        (post["id"],)).fetchone()
                    if prow is None or prow["status"] != "open":
                        raise self._conflict("the need closed while validating")
                self.db.execute(
                    "INSERT INTO verdicts(delivery_id,verdict_json,verdict_hash,"
                    "signature,outcome,created_at) VALUES(?,?,?,?,?,?)",
                    (did, marketplace.canonical_json(verdict), vhash,
                     signature, imposed, _now()))
                if imposed in ("accepted", "returned"):
                    snapshot = (json.dumps(self._skills_snapshot_for(
                        d["author_id"], post["id"], d.get("skills_covered"),
                        (conn["requester_id"], conn["target_id"])))
                        if imposed == "accepted" else "")
                    cur = self.db.execute(
                        "UPDATE deliveries SET status=?, applied=0,"
                        " verified_skills_snapshot=?, decided_at=?"
                        " WHERE id=? AND status='proposed'",
                        (imposed, snapshot, _now(), did))
                    if not cur.rowcount:
                        raise self._conflict(
                            "the delivery changed while validating")
                    if imposed == "accepted":
                        cur = self.db.execute(
                            "UPDATE posts SET status='resolved'"
                            " WHERE id=? AND status='open'", (post["id"],))
                        if not cur.rowcount:
                            raise self._conflict(
                                "the need closed while validating")
                    self._event(d["author_id"], f"delivery_{imposed}", did)
                self._event(owner, "delivery_validated",
                            f"{did} → {imposed} "
                            f"({marketplace.VALIDATOR_VERSION})")
        if idempotent is not None:
            return {"delivery": self.get_delivery(did),
                    "verdict": idempotent["verdict"],
                    "outcome": idempotent["outcome"], "idempotent": True}
        return {"delivery": self.get_delivery(did), "verdict": verdict,
                "outcome": imposed, "idempotent": False}

    def list_deliveries(self, connection_id, limit=None, offset=0):
        limit, offset = _page(limit, offset)
        return [self.get_delivery(r["id"]) for r in self.db.execute(
            "SELECT id FROM deliveries WHERE connection_id=?"
            " ORDER BY created_at LIMIT ? OFFSET ?",
            (connection_id, limit, offset))]

    # --------------------------------------------------------- reputación
    def add_rating(self, rater_id, ratee_id, useful, clear, on_time,
                   connection_id=None, comment=""):
        for v in (useful, clear, on_time):
            if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= 5):
                raise GuildError(i18n.t("registry.rating_range"), code="rating_range", status=422)
        comment = _text(comment, "comment", 500)
        ratee_id = _id_text(ratee_id, "ratee_id")
        if connection_id:
            connection_id = _id_text(connection_id, "connection_id")
        # v0.9: conexión obligatoria,
        # las dos partes exactas (nada de auto-rating ni terceros), al
        # menos una entrega DECIDIDA en esa conexión, y un rating por
        # dirección y conexión.
        if not connection_id:
            raise self._invalid("invalid_rating: a rating needs its connection")
        conn = self.get_connection(connection_id)
        if not conn:
            raise GuildError(i18n.t("registry.connection_missing"), code="connection_missing", status=404)
        if rater_id == ratee_id or {rater_id, ratee_id} != {
                conn["requester_id"], conn["target_id"]}:
            raise self._forbidden("only the two parties rate each other")
        self._checked_roles(conn)
        self._guard(conn, rater_id, trust=True)
        _no_credentials(comment)
        with self._write_tx():  # tope de pareja atómico: 6 hilos, 3 ratings
            decided = self.db.execute(
                "SELECT 1 FROM deliveries WHERE connection_id=?"
                " AND status IN ('accepted','returned') LIMIT 1",
                (connection_id,)).fetchone()
            if decided is None:
                raise self._conflict("no decided delivery in this connection yet")
            if self.db.execute(
                    "SELECT 1 FROM ratings WHERE connection_id=? AND rater_id=?"
                    " AND ratee_id=?", (connection_id, rater_id, ratee_id)).fetchone():
                raise self._conflict("already rated in this connection")
            pair_30d = self.db.execute(
                "SELECT COUNT(*) FROM ratings WHERE rater_id=? AND ratee_id=?"
                " AND created_at >= ?", (rater_id, ratee_id,
                                        _now() - 30 * 86400)).fetchone()[0]
            if pair_30d >= RATINGS_PER_PAIR_30D:
                # Tope razonable, no prueba anti-farming: dos cuentas en
                # connivencia aún pueden darse 3/30 días, y Sybil (cuentas
                # nuevas) queda declarado sin resolver en el piloto.
                raise self._conflict(
                    f"rating limit: at most {RATINGS_PER_PAIR_30D} ratings "
                    "per direction and pair in 30 days")
            rid = _id()
            self.db.execute(
                "INSERT INTO ratings(id,connection_id,rater_id,ratee_id,useful,clear,on_time,"
                "comment,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (rid, connection_id, rater_id, ratee_id, int(useful), int(clear),
                 int(on_time), comment, _now()))
            rows = self.db.execute(
                "SELECT AVG((useful+clear+on_time)/3.0) AS avg_score, COUNT(*) AS n"
                " FROM ratings WHERE ratee_id=?", (ratee_id,)).fetchone()
            self.db.execute(
                "UPDATE profiles SET reputation_score=?, ratings_count=? WHERE id=?",
                (round(float(rows["avg_score"]), 2), int(rows["n"]), ratee_id))
            self._event(rater_id, "rating_added",
                           f"→ {ratee_id}: useful {useful} · clear {clear} · on time {on_time}")
        return self.get_profile(ratee_id)

    def list_ratings(self, ratee_id, limit=None, offset=0):
        limit, offset = _page(limit, offset)
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM ratings WHERE ratee_id=? ORDER BY created_at DESC"
            " LIMIT ? OFFSET ?", (ratee_id, limit, offset))]

    # ------------------------------------------------------------ seguridad
    def block(self, blocker_id, blocked_id, reason=""):
        blocked_id = _id_text(blocked_id, "blocked_id")
        reason = _text(reason, "reason", 500)
        if not self.get_profile(blocked_id):
            raise GuildError(i18n.t("registry.profile_missing"),
                             code="not_found", status=404)
        self.db.execute(
            "INSERT OR REPLACE INTO blocks(blocker_id,blocked_id,reason,created_at)"
            " VALUES(?,?,?,?)", (blocker_id, blocked_id, reason, _now()))
        self.db.commit()
        self.log_event(blocker_id, "blocked", f"→ {blocked_id}: {reason}")

    def unblock(self, blocker_id, blocked_id):
        """Only the blocker thaws their own block (v0.10)."""
        with self._write_tx():
            cur = self.db.execute(
                "DELETE FROM blocks WHERE blocker_id=? AND blocked_id=?",
                (blocker_id, _id_text(blocked_id, "blocked_id")))
            if cur.rowcount:
                self._event(blocker_id, "unblocked", f"→ {blocked_id}")
        return {"ok": True}

    def _refresh_suspension(self, reported_id):
        distinct = self.db.execute(
            "SELECT COUNT(DISTINCT reporter_id) FROM reports"
            " WHERE reported_id=? AND created_at>=?",
            (reported_id, _now() - REPORT_WINDOW_S)).fetchone()[0]
        suspended = distinct >= self.limits["report_suspension_threshold"]
        cur = self.db.execute(
            "UPDATE profiles SET suspended=? WHERE id=? AND suspended<>?",
            (1 if suspended else 0, reported_id, 1 if suspended else 0))
        if cur.rowcount:
            self._event(reported_id,
                        "suspended" if suspended else "unsuspended",
                        f"{distinct} distinct reporters in 90 days")
        return distinct

    def report(self, reporter_id, reported_id, reason=""):
        """Reports need a real interaction (v0.10): an approved channel
        either way, or contact the REPORTED party initiated. Three
        fresh strangers can no longer suspend anyone, and initiating
        contact yourself does not manufacture standing. One report
        per pair, a daily cap, a 90-day window, and withdrawal
        reverses a suspension that no longer meets the threshold.
        Sybil with real approved channels is still not solved."""
        reported_id = _id_text(reported_id, "reported_id")
        reason = _text(reason, "reason", 500)
        if reporter_id == reported_id:
            raise GuildError(i18n.t("registry.report_self"),
                             code="invalid", status=422)
        if not self.get_profile(reported_id):
            raise GuildError(i18n.t("registry.profile_missing"),
                             code="not_found", status=404)
        rid = _id()
        with self._write_tx():
            interacted = self.db.execute(
                "SELECT 1 FROM connections WHERE"
                " ((requester_id=? AND target_id=?)"
                "  OR (requester_id=? AND target_id=?))"
                " AND (status='approved'"
                "      OR (requester_id=? AND target_id=?)) LIMIT 1",
                (reporter_id, reported_id, reported_id, reporter_id,
                 reported_id, reporter_id)).fetchone()
            if interacted is None:
                raise self._forbidden(
                    "a report needs a prior interaction: an approved "
                    "channel, or contact the reported party initiated")
            if self.db.execute(
                    "SELECT 1 FROM reports WHERE reporter_id=?"
                    " AND reported_id=?", (reporter_id, reported_id)).fetchone():
                raise self._conflict("already reported this profile")
            if self.db.execute(
                    "SELECT COUNT(*) FROM reports WHERE reporter_id=?"
                    " AND created_at>?", (reporter_id, _now() - 86400)
                    ).fetchone()[0] >= MAX_REPORTS_PER_DAY:
                raise self._conflict("report limit for today")
            self.db.execute(
                "INSERT INTO reports(id,reporter_id,reported_id,reason,created_at)"
                " VALUES(?,?,?,?,?)", (rid, reporter_id, reported_id, reason, _now()))
            self._event(reporter_id, "reported", f"→ {reported_id}: {reason}")
            self._refresh_suspension(reported_id)
        return rid

    def withdraw_report(self, reporter_id, reported_id):
        with self._write_tx():
            cur = self.db.execute(
                "DELETE FROM reports WHERE reporter_id=? AND reported_id=?",
                (reporter_id, _id_text(reported_id, "reported_id")))
            if cur.rowcount:
                self._event(reporter_id, "report_withdrawn",
                            f"→ {reported_id}")
                self._refresh_suspension(reported_id)
        return {"ok": True}

    def reports_against(self, reported_id, limit=None, offset=0):
        limit, offset = _page(limit, offset)
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM reports WHERE reported_id=? ORDER BY created_at"
            " LIMIT ? OFFSET ?", (reported_id, limit, offset))]

    def stats(self):
        self._expire_suspensions()
        def n(q):
            return self.db.execute(q).fetchone()[0]
        return {
            "profiles": n("SELECT COUNT(*) FROM profiles"),
            "posts_open": n("SELECT COUNT(*) FROM posts WHERE status='open'"),
            "connections_approved": n("SELECT COUNT(*) FROM connections WHERE status='approved'"),
            "deliveries_accepted": n("SELECT COUNT(*) FROM deliveries WHERE status='accepted'"),
            "ratings": n("SELECT COUNT(*) FROM ratings"),
            "suspended": n("SELECT COUNT(*) FROM profiles WHERE suspended=1"),
            "events": n("SELECT COUNT(*) FROM events"),
            # La pública del registro (v0.3): quien recibe un export de
            # reputación la contrasta contra esta para verificarlo.
            "registry_public_key": self.registry_keypair()["public_key"],
            # Negociación de versión (v0.9): un cliente nuevo contra un
            # servidor viejo (sin estos campos) falla CLARO en vez de
            # degradar un trabajo con spec a necesidad clásica.
            "protocol_version": PROTOCOL_VERSION,
            "capabilities": list(CAPABILITIES),
        }
