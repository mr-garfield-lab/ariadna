"""Mide cómo se deforma un modelo con esqueleto al moverlo (el visor lo lanza; el veredicto lo da visor.py).
blender -b MODELO.blend --python deformacion_blender.py -- SALIDA_CARPETA [--malla NOMBRE] [--poses poses.json | --ejercicios biblioteca.json] [--angulo 45] [--maximo 48]
                                                              [--guardar ref.npz] [--contra ref.npz]

Compara cada pose con el reposo (todos los huesos a cero) en lo que un modelo quieto no enseña:
- estiramiento de aristas: piel rasgada al posar;
- cambio de relieve (hoyos y bultos que salen solo al mover; el hueco delante del hombro, la membrana de la axila) a dos escalas: fina
  (~3 cm, ondas y arrugas) y ancha (~6 cm, hundimientos);
- muescas del contorno en reposo (alturas donde el ancho baja y vuelve a subir).
Sin --poses ni --ejercicios barre cada hueso deformante en sus tres ejes, ±ángulo; los límites de giro del esqueleto recortan lo imposible.
poses.json: {"poses": [{"nombre": "brazo_arriba", "giros": {"codo_D": [0, 0, -40]}}]} en grados.

Un hoyo o un bulto aislado no basta para decir que algo está mal (un codo doblado tiene su pliegue). Por eso, además del mapa de calor, se puede
comparar con otra versión: --guardar deja el relieve por vértice y --contra lo compara con el de la versión anterior (misma malla)."""
import json
import math
import os
import sys
from pathlib import Path

import bpy
import numpy as np

CORTE = sys.argv.index("--") + 1 if "--" in sys.argv else len(sys.argv)
SALIDA = Path(sys.argv[CORTE]).resolve()
OPC = sys.argv[CORTE + 1:]


def opcion(nombre, defecto=None):
    return OPC[OPC.index(nombre) + 1] if nombre in OPC else defecto


SALIDA.mkdir(parents=True, exist_ok=True)
ANGULO, MAXIMO = float(opcion("--angulo", 45)), int(opcion("--maximo", 48))
FINO, ANCHO = 40, 200  # pasos de suavizado: ~3 cm y ~6 cm en una malla de 5 mm de arista
RESTRICCIONES_AUXILIARES = {"COPY_ROTATION", "TRANSFORM", "COPY_TRANSFORMS", "DAMPED_TRACK", "TRACK_TO", "IK"}

arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
candidatas = [o for o in bpy.data.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)
              and not (o.hide_render and o.hide_viewport)]
obj = bpy.data.objects[opcion("--malla")] if opcion("--malla") else max(candidatas, key=lambda o: len(o.data.vertices))
M = np.array(obj.matrix_world)
N = len(obj.data.vertices)
ARISTAS = np.empty(len(obj.data.edges) * 2, dtype=np.int64)
obj.data.edges.foreach_get("vertices", ARISTAS)
A0, A1 = ARISTAS.reshape(-1, 2).T
GRADO = np.maximum(np.bincount(A0, minlength=N) + np.bincount(A1, minlength=N), 1)
obj.data.calc_loop_triangles()
TRIS = np.empty(len(obj.data.loop_triangles) * 3, dtype=np.int64)
obj.data.loop_triangles.foreach_get("vertices", TRIS)
TRIS = TRIS.reshape(-1, 3)


# Contactos naturales: pares de regiones que se tocan al doblar una articulación (detrás de la rodilla en la sentadilla, el antebrazo con el bíceps, el muslo
# con el vientre, los brazos con el tronco, los muslos entre sí). Sin el mapa anatómico se contaban como piel plegada y bloqueaban entregas buenas.
CONTACTOS = set()
for _s in ("_D", "_I"):
    for _a, _b in (("pantorrilla", "muslo_detras"), ("pantorrilla", "rodilla"), ("muslo_detras", "rodilla"), ("antebrazo", "brazo_delante"),
                   ("antebrazo", "hombro"), ("muslo_delante", "cadera"), ("brazo_detras", "costado"), ("brazo_delante", "costado"),
                   ("antebrazo", "costado"), ("brazo_delante", "pecho"), ("gluteo", "muslo_detras"),
                   ("corva", "corva"), ("corva", "pantorrilla"), ("corva", "muslo_detras"), ("corva", "rodilla")):
        CONTACTOS.add(frozenset((_a + _s, _b + _s)))
    for _otra in ("abdomen", "pubis", "pecho", "espalda_alta"):
        CONTACTOS.add(frozenset(("muslo_delante" + _s, _otra)))
        CONTACTOS.add(frozenset(("brazo_detras" + _s, _otra)))
