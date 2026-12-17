"""GUILD marketplace pilot (born v0.9/1.7, current in 1.8) — locked job specs,
isolated delivery bundles and a PURE declarative validator.

The whole security model of this module in one paragraph: the owner
locks a machine-checkable spec BEFORE anyone works (canonical JSON,
SHA-256, Ed25519 signature by the owner), the helper delivers an
isolated bundle (deterministic manifest, normalised paths, hard
limits, basic secret scan) through the existing end-to-end encrypted
delivery channel, and the OWNER's client validates it with an
allowlist of declarative checks. Nothing here ever executes
delivered content: no subprocess, no import of the artifact, no
network, no extraction into a workspace. Python "syntax" means
``ast.parse`` and nothing more.

What can auto-decide, and what cannot (never blurred):

- ``objective`` — declarative checks only (presence, hashes, sizes,
  JSON Pointer, CSV shape, literal text, syntax, path rules,
  limits). All pass -> ``accepted``; any fail -> ``returned`` with
  per-check evidence. This is the ONLY kind that auto-decides.
- ``subjective`` — design/taste/quality judgement. Checks may run
  for evidence, but the outcome is always ``needs_owner``: the
  owner decides by hand.
- ``code_needs_sandbox`` — functional code whose behaviour matters.
  Without a real sandbox there is NO honest auto-approval, so the
  outcome is always ``needs_sandbox``. GUILD ships no sandbox
  and does not pretend otherwise.

The spec is PUBLIC by design (it is the job board: helpers must see
exactly what will be checked before connecting, and the registry
serves it on the board and on ``GET /v1/posts/:id`` with
``spec_visibility: "public"``). Never put a secret, a private value
or a sensitive literal in a spec: literals, expected JSON values and
CSV columns that look like credentials are refused here, but that
basic guard cannot know what is private to you. Hashes of
low-entropy values can be brute-forced; the same caution applies.

``accepted`` is not ``applied``: validation never writes the bundle
into the owner's project. Applying stays a separate, explicit,
human step outside this module.

Stdlib only, like the rest of GUILD. Errors raise ``MarketplaceError``
with a stable machine-readable code prefix (``invalid_spec: ...``)
so the registry and the HTTP layer can map them without parsing
prose.
"""
from __future__ import annotations

import ast
import base64
import binascii
import csv
import hashlib
import io
import json
import math
import re
import secrets
import tomllib
import unicodedata
from pathlib import Path, PurePosixPath

from . import identity

SPEC_FORMAT = "guild-job-spec/v1"
BUNDLE_FORMAT = "guild-bundle/v1"
VERDICT_FORMAT = "guild-verdict/v1"
DRAFT_FORMAT = "guild-stuck-draft/v1"
VALIDATOR_VERSION = "guild-validator/1"

KINDS = ("objective", "subjective", "code_needs_sandbox")

# Absolute pilot caps. A spec may tighten them, never widen them.
MAX_FILES = 200
MAX_TOTAL_BYTES = 2_000_000
MAX_FILE_BYTES = 512_000
MAX_CHECKS = 100
MAX_SPEC_BYTES = 64_000
MAX_VERDICT_BYTES = 64_000
MAX_PATH_LEN = 240
MAX_NESTING = 100
MAX_POINTER_LEN = 500
MAX_JSON_INT_DIGITS = 100
# Validator work budget (v0.10): parsing is cached per (parser, path)
# inside one validation, so 100 checks over one 512 KB file parse it
# once; the bytes handed to a parser in total are still capped.
MAX_PARSE_BYTES = 4_000_000
MAX_CSV_ROWS = 50_000
# Evidence size_bytes is the CANONICAL JSON of a value taken from a
# file of at most MAX_FILE_BYTES, and canonical form can be LARGER
# than the file: "1e15" (4 bytes) canonicalises to
# "1000000000000000.0" (18). That float spelling is the worst
# expansion strict JSON allows (ints keep their digits, string
# escapes shrink or stay, structure stays), under 4.5x the token, so
# 5x the file cap bounds every honest value with room to spare. The
# old cap (the file cap itself) made a valid 480 KB JSON file produce
# a verdict the registry refused: an objective job nobody could
# decide. The evidence is still only type+size+hash; nothing about
# the redaction changed.
MAX_EVIDENCE_CANONICAL_BYTES = 5 * MAX_FILE_BYTES
MAX_TOML_LINE = 8_192

# Pseudo-checks the validator always emits, in this order, before the
# spec's own checks. Spec check ids may not reuse these names.
RESERVED_CHECK_IDS = ("bundle", "limits", "allowed_paths", "forbidden_paths")

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_CHECK_ID = re.compile(r"^[a-z0-9_-]{1,64}$")

# Path segments that never travel in a bundle, whatever the spec says.
_FORBIDDEN_SEGMENTS = {".git", ".env", ".envrc", ".ssh", ".aws",
                       ".gnupg", ".kube", ".docker", "keys.json",
                       "credentials", "secret", "secrets", ".npmrc",
                       ".pypirc", ".netrc", "id_rsa", "id_ed25519",
                       "id_ecdsa", "id_dsa", ".git-credentials",
                       "kubeconfig", ".pgpass", ".my.cnf", ".htpasswd",
                       "htpasswd", "wallet.dat", ".dockercfg",
                       "service-account.json", "service_account.json"}
# Segmentos cuyo TALLO es sensible (credentials.txt, secret-old.json,
# secrets_backup): un bundle de piloto no los transporta.
_FORBIDDEN_STEMS = ("credentials", "secret", "secrets", "password",
                    "passwd", "passwords", "token", "tokens", "apikey", "api-key", "api_key",
                    "private-key", "private_key", "access-token",
                    "access_token", "refresh-token", "refresh_token")
_FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".ppk", ".keystore",
                       ".jks", ".kdbx", ".gpg", ".asc")
_WINDOWS_RESERVED = ({"con", "prn", "aux", "nul"}
                     | {f"com{i}" for i in range(1, 10)}
                     | {f"lpt{i}" for i in range(1, 10)})

