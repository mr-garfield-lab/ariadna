"""Medicion objetiva anti-cuadrado y chequeo de sujecion BVHTree (Blender 5.2 + NumPy)."""

from __future__ import annotations

import math
from collections import deque
from typing import Any

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
import numpy as np
from mathutils import Vector  # type: ignore[import-not-found]
from mathutils.bvhtree import BVHTree  # type: ignore[import-not-found]


def _hull_convexo_2d(pts: np.ndarray) -> np.ndarray:
    """Envolvente convexa 2D (cadena monotona de Andrew) sobre array Nx2."""
    if len(pts) < 3:
        return pts
    unicos = np.unique(pts, axis=0)
    orden = np.lexsort((unicos[:, 1], unicos[:, 0]))
    s = unicos[orden]

    def cruz(o: Any, a: Any, b: Any) -> float:
        return float((a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]))

    inf: list[Any] = []
    for p in s:
        while len(inf) >= 2 and cruz(inf[-2], inf[-1], p) <= 0.0:
            inf.pop()
        inf.append(p)
    sup: list[Any] = []
    for p in reversed(s):
        while len(sup) >= 2 and cruz(sup[-2], sup[-1], p) <= 0.0:
            sup.pop()
        sup.append(p)
    return np.array(inf[:-1] + sup[:-1], dtype=np.float64)


