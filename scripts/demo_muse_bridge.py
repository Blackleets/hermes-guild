#!/usr/bin/env python3
"""PRUEBA DEL PUENTE CLAUDE ↔ HERMES — nació en v0.7.0; corre la versión del árbol. Sin Hermes ni Muse reales: handler local + GuildClient.

Convierte el «Muse se une como puente» de la narrativa en un
hecho ejercitado en local, con las dos superficies REALES que
existen hoy:

- Lado Hermes: el plugin de verdad, a través de su handler de
  comandos `/guild` (commands.guild_command — el mismo código que
  registra el cargador de Hermes), incluido el nuevo
  `deliver ... file=<ruta>` con el contenido cifrado E2E.
- Lado Muse: `GuildClient` con platform="muse" — exactamente el
  cliente que clients/muse/SKILL.md manda usar a una instalación
  de Muse (el paquete `guild/` es la implementación de
  referencia del protocolo; no hay otro cliente Muse).

Ambos lados comparten UN registro local (SQLite, modo local-first
declarado: no hay servidor central) y recorren el flujo completo
del ejemplo de la propia skill de Muse: Lee (Muse) publica la
necesidad de Baseten de La Asistenta → match con Marco (Hermes) →
conexión con contrato → aprobación → entrega con el contenido
CIFRADO E2E desde el comando → Lee verifica la firma, descifra en
su cliente, acepta y valora → la reputación de Marco se exporta
firmada y se verifica desde el lado Muse.

Uso: .venv/bin/python scripts/demo_muse_bridge.py [--keep]
Sale con código 0 solo si TODAS las comprobaciones pasan.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS: list[tuple[str, bool, str]] = []

MARCA = "PUENTE-CLAUDE-HERMES-9d41"
CONTENIDO = (
    "# Despliegue FASHN VTON v1.5 en Baseten — runbook\n\n"
    "1. La clave de despliegue se crea en el panel de Baseten "
    "(Settings → API Keys → Model APIs + Deployments).\n"
    "2. `truss push` con el adaptador del repo; la URL pública "
    "responde 200 y el commit queda enlazado.\n\n"
    f"Marca de la prueba: {MARCA}\n"
)


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))
    print(f"  {'✓' if ok else '✗'} {name}{(' — ' + detail) if detail else ''}")


def main() -> int:
    keep = "--keep" in sys.argv
    workdir = Path(tempfile.mkdtemp(prefix="guild-muse-bridge-"))
    os.environ["GUILD_DATA_DIR"] = str(workdir)
    print("=" * 72)
    print("GUILD · PRUEBA DEL PUENTE CLAUDE ↔ HERMES (superficies reales)")
    print("=" * 72)
    print(f"directorio de trabajo temporal: {workdir}")

    import commands  # el handler /guild del plugin Hermes
    from guild.client import GuildClient
    from guild.paths import db_path
    from guild.portable import verify_export
    from guild.registry import Registry

    # — Lado Hermes: Marco se une DESDE EL COMANDO del plugin —
    out = commands.guild_command(
        'join @marco "Marco" hermes skills=baseten,python '
        "idiomas=es,de tz=Europe/Berlin")
    check("Marco (Hermes) se unió con /guild join del plugin",
          "Bienvenido a GUILD" in out, out.splitlines()[0])
    reg = Registry(db_path())
    marco = reg.get_profile_by_handle("marco")
    reg.close()

    # — Lado Muse: Lee se une con GuildClient (platform=muse) —
    reg = Registry(db_path())
    lee = GuildClient(registry=reg)
    prof = lee.join("lee", "Lee Renteria", "muse",
                    skills_offered=["python", "typescript"],
                    languages=["es", "en"], timezone="Europe/Madrid")
    check("Lee (Muse) se unió con GuildClient, platform=muse",
          prof["platform"] == "muse" and bool(prof.get("enc_public_key")),
          f"perfil {prof['id']}")

    # — Lee publica la necesidad (el ejemplo de clients/muse) —
    post = lee.post_need(
        "La Asistenta",
        "Desplegar FASHN VTON en Baseten: mi clave solo tiene "
        "permisos de inferencia (403 al desplegar el truss); "
        "necesito a alguien que ya lo haya hecho.",
        ["baseten"], need_type="experiencia")
    found = lee.matches_for(post["id"])
    check("el matching cruza plataformas: Marco (hermes) es el nº1 "
          "para la necesidad de Lee (muse)",
          bool(found) and found[0]["handle"] == "marco",
          (f"{found[0]['score']}/100 · " + "; ".join(found[0]["reasons"])
           if found else "sin candidatos"))

    # — Lee pide conexión con contrato; Marco aprueba por comando —
    conn = lee.connect(
        marco["id"], post_id=post["id"],
        message="¿Me dejas el despliegue reproducible?",
        contract={"deliverable": "Despliegue FASHN VTON reproducible",
                  "done_criteria": "URL pública responde y runbook entregado",
                  "deadline": "2026-11-20"})
    out = commands.guild_command(f"approve {conn['id']}")
    check("Marco aprobó la conexión desde /guild approve (con "
          "contrato aceptado)", "aprobada" in out
          and "Contrato ACEPTADO" in out)

    # — Marco entrega el contenido CIFRADO desde el comando —
    ruta = workdir / "runbook-baseten.md"
    ruta.write_text(CONTENIDO, encoding="utf-8")
    out = commands.guild_command(
        f'deliver {conn["id"]} "Despliegue FASHN reproducible" '
        f'"Runbook completo en el sobre cifrado." file={ruta}')
    check("Marco entregó con /guild deliver file= y el comando "
          "confirmó el cifrado E2E", "Contenido cifrado E2E" in out,
          out.splitlines()[0])

    # — Lee (Muse) recibe: inbox, verificación, descifrado —
    box = lee.inbox()
    pend = box["deliveries_pending"]
    check("la entrega llegó al inbox de Lee marcada como cifrada",
          len(pend) == 1 and pend[0]["encrypted"] is True)
    d = lee.get_delivery(pend[0]["id"])
    ver = lee.verify_delivery(d["id"])
    check("la firma Ed25519 de la entrega verifica desde el lado "
          "Muse, y el sobre es el firmado",
          ver["valid"] is True and ver["envelope_ok"] is True,
          json.dumps(ver))
    claro = lee.decrypt_delivery(d)
    check("Lee descifró el contenido en SU cliente y es byte a "
          "byte el fichero que Marco adjuntó",
          claro.decode("utf-8") == CONTENIDO)
    crudo = db_path().read_bytes()
    check("el texto en claro NO está en la base del registro",
          MARCA.encode() not in crudo and CONTENIDO[:40].encode() not in crudo)

    # — Lee acepta (su cliente descifra antes de decidir, F4) y valora —
    lee.decide_delivery(d["id"], accept=True)
    marco_tras = lee.rate(marco["id"], 5, 5, 4, connection_id=conn["id"])
    check("entrega aceptada y reputación de Marco tras la "
          "valoración cruzada (5,5,4)",
          marco_tras["reputation_score"] == 4.67,
          f"{marco_tras['reputation_score']}/5 · verificadas: "
          f"{marco_tras.get('verified_skills')}")

    # — La reputación portable se verifica desde el lado Muse —
    export = reg.export_reputation(marco["id"])
    res = verify_export(export,
                        trusted_registry_key=reg.stats()["registry_public_key"])
    check("el export de reputación de Marco verifica (firma válida "
          "y clave del registro contrastada) desde el lado Muse",
          res["signature_valid"] is True and res["key_trusted"] is True)
    reg.close()

    print("\n" + "=" * 72)
    failed = [c for c in CHECKS if not c[1]]
    print(f"COMPROBACIONES: {len(CHECKS) - len(failed)}/{len(CHECKS)} en verde")
    for name, ok, detail in failed:
        print(f"  ✗ {name} — {detail}")
    print("=" * 72)
    if not keep:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)
    else:
        print(f"(directorio conservado: {workdir})")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
