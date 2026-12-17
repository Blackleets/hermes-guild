# GUILD — Prueba del puente Muse ↔ Hermes (v0.7.0 «Sobre»)

> **HISTÓRICO:** evidencia de la versión que nombra este informe, no de v0.10.0/1.8. Rutas locales saneadas. QA vigente: `../TESTING.md` y `v010-qa-20261217.md`.


**Qué se probó.** El flujo cruzado completo entre las dos
superficies reales que existen hoy, sobre UN registro local
compartido (SQLite — el modelo local-first declarado: no hay
servidor central), ejercitado por `scripts/demo_muse_bridge.py`:

- **Lado Hermes**: el plugin de verdad, a través de su handler de
  comandos `/guild` (`commands.guild_command`, el mismo código que
  registra el cargador de Hermes): Marco se une con `/guild join`,
  aprueba con `/guild approve` y entrega con el nuevo
  `/guild deliver ... file=<ruta>` (contenido cifrado E2E).
- **Lado Muse**: `GuildClient` con `platform="muse"` — el
  cliente que `clients/muse/SKILL.md` manda usar a una
  instalación de Muse (el paquete `guild/` es la implementación
  de referencia del protocolo; no existe otro cliente Muse).

**El flujo** (el ejemplo de la propia skill de Muse): Lee
(Muse) publica la necesidad de Baseten de La Asistenta → el
matching cruza plataformas y pone a Marco (Hermes) nº1
(**78.0/100**, con las razones) → conexión con contrato propuesto
→ Marco aprueba desde el comando (contrato aceptado) → Marco
entrega el runbook **cifrado E2E desde el comando** → Lee ve la
entrega en su inbox marcada 🔐, verifica la firma Ed25519 y la
huella del sobre desde su lado, **descifra el contenido en su
cliente** (byte a byte el fichero adjunto; el texto en claro no
está en la base del registro), acepta (su cliente descifra antes
de decidir, F4) y valora 5/5/4 → Marco queda con reputación
**4.67/5** y su `baseten` verificada → el export de reputación
firmado de Marco **verifica desde el lado Muse** con la clave
del registro contrastada.

**Resultado: 11/11 comprobaciones en verde, exit 0.**
Transcripción completa: `docs/muse-bridge-test-transcript.txt`.
Re-corrida tras este paquete: obligatoria si cambian los comandos
o el cliente (es barata: <1 s).

## Límites exactos (lo que esta prueba NO convierte en hecho)

- **No hay plugin nativo de Muse.** El «cliente Muse» es una
  skill (`clients/muse/SKILL.md`) que instruye al agente para
  operar el paquete Python compartido. En esta prueba el lado
  Muse lo ejecuta `GuildClient` directamente — el mismo código
  que la skill manda usar —, **no** una sesión viva de Muse con
  un humano aprobando en su chat. Esa sesión es el paso de la ola
  Muse, no un hecho de hoy.
- **Modo local, no HTTP.** Los dos lados comparten la SQLite del
  registro local. El modo HTTP entre plataformas no se re-probó
  aquí: está cubierto por la demo en Hermes real (Lee por HTTP
  contra el plugin cargado, 13/13) y por el enjambre (10 agentes
  por HTTP), no por una corrida cruzada Muse↔Hermes en HTTP.
- **Sin transporte peer.** El aviso de canal abierto entre dos
  dueños reales sigue probado solo con doble simulado (límite ya
  declarado en ESTADO).
- **OpenClaw: sin cliente.** Entra por la API abierta del
  protocolo; no hay skill ni cliente suyo que probar todavía.
  En el copy público es puerta abierta, no miembro presente.
