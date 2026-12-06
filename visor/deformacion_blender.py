"""Mide cómo se deforma un modelo con esqueleto al moverlo (el visor lo lanza; el veredicto lo da visor.py).
blender -b MODELO.blend --python deformacion_blender.py -- SALIDA_CARPETA [--malla NOMBRE] [--poses poses.json | --ejercicios biblioteca.json | --animacion [--paso N]]
                                                              [--angulo 45] [--maximo 48]
                                                              [--guardar ref.npz] [--contra ref.npz]

Compara cada pose con el reposo (todos los huesos a cero) en lo que un modelo quieto no enseña:
- estiramiento de aristas: piel rasgada al posar;
- cambio de relieve (hoyos y bultos que salen solo al mover; el hueco delante del hombro, la membrana de la axila) a dos escalas: fina
  (~3 cm, ondas y arrugas) y ancha (~6 cm, hundimientos);
- muescas del contorno en reposo (alturas donde el ancho baja y vuelve a subir).
Sin --poses ni --ejercicios barre cada hueso deformante en sus tres ejes, ±ángulo; los límites de giro del esqueleto recortan lo imposible.
poses.json: {"poses": [{"nombre": "brazo_arriba", "giros": {"codo_D": [0, 0, -40]}}]} en grados.

Un hoyo o un bulto aislado no basta para decir que algo está mal (un codo doblado tiene su pliegue). Por eso, además del mapa de calor, se puede
comparar con otra versión: --guardar deja el relieve por vértice y --contra lo compara con el de la versión anterior. Si la anterior tiene otra
densidad o topología (y se guardó con esta versión, que deja sus triángulos), los defectos se reconocen por solape en área sobre la superficie.
Cada defecto lleva su profundidad de penetración y su naturaleza (roce, pliegue o atravesado), informativa (contrato interno de la fase 2 §5)."""
import json
import math
import os
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import defectos  # noqa: E402  (identidad de los defectos: nuevo, persistente, agravado, eliminado)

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
# con el vientre, los brazos con el tronco, los muslos entre sí). Sin el mapa anatómico se contaban como piel plegada y bloqueaban entregas buenas (la 300).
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
regiones_json_path = SALIDA / "regiones.json"
regiones_aplicable_json = True
if regiones_json_path.is_file():
    try:
        regiones_aplicable_json = bool(json.loads(regiones_json_path.read_text(encoding="utf-8")).get("aplicable", True))
    except Exception:
        regiones_aplicable_json = True
regiones_aplicable_obj = bool(obj.get("regiones_aplicable", True))
if regiones_aplicable_json and regiones_aplicable_obj and obj.data.attributes.get("region") is not None and "regiones" in obj.keys():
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
    if len(P) == 0:
        return []
    z0 = float(P[:, 2].min())
    cubos = np.floor((P[:, 2] - z0) / paso).astype(int)
    w = np.zeros(int(cubos.max()) + 1)
    np.maximum.at(w, cubos, np.abs(P[:, 0]) * (np.sign(P[:, 0]) == lado))
    k = int(ventana / paso)
    if len(w) <= 2 * k + 1:
        return []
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
    esc = min((ancho - 8) / max(x1 - x0, 1e-4), (alto - 8) / max(z1 - z0, 1e-4))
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
        if not ANIMACION:  # con --animacion se respeta el modo de giro de la acción (si anima cuaterniones, pasar a XYZ los ignoraría)
            pb.rotation_mode = "XYZ"
        pb.rotation_quaternion, pb.rotation_axis_angle = (1, 0, 0, 0), (0, 0, 1, 0)
        pb.rotation_euler, pb.location, pb.scale = (0, 0, 0), (0, 0, 0), (1, 1, 1)


ejercicios = opcion("--ejercicios")
if ejercicios and opcion("--poses"):
    raise ValueError("--ejercicios y --poses son alternativas.")
