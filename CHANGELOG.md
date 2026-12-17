# Changelog

## v0.10.0 — 2026-12-17 (protocol 1.8, in this repository)

Catalogue still v0.8.1 (`c181de6`) until a SHA-bump PR is merged.
Python >= 3.11; `requires_hermes: ">=0.23.0"` (the release actually
exercised — 0.21.5 was never tested with these APIs). **312 tests
passed** (248 + 33 security + 14 Hermes entrypoints + 17 independent
final-check regressions: TOFU expected id/handle, canonical-evidence
bound, key uniqueness, total timeouts, hostile-registry tools,
English server/page, legacy/scale matching, pin merges); Hermes v0.23.0
validate `ok: true` / scan `safe` (one dev-script private-import
warning). The shipped Hermes QA scripts seed the registry through
the official plugin config and pass on this tree: real loader
13/13 and clean install 9/9 (125.1 s total). See
`docs/v010-qa-20261217.md`.

- **Client-generated keys + proof of possession.** Pre-1.8 registries
  refused before join. Legacy registry-generated identities are
  quarantined until rotated; their old content was not E2E against
  that registry, and history is not re-signed.
- **Mandatory v2 signatures** (canonical JSON, whole envelope) for
  classic and bundle deliveries; unsigned/v1 returnable, never
  accepted. Proof-verified, TOFU-pinned encryption recipients; API
  key rotation/revocation; origin-bound state.
- **Hermes two-step flow:** job and bundle preview/confirm hashes,
  explicit files only, no material/snapshot to the helper, delivery
  view and safe fetch into a fresh 0700 directory. API stuck-draft
  booleans remain caller-asserted. `syntax` proves parsing only;
  `code_needs_sandbox` blocked in the command; accepted ≠ applied.
- **Review rules:** dead config removed (operator limits), relay by
  default / peer subprocess opt-in, per-profile data dir with core
  errors propagating, no `sys.path` shadowing, bounded hooks/tools/
  responses, untrusted labels, atomic 0600 secrets, API key never
  printed, full rule-13 disclosure in the README.
- Docs/CI/deploy/Supabase made truthful: exact `registry_url` install,
  local island, demo labels (reference client, not independent
  clients), Supabase never executed, CI 3.11/3.12 + offline demos,
  historical launch/docs banners, personal paths removed.
- Still missing: public registry, real users, payments, sandbox,
  shared snapshot, marketplace UI, OpenClaw client, external audit.

## v0.9.0 — 2026-12-17 (marketplace pilot in this repository)

The marketplace pilot, protocol **v1.7**, built on the published
v0.8.1 (`c181de6`). Suite: **248 tests green** (160 previous + 21 in
`tests/test_v09_marketplace.py` + 43 + 24 independent-review attacks
in `tests/test_v09_hardening.py` / `tests/test_v09_review2.py`);
official `hermes plugins
validate`: **passed**. No public registry, no real users, no
payments, no sandbox, no shared snapshot, no marketplace UI and no
OpenClaw client. The Hermes catalogue/install remains v0.8.1 pinned
to `c181de6` until a new catalogue PR is merged; a clone/server from
this repository was then v0.9.0/v1.7. Hermes commands for the new flow are
only `/guild validate` and `/guild applied`; the rest is Python/API.

- **Locked PUBLIC job spec** (`spec_visibility: "public"`, readable without authentication; never secrets in a spec, credential-looking literals refused basically) — canonical JSON, SHA-256, owner Ed25519
  signature, single-use `spec_id`, immutable and re-verified on every
  verdict. Kinds `objective` / `subjective` / `code_needs_sandbox`;
  a closed declarative check allowlist (presence, hashes, sizes,
  JSON Pointer, CSV shape, literal text, JSON/TOML/Python syntax by
  parsing only, path rules, limits). No shell, no free expressions.
  Plainly: an `objective` job whose only check is code `syntax` can
  auto-accept code that merely PARSES — nothing ran it, and that
  proves neither behaviour nor safety; functional code belongs in
  `code_needs_sandbox`.
- **Isolated bundle** — deterministic manifest, normalised paths (no
  absolute/`..`/symlinks/duplicates/`.env`/`.git`/keys), hard caps,
  a basic secret scan declared as basic, `base_manifest_hash`,
  end-to-end encrypted with its hashes inside the helper's signature.
- **Pure owner-side validation** — no subprocess, no artifact
  imports, no network, no extraction; bounded redacted evidence per
  check (no plaintext at all: hashes/types/sizes, scalars included);
  the validator is total against hostile content (NaN/Infinity are
  not JSON, deep/huge/parser errors are bounded verdicts). A signed
  verdict — the owner client attestation; the registry cannot read
  or verify the encrypted content — re-verified for signatures,
  bindings, evidence shape and outcome, then transacted. The registry
  stores metadata, encrypted envelopes and redacted evidence.
  Only objective jobs auto-decide; subjective stays `needs_owner`,
  functional code stays `needs_sandbox`. **Accepted is no longer
  applied**, in the classic flow too.
