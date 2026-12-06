"""Contacto personaje–objeto (contrato interno de la fase 3 §3).

La profundidad del par es una medida de este módulo: vértices del cuerpo en
coordenadas de mundo, y cuánto entran en el objeto. En un obstáculo convexo
el máximo está en un vértice; si los planos y el rayo no coinciden, la clase
queda en UNKNOWN. No clasifica cruces de una misma piel ni hereda los cortes
de las piezas rígidas.

Papeles de la escena: agarre, apoyo, equipo.
Clases: agarre, apoyo, contacto_funcional, penetracion.
Sin decisión: UNKNOWN, con motivo, y la profundidad se publica igual.

Blender, sin ventana y sin render:
  blender -b ESCENA.blend --python contacto_blender.py -- SALIDA.json [--topes TOPES.json]
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

TOLERANCIA_RAYO_M = 1e-4
PASO_RAYO_M = 1e-5
LADO = 0.1
MARGEN = 0.05
PAPELES = ("agarre", "apoyo", "equipo")
NOTA = (
    "Revisión parcial: cumplir reglas geométricas o biomecánicas "
    "no certifica la naturalidad."
)
ZONAS_APOYO = ("espalda_alta", "espalda_baja")
PREFIJOS_APOYO = ("gluteo_", "muslo_delante_", "muslo_detras_", "muslo_dentro_", "muslo_fuera_")
QUADS = (
    (0, 3, 2, 1),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (1, 2, 6, 5),
    (2, 3, 7, 6),
    (3, 0, 4, 7),
)
EJES_RAYO = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def sha256_archivo(ruta) -> str:
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()


def puerta_conjuntos(ids_calibracion, ids_control) -> dict:
    """Si una pose está en los dos conjuntos, no hay calibración."""
    comunes = sorted(set(ids_calibracion) & set(ids_control))
    if comunes:
        return {"calibrar": False, "motivo": "pose_en_ambos_conjuntos", "comunes": comunes}
    return {"calibrar": True, "comunes": []}


def puntuar(filas: list[dict]) -> dict:
    """Tasa de aciertos y de falsas alarmas. Se publica también cuando sale mal.

    Una falsa alarma es una penetración anunciada cuando la clase esperada no lo era.
    """
    n = len(filas)
    aciertos = sum(1 for f in filas if f["esperada"] == f["obtenida"])
    negativos = [f for f in filas if f["esperada"] != "penetracion"]
    falsas = sum(1 for f in negativos if f["obtenida"] == "penetracion")
    return {
        "n": n,
        "aciertos": aciertos,
        "falsas_alarmas": falsas,
        "negativos": len(negativos),
        "tasa_aciertos": (aciertos / n) if n else None,
        "tasa_falsas_alarmas": (falsas / len(negativos)) if negativos else None,
    }


def es_zona_apoyo(zona) -> bool:
    if not zona:
        return False
    if zona in ZONAS_APOYO:
        return True
    return zona.startswith(PREFIJOS_APOYO) and zona.endswith(("_D", "_I"))


def cadena_mano_ausente(zonas_declaradas, cadenas: dict) -> bool:
    if zonas_declaradas:
        lados = [z for z in zonas_declaradas if str(z).startswith("mano_")]
    else:
        lados = ["mano_D", "mano_I"]
    if not lados:
        return True
    return all(not cadenas.get(lado) for lado in lados)


def admite(papel, zona, zonas_declaradas) -> bool:
    if papel == "agarre":
        if not zona or not str(zona).startswith("mano_"):
            return False
        if zonas_declaradas is None:
            return True
        return zona in zonas_declaradas
    if papel == "apoyo":
        return es_zona_apoyo(zona)
    if papel == "equipo":
        return bool(zonas_declaradas) and zona in zonas_declaradas
    return False


def lado_del_tope(profundidad_m, incertidumbre_m, tope_m, tope_incertidumbre_m) -> str:
    """'sobre' si la cota inferior ya pasa el tope; 'dentro' si la cota superior cabe; si no, 'cruza'."""
    if profundidad_m > tope_m + tope_incertidumbre_m:
        return "sobre"
    if profundidad_m + incertidumbre_m <= tope_m:
        return "dentro"
    return "cruza"


def _mm(metros) -> float | None:
    if metros is None:
        return None
    return round(float(metros) * 1000.0, 6)


def clasificar(entrada: dict, topes: dict | None, cadenas: dict | None, conjunto_sha256: str | None) -> dict:
    """Clase de un par ya medido. `topes` se indexa por 'zona|papel'."""
    topes = topes or {}
    cadenas = cadenas or {}
    papel = entrada.get("papel")
    zona = entrada.get("zona")
    zonas_decl = entrada.get("zonas_declaradas")
    prof = float(entrada.get("profundidad_m") or 0.0)
    incert = float(entrada.get("incertidumbre_m") if entrada.get("incertidumbre_m") is not None else TOLERANCIA_RAYO_M)
    muestras = int(entrada.get("muestras") or 0)
    objeto = entrada.get("objeto")
    base = {
        "objeto": objeto,
        "zona": zona,
        "papel": papel if papel in PAPELES else None,
        "profundidad_mm": _mm(prof) if muestras or prof else 0.0,
        "cota": "inferior",
        "incertidumbre_mm": _mm(incert),
        "muestras": muestras,
        "referencia": None,
        "origen": {"objeto": objeto, "zona": zona, "papel": papel if papel in PAPELES else None},
        "detalle": None,
    }
    if muestras <= 0:
        base["clase"] = "sin_contacto"
        base["motivo"] = None
        base["profundidad_mm"] = 0.0
        return base
    if papel not in PAPELES:
        base["clase"] = "UNKNOWN"
        base["motivo"] = "papel_no_declarado"
        base["papel"] = None
        base["origen"]["papel"] = None
        return base
    if papel == "agarre" and cadena_mano_ausente(zonas_decl, cadenas):
        base["clase"] = "UNKNOWN"
        base["motivo"] = "zona_no_definida"
        base["detalle"] = "cadena_mano"
        base["zona"] = None
        base["origen"]["zona"] = None
        return base
    if papel == "equipo" and not zonas_decl:
        base["clase"] = "UNKNOWN"
        base["motivo"] = "zona_no_definida"
        base["detalle"] = "par_sin_zona"
        base["zona"] = None
        base["origen"]["zona"] = None
        return base
    if not zona:
        base["clase"] = "UNKNOWN"
        base["motivo"] = "zona_no_definida"
        base["detalle"] = "region_ausente"
        return base
    if not admite(papel, zona, zonas_decl):
        base["clase"] = "penetracion"
        base["motivo"] = "zona_no_admitida"
        base["referencia"] = {
            "regla": "el papel no admite esta zona",
            "fuente": "contrato interno de la fase 3 §3",
            "tope_mm": None,
        }
        return base
    clave = f"{zona}|{papel}"
    tope = topes.get(clave)
    if tope is None:
        if papel == "equipo":
            tope_m = incert
            tope_inc = 0.0
            fuente = "incertidumbre_de_la_medida"
            sha = None
        else:
            base["clase"] = "UNKNOWN"
            base["motivo"] = "tope_no_medido"
            return base
    else:
        tope_m = float(tope["profundidad_m"])
        tope_inc = float(tope.get("incertidumbre_m") or 0.0)
        fuente = tope.get("fuente") or f"calibracion:{zona}:{papel}"
        sha = tope.get("conjunto_sha256") or conjunto_sha256
    lado = lado_del_tope(prof, incert, tope_m, tope_inc)
    base["referencia"] = {
        "tope_mm": _mm(tope_m),
        "incertidumbre_tope_mm": _mm(tope_inc),
        "fuente": fuente,
        "conjunto_sha256": sha,
    }
    if lado == "sobre":
        base["clase"] = "penetracion"
        base["motivo"] = "pasa_el_tope"
    elif lado == "dentro":
        base["clase"] = {"agarre": "agarre", "apoyo": "apoyo", "equipo": "contacto_funcional"}[papel]
        base["motivo"] = None
    else:
        base["clase"] = "UNKNOWN"
        base["motivo"] = "incertidumbre_cruza_tope"
    return base


def coincide(resultado: dict, esperados: list[dict], tol_mm: float = 0.15, conjunto_sha256: str | None = None) -> str | None:
    """None si el informe cuadra con lo esperado. Si no, el motivo del desajuste."""
    if resultado.get("error"):
        return resultado["error"]
    if resultado.get("nota") != NOTA or resultado.get("revision") != "parcial":
        return "falta la nota de revision parcial"
    pares = resultado.get("pares") or []
    if len(pares) != len(esperados):
        return f"hay {len(pares)} pares y se esperaban {len(esperados)}"
    usados = set()
    for esp in esperados:
        hallado = None
        for i, par in enumerate(pares):
            if i in usados:
                continue
            if par.get("clase") != esp.get("clase") or par.get("motivo") != esp.get("motivo"):
                continue
            if "zona" in esp and par.get("zona") != esp.get("zona"):
                continue
            hallado = i
            break
        if hallado is None:
            return f"no aparece {esp.get('clase')} {esp.get('motivo')} zona {esp.get('zona')}"
        usados.add(hallado)
        par = pares[hallado]
        if par.get("cota") != "inferior" and par.get("profundidad_mm") is not None:
            return "la cota no es inferior"
        solape = esp.get("solape_mm")
        if solape is not None and par.get("profundidad_mm") is not None:
            if abs(par["profundidad_mm"] - solape) > tol_mm:
                return f"profundidad {par['profundidad_mm']} mm, figura {solape} mm"
        if solape is not None and solape > 0 and int(par.get("muestras") or 0) < 1:
            return "solape sin muestras"
        if esp.get("detalle") is not None and par.get("detalle") != esp.get("detalle"):
            return f"detalle {par.get('detalle')}"
        fuente = esp.get("fuente")
        if fuente:
            ref = par.get("referencia") or {}
            if ref.get("fuente") != fuente:
                return f"fuente {ref.get('fuente')}"
            if fuente.startswith("calibracion:") and conjunto_sha256 and ref.get("conjunto_sha256") != conjunto_sha256:
                return "la referencia no cita la huella del conjunto"
        if par.get("clase") == "penetracion":
            for campo in ("profundidad_mm", "cota", "referencia", "origen"):
                if par.get(campo) is None:
                    return f"alerta sin {campo}"
            if not any(a.get("origen") == par.get("origen") for a in resultado.get("alertas") or []):
                return "la penetracion no está en alertas"
    desconocido = any(p.get("clase") == "UNKNOWN" for p in pares)
    hay = any(p.get("clase") == "penetracion" for p in pares)
    if resultado.get("sin_alertas") != (not desconocido and not hay):
        return "sin_alertas no cuadra con los pares"
    if resultado.get("decision") != ("parcial" if desconocido else "completa"):
        return "decision no cuadra"
    return None


def informe(pares: list[dict], pose: str | None = None) -> dict:
    desconocido = any(p["clase"] == "UNKNOWN" for p in pares)
    alertas = [p for p in pares if p["clase"] == "penetracion"]
    return {
        "pose": pose,
        "revision": "parcial",
        "nota": NOTA,
        "decision": "parcial" if desconocido else "completa",
        "sin_alertas": not desconocido and not alertas,
        "pares": pares,
        "alertas": [
            {
                "clase": p["clase"],
                "motivo": p["motivo"],
                "profundidad_mm": p["profundidad_mm"],
                "cota": p["cota"],
                "incertidumbre_mm": p["incertidumbre_mm"],
                "referencia": p["referencia"],
                "origen": p["origen"],
            }
            for p in alertas
        ],
    }


def caja_vertices(x0, x1, y0, y1, z0, z1):
    return [(x, y, z) for z in (z0, z1) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def tris_caja(base=0):
    caras = []
    for a, b, c, d in QUADS:
        caras.append((base + a, base + b, base + c))
        caras.append((base + a, base + c, base + d))
    return caras


def receta_solape(solape_m, origen=(0.0, 0.0, 0.0), traslado=(0.0, 0.0, 0.0), lejos=False):
    """Cuerpo en `origen` y objeto que, ya trasladado, entra `solape_m` por +Y.

    Los vértices del objeto se devuelven en local. Sin sumar `traslado` no hay solape:
    así se ve si alguien mide en coordenadas locales.
    """
    ox, oy, oz = (float(origen[0]), float(origen[1]), float(origen[2]))
    largo = LADO
    cuerpo = caja_vertices(ox, ox + largo, oy, oy + largo, oz, oz + largo)
    if lejos:
        lo = (ox, oy + 5.0, oz)
        hi = (ox + largo, oy + 5.0 + largo, oz + largo)
    else:
        lo = (ox - MARGEN, oy + largo - float(solape_m), oz - MARGEN)
        hi = (ox + largo + MARGEN, oy + largo + largo, oz + largo + MARGEN)
    tx, ty, tz = (float(traslado[0]), float(traslado[1]), float(traslado[2]))
    mundo = caja_vertices(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])
    local = [(x - tx, y - ty, z - tz) for x, y, z in mundo]
    return cuerpo, local, (tx, ty, tz), mundo


def _resta(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cruz(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _punto(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norma(a):
    return _punto(a, a) ** 0.5


def es_convexo(puntos, tris, tol=1e-8) -> bool:
    if len(tris) < 4:
        return False
    for ia, ib, ic in tris:
        a, b, c = puntos[ia], puntos[ib], puntos[ic]
        normal = _cruz(_resta(b, a), _resta(c, a))
        if _norma(normal) < 1e-12:
            continue
        signos = []
        for p in puntos:
            d = _punto(_resta(p, a), normal)
            if d > tol:
                signos.append(1)
            elif d < -tol:
                signos.append(-1)
            if len(set(signos)) > 1:
                return False
    return True


def malla_cerrada(tris) -> bool:
    cuenta = {}
    for a, b, c in tris:
        for u, v in ((a, b), (b, c), (c, a)):
            arista = (u, v) if u < v else (v, u)
            cuenta[arista] = cuenta.get(arista, 0) + 1
    return bool(cuenta) and all(n == 2 for n in cuenta.values())


def planos_hacia_fuera(puntos, tris, tol=1e-8):
    n = len(puntos)
    centro = (
        sum(p[0] for p in puntos) / n,
        sum(p[1] for p in puntos) / n,
        sum(p[2] for p in puntos) / n,
    )
    planos = []
    for ia, ib, ic in tris:
        a, b, c = puntos[ia], puntos[ib], puntos[ic]
        normal = _cruz(_resta(b, a), _resta(c, a))
        largo = _norma(normal)
        if largo < 1e-12:
            continue
        normal = (normal[0] / largo, normal[1] / largo, normal[2] / largo)
        if _punto(_resta(centro, a), normal) > tol:
            normal = (-normal[0], -normal[1], -normal[2])
        planos.append((a, normal))
    return planos


def profundidad_planos(punto, planos, tol=1e-8):
    """None si el punto queda fuera. Si no, la menor distancia a una cara. Cota del vértice."""
    menor = None
    for origen, normal in planos:
        d = _punto(_resta(punto, origen), normal)
        if d > tol:
            return None
        dist = -d if d < 0.0 else 0.0
        if menor is None or dist < menor:
            menor = dist
    return menor


def profundidad_de_vertices(vertices, planos):
    dentro = []
    for v in vertices:
        d = profundidad_planos(v, planos)
        if d is not None and d > 0.0:
            dentro.append(d)
    if not dentro:
        return 0.0, 0
    return max(dentro), len(dentro)


# --- Blender: la escena ya está cargada ------------------------------------

def _np():
    import numpy as np
    return np


def cadenas_desde_armadura(arm) -> tuple[dict, dict]:
    """Presentes (hay algún hueso distal) y los nombres de esos huesos, sin incluir la muñeca."""
    presentes, huesos = {}, {}
    for lado in ("_D", "_I"):
        muneca = arm.data.bones.get("muneca" + lado)
        if muneca is None:
            presentes["mano" + lado] = False
            huesos["mano" + lado] = set()
            continue
        pila = list(muneca.children)
        nombres = []
        while pila:
            hueso = pila.pop()
            nombres.append(hueso.name)
            pila.extend(list(hueso.children))
        presentes["mano" + lado] = bool(nombres)
        huesos["mano" + lado] = set(nombres)
    return presentes, huesos


def huesos_dominantes(piel, arm) -> list:
    grupos = {g.index: g.name for g in piel.vertex_groups}
    salida = []
    for vertice in piel.data.vertices:
        mejor, peso = None, 0.0
        for grupo in vertice.groups:
            nombre = grupos.get(grupo.group)
            if nombre in arm.data.bones and grupo.weight > peso:
                mejor, peso = nombre, grupo.weight
        salida.append(mejor)
    return salida


def leer_regiones(piel):
    """Etiquetas que escribe regiones_blender.py. La mano no sale de aquí."""
    if "regiones" not in piel.keys() or not piel.get("regiones_aplicable", False):
        return None
    nombres = json.loads(piel["regiones"])
    atributo = piel.data.attributes.get("region")
    if atributo is None:
        return None
    np = _np()
    codigos = np.empty(len(piel.data.vertices), dtype=np.int32)
    atributo.data.foreach_get("value", codigos)
    return [nombres[int(i)] if 0 <= int(i) < len(nombres) else None for i in codigos]


def zona_de_vertice(hueso, region, huesos_mano: dict):
    for lado, nombres in huesos_mano.items():
        if hueso is not None and hueso in nombres:
            return lado
    return region


def _transformar(evaluado, malla):
    np = _np()
    co = np.empty(len(malla.vertices) * 3, dtype=np.float64)
    malla.vertices.foreach_get("co", co)
    matriz = np.array(evaluado.matrix_world, dtype=np.float64)
    return co.reshape(-1, 3) @ matriz[:3, :3].T + matriz[:3, 3]


def _malla_evaluada(obj, deps):
    evaluado = obj.evaluated_get(deps)
    malla = evaluado.to_mesh()
    puntos = _transformar(evaluado, malla)
    malla.calc_loop_triangles()
    np = _np()
    tris = np.empty(len(malla.loop_triangles) * 3, dtype=np.int64)
    if len(malla.loop_triangles):
        malla.loop_triangles.foreach_get("vertices", tris)
    evaluado.to_mesh_clear()
    return [tuple(map(float, p)) for p in puntos], [tuple(map(int, t)) for t in tris.reshape(-1, 3)]


def _dentro_por_rayo(bvh, punto) -> bool | None:
    from mathutils import Vector

    votos = 0
    for eje in EJES_RAYO:
        origen = Vector(punto)
        direccion = Vector(eje)
        cruces = 0
        for _ in range(32):
            golpe, _normal, _cara, _distancia = bvh.ray_cast(origen, direccion)
            if golpe is None:
                break
            cruces += 1
            origen = golpe + direccion * PASO_RAYO_M
        if cruces % 2 == 1:
            votos += 1
    if votos == 3:
        return True
    if votos == 0:
        return False
    return None


def medir_zonas(puntos, zonas, obj, deps) -> dict:
    """Profundidad por zona del cuerpo contra un objeto, en coordenadas de mundo."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    obj_pts, obj_tris = _malla_evaluada(obj, deps)
    if not malla_cerrada(obj_tris):
        return {"cerrada": False, "zonas": []}
    convexo = es_convexo(obj_pts, obj_tris)
    planos = planos_hacia_fuera(obj_pts, obj_tris)
    bvh = BVHTree.FromPolygons(obj_pts, obj_tris)
    xs = [p[0] for p in obj_pts]
    ys = [p[1] for p in obj_pts]
    zs = [p[2] for p in obj_pts]
    caja_min = (min(xs) - TOLERANCIA_RAYO_M, min(ys) - TOLERANCIA_RAYO_M, min(zs) - TOLERANCIA_RAYO_M)
    caja_max = (max(xs) + TOLERANCIA_RAYO_M, max(ys) + TOLERANCIA_RAYO_M, max(zs) + TOLERANCIA_RAYO_M)
    por_zona: dict[str, dict] = {}
    for punto, zona in zip(puntos, zonas):
        if zona is None:
            continue
        if any(punto[i] < caja_min[i] or punto[i] > caja_max[i] for i in range(3)):
            continue
        de_planos = profundidad_planos(punto, planos) if convexo else None
        voto = _dentro_por_rayo(bvh, punto)
        de_rayo = None
        if voto is True:
            _lugar, _normal, _cara, dist = bvh.find_nearest(Vector(punto))
            if dist is not None:
                de_rayo = float(dist)
        if (de_planos is None or de_planos <= 0.0) and (de_rayo is None or de_rayo <= 0.0):
            continue
        grupo = por_zona.setdefault(zona, {"planos": [], "rayos": [], "ambiguo": False})
        if de_planos is not None and de_planos > 0.0:
            grupo["planos"].append(de_planos)
        if de_rayo is not None and de_rayo > 0.0:
            grupo["rayos"].append(de_rayo)
        if voto is None:
            grupo["ambiguo"] = True
    salida = []
    for zona, grupo in por_zona.items():
        prof_planos = max(grupo["planos"]) if grupo["planos"] else None
        prof_rayo = max(grupo["rayos"]) if grupo["rayos"] else None
        if convexo:
            acuerdo = (
                prof_planos is not None
                and prof_rayo is not None
                and abs(prof_planos - prof_rayo) <= TOLERANCIA_RAYO_M
                and not grupo["ambiguo"]
            )
            prof = prof_planos if prof_planos is not None else prof_rayo
            incert = TOLERANCIA_RAYO_M
        else:
            acuerdo = prof_rayo is not None and not grupo["ambiguo"]
            prof = prof_rayo
            incert = TOLERANCIA_RAYO_M
        muestras = len(grupo["planos"]) if convexo and grupo["planos"] else len(grupo["rayos"])
        salida.append({
            "zona": zona,
            "profundidad_m": float(prof or 0.0),
            "incertidumbre_m": incert,
            "muestras": muestras,
            "acuerdo": bool(acuerdo),
            "convexo": convexo,
            "metodos": {"planos_mm": _mm(prof_planos), "rayo_mm": _mm(prof_rayo)},
        })
    return {"cerrada": True, "zonas": salida}