if ejercicios:
    carpeta = Path(__file__).resolve().parent
    sys.path.insert(0, str(carpeta))
    if os.environ.get("VISOR_PAQUETES"):  # Pillow para las láminas, si el Python de Blender no lo trae
        sys.path.append(os.environ["VISOR_PAQUETES"])
    from laminas import lamina_ejercicios, vistas_ejercicio
    from poses_ejercicio import (
        TOLERANCIA_APOYO_M, alturas_de_apoyo, asentar, cargar_biblioteca, posar, validar_armadura, zonas_de_apoyo,
    )

    poses, pendientes = cargar_biblioteca(ejercicios)
    validar_armadura(arm)
    piezas = [o for o in candidatas if o != obj and not o.hide_render and o.visible_get()
              and any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]

# --animacion: mide los cuadros de la acción de la armadura (cada --paso) y sigue cada defecto de un cuadro al siguiente
ANIMACION = "--animacion" in OPC
if ANIMACION and (ejercicios or opcion("--poses")):
    raise ValueError("--animacion, --ejercicios y --poses son alternativas.")
ACCION = arm.animation_data.action if (ANIMACION and arm.animation_data) else None
if ANIMACION:
    if ACCION is None:
        raise SystemExit("--animacion: la armadura no tiene acción.")
    arm.animation_data.action = None  # el reposo se mide sin la acción, que si no vuelve a poner la pose del cuadro actual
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

hallazgos_def = []
if REGION is None:
    hallazgos_def.append({
        "id": "deformacion:sin_mapa_anatomico",
        "obligatorio": False,
        "estado": "PASS",
        "severidad": "INFO",
        "categoria": "cobertura_rig",
        "medida": None,
        "unidad": None,
        "limite": None,
        "fuente": "deformacion_blender",
        "cobertura": "sin_mapa_anatomico",
        "evidencia": "Rig sin mapa anatomico Ariadna: todas las autointersecciones nuevas se reportan sin filtro de contacto natural.",
    })

if ejercicios:
    zonas = zonas_de_apoyo(arm, P0)
    centro_xy = (arm.matrix_world @ arm.pose.bones["raiz"].bone.head_local).xy
elif opcion("--poses"):
    spec_poses = json.load(open(opcion("--poses"), encoding="utf-8"))
    lista_poses = spec_poses if isinstance(spec_poses, list) else spec_poses.get("poses", [])
    poses = [{"nombre": p["nombre"], "giros": p.get("giros") or p.get("rotaciones_deg") or {}} for p in lista_poses]
elif ANIMACION:
    F0, F1 = (int(round(x)) for x in ACCION.frame_range)
    PASO = max(1, int(opcion("--paso", 1)))
    CUADROS = list(range(F0, F1 + 1, PASO))
    if CUADROS[-1] != F1:
        CUADROS.append(F1)
    poses = [{"nombre": f"cuadro {c}", "cuadro": c} for c in CUADROS]