def _area_poligono(pts: np.ndarray) -> float:
    if len(pts) < 3:
        return 0.0
    x, y = pts[:, 0], pts[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _perimetro_poligono(pts: np.ndarray) -> float:
    if len(pts) < 2:
        return 0.0
    dif = np.roll(pts, -1, axis=0) - pts
    return float(np.hypot(dif[:, 0], dif[:, 1]).sum())


def _componentes_8(mask: np.ndarray) -> np.ndarray:
    """Devuelve la componente conexa mas grande de una mascara booleana 2D."""
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return mask
    visit = np.zeros_like(mask, dtype=bool)
    mejor_pts: list[tuple[int, int]] = []
    # Muestreo rapido de semillas; BFS sobre mascara binaria
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if visit[sy, sx]:
            continue
        q = deque([(sy, sx)])
        visit[sy, sx] = True
        comp: list[tuple[int, int]] = []
        while q:
            cy, cx = q.popleft()
            comp.append((cy, cx))
            for dy in (-1, 0, 1):
                ny = cy + dy
                if ny < 0 or ny >= h:
                    continue
                for dx in (-1, 0, 1):
                    nx = cx + dx
                    if 0 <= nx < w and mask[ny, nx] and not visit[ny, nx]:
                        visit[ny, nx] = True
                        q.append((ny, nx))
        if len(comp) > len(mejor_pts):
            mejor_pts = comp
    out = np.zeros_like(mask, dtype=bool)
    if mejor_pts:
        arr = np.array(mejor_pts, dtype=np.int32)
        out[arr[:, 0], arr[:, 1]] = True
    return out


def _rellenar_huecos(mask: np.ndarray) -> np.ndarray:
    """Rellena huecos internos cerrados para medir la silueta solida exterior real."""
    h, w = mask.shape
    inv = ~mask
    ext = np.zeros_like(mask, dtype=bool)
    q = deque()
    for x in range(w):
        if inv[0, x]:
            ext[0, x] = True
            q.append((0, x))
        if inv[h - 1, x]:
            ext[h - 1, x] = True
            q.append((h - 1, x))
    for y in range(h):
        if inv[y, 0] and not ext[y, 0]:
            ext[y, 0] = True
            q.append((y, 0))
        if inv[y, w - 1] and not ext[y, w - 1]:
            ext[y, w - 1] = True
            q.append((y, w - 1))
    while q:
        cy, cx = q.popleft()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny, nx = cy + dy, cx + dx
            if 0 <= ny < h and 0 <= nx < w and inv[ny, nx] and not ext[ny, nx]:
                ext[ny, nx] = True
                q.append((ny, nx))
    return ~ext


def _trazar_contorno_moore(mask: np.ndarray) -> np.ndarray:
    """Traza el contorno exterior ordenado en sentido horario (Moore neighbor tracing)."""
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    ys, xs = np.nonzero(padded)
    if len(ys) == 0:
        return np.zeros((0, 2), dtype=np.float64)
    start = (int(ys[0]), int(xs[0]))
    dirs = [(0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1)]
    cur = start
    back_idx = 0
    contorno: list[tuple[int, int]] = [start]
    max_iters = int(mask.sum()) * 4 + 256
    for _ in range(max_iters):
        encontrado = False
        for k in range(1, 9):
            idx = (back_idx + k) % 8
            ny, nx = cur[0] + dirs[idx][0], cur[1] + dirs[idx][1]
            if padded[ny, nx]:
                prev_idx = (idx + 7) % 8
                # direccion desde nuevo vecino hacia el pixel previo vacio
                opp = (idx + 4) % 8
                back_idx = opp
                cur = (ny, nx)
                if cur == start and len(contorno) > 4:
                    encontrado = True
                    break
                contorno.append(cur)
                encontrado = True
                break
        if not encontrado or (cur == start and len(contorno) > 4):
            break
    arr = np.array(contorno, dtype=np.float64) - 1.0
    # Convertimos a (x, y)
    return np.stack([arr[:, 1], arr[:, 0]], axis=1)


def medir_silueta_mascara(mask: np.ndarray) -> dict[str, Any]:
    """Calcula solidez, perimetro relativo y % de curvatura de contorno sobre una mascara 2D."""
    limpia = _componentes_8(mask.astype(bool))
    solida = _rellenar_huecos(limpia)
    area_px = int(solida.sum())
    if area_px < 16:
        return {"area_px": area_px, "solidez": 1.0, "perimetro_relativo": 1.0, "curvatura_pct": 0.0, "hull": np.zeros((0, 2))}

    contorno = _trazar_contorno_moore(solida)
    if len(contorno) < 12:
        return {"area_px": area_px, "solidez": 1.0, "perimetro_relativo": 1.0, "curvatura_pct": 0.0, "hull": np.zeros((0, 2))}

    hull = _hull_convexo_2d(contorno)
    hull_area = max(1.0, _area_poligono(hull))
    hull_perim = max(1.0, _perimetro_poligono(hull))
    cont_perim = max(1.0, _perimetro_poligono(contorno))

    # Submuestreo uniforme para estabilizar tangentes de cuerda frente a escalonamiento de pixel
    n_c = len(contorno)
    paso = max(1, n_c // 240)
    muestra = contorno[::paso]
    n_m = len(muestra)
    k = max(3, min(8, n_m // 28))
    curvos = 0
    for i in range(n_m):
        p_prev = muestra[(i - k) % n_m]
        p_curr = muestra[i]
        p_next = muestra[(i + k) % n_m]
        v1 = p_curr - p_prev
        v2 = p_next - p_curr
        l1 = float(np.hypot(v1[0], v1[1]))
        l2 = float(np.hypot(v2[0], v2[1]))
        if l1 < 1e-4 or l2 < 1e-4:
            continue
        cos_a = max(-1.0, min(1.0, float(np.dot(v1, v2) / (l1 * l2))))
        ang = math.degrees(math.acos(cos_a))
        # Un lado recto marca ~0-2 deg; un vertice puro ~80-95 deg en pocas muestras;
        # tramos curvos, chaflanes y arcos mantienen giros progresivos entre 2.5 y 52 grados.
        if 2.5 <= ang <= 52.0:
            curvos += 1

    return {
        "area_px": area_px,
        "solidez": round(min(1.0, float(area_px) / hull_area), 4),
        "perimetro_relativo": round(float(cont_perim) / hull_perim, 4),
        "curvatura_pct": round(100.0 * curvos / max(1, n_m), 2),
        "hull": hull,
        "contorno": contorno,
        "mascara": solida,
    }


def _cargar_imagen_rgba(ruta: str) -> np.ndarray:
    im = bpy.data.images.load(ruta, check_existing=False)
    im.colorspace_settings.name = "Non-Color"
    w, h = int(im.size[0]), int(im.size[1])
    buf = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(buf)
    bpy.data.images.remove(im)
    return buf.reshape((h, w, 4))[::-1]


def segmentar_referencia(
    ruta_png: str,
    *,
    crop_box: tuple[int, int, int, int] | None = None,
    modo: str = "estudio",
) -> dict[str, Any]:
    """Segmenta el sujeto de una imagen de referencia (02/03) recortando fondo y devuelve metricas."""
    rgba = _cargar_imagen_rgba(ruta_png)
    rgb = rgba[..., :3]
    ih, iw, _ = rgb.shape
    if crop_box is not None:
        x0, y0, x1, y1 = crop_box
        rgb = rgb[max(0, y0) : min(ih, y1), max(0, x0) : min(iw, x1)]
    h, w, _ = rgb.shape

    if modo == "sprite_oscuro":
        # Sprites de Ref 03 sobre fondo negro-azul uniforme
        lum = rgb.max(axis=-1)
        bg = np.percentile(rgb[:, : max(4, min(6, w // 12))], 25, axis=(0, 1))
        dist = np.linalg.norm(rgb - bg[None, None, :], axis=-1)
        mask = (dist > 0.060) | (lum > 0.150)
    else:
        # Estudio con gradiente suave (Ref 02 o panel 3/4 de Ref 03): distancia al gradiente vertical de borde + textura local
        borde = np.concatenate([rgb[:, : max(6, w // 30)], rgb[:, -max(6, w // 30) :]], axis=1)
        bg_row = np.median(borde, axis=1)  # (H, 3)
        dist = np.linalg.norm(rgb - bg_row[:, None, :], axis=-1)
        sat = rgb.max(axis=-1) - rgb.min(axis=-1)
        lum = rgb.mean(axis=-1)
        dx = np.abs(np.diff(rgb, axis=1, prepend=rgb[:, :1])).sum(axis=-1)
        dy = np.abs(np.diff(rgb, axis=0, prepend=rgb[:1, :])).sum(axis=-1)
        textura = dx + dy
        # Corte de reflejo del suelo por debajo de la linea media inferior si existe banda limpia
        mask = (dist > 0.115) | (sat > 0.11) | (textura > 0.085) | (lum > 0.34)
        # Limpiar finas lineas de rejilla/borde en 3% externo
        mx = max(2, int(w * 0.015))
        my = max(2, int(h * 0.015))
        mask[:my, :] = False
        mask[-my:, :] = False
        mask[:, :mx] = False
        mask[:, -mx:] = False

    res = medir_silueta_mascara(mask)
    res["rgb_recorte"] = np.clip(np.rint(rgb * 255.0), 0, 255).astype(np.uint8)
    return res


def _objetos_malla(root_obj: Any) -> list[Any]:
    out: list[Any] = []
    pila = [root_obj]
    while pila:
        cur = pila.pop()
        if cur.type == "MESH":
            out.append(cur)
        for ch in cur.children:
            pila.append(ch)
    return out


def chequear_sujecion_bvh(root_obj: Any, *, tol_m: float = 0.025) -> dict[str, Any]:
    """Comprueba mediante BVHTree que ninguna pieza quede flotando (> tol_m del grafo principal)."""
    bpy.context.view_layer.update()
    objs = _objetos_malla(root_obj)
    n = len(objs)
    if n == 0:
        return {"piezas": 0, "componentes_conexos": 0, "piezas_sin_sujecion": 0, "nombres_sueltos": []}

    bvhs: list[BVHTree] = []
    aabbs: list[tuple[Vector, Vector]] = []
    muestras: list[list[Vector]] = []
    for o in objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.transform(o.matrix_world)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        coords = [v.co.copy() for v in bm.verts]
        if not coords:
            bvhs.append(BVHTree.FromBMesh(bm))
            aabbs.append((Vector((0, 0, 0)), Vector((0, 0, 0))))
            muestras.append([])
            bm.free()
            continue
        xs = [c.x for c in coords]
        ys = [c.y for c in coords]
        zs = [c.z for c in coords]
        aabbs.append((Vector((min(xs) - tol_m, min(ys) - tol_m, min(zs) - tol_m)), Vector((max(xs) + tol_m, max(ys) + tol_m, max(zs) + tol_m))))
        pts = coords[:: max(1, len(coords) // 24)]
        for f in list(bm.faces)[:: max(1, len(bm.faces) // 12)]:
            pts.append(f.calc_center_median())
        muestras.append(pts)
        bvhs.append(BVHTree.FromBMesh(bm))
        bm.free()

    ady: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        min_i, max_i = aabbs[i]
        bvh_i = bvhs[i]
        pts_i = muestras[i]
        for j in range(i + 1, n):
            min_j, max_j = aabbs[j]
            if (
                max_i.x < min_j.x or max_j.x < min_i.x
                or max_i.y < min_j.y or max_j.y < min_i.y
                or max_i.z < min_j.z or max_j.z < min_i.z
            ):
                continue
            bvh_j = bvhs[j]
            tocado = bool(bvh_i.overlap(bvh_j))
            if not tocado:
                for p in pts_i:
                    _, _, _, d = bvh_j.find_nearest(p, tol_m)
                    if d is not None and d <= tol_m:
                        tocado = True
                        break
            if not tocado:
                for p in muestras[j]:
                    _, _, _, d = bvh_i.find_nearest(p, tol_m)
                    if d is not None and d <= tol_m:
                        tocado = True
                        break
            if tocado:
                ady[i].append(j)
                ady[j].append(i)

    visit = [False] * n
    componentes: list[list[int]] = []
    for i in range(n):
        if visit[i]:
            continue
        q = deque([i])
        visit[i] = True
        comp: list[int] = []
        while q:
            u = q.popleft()
            comp.append(u)
            for v in ady[u]:
                if not visit[v]:
                    visit[v] = True
                    q.append(v)
        componentes.append(comp)

    componentes.sort(key=len, reverse=True)
    sueltos = [objs[idx].name for comp in componentes[1:] for idx in comp]
    return {
        "piezas": n,
        "componentes_conexos": len(componentes),
        "piezas_sin_sujecion": len(sueltos),
        "tolerancia_m": tol_m,
        "nombres_sueltos": sueltos[:20],
    }


def medir_modelo_blender(root_obj: Any, tmp_dir: Any, nombre_tag: str, resumen_kit: dict[str, Any]) -> dict[str, Any]:
    """Renderiza siluetas ortograficas frontal y lateral, mide curvatura/solidez/densidad y verifica BVHTree."""
    bpy.context.view_layer.update()
    objs = _objetos_malla(root_obj)
    pts_w = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    xs = [p.x for p in pts_w]
    ys = [p.y for p in pts_w]
    zs = [p.z for p in pts_w]
    cx, cy, cz = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), 0.5 * (min(zs) + max(zs))
    span_x, span_y, span_z = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)

    sujecion = chequear_sujecion_bvh(root_obj, tol_m=0.025)

    # Configurar render de silueta RGBA pura con fondo transparente
    scene = bpy.context.scene
    prev_transp = scene.render.film_transparent
    prev_cm = scene.render.image_settings.color_mode
    prev_rx, prev_ry = scene.render.resolution_x, scene.render.resolution_y
    prev_samples = scene.eevee.taa_render_samples
    ocultos = [(o, o.hide_render) for o in bpy.data.objects if o.type == "MESH" and o not in set(objs)]
    for o, _ in ocultos:
        o.hide_render = True

    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.resolution_x = 512
    scene.render.resolution_y = 512
    scene.eevee.taa_render_samples = 4

    vistas = {
        "frontal": ((cx, cy + 48.0, cz), (cx, cy, cz), max(span_x, span_z) * 1.18),
        "lateral": ((cx - 48.0, cy, cz), (cx, cy, cz), max(span_y, span_z) * 1.18),
    }
    resultados_v: dict[str, Any] = {}
    for v_name, (cam_pos, cam_tgt, ortho_s) in vistas.items():
        cd = bpy.data.cameras.new(f"CamSil_{v_name}")
        cd.type = "ORTHO"
        cd.ortho_scale = ortho_s
        cd.clip_end = 500.0
        co = bpy.data.objects.new(f"CamSil_{v_name}", cd)
        scene.collection.objects.link(co)
        co.location = Vector(cam_pos)
        d = (Vector(cam_tgt) - co.location).normalized()
        co.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
        scene.camera = co
        png_path = tmp_dir / f"{nombre_tag}_sil_{v_name}.png"
        scene.render.filepath = str(png_path)
        bpy.ops.render.render(write_still=True)

        rgba = _cargar_imagen_rgba(str(png_path))
        mask = rgba[..., 3] > 0.35
        m_res = medir_silueta_mascara(mask)
        m_per_px = ortho_s / 512.0
        area_m2 = max(0.01, m_res["area_px"] * (m_per_px ** 2))
        m_res["area_m2"] = round(area_m2, 3)
        m_res["densidad_piezas_m2"] = round(resumen_kit["piezas_totales"] / area_m2, 2)
        resultados_v[v_name] = m_res
        bpy.data.objects.remove(co, do_unlink=True)
        bpy.data.cameras.remove(cd, do_unlink=True)

    for o, prev_h in ocultos:
        o.hide_render = prev_h
    scene.render.film_transparent = prev_transp
    scene.render.image_settings.color_mode = prev_cm
    scene.render.resolution_x, scene.render.resolution_y = prev_rx, prev_ry
    scene.eevee.taa_render_samples = prev_samples

    return {
        "dimensiones_m": {"ancho_x": round(span_x, 3), "largo_y": round(span_y, 3), "alto_z": round(span_z, 3)},
        "sujecion": sujecion,
        "resumen_kit": resumen_kit,
        "vistas": resultados_v,
    }


def pintar_diagnostico_mascara(res: dict[str, Any], w: int, h: int, color_contorno: tuple[int, int, int] = (50, 215, 255)) -> np.ndarray:
    """Dibuja mascara + contorno + envolvente convexa para verificacion visual."""
    rgb = res.get("rgb_recorte")
    if rgb is not None:
        sh, sw, _ = rgb.shape
        out = np.zeros((sh, sw, 3), dtype=np.uint8)
        m = res.get("mascara")
        if m is not None:
            out[m] = np.clip(rgb[m].astype(np.int32) * 1 + 15, 0, 255).astype(np.uint8)
            out[~m] = (rgb[~m].astype(np.float32) * 0.22).astype(np.uint8)
        else:
            out = rgb.copy()
    else:
        sh, sw = 512, 512
        out = np.full((sh, sw, 3), (24, 28, 34), dtype=np.uint8)
        m = res.get("mascara")
        if m is not None:
            sh, sw = m.shape
            out = np.full((sh, sw, 3), (24, 28, 34), dtype=np.uint8)
            out[m] = (145, 160, 178)

    cont = res.get("contorno")
    if cont is not None and len(cont) > 0:
        cx = np.clip(np.rint(cont[:, 0]).astype(np.int32), 0, sw - 1)
        cy = np.clip(np.rint(cont[:, 1]).astype(np.int32), 0, sh - 1)
        out[cy, cx] = color_contorno

    hull = res.get("hull")
    if hull is not None and len(hull) >= 2:
        for i in range(len(hull)):
            p0 = hull[i]
            p1 = hull[(i + 1) % len(hull)]
            steps = max(2, int(max(abs(p1[0] - p0[0]), abs(p1[1] - p0[1]))))
            xs = np.clip(np.rint(np.linspace(p0[0], p1[0], steps)).astype(np.int32), 0, sw - 1)
            ys = np.clip(np.rint(np.linspace(p0[1], p1[1], steps)).astype(np.int32), 0, sh - 1)
            out[ys, xs] = (245, 130, 35)

    ys = np.clip((np.arange(h) * sh / float(h)).astype(np.int32), 0, sh - 1)
    xs = np.clip((np.arange(w) * sw / float(w)).astype(np.int32), 0, sw - 1)
    return out[ys[:, None], xs[None, :]]
