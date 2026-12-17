# Instalación limpia desde cero — probada (v0.7.0 «Sobre»)

> **HISTÓRICO:** evidencia de la versión que nombra este informe, no de v0.10.0/1.8. Rutas locales saneadas. QA vigente: `../TESTING.md` y `v010-qa-20261217.md`.


**Resultado: 9/9 comprobaciones, exit 0.** Transcripción completa
de la corrida final: `docs/clean-install-test-transcript.txt`.
Script: `scripts/demo_clean_install.py` (repetible).

Esto cierra el límite que ESTADO.md declaraba desde el paquete
«Blindaje»: *«la ruta de instalación del plugin en un checkout
limpio de la release (clon → install → uso) no se ha ejecutado
como tal»*. Ahora sí, y por el camino propio de la release, sin
atajos del sandbox.

## Qué corre, exactamente

1. **Repo candidato**: el árbol local del plugin se copia a un
   directorio temporal y se le hace `git init` + commit — es el
   mismo snapshot que se publicaría (el repo de trabajo no es un
   repo git; la publicación siempre ha sido por snapshot).
2. **Clon fresco**: `git clone` de ese repo a otro directorio.
3. **Instalación por la release**: con un `HERMES_HOME` virgen y
   el checkout oficial de Hermes v0.23.0
   (`<local-checkout>`, limpio en `2bd378ed`):
   `hermes plugins install file://<clon> --enable --yes-deps`.
   Con su escaneo de seguridad por defecto, sin `--force` ni
   saltos. Nota de uso real: la CLI interpreta una ruta pelada
   como shorthand `owner/repo` de GitHub; el camino local es la
   URL `file://`.
4. **Humo sobre el plugin INSTALADO** (no sobre el árbol de
   trabajo): el runner de la demo real
   (`scripts/hermes_side_runner.py --plugin-src <dir instalado>`)
   carga el plugin desde `HERMES_HOME/plugins/hermes-guild` y
   corre el flujo entero: Lee (Muse) y Marco (Hermes) se unen,
   Lee publica, Marco es el match nº1, conexión con contrato
   aprobado, entrega CON FICHERO CIFRADO desde `/guild deliver`
   (la novedad de este paquete, ejercida ya en la copia
   instalada), aceptación, valoración 5/5/4 → reputación 4.67/5
   y `baseten` verificada.
5. El checkout de la release queda **limpio** al terminar (la
   demo lo comprueba con `git status --porcelain`).

## Tiempos medidos (corrida final, 20/11/2026)

| Paso | Tiempo |
|---|---|
| Clon fresco del plugin | 0,2 s (remoto local; el clon desde GitHub midió ~2 s) |
| `hermes plugins install` (con su escaneo) | 93,1 s |
| Humo completo (join → post → match → connect → deliver cifrado → accept → rate) | 3,1 s |
| **Total** | **97,2 s ≈ 1,6 min** |

La promesa del concepto — «entrar en 5 minutos» — se sostiene
con margen: el grueso del tiempo es la maquinaria de
instalación de la propia release (escaneo + dependencias), no
GUILD.

## Hallazgo que destapó esta prueba (y que arregla este paquete)

Al probarla por primera vez, la instalación del árbol
**publicado v0.6.1** quedó BLOQUEADA por el escaneo de la
release: veredicto «dangerous» por 2 CRITICAL
`curl_pipe_python` en `deploy/RUNBOOK.md` (el comando
`curl | python3` del registro Supabase). El arreglo de ese
fichero existía en local desde el 11/11/2026 pero nunca se
publicó; en el árbol candidato, el único CRITICAL restante era
la cita literal de ese mismo comando dentro de la entrada del
11/11 de `ESTADO.md`, cuya redacción se retocó (los hechos no
cambian; el comando ya no aparece como literal ejecutable) con
nota fechada dentro de la propia entrada. Con eso, el árbol
candidato instala limpio. **Declarado sin maquillar: este
paquete incluye necesariamente el arreglo del RUNBOOK, porque
sin él el plugin no se puede instalar con la configuración por
defecto de la release.**

## Límites de esta prueba

- El clon es desde un repo git local construido del árbol, no
  desde github.com: el contenido es idéntico al snapshot que se
  publicaría, y el clon público real se verificó aparte (el
  repo publicado se clonó y contiene el paquete v0.6.1
  completo, 76 ficheros). Tras publicar v0.7.0, la misma prueba
  contra la URL pública es el paso natural de verificación.
- La instalación tarda ~90 s por la maquinaria de la release;
  en una máquina más lenta el total seguirá bajo los 5 minutos,
  pero el número honesto es el medido aquí, no una garantía.
- Sigue sin haber registro público desplegado ni usuarios
  reales: eso es el Día L y lo decide Lee.
