"""Receta de capas: reconstruye un cuerpo final aplicando, en orden, capas (scripts de Blender) sobre una base, y comprueba cada paso.
py -3.12 receta.py RECETA.json

Lo aprendido con el cuerpo base: el detalle (pierna baja, nalgas, abdomen, color, brazos…) se hace como capas sobre una base; si la base cambia (otra piel, por la
licencia, o la nueva entrega de un agente) hay que volver a aplicarlas todas, en el mismo orden, y comprobar que cada una solo tocó su zona. A mano se perdía el orden.

RECETA.json (rutas relativas al archivo de la receta):
{"base": "…/maniqui_ia.blend", "salida": "…/maniqui_ia.blend",
 "capas": [{"nombre": "nalgas", "script": "…/nalgas.py", "args": [], "zona_z": [0.70, 1.06]}, …]}
Cada capa se llama con Blender en segundo plano y debe guardar la ruta que recibe como primer argumento.
La zona es opcional y se da de una de dos maneras:
- `zona_regiones: ["gluteo_D", …]` (+ `margen_m`, 0,03 por defecto): regiones del mapa anatómico (`visor/regiones_blender.py`, que la receta pone sobre la base);
  vale para cualquier versión del cuerpo porque las regiones salen del esqueleto;
- `zona_z: [zmin, zmax]` (m): una franja de altura; `"zona_z": []` dice que la capa no mueve ningún vértice (por ejemplo, el color).
Fuera de su zona la capa no puede mover nada: si mueve algo, la receta falla.
Deja la salida, los pasos intermedios en `<salida>_pasos/` y `<salida>.receta.json` con huellas, tiempos y lo que movió cada capa."""
import hashlib
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

AQUI = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(AQUI.parent / "visor"))
from publicacion import publicacion_exclusiva

BLENDER = os.environ.get("VISOR_BLENDER") or shutil.which("blender") or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def huella(ruta):
    with ruta.open("rb") as archivo:
        return hashlib.file_digest(archivo, "sha256").hexdigest()[:16]


def blender(*args):
    p = subprocess.run([BLENDER, "-b", "--factory-startup", "--disable-autoexec",
                        "--python-exit-code", "1", *map(str, args)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise RuntimeError(p.stdout[-3000:])
    return p.stdout


def main(argv):
    parser = argparse.ArgumentParser(description="Aplica y comprueba una receta de capas.")
    parser.add_argument("receta", type=Path)
    receta_ruta = parser.parse_args(argv).receta.resolve()
    r = json.loads(receta_ruta.read_text(encoding="utf-8"))
    rel = lambda x: (receta_ruta.parent / x).resolve()
    base, salida = rel(r["base"]), rel(r["salida"])
    run_id = str(uuid4())
    pasos = salida.parent / f"{salida.stem}_pasos" / run_id
    pasos.mkdir(parents=True, exist_ok=True)
    candidato = salida.with_name(f".{salida.stem}_{run_id}.blend")
    hecho = {"receta": str(receta_ruta), "base": str(base), "base_huella": huella(base), "blender": BLENDER,
             "run_id": run_id, "capas": []}
    entrada, fallos = base, []
    leyenda = None
    try:
        if any("zona_regiones" in c for c in r["capas"]):
            con_regiones = pasos / "00_regiones.blend"
            blender(base, "--python", AQUI.parent / "visor" / "regiones_blender.py", "--", con_regiones, pasos)
            entrada, leyenda = con_regiones, pasos / "regiones.json"
            hecho["regiones"] = json.loads(leyenda.read_text(encoding="utf-8"))["regiones"]
        for k, c in enumerate(r["capas"], 1):
            script = rel(c["script"])
            ult = k == len(r["capas"])
            destino = candidato if ult else pasos / f"{k:02d}_{c['nombre']}.blend"
            t = time.perf_counter()
            log = blender(entrada, "--python", script, "--", destino, *c.get("args", []))
            if not destino.is_file():
                raise RuntimeError(f"La capa {c['nombre']} no guardó {destino}.")
            paso = {"nombre": c["nombre"], "script": str(script), "script_huella": huella(script),
                    "args": c.get("args", []), "segundos": round(time.perf_counter() - t, 1),
                    "salida": str(salida if ult else destino),
                    "ultima_linea": [l for l in log.splitlines() if l.strip()][-2:]}
            hecho["capas"].append(paso)
            informe = pasos / f"{k:02d}_{c['nombre']}.comprobacion.json"
            zona = []
            if "zona_regiones" in c:
                zona = ["--regiones", leyenda, c.get("margen_m", 0.03), *c["zona_regiones"]]
            elif "zona_z" in c:
                zona = c["zona_z"] or [1e9, -1e9]
            try:
                blender("--python", AQUI / "comprobar_paso.py", "--", entrada, destino, informe, *zona)
                comprobacion = json.loads(informe.read_text(encoding="utf-8"))
                if not isinstance(comprobacion, dict) or (not comprobacion.get("error") and any(
                    type(comprobacion.get(k)) is not int or comprobacion[k] < 0
                    for k in ("vertices", "movidos", "fuera_de_zona")
                )):
                    raise ValueError("Comprobación incompleta.")
            except (OSError, ValueError, RuntimeError) as exc:
                comprobacion = {"error": f"Falló el comprobador de la capa: {exc}"}
            paso["comprobacion"] = comprobacion
            if comprobacion.get("error") or comprobacion["fuera_de_zona"]:
                detalle = comprobacion.get("error") or f"{comprobacion['fuera_de_zona']} vértices movidos fuera de su zona"
                fallos.append(f"{c['nombre']}: {detalle}")
                break
            print(f"[{k}/{len(r['capas'])}] {c['nombre']} · {paso['segundos']} s · "
                  f"movidos {comprobacion['movidos']}, fuera de zona {comprobacion['fuera_de_zona']}", flush=True)
            entrada = destino
        if not r["capas"]:
            shutil.copyfile(base, candidato)
    except (OSError, ValueError, RuntimeError) as exc:
        fallos.append(str(exc))
    try:
        with publicacion_exclusiva(salida.with_name(f".{salida.name}.receta_en_curso")):
            vigente = salida if fallos else candidato
            hecho.update(salida=str(salida), salida_huella=huella(vigente) if vigente.is_file() else None,
                         veredicto="FALLA" if fallos else "PASS", fallos=fallos)
            informe = pasos / "receta.json"
            informe.write_text(json.dumps(hecho, ensure_ascii=False, indent=1), encoding="utf-8")
            if not fallos:
                candidato.replace(salida)
            informe.replace(salida.with_name(f"{salida.name}.receta.json"))
    finally:
        candidato.unlink(missing_ok=True)
        candidato.with_suffix(".blend1").unlink(missing_ok=True)
    print(hecho["veredicto"], salida, *fallos, sep="\n")
    return 1 if fallos else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(f"Error de receta. {exc}", file=sys.stderr)
        raise SystemExit(2)