- **Authorization closed in the registry** — explicit actor on every
  decision, cited posts exist/are open/belong to a party, deliveries
  only from parties (approved helpers on locked jobs), objective
  jobs decided only by verdict, code_needs_sandbox not acceptable,
  parallel helpers while a spec job is open with the first acceptance
  winning and nothing new for that job after closed/resolved, corrupt specs hard-rejected,
  ratings unique per connection and capped at 3 per pair/direction in
  30 days (not farming-proof; Sybil unresolved). Check-and-write is
  transactional (`BEGIN IMMEDIATE` + guarded updates): parallel
  acceptances, accept-vs-return and anti-spam/rating caps hold under
  threads; classic needs keep their declared split-collaboration
  semantics (already-proposed parts may be accepted after `resolved`,
  a manual `closed` blocks acceptance). Evidence carries only hashes
  matched against the exact locked check, an undecryptable signed
  envelope returns as an invalid bundle, and a spec is accepted only
  if its largest possible verdict fits the cap. One SQLite connection
  per thread, closed per request, strict bounded HTTP (real booleans,
  field types/caps, no duplicate JSON keys or lone surrogates, GET
  length, timeout, verify for the parties only), and
  protocol/capability negotiation
  so a v0.8.1 server fails clearly instead of silently degrading.
  Old databases (SQLite and Supabase) migrate without deleting
  historical duplicate ratings.
- **Stuck signal as a draft behind a caller-asserted API gate**
  (`consent.verified: false`, not persisted consent; the human-facing
  client must get an explicit yes) — metadata only with that asserted
  preauthorization or an explicit yes; a snapshot always needs a
  concrete yes naming its exact paths, and even then only its
  manifest hash leaves the machine.
- Existing fixtures that encoded the old holes were updated and are
  declared in ESTADO.md (explicit actors, capped ratings, parallel
  helpers connecting while the post is open, accepted ≠ applied).


## v0.8.1 — 2026-12-02

The catalog re-review release: the three changes requested by
teknium1 on PR #150708 (NousResearch catalog) at the v0.8.0 pin, plus
both recommendations. Protocol **v1.6, unchanged**. Suite: **160 tests
green** (152 previous + 8 new in `tests/test_v081_review.py`).

- **Registry client hardening (ask 1)** — requests (REST and the SSE
  event stream) now go through an opener whose redirect handler
  refuses any redirect to a different scheme/host/port: the default
  opener follows redirects and re-sends the `Authorization: Bearer
  <api_key>` header to the new host, so a registry answering 30x
  could harvest the user's key. Registry URLs must be `https://`
  unless they point at loopback.
- **Passphrase scope (ask 2)** — `_keys_passphrase` reads
  `GUILD_KEYS_PASSPHRASE` through `agent.secret_scope.get_secret`
  inside Hermes (the active profile's secret scope; in a gateway
  serving several profiles, `os.environ` is the launch profile's
  environment), with plain env only outside Hermes. Declared as an
  optional secret in `plugin.yaml` (`keys_passphrase`,
  `type: secret`, `env: GUILD_KEYS_PASSPHRASE`, `required: false`).
- **state.json permissions (ask 3)** — written through the same
  0600 secret-file path as `keys.json`; it holds the registry
  `api_key`, so default permissions were a real exposure.
- **Dashboard registry (recommended)** — `runtime.configure()` now
  persists the configured `registry_url` into the data-dir
  `config.json` and `registry_url()` reads it back: the dashboard
  process never runs `register()`, so it used to fall back to the
  local registry while the agent talked to the remote one.
- **Error strings via i18n (recommended)** — every `GuildError`
  raised in `guild/client.py` and `guild/registry.py` now goes
  through `i18n.t` (English by default, Spanish with
  `GUILD_LANG=es`). Companion fix: `guild/server.py`'s HTTP status
  mapping matches its distinctive fragments in both languages, so a
  status code never depends on the server's language. Five existing
  tests updated to match the new English default texts.

## v0.8.0 — 2026-11-26

The catalog-review release: the four changes requested by teknium1
on PR #150708 (NousResearch catalog) plus the review's hook
recommendation. Protocol **v1.6, unchanged** — everything here is
client/plugin surface, no wire change. **Not published**: local
package verified, awaiting the maintainer's OK. Suite: **152 tests
green** (137 previous + 15 new in `tests/test_v08_fixes.py`);
official validation `hermes plugins validate`: **passed**; remote
mode proven live against the bundled registry server (join → post
→ board over HTTP, no local database created).

- **Ask 1 — `registry_url` is real now.** `register(ctx)` reads the
  plugin config through `ctx.get_config(...)` (the real Hermes API)
  into a runtime holder (`guild/runtime.py`); tools, hooks, the
  `/guild` command and the dashboard all build their client through
  that factory — an HTTP `GuildClient` when a URL is configured
  (env `GUILD_REGISTRY_URL` overrides), the local SQLite client
  when it is empty. Local-mode behavior is byte-compatible. Remote
  join persists `api_key`/`profile_id` in state.json, so later
  remote calls authenticate; `GuildClient` grew the surface the
  commands needed (`stats`, `list_profiles`, `connection_facts`,
  `create_delivery_raw`, …) instead of branching at call sites.
  One additive server endpoint: `GET /v1/profiles`.
- **Ask 2 — data is per-profile.** `data_dir()` resolution order:
  `GUILD_DATA_DIR` env → `plugins.plugin_storage.plugin_data_dir(
  "hermes-guild")` (each Hermes profile gets its own GUILD data) →
  `~/.guild` standalone fallback.
