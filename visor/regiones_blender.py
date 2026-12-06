"""Mapa anatómico: pone a cada vértice de la piel el nombre de su región (pecho, abdomen, glúteo, muslo por delante…) como atributo `region`.
blender -b MODELO.blend --python regiones_blender.py -- SALIDA.blend SALIDA_DIR

Por qué: las capas y las revisiones hablaban de franjas de altura («de 0,74 a 1,04 m»), que se rompen si cambian las proporciones, y una revisión no puede saber si un
pliegue es natural (la cara interna del codo al doblarlo) o un defecto sin saber dónde está (lo señaló la revisión externa de GPT). Las regiones se calculan desde el
esqueleto (qué hueso manda en cada vértice, dónde está a lo largo de ese hueso) y la orientación de la piel en reposo (delante, detrás, dentro, fuera), así que se
vuelven a calcular igual en cualquier versión del cuerpo, sin depender de números de vértice. Se guardan los nombres en `regiones.json` y un mapa en color."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np

a = sys.argv[sys.argv.index("--") + 1:]
SALIDA, CARPETA = a[0], Path(a[1])
CARPETA.mkdir(parents=True, exist_ok=True)
arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
if arm is None:
    raise SystemExit("No se encontro ninguna armadura en el archivo .blend.")
candidatas_piel = [o for o in bpy.data.objects if o.type == "MESH" and not o.hide_render and any(m.type == "ARMATURE" for m in o.modifiers)]
if not candidatas_piel:
    raise SystemExit("No se encontro ninguna malla con modificador ARMATURE visible para render.")
piel = max(candidatas_piel, key=lambda o: len(o.data.vertices))

HUESOS_ANATOMICOS = ("rodilla_D", "rodilla_I", "codo_D", "codo_I", "muneca_D", "muneca_I", "tobillo_D", "tobillo_I")
faltantes = [h for h in HUESOS_ANATOMICOS if h not in arm.data.bones]
if faltantes:
    # Degradacion limpia para rigs no-Ariadna (Mixamo, Rigify, robots, genericos):
    # purgar cualquier atributo/propiedad `region`/`regiones` obsoleto para evitar que
    # deformacion_blender.py reactive un mapa inaplicable y suprima autointersecciones reales.
    at_viejo = piel.data.attributes.get("region")
    if at_viejo is not None:
        piel.data.attributes.remove(at_viejo)
    if "regiones" in piel.keys():
        del piel["regiones"]
    piel["regiones_aplicable"] = False
    (CARPETA / "regiones.json").write_text(
        json.dumps(
            {
                "malla": piel.name,
                "aplicable": False,
                "motivo": "armadura sin nomenclatura anatomica Ariadna",
                "huesos_faltantes": faltantes,
                "regiones": {},
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    bpy.ops.wm.save_as_mainfile(filepath=SALIDA)
    print(f"REGIONES OMITIDAS (rig no-Ariadna; faltan {len(faltantes)} huesos: {', '.join(faltantes)})")
    sys.exit(0)
M = np.array(piel.matrix_world)
n = len(piel.data.vertices)
co, nor = np.empty(n * 3), np.empty(n * 3)
piel.data.vertices.foreach_get("co", co)
piel.data.vertices.foreach_get("normal", nor)
P = co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
N = nor.reshape(-1, 3) @ np.linalg.inv(M[:3, :3])
N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-9)
cab = lambda b: np.array(arm.matrix_world @ arm.data.bones[b].head_local)
col = lambda b: np.array(arm.matrix_world @ arm.data.bones[b].tail_local)

# hueso que más manda en cada vértice
grupos = {g.index: g.name for g in piel.vertex_groups}
peso_max, hueso = np.zeros(n), np.array([""] * n, dtype=object)
for v in piel.data.vertices:
    for g in v.groups:
        nombre = grupos[g.group]
        if nombre in arm.data.bones and g.weight > peso_max[v.index]:
            peso_max[v.index], hueso[v.index] = g.weight, nombre


def a_lo_largo(b):
    h, t = cab(b), col(b)
    ab = t - h
    return ((P - h) @ ab) / max(float(ab @ ab), 1e-12)


lado = np.where(P[:, 0] < 0, "_D", "_I")
sg = np.sign(P[:, 0])
region = np.array(["otra"] * n, dtype=object)
z = P[:, 2]


def angulo_tronco():
    """Ángulo alrededor del tronco en cada altura (0 delante, ±180 detrás, 90 hacia fuera), con la sección normalizada por su ancho y su fondo.
    Con las normales la decisión salía salpicada: a escala de milímetros la piel de la IA tiene las normales ruidosas."""
    ang = np.zeros(n)
    cortes = np.floor((z - z.min()) / 0.02).astype(int)
    medio = np.abs(P[:, 0]) < 0.22
    for c in np.unique(cortes):
        m = cortes == c
        q = P[m & medio]
        if len(q) < 10:
            continue
        cy, hx, hy = (q[:, 1].min() + q[:, 1].max()) / 2, max(np.abs(q[:, 0]).max(), 1e-3), max((q[:, 1].max() - q[:, 1].min()) / 2, 1e-3)
        ang[m] = np.degrees(np.arctan2(np.abs(P[m, 0]) / hx, -(P[m, 1] - cy) / hy))
    return ang


def angulo_miembro(b, s):
    """Ángulo alrededor del eje del hueso (0 delante, 180 detrás, +90 por fuera, −90 por dentro), por posición."""
    h, t = cab(b), col(b)
    e = (t - h) / np.linalg.norm(t - h)
    ant = np.array([0.0, -1.0, 0.0]) - e * e[1] * -1.0
    ant /= np.linalg.norm(ant)
    lat = np.cross(e, ant)
    if lat[0] * (1 if s == "_I" else -1) < 0:
        lat = -lat
    d = P - h
    return np.degrees(np.arctan2(d @ lat, d @ ant))


ANG_T = angulo_tronco()
delante, detras = np.abs(ANG_T) < 55, np.abs(ANG_T) > 125
fuera = ~delante & ~detras
z_cadera = (cab("rodilla_D")[2] + cab("rodilla_I")[2]) / 2
z_hombro = (cab("codo_D")[2] + cab("codo_I")[2]) / 2
z_cima = float(z.max())
z_cuello = z_cima - 0.25  # barbilla aproximada (cabeza de ~0,22-0,25 m)

tronco = np.isin(hueso, ["raiz", "clavicula_D", "clavicula_I", "delante_D", "delante_I"]) | np.char.startswith(hueso.astype(str), "lama")
cabeza = tronco & (z > z_cuello)
cuello = tronco & (z > z_hombro + 0.03) & ~cabeza
alto = tronco & (z > z_hombro - 0.20) & ~cuello & ~cabeza
medio = tronco & (z > z_cadera + 0.07) & ~alto & ~cuello & ~cabeza
bajo = tronco & ~medio & ~alto & ~cuello & ~cabeza
region[cabeza] = "cabeza"
region[cuello] = "cuello"
region[alto & ~detras] = "pecho"
region[alto & detras] = "espalda_alta"
region[medio & ~detras & ~fuera] = "abdomen"
region[medio & fuera & ~detras] = np.char.add("costado", lado[medio & fuera & ~detras].astype(str))
region[medio & detras] = "espalda_baja"
region[bajo & detras] = np.char.add("gluteo", lado[bajo & detras].astype(str))
region[bajo & ~detras] = np.where(np.abs(P[bajo & ~detras, 0]) < 0.07, "pubis", np.char.add("cadera", lado[bajo & ~detras].astype(str)))
for s in ("_D", "_I"):
    # hombro: piel de las láminas y del arranque del brazo
    m = (hueso == f"codo{s}") | np.isin(hueso, [f"lama0_codo{s}", f"lama1_codo{s}", f"lama2_codo{s}"])
    u, ang = a_lo_largo(f"codo{s}"), angulo_miembro(f"codo{s}", s)
    region[m & (u < 0.25)] = f"hombro{s}"
    region[m & (u >= 0.25) & (np.abs(ang) < 90)] = f"brazo_delante{s}"
    region[m & (u >= 0.25) & (np.abs(ang) >= 90)] = f"brazo_detras{s}"
    m = hueso == f"muneca{s}"
    region[m] = f"antebrazo{s}"
    m = hueso == f"rodilla{s}"
    u, ang = a_lo_largo(f"rodilla{s}"), angulo_miembro(f"rodilla{s}", s)
    delante, detras = np.abs(ang) < 55, np.abs(ang) > 125
    # glúteo bajo: lo que sigue al muslo por detrás y muy arriba sigue siendo nalga
    region[m & detras & (u < 0.18)] = f"gluteo{s}"
    region[m & (u >= 0.85)] = f"rodilla{s}"
    resto = m & (u < 0.85) & ~(detras & (u < 0.18))
    dentro = ang < 0
    region[resto & delante] = f"muslo_delante{s}"
    region[resto & detras] = f"muslo_detras{s}"
    region[resto & dentro & ~delante & ~detras] = f"muslo_dentro{s}"
    region[resto & ~delante & ~detras & ~dentro] = f"muslo_fuera{s}"
    corva_muslo = m & (np.abs(ang) > 80) & (u > 0.7)  # el hueco de detrás de la rodilla: con la rodilla muy doblada se pliega sobre sí mismo, y es normal
    m = hueso == f"tobillo{s}"
    u, ang = a_lo_largo(f"tobillo{s}"), angulo_miembro(f"tobillo{s}", s)
    detras = np.abs(ang) > 110
    region[m & (u < 0.1)] = f"rodilla{s}"
    region[m & (u >= 0.1) & (u < 0.8) & detras] = f"pantorrilla{s}"
    region[m & (u >= 0.1) & (u < 0.8) & ~detras] = f"espinilla{s}"
    region[m & (u >= 0.8)] = f"tobillo{s}"
    region[corva_muslo | (m & (np.abs(ang) > 80) & (u < 0.3))] = f"corva{s}"  # de lado a lado por detrás: solo el centro dejaba fuera la cara interna
    region[np.isin(hueso, [f"bola_pie{s}", f"punta_pie{s}"])] = f"pie{s}"

nombres = sorted(set(region.tolist()))
indice = {r: i for i, r in enumerate(nombres)}
cod = np.array([indice[r] for r in region], dtype=np.int32)
at = piel.data.attributes.get("region") or piel.data.attributes.new("region", "INT", "POINT")
at.data.foreach_set("value", cod)
piel["regiones"] = json.dumps(nombres, ensure_ascii=False)  # la leyenda viaja con la malla: quien lea `region` no necesita el archivo json
piel["regiones_aplicable"] = True
piel.data.calc_loop_triangles()
tri = np.empty(len(piel.data.loop_triangles) * 3, dtype=np.int64)
piel.data.loop_triangles.foreach_get("vertices", tri)
tri = tri.reshape(-1, 3)
q = P[tri]
area = np.zeros(n)
np.add.at(area, tri.ravel(), np.repeat(np.linalg.norm(np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]), axis=1) / 6, 3))
resumen = {r: {"codigo": indice[r], "vertices": int((cod == indice[r]).sum()), "area_cm2": round(float(area[cod == indice[r]].sum()) * 1e4, 1),
               "z_m": [round(float(z[cod == indice[r]].min()), 3), round(float(z[cod == indice[r]].max()), 3)]} for r in nombres}
(CARPETA / "regiones.json").write_text(json.dumps({"malla": piel.name, "aplicable": True, "regiones": resumen}, ensure_ascii=False, indent=1), encoding="utf-8")

# mapa de color: un tono por región (vértices pintados de frente y de espalda)
rng = np.random.default_rng(3)
paleta = rng.uniform(0.15, 0.95, (len(nombres), 3))
ancho, alto_img = 500, 900
img = np.full((alto_img, ancho * 2, 3), 0.15, dtype=np.float32)
x0, x1, z0, z1 = P[:, 0].min(), P[:, 0].max(), z.min(), z.max()
esc = min((ancho - 10) / (x1 - x0), (alto_img - 10) / (z1 - z0))
for k, sgn in enumerate((-1.0, 1.0)):  # frente (cámara en −y) y espalda (+y)
    orden = np.argsort(P[:, 1] * sgn)
    u = (5 + ((P[orden, 0] - x0) if sgn < 0 else (x1 - P[orden, 0])) * esc).astype(int)
    v = (5 + (z[orden] - z0) * esc).astype(int)
    # una sola pasada ordenada de lejos a cerca con las 9 posiciones de cada punto: pintando una pasada por posición, una pasada posterior pintaba la piel de
    # detrás sobre la de delante y el mapa salía salpicado
    off = np.array([(du, dv) for du in (-1, 0, 1) for dv in (-1, 0, 1)])
    uu = (u[:, None] + off[:, 0]).ravel()
    vv = (v[:, None] + off[:, 1]).ravel()
    cc = np.repeat(cod[orden], len(off))
    img[np.clip(alto_img - 1 - vv, 0, alto_img - 1), np.clip(uu, 0, ancho - 1) + k * ancho] = paleta[cc]
im = bpy.data.images.new("regiones", ancho * 2, alto_img, alpha=False)
plano = np.ones((alto_img, ancho * 2, 4), dtype=np.float32)
plano[..., :3] = img
im.pixels = plano[::-1].ravel()
im.filepath_raw, im.file_format = str(CARPETA / "mapa_regiones.png"), "PNG"
im.save()
bpy.ops.wm.save_as_mainfile(filepath=SALIDA)
print("REGIONES OK", len(nombres), "regiones; sin región:", resumen.get("otra", {}).get("vertices", 0), "vértices")