else:
    pesos = {g.index: g.name for g in obj.vertex_groups}
    cuenta = {}
    for v in obj.data.vertices:
        for g in v.groups:
            if g.weight > 0.3:
                cuenta[pesos[g.group]] = cuenta.get(pesos[g.group], 0) + 1
    min_verts = min(50, max(5, N // 40))
    huesos = [pb.name for pb in arm.pose.bones if pb.parent and pb.bone.use_deform
              and not any(c.type in RESTRICCIONES_AUXILIARES for c in pb.constraints) and cuenta.get(pb.name, 0) > min_verts]
    huesos.sort(key=lambda n: -cuenta[n])
    poses = []
    for eje, nombre_eje in enumerate("XYZ"):  # un hueso tras otro dentro de cada giro: con un tope de poses se cubren todos los huesos
        for signo in (1, -1):
            for n in huesos:
                g = [0.0, 0.0, 0.0]
                g[eje] = signo * ANGULO
                poses.append({"nombre": f"{n} {nombre_eje}{'+' if signo > 0 else '-'}{ANGULO:g}", "giros": {n: g}})

previo, EMPAREJA, AREA_CONTRA = (np.load(opcion("--contra"), allow_pickle=False) if opcion("--contra") else None), None, False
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
    # Otra densidad o topología (otro número de vértices o de triángulos): se compara contra la superficie anterior, no contra sus vértices (un
    # vértice nuevo a media arista está a ~2,5 mm del viejo más cercano, pero sobre la misma superficie). Con los mismos números se sigue por
    # vértices: la superficie no ve un deslizamiento a lo largo de ella (la malla entera movida 5 mm en su plano), los vértices sí.
    if "T0" in previo:
        T0_ANT = previo["T0"].astype(np.int64)
        AREA_CONTRA = len(T0_ANT) != len(TRIS) or len(previo["P0"]) != N
    if AREA_CONTRA:
        from mathutils.bvhtree import BVHTree
        P0_ANT = previo["P0"].astype(np.float64)
        ARBOL_ANT = BVHTree.FromPolygons(P0_ANT.tolist(), T0_ANT.tolist(), all_triangles=True)
        ARBOL_ACT = BVHTree.FromPolygons(P0.tolist(), TRIS.tolist(), all_triangles=True)
        AREA_TRI_ANT = 0.5 * np.linalg.norm(np.cross(P0_ANT[T0_ANT[:, 1]] - P0_ANT[T0_ANT[:, 0]], P0_ANT[T0_ANT[:, 2]] - P0_ANT[T0_ANT[:, 0]]), axis=1)
        DISTANCIA_EMPAREJADO = np.array([r[3] if r[0] is not None else 0.01 for r in (ARBOL_ANT.find_nearest(q, 0.01) for q in P0.tolist())])
    # Donde la forma en reposo cambió (una zona retocada), el vértice más cercano puede ser de otra superficie (la otra nalga, al otro lado de la
    # hendidura) y la comparación da falsas alarmas de más de 10 cm: esos vértices no se comparan y se dice cuántos son.
    COMPARABLE = DISTANCIA_EMPAREJADO < 0.002
    COBERTURA_CONTRA = {"vertices_comparables_pct": round(float(COMPARABLE.mean()) * 100, 1),
                        "p95_distancia_reposo_mm": round(float(np.percentile(DISTANCIA_EMPAREJADO, 95)) * 1000, 2),
                        "metodo": "area_sobre_superficie" if AREA_CONTRA else "vertices"}
    # Antes se abortaba todo si el p95 pasaba de 3 mm; ahora lo que no se puede comparar es UNKNOWN (propuesta 5 de Cursor), no un corte ni un PASS
    if COMPARABLE.mean() < defectos.COMPARABLE_MIN:
        hallazgos_def.append({
            "id": "deformacion:contra_no_comparable", "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
            "categoria": "cobertura_contra", "medida": None, "unidad": None, "limite": None, "fuente": "deformacion_blender",
            "cobertura": "parcial",
            "evidencia": f"Solo el {COBERTURA_CONTRA['vertices_comparables_pct']} % de la malla coincide en reposo (< 2 mm) con la versión anterior: "
                         "la comparación pedida con --contra no se puede hacer."})
    EMPAREJA_L, COMPARABLE_L = EMPAREJA.tolist(), COMPARABLE.tolist()
TRIS_L, P0_L, AREA_L = TRIS.tolist(), P0.tolist(), AREA.tolist()
REGION_DE = (lambda v: NOMBRES_REGION[REGION[v]]) if REGION is not None else None
VECINOS = [[] for _ in range(N)]  # vértice -> [(vecino, largo de la arista en reposo)]
for _a, _b, _l in zip(A0.tolist(), A1.tolist(), L0.tolist()):
    VECINOS[_a].append((_b, _l))
    VECINOS[_b].append((_a, _l))
CARAS_DE = [[] for _ in range(N)]
for _t, _tri in enumerate(TRIS_L):
    for _v in _tri:
        CARAS_DE[_v].append(_t)
VECINAS = None
if REGION is not None:  # regiones que se tocan por una arista: un cruce entre dos que no se tocan es piel atravesada, no un pliegue
    VECINAS = {frozenset((NOMBRES_REGION[x], NOMBRES_REGION[y])) for x, y in set(zip(REGION[A0].tolist(), REGION[A1].tolist()))}
AREA_TRI = 0.5 * np.linalg.norm(np.cross(P0[TRIS[:, 1]] - P0[TRIS[:, 0]], P0[TRIS[:, 2]] - P0[TRIS[:, 0]]), axis=1)
BARI = ((1 / 3, 1 / 3, 1 / 3), (0.6, 0.2, 0.2), (0.2, 0.6, 0.2), (0.2, 0.2, 0.6))  # muestras fijas por triángulo, del mismo peso


def cercano_en(P):
    """Para defectos.profundidad: el punto más cercano de un trozo de piel en la pose y su triángulo."""
    from mathutils.bvhtree import BVHTree

    def cercano_de(cara):
        usados = sorted({v for t in cara for v in TRIS_L[t]})
        local = {v: i for i, v in enumerate(usados)}
        arbol = BVHTree.FromPolygons([P[v] for v in usados], [[local[v] for v in TRIS_L[t]] for t in cara], all_triangles=True)

        def cercano(co):
            r = arbol.find_nearest(co)
            return None if r[0] is None else (r[0], cara[r[2]])
        return cercano
    return cercano_de


def defectos_de(pares, P=None, NOR=None):
    """Grupos conexos de pares de triángulos que se cruzan, con su huella en reposo y, con la pose (P y sus normales NOR), su profundidad y naturaleza."""
    lista = pares.tolist()
    grupos = defectos.huellas(defectos.agrupar(lista, TRIS_L), P0_L, AREA_L, REGION_DE)
    if P is not None and grupos:
        Pl, NORl = P.tolist(), NOR.tolist()
        cercano_de = cercano_en(Pl)
        for g in grupos:
            g["profundidad"] = defectos.profundidad([lista[i] for i in g["pares"]], TRIS_L, Pl, NORl, VECINOS, CARAS_DE, cercano_de)
            g["naturaleza"] = defectos.naturaleza(g["profundidad"], g.get("regiones"), VECINAS)
    return grupos


def huella_tris(verts, tris_de, tris):
    return sorted({t for v in verts for t in tris_de[v] if all(u in verts for u in tris[t])})


def area_contra(grupos, anteriores):
    """Solape en área con la versión anterior (otra topología): las muestras de cada huella actual, proyectadas sobre la superficie anterior en
    reposo (a menos de 2 mm), y cada huella anterior en triángulos, con qué parte de ella cae sobre la superficie actual."""
    a = []
    for g in grupos:
        muestras, total, buena = {}, 0.0, 0.0
        for t in huella_tris(g["verts"], CARAS_DE, TRIS_L):
            w = float(AREA_TRI[t]) / len(BARI)
            for b in BARI:
                q = [sum(b[j] * P0_L[TRIS_L[t][j]][i] for j in range(3)) for i in range(3)]
                r = ARBOL_ANT.find_nearest(q, 0.002)
                total += w
                if r[0] is not None:
                    buena += w
                    muestras[r[2]] = muestras.get(r[2], 0.0) + w
        a.append({"muestras": muestras, "area": total, "comparable": buena / total if total else 0.0})
    b = []
    for g in anteriores:
        ts = np.flatnonzero(np.isin(T0_ANT, list(g["verts"])).all(axis=1))
        area_b = float(AREA_TRI_ANT[ts].sum())
        alcanzada = sum(float(AREA_TRI_ANT[t]) for t in ts.tolist() if ARBOL_ACT.find_nearest(P0_ANT[T0_ANT[t]].mean(axis=0).tolist(), 0.002)[0] is not None)
        b.append({"tris": {t: float(AREA_TRI_ANT[t]) for t in ts.tolist()}, "area": area_b, "alcanzado": alcanzada / area_b if area_b else 0.0})
    return {"a": a, "b": b}


def guardar_defectos(guardar, nombre, grupos):
    for k, v in defectos.para_guardar(grupos).items():
        guardar[f"def_{k} {nombre}"] = np.array(v, dtype=np.int64 if k in ("verts", "inicios", "npares") else np.float64)


def defectos_guardados(previo, nombre):
    claves = [f"def_{k} {nombre}" for k in ("verts", "inicios", "centros", "areas", "npares")]
    return defectos.desde_guardado(*[previo[c].tolist() for c in claves]) if all(c in previo for c in claves) else None


CRUCES0 = cruces(P0)
DEF0 = defectos_de(CRUCES0[~es_contacto(CRUCES0)])  # en reposo los muslos ya se tocan: eso no es nuevo al posar
informe = {"malla": obj.name, "vertices": N, "altura_m": round(ALTURA, 3), "aristas": len(A0),
           "con_mapa_anatomico": REGION is not None, "rig_compatible_regiones": REGION is not None,
           "hallazgos": hallazgos_def,
           "reposo": {"muescas_I": valles_contorno(P0, -1), "muescas_D": valles_contorno(P0, 1), "cruces": len(CRUCES0), "defectos": len(DEF0)},
           "poses": []}
mapas, celdas, guardar = [], [], {"P0": P0.astype(np.float32), "T0": TRIS.astype(np.int32)}  # T0: para comparar con otra topología
guardar_defectos(guardar, "reposo", DEF0)
poses_descartadas_sin_mov = 0
poses_truncadas = 0
serie = []  # --animacion: (cuadro, defectos, clases) de cada cuadro medido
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
    elif ANIMACION:  # todos los cuadros cuentan (uno quieto también es una medida) y no hay tope: el tope dejaría cuadros sin medir
        arm.animation_data.action = ACCION
        bpy.context.scene.frame_set(p["cuadro"])
        P1, N1 = evaluar()
    else:
        for n, g in p["giros"].items():
            if n not in arm.pose.bones:
                hallazgos_def.append({
                    "id": f"deformacion:hueso_inexistente:{p['nombre']}:{n}",
                    "obligatorio": False,
                    "estado": "WARNING",
                    "severidad": "WARNING",
                    "categoria": "pose_incompleta",
                    "medida": None,
                    "unidad": None,
                    "limite": None,
                    "fuente": "deformacion_blender",
                    "cobertura": "parcial",
                    "evidencia": f"Pose {p['nombre']}: hueso '{n}' no existe en la armadura.",
                })
                continue
            arm.pose.bones[n].rotation_euler = tuple(math.radians(x) for x in g)
        P1, N1 = evaluar()
        if (np.linalg.norm(P1 - P0, axis=1) > 0.01).sum() < 20:  # un límite de giro lo dejó quieto: no hay nada que medir ni gasta el tope
            poses_descartadas_sin_mov += 1
            continue
        if len(informe["poses"]) >= MAXIMO:
            poses_truncadas = len(poses) - len(informe["poses"]) - poses_descartadas_sin_mov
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
    grupos = defectos_de(solapa, P1, N1)
    clases, eliminados, sin_decidir = defectos.clasificar(grupos, DEF0)
    malos = [g for g, c in zip(grupos, clases) if c in ("nuevo", "agravado")]
    # «nuevos» son los pares de los defectos nuevos o agravados; antes era una resta de totales, que daba 0 si un pliegue desaparecía y otro salía en otro sitio
    r["cruces"] = {"pares": len(cr), "contacto_natural": int(contacto.sum()), "nuevos": sum(len(g["pares"]) for g in malos),
                   "area_cm2": round(sum(g["area_cm2"] for g in malos), 1),
                   "area_total_cm2": round(float(AREA[np.unique(TRIS[solapa.ravel()])].sum()) * 1e4, 1) if len(solapa) else 0.0,
                   "con_mapa_anatomico": REGION is not None,
                   "defectos": defectos.resumen(grupos, clases, DEF0, eliminados, sin_decidir)}
    guardar_defectos(guardar, p["nombre"], grupos)
    if ANIMACION:
        serie.append((p["cuadro"], grupos, clases))
    profundas = [g["profundidad"]["profundidad_mm"] for g in malos if g["profundidad"]["profundidad_mm"] is not None]
    r["cruces"]["profundidad_max_mm"] = max(profundas) if profundas else None  # de los nuevos y agravados
    if malos:
        peor_grupo = max(malos, key=lambda g: g["area_cm2"])
        r["cruces"]["donde_en_reposo_m"] = [round(x, 3) for x in peor_grupo["centro_m"]]
        if REGION is not None:
            r["cruces"]["regiones_del_primero"] = peor_grupo["regiones"]
    anteriores = defectos_guardados(previo, p["nombre"]) if previo is not None else None
    if anteriores is not None:
        c2, e2, s2 = defectos.clasificar(grupos, anteriores, EMPAREJA_L, COMPARABLE_L, area_contra(grupos, anteriores) if AREA_CONTRA else None)
        r["cruces"]["contra_anterior"] = defectos.resumen(grupos, c2, anteriores, e2, s2)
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
    if not ANIMACION:  # una lámina con cientos de cuadros no se lee; la animación se resume en la vida de cada defecto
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
if ANIMACION:
    sin_medir = (F1 - F0 + 1) - len(CUADROS)
    informe["animacion"] = {"accion": ACCION.name, "cuadros": [F0, F1], "paso": PASO, "cuadros_medidos": len(CUADROS), "cuadros_sin_medir": sin_medir,
                            "defectos": defectos.seguir(serie)}
    if sin_medir:  # como en Rígido (A04): un defecto que solo exista entre dos cuadros medidos no se vería; eso no puede pasar por PASS
        hallazgos_def.append({
            "id": "deformacion:animacion_cuadros_sin_medir", "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
            "categoria": "cobertura_animacion", "medida": None, "unidad": None, "limite": None, "fuente": "deformacion_blender",
            "cobertura": "parcial",
            "evidencia": f"Se midieron {len(CUADROS)} de {F1 - F0 + 1} cuadros (--paso {PASO}); para cubrirlos todos, --paso 1."})
if len(informe["poses"]) == 0:
    hallazgos_def.append({
        "id": "deformacion:sin_poses_evaluadas",
        "obligatorio": True,
        "estado": "UNKNOWN",
        "severidad": "WARNING",
        "categoria": "sin_poses_evaluadas",
        "medida": None,  # un UNKNOWN no lleva medida de defecto (contrato interno de la fase 1 §5; auditoría 327)
        "unidad": None,
        "limite": None,
        "fuente": "deformacion_blender",
        "cobertura": "vacia",
        "evidencia": "No se evaluo ninguna pose con deformacion medible; no puede emitir PASS.",
    })
informe["cobertura"] = {
    "poses_solicitadas": len(poses),
    "poses_evaluadas": len(informe["poses"]),
    "poses_descartadas_sin_movimiento": poses_descartadas_sin_mov,
    "poses_truncadas_por_maximo": max(0, poses_truncadas),
    "con_mapa_anatomico": REGION is not None,
}
if previo is not None:
    informe["cobertura"]["contra"] = COBERTURA_CONTRA
try:
    _rj = json.loads(regiones_json_path.read_text(encoding="utf-8")) if regiones_json_path.is_file() else None
except Exception:
    _rj = None
informe["cobertura"]["regiones"] = ({"aplicable": REGION is not None, "motivo": None if REGION is not None else "sin regiones.json legible",
                                     "huesos_faltantes": None, "n_regiones": len(NOMBRES_REGION) if REGION is not None else 0} if _rj is None else
                                    {"aplicable": bool(_rj.get("aplicable", True)) and REGION is not None, "motivo": _rj.get("motivo"),
                                     "huesos_faltantes": _rj.get("huesos_faltantes"), "n_regiones": len(_rj.get("regiones") or {})})
unknowns_ob = [h for h in hallazgos_def if h["estado"] == "UNKNOWN" and h.get("obligatorio", True)]
tiene_warn = any(h["estado"] == "WARNING" for h in hallazgos_def)
informe["estado"] = "UNKNOWN" if unknowns_ob else ("WARNING" if tiene_warn else "PASS")
informe["severidad_max"] = "WARNING" if (unknowns_ob or tiene_warn) else "INFO"
informe["motivo_unknown"] = unknowns_ob[0]["categoria"] if unknowns_ob else None
(SALIDA / "deformacion.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
print("DEFORMACION OK", SALIDA)
