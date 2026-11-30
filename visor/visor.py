"""Visor universal: un comando, cualquier modelo 3D, veredicto PASS/FALLA con sus motivos.
  py -3.12 visor.py MODELO.blend|.glb|.gltf|.fbx|.obj|.stl|.ply [--salida CARPETA] [--tris 8000]
Escribe revision.json y revision.md (veredicto, causas, avisos) y el detalle del taller de tacto (tacto.md).
Código de salida: 0 = PASS, 1 = FALLA, 2 = no se pudo revisar. Usa Blender en segundo plano (ver taller_tacto/tacto.py)."""
import argparse
import json
import sys
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
MODELOS = {".blend", ".glb", ".gltf", ".fbx", ".obj", ".stl", ".ply"}


def revisar_modelo(modelo, salida=None, tris=8000, ver=False):
    sys.path.insert(0, str(CARPETA.parent / "taller_tacto"))
    import tacto
    modelo = Path(modelo).resolve()
    salida = Path(salida).resolve() if salida is not None else modelo.parent / f"revision_{modelo.stem}"
    d = tacto.palpar(modelo, salida, tris, ver=ver)
    causas = [f"{k}: {({x: y for x, y in v.items() if x not in ('ok', 'cuales')})}" for k, v in d["reglas"].items() if not v["ok"]]
    avisos = []
    if d["bultos"]:
        avisos.append(f"{len(d['bultos'])} posibles bultos (el mayor, {d['bultos'][0]['desviacion_mm']} mm en {d['bultos'][0]['pieza']})")
    if d["ignorados"]:
        avisos.append("escenografía ignorada: " + ", ".join(d["ignorados"][:5]))
    pr = d["presupuesto"]
    avisos.append(f"calidad {pr['calidad']}/100 ({pr['sello']}); presupuesto orientativo {pr['sugerido'][0]}-{pr['sugerido'][1]} tris, el modelo está {pr['situacion']}")
    if pr["consejo_secciones"]:
        avisos.append("secciones: " + pr["consejo_secciones"])
    informe = {"tipo": "modelo", "veredicto": d["veredicto"], "causas": causas or ["Se cumplen los criterios medidos."], "avisos": avisos,
               "salida": str(salida), "piezas": d["piezas"], "triangulos": d["triangulos"], "medidas_m": d["medidas_m"],
               "area_alineada_con_ejes": d["superficie"]["area_alineada_con_ejes"], "calidad": pr["calidad"], "detalle": d["reglas"]["detalle_minimo"]["valor"],
               "limite": "El taller no ve las losas inclinadas: un modelo de cajas con caras en diagonal pasa. Mira también las imágenes."}
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    texto = (f"# Revisión de modelo: {modelo.name} — {d['veredicto']}\n\n" + "\n".join(f"- {c}" for c in informe["causas"] + avisos)
             + f"\n\nLímite: {informe['limite']}\n\nDetalle completo en `tacto.md`.\n")
    (salida / "revision.md").write_text(texto, encoding="utf-8")
    return informe


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("ruta", type=Path)
    ap.add_argument("--salida", type=Path)
    ap.add_argument("--tris", type=int, default=8000, help="presupuesto orientativo de triángulos (solo avisa)")
    ap.add_argument("--ver", action="store_true", help="abre Blender con ventana para ver el modelo mientras se revisa (opcional)")
    a = ap.parse_args()
    if a.ruta.suffix.lower() not in MODELOS:
        print(f"Tipo no admitido: {a.ruta.suffix}. Esta versión revisa modelos 3D: {', '.join(sorted(MODELOS))}.", file=sys.stderr)
        sys.exit(2)
    try:
        r = revisar_modelo(a.ruta, a.salida, a.tris, a.ver)
    except Exception as e:
        print("No se pudo revisar:", e, file=sys.stderr)
        sys.exit(2)
    print(f"{r['veredicto']}: {a.ruta.name} · {r['piezas']} piezas · {r['triangulos']} tris · calidad {r['calidad']}/100")
    for c in r["causas"] + r["avisos"]:
        print(" -", c)
    sys.exit(0 if r["veredicto"] == "PASS" else 1)
