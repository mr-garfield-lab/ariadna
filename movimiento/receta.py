"""Receta de capas: reconstruye un cuerpo final aplicando, en orden, capas (scripts de Blender) sobre una base, y comprueba cada paso.
py -3.12 receta.py RECETA.json [--sin-comprobar]

Lo aprendido con un cuerpo humano de prueba: el detalle (pierna baja, nalgas, abdomen, color, brazos…) se hace como capas sobre una base; si la base cambia (otra piel, por la
licencia, o la nueva entrega de un agente) hay que volver a aplicarlas todas, en el mismo orden, y comprobar que cada una solo tocó su zona. A mano se perdía el orden.

RECETA.json (rutas relativas al archivo de la receta):
{"base": "…/maniqui_ia.blend", "salida": "…/maniqui_ia.blend",
 "capas": [{"nombre": "nalgas", "script": "…/nalgas.py", "args": [], "zona_z": [0.70, 1.06]}, …]}
Cada capa se llama `blender -b ENTRADA --python SCRIPT -- SALIDA args…` y debe guardar SALIDA. La zona es opcional y se da de una de dos maneras:
- `zona_regiones: ["gluteo_D", …]` (+ `margen_m`, 0,03 por defecto): regiones del mapa anatómico (`visor_revision/regiones_blender.py`, que la receta pone sobre la base);
  vale para cualquier versión del cuerpo porque las regiones salen del esqueleto;
- `zona_z: [zmin, zmax]` (m): una franja de altura; `"zona_z": []` dice que la capa no mueve ningún vértice (por ejemplo, el color).
Fuera de su zona la capa no puede mover nada: si mueve algo, la receta falla.
Deja la salida, los pasos intermedios en `<salida>_pasos/` y `<salida>.receta.json` con huellas, tiempos y lo que movió cada capa."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
BLENDER = os.environ.get("ARIADNA_BLENDER") or shutil.which("blender") or "blender"


def huella(ruta):
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()[:16]


def blender(*args):
    p = subprocess.run([BLENDER, "-b", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise RuntimeError(p.stdout[-3000:])
    return p.stdout


def main(argv):
    receta_ruta = Path(argv[0]).resolve()
    comprobar = "--sin-comprobar" not in argv
    r = json.loads(receta_ruta.read_text(encoding="utf-8"))
    rel = lambda x: (receta_ruta.parent / x).resolve()
    base, salida = rel(r["base"]), rel(r["salida"])
    pasos = salida.parent / f"{salida.stem}_pasos"
    pasos.mkdir(parents=True, exist_ok=True)
    hecho = {"receta": str(receta_ruta), "base": str(base), "base_huella": huella(base), "blender": BLENDER, "capas": []}
    entrada, fallos = base, []
    leyenda = None
    if comprobar and any("zona_regiones" in c for c in r["capas"]):
        # el mapa anatómico se pone una vez sobre la base; las capas solo mueven vértices, así que el atributo `region` llega hasta el final
        con_regiones = pasos / "00_regiones.blend"
        blender(base, "--python", AQUI / "regiones_blender.py", "--", con_regiones, pasos)
        entrada, leyenda = con_regiones, pasos / "regiones.json"
        hecho["regiones"] = json.loads(leyenda.read_text(encoding="utf-8"))["regiones"]
    for k, c in enumerate(r["capas"], 1):
        script = rel(c["script"])
        destino = salida if k == len(r["capas"]) else pasos / f"{k:02d}_{c['nombre']}.blend"
        t = time.time()
        log = blender(entrada, "--python", script, "--", destino, *c.get("args", []))
        paso = {"nombre": c["nombre"], "script": str(script), "script_huella": huella(script), "args": c.get("args", []), "segundos": round(time.time() - t, 1),
                "salida": str(destino), "ultima_linea": [l for l in log.splitlines() if l.strip()][-2:]}
        if comprobar and ("zona_z" in c or "zona_regiones" in c):
            informe = pasos / f"{k:02d}_{c['nombre']}.comprobacion.json"
            if "zona_regiones" in c:
                zona = ["--regiones", leyenda, c.get("margen_m", 0.03), *c["zona_regiones"]]
            else:
                zona = c["zona_z"] or [1e9, -1e9]  # vacía: cualquier vértice movido está «fuera»
            blender("--python", AQUI / "comprobar_paso.py", "--", entrada, destino, informe, *zona)
            paso["comprobacion"] = json.loads(informe.read_text(encoding="utf-8"))
            if paso["comprobacion"].get("error") or paso["comprobacion"].get("fuera_de_zona", 0):
                fallos.append(f"{c['nombre']}: {paso['comprobacion'].get('error') or str(paso['comprobacion']['fuera_de_zona']) + ' vértices movidos fuera de su zona'}")
        hecho["capas"].append(paso)
        print(f"[{k}/{len(r['capas'])}] {c['nombre']} · {paso['segundos']} s" + (f" · movidos {paso['comprobacion'].get('movidos')}, fuera de zona "
              f"{paso['comprobacion'].get('fuera_de_zona', '-')}" if "comprobacion" in paso else ""), flush=True)
        entrada = destino
    hecho.update({"salida": str(salida), "salida_huella": huella(salida), "veredicto": "FALLA" if fallos else "PASS", "fallos": fallos})
    Path(str(salida) + ".receta.json").write_text(json.dumps(hecho, ensure_ascii=False, indent=1), encoding="utf-8")
    print(hecho["veredicto"], salida, *fallos, sep="\n")
    return 1 if fallos else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
