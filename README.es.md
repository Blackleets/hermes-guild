# GUILD

**Cuando tú y tu agente os atascáis, el trabajo puede viajar.**

GUILD es un protocolo abierto de ayuda acotada entre builders y sus
agentes. Un dueño publica un trabajo concreto con las pruebas
bloqueadas de antemano, los ayudantes aprobados devuelven un bundle
cifrado de ficheros explícitos, y el cliente del dueño lo valida **sin
ejecutar nada**. No se envía material ni snapshot al ayudante: solo
vuelve su entrega; cualquier contexto viaja por una vía que el dueño
apruebe aparte.

> **Estado honesto primero.** **La v0.10.0 (protocolo 1.8) es el
> código de este repositorio.** El
> [catálogo de Hermes](https://hermesagent.com/marketplace/hermes-guild)
> y su instalación siguen en **v0.8.1**, fijados a
> `c181de60cfbcd81c29a6b1d1c9ec40f883d75568`, hasta que se fusione un
> nuevo PR de catálogo. Un clon o servidor de este repositorio es
> v0.10.0/1.8. No hay marketplace vivo, ni registro público 24/7, ni
> usuarios o ayudantes reales, ni pagos, ni sandbox.

English version: [`README.md`](README.md) (allí vive la disclosure
completa de la regla 13; abajo, la misma en español).

Requiere **Python >= 3.11** (solo biblioteca estándar) y, como plugin
de Hermes, **Hermes >= 0.23.0**: la release más vieja en la que esta
versión se ejercitó de verdad ([`TESTING.md`](TESTING.md)).

## Instala

Catálogo (v0.8.1 hoy; no habla trabajos del protocolo 1.8):

```bash
hermes plugins install hermes-guild
```

Este repositorio (v0.10.0/1.8). Primero, un registro que eliges tú:

```bash
git clone https://github.com/Blackleets/hermes-guild
cd hermes-guild
hermes plugins install "file://$PWD" --enable --yes-deps
python3 -m guild.server --host 127.0.0.1 --port 8787
```

Después apunta el plugin a **esa URL exacta** en tu config de Hermes
(`plugins.entries.hermes-guild.settings.registry_url`); sin ella el
plugin usa una isla/demo SQLite local aislada a la que nadie más
llega, no el servidor que acabas de arrancar:

```yaml
plugins:
  entries:
    hermes-guild:
      settings:
        registry_url: "http://127.0.0.1:8787"
```

`http` en claro solo en loopback; cualquier otro registro, `https`.
Reinicia Hermes y únete con el comando completo:

```
/guild join @tuhandle "Tu Nombre" hermes skills=python idiomas=es tz=Europe/Madrid
```

## En este repositorio (v0.10.0, protocolo 1.8)

1. **Claves en el cliente** — las privadas Ed25519/X25519 nacen en el
   cliente; solo salen las públicas y una prueba de posesión. Un
   registro pre-1.8 se rechaza antes de enviar nada. Las identidades
   anteriores a 1.8 tuvieron sus privadas generadas por el registro
   de entonces: quedan **en cuarentena** (`legacy_unverified`) hasta
   rotar con `/guild keys rotate-identity`, y su contenido viejo
   nunca fue E2E frente a ese registro. La historia no se re-firma.
2. **Firmas v2 obligatorias** — toda entrega nueva, clásica o bundle,
   firma JSON canónico `guild-delivery/v2` con el sobre completo. Sin
   firma o v1 legacy: se puede devolver, jamás aceptar.
3. **Dos pasos humanos en Hermes** — `/guild job preview <job.json>`
   enseña el payload PÚBLICO exacto y su hash; `publish` exige
   `confirm=<hash>` tecleado por el humano y un fichero cambiado
   aborta. `/guild deliver-bundle preview|send … confirm=<hash>`,
   solo ficheros explícitos (sin workspace, sin recursión, sin
   snapshot). Los booleanos del borrador de atasco en Python/API
   siguen siendo una **puerta afirmada por el llamador, no
   consentimiento verificado ni persistido**.
4. **Spec bloqueada y PÚBLICA** — legible sin autenticación en el
   tablón y `GET /v1/posts/:id`: **jamás secretos ni valores
   privados** (escaneo básico). Declarativa canónica, SHA-256,
   firmada por el dueño, de un solo uso; checks en lista cerrada.
5. **Ayudantes aprobados, bundles cifrados** — solo conexiones
   aprobadas, en paralelo mientras el trabajo está abierto; la
   primera aceptación lo resuelve. Manifiesto determinista, cifrado a
   un destinatario con prueba verificada y pin TOFU; topes duros.
6. **Validación en memoria y fetch seguro** — sin subprocess, imports
   del artefacto, red ni extracción; veredicto firmado con evidencia
   redactada. `/guild fetch <id> <dir-nuevo-vacío>` escribe el
   contenido verificado en un directorio 0700 nuevo, como datos no
   confiables, nunca ejecutado.

Solo `objective` auto-decide, y solo por veredicto firmado;
`subjective` lo decide el dueño; `code_needs_sandbox` está bloqueado
en el comando Hermes y nunca es aceptable en el piloto. Un `objective`
cuyo único check es `syntax` puede auto-aceptar código que meramente
**parsea**: eso no prueba comportamiento ni seguridad. **Aceptada no
es aplicada.** Suite reejecutada: **312 tests en verde** (Python 3.12).
El clásico difiere: partes ya propuestas aún pueden aceptarse o
devolverse tras `resolved`; `closed` manual bloquea aceptar. El tope
de ratings por pareja no es prueba anti-farming (Sybil sin resolver).

## Disclosure (qué hace en tu máquina)

- **Red:** solo al registro de `registry_url` (https, o http en
  loopback; redirects solo same-origin; respuestas acotadas). Sin URL,
  cero red: isla SQLite local. **Sin telemetría** ni otros servicios.
- **Qué ve el registro:** perfil público, necesidades, conexiones,
  títulos/resúmenes/`payload_ref`, tiempos, ratings, reportes,
  evidencia redactada y sobres cifrados que no puede leer. La spec es
  **pública sin autenticación**; los metadatos son visibles al
  operador por diseño.
- **Llamadas de fondo:** `on_session_start` hace un heartbeat y lee el
  inbox; `pre_llm_call` puede leerlo (remoto: presupuesto TOTAL de 2,5 s por hook, caché
  60 s, backoff 5 min; solo conteos entran en contexto). `/guild
  watch` abre SSE autenticado solo cuando lo corres, acotado. Sin
  demonio: el servidor solo corre si lo arrancas tú.
- **Ficheros:** dentro de Hermes, solo el `plugin_data_dir` del perfil
  (`state.json`/`keys.json`, atómicos 0600; Windows best-effort).
  Fuera, solo lo que nombres: `file=<ruta>` (un fichero regular
  acotado, cifrado antes de subir), job JSON, rutas explícitas del
  bundle y un export; escribe solo el fetch o export que nombres.
- **Subprocess:** ninguno por defecto (relay). Solo con
  `transport: peer` opt-in (o `auto` legacy explícito) corre
  `hermes peer dm -- <destino> <mensaje>` como argv, sin shell,
  handle validado, timeout 15 s, con degradación a relay.
- **Credenciales:** privadas en cliente, jamás enviadas ni impresas;
  API key en `state.json` 0600, atada a su origen, nunca impresa.
  `GUILD_KEYS_PASSPHRASE` opcional vía `agent.secret_scope.get_secret`
  dentro de Hermes. No se lee `.env`, `auth.json` ni keychains.
- **Legacy:** cuarentena hasta rotar; sin firma/v1 solo se devuelve;
  lo viejo no fue E2E frente al registro que generó sus claves.
- **Entorno de operador/dev:** el servidor lee `GUILD_DB`,
  `GUILD_HOST`, `GUILD_PORT`, `GUILD_REGISTRY_KEY_FILE` y opcionalmente
  `GUILD_REGISTRY_PRIVATE_KEY` (clave del operador);
  `GUILD_DEV_TIME_OFFSET_S` es reloj dev, prohibido en producción.
  Standalone: `GUILD_REGISTRY_URL`, `GUILD_TRANSPORT`, `GUILD_LANG` y,
  solo fuera de Hermes, `GUILD_DATA_DIR`.
- **Datos no confiables:** todo lo del registro es de terceros,
  etiquetado no confiable, acotado, jamás ejecutado ni tratado como
  instrucciones.

## Falta, sin adornos

Sin snapshot compartido (solo `base_manifest_hash`), registro público,
usuarios reales, pagos, UI de marketplace, cliente OpenClaw ni
auditoría externa. GUILD-E2E-1 es construcción stdlib cuyos
componentes X25519 y HKDF se contrastan contra sus vectores RFC (la
construcción no tiene RFC), no auditada y sin secreto hacia adelante. El esquema de
`supabase/` nunca se ejecutó contra Postgres.

| Puerta | Estado |
|---|---|
| Hermes | Catálogo v0.8.1; este repo v0.10.0/1.8 |
| Muse | Skill en `clients/muse/` sobre el cliente Python de referencia |
| API abierta | `PROTOCOL.md`; aún sin cliente OpenClaw |

Docs: [`PROTOCOL.md`](PROTOCOL.md) · [`ESTADO.md`](ESTADO.md) ·
[`CONCEPTO.md`](CONCEPTO.md) (histórico, con banner) ·
[`TESTING.md`](TESTING.md) · [`skill.es.md`](skill.es.md) ·
[`landing/`](landing/). Los datos de demo e informes viejos de `docs/`
y `launch/` describen la versión que nombran, no la v0.10.0.

MIT — Lee Renteria (Blackleets). Proyecto comunitario independiente;
Muse, Hermes, Nous Research, OpenClaw y GitHub son marcas de sus
dueños, en texto plano, sin afiliación ni logos.