CONTACTOS |= {frozenset(("muslo_dentro_D", "muslo_dentro_I")), frozenset(("gluteo_D", "gluteo_I"))}
REGION = None
if obj.data.attributes.get("region") is not None and "regiones" in obj.keys():
    REGION = np.empty(N, dtype=np.int32)
    obj.data.attributes["region"].data.foreach_get("value", REGION)
    NOMBRES_REGION = json.loads(obj["regiones"])


def es_contacto(pares):
    """Para cada par de triángulos que se cruzan: ¿son dos regiones que se tocan de forma natural?"""
    if REGION is None or not len(pares):
        return np.zeros(len(pares), bool)
    ra = REGION[TRIS[pares[:, 0], 0]]
    rb = REGION[TRIS[pares[:, 1], 0]]
    return np.array([frozenset((NOMBRES_REGION[x], NOMBRES_REGION[y])) in CONTACTOS for x, y in zip(ra, rb)], bool)


def cruces(P):
    """Pares de triángulos de la piel que se atraviesan sin compartir vértice: la piel que se pliega sobre sí misma (solapas de la entrepierna con la cadera
    doblada) no estira aristas y se escapaba a la revisión. Devuelve el número de pares y dónde está el primero (en reposo)."""
    from mathutils.bvhtree import BVHTree
    arbol = BVHTree.FromPolygons(P.tolist(), TRIS.tolist(), all_triangles=True)
    pares = np.array(arbol.overlap(arbol), dtype=np.int64).reshape(-1, 2)
    pares = pares[pares[:, 0] < pares[:, 1]]
    a, b = TRIS[pares[:, 0]], TRIS[pares[:, 1]]
    separados = ~(a[:, :, None] == b[:, None, :]).any(axis=(1, 2))
    return pares[separados]


def evaluar():
    """Vértices en coordenadas de mundo y normales, ya con esqueleto y modificadores."""
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    if len(me.vertices) != N:
        raise SystemExit("Un modificador cambia el número de vértices: no se puede comparar con el reposo.")
    P, nor = np.empty(N * 3), np.empty(N * 3)
    me.vertices.foreach_get("co", P)
    me.vertex_normals.foreach_get("vector", nor)
    ev.to_mesh_clear()
    return P.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3], nor.reshape(-1, 3) @ M[:3, :3].T


def malla_para_lamina(piel, piezas):
    """Añade manos, ojos y demás piezas visibles de la misma armadura a la lámina."""
    from mathutils.bvhtree import BVHTree

    puntos, caras = [piel], [TRIS]
    total = len(piel)
    deps = bpy.context.evaluated_depsgraph_get()
    for pieza in piezas:
        evaluada = pieza.evaluated_get(deps)
        malla = evaluada.to_mesh()
        try:
            coords = np.empty(len(malla.vertices) * 3)
            malla.vertices.foreach_get("co", coords)
            malla.calc_loop_triangles()
            tris = np.empty(len(malla.loop_triangles) * 3, dtype=np.int64)
            malla.loop_triangles.foreach_get("vertices", tris)
            mundo = np.array(evaluada.matrix_world)
            puntos.append(coords.reshape(-1, 3) @ mundo[:3, :3].T + mundo[:3, 3])
            caras.append(tris.reshape(-1, 3) + total)
            total += len(malla.vertices)
        finally:
            evaluada.to_mesh_clear()
    return BVHTree.FromPolygons(np.concatenate(puntos).tolist(), np.concatenate(caras).tolist(), all_triangles=True)