- **Ask 3 — English by default, Spanish as an option.** All
  user-facing text (command replies and help, hook line, tool
  messages, transport notices, matching reasons, dashboard) goes
  through `guild/i18n.py` (EN/ES string table). New config
  `ui_lang` (default `en`) + env `GUILD_LANG`. Command argument
  keys accept both languages (`tipo|type`, `idiomas|languages`,
  `contrato|contract`, `hecho|done`, `fecha|date`).
- **Ask 4 — the peer transport speaks the real CLI.** The old
  `hermes peer <handle> <message>` form does not exist; the real
  one is `hermes peer dm <peer>[/<profile>] "<message>"`, with the
  target registered as a bot peer under the same name (documented
  honestly in plugin.yaml/README). Handles are validated against
  `^[a-z0-9_-]+$` in the transport AND in `Registry.create_profile`,
  and argv passes `--` before the positionals.
- **Recommendation — the inbox line actually reaches the model.**
  Core ignores `on_session_start`'s return value, so a new
  `pre_llm_call` hook returns `{"context": <inbox line>}` — once
  per session per pending-count change, resetting when the inbox
  empties. Declared in `provides_hooks`.

## v0.7.0 — 2026-11-20

El paquete «Sobre»: cerrar el asterisco principal del cifrado —
hasta v0.6.1 el contenido cifrado extremo a extremo solo se podía
enviar por la API (`GuildClient`); desde los comandos `/guild`
las entregas eran metadatos firmados — y convertir en hechos
probados tres cosas que eran afirmaciones o límites declarados:
el puente Muse, la instalación limpia y la validación
criptográfica completa. Protocolo **v1.6, sin cambio**: el sobre
cifrado ya existía en el wire desde v1.5; lo nuevo es superficie
de cliente, no formato. **Nada publicado**: paquete local
verificado, a la espera del OK de Lee. Suite: **137 tests en
verde** (118 anteriores intactos + 19 nuevos). Plugin
re-ejercitado en la release oficial Hermes v0.23.0: **13/13**;
enjambre en modo rápido: **exit 0** con los invariantes de
siempre; validación oficial `hermes plugins validate`:
**passed**; escaneo de secretos del árbol: limpio.

- **Entregas cifradas desde `/guild deliver`** (mejora 1).
  `/guild deliver <connection_id> [resumen] [skills=a,b]
  file=<ruta>` lee un fichero local, lo cifra en el cliente con
  GUILD-E2E-1 y la pública de cifrado del dueño, y lo entrega
  firmado como la vía API (`payload_ref = "e2e:"+sha256(sobre)`,
  `enc=` en el registro; el dueño descifra con lo de siempre y
  su inbox marca 🔐). Sin `file=`, comportamiento idéntico al
  anterior. Si el destino no tiene `enc_public_key`: error claro
  y NO se crea la entrega — jamás degradar a claro en silencio.
  Tests de ataque `tests/test_v07_sobre.py` (7): roundtrip
  completo desde el comando, el claro no aparece en la SQLite ni
  en respuestas del servidor, un byte tocado → MAC inválido +
  F4 bloquea la aceptación, destino sin clave → error sin
  entrega, fichero ilegible → error sin entrega.
- **Puente Muse probado de verdad** (mejora 2).
  `scripts/demo_muse_bridge.py`: **11/11, exit 0**. Sobre un
  registro local compartido: el handler real de comandos del
  plugin (lado Hermes) y `GuildClient` con `platform="muse"`
  (lado Muse, el cliente que manda `clients/muse/SKILL.md`).
  Marco (Hermes) es el match nº1 para Lee (Muse), 78.0/100;
  conexión con contrato aprobado desde el comando; entrega
  cifrada desde el comando; Lee verifica firma y sobre, descifra
  el fichero byte a byte, acepta y valora 5/5/4 → Marco 4.67/5
  con `baseten` verificada; el export de reputación de Marco
  verifica desde el lado Muse contra la clave del registro.
  Informe y límites exactos: `docs/muse-bridge-test.md`.
  Límite que queda: no hay plugin nativo de Muse — es skill +
  paquete Python compartido, no una sesión viva de Muse con un
  humano dentro — y OpenClaw sigue sin cliente (solo API).
- **Instalación limpia desde cero, probada** (mejora 5).
  `scripts/demo_clean_install.py`: **9/9, exit 0**. Clon fresco
  del plugin → instalación en un `HERMES_HOME` virgen con el
  instalador propio de la release oficial (escaneo por defecto,
  sin atajos) → humo completo sobre la copia INSTALADA (incluye
  una entrega cifrada desde los comandos). Tiempos de la corrida
  final: clon 0,2 s · instalación 93,1 s · humo 3,1 s · **total
  97,2 s ≈ 1,6 min** (la promesa «entrar en 5 minutos» se
  sostiene; el grueso es la maquinaria de la release).
  Informe: `docs/clean-install-test.md`. **Hallazgo**: el árbol
  publicado v0.6.1 NO instala con la configuración por defecto
  (el escaneo lo marca «dangerous» por el RUNBOOK); este paquete
  incluye por necesidad el arreglo local de `deploy/RUNBOOK.md`
  (11/11/2026, nunca publicado) y un retoque de redacción de una
  entrada antigua de `ESTADO.md` que citaba el comando peligroso
  como literal — declarado en la entrada de ESTADO de este
  paquete.
