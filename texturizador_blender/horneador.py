"""Horneador geometrico 3D en Blender 5.2 (sin ventana): AO, curvatura, altura, normal, ORM, emision y glb."""

from __future__ import annotations

import hashlib
import json
import math
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from typing import Any

from .materiales import CATALOGO_MATERIALES, srgb_a_lineal

BLENDER_EXE_DEFECTO = pathlib.Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe")


def clasificar_pieza_semanticamente(nombre: str, nombre_mat: str = "") -> tuple[str, bool]:
    """Devuelve (material_catalogo, es_underside_oculta) segun el nombre de pieza o material."""
    s = f"{nombre} {nombre_mat}".lower()
    if any(k in s for k in ("baliza", "beacon", "amber")):
        return ("naranja_baliza", False)
    if any(k in s for k in ("visor", "optic", "emitter", "blade", "faro", "cian", "luz", "telemetria")):
        return ("luz_cian_emisiva", False)
    if any(k in s for k in ("ventral", "suelo_oc", "under", "ret_w", "tens_disc", "susp_arm")):
        return ("hierro_fundido", True)
    if any(k in s for k in ("tire", "oruga", "lk_p", "track", "rubber", "goma", "boot", "zapata", "tacos")):
        return ("goma", False)
    if any(k in s for k in ("cable", "manguera", "hose", "tuberia")):
        return ("cable_forrado", False)
    if any(k in s for k in ("cobre", "copper", "bobina", "coil")):
        return ("cobre_bobina", False)
    if any(k in s for k in ("vidrio", "glass", "cristal")):
        return ("vidrio_sucio", False)
    if any(k in s for k in ("exh", "escape", "hollin", "chimenea")):
        return ("hollin_escape", False)
    if any(k in s for k in ("aviso", "franja", "peligro", "hazard", "belt")):
        return ("amarillo_peligro_franjas", False)
    if any(k in s for k in ("asfalto", "calzada", "tablero", "road")):
        return ("asfalto", False)
    if any(k in s for k in ("pila", "hormigon", "concrete", "estribo", "pilar")):
        return ("hormigon_armado", False)
    if any(k in s for k in ("ladrillo", "brick")):
        return ("ladrillo", False)
    if any(k in s for k in ("naranja", "orange", "banda", "borde_naranja")):
        return ("pintura_desconchada_naranja", False)
    if any(k in s for k in ("piston", "rod", "vastago", "bearing", "eje", "perno", "pasador", "torn", "rem_", "rail", "carril", "acero", "steel", "engranaje")):
        return ("acero_desnudo", False)
    if any(k in s for k in ("corrug", "chapa_ond")):
        return ("chapa_corrugada", False)
    if any(k in s for k in ("shield", "escudo", "helmet", "casco", "peto", "torso", "abdomen", "armor", "coraza", "core", "cft_", "ctt_", "caja", "tapa", "viga", "arco", "celosia", "puente", "kit_")):
        return ("chapa_remaches", False)
    if any(k in s for k in ("bastidor", "chasis", "frame", "subchasis", "yugo")):
        return ("hierro_fundido", False)
    return ("pintura_desconchada_gris", False)


def _extraer_imagen_base_material(mat: Any) -> tuple[Any, tuple[float, float, float, float]]:
    orig_img = None
    orig_col = (0.35, 0.38, 0.40, 1.0)
    if not mat or not mat.use_nodes:
        return (orig_img, orig_col)
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bc = bsdf.inputs["Base Color"]
        orig_col = tuple(float(c) for c in bc.default_value[:3]) + (1.0,)
        # Recorrer grafo desde Base Color para hallar el TEX_IMAGE real (sin confundirlo con emision/normal)
        cola = [l.from_node for l in bc.links] if bc.is_linked else []
        vistos: set[str] = set()
        while cola:
            nd = cola.pop(0)
            if nd.name in vistos:
                continue
            vistos.add(nd.name)
            if nd.type == "TEX_IMAGE" and nd.image is not None:
                orig_img = nd.image
                break
            for inp in nd.inputs:
                for lk in inp.links:
                    cola.append(lk.from_node)
    if orig_img is None:
        cands = [n.image for n in nt.nodes if n.type == "TEX_IMAGE" and n.image is not None and "emision" not in n.image.name.lower() and "normal" not in n.image.name.lower()]
        if cands:
            orig_img = cands[0]
    return (orig_img, orig_col)


def _en_blender() -> bool:
    return "bpy" in sys.modules


def _configurar_cycles_optix(scene: Any, samples: int, semilla: int) -> str:
    import bpy  # type: ignore[import-not-found]

    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    backend = "CPU"
    for dt in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = dt
            prefs.get_devices()
            activos = [d for d in prefs.devices if d.type == dt]
            if activos:
                for d in prefs.devices:
                    d.use = (d.type == dt)
                scene.cycles.device = "GPU"
                backend = dt
                break
        except Exception:
            continue
    if backend == "CPU":
        scene.cycles.device = "CPU"

    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.seed = int(semilla)
    scene.cycles.use_animated_seed = False
    scene.render.bake.use_selected_to_active = False
    scene.render.bake.margin = 6
    scene.render.bake.margin_type = "EXTEND"
    scene.render.bake.use_clear = True
    return backend


def _extract_img_np(img: Any) -> Any:
    import numpy as np

    w, h = int(img.size[0]), int(img.size[1])
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    arr = buf.reshape((h, w, 4))[::-1, :, :].copy()
    return arr


