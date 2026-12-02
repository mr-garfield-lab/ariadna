"""Compara un paso de la receta: qué vértices movió una capa y si alguno quedó fuera de su zona (lo lanza receta.py).
blender -b --python comprobar_paso.py -- ANTES.blend DESPUES.blend SALIDA.json [ZMIN ZMAX]

Una capa no debe tocar nada fuera de su zona (lo que antes se comprobaba a mano en cada entrega: «0 mm fuera de mi zona»). Dentro de una
misma cadena la malla no cambia de topología, así que se compara vértice a vértice en reposo, en la malla deformada más grande."""
import json
import sys

import bpy
import numpy as np

a = sys.argv[sys.argv.index("--") + 1:]
antes, despues, salida = a[0], a[1], a[2]
# zona: franja de altura (ZMIN ZMAX) o regiones con nombre (--regiones LEYENDA.json MARGEN_M NOMBRE…), del mapa anatómico (`region` en la malla)
regiones = None
if len(a) >= 4 and a[3] == "--regiones":
    leyenda = json.load(open(a[4], encoding="utf-8"))["regiones"]
    margen, permitidas = float(a[5]), a[6:]
    regiones = {leyenda[r]["codigo"] for r in permitidas if r in leyenda}
    zona = None
else:
    zona = (float(a[3]), float(a[4])) if len(a) >= 5 else None
CODIGOS = None


def leer(ruta):
    bpy.ops.wm.open_mainfile(filepath=ruta)
    o = max((o for o in bpy.data.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)), key=lambda o: len(o.data.vertices))
    M = np.array(o.matrix_world)
    co = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get("co", co)
    global CODIGOS
    if regiones is not None and CODIGOS is None:
        at = o.data.attributes.get("region")
        if at is None:
            raise SystemExit("la malla no tiene el atributo `region`: pasa antes regiones_blender.py (la receta lo hace sola si alguna capa usa regiones)")
        CODIGOS = np.empty(len(o.data.vertices), dtype=np.int32)
        at.data.foreach_get("value", CODIGOS)
    return o.name, co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]


nombre, P0 = leer(antes)
_, P1 = leer(despues)
r = {"malla": nombre, "vertices": len(P0)}
if len(P1) != len(P0):
    r["error"] = f"la capa cambió el número de vértices ({len(P0)} → {len(P1)}): no se puede comparar"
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
        dentro = np.isin(CODIGOS, list(regiones))
        sospechosos = np.where((d > TOLERANCIA) & ~dentro)[0]
        if len(sospechosos):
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
            cods, cuantos = np.unique(CODIGOS[fuera_idx], return_counts=True)
            r["fuera_por_region"] = {nombre_de[int(c)]: {"vertices": int(k), "max_mm": round(float(d[fuera_idx][CODIGOS[fuera_idx] == c].max()) * 1000, 2)}
                                     for c, k in zip(cods, cuantos)}
    elif zona:
        fuera = (d > TOLERANCIA) & ((P0[:, 2] < zona[0]) | (P0[:, 2] > zona[1]))
        r["fuera_de_zona"] = int(fuera.sum())
        r["fuera_max_mm"] = round(float(d[fuera].max()) * 1000, 3) if fuera.any() else 0.0
json.dump(r, open(salida, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("PASO OK", json.dumps(r, ensure_ascii=False))
