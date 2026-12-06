"""Compara un paso de la receta: qué vértices movió una capa y si alguno quedó fuera de su zona (lo lanza receta.py).
blender -b --python comprobar_paso.py -- ANTES.blend DESPUES.blend SALIDA.json [ZMIN ZMAX]

Una capa no debe tocar nada fuera de su zona (lo que la persona y los agentes comprobaban a mano en cada entrega: «0 mm fuera de mi zona»). Dentro de una
misma cadena la malla no cambia de topología, así que se compara vértice a vértice en reposo, en la malla deformada más grande."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np

a = sys.argv[sys.argv.index("--") + 1:]
antes, despues, salida = a[0], a[1], a[2]
# zona: franja de altura (ZMIN ZMAX) o regiones con nombre (--regiones LEYENDA.json MARGEN_M NOMBRE…), del mapa anatómico (`region` en la malla)
regiones = None
if len(a) >= 4 and a[3] == "--regiones":
    leyenda = json.loads(Path(a[4]).read_text(encoding="utf-8"))["regiones"]
    margen, permitidas = float(a[5]), a[6:]
    regiones = {leyenda[r]["codigo"] for r in permitidas}
    zona = None
else:
    zona = (float(a[3]), float(a[4])) if len(a) >= 5 else None

def leer(ruta, nombre=None):
    bpy.ops.wm.open_mainfile(filepath=ruta, use_scripts=False)
    candidatas = [o for o in bpy.data.objects if o.type == "MESH"
                  and any(m.type == "ARMATURE" and m.object for m in o.modifiers)]
    o = next((o for o in candidatas if o.name == nombre), None) if nombre is not None else max(
        candidatas, key=lambda o: len(o.data.vertices), default=None)
    if o is None:
        raise ValueError(f"No se encontró la malla con armadura esperada en {ruta}.")
    M = np.array(o.matrix_world)
    co = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get("co", co)
    coords = co.reshape(-1, 3)
    aristas = sorted(tuple(sorted(e.vertices)) for e in o.data.edges)
    caras = []
    for p in o.data.polygons:
        vertices = tuple(p.vertices)
        i = vertices.index(min(vertices))
        caras.append(vertices[i:] + vertices[:i])
    codigos = None
    if regiones is not None and nombre is None:
        at = o.data.attributes.get("region")
        if at is None or at.domain != "POINT":
            raise ValueError("La malla no tiene el atributo de vértice `region`.")
        codigos = np.empty(len(o.data.vertices), dtype=np.int32)
        at.data.foreach_get("value", codigos)
    return o.name, coords, coords @ M[:3, :3].T + M[:3, 3], (aristas, sorted(caras)), codigos


def permutadas(a, b):
    if np.array_equal(a, b):
        return False
    return np.array_equal(a[np.lexsort(a.T)], b[np.lexsort(b.T)])

nombre, local0, P0, topo0, codigos = leer(antes)
_, local1, P1, topo1, _ = leer(despues, nombre)
r = {"malla": nombre, "vertices": len(P0), "fuera_de_zona": 0}
if len(P1) != len(P0):
    r["error"] = f"la capa cambió el número de vértices ({len(P0)} → {len(P1)}): no se puede comparar"
elif topo0 != topo1 or permutadas(local0, local1):
    r["error"] = "La capa cambió la conectividad indexada o permutó vértices."
elif not len(P0):
    r["error"] = "La malla no tiene vértices."
else:
    d = np.linalg.norm(P1 - P0, axis=1)
    movidos = d > 1e-5
    TOLERANCIA = 1e-4  # 0,1 mm: por debajo no se ve; las colas de los campos suaves dejaban restos de centésimas de milímetro en las regiones vecinas
    r.update({"movidos": int(movidos.sum()), "max_mm": round(float(d.max()) * 1000, 2)})
    if movidos.any():
        r["caja_movidos_m"] = [[round(float(x), 3) for x in P0[movidos].min(0)], [round(float(x), 3) for x in P0[movidos].max(0)]]
    if regiones is not None:
        # dentro: las regiones permitidas y lo que esté a menos de MARGEN de ellas (las capas se desvanecen en el borde, como debe ser)
        from mathutils.kdtree import KDTree
        dentro = np.isin(codigos, list(regiones))
        sospechosos = np.where((d > TOLERANCIA) & ~dentro)[0]
        if len(sospechosos) and dentro.any():
            kd = KDTree(int(dentro.sum()))
            for i, q in enumerate(P0[dentro]):
                kd.insert(q, i)
            kd.balance()
            lejos = np.array([kd.find(P0[i])[2] > margen for i in sospechosos])
            fuera_idx = sospechosos[lejos]
        else:
            fuera_idx = sospechosos
        r["fuera_de_zona"] = int(len(fuera_idx))
        r["fuera_max_mm"] = round(float(d[fuera_idx].max()) * 1000, 3) if len(fuera_idx) else 0.0
        if len(fuera_idx):  # en qué regiones cae lo que se salió: o la capa se sale de verdad, o su zona está mal declarada
            nombre_de = {v["codigo"]: k for k, v in leyenda.items()}
            cods, cuantos = np.unique(codigos[fuera_idx], return_counts=True)
            r["fuera_por_region"] = {nombre_de.get(int(c), str(c)): {"vertices": int(k), "max_mm": round(float(d[fuera_idx][codigos[fuera_idx] == c].max()) * 1000, 2)}
                                     for c, k in zip(cods, cuantos)}
    elif zona:
        fuera = (d > TOLERANCIA) & ((P0[:, 2] < zona[0]) | (P0[:, 2] > zona[1]))
        r["fuera_de_zona"] = int(fuera.sum())
        r["fuera_max_mm"] = round(float(d[fuera].max()) * 1000, 3) if fuera.any() else 0.0
Path(salida).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
print("PASO FALLA" if r.get("error") or r["fuera_de_zona"] else "PASO OK", json.dumps(r, ensure_ascii=False))