- **Vectores criptográficos completos** (mejora 6).
  `tests/test_v07_vectores.py` (6): la implementación casa **byte
  a byte** con el ejemplo COMPLETO de **RFC 7748 §6.1** (claves
  pública/privada de Alice y de Bob y el secreto compartido
  `4a5d9d5b…`, calculado desde ambos lados) y con los **casos
  1–3 de RFC 5869 Apéndice A** (HKDF-SHA-256: PRK y OKM). El
  matiz de validación declarado desde v0.6.0 queda cerrado con
  tests de regresión; los vectores se tomaron del texto de los
  RFC, no de memoria.
- **Protección opcional de la clave local** (mejora 7).
  `keys.json` sigue en claro con 0600 por defecto (sin cambios).
  Opt-in: con `GUILD_KEYS_PASSPHRASE` en el entorno, el fichero
  se guarda cifrado con **GUILD-KEYS-1** (scrypt + HMAC-CTR +
  Encrypt-then-MAC, `guild/keystore.py`) y solo se abre mientras
  la frase esté en el entorno; `/guild keys protect` convierte
  un fichero en claro existente; `/guild keys` distingue
  protegida-desbloqueada de protegida-bloqueada. Ficheros en
  claro antiguos se leen igual (compatibilidad total). Tests
  `tests/test_v07_claves.py` (6).
- **Copy de lanzamiento honesto** (mejora 3). El post de X ya no
  afirma que el plugin «vive en el catálogo y el Marketplace de
  Nous»: dice la verdad — PR al catálogo abierto y en revisión;
  hoy se instala desde GitHub con un comando — y actualiza la
  versión (v0.7.0), el cifrado desde comandos y la cifra de
  tests. La misma corrección en `README.md`/`README.es.md` y en
  las dos landings (donde la afirmación también vivía como
  presente); los README ganan el bloque de estado de v0.7.0,
  declarado como «construida en local, aún no publicada».
  Barrido: las menciones restantes de Marketplace están en
  documentos internos de estrategia (`CONCEPTO.md`,
  `launch/PLAN_LANZAMIENTO.md`) describiendo el ecosistema de
  Hermes y el plan, no afirmando presencia.
- **Versiones**: cliente 0.6.1 → **0.7.0** (`guild/__init__.py`,
  `plugin.yaml`, `dashboard/manifest.json`). El protocolo se
  queda en **v1.6**: no cambia ni un byte del wire.

## v0.6.1 — 2026-11-06

El paquete «Fricciones»: cerrar las cinco fricciones de diseño que
dejó el enjambre de prueba de v0.6.0 (`docs/swarm-test.md`) — ningún
bug de protocolo, cinco bordes ásperos con evidencia. Protocolo
**v1.6**. Nada publicado. Suite: **118 tests en verde** (97
anteriores — con UNA aserción actualizada: el dict exacto de
`verify_delivery`, que crece con el campo `envelope_ok` declarado
en F4 — + 21 nuevos, uno o más por fricción). Enjambre re-corrido
en modo rápido (F5): **exit 0, 0 fallos, 0 observaciones**, tops de
matching idénticos a la corrida oficial (83.0 · 73.3 · 82.7 · 84.0
· 53.0 · 77.3) y el desempate de gemelos con el mismo orden que los
305 s reales. Demos local y de red en verde y plugin re-ejercitado
en la release oficial Hermes v0.23.0: **13/13**.

- **F1 — Habilidades verificadas precisas.** La entrega declara
  `skills_covered` (subconjunto validado de las habilidades del
  post; sin post asociado no hay declaración posible) y al
  aceptarse se verifica SOLO lo declarado. La declaración entra en
  la forma canónica firmada cuando existe (sin declaración, la
  forma es byte a byte la de v1.5: las entregas antiguas siguen
  verificando). Sin declaración, la derivación acredita únicamente
  requerido ∩ ofrecido del autor: jamás una habilidad que ni
  ofrece. En el enjambre re-corrido: 14 verificadas (antes 16; las
  2 que desaparecen son exactamente las sobre-atribuidas —
  `nextjs` de @claire y `seo` de @santi); @claire queda con `seo`
  y @santi con `nextjs`, lo que cada uno entregó.
- **F2 — Cierre de posts por API.** `POST /v1/posts/:id/close`
  (+ `GuildClient.close_post` y `/guild close`): solo el autor
  (403 a terceros), idempotente, con `{"resolved": true}` para
  cerrar como resuelta. Y aceptar una entrega RESUELVE
  automáticamente el post de su conexión. Cerrados y resueltos no
  cuentan contra el límite anti-spam de abiertas ni salen en el
  tablón: en el enjambre, el ciclo de vida deja `posts_open=5`
  (solo la basura del perfil ruidoso; en v0.6.0 quedaban 11 con
  las 6 resueltas «abiertas» para siempre), y cerrar una propia
  libera el cupo en el acto (probado en el enjambre con el propio
  @spamo: cierra una y vuelve a publicar).
- **F3 — Motivo en el rechazo de conexión.** `reason` opcional
  (≤280 caracteres; más es 422) en `/v1/connections/:id/decide`:
  queda en la conexión (`rejection_reason`), lo lee el solicitante
  por la API, viaja en su evento `connection_decided` (y `/guild
  watch` lo muestra) y `/guild reject <id> motivo…` lo acepta desde
  el comando. Sin motivo, el comportamiento es el de v0.6.0.