# Basic secret scan (content). Deliberately a small set of high-signal
# shapes, declared as basic: it catches the obvious accidents, it is
# NOT a guarantee that a bundle holds no secret. Evidence never echoes
# the matched text — only the rule name and the path.
_SECRET_PATTERNS = (
    ("private_key", re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("gitlab_token", re.compile(rb"\bglpat-[A-Za-z0-9_-]{15,}\b")),
    ("api_key_sk", re.compile(rb"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("stripe_key", re.compile(rb"\b(?:sk|rk|whsec)_(?:live|test)_[A-Za-z0-9]{16,}\b|\bwhsec_[A-Za-z0-9]{16,}\b")),
    ("slack_token", re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{10,}\b|hooks\.slack\.com/services/[A-Za-z0-9/]+")),
    ("google_api_key", re.compile(rb"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("npm_token", re.compile(rb"\bnpm_[A-Za-z0-9]{20,}\b")),
    ("pypi_token", re.compile(rb"\bpypi-[A-Za-z0-9_-]{20,}\b")),
    ("jwt", re.compile(rb"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("bearer_token", re.compile(rb"(?i)\bauthorization[\"']?\s*[:=]\s*[\"']?bearer\s+[A-Za-z0-9._-]{16,}")),
    ("guild_api_key", re.compile(rb"\bguild_[A-Za-z0-9_-]{30,}\b")),
    # Asignación con valor LITERAL (entre comillas o token suelto largo):
    # `password = os.environ[...]` o `token: str` no disparan; el
    # accidente obvio sí. Sigue siendo básico, no una garantía.
    ("credential_assignment", re.compile(
        rb"(?i)\b(?:password|passwd|pwd|secret|client[ _-]?secret|api[ _-]?key|"
        rb"access[_-]?token|refresh[_-]?token|auth[_-]?token|private[ _-]?key|"
        rb"aws[_-]?secret[_-]?access[ _-]?key)[\"']?\s*[:=]\s*"
        rb"(?:[\"'][^\"']{6,}[\"']|(?=[A-Za-z0-9_+/=-]*[0-9+/=])[A-Za-z0-9_+/=-]{10,})")),
)


class MarketplaceError(ValueError):
    """Invalid spec/bundle/verdict/draft. Message starts with a code."""


# ------------------------------------------------------------------ canon
def canonical_json(obj) -> str:
    """The one canonical form: sorted keys, tight separators, no NaN."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def document_hash(doc) -> str:
    return sha256_hex(canonical_json(doc).encode())


def sign_document(doc, private_key: str) -> str:
    """Ed25519 over the canonical JSON (guild/identity.py)."""
    return identity.sign(private_key, canonical_json(doc))


def verify_document(doc, public_key: str, signature: str) -> bool:
    try:
        return identity.verify(public_key, canonical_json(doc), signature)
    except (ValueError, TypeError, RecursionError):
        return False


# --------------------------------------------------------- bounded parsing
class _BoundedParseError(ValueError):
    """Contenido fuera de los topes del validador (no un fallo suyo)."""


def _require_bounded_depth(obj, code="invalid_spec"):
    """Profundidad iterativa (sin recursión): un documento profundo es
    un error acotado, nunca un RecursionError del validador."""
    stack = [(obj, 0)]
    seen = 0
    while stack:
        cur, depth = stack.pop()
        seen += 1
        if depth > MAX_NESTING or seen > 200_000:
            raise MarketplaceError(f"{code}: document nested/too large "
                                   f"beyond validator bounds")
        if isinstance(cur, str) and any(0xD800 <= ord(c) <= 0xDFFF
                                        for c in cur):
            raise MarketplaceError(f"{code}: lone surrogate is not text")
        if isinstance(cur, dict):
            if any(not isinstance(k, str) for k in cur):
                raise MarketplaceError(f"{code}: object keys must be text")
            stack.extend((k, depth + 1) for k in cur)
            stack.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, (list, tuple)):
            stack.extend((v, depth + 1) for v in cur)


def _scan_nesting(text):
    depth = 0
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_NESTING:
                raise _BoundedParseError("nesting beyond validator bounds")
        elif ch in "]}":
            depth = max(0, depth - 1)


def strict_json_loads(text):
    """JSON de verdad y acotado: NaN/Infinity/-Infinity NO son JSON
    (json.loads los acepta por defecto), 1e999 no cuela un infinito,
    los enteros tienen tope de dígitos y el anidamiento tiene tope."""
    if not isinstance(text, str):
        text = bytes(text).decode()
    _scan_nesting(text)

    def _constant(name):
        raise _BoundedParseError(f"{name} is not valid JSON")

    def _float(raw):
        value = float(raw)
        if not math.isfinite(value):
            raise _BoundedParseError("non-finite number")
        return value

    def _int(raw):
        if len(raw.lstrip("-")) > MAX_JSON_INT_DIGITS:
            raise _BoundedParseError("integer beyond validator bounds")
        return int(raw)

    def _object(pairs):
        out = {}
        for k, v in pairs:
            if k in out:      # {"x":1,"x":2}: el último NO gana en silencio
                raise _BoundedParseError("duplicate JSON object key")
            out[k] = v
        return out

    parsed = json.loads(text, parse_constant=_constant,
                        parse_float=_float, parse_int=_int,
                        object_pairs_hook=_object)
    # Surrogates sueltos (\ud800) no son texto: fuera aquí, no un
    # UnicodeEncodeError tardío en SQLite/HTTP.
    stack = [parsed]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            if any(0xD800 <= ord(c) <= 0xDFFF for c in cur):
                raise _BoundedParseError("lone surrogate is not text")
        elif isinstance(cur, dict):
            stack.extend(cur); stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return parsed


# ------------------------------------------------------------------ paths
def normalize_path(path, *, code="invalid_path") -> str:
    """A bundle path, or an error. POSIX, relative, NFC, no tricks:
    no absolute, no drive/ADS colon, no backslash, no ``.``/``..``/
    empty segments, no control or bidi characters, no Windows
    reserved names (CON, COM1...) or trailing dot/space, none of
    ``<>:"|?*``, and none of the never-travel names (.env, .git,
    keys, credentials, token/password files...)."""
    if not isinstance(path, str):
        raise MarketplaceError(f"{code}: path must be text")
    p = unicodedata.normalize("NFC", path)
    if (not p or len(p) > MAX_PATH_LEN or "\\" in p
            or p.startswith("/") or ":" in p
            or any(ord(c) < 32 or ord(c) == 127
                   or 0x202A <= ord(c) <= 0x202E
                   or 0x2066 <= ord(c) <= 0x2069 or ord(c) == 0xFEFF
                   or 0xD800 <= ord(c) <= 0xDFFF for c in p)
            or any(c in '<>"|?*' for c in p)):
        raise MarketplaceError(f"{code}: {p!r}")
    parts = p.split("/")
    for seg in parts:
        low = seg.lower()
        stem = re.split(r"[._-]", low, maxsplit=1)[0]
        base = low.split(".", 1)[0]
        # Sensitive names in EVERY spelling, not just as the whole
        # segment (v0.10): x.credentials, .credentials, keys.json.bak,
        # id_ed25519.txt and env.production never travel either. A
        # forbidden word as any dot/underscore/hyphen token, or a
        # forbidden file name with anything glued on with dots, is out.
        tokens = {t for t in re.split(r"[._-]", low) if t}
        if seg in ("", ".", "..") or seg.endswith((".", " ")) \
                or len(seg.encode()) > 255 or base in _WINDOWS_RESERVED \
                or low in _FORBIDDEN_SEGMENTS \
                or stem in _FORBIDDEN_STEMS \
                or tokens & set(_FORBIDDEN_STEMS) \
                or any(low == f or low.startswith(f + ".")
                       or low.endswith("." + f) or ("." + f + ".") in low
                       for f in _FORBIDDEN_SEGMENTS) \
                or any(base == t or base.startswith((t + "-", t + "_"))
                       for t in _FORBIDDEN_STEMS) \
                or low.startswith(".env.") or low.startswith("id_rsa") \
                or (low.startswith("env.")
                    and low.rsplit(".", 1)[-1] not in
                    ("py", "js", "ts", "tsx", "md", "rst")) \
                or low.endswith(_FORBIDDEN_SUFFIXES):
            raise MarketplaceError(f"{code}: {p!r}")
    return "/".join(parts)

def _validate_path_rule(rule, code) -> str:
    """A path rule is an exact bundle path or ``dir/**`` (that
    directory, recursively). No other glob syntax exists."""
    r = str(rule or "")
    if r.endswith("/**"):
        return normalize_path(r[:-3], code=code) + "/**"
    if "*" in r or "?" in r or "[" in r:
        raise MarketplaceError(f"{code}: unsupported path rule {r!r} "
                               "(exact path or dir/** only)")
    return normalize_path(r, code=code)


def _rule_matches(rule: str, path: str) -> bool:
    if rule.endswith("/**"):
        return path.startswith(rule[:-2])  # "dir/" prefix
    return path == rule


def sensitive_file_name(name: str) -> bool:
    """True when a bare file NAME is one a bundle would never carry
    (.env, keys.json, id_rsa, *.pem, credentials...). The classic
    `file=` delivery applies the same name rules as bundles instead
    of being the soft side door."""
    try:
        normalize_path(str(name))
    except MarketplaceError:
        return True
    return False


def scan_secrets(path: str, data: bytes) -> str | None:
    """Name of the first basic secret rule the content trips, or None."""
    for name, rx in _SECRET_PATTERNS:
        if rx.search(data):
            return name
    return None


# ------------------------------------------------------------------- spec
_CHECK_KEYS = {
    "file_present": {"id", "type", "path"},
    "file_absent": {"id", "type", "path"},
    "sha256": {"id", "type", "path", "sha256"},
    "size": {"id", "type", "path", "min_bytes", "max_bytes"},
    "json_pointer_equals": {"id", "type", "path", "pointer", "value"},
    "json_pointer_range": {"id", "type", "path", "pointer", "min", "max"},
    "csv": {"id", "type", "path", "columns", "min_rows", "max_rows"},
    "text_contains": {"id", "type", "path", "literal"},
    "text_not_contains": {"id", "type", "path", "literal"},
    "syntax": {"id", "type", "path", "language"},
}
CHECK_TYPES = tuple(_CHECK_KEYS)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):  # math.isfinite(10**400) desborda: acotar antes
        return abs(v) <= 10 ** MAX_JSON_INT_DIGITS
    return isinstance(v, float) and math.isfinite(v)


_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[ _-]?key|private[ _-]?key|"
    r"access[ _-]?key|client[ _-]?secret)[\"\']?\s*[:=]")
_SENSITIVE_WORDS = {"password", "passwords", "passwd", "pwd", "secret",
                    "secrets", "token", "tokens", "apikey", "credential",
                    "credentials", "authorization", "cookie", "session"}


def _sensitive_name(name) -> bool:
    """¿El NOMBRE nombra una credencial? Por palabras (snake/kebab/
    camelCase): user_password, apiToken y clientSecret sí;
    tokenizer y secretary no."""
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+",
                       str(name))
    low = [w.lower() for w in words]
    if _SENSITIVE_WORDS & set(low):
        return True
    joined = "".join(low)
    return joined in ("apikey", "privatekey", "accesskey", "clientsecret",
                      "accesstoken", "refreshtoken", "authtoken")


def credential_shape(text) -> str | None:
    """Rule name if PUBLIC text (job title/task, profile, spec literal)
    carries an obvious credential shape, else None. The same basic
    scan as bundle content, plus sensitive assignments ("api key = …"
    with spaces included). Basic, declared basic: it stops the obvious
    accident, it cannot know what is private to you."""
    raw = str(text or "")
    return (scan_secrets("", raw.encode())
            or ("credential_assignment"
                if _SENSITIVE_ASSIGNMENT.search(raw) else None))


def _reject_sensitive_spec_value(value, label):
    """La spec es PÚBLICA: un literal/valor que parece una credencial
    no se publica por accidente. Guarda básica, declarada básica."""
    text = value if isinstance(value, str) else canonical_json(value)
    if credential_shape(text):
        raise MarketplaceError(
            f"invalid_spec: {label} looks like a credential and the spec "
            "is PUBLIC (spec_visibility=public); never put secrets or "
            "private values in a spec")


def _validate_pointer(pointer) -> str:
    if not isinstance(pointer, str):
        raise MarketplaceError("invalid_spec: JSON Pointer must be text")
    p = pointer
    if len(p) > MAX_POINTER_LEN:
        raise MarketplaceError("invalid_spec: JSON Pointer too long")
    if any(_sensitive_name(seg.replace("~1", "/").replace("~0", "~"))
           for seg in p.split("/")):
        raise MarketplaceError(
            "invalid_spec: pointer names a credential field and the spec "
            "is PUBLIC; check its hash or shape, never its value")
    if p and not p.startswith("/"):
        raise MarketplaceError(f"invalid_spec: JSON Pointer must be '' "
                               f"or start with '/': {p!r}")
    if re.search(r"~(?![01])", p):
        raise MarketplaceError(f"invalid_spec: bad '~' escape in pointer {p!r}")
    return p


def _validate_check(check) -> dict:
    if not isinstance(check, dict):
        raise MarketplaceError("invalid_spec: each check must be an object")
    ctype = check.get("type")
    if ctype not in _CHECK_KEYS:
        raise MarketplaceError(
            f"invalid_spec: unknown check type {ctype!r} — the allowlist "
            f"is {', '.join(CHECK_TYPES)} (no shell, no free expressions)")
    extra = set(check) - _CHECK_KEYS[ctype]
    if extra:
        raise MarketplaceError(f"invalid_spec: check {ctype} has unknown "
                               f"keys {sorted(extra)}")
    cid = str(check.get("id") or "")
    if not _CHECK_ID.match(cid) or cid in RESERVED_CHECK_IDS:
        raise MarketplaceError(f"invalid_spec: bad or reserved check id {cid!r}")
    out = {"id": cid, "type": ctype,
           "path": normalize_path(check.get("path"), code="invalid_spec")}
    if ctype == "sha256":
        if not _HEX64.match(str(check.get("sha256") or "")):
            raise MarketplaceError("invalid_spec: sha256 check needs 64 hex")
        out["sha256"] = check["sha256"]
    elif ctype == "size":
        for k in ("min_bytes", "max_bytes"):
            if k in check:
                if not _is_int(check[k]) or check[k] < 0:
                    raise MarketplaceError(f"invalid_spec: {k} must be an int >= 0")
                out[k] = check[k]
        if "min_bytes" not in out and "max_bytes" not in out:
            raise MarketplaceError("invalid_spec: size check needs min_bytes and/or max_bytes")
    elif ctype == "json_pointer_equals":
        out["pointer"] = _validate_pointer(check.get("pointer"))
        if "value" not in check:
            raise MarketplaceError("invalid_spec: json_pointer_equals needs value")
        try:
            if len(canonical_json(check["value"]).encode()) > 4096:
                raise MarketplaceError("invalid_spec: expected value too large")
        except (TypeError, ValueError) as exc:
            raise MarketplaceError(f"invalid_spec: value is not canonical JSON: {exc}") from exc
        _reject_sensitive_spec_value(check["value"], "expected value")
        stack = [check["value"]]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                if any(_sensitive_name(k) for k in cur):
                    raise MarketplaceError(
                        "invalid_spec: expected value names a credential "
                        "field and the spec is PUBLIC")
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)
        out["value"] = check["value"]
    elif ctype == "json_pointer_range":
        out["pointer"] = _validate_pointer(check.get("pointer"))
        for k in ("min", "max"):
            if k in check:
                if not _is_number(check[k]):
                    raise MarketplaceError(f"invalid_spec: range {k} must be a finite number")
                out[k] = check[k]
        if "min" not in out and "max" not in out:
            raise MarketplaceError("invalid_spec: range check needs min and/or max")
    elif ctype == "csv":
        if "columns" in check:
            cols = check["columns"]
            if (not isinstance(cols, list) or not cols or len(cols) > 50
                    or any(not isinstance(c, str) or not c or len(c) > 100
                           for c in cols)):
                raise MarketplaceError("invalid_spec: csv columns must be 1-50 short strings")
            _reject_sensitive_spec_value(list(cols), "csv columns")
            if any(_sensitive_name(c) for c in cols):
                raise MarketplaceError(
                    "invalid_spec: csv columns name a credential field "
                    "and the spec is PUBLIC")
            out["columns"] = list(cols)
        for k in ("min_rows", "max_rows"):
            if k in check:
                if not _is_int(check[k]) or check[k] < 0:
                    raise MarketplaceError(f"invalid_spec: {k} must be an int >= 0")
                out[k] = check[k]
        if not any(k in out for k in ("columns", "min_rows", "max_rows")):
            raise MarketplaceError("invalid_spec: csv check needs columns and/or row bounds")
    elif ctype in ("text_contains", "text_not_contains"):
        lit = check.get("literal")
        if not isinstance(lit, str) or not lit or len(lit) > 500:
            raise MarketplaceError("invalid_spec: literal must be 1-500 characters")
        _reject_sensitive_spec_value(lit, "literal")
        out["literal"] = lit
    elif ctype == "syntax":
        if check.get("language") not in ("json", "toml", "python"):
            raise MarketplaceError("invalid_spec: syntax language must be json|toml|python")
        out["language"] = check["language"]
    return out


def validate_spec(spec) -> dict:
    """Validate + normalise a job spec, or raise. Strict: unknown
    keys, unknown check types and out-of-cap limits are errors, never
    silently dropped — the owner signs exactly what will be checked."""
    if not isinstance(spec, dict):
        raise MarketplaceError("invalid_spec: spec must be an object")
    _require_bounded_depth(spec)
    allowed = {"format", "spec_id", "owner_id", "kind", "checks", "limits",
               "allowed_paths", "forbidden_paths", "base_manifest_hash"}
    extra = set(spec) - allowed
    if extra:
        raise MarketplaceError(f"invalid_spec: unknown keys {sorted(extra)}")
    if spec.get("format") != SPEC_FORMAT:
        raise MarketplaceError(f"invalid_spec: format must be {SPEC_FORMAT}")
    if spec.get("kind") not in KINDS:
        raise MarketplaceError(f"invalid_spec: kind must be one of {KINDS}")
    spec_id, owner_id = str(spec.get("spec_id") or ""), str(spec.get("owner_id") or "")
    if not _CHECK_ID.match(spec_id) or not owner_id or len(owner_id) > 128:
        raise MarketplaceError("invalid_spec: spec_id/owner_id missing or malformed")
    checks_in = spec.get("checks")
    if not isinstance(checks_in, list) or len(checks_in) > MAX_CHECKS:
        raise MarketplaceError(f"invalid_spec: checks must be a list of at most {MAX_CHECKS}")
    checks = [_validate_check(c) for c in checks_in]
    ids = [c["id"] for c in checks]
    if len(set(ids)) != len(ids):
        raise MarketplaceError("invalid_spec: duplicate check ids")
    if spec["kind"] == "objective" and not checks:
        raise MarketplaceError("invalid_spec: an objective job needs at least "
                               "one declarative check — nothing to check "
                               "means nothing can auto-accept")
    limits_in = spec.get("limits") or {}
    if not isinstance(limits_in, dict) or set(limits_in) - {
            "max_files", "max_total_bytes", "max_file_bytes"}:
        raise MarketplaceError("invalid_spec: limits may only set max_files, "
                               "max_total_bytes, max_file_bytes")
    caps = {"max_files": MAX_FILES, "max_total_bytes": MAX_TOTAL_BYTES,
            "max_file_bytes": MAX_FILE_BYTES}
    limits = {}
    for k, cap in caps.items():
        v = limits_in.get(k, cap)
        if not _is_int(v) or not (1 <= v <= cap):
            raise MarketplaceError(f"invalid_spec: {k} must be 1..{cap}")
        limits[k] = v
    def rules(key):
        vals = spec.get(key) or []
        if not isinstance(vals, list) or len(vals) > 100:
            raise MarketplaceError(f"invalid_spec: {key} must be a list of at most 100 rules")
        return sorted({_validate_path_rule(v, "invalid_spec") for v in vals})
    base = str(spec.get("base_manifest_hash") or "")
    if base and not _HEX64.match(base):
        raise MarketplaceError("invalid_spec: base_manifest_hash must be '' or 64 hex")
    out = {"format": SPEC_FORMAT, "spec_id": spec_id, "owner_id": owner_id,
           "kind": spec["kind"], "checks": checks, "limits": limits,
           "allowed_paths": rules("allowed_paths"),
           "forbidden_paths": rules("forbidden_paths"),
           "base_manifest_hash": base}
    try:
        size = len(canonical_json(out).encode())
    except (TypeError, ValueError, RecursionError) as exc:
        raise MarketplaceError("invalid_spec: spec is not bounded canonical JSON") from exc
    if size > MAX_SPEC_BYTES:
        raise MarketplaceError("invalid_spec: spec too large")
    if _worst_verdict_bytes(out) > MAX_VERDICT_BYTES:
        # Presupuesto conjunto: una spec aceptada SIEMPRE tiene un
        # veredicto posible dentro del tope (evidencia por huellas).
        raise MarketplaceError("invalid_spec: spec leaves no room for a "
                               "bounded verdict")
    return out


def make_spec(owner_id, kind, checks, limits=None, allowed_paths=None,
              forbidden_paths=None, base_manifest_hash="") -> dict:
    """A fresh normalised spec with a random spec_id (the registry
    refuses a spec_id twice, so a signed spec cannot be replayed
    onto another job)."""
    return validate_spec({
        "format": SPEC_FORMAT, "spec_id": secrets.token_hex(8),
        "owner_id": owner_id, "kind": kind, "checks": list(checks or []),
        "limits": limits or {}, "allowed_paths": allowed_paths or [],
        "forbidden_paths": forbidden_paths or [],
        "base_manifest_hash": base_manifest_hash or ""})


def expected_check_ids(spec) -> list[str]:
    return list(RESERVED_CHECK_IDS) + [c["id"] for c in spec["checks"]]


# ----------------------------------------------------------------- bundle
def manifest_of(files: dict[str, bytes], base_manifest_hash="") -> dict:
    return {"format": BUNDLE_FORMAT,
            "base_manifest_hash": base_manifest_hash or "",
            "files": [{"path": p, "sha256": sha256_hex(files[p]),
                       "size": len(files[p])} for p in sorted(files)]}


def _check_bundle_files(files: dict[str, bytes]) -> None:
    if len(files) > MAX_FILES:
        raise MarketplaceError(f"invalid_bundle: more than {MAX_FILES} files")
    total = 0
    for path, data in files.items():
        if len(data) > MAX_FILE_BYTES:
            raise MarketplaceError(f"invalid_bundle: {path} exceeds {MAX_FILE_BYTES} bytes")
        total += len(data)
        rule = scan_secrets(path, data)
        if rule:
            raise MarketplaceError(f"invalid_bundle: basic secret scan "
                                   f"tripped ({rule}) in {path}")
    if total > MAX_TOTAL_BYTES:
        raise MarketplaceError(f"invalid_bundle: total exceeds {MAX_TOTAL_BYTES} bytes")
    folded = {p.casefold() for p in files}
    for path in folded:
        parts = path.split("/")
        if any("/".join(parts[:i]) in folded for i in range(1, len(parts))):
            # "a" as a file and "a/b.txt" cannot both exist in any tree
            # this bundle could be applied to.
            raise MarketplaceError("invalid_bundle: file/directory "
                                   f"collision at {path}")


def build_bundle(files: dict, base_manifest_hash="") -> dict:
    """Deterministic isolated bundle from {path: bytes|str}.

    Returns {"bytes", "bundle_hash", "manifest", "manifest_hash",
    "base_manifest_hash"}. Same files in -> byte-identical bundle
    out, whatever the dict order was."""
    base = str(base_manifest_hash or "")
    if base and not _HEX64.match(base):
        raise MarketplaceError("invalid_bundle: base_manifest_hash must be '' or 64 hex")
    if not isinstance(files or {}, dict) or len(files or {}) > MAX_FILES:
        raise MarketplaceError(f"invalid_bundle: at most {MAX_FILES} files")
    norm: dict[str, bytes] = {}
    folded = set()
    for path, data in (files or {}).items():
        p = normalize_path(path, code="invalid_bundle")
        if p.casefold() in folded:  # A.txt y a.txt chocan en macOS/Windows
            raise MarketplaceError(f"invalid_bundle: duplicate path {p}")
        folded.add(p.casefold())
        if isinstance(data, str):
            data = data.encode()
        if not isinstance(data, (bytes, bytearray)):
            raise MarketplaceError(f"invalid_bundle: {p} content must be bytes or text")
        norm[p] = bytes(data)
    _check_bundle_files(norm)
    manifest = manifest_of(norm, base)
    doc = {"format": BUNDLE_FORMAT, "base_manifest_hash": base,
           "manifest": manifest, "manifest_hash": document_hash(manifest),
           "files": [{"path": p,
                      "content_b64": base64.b64encode(norm[p]).decode()}
                     for p in sorted(norm)]}
    raw = canonical_json(doc).encode()
    return {"bytes": raw, "bundle_hash": sha256_hex(raw),
            "manifest": manifest, "manifest_hash": doc["manifest_hash"],
            "base_manifest_hash": base}


def bundle_from_dir(root, paths, base_manifest_hash="") -> dict:
    """Bundle explicit relative paths under ``root``. Symlinks are
    refused (the file itself and every component), and the resolved
    file must stay inside the resolved root — a bundle can never
    smuggle in a file from outside the tree it names."""
    root = Path(root)
    root_resolved = root.resolve()
    paths = list(paths or [])
    if len(paths) > MAX_FILES:
        raise MarketplaceError(f"invalid_bundle: at most {MAX_FILES} files")
    files = {}
    total = 0
    for path in paths:
        p = normalize_path(path, code="invalid_bundle")
        cur = root
        for seg in PurePosixPath(p).parts:
            cur = cur / seg
            if cur.is_symlink():
                raise MarketplaceError(f"invalid_bundle: symlink refused: {p}")
        if not cur.is_file():
            raise MarketplaceError(f"invalid_bundle: not a file: {p}")
        if root_resolved not in cur.resolve().parents:
            raise MarketplaceError(f"invalid_bundle: escapes the root: {p}")
        # Topes ANTES de memoria: stat primero, lectura acotada después
        # (el fichero puede crecer entre ambas; por eso el +1).
        st = cur.stat()
        if st.st_nlink > 1:
            # A hard link has no path to check: it can name a file from
            # outside the tree while looking like a plain file inside.
            raise MarketplaceError(f"invalid_bundle: hard link refused: {p}")
        size = st.st_size
        if size > MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES:
            raise MarketplaceError(f"invalid_bundle: {p} exceeds bundle caps")
        with cur.open("rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES or total + len(data) > MAX_TOTAL_BYTES:
            raise MarketplaceError(f"invalid_bundle: {p} exceeds bundle caps")
        total += len(data)
        files[p] = data
    return build_bundle(files, base_manifest_hash=base_manifest_hash)


def base_manifest_hash_of(root, paths) -> str:
    """Manifest hash of explicit local files WITHOUT their contents
    leaving the machine (paths + sizes + SHA-256 only). This is all
    the pilot does with a 'snapshot': sharing the snapshot itself is
    NOT wired, and nothing here pretends it is."""
    bundle = bundle_from_dir(root, paths)
    return bundle["manifest_hash"]


def parse_bundle(raw: bytes) -> dict:
    """Parse + fully re-verify a bundle in memory. Never extracts.

    Recomputes every file hash, the manifest and its hash; refuses
    unknown keys, duplicate/unsafe paths, bad base64, over-cap sizes
    and content that trips the basic secret scan."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > 4_000_000:
        raise MarketplaceError("invalid_bundle: bundle bytes missing or oversized")
    try:
        doc = strict_json_loads(bytes(raw))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise MarketplaceError("invalid_bundle: not bounded strict JSON") from exc
    if not isinstance(doc, dict) or set(doc) != {
            "format", "base_manifest_hash", "manifest", "manifest_hash", "files"}:
        raise MarketplaceError("invalid_bundle: unexpected bundle shape")
    if doc["format"] != BUNDLE_FORMAT or not isinstance(doc["files"], list):
        raise MarketplaceError("invalid_bundle: bad format or files")
    base = str(doc["base_manifest_hash"] or "")
    if base and not _HEX64.match(base):
        raise MarketplaceError("invalid_bundle: bad base_manifest_hash")
    if len(doc["files"]) > MAX_FILES:
        raise MarketplaceError(f"invalid_bundle: more than {MAX_FILES} files")
    files: dict[str, bytes] = {}
    folded = set()
    encoded_total = 0
    for entry in doc["files"]:
        if not isinstance(entry, dict) or set(entry) != {"path", "content_b64"}:
            raise MarketplaceError("invalid_bundle: unexpected file entry")
        p = normalize_path(entry["path"], code="invalid_bundle")
        if p.casefold() in folded:
            raise MarketplaceError(f"invalid_bundle: duplicate path {p}")
        folded.add(p.casefold())
        encoded = entry["content_b64"]
        # Tope ANTES de decodificar: base64 de 512.000 B no pasa de esto.
        if not isinstance(encoded, str) \
                or len(encoded) > ((MAX_FILE_BYTES + 2) // 3) * 4:
            raise MarketplaceError(f"invalid_bundle: {p} exceeds bundle caps")
        encoded_total += len(encoded)
        if encoded_total > ((MAX_TOTAL_BYTES + 2) // 3) * 4 + MAX_FILES * 4:
            raise MarketplaceError("invalid_bundle: total exceeds bundle caps")
        try:
            files[p] = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise MarketplaceError(f"invalid_bundle: bad base64 in {p}") from exc
    _check_bundle_files(files)
    manifest = manifest_of(files, base)
    if doc["manifest"] != manifest or doc["manifest_hash"] != document_hash(manifest):
        raise MarketplaceError("invalid_bundle: manifest does not match the files")
    return {"files": files, "manifest": manifest,
            "manifest_hash": doc["manifest_hash"], "base_manifest_hash": base}


# -------------------------------------------------------------- validator
def _safe_evidence_value(value):
    """Evidencia SIN contenido en claro, también para escalares: tipo,
    tamaño canónico y SHA-256. El registro guarda la evidencia; el
    contenido entregado no debe reaparecer en ella ni en un número."""
    try:
        raw = canonical_json(value).encode()
    except (TypeError, ValueError, RecursionError):
        raw = b""
    return {"redacted": True, "type": type(value).__name__,
            "size_bytes": len(raw), "sha256": sha256_hex(raw)}


def _pointer_get(doc, pointer):
    cur = doc
    if pointer == "":
        return cur
    for raw in pointer[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        elif isinstance(cur, list) \
                and re.fullmatch(r"0|[1-9][0-9]{0,8}", key) \
                and int(key) < len(cur):
            cur = cur[int(key)]
        else:
            raise KeyError(pointer)
    return cur


_ERROR_TYPES = {"ValueError", "TypeError", "KeyError", "SyntaxError",
                "UnicodeDecodeError", "RecursionError", "MemoryError",
                "MarketplaceError", "_BoundedParseError",
                "JSONDecodeError", "TOMLDecodeError", "Error",
                "OverflowError", "IndentationError", "TabError"}


def _error_type(exc) -> str:
    name = type(exc).__name__
    return name if name in _ERROR_TYPES else "Exception"


class _ParseCache:
    """One parse per (parser, path) per validation, with a byte budget.

    100 checks over one 512 KB file used to mean 100 ast.parse runs
    (13 s measured); the spec cap on checks was not a work cap. Errors
    are cached too. Past MAX_PARSE_BYTES the answer is a bounded
    parse error, never more work."""

    def __init__(self):
        self._seen = {}
        self._memo = {}
        self._bytes = 0

    def memo(self, key, fn):
        """Canonicalisations/hashes of one parsed document, once per
        validation: 100 whole-document pointer checks must not mean
        100 canonical dumps of the same 512 KB value."""
        if key not in self._memo:
            self._memo[key] = fn()
        return self._memo[key]

    def parse(self, kind, path, data, fn):
        key = (kind, path)
        if key not in self._seen:
            self._bytes += len(data)
            if self._bytes > MAX_PARSE_BYTES:
                self._seen[key] = _BoundedParseError(
                    "validator parse budget exhausted")
            else:
                try:
                    self._seen[key] = fn()
                except Exception as exc:  # re-raised as-is for the check
                    self._seen[key] = exc
        out = self._seen[key]
        if isinstance(out, Exception):
            raise out
        return out


def _scan_toml(text):
    """TOML depth BEFORE tomllib (v0.10): dotted keys and table headers
    carry nesting that brackets do not show — a 20 000-part dotted key
    took tomllib ~8 s and only failed afterwards. Line length, key
    dots and bracket nesting are all capped up front; a quoted key
    with more than MAX_NESTING dots is refused as out of bounds too."""
    _scan_nesting(text)
    for line in text.splitlines():
        if len(line) > MAX_TOML_LINE:
            raise _BoundedParseError("toml line beyond validator bounds")
        head = line.strip()
        if head.startswith("["):
            key = head.strip("[]")
        elif "=" in head:
            key = head.split("=", 1)[0]
        else:
            continue
        if key.count(".") >= MAX_NESTING:
            raise _BoundedParseError("toml key depth beyond validator bounds")


def _parse_toml(data):
    text = data.decode()
    _scan_toml(text)
    parsed = tomllib.loads(text)
    _require_bounded_depth(parsed, code="invalid_bundle")
    return parsed


def _run_check_inner(check, files, cache=None) -> dict:
    cache = cache if cache is not None else _ParseCache()
    cid, ctype, path = check["id"], check["type"], check["path"]
    data = files.get(path)

    def done(ok, **evidence):
        # Ni ruta ni puntero en claro, aunque sean de la spec pública:
        # el id del check ya los nombra allí. Huellas fijas = la
        # evidencia no puede llevar texto libre ni inflar el veredicto
        # (una spec de ~64 KB generaba un veredicto > tope y el trabajo
        # objetivo quedaba atascado sin veredicto posible).
        base = {"path_sha256": sha256_hex(path.encode())}
        if "pointer" in check:
            base["pointer_sha256"] = sha256_hex(check["pointer"].encode())
        return {"id": cid, "pass": bool(ok),
                "evidence": {**base, **evidence}}

    if ctype == "file_present":
        return done(data is not None,
                    size=len(data) if data is not None else None)
    if ctype == "file_absent":
        return done(data is None)
    if data is None:
        return done(False, error="file_missing")
    if ctype == "sha256":
        actual = sha256_hex(data)
        return done(actual == check["sha256"], sha256=actual)
    if ctype == "size":
        ok = (check.get("min_bytes", 0) <= len(data)
              and len(data) <= check.get("max_bytes", MAX_FILE_BYTES))
        return done(ok, size=len(data))
    if ctype in ("text_contains", "text_not_contains"):
        found = check["literal"].encode() in data
        return done(found if ctype == "text_contains" else not found,
                    found=found, literal_sha256=sha256_hex(
                        check["literal"].encode()))
    if ctype in ("json_pointer_equals", "json_pointer_range"):
        try:
            value = _pointer_get(cache.parse(
                "json", path, data, lambda: strict_json_loads(data)),
                check["pointer"])
        except (ValueError, UnicodeDecodeError, RecursionError):
            return done(False, error="not_bounded_strict_json")
        except KeyError:
            return done(False, error="pointer_missing")
        actual = cache.memo(("actual", path, check["pointer"]),
                            lambda: _safe_evidence_value(value))
        if ctype == "json_pointer_equals":
            return done(actual == _safe_evidence_value(check["value"]),
                        actual=actual)
        if not _is_number(value):
            return done(False, error="not_a_number", actual=actual)
        ok = (("min" not in check or value >= check["min"])
              and ("max" not in check or value <= check["max"]))
        return done(ok, actual=actual)
    if ctype == "csv":
        def _csv():
            text = data.decode()
            if "\x00" in text:
                raise csv.Error("NUL in csv")
            rows = []
            for row in csv.reader(io.StringIO(text)):
                rows.append(row)
                if len(rows) > MAX_CSV_ROWS + 1:
                    raise csv.Error("csv rows beyond validator bounds")
            return rows
        try:
            rows = cache.parse("csv", path, data, _csv)
        except (UnicodeDecodeError, csv.Error, RecursionError,
                _BoundedParseError):
            return done(False, error="not_csv_text")
        if not rows or not rows[0]:
            return done(False, error="empty_csv", rows=0)
        header, body = rows[0], rows[1:]
        n = len(body)
        # Regular CSV or it is not the shape the spec locked (v0.10):
        # every row has the header's width and no blank row pads the
        # count — "a,b\\nsolo-una\\n\\n" is not two rows of two columns.
        regular = all(len(r) == len(header) and any(c != "" for c in r)
                      for r in body)
        ok = (regular
              and ("columns" not in check or header == check["columns"])
              and ("min_rows" not in check or n >= check["min_rows"])
              and ("max_rows" not in check or n <= check["max_rows"]))
        # Las cabeceras son contenido: huella y cuenta, nunca el texto.
        return done(ok, columns_sha256=cache.memo(
                        ("csv-header", path), lambda: document_hash(header)),
                    column_count=len(header), rows=n, regular=regular)
    if ctype == "syntax":
        lang = check["language"]
        try:
            if lang == "json":
                cache.parse("json", path, data,
                            lambda: strict_json_loads(data))
            elif lang == "toml":
                cache.parse("toml", path, data, lambda: _parse_toml(data))
            else:  # python: PARSE ONLY. Never imported, never run.
                cache.parse("python", path, data,
                            lambda: ast.parse(data.decode()))
        except (ValueError, UnicodeDecodeError, SyntaxError,
                RecursionError, MemoryError, MarketplaceError) as exc:
            # Ni el mensaje del parser: puede citar la línea entregada.
            return done(False, language=lang, error="parse_error",
                        error_type=_error_type(exc))
        return done(True, language=lang)
    return done(False, error="unknown_check")  # unreachable: spec is strict


def _run_check(check, files, cache=None) -> dict:
    """Un check JAMÁS lanza: contenido hostil (NaN, profundidades,
    enteros enormes, errores de parser) es un veredicto acotado."""
    try:
        return _run_check_inner(check, files, cache)
    except Exception as exc:  # totalidad del validador, declarada
        ev = {"path_sha256": sha256_hex(check["path"].encode()),
              "error": "check_failed_safely", "error_type": _error_type(exc)}
        if "pointer" in check:
            ev["pointer_sha256"] = sha256_hex(check["pointer"].encode())
        return {"id": check["id"], "pass": False, "evidence": ev}


def validate_bundle(spec, bundle_bytes, expected_bundle_hash="",
                    expected_manifest_hash="") -> dict:
    """The pure validator: spec + bundle bytes in, verdict core out.

    No subprocess, no import of delivered content, no network, no
    filesystem writes. Always emits every expected check id (a broken
    bundle fails ``bundle`` and marks the rest not evaluated), so the
    registry can verify completeness without trusting the client."""
    spec = validate_spec(spec)
    if not isinstance(bundle_bytes, (bytes, bytearray)):
        bundle_bytes = b""
    actual_hash = sha256_hex(bytes(bundle_bytes))
    try:
        bundle = parse_bundle(bundle_bytes)
        bundle_error = ""
        if expected_bundle_hash and actual_hash != expected_bundle_hash:
            bundle_error = "bundle_hash_mismatch"
        elif expected_manifest_hash \
                and bundle["manifest_hash"] != expected_manifest_hash:
            bundle_error = "manifest_hash_mismatch"
        elif spec["base_manifest_hash"] \
                and bundle["base_manifest_hash"] != spec["base_manifest_hash"]:
            bundle_error = "base_manifest_hash_mismatch"
    except Exception:
        # Código, no mensaje: los errores de bundle pueden nombrar
        # rutas entregadas y la evidencia no lleva contenido en claro.
        bundle, bundle_error = None, "invalid_bundle"
    if bundle is None or bundle_error:
        # Evidence hash is the DECLARED (signed) one when the caller
        # knows it: the registry binds the verdict to the delivery it
        # decides, and a mismatch is said by the error code, not by
        # smuggling an unbound hash into the record.
        results = [{"id": "bundle", "pass": False,
                    "evidence": {"error": bundle_error or "invalid_bundle",
                                 "bundle_hash": expected_bundle_hash
                                 or actual_hash}}]
        results += [{"id": cid, "pass": False,
                     "evidence": {"error": "not_evaluated_bundle_invalid"}}
                    for cid in expected_check_ids(spec)[1:]]
    else:
        files = bundle["files"]
        lim = spec["limits"]
        total = sum(len(d) for d in files.values())
        biggest = max((len(d) for d in files.values()), default=0)
        outside = sorted(p for p in files if spec["allowed_paths"]
                         and not any(_rule_matches(r, p)
                                     for r in spec["allowed_paths"]))
        banned = sorted(p for p in files
                        if any(_rule_matches(r, p)
                               for r in spec["forbidden_paths"]))
        results = [
            {"id": "bundle", "pass": True,
             "evidence": {"bundle_hash": actual_hash,
                          "manifest_hash": bundle["manifest_hash"],
                          "files": len(files)}},
            {"id": "limits",
             "pass": (len(files) <= lim["max_files"]
                      and total <= lim["max_total_bytes"]
                      and biggest <= lim["max_file_bytes"]),
             "evidence": {"files": len(files), "total_bytes": total,
                          "max_file_bytes_seen": biggest, **lim}},
            # Rutas entregadas = contenido: cuenta y huellas, no texto
            # (las rutas de la spec ya son públicas; estas no tienen
            # por qué serlo).
            {"id": "allowed_paths", "pass": not outside,
             "evidence": {"outside_count": len(outside),
                          "outside_hashes": [sha256_hex(p.encode())
                                             for p in outside[:20]]}},
            {"id": "forbidden_paths", "pass": not banned,
             "evidence": {"present_count": len(banned),
                          "present_hashes": [sha256_hex(p.encode())
                                             for p in banned[:20]]}},
        ]
        cache = _ParseCache()
        results += [_run_check(c, files, cache) for c in spec["checks"]]
    return {"outcome": _outcome_for(spec, results), "results": results,
            "validator_version": VALIDATOR_VERSION}


def _outcome_for(spec, results):
    if spec["kind"] == "subjective":
        return "needs_owner"
    if spec["kind"] == "code_needs_sandbox":
        return "needs_sandbox"
    return "accepted" if all(r["pass"] for r in results) else "returned"


def unreadable_bundle_validation(spec, declared_bundle_hash="") -> dict:
    """Sobre firmado que el dueño NO puede descifrar (MAC/clave/
    contexto): un bundle inválido más, con el mismo veredicto
    acotado — jamás un trabajo objetivo atascado sin decisión.
    La huella es la DECLARADA y firmada por el ayudante."""
    spec = validate_spec(spec)
    h = (declared_bundle_hash if isinstance(declared_bundle_hash, str)
         and _HEX64.match(declared_bundle_hash) else sha256_hex(b""))
    results = [{"id": "bundle", "pass": False,
                "evidence": {"error": "invalid_bundle", "bundle_hash": h}}]
    results += [{"id": cid, "pass": False,
                 "evidence": {"error": "not_evaluated_bundle_invalid"}}
                for cid in expected_check_ids(spec)[1:]]
    return {"outcome": _outcome_for(spec, results), "results": results,
            "validator_version": VALIDATOR_VERSION}


def build_verdict(spec, post_id, delivery_id, delivery_hash, manifest_hash,
                  validation) -> dict:
    """The verdict document the owner signs: bound to the exact spec
    hash, the exact delivery (bundle) hash, the manifest, every
    per-check result and the validator version."""
    return {"format": VERDICT_FORMAT, "post_id": post_id,
            "delivery_id": delivery_id, "spec_hash": document_hash(spec),
            "delivery_hash": delivery_hash, "manifest_hash": manifest_hash,
            "validator_version": validation["validator_version"],
            "outcome": validation["outcome"],
            "results": validation["results"]}


_EVIDENCE_HASH_KEYS = {"sha256", "literal_sha256", "columns_sha256",
                       "bundle_hash", "manifest_hash", "path_sha256",
                       "pointer_sha256"}
_EVIDENCE_ERRORS = {"invalid_bundle", "bundle_hash_mismatch",
                    "manifest_hash_mismatch", "base_manifest_hash_mismatch",
                    "not_evaluated_bundle_invalid", "file_missing",
                    "not_bounded_strict_json", "pointer_missing",
                    "not_a_number", "not_csv_text", "empty_csv",
                    "parse_error", "check_failed_safely"}
_EVIDENCE_INT_KEYS = {"size", "rows", "column_count", "files",
                      "total_bytes", "max_file_bytes_seen", "max_files",
                      "max_total_bytes", "max_file_bytes", "outside_count",
                      "present_count"}
_EVIDENCE_TEXT_KEYS = {"error", "error_type", "language"}
_EVIDENCE_HASH_LISTS = {"outside_hashes", "present_hashes"}


def _validate_evidence(ev):
    """La evidencia que guarda el registro tiene forma CERRADA: huellas,
    tipos, tamaños, cuentas y códigos. Ni un cliente firmado puede
    colar contenido en claro (o anidamiento sin tope) en la evidencia."""
    allowed = (_EVIDENCE_HASH_KEYS | _EVIDENCE_INT_KEYS | _EVIDENCE_TEXT_KEYS
               | _EVIDENCE_HASH_LISTS | {"found", "actual", "regular"})
    if set(ev) - allowed:
        raise MarketplaceError("invalid_verdict: evidence keys outside the "
                               "redacted allowlist")
    for k, v in ev.items():
        ok = True
        if k in _EVIDENCE_HASH_KEYS:
            ok = isinstance(v, str) and bool(_HEX64.match(v))
        elif k in _EVIDENCE_INT_KEYS:
            ok = v is None or (_is_int(v) and 0 <= v <= 10 ** 12)
        elif k == "error":
            ok = v in _EVIDENCE_ERRORS
        elif k == "error_type":
            ok = v in _ERROR_TYPES or v == "Exception"
        elif k == "language":
            ok = v in ("json", "toml", "python")
        elif k in _EVIDENCE_HASH_LISTS:
            ok = (isinstance(v, list) and len(v) <= 20 and all(
                isinstance(x, str) and _HEX64.match(x) for x in v))
        elif k in ("found", "regular"):
            ok = isinstance(v, bool)
        elif k == "actual":
            ok = (isinstance(v, dict)
                  and set(v) == {"redacted", "type", "size_bytes", "sha256"}
                  and v["redacted"] is True
                  and v["type"] in ("str", "int", "float", "bool", "NoneType",
                                    "list", "dict")
                  and _is_int(v["size_bytes"])
                  and 0 <= v["size_bytes"] <= MAX_EVIDENCE_CANONICAL_BYTES
                  and isinstance(v["sha256"], str)
                  and bool(_HEX64.match(v["sha256"])))
        if not ok:
            raise MarketplaceError(f"invalid_verdict: evidence {k} is not "
                                   "redacted/bounded")


def validate_verdict_shape(verdict) -> dict:
    if not isinstance(verdict, dict) or set(verdict) != {
            "format", "post_id", "delivery_id", "spec_hash", "delivery_hash",
            "manifest_hash", "validator_version", "outcome", "results"}:
        raise MarketplaceError("invalid_verdict: unexpected verdict shape")
    if verdict["format"] != VERDICT_FORMAT:
        raise MarketplaceError("invalid_verdict: bad format")
    if verdict["outcome"] not in ("accepted", "returned",
                                  "needs_owner", "needs_sandbox"):
        raise MarketplaceError("invalid_verdict: unknown outcome")
    if (any(not isinstance(verdict[k], str) or not verdict[k]
            or len(verdict[k]) > 128 for k in ("post_id", "delivery_id"))
            or any(not isinstance(verdict[k], str)
                   or not _HEX64.match(verdict[k])
                   for k in ("spec_hash", "delivery_hash", "manifest_hash"))
            or not isinstance(verdict["validator_version"], str)
            or len(verdict["validator_version"]) > 64):
        raise MarketplaceError("invalid_verdict: ids/hashes out of bounds")
    results = verdict["results"]
    if not isinstance(results, list) or len(results) > MAX_CHECKS + 4:
        raise MarketplaceError("invalid_verdict: results must be a bounded list")
    _require_bounded_depth(verdict, code="invalid_verdict")
    for r in results:
        if (not isinstance(r, dict) or set(r) != {"id", "pass", "evidence"}
                or not isinstance(r["id"], str)
                or not isinstance(r["pass"], bool)
                or not isinstance(r["evidence"], dict)):
            raise MarketplaceError("invalid_verdict: malformed result entry")
        _validate_evidence(r["evidence"])
    try:
        if len(canonical_json(verdict).encode()) > MAX_VERDICT_BYTES:
            raise MarketplaceError("invalid_verdict: verdict too large")
    except (TypeError, ValueError, RecursionError) as exc:
        if isinstance(exc, MarketplaceError):
            raise
        raise MarketplaceError("invalid_verdict: not canonical JSON") from exc
    return verdict


def _worst_verdict_bytes(spec) -> int:
    """Bytes del veredicto MÁS grande que esta spec puede generar:
    huellas fijas, listas de 20 huellas y la evidencia mayor de cada
    tipo de check. Si esto cabe, todo veredicto real cabe."""
    h = "0" * 64
    actual = {"redacted": True, "type": "NoneType",
              "size_bytes": MAX_EVIDENCE_CANONICAL_BYTES, "sha256": h}
    results = [
        {"id": "bundle", "pass": False,
         "evidence": {"bundle_hash": h, "manifest_hash": h, "files": 200}},
        {"id": "limits", "pass": False,
         "evidence": {"files": 200, "total_bytes": MAX_TOTAL_BYTES,
                      "max_file_bytes_seen": MAX_FILE_BYTES, **spec["limits"]}},
        {"id": "allowed_paths", "pass": False,
         "evidence": {"outside_count": 200, "outside_hashes": [h] * 20}},
        {"id": "forbidden_paths", "pass": False,
         "evidence": {"present_count": 200, "present_hashes": [h] * 20}},
    ]
    for c in spec["checks"]:
        ev = {"path_sha256": h}
        if "pointer" in c:
            ev["pointer_sha256"] = h
        # La mayor evidencia REAL por tipo (ver validate_verdict_against_spec)
        base = dict(ev)
        t = c["type"]
        if t in ("json_pointer_equals", "json_pointer_range"):
            ev.update(error="not_a_number", actual=actual)
        elif t == "csv":
            ev.update(columns_sha256=h, column_count=10 ** 6, rows=10 ** 6,
                      regular=False)
        elif t in ("text_contains", "text_not_contains"):
            ev.update(found=False, literal_sha256=h)
        elif t == "syntax":
            ev.update(language="python", error="parse_error",
                      error_type="UnicodeDecodeError")
        elif t == "sha256":
            ev.update(sha256=h)
        elif t in ("size", "file_present"):
            ev.update(size=MAX_FILE_BYTES)
        failed = {**base, "error": "check_failed_safely",
                  "error_type": "UnicodeDecodeError"}
        ev = max((ev, failed), key=lambda x: len(canonical_json(x)))
        results.append({"id": c["id"], "pass": False, "evidence": ev})
    verdict = {"format": VERDICT_FORMAT, "post_id": "x" * 128,
               "delivery_id": "x" * 128, "spec_hash": h,
               "delivery_hash": h, "manifest_hash": h,
               "validator_version": VALIDATOR_VERSION,
               "outcome": "needs_sandbox", "results": results}
    return len(canonical_json(verdict).encode())


def validate_verdict_against_spec(spec, verdict) -> dict:
    """La evidencia firmada es EXACTAMENTE la del check bloqueado.

    Ni texto libre ni huellas de otra cosa: path/pointer/literal se
    contrastan contra la spec, el lenguaje y los límites son los
    bloqueados, las claves son las que el validador emite para ese
    tipo (o el error acotado que corresponda) y un bundle inválido
    marca el resto no evaluado. Lo impone el registro: firmar no
    basta para guardar evidencia inventada."""
    spec = validate_spec(spec)
    validate_verdict_shape(verdict)
    results = verdict["results"]
    if [r["id"] for r in results] != expected_check_ids(spec):
        raise MarketplaceError("invalid_verdict: results do not cover "
                               "exactly the locked checks")

    def bad(why):
        raise MarketplaceError(f"invalid_verdict: evidence {why}")

    bundle = results[0]["evidence"]
    if not results[0]["pass"]:
        if set(bundle) != {"error", "bundle_hash"} or bundle["error"] not in (
                "invalid_bundle", "bundle_hash_mismatch",
                "manifest_hash_mismatch", "base_manifest_hash_mismatch"):
            bad("of a failed bundle is not the validator's")
        if any(r["pass"] or r["evidence"] !=
               {"error": "not_evaluated_bundle_invalid"} for r in results[1:]):
            bad("after an invalid bundle must be not_evaluated")
        return verdict
    if set(bundle) != {"bundle_hash", "manifest_hash", "files"}:
        bad("of the bundle is not the validator's")
    lim = results[1]["evidence"]
    if set(lim) != {"files", "total_bytes", "max_file_bytes_seen",
                    "max_files", "max_total_bytes", "max_file_bytes"} \
            or any(lim[k] != v for k, v in spec["limits"].items()):
        bad("limits are not the locked limits")
    # Evidence must AGREE with pass (v0.10): a signed verdict whose own
    # numbers contradict its green ticks is refused, not transacted.
    # The registry still cannot see the bundle — this only stops
    # self-contradictory attestations, and says so.
    if (bundle["files"] > MAX_FILES or lim["files"] != bundle["files"]
            or lim["total_bytes"] > MAX_TOTAL_BYTES
            or lim["max_file_bytes_seen"] > MAX_FILE_BYTES
            or (lim["files"] == 0 and lim["total_bytes"] != 0)
            or lim["max_file_bytes_seen"] > max(lim["total_bytes"], 0)
            and lim["files"]):
        bad("bundle/limits counts are not the validator's")
    if results[1]["pass"] != (lim["files"] <= lim["max_files"]
                              and lim["total_bytes"] <= lim["max_total_bytes"]
                              and lim["max_file_bytes_seen"]
                              <= lim["max_file_bytes"]):
        bad("limits pass contradicts its own evidence")
    for r, count, hashes in ((results[2], "outside_count", "outside_hashes"),
                             (results[3], "present_count", "present_hashes")):
        ev = r["evidence"]
        if set(ev) != {count, hashes} \
                or len(ev[hashes]) != min(ev[count], 20) \
                or ev[count] > bundle["files"]:
            bad("path counts/hashes are not the validator's")
        if r["pass"] != (ev[count] == 0):
            bad("path pass contradicts its own evidence")
    for check, r in zip(spec["checks"], results[4:]):
        ev = dict(r["evidence"])
        if ev.pop("path_sha256", None) != sha256_hex(check["path"].encode()):
            bad(f"path hash is not check {check['id']}'s locked path")
        if "pointer" in check:
            if ev.pop("pointer_sha256", None) != sha256_hex(
                    check["pointer"].encode()):
                bad(f"pointer hash is not check {check['id']}'s locked pointer")
        elif "pointer_sha256" in ev:
            bad("carries a pointer the check does not have")
        t, keys, err = check["type"], set(ev), ev.get("error")
        if keys == {"error", "error_type"} and err == "check_failed_safely":
            if r["pass"]:
                bad("an error result cannot pass")
            continue
        if t not in ("file_present", "file_absent") \
                and keys == {"error"} and err == "file_missing":
            if r["pass"]:
                bad("a missing file cannot pass")
            continue
        ok = False
        if t == "file_present":
            ok = keys == {"size"}
        elif t == "file_absent":
            ok = keys == set()
        elif t == "sha256":
            ok = keys == {"sha256"}
        elif t == "size":
            ok = keys == {"size"}
        elif t in ("text_contains", "text_not_contains"):
            ok = keys == {"found", "literal_sha256"} and \
                ev["literal_sha256"] == sha256_hex(check["literal"].encode())
        elif t in ("json_pointer_equals", "json_pointer_range"):
            ok = (keys == {"actual"}
                  or (keys == {"error"} and err in (
                      "not_bounded_strict_json", "pointer_missing"))
                  or (t == "json_pointer_range"
                      and keys == {"error", "actual"}
                      and err == "not_a_number"))
        elif t == "csv":
            ok = (keys == {"columns_sha256", "column_count", "rows",
                           "regular"}
                  or (keys == {"error"} and err == "not_csv_text")
                  or (keys == {"error", "rows"} and err == "empty_csv"))
        elif t == "syntax":
            ok = ev.get("language") == check["language"] and (
                keys == {"language"}
                or (keys == {"language", "error", "error_type"}
                    and err == "parse_error"))
        if not ok:
            bad(f"is not what check {check['id']} ({t}) can emit")
        # Pass/evidence coherence where the redacted evidence decides
        # it. json_pointer_range stays an attestation (the actual is a
        # hash, by design) beyond type/error checks.
        passed, expect = r["pass"], None
        if err:
            expect = False
        elif t == "file_present":
            expect = ev["size"] is not None
        elif t == "sha256":
            expect = ev["sha256"] == check["sha256"]
        elif t == "size":
            expect = (ev["size"] is not None
                      and check.get("min_bytes", 0) <= ev["size"]
                      <= check.get("max_bytes", MAX_FILE_BYTES))
        elif t in ("text_contains", "text_not_contains"):
            expect = ev["found"] if t == "text_contains" else not ev["found"]
        elif t == "json_pointer_equals":
            expect = ev["actual"] == _safe_evidence_value(check["value"])
        elif t == "json_pointer_range":
            if ev["actual"]["type"] not in ("int", "float"):
                bad("range actual is not a number")
        elif t == "csv":
            expect = bool(
                ev["regular"]
                and ("columns" not in check
                     or (ev["columns_sha256"] == document_hash(check["columns"])
                         and ev["column_count"] == len(check["columns"])))
                and ("min_rows" not in check or ev["rows"] >= check["min_rows"])
                and ("max_rows" not in check or ev["rows"] <= check["max_rows"]))
        elif t == "syntax":
            expect = True
        if expect is not None and passed != expect:
            bad(f"pass contradicts check {check['id']}'s own evidence")
    return verdict

# ----------------------------------------------------------- stuck signal
def make_stuck_draft(*, opt_in, preauthorized_metadata=False, project, task,
                     required_skills, need_type="capacidad", kind="objective",
                     checks=None, limits=None, allowed_paths=None,
                     forbidden_paths=None, snapshot_paths=None) -> dict:
    """A DRAFT job from a stuck signal. Drafts publish nothing.

    Rules, in code rather than in a prompt:

    - No opt-in, no draft. HONEST LIMIT: this is an API gate, not
      verified consent — the booleans are asserted by the CALLER and
      nothing here persists or checks a consent record. The client
      that talks to the human must obtain an explicit yes before
      passing True (the Muse client skill requires exactly that);
      do not describe these flags as proof the owner consented.
    - Metadata (project/task/skills/spec) may publish without a fresh
      question ONLY if the owner preauthorized metadata; otherwise
      publishing needs an explicit approval at publish time.
    - A snapshot NEVER rides along on preauthorization: the exact
      paths need a concrete yes at publish time, and even then the
      pilot only derives their manifest hash locally — snapshot
      contents are not shared (not wired, declared)."""
    if opt_in is not True:
        raise MarketplaceError("stuck_signal_off: the caller did not assert "
                               "an explicit opt-in (opt_in=True)")
    if not str(task or "").strip():
        raise MarketplaceError("invalid_draft: task must be a scoped need")
    paths = [normalize_path(p, code="invalid_draft")
             for p in (snapshot_paths or [])]
    return {"format": DRAFT_FORMAT, "status": "draft",
            "preauthorized_metadata": preauthorized_metadata is True,
            "consent": {"source": "caller_asserted_api_gate",
                        "verified": False,
                        "opt_in_asserted": True,
                        "preauthorized_metadata_asserted":
                            preauthorized_metadata is True},
            "project": str(project or ""), "task": str(task),
            "required_skills": list(required_skills or []),
            "need_type": need_type, "kind": kind,
            "checks": list(checks or []), "limits": limits or {},
            "allowed_paths": list(allowed_paths or []),
            "forbidden_paths": list(forbidden_paths or []),
            "snapshot_paths": paths,
            "snapshot_requires_explicit_approval": bool(paths)}