def _declaracion(obj, declaracion: dict | None):
    if declaracion and obj.name in declaracion:
        ficha = declaracion[obj.name]
        return ficha.get("papel"), ficha.get("zonas")
    papel = str(obj["papel"]) if "papel" in obj.keys() else None
    zonas = json.loads(obj["zonas"]) if "zonas" in obj.keys() else None
    return papel, zonas


def _piel_y_armadura():
    import bpy

    arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    candidatas = [
        o for o in bpy.data.objects
        if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)
    ]
    piel = max(candidatas, key=lambda o: len(o.data.vertices)) if candidatas else None
    return piel, arm


def revisar_escena(topes: dict | None = None, conjunto_sha256: str | None = None, declaracion: dict | None = None) -> dict:
    import bpy

    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    piel, arm = _piel_y_armadura()
    pose = bpy.context.scene.get("pose_id")
    if piel is None or arm is None:
        vacio = informe([], pose)
        vacio["error"] = "sin_cuerpo"
        vacio["sin_alertas"] = False
        vacio["decision"] = "parcial"
        return vacio
    presentes, huesos_mano = cadenas_desde_armadura(arm)
    regiones = leer_regiones(piel)
    dominantes = huesos_dominantes(piel, arm)
    puntos, _tris = _malla_evaluada(piel, deps)
    if len(puntos) != len(dominantes):
        vacio = informe([], pose)
        vacio["error"] = "malla_evaluada_distinta"
        vacio["sin_alertas"] = False
        vacio["decision"] = "parcial"
        return vacio
    zonas = [
        zona_de_vertice(dominantes[i], None if regiones is None else regiones[i], huesos_mano)
        for i in range(len(puntos))
    ]
    tabla = {}
    if topes:
        for ficha in topes.get("pares", topes if isinstance(topes, list) else []):
            if isinstance(ficha, dict) and "zona" in ficha:
                tabla[f"{ficha['zona']}|{ficha['papel']}"] = ficha
        conjunto_sha256 = topes.get("conjunto_sha256", conjunto_sha256)
    objetos = [
        o for o in bpy.data.objects
        if o.type == "MESH" and o is not piel and not any(m.type == "ARMATURE" for m in o.modifiers)
    ]
    pares = []
    for obj in objetos:
        papel, zonas_decl = _declaracion(obj, declaracion)
        medicion = medir_zonas(puntos, zonas, obj, deps)
        if not medicion["cerrada"]:
            pares.append(clasificar({
                "objeto": obj.name, "papel": papel, "zona": None,
                "zonas_declaradas": zonas_decl, "profundidad_m": 0.0,
                "incertidumbre_m": TOLERANCIA_RAYO_M, "muestras": 1,
            }, tabla, presentes, conjunto_sha256) | {
                "clase": "UNKNOWN", "motivo": "malla_no_cerrada", "profundidad_mm": None,
            })
            continue
        grupos = medicion["zonas"]
        if papel == "agarre" and cadena_mano_ausente(zonas_decl, presentes):
            prof = max((g["profundidad_m"] for g in grupos), default=0.0)
            muestras = sum(g["muestras"] for g in grupos)
            entrada = {
                "objeto": obj.name, "papel": papel, "zona": None,
                "zonas_declaradas": zonas_decl, "profundidad_m": prof,
                "incertidumbre_m": TOLERANCIA_RAYO_M, "muestras": muestras,
            }
            par = clasificar(entrada, tabla, presentes, conjunto_sha256)
            if grupos:
                par["metodos"] = grupos[0]["metodos"]
                par["convexo"] = grupos[0]["convexo"]
            pares.append(par)
            continue
        if not grupos:
            if papel is None:
                continue
            pares.append(clasificar({
                "objeto": obj.name, "papel": papel, "zona": (zonas_decl or [None])[0],
                "zonas_declaradas": zonas_decl, "profundidad_m": 0.0,
                "incertidumbre_m": TOLERANCIA_RAYO_M, "muestras": 0,
            }, tabla, presentes, conjunto_sha256))
            continue
        for grupo in grupos:
            par = clasificar({
                "objeto": obj.name,
                "papel": papel,
                "zona": grupo["zona"],
                "zonas_declaradas": zonas_decl,
                "profundidad_m": grupo["profundidad_m"],
                "incertidumbre_m": grupo["incertidumbre_m"],
                "muestras": grupo["muestras"],
            }, tabla, presentes, conjunto_sha256)
            par["metodos"] = grupo["metodos"]
            par["convexo"] = grupo["convexo"]
            par["acuerdo"] = grupo["acuerdo"]
            if not grupo["acuerdo"]:
                par["clase"] = "UNKNOWN"
                par["motivo"] = "metodos_no_coinciden"
                par["detalle"] = "planos_y_rayo"
            pares.append(par)
    return informe(pares, pose)


def cargar_topes(ruta) -> dict:
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def cli(argv: list[str]) -> int:
    if not argv:
        print("Falta la ruta de salida")
        return 1
    salida = Path(argv[0])
    topes = cargar_topes(argv[argv.index("--topes") + 1]) if "--topes" in argv else None
    declaracion = None
    if "--declaracion" in argv:
        declaracion = json.loads(Path(argv[argv.index("--declaracion") + 1]).read_text(encoding="utf-8"))
    resultado = revisar_escena(topes, None, declaracion)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(json.dumps(resultado, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    if resultado.get("error"):
        print(resultado["error"])
        return 1
    print("CONTACTO", resultado.get("pose"), "sin_alertas" if resultado["sin_alertas"] else "con_notas", len(resultado["pares"]))
    return 0


if __name__ == "__main__":
    import sys
    corte = sys.argv.index("--") + 1 if "--" in sys.argv else len(sys.argv)
    raise SystemExit(cli(sys.argv[corte:]))