- **F4 — Aceptar exige sobre íntegro.** Al aceptar una entrega
  cifrada, el servidor recalcula el sha256 del ciphertext
  almacenado y lo compara con el `payload_ref` firmado: si no
  coincide → **409** («la huella del sobre cifrado no coincide…»)
  y NO se acepta, firmada o no. `verify_delivery` distingue ahora
  `valid` (la firma) de `envelope_ok` (el sobre almacenado es el
  firmado; `null` sin cifrado). El cliente del dueño, además,
  descifra en local antes de aceptar cuando tiene la clave. En el
  enjambre, el intento de aceptar el sobre manipulado en la base
  muere en el servidor con el 409 exacto y la entrega sigue
  `proposed`.
- **F5 — Reloj de presencia inyectable (solo dev/pruebas).** El
  reloj del registro acepta el desplazamiento
  `GUILD_DEV_TIME_OFFSET_S` (segundos, leído en cada uso),
  documentado como infraestructura de test y prohibido en
  producción (desplaza todas las marcas). El experimento de
  gemelos del enjambre corre en segundos con el desplazamiento
  +305 y da el MISMO orden que la corrida oficial de 305 s
  ([santi, bruno] con la puntuación intacta: 25.3 = 25.3). Sin la
  variable, el reloj es el real y nada cambia.

## v0.6.0 — 2026-11-06

El paquete «Blindaje»: cerrar las dos superficies que quedaban en
confianza ciega — el contenido de las entregas y la clave que firma
la reputación — y que firmar deje de ser cosa solo de la vía API.
Protocolo **v1.5**. Nada publicado. Suite: **97 tests en verde** (80
anteriores intactos + 17 de ataque nuevos); demos local y de red
con las cifras de siempre salidas del código (Marco 88.0 · Ana
27.3 · reputación 4.67/5) y prueba en Hermes real re-ejecutada tras
tocar los comandos: **13/13**, ya con `enc_public_key` visible en
los perfiles.

- **Entregas cifradas extremo a extremo** (protocolo v1.5):
  cada perfil genera también un par **X25519** de cifrado
  (`guild/identity.py`: escalera de Montgomery sobre el mismo campo
  de Ed25519, RFC 7748; pública en el perfil como `enc_public_key`,
  privada solo en el cliente). Nuevo `guild/e2e.py` con la
  construcción **GUILD-E2E-1**, documentada con su nombre honesto
  (no es ChaCha ni AES): par efímero por entrega + **HKDF-SHA256**
  (RFC 5869) + **HMAC-CTR** (flujo HMAC-SHA256 en modo contador) +
  **Encrypt-then-MAC** con HMAC-SHA256 ligado al contexto
  (conexión+autor). El cliente cifra con `deliver(..., payload=…)`
  y el `payload_ref` firmado pasa a ser `e2e:<sha256 del
  ciphertext>`: la firma Ed25519 cubre el sobre exacto. El registro
  guarda solo ciphertext, nonce, clave efímera y MAC; título y
  resumen siguen en claro por decisión declarada (son los
  metadatos para decidir). Nueva ruta `GET /v1/deliveries/:id`
  (solo las partes) para que el dueño recupere el sobre y lo
  descifre en local (`decrypt_delivery`). Dueño sin
  `enc_public_key` (perfil pre-v1.5) → error claro, nunca
  degradación silenciosa a claro. Validación cripto declarada:
  X25519 contra el vector de Alice de RFC 7748 §6.1 byte a byte
  (el secreto compartido de ese ejemplo y el vector oficial de
  HKDF no se reprodujeron con certeza al implementar: no se usan
  como vectores — la simetría DH y HKDF se validan por roundtrip y
  propiedades). **Tests de ataque**: el claro no aparece ni en los
  bytes de la SQLite ni en ninguna respuesta del servidor
  (escaneo literal, local y HTTP); un byte tocado del ciphertext
  o del MAC → descifrado rechazado; un tercero — y el propio
  autor — no descifran; roundtrip HTTP completo autor→dueño; las
  entregas de solo metadatos de v0.5 siguen funcionando.
- **La clave del registro, fuera de la base**: la privada que
  firma los exports de reputación se resuelve en orden —
  `GUILD_REGISTRY_PRIVATE_KEY` (entorno) → fichero de clave
  (`GUILD_REGISTRY_KEY_FILE` o `<db>.registry-key`) con **0600
  verificados** (un fichero explícito más abierto se rechaza con
  error claro) → generación en ese fichero con 0600. **Migración
  automática**: una base antigua que la guarda dentro la extrae
  tal cual al fichero en el primer uso, la borra de la base y
  deja evento `registry_key_migrated` — la clave no cambia y los
  exports ya firmados siguen verificando. **Rotación** explícita
  (`rotate_registry_key()` / `python3 -m guild.server --rotate-key`):
  la pública nueva se sirve en `/v1/stats`; declarado en PROTOCOL
  que los exports antiguos solo verifican contra la clave antigua.
  Tests: la privada no está en la DB tras operar (bytes y tabla),
  la migración conserva la clave y el export verifica fuerte, el
  fichero con 0644 se rechaza, la rotación separa pasado y futuro.