def promedio_vecinos(P):
    S = np.empty_like(P)
    for c in range(3):
        S[:, c] = (np.bincount(A0, weights=P[A1, c], minlength=N) + np.bincount(A1, weights=P[A0, c], minlength=N)) / GRADO
    return S


def relieves(P, nor):
    """Metros que la superficie se hunde (+) o sobresale (-) respecto a su entorno suavizado, a escala fina y ancha.
    No cambia al mover el cuerpo entero: solo lo que se deforma."""
    S, salida = P, {}
    for paso in range(1, ANCHO + 1):
        S = promedio_vecinos(S)
        if paso in (FINO, ANCHO):
            salida[paso] = np.einsum("ij,ij->i", S - P, nor)
    return salida[FINO], salida[ANCHO]


def valles_contorno(P, lado, paso=0.005, ventana=0.04):
    """Muescas del contorno visto de frente: alturas donde el ancho baja y vuelve a subir. Devuelve (z, profundidad_m)."""
    z0 = float(P[:, 2].min())
    cubos = np.floor((P[:, 2] - z0) / paso).astype(int)
    w = np.zeros(cubos.max() + 1)
    np.maximum.at(w, cubos, np.abs(P[:, 0]) * (np.sign(P[:, 0]) == lado))
    k = int(ventana / paso)
    salida = []
    for i in range(k, len(w) - k):
        if w[i] > 0 and w[i] == w[i - 2:i + 3].min():
            prof = min(w[i - k:i].max() - w[i], w[i + 1:i + 1 + k].max() - w[i])
            if prof > 0.004:
                salida.append((round(z0 + (i + 0.5) * paso, 3), round(float(prof), 4)))
    return salida


