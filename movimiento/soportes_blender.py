"""Auditoría de soportes: cuánto cuerpo sostiene cada hueso (el visor lo lanza; el veredicto lo da visor.py).
blender -b MODELO.blend --python soportes_blender.py -- SALIDA.json

Lo aprendido con un cuerpo humano de prueba: un solo hueso (`raiz`) sostenía pelvis, abdomen, pecho, espalda, cuello y cabeza, y cuando algo tiraba de él se rompía medio
cuerpo; y había huesos de apoyo (las láminas de la cadera) que no sostenían nada. Para cada hueso, con todas las mallas que deforma el esqueleto:
- vértices con peso > 0,5 y > 0,05 (en % del total);
- alto de su zona fuerte (m) y en % de la altura del modelo;
- alcance: distancia (p95) de su piel al hueso dividida por el largo del hueso (un hueso corto que mueve piel lejana tira de ella como una palanca)."""
import json
import sys

import bpy
import numpy as np

SALIDA = sys.argv[sys.argv.index("--") + 1]
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
# solo lo que se ve: el molde y las láminas ocultas también tienen pesos y falseaban la cuenta (las láminas de la cadera parecían sostener algo)
mallas = [o for o in bpy.data.objects if o.type == "MESH" and not o.hide_render and any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]
puntos, pesos, areas = [], {}, []
total = 0
for o in mallas:
    M = np.array(o.matrix_world)
    co = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get("co", co)
    puntos.append(co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3])
    # área de piel de cada vértice: los porcentajes por vértice engañaban con piezas muy densas (pies 38 % de los vértices, manos)
    o.data.calc_loop_triangles()
    tri = np.empty(len(o.data.loop_triangles) * 3, dtype=np.int64)
    o.data.loop_triangles.foreach_get("vertices", tri)
    tri = tri.reshape(-1, 3)
    q3 = puntos[-1][tri]
    a3 = np.zeros(len(o.data.vertices))
    np.add.at(a3, tri.ravel(), np.repeat(np.linalg.norm(np.cross(q3[:, 1] - q3[:, 0], q3[:, 2] - q3[:, 0]), axis=1) / 6, 3))
    areas.append(a3)
    nombres = {g.index: g.name for g in o.vertex_groups}
    for v in o.data.vertices:
        for g in v.groups:
            n = nombres[g.group]
            if g.weight > 0.01 and n in arm.data.bones:
                pesos.setdefault(n, ([], []))
                pesos[n][0].append(total + v.index)
                pesos[n][1].append(g.weight)
    total += len(o.data.vertices)
P = np.vstack(puntos)
AREA = np.concatenate(areas)
AREA_TOTAL = float(AREA.sum())
altura = float(P[:, 2].max() - P[:, 2].min())
huesos = {}
for b in arm.data.bones:
    if not b.use_deform:
        continue
    if b.name not in pesos:
        huesos[b.name] = {"vertices_fuertes_pct": 0.0, "vertices_pct": 0.0, "area_fuerte_pct": 0.0}
        continue
    idx, w = np.array(pesos[b.name][0]), np.array(pesos[b.name][1])
    h, t = np.array(arm.matrix_world @ b.head_local), np.array(arm.matrix_world @ b.tail_local)
    ab = t - h
    largo = max(float(np.linalg.norm(ab)), 1e-3)
    q = P[idx]
    u = np.clip(((q - h) @ ab) / max(float(ab @ ab), 1e-12), 0, 1)
    dist = np.linalg.norm(q - (h + u[:, None] * ab), axis=1)
    fuerte = w > 0.5
    alto = float(np.ptp(q[fuerte, 2])) if fuerte.any() else 0.0
    huesos[b.name] = {"vertices_fuertes_pct": round(float(fuerte.sum()) / total * 100, 2), "vertices_pct": round(len(idx) / total * 100, 2),
                      "area_fuerte_pct": round(float(AREA[idx[fuerte]].sum()) / AREA_TOTAL * 100, 2),
                      "alto_zona_m": round(alto, 3), "alto_zona_pct": round(alto / altura * 100, 1), "largo_m": round(largo, 3),
                      "alcance_sobre_largo": round(float(np.percentile(dist[w > 0.05], 95)) / largo, 2) if (w > 0.05).any() else 0.0}
json.dump({"mallas": [o.name for o in mallas], "vertices": total, "area_m2": round(AREA_TOTAL, 3), "altura_m": round(altura, 3), "huesos": huesos}, open(SALIDA, "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("SOPORTES OK", SALIDA)