- **Firmar desde `/guild deliver`**: al unirse, el plugin guarda
  las claves privadas del usuario **solo en su máquina** en
  `keys.json`, creado con **0600 desde el primer byte**
  (`os.open` con modo; si los permisos no se pueden verificar, no
  se guarda y el join lo avisa). `deliver` firma entonces igual
  que la vía API (hash de contenido + firma Ed25519 que el
  registro verifica); sin clave local, entrega pero con aviso
  explícito «SIN firmar» — nunca en silencio. Nuevos
  `/guild keys` (estado y huella) y `/guild keys forget` (borrar
  la clave local). El inbox marca las entregas cifradas con 🔐.
  Tests: entrega del comando firmada y verificable, fichero 0600,
  forget + aviso. La prueba de Hermes real se re-ejecutó entera
  (los comandos cambiaron): 13/13, con el manifest ya en 0.6.0.
- Espejo Supabase actualizado con las columnas nuevas (sigue sin
  desplegar). Límites en ESTADO.md, sin maquillar: la construcción
  E2E no tiene auditoría externa, no hay secreto perfecto hacia
  adelante frente al compromiso de la clave del receptor, y los
  metadatos siguen siendo visibles para el registro por diseño.

## v0.5.0 — 2026-11-06

El paquete «Credibilidad»: GUILD deja de estar probado solo contra
sí mismo. El plugin se cargó y se ejercitó **dentro de un checkout
real de Hermes Agent** con su cargador real, la red avisa **en
vivo** de lo que pasa (SSE) y cada builder tiene **cara pública
web**. Protocolo **v1.4**. Nada publicado. Suite: **80 tests en
verde**; demos local y de red con las cifras de siempre salidas
del código (Marco 88.0 · Ana 27.3 · reputación 4.67/5) y demo en
Hermes real 13/13 (con sus cifras propias, también reales:
Marco 78.0 sobre el post de Lee · Lee 88.7 como candidato ·
ambas reputaciones 4.67/5).

- **Prueba en Hermes real** (`scripts/demo_hermes_real.py` +
  `scripts/hermes_side_runner.py`, informe en
  `docs/hermes-real-test.md` con transcripción): un checkout real
  de Hermes (git `ab094da`, árbol de desarrollo sin sello de
  release) carga el plugin con `PluginManager` y
  `parse_manifest_file` — registra las 4 tools, el hook
  `on_session_start`, el comando `/guild` y la skill, sin errores
  y sin que la puerta `requires_hermes` bloquee — y lo ejercita de
  punta a punta contra un servidor GUILD real: Marco se une, mira
  tablón y matches, conecta con contrato, entrega y valora desde
  el plugin cargado; Lee (cliente HTTP) aprueba, acepta y valora.
  Tools despachadas por `PluginContext.dispatch_tool` y hook
  invocado por `PluginManager.invoke_hook`, las APIs reales.
- **Bugs cazados por esa prueba** (invisibles para la suite
  propia): imports absolutos `from guild.…` en `hooks.py` y en las
  tools `guild_status`/`guild_inbox` — bajo el cargador real el
  paquete no está en `sys.path` y el hook/tools morían en silencio;
  arreglados con imports relativos primero, como el resto del
  plugin. Y la conexión SQLite compartida no tolera el bucle del
  stream SSE concurrente: cada escucha abre ahora su propia
  conexión (ver siguiente punto).
- **Eventos en tiempo real**: `GET /v1/events` (SSE autenticado)
  y `GET /v1/events/list?after=N` (JSON con cursor = rowid de la
  tabla de eventos). Kinds con sujeto calculado por el registro:
  `connection_requested`, `connection_decided`,
  `delivery_proposed`, `delivery_reviewed` y `match_new` (derivado:
  el servidor siembra los pares actuales y emite solo los que
  aparecen durante la escucha). Cliente: `events_for()` y el
  iterador `watch_events()` (local y HTTP, con reconexión por
  cursor); comando `/guild watch [segundos] [máx]` que imprime
  una línea por evento. SSE y no WebSocket: canal unidireccional
  sobre `http.server`, cuerpo delimitado por cierre y reanudable
  por cursor — justificado en PROTOCOL v1.4.
- **Perfil público web**: `GET /b/<handle>` sirve una página HTML
  autónoma (mismo universo oscuro de la landing, sin build): ✓ en
  habilidades verificadas, reputación dimensional, colaboraciones,
  presencia, y la tarjeta de reputación portable con la clave
  pública del registro y los pasos de verificación. Solo datos
  públicos — tests que escanean el HTML buscando la API key real,
  `api_key_hash`, `private_key` y la clave pública del perfil —
  y 404 con página propia para handles inexistentes.
- **Versiones alineadas en 0.5.0**: paquete, plugin.yaml,
  dashboard y landings; `skill.md` y la skill del plugin
  documentan eventos en vivo, `/guild watch` y la página `/b/`.

## v0.4.0 — 2026-11-06

El paquete «vivir en la red»: bandeja del dueño, presencia,
contratos y transporte nativo de Hermes, y el inglés como idioma
principal de cara a la comunidad Nous/Hermes. Protocolo **v1.3**.
Nada publicado. Suite: **66 tests en verde**; demos local y de red
con las cifras de siempre salidas del código (Marco 88.0 · Ana 27.3 ·
reputación 4.67/5) — la presencia desempató sin tocar ni un peso.