def lamina(ruta, celdas, caja, vista, ancho=240, alto=300):
    """Mapa de calor de cada pose visto de frente o de espalda: azul = hoyo nuevo, rojo = bulto nuevo (±20 mm, escala ancha)."""
    columnas = min(8, len(celdas))
    filas = -(-len(celdas) // columnas)
    img = np.full((filas * alto, columnas * ancho, 3), 0.18, dtype=np.float32)
    (x0, x1), (z0, z1) = caja
    esc = min((ancho - 8) / (x1 - x0), (alto - 8) / (z1 - z0))
    sg = -1.0 if vista == "frente" else 1.0  # la cámara mira desde -y (frente) o +y (espalda); se pinta de lo lejano a lo cercano
    for n, (P, nor, dR) in enumerate(celdas):
        fila, col = divmod(n, columnas)
        orden = np.argsort(P[:, 1] * sg)  # de lo lejano a lo cercano (antes al revés: el mapa «frente» enseñaba la espalda)
        t = np.clip(dR[orden] / 0.02, -1, 1)[:, None]
        gris = (0.45 + 0.5 * np.clip(sg * nor[orden, 1], 0, 1))[:, None] * np.ones((1, 3))
        color = gris * (1 - np.abs(t)) + np.abs(t) * np.where(t > 0, np.array([0.1, 0.35, 1.0]), np.array([1.0, 0.2, 0.1]))
        u = (4 + (P[orden, 0] * (-sg) - (x0 if sg < 0 else -x1)) * esc).astype(int)
        v = (4 + (P[orden, 2] - z0) * esc).astype(int)
        # una sola pasada ordenada con las 9 posiciones de cada punto: una pasada por posición pintaba la piel de detrás sobre la de delante
        off = np.array([(du, dv) for du in (-1, 0, 1) for dv in (-1, 0, 1)])
        uu = np.clip((u[:, None] + off[:, 0]).ravel(), 0, ancho - 1)
        vv = np.clip((v[:, None] + off[:, 1]).ravel(), 0, alto - 1)
        img[fila * alto + (alto - 1 - vv), col * ancho + uu] = np.repeat(color, len(off), axis=0)
    im = bpy.data.images.new("lamina", img.shape[1], img.shape[0], alpha=False)
    plano = np.ones((img.shape[0], img.shape[1], 4), dtype=np.float32)
    plano[..., :3] = img
    im.pixels = plano[::-1].ravel()  # Blender pone la primera fila abajo
    im.filepath_raw, im.file_format = str(ruta), "PNG"
    im.save()


def reposo():
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"
        pb.rotation_euler, pb.location, pb.scale = (0, 0, 0), (0, 0, 0), (1, 1, 1)


ejercicios = opcion("--ejercicios")
if ejercicios and opcion("--poses"):
    raise ValueError("--ejercicios y --poses son alternativas.")
if ejercicios:
    carpeta = Path(__file__).resolve().parent
    paquetes = (carpeta.parents[2] / "EquipoIA_V3_1" / "externos" / "comfyui" / "ComfyUI_windows_portable"
                 / "python_embeded" / "Lib" / "site-packages")
    sys.path.insert(0, str(carpeta))
    sys.path.append(os.environ.get("VISOR_PAQUETES", str(paquetes)))
    from laminas import lamina_ejercicios, vistas_ejercicio
    from poses_ejercicio import TOLERANCIA_APOYO_M, alturas_de_apoyo, asentar, cargar_biblioteca, posar, zonas_de_apoyo

    poses, pendientes = cargar_biblioteca(ejercicios)
    piezas = [o for o in candidatas if o != obj and not o.hide_render and o.visible_get()
              and any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]

reposo()
P0, N0 = evaluar()
ALTURA = float(P0[:, 2].max() - P0[:, 2].min())
# área de piel de cada vértice (un tercio de sus triángulos), en reposo: contar vértices sesgaba las medidas (los pies son el 38 % de los vértices)
_t = P0[TRIS]
AREA = np.zeros(N)
np.add.at(AREA, TRIS.ravel(), np.repeat(np.linalg.norm(np.cross(_t[:, 1] - _t[:, 0], _t[:, 2] - _t[:, 0]), axis=1) / 6, 3))
R0f, R0a = relieves(P0, N0)
L0 = np.linalg.norm(P0[A0] - P0[A1], axis=1)
ARISTA_OK = L0 > 1e-5

if ejercicios:
    zonas = zonas_de_apoyo(arm, P0)
    centro_xy = (arm.matrix_world @ arm.pose.bones["raiz"].bone.head_local).xy
elif opcion("--poses"):
    poses = [{"nombre": p["nombre"], "giros": p["giros"]} for p in json.load(open(opcion("--poses"), encoding="utf-8"))["poses"]]
else:
    pesos = {g.index: g.name for g in obj.vertex_groups}
    cuenta = {}
    for v in obj.data.vertices:
        for g in v.groups:
            if g.weight > 0.3:
                cuenta[pesos[g.group]] = cuenta.get(pesos[g.group], 0) + 1
    huesos = [pb.name for pb in arm.pose.bones if pb.parent and pb.bone.use_deform
              and not any(c.type in RESTRICCIONES_AUXILIARES for c in pb.constraints) and cuenta.get(pb.name, 0) > 50]
    huesos.sort(key=lambda n: -cuenta[n])
    poses = []
    for eje, nombre_eje in enumerate("XYZ"):  # un hueso tras otro dentro de cada giro: con un tope de poses se cubren todos los huesos
        for signo in (1, -1):
            for n in huesos:
                g = [0.0, 0.0, 0.0]
                g[eje] = signo * ANGULO
                poses.append({"nombre": f"{n} {nombre_eje}{'+' if signo > 0 else '-'}{ANGULO:g}", "giros": {n: g}})

previo, EMPAREJA = (np.load(opcion("--contra"), allow_pickle=False) if opcion("--contra") else None), None
if previo is not None:
    # El orden de los vértices cambia de una reconstrucción a otra: cada vértice se empareja con el más cercano de la versión anterior en reposo.
    from mathutils.kdtree import KDTree
    kd = KDTree(len(previo["P0"]))
    for i, q in enumerate(previo["P0"]):
        kd.insert(q, i)
    kd.balance()
    encontrados = [kd.find(q) for q in P0]
    EMPAREJA = np.array([e[1] for e in encontrados])
    DISTANCIA_EMPAREJADO = np.array([e[2] for e in encontrados])
    if np.percentile(DISTANCIA_EMPAREJADO, 95) > 0.003:
        raise SystemExit("--contra: el reposo de las dos versiones difiere más de 3 mm (p95); no se pueden comparar vértice a vértice.")
    # Donde la forma en reposo cambió (una zona retocada), el vértice más cercano puede ser de otra superficie (la otra nalga, al otro lado de la
    # hendidura) y la comparación da falsas alarmas de más de 10 cm: esos vértices no se comparan y se dice cuántos son.
    COMPARABLE = DISTANCIA_EMPAREJADO < 0.002
CRUCES0 = cruces(P0)
SOLAPAS0 = int((~es_contacto(CRUCES0)).sum())  # en reposo los muslos ya se tocan: eso no es nuevo al posar
informe = {"malla": obj.name, "vertices": N, "altura_m": round(ALTURA, 3), "aristas": len(A0),
           "reposo": {"muescas_I": valles_contorno(P0, -1), "muescas_D": valles_contorno(P0, 1), "cruces": len(CRUCES0)}, "poses": []}
mapas, celdas, guardar = [], [], {"P0": P0.astype(np.float32)}
for p in poses:
    reposo()
    if ejercicios:
        bpy.context.view_layer.update()
        anatomia = posar(arm, p)
        P1, N1 = evaluar()
        apoyos = alturas_de_apoyo(p, P1, zonas)
        dz = asentar(arm, apoyos)
        if dz:
            P1, N1 = evaluar()
            apoyos = alturas_de_apoyo(p, P1, zonas)
        anatomia.update(desplazamiento_raiz_z_m=round(dz, 5), apoyos_z_m={n: round(z, 5) for n, z in apoyos.items()},
                        penetracion_m=round(max(0.0, -float(P1[:, 2].min())), 5) if apoyos else None)
        celdas.append((p, vistas_ejercicio(malla_para_lamina(P1, piezas), ALTURA, centro_xy)))
    else:
        for n, g in p["giros"].items():
            arm.pose.bones[n].rotation_euler = tuple(math.radians(x) for x in g)
        P1, N1 = evaluar()
        if (np.linalg.norm(P1 - P0, axis=1) > 0.01).sum() < 20:  # un límite de giro lo dejó quieto: no hay nada que medir ni gasta el tope
            continue
        if len(informe["poses"]) >= MAXIMO:
            break
    L1 = np.linalg.norm(P1[A0] - P1[A1], axis=1)
    k = np.where(ARISTA_OK, L1 / np.where(ARISTA_OK, L0, 1), 1.0)
    dL = L1 - L0
    peor = int(np.argmax(np.where(ARISTA_OK, dL, 0)))
    rasgadas = ARISTA_OK & (k > 3) & (dL > 0.03)  # una arista minúscula del pliegue de la ingle puede triplicarse sin que nada se rompa
    r = {"nombre": p["nombre"], "estiramiento": {
        "max_x": round(float(k.max()), 2), "max_alargamiento_mm": round(float(dL[peor]) * 1000, 1),
        "aristas_rasgadas": int(rasgadas.sum()), "peor_en_reposo_m": [round(float(x), 3) for x in (P0[A0[peor]] + P0[A1[peor]]) / 2]}}
    if ejercicios:
        r["anatomia"] = {"ejercicio": p["ejercicio"], "fase": p["fase"], "movimientos": p["movimientos"], **anatomia}
    cr = cruces(P1)
    contacto = es_contacto(cr)
    solapa = cr[~contacto]
    r["cruces"] = {"pares": len(cr), "contacto_natural": int(contacto.sum()), "nuevos": max(0, len(solapa) - SOLAPAS0),
                   "area_cm2": round(float(AREA[np.unique(TRIS[solapa.ravel()])].sum()) * 1e4, 1) if len(solapa) else 0.0,
                   "con_mapa_anatomico": REGION is not None}
    if len(solapa):
        r["cruces"]["donde_en_reposo_m"] = [round(float(x), 3) for x in P0[TRIS[solapa[:, 0]]].mean(axis=(0, 1))]
        if REGION is not None:
            par = solapa[0]
            r["cruces"]["regiones_del_primero"] = [NOMBRES_REGION[REGION[TRIS[par[0], 0]]], NOMBRES_REGION[REGION[TRIS[par[1], 0]]]]
    Rf, Ra = relieves(P1, N1)
    df, da = Rf - R0f, Ra - R0a
    r["relieve"] = {}
    for escala, d in (("fino", df), ("ancho", da)):
        h, b = int(np.argmax(d)), int(np.argmin(d))
        r["relieve"][escala] = {"hoyo_mm": round(float(d[h]) * 1000, 1), "hoyo_en_reposo_m": [round(float(x), 3) for x in P0[h]],
                                "bulto_mm": round(float(-d[b]) * 1000, 1), "bulto_en_reposo_m": [round(float(x), 3) for x in P0[b]]}
    guardar[f"da {p['nombre']}"] = da.astype(np.float32)
    if previo is not None and f"da {p['nombre']}" in previo:
        peor_dif = np.where(COMPARABLE, da - previo[f"da {p['nombre']}"][EMPAREJA], 0.0)  # >0: esta versión tiene más hoyo (o menos bulto)
        h, b = int(np.argmax(peor_dif)), int(np.argmin(peor_dif))
        r["contra_anterior"] = {"hoyo_nuevo_mm": round(float(peor_dif[h]) * 1000, 1), "hoyo_nuevo_en_reposo_m": [round(float(x), 3) for x in P0[h]],
                                "vertices_peores_5mm": int((peor_dif > 0.005).sum()), "area_peor_5mm_cm2": round(float(AREA[peor_dif > 0.005].sum()) * 1e4, 1), "sin_comparar_por_cambio_en_reposo": int((~COMPARABLE).sum()),
                                "bulto_nuevo_mm": round(float(-peor_dif[b]) * 1000, 1), "bulto_nuevo_en_reposo_m": [round(float(x), 3) for x in P0[b]]}
    mapas.append((P1, N1, da))
    informe["poses"].append(r)
    print(f"{p['nombre']}: {r['cruces']['pares']} cruces; alarga {r['estiramiento']['max_alargamiento_mm']} mm ({r['estiramiento']['aristas_rasgadas']} rasgadas), "
          f"hoyo ancho {r['relieve']['ancho']['hoyo_mm']} mm, bulto {r['relieve']['ancho']['bulto_mm']} mm"
          + (f", contra anterior {r['contra_anterior']['hoyo_nuevo_mm']} mm" if "contra_anterior" in r else ""), flush=True)

if mapas:
    z0, z1 = P0[:, 2].min(), P0[:, 2].max() + 0.02
    if ejercicios:
        z0 = min(z0, min(m[0][:, 2].min() for m in mapas))
        z1 = max(z1, max(m[0][:, 2].max() for m in mapas) + 0.02)
    caja = ((min(m[0][:, 0].min() for m in mapas), max(m[0][:, 0].max() for m in mapas)), (z0, z1))
    for vista in ("frente", "espalda"):
        lamina(SALIDA / f"mapa_{vista}.png", mapas, caja, vista)
    informe["laminas"] = {"orden": [r["nombre"] for r in informe["poses"]], "archivos": ["mapa_frente.png", "mapa_espalda.png"],
                          "leyenda": "azul = hoyo que sale al mover, rojo = bulto, saturado a 20 mm (escala ancha); 8 poses por fila"}
if ejercicios:
    lamina_ejercicios(celdas, SALIDA / "lamina_ejercicios.png")
    informe["ejercicios"] = {"biblioteca": ejercicios, "pendientes_de_columna": pendientes, "lamina": "lamina_ejercicios.png",
                             "tolerancia_apoyo_m": TOLERANCIA_APOYO_M}
if opcion("--guardar"):
    np.savez_compressed(opcion("--guardar"), **guardar)
(SALIDA / "deformacion.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
print("DEFORMACION OK", SALIDA)
