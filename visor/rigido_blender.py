"""Inspeccion de modelos articulados de piezas rigidas en Blender headless (sin pesos de piel).

Etapa 1B (Ariadna v2):
  1) Cruces, contencion total y penetraciones entre piezas rigidas con clasificacion verificable
     en 4 niveles (contacto_permitido, roce, penetracion, colision_estructural) y evidencia cruda.
  2) Verificacion geometrica de pares telescopicos/pistones (alineacion coaxial, carrera axial y
     desvio radial) tanto con restricciones TRACK como declarados en JSON, sin ocultar excesos.
  3) Verificacion geometrica de agarres mano-objeto (palma, envoltura de dedos y oposicion del
     pulgar), manteniendo evaluables los choques mano-cuerpo.
  4) Barrido articular aislado (--ignorar-hueso), respeto a LIMIT_ROTATION, extremo exacto,
     validacion de paso positivo/finito e incertidumbre angular explicita.
  5) Ciclo multi-cuadro con cobertura completa para clips cortos (<= 60 cuadros), suelo sobre
     vertices reales (--suelo-z) y contrato aditivo v2 (estado, severidad_max, hallazgos, cobertura).
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re
import sys
import time

import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree
import numpy as np


RAYO_PARIDAD = Vector((1.0, 0.00137, 0.00291)).normalized()
BARICENTRICOS_CRUCE = np.array(
    [
        (0.5, 0.5, 0.0), (0.5, 0.0, 0.5), (0.0, 0.5, 0.5),
        (0.25, 0.75, 0.0), (0.75, 0.25, 0.0),
        (0.25, 0.0, 0.75), (0.75, 0.0, 0.25),
        (0.0, 0.25, 0.75), (0.0, 0.75, 0.25),
        (0.5, 0.25, 0.25), (0.25, 0.5, 0.25), (0.25, 0.25, 0.5),
    ],
    dtype=np.float64,
)
def esta_oculto(obj) -> bool:
    if obj.get("rev03_archived"):
        return True
    if obj.hide_viewport or obj.hide_render:
        return True
    for col in obj.users_collection:
        if col.hide_viewport or col.hide_render or "NO_EXPORTAR" in col.name.upper():
            return True
    return False


def tiene_restriccion_seguimiento(obj) -> bool:
    """Detecta actuadores/pistones con restricciones activas (no silenciadas) tipo TRACK."""
    cur = obj
    while cur is not None:
        if any(
            c.type in ("DAMPED_TRACK", "TRACK_TO", "LOCKED_TRACK", "STRETCH_TO")
            and (not getattr(c, "mute", False))
            and float(getattr(c, "influence", 1.0)) > 1e-4
            for c in cur.constraints
        ):
            return True
        if cur.parent_type == "BONE":
            return False
        cur = cur.parent
    return False


def hueso_de_objeto(obj, arm) -> str | None:
    """Devuelve el hueso de `arm` que controla rigidamente `obj` (parent_type='BONE' o grupo dominante)."""
    cur = obj
    while cur is not None:
        if cur.parent == arm and cur.parent_type == "BONE" and cur.parent_bone in arm.data.bones:
            return cur.parent_bone
        cur = cur.parent
    if obj.type == "MESH" and any(m.type == "ARMATURE" and m.object == arm for m in obj.modifiers):
        pesos = defaultdict(float)
        nombres_g = {g.index: g.name for g in obj.vertex_groups}
        for v in obj.data.vertices:
            for g in v.groups:
                nombre = nombres_g.get(g.group)
                if nombre in arm.data.bones:
                    pesos[nombre] += g.weight
        total = sum(pesos.values())
        if total > 0:
            mejor, val = max(pesos.items(), key=lambda kv: kv[1])
            if val / total >= 0.85:
                return mejor
    return None


def eje_principal_pca(V: np.ndarray) -> np.ndarray:
    if len(V) < 4:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    c = V.mean(axis=0)
    cov = np.cov((V - c).T)
    vals, vecs = np.linalg.eigh(cov)
    e = vecs[:, int(np.argmax(vals))]
    n = float(np.linalg.norm(e))
    return e / n if n > 1e-12 else np.array([0.0, 0.0, 1.0], dtype=np.float64)


def extraer_malla_local(obj, depsgraph):
    """Extrae geometria evaluada (BEVEL/SOLIDIFY/etc.), cierre manifold, volumen y eje principal."""
    eval_obj = obj.evaluated_get(depsgraph)
    me = eval_obj.to_mesh(preserve_all_data_layers=False, depsgraph=depsgraph)
    try:
        me.calc_loop_triangles()
        n_v = len(me.vertices)
        n_t = len(me.loop_triangles)
        if n_v == 0 or n_t == 0:
            return None
        v_flat = np.empty(n_v * 3, dtype=np.float64)
        me.vertices.foreach_get("co", v_flat)
        V = v_flat.reshape((n_v, 3))

        t_flat = np.empty(n_t * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", t_flat)
        F = t_flat.reshape((n_t, 3))
    finally:
        eval_obj.to_mesh_clear()

    C = V[F].mean(axis=1)
    centro_local = V.mean(axis=0)

    _, inv = np.unique(np.round(V, 5), axis=0, return_inverse=True)
    Fw = inv[F]
    aristas = defaultdict(int)
    for a, b, c in Fw:
        if a == b or b == c or a == c:
            continue
        for u, w in ((a, b), (b, c), (c, a)):
            k = (u, w) if u < w else (w, u)
            aristas[k] += 1
    cerrada = bool(aristas) and all(cnt == 2 for cnt in aristas.values())

    bmin = V.min(axis=0)
    bmax = V.max(axis=0)
    vol_caja = float(np.prod(np.maximum(bmax - bmin, 1e-4)))
    if cerrada:
        tris = V[F]
        vol = abs(float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum())) / 6.0
        if vol < 1e-9:
            vol = 0.5 * vol_caja
    else:
        vol = 0.5 * vol_caja

    esquinas = np.array(
        [[x, y, z] for x in (bmin[0], bmax[0]) for y in (bmin[1], bmax[1]) for z in (bmin[2], bmax[2])],
        dtype=np.float64,
    )
    eje_pca = eje_principal_pca(V)
    proy = (V - centro_local) @ eje_pca
    largo_pca = float(proy.max() - proy.min())
    return {
        "nombre": obj.name,
        "obj": obj,
        "es_actuador": tiene_restriccion_seguimiento(obj),
        "V": V,
        "F": F,
        "F_lista": F.tolist(),
        "C": C,
        "Q": np.vstack([V, C, centro_local[None, :]]),
        "esquinas": esquinas,
        "centro_local": centro_local,
        "eje_pca_local": eje_pca,
        "largo_pca_m": largo_pca,
        "cerrada": cerrada,
        "volumen_m3": vol,
    }


def transformar_puntos(M_np: np.ndarray, P: np.ndarray) -> np.ndarray:
    return P @ M_np[:3, :3].T + M_np[:3, 3]


def transformar_vector(M_np: np.ndarray, v: np.ndarray) -> np.ndarray:
    r = M_np[:3, :3] @ v
    n = float(np.linalg.norm(r))
    return r / n if n > 1e-12 else v


def matriz_a_np(M: Matrix) -> np.ndarray:
    return np.array(M, dtype=np.float64)


def bvh_desde_mundo(pieza: dict, M_np: np.ndarray) -> BVHTree:
    Vw = transformar_puntos(M_np, pieza["V"])
    return BVHTree.FromPolygons(Vw.tolist(), pieza["F_lista"], all_triangles=True)


def punto_dentro_bvh(bvh: BVHTree, pt: Vector) -> bool:
    hits = 0
    orig = pt + RAYO_PARIDAD * 1e-6
    for _ in range(64):
        loc, _nrm, _idx, _dist = bvh.ray_cast(orig, RAYO_PARIDAD)
        if loc is None:
            break
        hits += 1
        orig = loc + RAYO_PARIDAD * 1e-5
    return (hits % 2) == 1


def muestras_triangulos_cruce(Vw: np.ndarray, F: np.ndarray, idxs_tris: list[int]) -> np.ndarray | None:
    if not idxs_tris:
        return None
    if len(idxs_tris) > 64:
        paso = max(1, len(idxs_tris) // 64)
        idxs_tris = idxs_tris[::paso]
    tris = Vw[F[idxs_tris]]
    return np.einsum("bi,kij->kbj", BARICENTRICOS_CRUCE, tris).reshape(-1, 3)


def profundidad_en_bvh(
    Q_mundo: np.ndarray,
    bvh_otro: BVHTree,
    bmin_otro: np.ndarray,
    bmax_otro: np.ndarray,
    extra_pts: np.ndarray | None = None,
):
    mask = np.all((Q_mundo >= bmin_otro - 1e-6) & (Q_mundo <= bmax_otro + 1e-6), axis=1)
    bloques = [Q_mundo[mask]] if mask.any() else []
    if extra_pts is not None and len(extra_pts):
        m2 = np.all((extra_pts >= bmin_otro - 1e-6) & (extra_pts <= bmax_otro + 1e-6), axis=1)
        if m2.any():
            bloques.append(extra_pts[m2])
    if not bloques:
        return 0, 0.0, None
    cands = np.vstack(bloques)
    if len(cands) > 400:
        paso = max(1, len(cands) // 400)
        cands = np.vstack([cands[::paso], cands[-1:]])
    dentro_cnt = 0
    max_prof = 0.0
    peor_pt = None
    for row in cands:
        pt = Vector((float(row[0]), float(row[1]), float(row[2])))
        if punto_dentro_bvh(bvh_otro, pt):
            dentro_cnt += 1
            _loc, _nrm, _idx, dist = bvh_otro.find_nearest(pt)
            if dist is not None and dist > max_prof:
                max_prof = float(dist)
                peor_pt = [round(float(row[0]), 4), round(float(row[1]), 4), round(float(row[2]), 4)]
    return dentro_cnt, max_prof, peor_pt


def profundidad_mallas_abiertas(Va: np.ndarray, Fa: np.ndarray, Vb: np.ndarray, Fb: np.ndarray, bmin_b: np.ndarray, bmax_b: np.ndarray, pares_tris) -> float:
    max_d = 0.0
    for ia, ib in pares_tris[:48]:
        tb = Vb[Fb[ib]]
        n = np.cross(tb[1] - tb[0], tb[2] - tb[0])
        nl = float(np.linalg.norm(n))
        if nl < 1e-12:
            continue
        n /= nl
        ta = Va[Fa[ia]]
        dentro_caja = ta[np.all((ta >= bmin_b - 1e-5) & (ta <= bmax_b + 1e-5), axis=1)]
        if len(dentro_caja) == 0:
            continue
        dists = np.abs((dentro_caja - tb[0]) @ n)
        d = float(dists.min())
        if d > max_d:
            max_d = d
    return max_d


def clasificar_nivel_contacto(
    prof_mm: float,
    umbral_mm: float,
    *,
    contencion: bool = False,
    evidencia_limitada: bool = False,
    permitido: bool = False,
) -> tuple[str, str]:
    """Clasifica en 4 niveles verificables (contacto_permitido, roce, penetracion, colision_estructural) + severidad."""
    if permitido:
        return "contacto_permitido", "INFO"
    if contencion or prof_mm >= max(umbral_mm, 8.0):
        return "colision_estructural", "CRITICAL"
    if evidencia_limitada or prof_mm < 2.0:
        return "roce", "WARNING"
    if prof_mm >= umbral_mm:
        return "penetracion", "CRITICAL"
    return "penetracion", "WARNING"


def evaluar_pares_telescopicos(
    piezas_por_nombre: dict[str, dict],
    mats_reposo: dict[str, np.ndarray],
    mats_pose: dict[str, np.ndarray],
    specs_telescopicos: list[dict],
) -> tuple[dict[tuple[str, str], dict], list[dict]]:
    """Evalua pares telescopicos declarados por geometria axial real (desalineacion, carrera y desvio radial)."""
    mapa_validos: dict[tuple[str, str], dict] = {}
    informe_pares: list[dict] = []
    for sp in specs_telescopicos or []:
        n_cam = sp.get("camisa")
        n_vas = sp.get("vastago")
        if n_cam not in piezas_por_nombre or n_vas not in piezas_por_nombre:
            informe_pares.append({
                "camisa": n_cam, "vastago": n_vas, "estado": "UNKNOWN",
                "motivo": "pieza_no_encontrada",
            })
            continue
        p_cam = piezas_por_nombre[n_cam]
        p_vas = piezas_por_nombre[n_vas]
        m_cam_r = mats_reposo[n_cam]
        m_vas_r = mats_reposo[n_vas]
        m_cam_p = mats_pose[n_cam]
        m_vas_p = mats_pose[n_vas]

        if sp.get("eje_local") is not None:
            e_loc_cam = np.array(sp["eje_local"], dtype=np.float64)
            e_loc_cam /= max(float(np.linalg.norm(e_loc_cam)), 1e-12)
            # Convertir eje de reposo mundo al espacio local del vastago
            e_w_r = transformar_vector(m_cam_r, e_loc_cam)
            e_loc_vas = np.linalg.inv(m_vas_r[:3, :3]) @ e_w_r
            e_loc_vas /= max(float(np.linalg.norm(e_loc_vas)), 1e-12)
        else:
            e_loc_cam = p_cam["eje_pca_local"]
            e_w_r = transformar_vector(m_cam_r, e_loc_cam)
            e_loc_vas = p_vas["eje_pca_local"]
            if float(np.dot(transformar_vector(m_vas_r, e_loc_vas), e_w_r)) < 0:
                e_loc_vas = -e_loc_vas

        e_cam_r = transformar_vector(m_cam_r, e_loc_cam)
        e_cam_p = transformar_vector(m_cam_p, e_loc_cam)
        e_vas_p = transformar_vector(m_vas_p, e_loc_vas)

        cos_a = min(1.0, abs(float(np.dot(e_cam_p, e_vas_p))))
        desalineacion_deg = round(math.degrees(math.acos(cos_a)), 2)

        c_cam_r = transformar_puntos(m_cam_r, p_cam["centro_local"][None, :])[0]
        c_vas_r = transformar_puntos(m_vas_r, p_vas["centro_local"][None, :])[0]
        c_cam_p = transformar_puntos(m_cam_p, p_cam["centro_local"][None, :])[0]
        c_vas_p = transformar_puntos(m_vas_p, p_vas["centro_local"][None, :])[0]

        # Rotacion de la camisa del reposo a la pose
        R_cam_delta = m_cam_p[:3, :3] @ np.linalg.inv(m_cam_r[:3, :3])
        rel_esperado = R_cam_delta @ (c_vas_r - c_cam_r)
        rel_actual = c_vas_p - c_cam_p
        delta_rel = rel_actual - rel_esperado

        carrera_m = float(np.dot(delta_rel, e_cam_p))
        desvio_radial_m = float(np.linalg.norm(delta_rel - carrera_m * e_cam_p))

        tol_ang = float(sp.get("tol_angular_deg", 5.0))
        tol_rad = float(sp.get("holgura_radial_max_m", 0.025))
        c_min = sp.get("carrera_min_m")
        c_max = sp.get("carrera_max_m")

        violaciones = []
        if desalineacion_deg > tol_ang:
            violaciones.append(f"desalineacion_angular ({desalineacion_deg:.1f} deg > {tol_ang:.1f} deg)")
        if desvio_radial_m > tol_rad:
            violaciones.append(f"desvio_radial ({desvio_radial_m * 1000:.1f} mm > {tol_rad * 1000:.1f} mm)")
        if c_min is not None and carrera_m < float(c_min) - 1e-4:
            violaciones.append(f"carrera_inferior ({carrera_m * 1000:.1f} mm < {float(c_min) * 1000:.1f} mm)")
        if c_max is not None and carrera_m > float(c_max) + 1e-4:
            violaciones.append(f"carrera_superior ({carrera_m * 1000:.1f} mm > {float(c_max) * 1000:.1f} mm)")
        if c_min is None and c_max is None:
            largo_ref = max(p_cam["largo_pca_m"], p_vas["largo_pca_m"], 0.05)
            if abs(carrera_m) > 0.90 * largo_ref:
                violaciones.append(f"carrera_excesiva ({carrera_m * 1000:.1f} mm > 90% largo {largo_ref * 1000:.0f} mm)")

        valido = len(violaciones) == 0
        rec = {
            "camisa": n_cam,
            "vastago": n_vas,
            "hueso_camisa": p_cam["hueso"],
            "hueso_vastago": p_vas["hueso"],
            "estado": "PASS" if valido else "FAIL",
            "nivel_contacto": "contacto_permitido" if valido else "colision_estructural",
            "severidad": "INFO" if valido else "CRITICAL",
            "desalineacion_deg": desalineacion_deg,
            "carrera_mm": round(carrera_m * 1000.0, 2),
            "desvio_radial_mm": round(desvio_radial_m * 1000.0, 2),
            "tol_angular_deg": tol_ang,
            "holgura_radial_max_mm": round(tol_rad * 1000.0, 2),
            "carrera_limites_mm": [round(float(c_min) * 1000.0, 1) if c_min is not None else None,
                                   round(float(c_max) * 1000.0, 1) if c_max is not None else None],
            "violaciones": violaciones,
        }
        informe_pares.append(rec)
        clave = tuple(sorted((n_cam, n_vas)))
        mapa_validos[clave] = rec
    return mapa_validos, informe_pares


def evaluar_agarres_declarados(
    piezas_por_nombre: dict[str, dict],
    mats_pose: dict[str, np.ndarray],
    specs_agarres: list[dict],
) -> tuple[dict[tuple[str, str], dict], list[dict]]:
    """Verifica geometricamente cada agarre mano-objeto (palma, envoltura de dedos y oposicion del pulgar)."""
    pares_agarre_permitidos: dict[tuple[str, str], dict] = {}
    informe_agarres: list[dict] = []

    for ag in specs_agarres or []:
        nombre_ag = ag.get("nombre") or ag.get("hueso_mano") or "agarre"
        n_obj = ag.get("pieza_objeto")
        palma_decl = list(ag.get("piezas_palma") or [])
        dedos_decl = list(ag.get("piezas_dedos") or [])
        pulgar_decl = list(ag.get("piezas_pulgar") or [])
        extra_decl = list(ag.get("piezas_objeto_extra") or [])

        faltantes = [
            n for n in ([n_obj] if n_obj else []) + palma_decl + dedos_decl + pulgar_decl + extra_decl
            if n not in piezas_por_nombre
        ]
        if (not n_obj) or (not palma_decl) or faltantes:
            informe_agarres.append({
                "nombre": nombre_ag,
                "pieza_objeto": n_obj,
                "estado": "UNKNOWN",
                "severidad": "WARNING",
                "motivo": "piezas_agarre_faltantes",
                "piezas_faltantes": faltantes,
            })
            continue

        p_palmas = palma_decl
        p_dedos = dedos_decl
        p_pulgar = pulgar_decl
        max_dist_palma_m = float(ag.get("max_dist_palma_m", 0.065))
        max_pen_agarre_mm = float(ag.get("max_penetracion_agarre_mm", 20.0))

        p_obj = piezas_por_nombre[n_obj]
        m_obj = mats_pose[n_obj]
        V_obj = transformar_puntos(m_obj, p_obj["V"])
        c_obj = V_obj.mean(axis=0)

        if ag.get("eje_agarre_local") is not None:
            e_loc = np.array(ag["eje_agarre_local"], dtype=np.float64)
            e_loc /= max(float(np.linalg.norm(e_loc)), 1e-12)
            e_obj = transformar_vector(m_obj, e_loc)
        else:
            e_obj = transformar_vector(m_obj, p_obj["eje_pca_local"])

        proy_obj = (V_obj - c_obj) @ e_obj
        t_min, t_max = float(proy_obj.min()), float(proy_obj.max())

        # Palma
        c_palmas = np.mean([transformar_puntos(mats_pose[n], piezas_por_nombre[n]["centro_local"][None, :])[0] for n in p_palmas], axis=0)
        rel_p = c_palmas - c_obj
        t_p = float(np.dot(rel_p, e_obj))
        perp_p = rel_p - t_p * e_obj
        dist_palma_m = float(np.linalg.norm(perp_p))
        dir_palma = perp_p / max(dist_palma_m, 1e-9)

        palma_ok = (dist_palma_m <= max_dist_palma_m) and (t_min - 0.04 <= t_p <= t_max + 0.04)

        # Dedos: deben estar cerca del eje, dentro del tramo del mango y rodeando el lado opuesto/lateral a la palma
        dedos_ok_cnt = 0
        dedos_det = []
        for dn in p_dedos:
            cd = transformar_puntos(mats_pose[dn], piezas_por_nombre[dn]["centro_local"][None, :])[0]
            rel_d = cd - c_obj
            t_d = float(np.dot(rel_d, e_obj))
            perp_d = rel_d - t_d * e_obj
            dist_d = float(np.linalg.norm(perp_d))
            dir_d = perp_d / max(dist_d, 1e-9)
            opuesto = float(np.dot(dir_d, dir_palma)) < 0.35
            en_tramo = (t_min - 0.025 <= t_d <= t_max + 0.025)
            cerca = dist_d <= float(ag.get("max_dist_dedo_m", 0.065))
            ok_d = cerca and en_tramo and opuesto
            if ok_d:
                dedos_ok_cnt += 1
            dedos_det.append({
                "pieza": dn, "dist_eje_mm": round(dist_d * 1000.0, 1),
                "en_tramo": en_tramo, "envuelve_frente": opuesto, "ok": ok_d,
            })
        dedos_ratio = dedos_ok_cnt / len(p_dedos) if p_dedos else 1.0
        dedos_ok = (dedos_ratio >= 0.6) if p_dedos else True

        # Pulgar: cerca del mango, dentro del tramo (no invertido por debajo del mango ni alejado detras)
        pulgar_ok = True
        pulgar_det = []
        if p_pulgar:
            pulgar_hits = 0
            for pn in p_pulgar:
                cp = transformar_puntos(mats_pose[pn], piezas_por_nombre[pn]["centro_local"][None, :])[0]
                rel_t = cp - c_obj
                t_t = float(np.dot(rel_t, e_obj))
                perp_t = rel_t - t_t * e_obj
                dist_t = float(np.linalg.norm(perp_t))
                en_tramo_t = (t_min - 0.02 <= t_t <= t_max + 0.04)
                cerca_t = dist_t <= float(ag.get("max_dist_pulgar_m", 0.070))
                # No debe quedar caido muy por debajo de la palma (pulgar invertido)
                no_invertido = (t_t >= t_p - 0.025)
                ok_t = cerca_t and en_tramo_t and no_invertido
                if ok_t:
                    pulgar_hits += 1
                pulgar_det.append({
                    "pieza": pn, "dist_eje_mm": round(dist_t * 1000.0, 1),
                    "en_tramo": en_tramo_t, "no_invertido": no_invertido, "ok": ok_t,
                })
            pulgar_ok = pulgar_hits >= 1

        violaciones = []
        if not palma_ok:
            violaciones.append(f"palma_despegada ({dist_palma_m * 1000:.1f} mm)")
        if not dedos_ok:
            violaciones.append(f"dedos_sin_envoltura ({dedos_ok_cnt}/{len(p_dedos)} rodean el mango)")
        if not pulgar_ok:
            violaciones.append("pulgar_sin_oposicion_o_invertido")

        estado = "PASS" if not violaciones else "FAIL"
        rec = {
            "nombre": nombre_ag,
            "pieza_objeto": n_obj,
            "estado": estado,
            "severidad": "INFO" if estado == "PASS" else "CRITICAL",
            "dist_palma_mm": round(dist_palma_m * 1000.0, 1),
            "max_dist_palma_mm": round(max_dist_palma_m * 1000.0, 1),
            "max_penetracion_agarre_mm": round(max_pen_agarre_mm, 1),
            "palma_ok": palma_ok,
            "dedos_ok_ratio": round(dedos_ratio, 2),
            "dedos_ok": dedos_ok,
            "pulgar_ok": pulgar_ok,
            "violaciones": violaciones,
            "dedos": dedos_det,
            "pulgar": pulgar_det,
        }
        informe_agarres.append(rec)

        # Solo permitir contacto entre las piezas declaradas de ESTA mano y el objeto explicitamente declarado
        # (nunca expandir a todas las mallas de un hueso ajeno ni ocultar penetraciones profundas).
        piezas_mano = set(p_palmas) | set(p_dedos) | set(p_pulgar)
        piezas_objetivo = {n_obj} | set(extra_decl)
        for pm in piezas_mano:
            for po in piezas_objetivo:
                pares_agarre_permitidos[tuple(sorted((pm, po)))] = rec

    return pares_agarre_permitidos, informe_agarres


def medir_cruces_estado(
    piezas: list[dict],
    matrices_np: dict[str, np.ndarray],
    *,
    pares_reposo: dict[tuple[str, str], float] | None = None,
    huesos_agarre: set[str] | None = None,
    pares_telescopicos_eval: dict[tuple[str, str], dict] | None = None,
    pares_agarre_eval: dict[tuple[str, str], dict] | None = None,
    umbral_mm: float = 5.0,
    excluir_mismo_hueso: bool = True,
    ignorar_actuadores: bool = False,
    bvh_cache_estatico: dict[str, BVHTree] | None = None,
    solo_subset_a: set[int] | None = None,
    solo_subset_b: set[int] | None = None,
):
    """Detecta todos los cruces y contenciones totales entre piezas rigidas en `matrices_np`."""
    n = len(piezas)
    bmins = np.empty((n, 3), dtype=np.float64)
    bmaxs = np.empty((n, 3), dtype=np.float64)
    for idx, p in enumerate(piezas):
        corners = transformar_puntos(matrices_np[p["nombre"]], p["esquinas"])
        bmins[idx] = corners.min(axis=0)
        bmaxs[idx] = corners.max(axis=0)

    huesos = [p["hueso"] for p in piezas]
    actuadores = [p["es_actuador"] for p in piezas]
    candidatos = []
    indices_i = range(n) if solo_subset_a is None else sorted(solo_subset_a)
    for i in indices_i:
        if ignorar_actuadores and actuadores[i]:
            continue
        if solo_subset_b is not None:
            otros = np.array(sorted(solo_subset_b), dtype=np.int32)
            otros = otros[otros != i]
        else:
            if i + 1 >= n:
                continue
            otros = np.arange(i + 1, n, dtype=np.int32)
        if len(otros) == 0:
            continue
        solapa = np.all(bmins[i] <= bmaxs[otros] + 1e-6, axis=1) & np.all(bmins[otros] <= bmaxs[i] + 1e-6, axis=1)
        for j in otros[solapa]:
            j = int(j)
            if ignorar_actuadores and actuadores[j]:
                continue
            if excluir_mismo_hueso and huesos[i] == huesos[j]:
                continue
            candidatos.append((i, j))

    if not candidatos:
        return []

    bvhs: dict[int, BVHTree] = {}
    q_mundos: dict[int, np.ndarray] = {}
    v_mundos: dict[int, np.ndarray] = {}

    def obtener_bvh(idx: int) -> BVHTree:
        if idx not in bvhs:
            p = piezas[idx]
            if bvh_cache_estatico is not None and p["nombre"] in bvh_cache_estatico:
                bvhs[idx] = bvh_cache_estatico[p["nombre"]]
            else:
                bvhs[idx] = bvh_desde_mundo(p, matrices_np[p["nombre"]])
        return bvhs[idx]

    def obtener_q(idx: int) -> np.ndarray:
        if idx not in q_mundos:
            p = piezas[idx]
            q_mundos[idx] = transformar_puntos(matrices_np[p["nombre"]], p["Q"])
        return q_mundos[idx]

    def obtener_v(idx: int) -> np.ndarray:
        if idx not in v_mundos:
            p = piezas[idx]
            v_mundos[idx] = transformar_puntos(matrices_np[p["nombre"]], p["V"])
        return v_mundos[idx]

    agarre_legacy = huesos_agarre or set()
    tele_map = pares_telescopicos_eval or {}
    ag_map = pares_agarre_eval or {}
    resultados = []
    vistos = set()

    for i, j in candidatos:
        clave_idx = (i, j) if i < j else (j, i)
        if clave_idx in vistos:
            continue
        vistos.add(clave_idx)
        pa, pb = piezas[i], piezas[j]
        ov = obtener_bvh(i).overlap(obtener_bvh(j))

        contencion_total = False
        evidencia_limitada = False
        pts_ab, prof_ab, pto_ab = (0, 0.0, None)
        pts_ba, prof_ba, pto_ba = (0, 0.0, None)

        if not ov:
            # Comprobar contencion total (una malla cerrada completamente dentro de la otra sin cruzar superficies!)
            if pa["cerrada"] and pb["cerrada"]:
                # Probar centroide de la mas pequena primero para coste O(1)
                ca = transformar_puntos(matrices_np[pa["nombre"]], pa["centro_local"][None, :])[0]
                cb = transformar_puntos(matrices_np[pb["nombre"]], pb["centro_local"][None, :])[0]
                a_en_b = (
                    np.all(bmins[i] >= bmins[j] - 1e-5) and np.all(bmaxs[i] <= bmaxs[j] + 1e-5)
                    and punto_dentro_bvh(obtener_bvh(j), Vector((float(ca[0]), float(ca[1]), float(ca[2]))))
                )
                b_en_a = (
                    (not a_en_b)
                    and np.all(bmins[j] >= bmins[i] - 1e-5) and np.all(bmaxs[j] <= bmaxs[i] + 1e-5)
                    and punto_dentro_bvh(obtener_bvh(i), Vector((float(cb[0]), float(cb[1]), float(cb[2]))))
                )
                if not a_en_b and not b_en_a:
                    continue
                contencion_total = True
                if a_en_b:
                    pts_ab, prof_ab, pto_ab = profundidad_en_bvh(obtener_q(i), obtener_bvh(j), bmins[j], bmaxs[j])
                else:
                    pts_ba, prof_ba, pto_ba = profundidad_en_bvh(obtener_q(j), obtener_bvh(i), bmins[i], bmaxs[i])
            else:
                continue
        else:
            ta_ov = sorted({ia for ia, _ in ov})
            tb_ov = sorted({ib for _, ib in ov})
            if pb["cerrada"]:
                extra_a = muestras_triangulos_cruce(obtener_v(i), pa["F"], ta_ov)
                pts_ab, prof_ab, pto_ab = profundidad_en_bvh(obtener_q(i), obtener_bvh(j), bmins[j], bmaxs[j], extra_a)
            if pa["cerrada"]:
                extra_b = muestras_triangulos_cruce(obtener_v(j), pb["F"], tb_ov)
                pts_ba, prof_ba, pto_ba = profundidad_en_bvh(obtener_q(j), obtener_bvh(i), bmins[i], bmaxs[i], extra_b)

        if prof_ab >= prof_ba and prof_ab > 0.0:
            prof_m, pts_in, donde = prof_ab, pts_ab, pto_ab
            direccion = "contenido_a_en_b" if contencion_total else "a_en_b"
        elif prof_ba > 0.0:
            prof_m, pts_in, donde = prof_ba, pts_ba, pto_ba
            direccion = "contenido_b_en_a" if contencion_total else "b_en_a"
        elif pa["cerrada"] and pb["cerrada"]:
            # 0 puntos muestreados interiores pese a cruce de triangulos: evidencia limitada (no afirmar <0.5 mm)
            evidencia_limitada = True
            prof_m = 0.0
            pts_in = 0
            direccion = "roce_evidencia_limitada"
            donde = None
        else:
            prof_m = max(
                profundidad_mallas_abiertas(obtener_v(i), pa["F"], obtener_v(j), pb["F"], bmins[j], bmaxs[j], ov),
                profundidad_mallas_abiertas(obtener_v(j), pb["F"], obtener_v(i), pa["F"], bmins[i], bmaxs[i], [(b_, a_) for a_, b_ in ov]),
            )
            pts_in = 0
            direccion = "malla_abierta"
            donde = None

        prof_mm = round(prof_m * 1000.0, 2)
        clave_par = tuple(sorted((pa["nombre"], pb["nombre"])))
        prof_rep_mm = (pares_reposo or {}).get(clave_par)
        relacion = None

        if pares_reposo is None:
            es_nuevo = True
            delta_mm = prof_mm
            categoria = "reposo"
            nivel, severidad = clasificar_nivel_contacto(
                prof_mm, umbral_mm, contencion=contencion_total, evidencia_limitada=evidencia_limitada
            )
        else:
            es_nuevo = (prof_rep_mm is None) or (prof_mm > prof_rep_mm + 2.0) or contencion_total
            delta_mm = round(max(0.0, prof_mm - (prof_rep_mm or 0.0)), 2)

            if clave_par in tele_map:
                trec = tele_map[clave_par]
                relacion = {"tipo": "telescopico", "estado": trec["estado"], "violaciones": trec["violaciones"]}
                if trec["estado"] == "PASS":
                    categoria = "telescopico_permitido"
                    nivel, severidad = "contacto_permitido", "INFO"
                    es_nuevo = False
                else:
                    categoria = "penetracion"
                    nivel, severidad = "colision_estructural", "CRITICAL"
                    es_nuevo = True
            elif clave_par in ag_map:
                arec = ag_map[clave_par]
                max_pen_ag = float(arec.get("max_penetracion_agarre_mm", 20.0))
                pen_excesiva = contencion_total or (prof_mm > max_pen_ag)
                viol_ag = list(arec.get("violaciones") or [])
                if pen_excesiva:
                    viol_ag.append(f"penetracion_agarre_excesiva ({prof_mm:.1f} mm > {max_pen_ag:.1f} mm)")
                relacion = {"tipo": "agarre_declarado", "estado": "FAIL" if pen_excesiva else arec["estado"], "violaciones": viol_ag}
                if arec["estado"] == "PASS" and not pen_excesiva:
                    categoria = "agarre"
                    nivel, severidad = "contacto_permitido", "INFO"
                else:
                    categoria = "penetracion"
                    nivel, severidad = "colision_estructural", "CRITICAL"
            elif not es_nuevo:
                categoria = "reposo"
                nivel, severidad = "contacto_permitido", "INFO"
            else:
                # Condicion #3: NUNCA reclasificar choques por subcadena en el nombre del objeto o hueso.
                # Un contacto de agarre solo se autoriza mediante `agarres_declarados` validado geometricamente.
                categoria = "penetracion"
                nivel, severidad = clasificar_nivel_contacto(
                    prof_mm, umbral_mm, contencion=contencion_total, evidencia_limitada=evidencia_limitada
                )

        resultados.append({
            "pieza_a": pa["nombre"],
            "hueso_a": pa["hueso"],
            "pieza_b": pb["nombre"],
            "hueso_b": pb["hueso"],
            "triangulos_cruce": len(ov),
            "puntos_dentro": int(pts_in),
            "contencion_total": contencion_total,
            "evidencia_limitada": evidencia_limitada,
            "profundidad_mm": prof_mm,
            "profundidad_cm": round(prof_m * 100.0, 2),
            "profundidad_reposo_mm": round(prof_rep_mm, 2) if prof_rep_mm is not None else 0.0,
            "delta_vs_reposo_mm": delta_mm,
            "es_nuevo": es_nuevo,
            "categoria": categoria,
            "nivel_contacto": nivel,
            "severidad": severidad,
            "relacion": relacion,
            "direccion": direccion,
            "punto_max_m": donde,
        })

    resultados.sort(key=lambda r: (-r["profundidad_mm"], -r["triangulos_cruce"], r["pieza_a"], r["pieza_b"]))
    return resultados


def orden_topologico_huesos(arm) -> list[str]:
    orden = []
    visitados = set()

    def visitar(b):
        if b.name in visitados:
            return
        if b.parent is not None:
            visitar(b.parent)
        visitados.add(b.name)
        orden.append(b.name)

    for b in arm.data.bones:
        visitar(b)
    return orden


def reiniciar_pose(arm):
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)


def aplicar_pose(arm, orden_huesos: list[str], pose_spec: dict):
    """Aplica una pose dada como `matrices_mundo` (4x4 por hueso) y/o `rotaciones_deg`/`giros`/`traslaciones_m`."""
    reiniciar_pose(arm)
    arm_inv = arm.matrix_world.inverted()

    matrices_mundo = pose_spec.get("matrices_mundo")
    if matrices_mundo:
        w_arm = {}
        for nombre in orden_huesos:
            b = arm.data.bones[nombre]
            pb = arm.pose.bones[nombre]
            if nombre in matrices_mundo:
                m_w = Matrix(matrices_mundo[nombre])
                w_target = arm_inv @ m_w
                w_arm[nombre] = w_target
                if b.parent is None:
                    pb.matrix_basis = b.matrix_local.inverted() @ w_target
                else:
                    p_rest = b.parent.matrix_local
                    p_pose = w_arm[b.parent.name]
                    pb.matrix_basis = b.matrix_local.inverted() @ p_rest @ p_pose.inverted() @ w_target
            else:
                if b.parent is None:
                    w_arm[nombre] = b.matrix_local.copy()
                else:
                    p_rest = b.parent.matrix_local
                    p_pose = w_arm[b.parent.name]
                    w_arm[nombre] = p_pose @ p_rest.inverted() @ b.matrix_local

    rots = pose_spec.get("rotaciones_deg") or pose_spec.get("giros") or {}
    tras = pose_spec.get("traslaciones_m") or {}
    for nombre in orden_huesos:
        if nombre not in rots and nombre not in tras:
            continue
        pb = arm.pose.bones.get(nombre)
        if pb is None:
            continue
        m = pb.matrix_basis.copy()
        if nombre in tras:
            t = tras[nombre]
            m = Matrix.Translation((float(t[0]), float(t[1]), float(t[2]))) @ m
        if nombre in rots:
            r = rots[nombre]
            e = Euler((math.radians(float(r[0])), math.radians(float(r[1])), math.radians(float(r[2]))), "XYZ")
            m = m @ e.to_matrix().to_4x4()
        pb.matrix_basis = m

    bpy.context.view_layer.update()


def matrices_actuales(piezas: list[dict]) -> dict[str, np.ndarray]:
    return {p["nombre"]: matriz_a_np(p["obj"].matrix_world) for p in piezas}


def calcular_holgura_minima(
    piezas: list[dict],
    indices_a: list[int],
    indices_b: list[int],
    matrices_np: dict[str, np.ndarray],
    bvhs_b: dict[int, BVHTree],
    pares_reposo: dict[tuple[str, str], float],
    max_dist_m: float = 0.25,
):
    bmins = {}
    bmaxs = {}
    for idx in set(indices_a) | set(indices_b):
        c = transformar_puntos(matrices_np[piezas[idx]["nombre"]], piezas[idx]["esquinas"])
        bmins[idx] = c.min(axis=0)
        bmaxs[idx] = c.max(axis=0)

    mejor_d = float("inf")
    mejor_par = None
    pares_cand = []
    for ia in indices_a:
        na = piezas[ia]["nombre"]
        for ib in indices_b:
            nb = piezas[ib]["nombre"]
            if tuple(sorted((na, nb))) in pares_reposo:
                continue
            gap = np.maximum(0.0, np.maximum(bmins[ia] - bmaxs[ib], bmins[ib] - bmaxs[ia]))
            d_box = float(np.linalg.norm(gap))
            if d_box <= max_dist_m:
                pares_cand.append((d_box, ia, ib))

    pares_cand.sort(key=lambda x: x[0])
    v_cache = {}

    def verts_w(idx: int) -> np.ndarray:
        if idx not in v_cache:
            v_cache[idx] = transformar_puntos(matrices_np[piezas[idx]["nombre"]], piezas[idx]["V"])
        return v_cache[idx]

    for d_box, ia, ib in pares_cand:
        if d_box >= mejor_d:
            break
        bvh_b = bvhs_b[ib]
        Va = verts_w(ia)
        step = max(1, len(Va) // 120)
        for row in Va[::step]:
            _loc, _nrm, _idx, dist = bvh_b.find_nearest(Vector((float(row[0]), float(row[1]), float(row[2]))), mejor_d)
            if dist is not None and dist < mejor_d:
                mejor_d = float(dist)
                mejor_par = (piezas[ia]["nombre"], piezas[ib]["nombre"])
                if mejor_d <= 1e-4:
                    return 0.0, list(mejor_par)

    if mejor_par is None:
        return None, None
    return round(mejor_d * 1000.0, 2), list(mejor_par)


def limites_rotacion_hueso(arm, nombre_hueso: str, angulo_max: float, respetar_limites: bool) -> dict[str, tuple[float, float]]:
    rangos = {e: (-angulo_max, angulo_max) for e in ("X", "Y", "Z")}
    if not respetar_limites:
        return rangos
    pb = arm.pose.bones.get(nombre_hueso)
    if pb is None:
        return rangos
    for c in pb.constraints:
        if c.type == "LIMIT_ROTATION" and not c.mute:
            for e in ("x", "y", "z"):
                if getattr(c, f"use_limit_{e}", False):
                    lo = max(-angulo_max, math.degrees(getattr(c, f"min_{e}")))
                    hi = min(angulo_max, math.degrees(getattr(c, f"max_{e}")))
                    E = e.upper()
                    cur_lo, cur_hi = rangos[E]
                    rangos[E] = (max(cur_lo, lo), min(cur_hi, hi))
    return rangos


def construir_muestras_angulares(limite_abs: float, paso_deg: float) -> list[float]:
    """Devuelve angulos positivos hasta `limite_abs`, garantizando incluir exactamente el extremo final."""
    if limite_abs <= 1e-6:
        return []
    angulos = []
    ang = paso_deg
    while ang < limite_abs - 1e-6:
        angulos.append(ang)
        ang += paso_deg
    angulos.append(limite_abs)
    return angulos


def barrido_articulaciones(
    arm,
    piezas: list[dict],
    matrices_reposo: dict[str, np.ndarray],
    pares_reposo: dict[tuple[str, str], float],
    huesos_agarre: set[str],
    *,
    angulo_max: float = 90.0,
    paso_deg: float = 15.0,
    umbral_atasco_mm: float = 2.0,
    ignorar_huesos: set[str] | None = None,
    respetar_limites: bool = True,
):
    """Barre cada articulacion en X/Y/Z con exclusion explicita de accesorios, limites reales y extremo exacto."""
    if not math.isfinite(paso_deg) or paso_deg <= 0.0:
        raise ValueError(f"--paso-deg debe ser finito y positivo (recibido: {paso_deg}).")
    if not math.isfinite(angulo_max) or angulo_max <= 0.0:
        raise ValueError(f"--angulo debe ser finito y positivo (recibido: {angulo_max}).")

    hijos_hueso = defaultdict(list)
    for b in arm.data.bones:
        if b.parent is not None:
            hijos_hueso[b.parent.name].append(b.name)

    def subarbol_huesos(raiz: str) -> set[str]:
        res, pila = set(), [raiz]
        while pila:
            x = pila.pop()
            res.add(x)
            pila.extend(hijos_hueso.get(x, []))
        return res

    excluidos_total = set()
    for h_ex in (ignorar_huesos or set()):
        if h_ex in arm.data.bones:
            excluidos_total |= subarbol_huesos(h_ex)
        else:
            excluidos_total.add(h_ex)

    bvhs_reposo = {i: bvh_desde_mundo(p, matrices_reposo[p["nombre"]]) for i, p in enumerate(piezas)}
    arm_w = arm.matrix_world.copy()
    incertidumbre_deg = round(paso_deg / 8.0, 3)

    informe_arts = []
    peor_global = None

    for b in arm.data.bones:
        if b.parent is None or b.name in excluidos_total:
            continue
        sub = subarbol_huesos(b.name) - excluidos_total
        idx_hijos = [i for i, p in enumerate(piezas) if p["hueso"] in sub]
        idx_otros = [i for i, p in enumerate(piezas) if p["hueso"] not in sub and p["hueso"] not in excluidos_total]
        if not idx_hijos or not idx_otros:
            continue

        holg_mm, par_cercano = calcular_holgura_minima(
            piezas, idx_hijos, idx_otros, matrices_reposo, bvhs_reposo, pares_reposo
        )
        rangos_eje = limites_rotacion_hueso(arm, b.name, angulo_max, respetar_limites)

        B_world = arm_w @ b.matrix_local
        B_inv = B_world.inverted()
        set_hijos = set(idx_hijos)
        set_otros = set(idx_otros)
        cache_otros = {piezas[i]["nombre"]: bvhs_reposo[i] for i in idx_otros}

        def probar_angulo(eje: str, deg: float):
            R = Matrix.Rotation(math.radians(deg), 4, eje)
            delta = matriz_a_np(B_world @ R @ B_inv)
            mats = dict(matrices_reposo)
            for idx in idx_hijos:
                nom = piezas[idx]["nombre"]
                mats[nom] = delta @ matrices_reposo[nom]
            cruces = medir_cruces_estado(
                piezas,
                mats,
                pares_reposo=pares_reposo,
                huesos_agarre=huesos_agarre,
                umbral_mm=umbral_atasco_mm,
                excluir_mismo_hueso=True,
                ignorar_actuadores=False,
                bvh_cache_estatico=cache_otros,
                solo_subset_a=set_hijos,
                solo_subset_b=set_otros,
            )
            reales = [c for c in cruces if c["categoria"] == "penetracion" and (c["profundidad_mm"] >= umbral_atasco_mm or c["contencion_total"])]
            return reales[0] if reales else None

        ejes_res = {}
        mejor_atasco_art = None
        for eje in ("X", "Y", "Z"):
            r_lo, r_hi = rangos_eje[eje]
            res_eje = {
                "rango_solicitado_deg": [-angulo_max, angulo_max],
                "rango_probado_deg": [round(r_lo, 2), round(r_hi, 2)],
            }
            for signo, clave_dir, lim_abs in ((1, "pos", max(0.0, r_hi)), (-1, "neg", max(0.0, -r_lo))):
                atasco = None
                ultimo_libre = 0.0
                muestras = construir_muestras_angulares(lim_abs, paso_deg)
                for ang in muestras:
                    cruce = probar_angulo(eje, signo * ang)
                    if cruce is not None:
                        lo, hi = ultimo_libre, ang
                        peor_cruce = cruce
                        for _ in range(3):
                            mid = 0.5 * (lo + hi)
                            cm = probar_angulo(eje, signo * mid)
                            if cm is not None:
                                hi = mid
                                peor_cruce = cm
                            else:
                                lo = mid
                        en_sub_a = peor_cruce["hueso_a"] in sub
                        atasco = {
                            "angulo_deg": round(signo * hi, 2),
                            "angulo_abs_deg": round(hi, 2),
                            "libre_hasta_deg": round(signo * lo, 2),
                            "incertidumbre_deg": round((hi - lo) * 0.5, 3),
                            "pieza_hija": peor_cruce["pieza_a"] if en_sub_a else peor_cruce["pieza_b"],
                            "pieza_otra": peor_cruce["pieza_b"] if en_sub_a else peor_cruce["pieza_a"],
                            "profundidad_mm": peor_cruce["profundidad_mm"],
                        }
                        break
                    ultimo_libre = ang
                res_eje[f"libre_{clave_dir}_deg"] = (
                    round(signo * abs(atasco["libre_hasta_deg"]), 2) if atasco is not None else round(signo * lim_abs, 2)
                )
                res_eje[f"atasco_{clave_dir}"] = atasco
                if atasco is not None:
                    cand = (atasco["angulo_abs_deg"], eje, atasco)
                    if mejor_atasco_art is None or cand[0] < mejor_atasco_art[0]:
                        mejor_atasco_art = cand
            ejes_res[eje] = res_eje

        entrada = {
            "hueso": b.name,
            "padre": b.parent.name,
            "piezas_subarbol": len(idx_hijos),
            "holgura_reposo_mm": holg_mm,
            "par_mas_cercano_reposo": par_cercano,
            "primer_atasco_deg": mejor_atasco_art[0] if mejor_atasco_art else None,
            "primer_atasco_eje": mejor_atasco_art[1] if mejor_atasco_art else None,
            "primer_atasco_detalle": mejor_atasco_art[2] if mejor_atasco_art else None,
            "ejes": ejes_res,
        }
        informe_arts.append(entrada)
        if mejor_atasco_art is not None:
            if peor_global is None or mejor_atasco_art[0] < peor_global["angulo_abs_deg"]:
                peor_global = {"hueso": b.name, "eje": mejor_atasco_art[1], **mejor_atasco_art[2]}

    informe_arts.sort(key=lambda x: (x["primer_atasco_deg"] if x["primer_atasco_deg"] is not None else 999.0, x["hueso"]))
    return {
        "angulo_max_deg": angulo_max,
        "paso_deg": paso_deg,
        "incertidumbre_max_deg": incertidumbre_deg,
        "extremo_evaluado": True,
        "respeto_limites_rig": respetar_limites,
        "huesos_excluidos": sorted(excluidos_total),
        "umbral_atasco_mm": umbral_atasco_mm,
        "articulaciones_evaluadas": len(informe_arts),
        "articulacion_mas_restrictiva": peor_global,
        "articulaciones": informe_arts,
    }


def detectar_hueso_pelvis(arm, piezas: list[dict], explicito: str | None = None) -> str:
    if explicito and explicito in arm.data.bones:
        return explicito
    for clave in ("pelvis", "cadera", "hips", "hip_root"):
        for b in arm.data.bones:
            if clave in b.name.lower():
                return b.name
    for b in arm.data.bones:
        if b.parent is not None and b.parent.parent is None:
            return b.name
    return arm.data.bones[0].name


def estimar_masas_por_volumen(arm, piezas: list[dict], matrices_reposo: dict[str, np.ndarray]):
    por_hueso = defaultdict(list)
    for p in piezas:
        if p["hueso"] in arm.data.bones:
            por_hueso[p["hueso"]].append(p)
    arm_w = arm.matrix_world
    cuerpos = []
    vol_total = sum(p["volumen_m3"] for lista in por_hueso.values() for p in lista) or 1.0
    for hname, lista in por_hueso.items():
        b_world_inv = matriz_a_np((arm_w @ arm.data.bones[hname].matrix_local).inverted())
        vol_h = sum(p["volumen_m3"] for p in lista)
        if vol_h <= 0:
            continue
        com_w = sum(p["volumen_m3"] * transformar_puntos(matrices_reposo[p["nombre"]], p["centro_local"][None, :])[0] for p in lista) / vol_h
        com_l = transformar_puntos(b_world_inv, com_w[None, :])[0]
        cuerpos.append({
            "nombre": hname, "hueso": hname,
            "masa_kg": round(100.0 * vol_h / vol_total, 4),
            "com_local": [float(com_l[0]), float(com_l[1]), float(com_l[2])],
        })
    return cuerpos


def evaluar_ciclo(
    arm,
    orden_huesos: list[str],
    piezas: list[dict],
    piezas_por_nombre: dict[str, dict],
    matrices_reposo: dict[str, np.ndarray],
    pares_reposo: dict[tuple[str, str], float],
    ciclo_spec: dict,
    huesos_agarre: set[str],
    hueso_pelvis_cli: str | None = None,
    *,
    umbral_mm: float = 5.0,
    suelo_z: float = 0.0,
):
    """Evalua un ciclo multi-cuadro: cobertura completa en <=60 cuadros y suelo sobre vertices reales."""
    fotogramas = ciclo_spec.get("fotogramas") or []
    if len(fotogramas) < 2:
        raise ValueError("El JSON de --ciclo necesita al menos 2 fotogramas.")

    hueso_pelvis = detectar_hueso_pelvis(arm, piezas, hueso_pelvis_cli or ciclo_spec.get("hueso_pelvis"))
    masas = ciclo_spec.get("masas")
    fuente_masas = "declaradas_json"
    if not masas:
        masas = estimar_masas_por_volumen(arm, piezas, matrices_reposo)
        fuente_masas = "estimadas_por_volumen_mallas"

    pel_pts = []
    com_pts = []
    z_min_global = float("inf")
    peor_cruce_ciclo = None
    cruces_por_muestra = []

    n = len(fotogramas)
    # Cobertura exhaustiva para clips cortos (<= 60 cuadros); paso controlado y declarado en clips largos
    paso_cruces = 1 if n <= 60 else max(1, n // 40)
    agarre_ciclo = set(huesos_agarre) | set(ciclo_spec.get("huesos_agarre_excluir") or [])
    pares_tele_spec = ciclo_spec.get("pares_telescopicos") or []
    agarres_decl_spec = ciclo_spec.get("agarres_declarados") or []
    cuadros_omitidos = []
    fallos_relaciones_ciclo = []
    unknown_relaciones_ciclo = []

    for idx, frame in enumerate(fotogramas):
        aplicar_pose(arm, orden_huesos, frame)
        arm_w = arm.matrix_world
        pb_pel = arm.pose.bones[hueso_pelvis]
        p_pos = (arm_w @ pb_pel.matrix).translation
        pel_pts.append([float(p_pos.x), float(p_pos.y), float(p_pos.z)])

        s = np.zeros(3, dtype=np.float64)
        mt = 0.0
        for c in masas:
            h = c["hueso"]
            if h not in arm.pose.bones:
                continue
            m_kg = float(c["masa_kg"])
            cl = Vector(c["com_local"])
            pw = (arm_w @ arm.pose.bones[h].matrix) @ cl
            s += m_kg * np.array([pw.x, pw.y, pw.z], dtype=np.float64)
            mt += m_kg
        com_pts.append((s / mt).tolist() if mt > 0 else pel_pts[-1])

        mats = matrices_actuales(piezas)
        # Suelo calculado sobre vertices reales transformados (no esquinas AABB rotadas)
        for p in piezas:
            vw = transformar_puntos(mats[p["nombre"]], p["V"])
            zm = float(vw[:, 2].min())
            if zm < z_min_global:
                z_min_global = zm

        if idx % paso_cruces == 0 or idx == n - 1:
            tele_map, tele_inf = evaluar_pares_telescopicos(piezas_por_nombre, matrices_reposo, mats, pares_tele_spec)
            ag_map, ag_inf = evaluar_agarres_declarados(piezas_por_nombre, mats, agarres_decl_spec)
            for ti in tele_inf:
                if ti.get("estado") == "FAIL":
                    fallos_relaciones_ciclo.append({"fotograma": idx, "tipo": "telescopico", **ti})
                elif ti.get("estado") == "UNKNOWN":
                    unknown_relaciones_ciclo.append({"fotograma": idx, "tipo": "telescopico", **ti})
            for ai in ag_inf:
                if ai.get("estado") == "FAIL":
                    fallos_relaciones_ciclo.append({"fotograma": idx, "tipo": "agarre", **ai})
                elif ai.get("estado") == "UNKNOWN":
                    unknown_relaciones_ciclo.append({"fotograma": idx, "tipo": "agarre", **ai})
            cruces = medir_cruces_estado(
                piezas, mats, pares_reposo=pares_reposo, huesos_agarre=agarre_ciclo,
                pares_telescopicos_eval=tele_map, pares_agarre_eval=ag_map, umbral_mm=umbral_mm,
            )
            reales = [c for c in cruces if c["categoria"] == "penetracion"]
            max_mm = reales[0]["profundidad_mm"] if reales else 0.0
            cruces_por_muestra.append({
                "fotograma": idx,
                "pares_penetracion": len(reales),
                "max_profundidad_mm": max_mm,
                "peor_par": [reales[0]["pieza_a"], reales[0]["pieza_b"]] if reales else None,
            })
            if reales and (peor_cruce_ciclo is None or reales[0]["profundidad_mm"] > peor_cruce_ciclo["profundidad_mm"]):
                peor_cruce_ciclo = {"fotograma": idx, **reales[0]}
        else:
            cuadros_omitidos.append(idx)

    pel = np.array(pel_pts, dtype=np.float64)
    com = np.array(com_pts, dtype=np.float64)
    inicio = n // 3 if n >= 9 else 0

    return {
        "etiqueta": ciclo_spec.get("etiqueta") or ciclo_spec.get("clip") or "ciclo",
        "fps": float(ciclo_spec.get("fps") or 24.0),
        "fotogramas": n,
        "ventana_estable_desde": inicio,
        "hueso_pelvis": hueso_pelvis,
        "fuente_masas": fuente_masas,
        "masa_total_kg": round(sum(float(c["masa_kg"]) for c in masas), 2),
        "pelvis_vertical_cm": round(float(np.ptp(pel[inicio:, 2]) * 100.0), 2),
        "pelvis_vertical_total_cm": round(float(np.ptp(pel[:, 2]) * 100.0), 2),
        "pelvis_lateral_cm": round(float(np.ptp(pel[inicio:, 0]) * 100.0), 2),
        "pelvis_z_rango_m": [round(float(pel[inicio:, 2].min()), 4), round(float(pel[inicio:, 2].max()), 4)],
        "com_vertical_cm": round(float(np.ptp(com[inicio:, 2]) * 100.0), 2),
        "com_vertical_total_cm": round(float(np.ptp(com[:, 2]) * 100.0), 2),
        "com_lateral_cm": round(float(np.ptp(com[inicio:, 0]) * 100.0), 2),
        "suelo_referencia_z_m": suelo_z,
        "suelo_min_z_cm": round((z_min_global - suelo_z) * 100.0, 2),
        "penetracion_suelo_cm": round(max(0.0, suelo_z - z_min_global) * 100.0, 2),
        "cuadros_muestreados_cruces": len(cruces_por_muestra),
        "cobertura": {
            "cuadros_totales": n,
            "cuadros_evaluados": len(cruces_por_muestra),
            "cuadros_omitidos": len(cuadros_omitidos),
            "indices_omitidos": cuadros_omitidos[:30],
        },
        "max_penetracion_ciclo_mm": peor_cruce_ciclo["profundidad_mm"] if peor_cruce_ciclo else 0.0,
        "peor_cruce_ciclo": peor_cruce_ciclo,
        "fallos_relaciones": fallos_relaciones_ciclo[:30],
        "unknown_relaciones": unknown_relaciones_ciclo[:30],
        "muestras_cruces": cruces_por_muestra,
    }


def main():
    t_ini = time.perf_counter()
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("salida", type=Path)
    parser.add_argument("--poses", type=Path)
    parser.add_argument("--ciclo", type=Path)
    parser.add_argument("--barrido", action="store_true")
    parser.add_argument("--angulo", type=float, default=90.0)
    parser.add_argument("--paso-deg", type=float, default=15.0)
    parser.add_argument("--umbral-mm", type=float, default=5.0)
    parser.add_argument("--umbral-atasco-mm", type=float, default=2.0)
    parser.add_argument("--hueso-pelvis", type=str, default=None)
    parser.add_argument("--ignorar-hueso", action="append", default=[], help="hueso/accesorio a excluir del barrido")
    parser.add_argument("--ignorar-limites", action="store_true", help="ignora restricciones LIMIT_ROTATION en barrido")
    parser.add_argument("--suelo-z", type=float, default=0.0, help="cota Z del plano de suelo de referencia (m)")
    parser.add_argument("--armadura", type=str, default=None, help="nombre de armadura si hay varias en escena")
    args = parser.parse_args(argv)

    args.salida.mkdir(parents=True, exist_ok=True)
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()

    armaduras = [o for o in bpy.data.objects if o.type == "ARMATURE" and not esta_oculto(o)]
    if args.armadura:
        arm = next((o for o in armaduras if o.name == args.armadura), None)
    else:
        arm = armaduras[0] if armaduras else None
    if arm is None:
        raise ValueError(
            f"No se encontro la armadura visible solicitada ({args.armadura or 'ninguna'}). "
            "El modo rigido requiere una armadura con piezas emparentadas a huesos o pesos rigidos."
        )

    orden_huesos = orden_topologico_huesos(arm)
    reiniciar_pose(arm)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()

    piezas = []
    ocultas = 0
    sin_hueso = []
    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        if obj.type != "MESH":
            continue
        if esta_oculto(obj):
            ocultas += 1
            continue
        hueso = hueso_de_objeto(obj, arm)
        if hueso is None:
            sin_hueso.append(obj.name)
            continue
        datos = extraer_malla_local(obj, depsgraph)
        if datos is None:
            continue
        datos["hueso"] = hueso
        piezas.append(datos)

    if not piezas:
        raise ValueError(
            f"La armadura '{arm.name}' no controla ninguna malla rigida visible "
            f"(se hallaron {len(sin_hueso)} mallas sin hueso y {ocultas} ocultas/archivadas)."
        )

    piezas_por_nombre = {p["nombre"]: p for p in piezas}
    t_rep = time.perf_counter()
    mats_reposo = matrices_actuales(piezas)
    cruces_reposo = medir_cruces_estado(piezas, mats_reposo, pares_reposo=None, umbral_mm=args.umbral_mm)
    pares_reposo = {
        tuple(sorted((c["pieza_a"], c["pieza_b"]))): c["profundidad_mm"]
        for c in cruces_reposo
    }
    dt_reposo = round(time.perf_counter() - t_rep, 3)

    huesos_agarre_global = set()
    pares_tele_global: list[dict] = []
    agarres_decl_global: list[dict] = []
    poses_out = []
    hallazgos = []
    t_poses = 0.0

    if args.poses is not None:
        t0 = time.perf_counter()
        spec_poses = json.loads(args.poses.read_text(encoding="utf-8"))
        if isinstance(spec_poses, dict):
            huesos_agarre_global |= set(spec_poses.get("huesos_agarre_excluir") or [])
            pares_tele_global = list(spec_poses.get("pares_telescopicos") or [])
            agarres_decl_global = list(spec_poses.get("agarres_declarados") or [])
            lista_poses = spec_poses.get("poses") or []
        elif isinstance(spec_poses, list):
            lista_poses = spec_poses
        else:
            raise ValueError("El JSON de --poses debe ser un objeto con clave 'poses' o una lista de poses.")

        for p in lista_poses:
            tp0 = time.perf_counter()
            aplicar_pose(arm, orden_huesos, p)
            mats = matrices_actuales(piezas)
            agarre_p = set(huesos_agarre_global) | set(p.get("huesos_agarre_excluir") or [])
            tele_spec_p = list(pares_tele_global) + list(p.get("pares_telescopicos") or [])
            ag_decl_p = list(agarres_decl_global) + list(p.get("agarres_declarados") or [])

            tele_map, tele_inf = evaluar_pares_telescopicos(piezas_por_nombre, mats_reposo, mats, tele_spec_p)
            ag_map, ag_inf = evaluar_agarres_declarados(piezas_por_nombre, mats, ag_decl_p)

            cruces = medir_cruces_estado(
                piezas, mats, pares_reposo=pares_reposo, huesos_agarre=agarre_p,
                pares_telescopicos_eval=tele_map, pares_agarre_eval=ag_map, umbral_mm=args.umbral_mm,
            )
            penetraciones = [c for c in cruces if c["categoria"] == "penetracion"]
            agarres = [c for c in cruces if c["categoria"] == "agarre"]
            telescopicos_ok = [c for c in cruces if c["categoria"] == "telescopico_permitido"]
            en_reposo = [c for c in cruces if c["categoria"] == "reposo"]

            # Fallos e inconclusos explicitos de pistones telescopicos y agarres (incluso si ya solapaban o faltan piezas!)
            tele_fallos = [t for t in tele_inf if t.get("estado") == "FAIL"]
            tele_unknowns = [t for t in tele_inf if t.get("estado") == "UNKNOWN"]
            ag_fallos = [a for a in ag_inf if a.get("estado") == "FAIL"]
            ag_unknowns = [a for a in ag_inf if a.get("estado") == "UNKNOWN"]

            max_mm = penetraciones[0]["profundidad_mm"] if penetraciones else 0.0
            tiene_contencion = any(c.get("contencion_total") for c in penetraciones)
            falla_pen = (max_mm >= args.umbral_mm) or tiene_contencion
            falla_pose = falla_pen or bool(tele_fallos) or bool(ag_fallos)
            unknown_pose = (not falla_pose) and (bool(tele_unknowns) or bool(ag_unknowns))
            aviso_pose = (not falla_pose) and (not unknown_pose) and any(c["severidad"] == "WARNING" for c in penetraciones)
            estado_pose = "FAIL" if falla_pose else ("UNKNOWN" if unknown_pose else ("WARNING" if aviso_pose else "PASS"))
            veredicto_pose = "PASS" if estado_pose in ("PASS", "WARNING") else "FALLA"

            for tf in tele_fallos:
                if any("angular" in v for v in tf["violaciones"]):
                    med_t, uni_t, lim_t = tf["desalineacion_deg"], "deg", tf["tol_angular_deg"]
                elif any("radial" in v for v in tf["violaciones"]):
                    med_t, uni_t, lim_t = tf["desvio_radial_mm"], "mm", tf["holgura_radial_max_mm"]
                else:
                    med_t, uni_t, lim_t = tf["carrera_mm"], "mm", tf["carrera_limites_mm"]
                hallazgos.append({
                    "id": f"piston:{p['nombre']}:{tf['camisa']}:{tf['vastago']}",
                    "obligatorio": True, "estado": "FAIL", "severidad": "CRITICAL",
                    "categoria": "mecanismo_telescopico",
                    "medida": med_t, "unidad": uni_t, "limite": lim_t,
                    "fuente": "rigido_blender.evaluar_pares_telescopicos",
                    "cobertura": "completa",
                    "evidencia": tf,
                })
            for tu in tele_unknowns:
                hallazgos.append({
                    "id": f"piston_incompleto:{p['nombre']}:{tu.get('camisa')}:{tu.get('vastago')}",
                    "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
                    "categoria": "relacion_telescopica_incompleta",
                    "medida": None, "unidad": None, "limite": None,
                    "fuente": "rigido_blender.evaluar_pares_telescopicos",
                    "cobertura": "incompleta",
                    "evidencia": tu,
                })
            for af in ag_fallos:
                hallazgos.append({
                    "id": f"agarre:{p['nombre']}:{af['nombre']}",
                    "obligatorio": True, "estado": "FAIL", "severidad": "CRITICAL",
                    "categoria": "agarre_mano",
                    "medida": af["dist_palma_mm"], "unidad": "mm", "limite": af.get("max_dist_palma_mm", 65.0),
                    "fuente": "rigido_blender.evaluar_agarres_declarados",
                    "cobertura": "completa",
                    "evidencia": af,
                })
            for au in ag_unknowns:
                hallazgos.append({
                    "id": f"agarre_incompleto:{p['nombre']}:{au.get('nombre')}",
                    "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
                    "categoria": "relacion_agarre_incompleta",
                    "medida": None, "unidad": None, "limite": None,
                    "fuente": "rigido_blender.evaluar_agarres_declarados",
                    "cobertura": "incompleta",
                    "evidencia": au,
                })
            if falla_pen and penetraciones:
                peor = penetraciones[0]
                hallazgos.append({
                    "id": f"cruce:{p['nombre']}:{peor['pieza_a']}:{peor['pieza_b']}",
                    "obligatorio": True, "estado": "FAIL", "severidad": "CRITICAL",
                    "categoria": peor["nivel_contacto"],
                    "medida": peor["profundidad_mm"], "unidad": "mm", "limite": args.umbral_mm,
                    "fuente": "rigido_blender.medir_cruces_estado",
                    "cobertura": "completa" if not peor.get("evidencia_limitada") else "limitada",
                    "evidencia": peor,
                })
            elif aviso_pose and penetraciones:
                peor = penetraciones[0]
                hallazgos.append({
                    "id": f"roce:{p['nombre']}:{peor['pieza_a']}:{peor['pieza_b']}",
                    "obligatorio": False, "estado": "WARNING", "severidad": "WARNING",
                    "categoria": peor["nivel_contacto"],
                    "medida": peor["profundidad_mm"], "unidad": "mm", "limite": args.umbral_mm,
                    "fuente": "rigido_blender.medir_cruces_estado",
                    "cobertura": "limitada" if peor.get("evidencia_limitada") else "completa",
                    "evidencia": peor,
                })

            poses_out.append({
                "nombre": p["nombre"],
                "veredicto": veredicto_pose,
                "estado": estado_pose,
                "max_penetracion_mm": max_mm,
                "max_penetracion_cm": round(max_mm / 10.0, 2),
                "pares_penetracion": len(penetraciones),
                "pares_sobre_umbral": sum(1 for c in penetraciones if c["profundidad_mm"] >= args.umbral_mm or c.get("contencion_total")),
                "pares_agarre": len(agarres),
                "pares_telescopicos": len(telescopicos_ok),
                "pares_reposo_persistentes": len(en_reposo),
                "segundos": round(time.perf_counter() - tp0, 3),
                "penetraciones": penetraciones[:40],
                "agarres": agarres[:15],
                "evaluacion_telescopicos": tele_inf,
                "evaluacion_agarres": ag_inf,
            })
        reiniciar_pose(arm)
        bpy.context.view_layer.update()
        t_poses = round(time.perf_counter() - t0, 3)
        if len(poses_out) == 0:
            hallazgos.append({
                "id": "rigido:sin_poses_evaluadas",
                "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
                "categoria": "sin_poses_evaluadas",
                "medida": 0, "unidad": "poses", "limite": 1,
                "fuente": "rigido_blender",
                "cobertura": "vacia",
                "evidencia": "Se invoco --poses con una lista vacia (0 poses evaluadas); no puede emitir PASS.",
            })

    ciclo_out = None
    t_ciclo = 0.0
    if args.ciclo is not None:
        t0 = time.perf_counter()
        spec_ciclo = json.loads(args.ciclo.read_text(encoding="utf-8"))
        ciclo_out = evaluar_ciclo(
            arm, orden_huesos, piezas, piezas_por_nombre, mats_reposo, pares_reposo,
            spec_ciclo, huesos_agarre_global, args.hueso_pelvis,
            umbral_mm=args.umbral_mm, suelo_z=args.suelo_z,
        )
        if ciclo_out["max_penetracion_ciclo_mm"] >= args.umbral_mm:
            hallazgos.append({
                "id": f"ciclo_cruce:{ciclo_out['etiqueta']}",
                "obligatorio": True, "estado": "FAIL", "severidad": "CRITICAL",
                "categoria": "colision_ciclo",
                "medida": ciclo_out["max_penetracion_ciclo_mm"], "unidad": "mm", "limite": args.umbral_mm,
                "fuente": "rigido_blender.evaluar_ciclo",
                "cobertura": ciclo_out["cobertura"],
                "evidencia": ciclo_out["peor_cruce_ciclo"],
            })
        for fr in ciclo_out.get("fallos_relaciones", [])[:10]:
            hallazgos.append({
                "id": f"ciclo_relacion:{ciclo_out['etiqueta']}:f{fr['fotograma']}:{fr['tipo']}",
                "obligatorio": True, "estado": "FAIL", "severidad": "CRITICAL",
                "categoria": f"ciclo_{fr['tipo']}",
                "medida": fr.get("carrera_mm", fr.get("dist_palma_mm")),
                "unidad": "mm",
                "limite": fr.get("carrera_limites_mm", fr.get("max_dist_palma_mm")),
                "fuente": "rigido_blender.evaluar_ciclo",
                "cobertura": ciclo_out["cobertura"],
                "evidencia": fr,
            })
        for ur in ciclo_out.get("unknown_relaciones", [])[:10]:
            hallazgos.append({
                "id": f"ciclo_relacion_incompleta:{ciclo_out['etiqueta']}:f{ur['fotograma']}:{ur['tipo']}",
                "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
                "categoria": "relacion_ciclo_incompleta",
                "medida": None, "unidad": None, "limite": None,
                "fuente": "rigido_blender.evaluar_ciclo",
                "cobertura": ciclo_out["cobertura"],
                "evidencia": ur,
            })
        if ciclo_out["cobertura"]["cuadros_omitidos"] > 0:
            hallazgos.append({
                "id": f"ciclo_cobertura:{ciclo_out['etiqueta']}",
                "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
                "categoria": "muestreo_ciclo_incompleto",
                "medida": ciclo_out["cobertura"]["cuadros_evaluados"],
                "unidad": "cuadros",
                "limite": ciclo_out["cobertura"]["cuadros_totales"],
                "fuente": "rigido_blender.evaluar_ciclo",
                "cobertura": ciclo_out["cobertura"],
                "evidencia": f"Se evaluaron {ciclo_out['cobertura']['cuadros_evaluados']}/{ciclo_out['cobertura']['cuadros_totales']} cuadros; {ciclo_out['cobertura']['cuadros_omitidos']} omitidos.",
            })
        reiniciar_pose(arm)
        bpy.context.view_layer.update()
        t_ciclo = round(time.perf_counter() - t0, 3)

    barrido_out = None
    t_barrido = 0.0
    hacer_barrido = args.barrido or (args.poses is None and args.ciclo is None)
    if hacer_barrido:
        t0 = time.perf_counter()
        barrido_out = barrido_articulaciones(
            arm, piezas, mats_reposo, pares_reposo, huesos_agarre_global,
            angulo_max=args.angulo, paso_deg=args.paso_deg, umbral_atasco_mm=args.umbral_atasco_mm,
            ignorar_huesos=set(args.ignorar_hueso or []),
            respetar_limites=not args.ignorar_limites,
        )
        r_peor = barrido_out.get("articulacion_mas_restrictiva")
        if r_peor is not None:
            # Un atasco temprano (< 15 deg) en el rango del rig es un fallo real en modo barrido;
            # uno mas amplio se clasifica como WARNING para no ocultar restricciones.
            es_crit = r_peor["angulo_abs_deg"] < 15.0
            hallazgos.append({
                "id": f"barrido_atasco:{r_peor['hueso']}:{r_peor['eje']}",
                "obligatorio": es_crit and (args.poses is None and args.ciclo is None),
                "estado": "FAIL" if es_crit else "WARNING",
                "severidad": "CRITICAL" if es_crit else "WARNING",
                "categoria": "atasco_articular",
                "medida": r_peor["angulo_abs_deg"], "unidad": "deg", "limite": 15.0,
                "fuente": "rigido_blender.barrido_articulaciones",
                "cobertura": {"extremo_evaluado": True, "incertidumbre_deg": r_peor.get("incertidumbre_deg")},
                "evidencia": r_peor,
            })
        t_barrido = round(time.perf_counter() - t0, 3)

    tiene_fail = any(h["estado"] == "FAIL" for h in hallazgos)
    unknowns_ob = [h for h in hallazgos if h["estado"] == "UNKNOWN" and h.get("obligatorio", True)]
    tiene_unknown = bool(unknowns_ob)
    tiene_warn = any(h["estado"] == "WARNING" for h in hallazgos)
    estado_global = "FAIL" if tiene_fail else ("UNKNOWN" if tiene_unknown else ("WARNING" if tiene_warn else "PASS"))
    sev_max = "CRITICAL" if tiene_fail else ("WARNING" if (tiene_unknown or tiene_warn) else "INFO")
    motivo_unknown = unknowns_ob[0].get("categoria", "cobertura_insuficiente") if estado_global == "UNKNOWN" else None

    salida_json = {
        "version_esquema": "2.0",
        "estado": estado_global,
        "severidad_max": sev_max,
        "motivo_unknown": motivo_unknown,
        "hallazgos": hallazgos,
        "cobertura": {
            "armaduras_visibles": [o.name for o in armaduras],
            "armadura_evaluada": arm.name,
            "piezas_evaluadas": len(piezas),
            "piezas_abiertas": sum(1 for p in piezas if not p["cerrada"]),
            "huesos_excluidos_barrido": sorted(set(args.ignorar_hueso or [])),
        },
        "armadura": arm.name,
        "huesos": len(arm.data.bones),
        "piezas_rigidas": len(piezas),
        "piezas_cerradas": sum(1 for p in piezas if p["cerrada"]),
        "piezas_abiertas": sum(1 for p in piezas if not p["cerrada"]),
        "piezas_actuadores": sum(1 for p in piezas if p["es_actuador"]),
        "piezas_ocultas_ignoradas": ocultas,
        "piezas_sin_hueso_ignoradas": sin_hueso[:20],
        "umbral_mm": args.umbral_mm,
        "reposo": {
            "pares_contacto_inicial": len(pares_reposo),
            "contenciones_reposo": sum(1 for c in cruces_reposo if c.get("contencion_total")),
            "segundos": dt_reposo,
            "mayores_contactos_reposo": cruces_reposo[:10],
        },
        "poses": poses_out,
        "ciclo": ciclo_out,
        "barrido": barrido_out,
        "tiempos_s": {
            "reposo": dt_reposo,
            "poses": t_poses,
            "ciclo": t_ciclo,
            "barrido": t_barrido,
            "total_motor": round(time.perf_counter() - t_ini, 3),
        },
    }
    (args.salida / "rigido.json").write_text(json.dumps(salida_json, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