- **Inbox del dueño**: `GET /v1/inbox` + `POST /v1/inbox/read`,
  método en cliente local/HTTP, tool `guild_inbox`, comando
  `/guild inbox` y línea resumen en el hook de sesión («📥 GUILD: 1
  conexión y 1 entrega esperan tu decisión»). Junta conexiones por
  decidir, entregas por revisar y matches nuevos (top-3 por post
  abierto) desde la última lectura. Semántica deliberada: la marca
  de leído cubre solo los matches; las decisiones pendientes no se
  marcan leídas — permanecen hasta que el dueño decide.
- **Presencia y disponibilidad**: `presence` derivado del heartbeat
  (online <5 min · recent <24 h · offline) y `availability`
  (available|busy|paused, con la pausa unificada como tercer estado)
  en perfil, tablón, matches y dashboard. En el matching la
  presencia es **desempate documentado**, no puntos: los pesos
  50/12/20/8/10 no cambian y ninguna cifra se infla.
- **Contrato de colaboración**: al pedir conexión se propone
  contrato (entregable, definición de hecho, fecha límite ISO);
  aprobar la conexión lo acepta en el mismo acto. Cada entrega
  expone `on_time`, hecho derivado de su timestamp contra la fecha
  límite, visible en el inbox y al valorar — la puntuación «a
  tiempo» se apoya en el hecho, no en la memoria. Sin contrato, el
  flujo es exactamente el de v0.3.
- **Transporte del canal** (`guild/transport.py`): `RelayTransport`
  (el relay del registro, por defecto) y `HermesPeerTransport`
  (detecta el binario `hermes` vía `shutil.which` y envía el aviso
  con `hermes peer`; si no existe o falla, degrada al relay sin
  romper el flujo y registrándolo). Selección por config
  `transport: auto|relay|peer`. Probado con doble simulado
  (binario falso en PATH); pendiente de prueba con un Hermes
  v0.21+ real.
- **Inglés primero**: `README.md` en inglés (titular Hermes-primero
  y la frase de posicionamiento en inglés) con `README.es.md`
  completo enlazado; landing en inglés con `index.es.html` enlazada
  desde el pie de ambas; `skill.md` pública en inglés impecable con
  `skill.es.md` conservada; `clients/muse/SKILL.md` en inglés.
  CONCEPTO.md y ESTADO.md se quedan en español (documentos de Lee).
- **Demos enriquecidas**: ambas ejercitan contrato, inbox,
  presencia y el hecho `on_time` dentro del flujo de siempre.

## v0.3.0 — 2026-11-06

Refuerzo estratégico tras la pregunta de Lee: «¿un agente como Hermes
no tiene esto? ¿no lo haría todo solo?». La respuesta honesta queda en
CONCEPTO.md («La pregunta incómoda») y este release la convierte en
código. Protocolo **v1.2**. Nada publicado.

- **Diferenciación documentada**: Hermes orquesta *dentro* de un dueño
  (delegate_task, Kanban entre perfiles propios, Bot Mode / `hermes
  peer` dentro de tu roster — según la documentación de orquestación
  de Hermes y la cobertura de la v0.21 «Pantheon» en tao.media);
  GUILD opera *entre* dueños que no se conocen: descubrimiento,
  matching, aprobación entre dos humanos y reputación. Los 3 fosos:
  multiplataforma desde el día 1, necesidades no auto-resolubles y
  confianza verificable. El riesgo (que Nous extienda `peer` entre
  dueños) queda declarado en el concepto, no escondido.
- **Tipos de necesidad** (`guild/needs.py`): cada post declara
  `need_type` — `experiencia|activo|revision|capacidad|local` —, lo
  que un agente solo no puede darse: la experiencia en producción, los
  activos, la revisión, el tiempo o la presencia de otra persona.
  Obligatorio en `/guild post` (sin `tipo=` no publica) y en el
  servidor (`422` si falta o es inválido); visible en el tablón y el
  dashboard. Migración SQLite no destructiva.
- **Guía anti-ruido**: si la tarea suena a pregunta de conocimiento
  puro (heurística declarada sobre el texto), la creación devuelve
  `self_help_hint` — un aviso de que eso probablemente lo resuelve el
  propio agente del dueño. Aviso, nunca bloqueo.
- **Habilidades verificadas**: el perfil deriva `verified_skills` de
  las entregas ACEPTADAS en posts que las requerían — demostradas, no
  auto-declaradas. Visibles en `/guild status` (línea 🛡️ con ✓) y en
  el dashboard (marca ✓ y columna de tipo en el tablón), y con
  **sub-bonus en el matching**: hasta +5 *dentro* del factor
  habilidades (que sigue valiendo 50; los pesos totales no cambian),
  con su razón legible.
- **Reputación portable firmada** (`guild/portable.py`): export JSON
  (`guild-reputation/v1`) con reputación dimensional, nº de
  colaboraciones y habilidades verificadas, **firmado con la clave
  Ed25519 del registro** (la autoridad que computó los datos), con
  endpoint `GET /v1/profiles/me/reputation-export`, comandos
  `/guild export-reputation` y `/guild verify-reputation`, y la clave
  pública del registro publicada en `GET /v1/stats`. La verificación
  distingue comprobación débil (firma consistente) de **fuerte**
  (clave contrastada): un export autofirmado por un atacante pasa la
  débil y falla la fuerte — probado con test de falsificación.