def _hornear_en_blender(
    pieza_glb: str | pathlib.Path,
    carpeta_salida: str | pathlib.Path,
    *,
    estilo: str = "render3d",
    suciedad: str = "media",
    semilla: int = 101,
    tamano_atlas: int = 2048,
    prefijo: str | None = None,
    familia: str | None = None,
) -> dict[str, Any]:
    import bmesh  # type: ignore[import-not-found]
    import bpy  # type: ignore[import-not-found]
    import numpy as np
    from mathutils import Vector  # type: ignore[import-not-found]

    from .compositor import componer_mapas_pbr
    from .exportador import (
        auditar_con_legacy,
        exportar_material_godot_orm,
        guardar_png_rgb_bytes,
        medir_densidad_caras_visibles,
    )
    from .materiales import construir_material_blender

    t0 = time.perf_counter()
    ruta_glb = pathlib.Path(pieza_glb).resolve()
    out_dir = pathlib.Path(carpeta_salida).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = prefijo or ruta_glb.stem
    fam = familia or ("puentes" if "puente" in stem.lower() or "kit_" in stem.lower() else ("edificios" if "edif" in stem.lower() else "unidades"))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(ruta_glb))
    scene = bpy.context.scene
    meshes = [o for o in scene.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not meshes:
        raise ValueError(f"Sin mallas en {ruta_glb}")

    # 1) Calcular bounds Z en mundo y registrar textura original + UV_Orig
    z_min, z_max = float("inf"), float("-inf")
    area_tot = 0.0
    for o in meshes:
        mw = o.matrix_world
        for v in o.data.vertices:
            wz = (mw @ v.co).z
            if wz < z_min:
                z_min = wz
            if wz > z_max:
                z_max = wz
        area_tot += sum(p.area for p in o.data.polygons)
    if z_max <= z_min + 1e-4:
        z_max = z_min + 1.0

    orig_info_por_obj: dict[str, tuple[Any, tuple[float, float, float, float]]] = {}
    for o in meshes:
        mat0 = o.material_slots[0].material if o.material_slots else None
        orig_info_por_obj[o.name] = _extraer_imagen_base_material(mat0)

        uvs = o.data.uv_layers
        if len(uvs) == 0:
            uv_orig = uvs.new(name="UV_Orig")
        else:
            uv_orig = uvs[0]
            uv_orig.name = "UV_Orig"
        if "UVMap_Horneado" not in uvs:
            uv_h = uvs.new(name="UVMap_Horneado")
        else:
            uv_h = uvs["UVMap_Horneado"]
        uvs.active = uv_h

    # 2) Desenvolver UV sin solapes en lote; priorizar caras visibles en vehiculos densos (>160 m2 en unidades)
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(48.0), island_margin=0.001, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.uv.average_islands_scale()
    bpy.ops.object.mode_set(mode="OBJECT")

    necesita_prioridad_visible = (fam == "unidades" and area_tot > 160.0)
    if necesita_prioridad_visible:
        # Reduce escala UV de caras inferiores u ocultas tras equalizar densidades (para alcanzar >=128 px/m visibles en Transportador)
        for o in meshes:
            _, es_under = clasificar_pieza_semanticamente(o.name)
            bm = bmesh.new()
            bm.from_mesh(o.data)
            uv_layer = bm.loops.layers.uv.get("UVMap_Horneado")
            rot_m = o.matrix_world.to_3x3()
            if uv_layer is not None:
                for f in bm.faces:
                    wn = (rot_m @ f.normal).normalized()
                    # En glTF tras importar a Blender Z es arriba; caras inferiores o ventrales reciben menor escala
                    if es_under or (wn.z < -0.25):
                        fc = Vector((0.0, 0.0))
                        for lp in f.loops:
                            fc += lp[uv_layer].uv
                        fc /= max(1, len(f.loops))
                        for lp in f.loops:
                            d = lp[uv_layer].uv - fc
                            lp[uv_layer].uv = fc + d * 0.30
            bm.to_mesh(o.data)
            bm.free()

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(margin_method="FRACTION", margin=0.0015, rotate=True, scale=True, shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    t_uv = time.perf_counter()

    # 3) Crear proxy unico unido para hornear Cycles OPTIX en una sola pasada por canal (~20x mas rapido)
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.duplicate()
    proxies = [o for o in bpy.context.selected_objects if o.type == "MESH"]

    # Antes de unir, asignar slots de materiales semanticos + slot original por pieza para transferir todo limpio
    # Guardamos un diccionario clave = (orig_img_name, tuple(orig_col), mat_cat) -> slot unico
    combo_cache: dict[tuple[str, str], Any] = {}
    for p in proxies:
        orig_name = p.name.rsplit(".", 1)[0] if "." in p.name and p.name.rsplit(".", 1)[1].isdigit() else p.name
        if orig_name not in orig_info_por_obj:
            # Buscar coincidencia por prefijo mas largo
            cands = [k for k in orig_info_por_obj if p.name.startswith(k)]
            orig_name = max(cands, key=len) if cands else meshes[0].name
        orig_img, orig_col = orig_info_por_obj[orig_name]
        mat_id_name = p.material_slots[0].material.name if (p.material_slots and p.material_slots[0].material) else ""
        mat_cat, _ = clasificar_pieza_semanticamente(orig_name, mat_id_name)
        ckey = (orig_img.name if orig_img else f"COL_{round(orig_col[0],2)}_{round(orig_col[1],2)}_{round(orig_col[2],2)}", mat_cat)
        if ckey not in combo_cache:
            m = construir_material_blender(mat_cat, suciedad=suciedad, semilla=semilla, nombre_blender=f"Bake_{mat_cat}_{len(combo_cache)}")
            m["_orig_img_name"] = orig_img.name if orig_img else ""
            m["_orig_col"] = list(orig_col)
            m["_mat_cat"] = mat_cat
            combo_cache[ckey] = m
        p.data.materials.clear()
        p.data.materials.append(combo_cache[ckey])
        p.data.uv_layers.active = p.data.uv_layers["UVMap_Horneado"]

    bpy.ops.object.select_all(action="DESELECT")
    for p in proxies:
        p.select_set(True)
    bpy.context.view_layer.objects.active = proxies[0]
    bpy.ops.object.join()
    proxy = bpy.context.active_object
    proxy.name = "_BakeProxy"
    proxy.data.uv_layers.active = proxy.data.uv_layers["UVMap_Horneado"]

    for o in meshes:
        o.hide_render = True

    backend = _configurar_cycles_optix(scene, samples=16, semilla=semilla)
    bpy.ops.object.select_all(action="DESELECT")
    proxy.select_set(True)
    bpy.context.view_layer.objects.active = proxy

    def _crear_img(nombre: str, float_buf: bool = True) -> Any:
        im = bpy.data.images.new(nombre, width=tamano_atlas, height=tamano_atlas, alpha=False, float_buffer=float_buf)
        im.colorspace_settings.name = "Non-Color"
        return im

    def _fijar_target(img: Any) -> None:
        for slot in proxy.material_slots:
            m = slot.material
            if not m or not m.use_nodes:
                continue
            nt = m.node_tree
            tgt = nt.nodes.get("_BAKE_TARGET")
            if tgt is None:
                tgt = nt.nodes.new("ShaderNodeTexImage")
                tgt.name = "_BAKE_TARGET"
                tgt.location = (920, -260)
            tgt.image = img
            nt.nodes.active = tgt

    # Pass 1: AO real 3D
    img_ao = _crear_img("BAKE_AO", float_buf=True)
    _fijar_target(img_ao)
    bpy.ops.object.bake(type="AO")
    arr_ao = _extract_img_np(img_ao)[..., 0].copy()

    # Pass 2: Normal map en espacio tangente (1 sample para determinismo estricto bit-exacto)
    scene.cycles.samples = 1
    img_norm = _crear_img("BAKE_NORM", float_buf=False)
    _fijar_target(img_norm)
    bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT")
    arr_norm = _extract_img_np(img_norm)[..., :3].copy()

    # Para passes EMIT construimos redes ligeras temporales reutilizando slots del proxy
    mats_proc = [s.material for s in proxy.material_slots if s.material]

    # Pass 3: PROC_ALBEDO & PROC_RME (conectamos Base Color / RME a Emission temporal)
    scene.cycles.samples = 1
    img_proc_alb = _crear_img("BAKE_PROC_ALB", float_buf=True)
    orig_links_bsdf: dict[str, Any] = {}
    for m in mats_proc:
        nt = m.node_tree
        out_n = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        orig_links_bsdf[m.name] = out_n.inputs["Surface"].links[0].from_socket if out_n.inputs["Surface"].links else bsdf.outputs["BSDF"]
        em_n = nt.nodes.new("ShaderNodeEmission")
        em_n.name = "_TEMP_EMIT"
        bc_in = bsdf.inputs["Base Color"]
        if bc_in.is_linked:
            nt.links.new(bc_in.links[0].from_socket, em_n.inputs["Color"])
        else:
            em_n.inputs["Color"].default_value = bc_in.default_value
        nt.links.new(em_n.outputs["Emission"], out_n.inputs["Surface"])
    _fijar_target(img_proc_alb)
    bpy.ops.object.bake(type="EMIT")
    arr_proc_alb = _extract_img_np(img_proc_alb)[..., :3].copy()

    # Pass 4: PROC_RME (R=Roughness, G=Metallic, B=Emision activa)
    img_proc_rme = _crear_img("BAKE_PROC_RME", float_buf=True)
    for m in mats_proc:
        nt = m.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        em_n = nt.nodes["_TEMP_EMIT"]
        comb = nt.nodes.new("ShaderNodeCombineColor")
        comb.name = "_TEMP_COMB"
        r_in = bsdf.inputs["Roughness"]
        if r_in.is_linked:
            nt.links.new(r_in.links[0].from_socket, comb.inputs["Red"])
        else:
            comb.inputs["Red"].default_value = r_in.default_value
        m_val = float(bsdf.inputs["Metallic"].default_value)
        comb.inputs["Green"].default_value = m_val
        e_str = float(bsdf.inputs["Emission Strength"].default_value)
        comb.inputs["Blue"].default_value = min(1.0, e_str / 3.2) if e_str > 0.0 else 0.0
        nt.links.new(comb.outputs["Color"], em_n.inputs["Color"])
    _fijar_target(img_proc_rme)
    bpy.ops.object.bake(type="EMIT")
    arr_rme = _extract_img_np(img_proc_rme)[..., :3].copy()

    # Emision color limpio usando EMIT sobre Base Color multiplicado por Emission Strength
    arr_proc_emit = np.zeros_like(arr_proc_alb)
    emit_mask_bin = arr_rme[..., 2] > 0.05
    if np.any(emit_mask_bin):
        for ch in range(3):
            arr_proc_emit[..., ch] = np.where(emit_mask_bin, arr_proc_alb[..., ch] * np.clip(arr_rme[..., 2] * 1.4, 0.0, 1.5), 0.0)

    # Pass 5: ORIG (Lee textura original via UV_Orig -> UVMap_Horneado)
    scene.cycles.samples = 4
    img_orig = _crear_img("BAKE_ORIG", float_buf=True)
    for m in mats_proc:
        nt = m.node_tree
        em_n = nt.nodes["_TEMP_EMIT"]
        # Limpiar input viejo
        while em_n.inputs["Color"].links:
            nt.links.remove(em_n.inputs["Color"].links[0])
        orig_img_name = m.get("_orig_img_name", "")
        orig_col = m.get("_orig_col", [0.35, 0.38, 0.40, 1.0])
        if orig_img_name and orig_img_name in bpy.data.images:
            uv_n = nt.nodes.new("ShaderNodeUVMap")
            uv_n.uv_map = "UV_Orig"
            tex_o = nt.nodes.new("ShaderNodeTexImage")
            tex_o.image = bpy.data.images[orig_img_name]
            tex_o.interpolation = "Closest"
            nt.links.new(uv_n.outputs["UV"], tex_o.inputs["Vector"])
            nt.links.new(tex_o.outputs["Color"], em_n.inputs["Color"])
        else:
            em_n.inputs["Color"].default_value = tuple(orig_col)
    _fijar_target(img_orig)
    bpy.ops.object.bake(type="EMIT")
    arr_orig = _extract_img_np(img_orig)[..., :3].copy()

    # Pass 6: GEO (R=Pointiness/Curvatura, G=Altura Z norm, B=Normal.Z*0.5+0.5)
    scene.cycles.samples = 1
    img_geo = _crear_img("BAKE_GEO", float_buf=True)
    mat_geo = bpy.data.materials.new("_GEO_MAT")
    mat_geo.use_nodes = True
    nt_g = mat_geo.node_tree
    nt_g.nodes.clear()
    g_out = nt_g.nodes.new("ShaderNodeOutputMaterial")
    g_em = nt_g.nodes.new("ShaderNodeEmission")
    g_comb = nt_g.nodes.new("ShaderNodeCombineColor")
    geom_n = nt_g.nodes.new("ShaderNodeNewGeometry")
    sep_pos = nt_g.nodes.new("ShaderNodeSeparateXYZ")
    sep_nrm = nt_g.nodes.new("ShaderNodeSeparateXYZ")
    mr_z = nt_g.nodes.new("ShaderNodeMapRange")
    mr_z.inputs["From Min"].default_value = float(z_min)
    mr_z.inputs["From Max"].default_value = float(z_max)
    mr_nz = nt_g.nodes.new("ShaderNodeMapRange")
    mr_nz.inputs["From Min"].default_value = -1.0
    mr_nz.inputs["From Max"].default_value = 1.0
    tgt_g = nt_g.nodes.new("ShaderNodeTexImage")
    tgt_g.image = img_geo
    nt_g.nodes.active = tgt_g

    nt_g.links.new(geom_n.outputs["Pointiness"], g_comb.inputs["Red"])
    nt_g.links.new(geom_n.outputs["Position"], sep_pos.inputs["Vector"])
    nt_g.links.new(sep_pos.outputs["Z"], mr_z.inputs["Value"])
    nt_g.links.new(mr_z.outputs["Result"], g_comb.inputs["Green"])
    nt_g.links.new(geom_n.outputs["Normal"], sep_nrm.inputs["Vector"])
    nt_g.links.new(sep_nrm.outputs["Z"], mr_nz.inputs["Value"])
    nt_g.links.new(mr_nz.outputs["Result"], g_comb.inputs["Blue"])
    nt_g.links.new(g_comb.outputs["Color"], g_em.inputs["Color"])
    nt_g.links.new(g_em.outputs["Emission"], g_out.inputs["Surface"])

    proxy.data.materials.clear()
    proxy.data.materials.append(mat_geo)
    bpy.ops.object.bake(type="EMIT")
    arr_geo = _extract_img_np(img_geo)[..., :3].copy()
    t_bake = time.perf_counter()

    variantes_comp = [
        (estilo, suciedad, stem, out_dir),
    ]
    return _finalizar_desde_pases(
        ruta_glb=ruta_glb,
        meshes=meshes,
        proxy=proxy,
        fam=fam,
        semilla=semilla,
        tamano_atlas=tamano_atlas,
        backend=backend,
        t_uv=t_uv - t0,
        t_bake=t_bake - t_uv,
        t_inicio_total=t0,
        arr_ao=arr_ao,
        arr_geo=arr_geo,
        arr_orig=arr_orig,
        arr_proc_alb=arr_proc_alb,
        arr_rme=arr_rme,
        arr_proc_emit=arr_proc_emit,
        arr_norm=arr_norm,
        variantes=variantes_comp,
    )[0]


def _finalizar_desde_pases(
    *,
    ruta_glb: pathlib.Path,
    meshes: list[Any],
    proxy: Any,
    fam: str,
    semilla: int,
    tamano_atlas: int,
    backend: str,
    t_uv: float,
    t_bake: float,
    t_inicio_total: float,
    arr_ao: Any,
    arr_geo: Any,
    arr_orig: Any,
    arr_proc_alb: Any,
    arr_rme: Any,
    arr_proc_emit: Any,
    arr_norm: Any,
    variantes: list[tuple[str, str, str, pathlib.Path]],
) -> list[dict[str, Any]]:
    import bpy  # type: ignore[import-not-found]
    import numpy as np

    from .compositor import componer_mapas_pbr
    from .exportador import (
        auditar_con_legacy,
        exportar_material_godot_orm,
        guardar_png_rgb_bytes,
        medir_densidad_caras_visibles,
    )

    bpy.data.objects.remove(proxy, do_unlink=True)
    for o in meshes:
        o.hide_render = False
        uvs = o.data.uv_layers
        for uv_l in [u for u in uvs if u.name != "UVMap_Horneado"]:
            uvs.remove(uv_l)
        uvs["UVMap_Horneado"].name = "UVMap"
        uvs.active = uvs["UVMap"]
        uvs.active.active_render = True

    resultados: list[dict[str, Any]] = []
    for item_v in variantes:
        est_v, suc_v, stem_v, out_v = item_v[0], item_v[1], item_v[2], item_v[3]
        orig_use = item_v[4] if len(item_v) > 4 and item_v[4] is not None else arr_orig
        color_cuerpo = item_v[5] if len(item_v) > 5 else None
        tv0 = time.perf_counter()
        out_v.mkdir(parents=True, exist_ok=True)
        comp = componer_mapas_pbr(
            ao=arr_ao,
            geo=arr_geo,
            orig_lin=orig_use,
            proc_lin=arr_proc_alb,
            proc_rough=arr_rme[..., 0],
            proc_metal=arr_rme[..., 1],
            proc_emit=arr_proc_emit,
            normal_tan=arr_norm,
            suciedad=suc_v,
            estilo=est_v,
            semilla=semilla,
            color_cuerpo_srgb=color_cuerpo,
        )

        ruta_albedo = out_v / f"{stem_v}_albedo.png"
        ruta_normal = out_v / f"{stem_v}_normal.png"
        ruta_orm = out_v / f"{stem_v}_orm.png"
        ruta_emision = out_v / f"{stem_v}_emision.png"
        meta_s = json.dumps({"motor": "texturizador_blender", "estilo": est_v, "suciedad": suc_v, "semilla": semilla}, separators=(",", ":"))
        guardar_png_rgb_bytes(ruta_albedo, tamano_atlas, tamano_atlas, comp["albedo"].tobytes(), meta_texto={"auroratext_blender": meta_s})
        guardar_png_rgb_bytes(ruta_normal, tamano_atlas, tamano_atlas, comp["normal"].tobytes())
        guardar_png_rgb_bytes(ruta_orm, tamano_atlas, tamano_atlas, comp["orm"].tobytes())
        guardar_png_rgb_bytes(ruta_emision, tamano_atlas, tamano_atlas, comp["emision"].tobytes())

        ruta_tres = exportar_material_godot_orm(
            out_v / f"{stem_v}.tres",
            stem_v,
            tiene_emision=bool(np.any(comp["emision"] > 2)),
            estilo=est_v,
            normal_scale=1.35 if est_v == "render3d" else 0.70,
        )

        mat_fin = bpy.data.materials.new(name=f"Mat_{stem_v}_Horneado")
        mat_fin.use_nodes = True
        nt_f = mat_fin.node_tree
        nt_f.nodes.clear()
        f_out = nt_f.nodes.new("ShaderNodeOutputMaterial")
        f_bsdf = nt_f.nodes.new("ShaderNodeBsdfPrincipled")
        nt_f.links.new(f_bsdf.outputs["BSDF"], f_out.inputs["Surface"])

        t_alb = nt_f.nodes.new("ShaderNodeTexImage")
        t_alb.image = bpy.data.images.load(str(ruta_albedo), check_existing=False)
        t_alb.interpolation = "Closest" if est_v == "aspero" else "Linear"
        nt_f.links.new(t_alb.outputs["Color"], f_bsdf.inputs["Base Color"])

        t_orm = nt_f.nodes.new("ShaderNodeTexImage")
        t_orm.image = bpy.data.images.load(str(ruta_orm), check_existing=False)
        t_orm.image.colorspace_settings.name = "Non-Color"
        t_orm.interpolation = "Closest" if est_v == "aspero" else "Linear"
        sep_orm = nt_f.nodes.new("ShaderNodeSeparateColor")
        nt_f.links.new(t_orm.outputs["Color"], sep_orm.inputs["Color"])
        nt_f.links.new(sep_orm.outputs["Green"], f_bsdf.inputs["Roughness"])
        nt_f.links.new(sep_orm.outputs["Blue"], f_bsdf.inputs["Metallic"])

        if "glTF Material Output" not in bpy.data.node_groups:
            ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
            ng.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        gltf_out = nt_f.nodes.new("ShaderNodeGroup")
        gltf_out.node_tree = bpy.data.node_groups["glTF Material Output"]
        nt_f.links.new(sep_orm.outputs["Red"], gltf_out.inputs["Occlusion"])

        t_nrm = nt_f.nodes.new("ShaderNodeTexImage")
        t_nrm.image = bpy.data.images.load(str(ruta_normal), check_existing=False)
        t_nrm.image.colorspace_settings.name = "Non-Color"
        t_nrm.interpolation = "Closest" if est_v == "aspero" else "Linear"
        nrm_map = nt_f.nodes.new("ShaderNodeNormalMap")
        nrm_map.inputs["Strength"].default_value = 1.25 if est_v == "render3d" else 0.50
        nt_f.links.new(t_nrm.outputs["Color"], nrm_map.inputs["Color"])
        nt_f.links.new(nrm_map.outputs["Normal"], f_bsdf.inputs["Normal"])

        t_emi = nt_f.nodes.new("ShaderNodeTexImage")
        t_emi.image = bpy.data.images.load(str(ruta_emision), check_existing=False)
        nt_f.links.new(t_emi.outputs["Color"], f_bsdf.inputs["Emission Color"])
        f_bsdf.inputs["Emission Strength"].default_value = 2.8

        for o in meshes:
            o.data.materials.clear()
            o.data.materials.append(mat_fin)

        ruta_glb_out = out_v / f"{stem_v}_horneado.glb"
        bpy.ops.object.select_all(action="DESELECT")
        for o in bpy.context.scene.objects:
            if o.type in ("MESH", "ARMATURE", "EMPTY"):
                o.select_set(True)
        bpy.ops.export_scene.gltf(
            filepath=str(ruta_glb_out),
            export_format="GLB",
            use_selection=True,
            export_image_format="AUTO",
            export_materials="EXPORT",
        )
        t_fin = time.perf_counter()

        dens_vis = medir_densidad_caras_visibles(ruta_glb_out, tamano_atlas, tamano_atlas)
        aud = auditar_con_legacy(ruta_glb_out, ruta_albedo, familia=fam)
        pesos_bytes = {
            "albedo": ruta_albedo.stat().st_size,
            "normal": ruta_normal.stat().st_size,
            "orm": ruta_orm.stat().st_size,
            "emision": ruta_emision.stat().st_size,
            "glb": ruta_glb_out.stat().st_size,
            "tres": ruta_tres.stat().st_size,
        }
        hashes = {
            "albedo": hashlib.sha256(ruta_albedo.read_bytes()).hexdigest(),
            "normal": hashlib.sha256(ruta_normal.read_bytes()).hexdigest(),
            "orm": hashlib.sha256(ruta_orm.read_bytes()).hexdigest(),
            "emision": hashlib.sha256(ruta_emision.read_bytes()).hexdigest(),
        }
        resumen = {
            "estado": "OK",
            "entrada_glb": str(ruta_glb),
            "salida_dir": str(out_v),
            "familia": fam,
            "estilo": est_v,
            "suciedad": suc_v,
            "semilla": int(semilla),
            "tamano_atlas": int(tamano_atlas),
            "backend_cycles": backend,
            "mallas": len(meshes),
            "tiempos_s": {
                "uv": round(t_uv, 3),
                "horneado_cycles": round(t_bake, 3),
                "total": round(t_uv + t_bake + (t_fin - tv0), 3),
            },
            "archivos": {
                "albedo": str(ruta_albedo),
                "normal": str(ruta_normal),
                "orm": str(ruta_orm),
                "emision": str(ruta_emision),
                "tres": str(ruta_tres),
                "glb": str(ruta_glb_out),
            },
            "peso_mapas_mb": round(sum(pesos_bytes[k] for k in ("albedo", "normal", "orm", "emision")) / (1024 * 1024), 3),
            "peso_total_con_glb_mb": round(sum(pesos_bytes.values()) / (1024 * 1024), 3),
            "sha256_mapas": hashes,
            "densidad_uv": dens_vis,
            "auditor": {
                "resultado": aud["resultado"],
                "piezas_eval": aud["piezas_eval_densidad"],
                "piezas_fail": aud["piezas_fail"],
                "tasa_pass_pct": aud["tasa_pass_densidad_pct"],
                "rango_valido": aud["rango_valido"],
            },
            "composicion": {
                "id_mask_pct": comp["id_mask_pct"],
                "ao_media": comp["ao_media"],
                "curvatura_p95": comp["curvatura_p95"],
                "delta_e_naranja_chapa": comp["delta_e_naranja_chapa"],
                "identidad_conservada_pct": comp["identidad_conservada_pct"],
                "delta_e_id_p50": comp["delta_e_id_p50"],
                "cuerpo_lum_delta_pct": comp["cuerpo_lum_delta_pct"],
                "cuerpo_contraste_a": comp["cuerpo_contraste_a"],
                "cuerpo_contraste_c": comp["cuerpo_contraste_c"],
            },
        }
        (out_v / f"{stem_v}_metricas.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        resultados.append(resumen)
    return resultados


def _cargar_imagen_desde_glb_o_png(ruta: pathlib.Path, tmp_dir: pathlib.Path) -> Any:
    import struct
    import bpy  # type: ignore[import-not-found]

    if ruta.suffix.lower() in (".png", ".jpg", ".jpeg"):
        im_d = bpy.data.images.load(str(ruta), check_existing=False)
        im_d.colorspace_settings.name = "sRGB"
        return im_d
    data = ruta.read_bytes()
    off, gltf, bin_buf = 12, {}, b""
    while off + 8 <= len(data):
        clen, ctype = struct.unpack_from("<I4s", data, off)
        payload = data[off + 8 : off + 8 + clen]
        if ctype == b"JSON":
            gltf = json.loads(payload.decode("utf-8"))
        elif ctype.startswith(b"BIN"):
            bin_buf = payload
        off += 8 + clen
    mats = gltf.get("materials", [])
    texs = gltf.get("textures", [])
    imgs = gltf.get("images", [])
    bv_list = gltf.get("bufferViews", [])
    img_idx = 0
    if mats and "pbrMetallicRoughness" in mats[0] and "baseColorTexture" in mats[0]["pbrMetallicRoughness"]:
        ti = int(mats[0]["pbrMetallicRoughness"]["baseColorTexture"]["index"])
        img_idx = int(texs[ti]["source"])
    im = imgs[img_idx]
    bv = bv_list[int(im["bufferView"])]
    b0 = int(bv.get("byteOffset", 0))
    png_bytes = bin_buf[b0 : b0 + int(bv["byteLength"])]
    tmp_p = tmp_dir / f"_tmp_var_{ruta.stem}.png"
    tmp_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p.write_bytes(png_bytes)
    b_im = bpy.data.images.load(str(tmp_p), check_existing=False)
    b_im.colorspace_settings.name = "sRGB"
    return b_im


def hornear_variantes_misma_geometria(
    pieza_glb: str | pathlib.Path,
    variantes: list[tuple[Any, ...]],
    *,
    semilla: int = 101,
    tamano_atlas: int = 2048,
    familia: str | None = None,
) -> list[dict[str, Any]]:
    """Hornea una sola vez Cycles OPTIX (AO/Geo/Orig/Normal) y compone multiples variantes (ej. B + C poca/media/mucha)."""
    if not _en_blender():
        raise RuntimeError("hornear_variantes_misma_geometria debe ejecutarse dentro de Blender")
    import bmesh  # type: ignore[import-not-found]
    import bpy  # type: ignore[import-not-found]
    from mathutils import Vector  # type: ignore[import-not-found]
    from .materiales import construir_material_blender

    # Ejecuta la misma fase Blender hasta tener pases Cycles y luego _finalizar_desde_pases
    t0 = time.perf_counter()
    ruta_glb = pathlib.Path(pieza_glb).resolve()
    fam = familia or ("puentes" if "puente" in ruta_glb.stem.lower() or "kit_" in ruta_glb.stem.lower() else ("edificios" if "edif" in ruta_glb.stem.lower() else "unidades"))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(ruta_glb))
    scene = bpy.context.scene
    meshes = [o for o in scene.objects if o.type == "MESH" and len(o.data.polygons) > 0]

    z_min, z_max = float("inf"), float("-inf")
    area_tot = 0.0
    for o in meshes:
        mw = o.matrix_world
        for v in o.data.vertices:
            wz = (mw @ v.co).z
            if wz < z_min: z_min = wz
            if wz > z_max: z_max = wz
        area_tot += sum(p.area for p in o.data.polygons)
    if z_max <= z_min + 1e-4:
        z_max = z_min + 1.0

    orig_info_por_obj: dict[str, tuple[Any, tuple[float, float, float, float]]] = {}
    for o in meshes:
        mat0 = o.material_slots[0].material if o.material_slots else None
        orig_info_por_obj[o.name] = _extraer_imagen_base_material(mat0)
        uvs = o.data.uv_layers
        if len(uvs) == 0:
            uv_orig = uvs.new(name="UV_Orig")
        else:
            uv_orig = uvs[0]; uv_orig.name = "UV_Orig"
        uv_h = uvs["UVMap_Horneado"] if "UVMap_Horneado" in uvs else uvs.new(name="UVMap_Horneado")
        uvs.active = uv_h

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes: o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(48.0), island_margin=0.001, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.uv.average_islands_scale()
    bpy.ops.object.mode_set(mode="OBJECT")

    if fam == "unidades" and area_tot > 160.0:
        for o in meshes:
            _, es_under = clasificar_pieza_semanticamente(o.name)
            bm = bmesh.new(); bm.from_mesh(o.data)
            uv_layer = bm.loops.layers.uv.get("UVMap_Horneado")
            rot_m = o.matrix_world.to_3x3()
            if uv_layer is not None:
                for f in bm.faces:
                    wn = (rot_m @ f.normal).normalized()
                    if es_under or (wn.z < -0.25):
                        fc = Vector((0.0, 0.0))
                        for lp in f.loops: fc += lp[uv_layer].uv
                        fc /= max(1, len(f.loops))
                        for lp in f.loops: lp[uv_layer].uv = fc + (lp[uv_layer].uv - fc) * 0.30
            bm.to_mesh(o.data); bm.free()

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes: o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(margin_method="FRACTION", margin=0.0015, rotate=True, scale=True, shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    t_uv = time.perf_counter()

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes: o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.duplicate()
    proxies = [o for o in bpy.context.selected_objects if o.type == "MESH"]

    combo_cache: dict[tuple[str, str], Any] = {}
    for p in proxies:
        orig_name = p.name.rsplit(".", 1)[0] if "." in p.name and p.name.rsplit(".", 1)[1].isdigit() else p.name
        if orig_name not in orig_info_por_obj:
            cands = [k for k in orig_info_por_obj if p.name.startswith(k)]
            orig_name = max(cands, key=len) if cands else meshes[0].name
        orig_img, orig_col = orig_info_por_obj[orig_name]
        mat_id_name = p.material_slots[0].material.name if (p.material_slots and p.material_slots[0].material) else ""
        mat_cat, _ = clasificar_pieza_semanticamente(orig_name, mat_id_name)
        ckey = (orig_img.name if orig_img else f"COL_{round(orig_col[0],2)}_{round(orig_col[1],2)}_{round(orig_col[2],2)}", mat_cat)
        if ckey not in combo_cache:
            m = construir_material_blender(mat_cat, suciedad="media", semilla=semilla, nombre_blender=f"Bake_{mat_cat}_{len(combo_cache)}")
            m["_orig_img_name"] = orig_img.name if orig_img else ""
            m["_orig_col"] = list(orig_col)
            combo_cache[ckey] = m
        p.data.materials.clear(); p.data.materials.append(combo_cache[ckey])
        p.data.uv_layers.active = p.data.uv_layers["UVMap_Horneado"]

    bpy.ops.object.select_all(action="DESELECT")
    for p in proxies: p.select_set(True)
    bpy.context.view_layer.objects.active = proxies[0]
    bpy.ops.object.join()
    proxy = bpy.context.active_object
    proxy.name = "_BakeProxy"
    proxy.data.uv_layers.active = proxy.data.uv_layers["UVMap_Horneado"]
    for o in meshes: o.hide_render = True

    backend = _configurar_cycles_optix(scene, samples=16, semilla=semilla)
    bpy.ops.object.select_all(action="DESELECT")
    proxy.select_set(True)
    bpy.context.view_layer.objects.active = proxy

    def _crear_img(nombre: str, float_buf: bool = True) -> Any:
        im = bpy.data.images.new(nombre, width=tamano_atlas, height=tamano_atlas, alpha=False, float_buffer=float_buf)
        im.colorspace_settings.name = "Non-Color"
        return im

    def _fijar_target(img: Any) -> None:
        for slot in proxy.material_slots:
            m = slot.material
            if not m or not m.use_nodes: continue
            nt = m.node_tree
            tgt = nt.nodes.get("_BAKE_TARGET")
            if tgt is None:
                tgt = nt.nodes.new("ShaderNodeTexImage"); tgt.name = "_BAKE_TARGET"
            tgt.image = img; nt.nodes.active = tgt

    img_ao = _crear_img("BAKE_AO", True); _fijar_target(img_ao)
    bpy.ops.object.bake(type="AO")
    arr_ao = _extract_img_np(img_ao)[..., 0].copy()

    scene.cycles.samples = 1
    img_norm = _crear_img("BAKE_NORM", False); _fijar_target(img_norm)
    bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT")
    arr_norm = _extract_img_np(img_norm)[..., :3].copy()

    import numpy as np
    mats_proc = [s.material for s in proxy.material_slots if s.material]
    scene.cycles.samples = 1
    img_proc_alb = _crear_img("BAKE_PROC_ALB", True)
    for m in mats_proc:
        nt = m.node_tree
        out_n = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        em_n = nt.nodes.new("ShaderNodeEmission"); em_n.name = "_TEMP_EMIT"
        bc_in = bsdf.inputs["Base Color"]
        if bc_in.is_linked: nt.links.new(bc_in.links[0].from_socket, em_n.inputs["Color"])
        else: em_n.inputs["Color"].default_value = bc_in.default_value
        nt.links.new(em_n.outputs["Emission"], out_n.inputs["Surface"])
    _fijar_target(img_proc_alb); bpy.ops.object.bake(type="EMIT")
    arr_proc_alb = _extract_img_np(img_proc_alb)[..., :3].copy()

    img_proc_rme = _crear_img("BAKE_PROC_RME", True)
    for m in mats_proc:
        nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        em_n = nt.nodes["_TEMP_EMIT"]; comb = nt.nodes.new("ShaderNodeCombineColor"); comb.name = "_TEMP_COMB"
        r_in = bsdf.inputs["Roughness"]
        if r_in.is_linked: nt.links.new(r_in.links[0].from_socket, comb.inputs["Red"])
        else: comb.inputs["Red"].default_value = r_in.default_value
        comb.inputs["Green"].default_value = float(bsdf.inputs["Metallic"].default_value)
        e_str = float(bsdf.inputs["Emission Strength"].default_value)
        comb.inputs["Blue"].default_value = min(1.0, e_str / 3.2) if e_str > 0.0 else 0.0
        nt.links.new(comb.outputs["Color"], em_n.inputs["Color"])
    _fijar_target(img_proc_rme); bpy.ops.object.bake(type="EMIT")
    arr_rme = _extract_img_np(img_proc_rme)[..., :3].copy()

    arr_proc_emit = np.zeros_like(arr_proc_alb)
    emit_mask_bin = arr_rme[..., 2] > 0.05
    if np.any(emit_mask_bin):
        for ch in range(3):
            arr_proc_emit[..., ch] = np.where(emit_mask_bin, arr_proc_alb[..., ch] * np.clip(arr_rme[..., 2] * 1.4, 0.0, 1.5), 0.0)

    scene.cycles.samples = 4
    img_orig = _crear_img("BAKE_ORIG", True)
    tex_nodes_orig: list[Any] = []
    for m in mats_proc:
        nt = m.node_tree; em_n = nt.nodes["_TEMP_EMIT"]
        while em_n.inputs["Color"].links: nt.links.remove(em_n.inputs["Color"].links[0])
        orig_img_name = m.get("_orig_img_name", "")
        orig_col = m.get("_orig_col", [0.35, 0.38, 0.40, 1.0])
        if orig_img_name and orig_img_name in bpy.data.images:
            uv_n = nt.nodes.new("ShaderNodeUVMap"); uv_n.uv_map = "UV_Orig"
            tex_o = nt.nodes.new("ShaderNodeTexImage"); tex_o.image = bpy.data.images[orig_img_name]; tex_o.interpolation = "Closest"
            nt.links.new(uv_n.outputs["UV"], tex_o.inputs["Vector"])
            nt.links.new(tex_o.outputs["Color"], em_n.inputs["Color"])
            tex_nodes_orig.append(tex_o)
        else:
            em_n.inputs["Color"].default_value = tuple(orig_col)
    _fijar_target(img_orig); bpy.ops.object.bake(type="EMIT")
    arr_orig = _extract_img_np(img_orig)[..., :3].copy()

    # Hornear mapas ORIG adicionales para variantes de pintura que sobrescriben textura (glb o png)
    cache_orig_vars: dict[str, Any] = {}
    variantes_norm: list[tuple[Any, ...]] = []
    for item_v in variantes:
        if len(item_v) > 4 and item_v[4] is not None:
            ov_path = pathlib.Path(item_v[4]).resolve()
            ov_key = str(ov_path)
            if ov_key not in cache_orig_vars:
                ov_img = _cargar_imagen_desde_glb_o_png(ov_path, pathlib.Path(item_v[3]))
                for tx_n in tex_nodes_orig:
                    tx_n.image = ov_img
                _fijar_target(img_orig); bpy.ops.object.bake(type="EMIT")
                cache_orig_vars[ov_key] = _extract_img_np(img_orig)[..., :3].copy()
            variantes_norm.append((item_v[0], item_v[1], item_v[2], item_v[3], cache_orig_vars[ov_key], item_v[5] if len(item_v) > 5 else None))
        else:
            variantes_norm.append(item_v)

    scene.cycles.samples = 1
    img_geo = _crear_img("BAKE_GEO", True)
    mat_geo = bpy.data.materials.new("_GEO_MAT"); mat_geo.use_nodes = True
    nt_g = mat_geo.node_tree; nt_g.nodes.clear()
    g_out = nt_g.nodes.new("ShaderNodeOutputMaterial"); g_em = nt_g.nodes.new("ShaderNodeEmission")
    g_comb = nt_g.nodes.new("ShaderNodeCombineColor"); geom_n = nt_g.nodes.new("ShaderNodeNewGeometry")
    sep_pos = nt_g.nodes.new("ShaderNodeSeparateXYZ"); sep_nrm = nt_g.nodes.new("ShaderNodeSeparateXYZ")
    mr_z = nt_g.nodes.new("ShaderNodeMapRange"); mr_z.inputs["From Min"].default_value = float(z_min); mr_z.inputs["From Max"].default_value = float(z_max)
    mr_nz = nt_g.nodes.new("ShaderNodeMapRange"); mr_nz.inputs["From Min"].default_value = -1.0; mr_nz.inputs["From Max"].default_value = 1.0
    tgt_g = nt_g.nodes.new("ShaderNodeTexImage"); tgt_g.image = img_geo; nt_g.nodes.active = tgt_g
    nt_g.links.new(geom_n.outputs["Pointiness"], g_comb.inputs["Red"])
    nt_g.links.new(geom_n.outputs["Position"], sep_pos.inputs["Vector"]); nt_g.links.new(sep_pos.outputs["Z"], mr_z.inputs["Value"]); nt_g.links.new(mr_z.outputs["Result"], g_comb.inputs["Green"])
    nt_g.links.new(geom_n.outputs["Normal"], sep_nrm.inputs["Vector"]); nt_g.links.new(sep_nrm.outputs["Z"], mr_nz.inputs["Value"]); nt_g.links.new(mr_nz.outputs["Result"], g_comb.inputs["Blue"])
    nt_g.links.new(g_comb.outputs["Color"], g_em.inputs["Color"]); nt_g.links.new(g_em.outputs["Emission"], g_out.inputs["Surface"])
    proxy.data.materials.clear(); proxy.data.materials.append(mat_geo)
    bpy.ops.object.bake(type="EMIT")
    arr_geo = _extract_img_np(img_geo)[..., :3].copy()
    t_bake = time.perf_counter()

    return _finalizar_desde_pases(
        ruta_glb=ruta_glb, meshes=meshes, proxy=proxy, fam=fam, semilla=semilla,
        tamano_atlas=tamano_atlas, backend=backend, t_uv=t_uv - t0, t_bake=t_bake - t_uv,
        t_inicio_total=t0, arr_ao=arr_ao, arr_geo=arr_geo, arr_orig=arr_orig,
        arr_proc_alb=arr_proc_alb, arr_rme=arr_rme, arr_proc_emit=arr_proc_emit,
        arr_norm=arr_norm, variantes=variantes_norm,
    )


def hornear(
    pieza_glb: str | pathlib.Path,
    estilo: str = "render3d",
    suciedad: str = "media",
    semilla: int = 101,
    *,
    carpeta_salida: str | pathlib.Path | None = None,
    tamano_atlas: int = 2048,
    prefijo: str | None = None,
    familia: str | None = None,
    blender_exe: str | pathlib.Path = BLENDER_EXE_DEFECTO,
) -> dict[str, Any]:
    """Punto de entrada unificado: hornea pieza GLB en Blender sin ventana (directo o por subproceso)."""
    ruta = pathlib.Path(pieza_glb).resolve()
    out = pathlib.Path(carpeta_salida).resolve() if carpeta_salida else (ruta.parent / f"horneado_{ruta.stem}_{suciedad}_{semilla}")
    if _en_blender():
        return _hornear_en_blender(
            ruta,
            out,
            estilo=estilo,
            suciedad=suciedad,
            semilla=semilla,
            tamano_atlas=tamano_atlas,
            prefijo=prefijo,
            familia=familia,
        )

    pkg_parent = str(pathlib.Path(__file__).resolve().parent.parent)
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
        res_json = pathlib.Path(tf.name)
    script = (
        "import sys, json; "
        f"sys.path.insert(0, {pkg_parent!r}); "
        "from texturizador_blender.horneador import _hornear_en_blender; "
        f"r = _hornear_en_blender({str(ruta)!r}, {str(out)!r}, estilo={estilo!r}, suciedad={suciedad!r}, "
        f"semilla={int(semilla)}, tamano_atlas={int(tamano_atlas)}, prefijo={prefijo!r}, familia={familia!r}); "
        f"open({str(res_json)!r}, 'w', encoding='utf-8').write(json.dumps(r))"
    )
    proc = subprocess.run(
        [str(blender_exe), "-b", "--factory-startup", "--disable-autoexec", "--python-expr", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        if proc.returncode != 0 or not res_json.is_file() or res_json.stat().st_size == 0:
            raise RuntimeError(f"Blender fallo ({proc.returncode}):\n{proc.stderr[-1200:]}\n{proc.stdout[-1200:]}")
        return json.loads(res_json.read_text(encoding="utf-8"))
    finally:
        if res_json.is_file():
            res_json.unlink(missing_ok=True)
