#!/usr/bin/env python3
"""INSTALACIÓN LIMPIA DESDE CERO — nació en v0.7.0; reejecutable en la versión del árbol.

Cierra el límite declarado en ESTADO («una instalación limpia
desde cero de la release con su propio instalador»): nada de
copias a mano ni del cargador suelto — el camino PROPIO de la
release oficial de Hermes, de principio a fin, con tiempos:

  1. Se construye un repo git con el árbol candidato (el árbol
     local de guild-plugin, sin .venv ni cachés) y se hace un
     CLON FRESCO de él.
  2. Se instala con `hermes plugins install file://<clon>
     --enable --yes-deps` — el CLI de la release oficial
     (GUILD_HERMES_CHECKOUT, que se verifica
     LIMPIO antes y después y no se modifica), con un HERMES_HOME
     virgen. El instalador corre su escaneo de seguridad con la
     configuración por defecto: si bloquea, eso es el resultado.
  3. Humo sobre el plugin INSTALADO (el runner carga la copia que
     dejó el instalador, no el árbol fuente): servidor GUILD real
     + Lee por HTTP + fases load/act1/act2 del runner — join,
     post, match, connect, deliver, y cierre por el cliente.

El script imprime tiempos reales, sin promesa de minutos.

Uso: .venv/bin/python scripts/demo_clean_install.py [--keep]
Sale con código 0 solo si TODAS las comprobaciones pasan.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from guild.client import GuildClient          # noqa: E402
from guild.server import make_server          # noqa: E402

HOME = Path.home()
CHECKOUT = Path(os.environ.get("GUILD_HERMES_CHECKOUT", ""))
if not os.environ.get("GUILD_HERMES_CHECKOUT"):
    raise SystemExit("set GUILD_HERMES_CHECKOUT to a Hermes checkout "
                     "(and GUILD_HERMES_PYTHON if it has no .venv)")
RUNNER = ROOT / "scripts" / "hermes_side_runner.py"
EXCLUIR = {".venv", ".git", ".pytest_cache", "__pycache__"}

CHECKS: list[tuple[str, bool, str]] = []
TIEMPOS: list[tuple[str, float]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))
    print(f"  {'✓' if ok else '✗'} {name}{(' — ' + detail) if detail else ''}")


def crono(nombre: str, t0: float) -> float:
    dt = time.monotonic() - t0
    TIEMPOS.append((nombre, dt))
    print(f"  ⏱ {nombre}: {dt:.1f} s")
    return dt


def find_hermes_python(checkout: Path) -> Path | None:
    override = os.environ.get("GUILD_HERMES_PYTHON")
    candidates = [override] if override else []
    # No personal paths: GUILD_HERMES_PYTHON, else the checkout venv.
    candidates += [str(checkout / ".venv/bin/python"),
                   str(checkout / "venv/bin/python")]
    for cand in candidates:
        if not cand:
            continue
        try:
            probe = subprocess.run(
                [cand, "-c",
                 f"import sys; sys.path.insert(0, {str(checkout)!r}); "
                 "import hermes_cli.plugins"],
                capture_output=True, timeout=90)
        except Exception:
            continue
        if probe.returncode == 0:
            return Path(cand)
    return None


def checkout_limpio() -> bool:
    out = subprocess.run(["git", "-C", str(CHECKOUT), "status", "--porcelain"],
                         capture_output=True, text=True).stdout.strip()
    return out == ""


def main() -> int:
    keep = "--keep" in sys.argv
    total0 = time.monotonic()
    print("=" * 72)
    print("GUILD · INSTALACIÓN LIMPIA DESDE CERO (camino propio de la release)")
    print("=" * 72)
    if not (CHECKOUT / "hermes_cli" / "plugins.py").exists():
        print(f"✗ checkout de la release no encontrado en {CHECKOUT}")
        return 2
    head = subprocess.run(["git", "-C", str(CHECKOUT), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    print(f"checkout de la release: {CHECKOUT} @ {head[:12]}")
    check("el checkout de la release está limpio al empezar",
          checkout_limpio())
    hermes_py = find_hermes_python(CHECKOUT)
    if hermes_py is None:
        print("✗ sin intérprete de Hermes capaz de importar hermes_cli")
        return 2
    print(f"intérprete Hermes: {hermes_py}")

    workdir = Path(tempfile.mkdtemp(prefix="guild-clean-install-"))
    print(f"directorio de trabajo temporal: {workdir}")

    # — 1 · repo candidato + clon fresco —
    t = time.monotonic()
    src_repo = workdir / "src-repo"
    shutil.copytree(ROOT, src_repo,
                    ignore=lambda d, names: [n for n in names
                                             if n in EXCLUIR
                                             or n.endswith(".pyc")])
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                ["git", "-c", "user.email=prueba@guild.local",
                 "-c", "user.name=Prueba GUILD", "commit", "-qm", "candidato"]):
        subprocess.run(cmd, cwd=src_repo, check=True, capture_output=True)
    clon = workdir / "clon-fresco"
    subprocess.run(["git", "clone", "-q", str(src_repo), str(clon)],
                   check=True, capture_output=True)
    crono("clon fresco del plugin", t)
    check("el clon fresco trae el manifiesto del plugin",
          (clon / "plugin.yaml").exists())

    # — 2 · instalación con el CLI de la release —
    t = time.monotonic()
    hermes_home = workdir / "hermes-home"
    env = dict(os.environ)
    env["HERMES_HOME"] = str(hermes_home)
    env["PYTHONPATH"] = str(CHECKOUT)
    proc = subprocess.run(
        [str(hermes_py), "-m", "hermes_cli.main", "plugins", "install",
         f"file://{clon}", "--enable", "--yes-deps"],
        cwd=CHECKOUT, env=env, capture_output=True, text=True, timeout=600)
    crono("hermes plugins install (con su escaneo por defecto)", t)
    salida = proc.stdout + proc.stderr
    decision = [ln.strip() for ln in salida.splitlines() if "Decision:" in ln]
    instalados = [p for p in glob.glob(str(hermes_home / "plugins" / "*" / "plugin.yaml"))]
    instalado = None
    for p in instalados:
        if "hermes-guild" in Path(p).read_text(errors="replace"):
            instalado = Path(p).parent
    check("el instalador de la release NO bloqueó el plugin "
          "(escaneo con la configuración por defecto)",
          instalado is not None,
          (decision[0] if decision else salida.strip().splitlines()[-1]
           if salida.strip() else f"returncode={proc.returncode}"))
    if instalado is None:
        print(salida[-3000:])
        return 1
    version = re.search(r"version:\s*(\S+)",
                        (instalado / "plugin.yaml").read_text())
    print(f"  plugin instalado en: {instalado} "
          f"(versión {version.group(1) if version else '?'})")

    # — 3 · humo sobre el plugin INSTALADO —
    t = time.monotonic()
    data_dir = workdir / "guild-data"
    data_dir.mkdir(parents=True)
    server = make_server(str(data_dir / "guild.db"), "127.0.0.1", 0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    runner_home = workdir / "runner-hermes-home"
    runner_home.mkdir(parents=True, exist_ok=True)
    (runner_home / "config.yaml").write_text(
        "plugins:\n  entries:\n    hermes-guild:\n      settings:\n"
        f"        registry_url: \"{base}\"\n", encoding="utf-8")
    try:
        lee = GuildClient(base_url=base)
        lee.join("lee", "Lee", "Muse",
                 skills_offered=["python", "typescript"],
                 languages=["es", "en"], timezone="Europe/Madrid")
        post = lee.post_need(
            "La Asistenta",
            "Desplegar FASHN VTON en Baseten con una clave que solo "
            "tiene permisos de inferencia (403 al desplegar).",
            ["baseten"], need_type="experiencia")

        def run_phase(phase: str, extra: list[str]) -> dict:
            e = dict(os.environ)
            e["HERMES_HOME"] = str(workdir / "runner-hermes-home")
            e["GUILD_DATA_DIR"] = str(data_dir)  # server DB only; Hermes ignores it
            e.pop("GUILD_REGISTRY_URL", None)  # config.yaml carries it
            e["PYTHONIOENCODING"] = "utf-8"
            p = subprocess.run(
                [str(hermes_py), str(RUNNER), "--checkout", str(CHECKOUT),
                 "--plugin-src", str(instalado), "--workdir", str(workdir),
                 "--phase", phase, *extra],
                capture_output=True, text=True, env=e, timeout=300)
            res = {}
            for line in p.stdout.splitlines():
                if line.startswith("RESULT "):
                    res = json.loads(line[len("RESULT "):])
            if p.returncode != 0:
                print(p.stdout[-1500:])
                print(p.stderr[-1500:])
            return res

        r_load = run_phase("load", [])
        check("el plugin INSTALADO carga sin error en la release",
              r_load.get("load_error") is None,
              f"error={r_load.get('load_error')}")
        check("registra 4 tools, hook y comando /guild",
              len(r_load.get("tools", [])) == 4
              and sorted(r_load.get("hooks", [])) == ["on_session_start", "pre_llm_call"]
              and r_load.get("commands") == ["guild"])
        r1 = run_phase("act1", ["--post-id", post["id"]])
        check("join + match + connect desde el plugin instalado",
              bool(r1.get("marco_profile_id")) and bool(r1.get("conn_id")),
              f"conn={r1.get('conn_id')}")
        lee.approve_connection(r1["conn_id"], approve=True)
        run_phase("act2", ["--conn-id", r1["conn_id"]])
        inbox = lee.inbox()
        check("la entrega del plugin instalado llegó al inbox de Lee",
              len(inbox["deliveries_pending"]) == 1)
        lee.decide_delivery(inbox["deliveries_pending"][0]["id"], accept=True)
        lee.rate(r1["marco_profile_id"], 5, 5, 4,
                 connection_id=r1["conn_id"])
        marco = lee._http("GET", "/v1/profiles/marco")
        check("flujo completo cerrado: reputación 4.67 y baseten "
              "verificada", marco["reputation_score"] == 4.67
              and "baseten" in (marco.get("verified_skills") or []),
              f"{marco['reputation_score']}/5")
    finally:
        server.shutdown()
    crono("humo completo (join → post → match → connect → deliver "
          "→ accept → rate)", t)

    check("el checkout de la release sigue limpio al terminar",
          checkout_limpio())
    total = time.monotonic() - total0
    print("\n" + "-" * 72)
    for nombre, dt in TIEMPOS:
        print(f"  {nombre}: {dt:.1f} s")
    print(f"  TOTAL (clon + instalación + humo): {total:.1f} s "
          f"({total / 60:.2f} min)")
    print("-" * 72)
    failed = [c for c in CHECKS if not c[1]]
    print(f"COMPROBACIONES: {len(CHECKS) - len(failed)}/{len(CHECKS)} en verde")
    for name, ok, detail in failed:
        print(f"  ✗ {name} — {detail}")
    print("=" * 72)
    if not keep:
        shutil.rmtree(workdir, ignore_errors=True)
    else:
        print(f"(directorio conservado: {workdir})")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