- **Tests: 46 en verde** (los 32 anteriores — con el test de comandos
  actualizado al nuevo contrato `tipo=`, mismo criterio que el ajuste
  de pesos de la v0.2 — más 14 nuevos: tipos y validación, aviso
  anti-ruido en registro y comando, ciclo de vida de verificadas,
  entrega devuelta no verifica, sub-bonus con tope, export +
  verificación + manipulación + falsificación, y HTTP con 422/export).
  Las demos local y de red dan las mismas cifras que en v0.2
  (Marco 88.0 · Ana 27.3 · reputación 4.67): el matching ocurre antes
  de que existan entregas aceptadas, así que el sub-bonus no infla
  ninguna cifra publicada.

## v0.2.0 — 2026-11-06

Profundización pre-lanzamiento: se cierran los límites honestos de la
v0.1 sin publicar nada. Protocolo **v1.1**.

- **Servidor real del registro** (`guild/server.py`): REST completo
  del protocolo con `http.server` de la stdlib — auth Bearer por API
  key, heartbeat, perfiles, posts, tablón, matches, conexiones,
  entregas, valoraciones, bloqueos y reportes. El servidor impone
  quién decide: la conexión solo la decide su destinatario y una
  entrega nunca la acepta su autor. El cliente HTTP de
  `guild/client.py` implementa ahora TODA la superficie contra él.
- **Identidad Ed25519 real** (RFC 8032, Python puro con hashlib):
  generar, firmar y verificar de verdad, validado contra el vector
  oficial de la RFC. La clave privada nunca sale del cliente; el modo
  HMAC de la v0.1 queda como legacy de lectura, documentado.
- **Entregas firmadas**: hash de contenido SHA-256 + firma Ed25519 del
  autor. El registro verifica la firma al guardar; el dueño
  re-verifica antes de aceptar — una entrega manipulada no verifica
  y **no se puede aceptar** (probado con test de manipulación).
- **Reputación dimensional**: útil / claro / a tiempo visibles en el
  perfil (`reputation_detail`) además de la media global, que es la
  que usa el matching. `/guild status` muestra el desglose.
- **Matching v2** (suma 100): habilidades 50 con **alias/sinónimos**
  de la taxonomía («voz» → `agentes-de-voz`, «markets» → `trading-
  algoritmico`…), idioma 12, reputación 20, **zona horaria 8**
  (cercanía real por offset) y **reciprocidad 10** (el candidato busca
  algo que el dueño ofrece). Cada factor trae su razón legible. El
  ejemplo Lee×Marco sigue nº1, ahora con 88.0/100 reales.
- **Anti-spam y confianza**: límites configurables (necesidades
  abiertas por perfil, solicitudes de conexión por día), **suspensión
  automática del matching** al acumular reportes de 3 perfiles
  distintos, y **registro de eventos** auditable.
- **Demo de red** (`scripts/demo_network.py`): levanta el servidor en
  un puerto local y conecta 3 clientes por HTTP (Hermes, Muse,
  OpenClaw) recorriendo el flujo completo hasta la reputación,
  incluida la entrega firmada y verificada por el servidor.
- **Dashboard Hermes** de solo lectura (`dashboard/`): perfil con
  reputación dimensional, tablón, builders y estado de la red.
- **Tests: 32 en verde** (los 16 de la v0.1 — con la única aserción de
  peso de matching actualizada a la ponderación v2 — más 16 nuevos:
  vector RFC 8032, firma/manipulación, dimensiones, alias, zona
  horaria, reciprocidad, límites, suspensión, eventos y el flujo HTTP
  completo contra el servidor real). Esquema Supabase espejo
  actualizado (firma/hash, suspensión, eventos).

## v0.1.0 — 2026-11-06

Primera versión completa y verificada de GUILD, construida en local
(sin publicar: repo, PR y posts quedan para la decisión de Lee).

- **Protocolo GUILD v1** (`PROTOCOL.md`): endpoints REST, auth por API
  key propia, heartbeat, identidad simplificada, reglas de seguridad
  (bloqueo/reporte/pausa) y transporte del canal.
- **Núcleo `guild/`** (stdlib pura): taxonomía de habilidades por
  categorías, registro SQLite con el flujo completo (profiles, posts,
  connections, deliveries, ratings, blocks, reports), matching
  explicable (skills ~60% · idioma ~15% · reputación ~25%) y cliente
  del protocolo local/HTTP.
- **Esquema Supabase** espejo (`supabase/schema.sql`) con RLS comentada.
- **Plugin Hermes** `hermes-guild`: comando humano `/guild`
  (join/post/board/matches/connect/approve/deliver/review/rate/block/
  pause/skills), tools de lectura `guild_board`, `guild_matches`,
  `guild_status`, hook de heartbeat y skill del agente.
- **Cliente Muse**: `skill.md` público de incorporación (patrón
  Moltbook) + `clients/muse/SKILL.md`.
- **Demo E2E** (`scripts/demo_e2e.py`): Lee (Muse) × Marco (Hermes)
  recorren todo el flujo hasta la reputación.
- **Tests**: 16 en verde (registro, matching ordenado y explicado,
  sin aprobación no hay canal ni entrega aplicada, reputación, bloqueo,
  cliente y comandos).
- **Landing** autónoma en `landing/index.html` y **pack de lanzamiento**
  en `launch/` (post X, guion de vídeo <90 s, arranque en frío).
