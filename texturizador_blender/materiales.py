"""Biblioteca de 22 materiales PBR procedurales para Blender 5.2 (sin imagenes externas).

Todos los materiales se construyen por nodos de Blender y aceptan:
- ``suciedad``: ``"poca"`` (0.20), ``"media"`` (0.55), ``"mucha"`` (0.90)
- ``semilla``: entero determinista para desplazar coordenadas procedurales
- ``color_acento``: override opcional RGBA lineal para acentos de faccion ATLAS
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

RUTA_PALETAS = pathlib.Path(__file__).resolve().parent.parent.parent / "texturizador" / "paletas.json"

NIVEL_SUCIEDAD: dict[str, float] = {
    "poca": 0.20,
    "media": 0.55,
    "mucha": 0.90,
}


def srgb_a_lineal(rgb: tuple[int, int, int] | list[int]) -> tuple[float, float, float, float]:
    """Convierte sRGB 0..255 a RGBA lineal 0..1 para Blender."""
    out: list[float] = []
    for c in rgb[:3]:
        v = max(0.0, min(1.0, float(c) / 255.0))
        lin = v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        out.append(lin)
    return (out[0], out[1], out[2], 1.0)


def cargar_paletas() -> dict[str, Any]:
    return json.loads(RUTA_PALETAS.read_text(encoding="utf-8"))


# Catalogo declarativo de los 22 materiales PBR del estilo industrial ATLAS
CATALOGO_MATERIALES: dict[str, dict[str, Any]] = {
    "chapa_lisa": {"tipo": "metal_pintado", "base": (88, 98, 104), "metallic": 0.16, "rough": 0.54, "bump": 0.08, "escala": 22.0, "patron": "grano_laminado"},
    "chapa_corrugada": {"tipo": "metal_corrugado", "base": (72, 84, 92), "metallic": 0.24, "rough": 0.56, "bump": 0.28, "escala": 14.0, "patron": "ondas"},
    "chapa_remaches": {"tipo": "armor_remaches", "base": (74, 84, 92), "metallic": 0.14, "rough": 0.56, "bump": 0.15, "escala": 4.2, "patron": "paneles_remaches"},
    "acero_desnudo": {"tipo": "metal_puro", "base": (132, 144, 150), "metallic": 0.90, "rough": 0.34, "bump": 0.10, "escala": 36.0, "patron": "cepillado"},
    "acero_oxidado": {"tipo": "oxido", "base": (134, 66, 36), "metallic": 0.18, "rough": 0.86, "bump": 0.42, "escala": 26.0, "patron": "corrosivo"},
    "pintura_atlas_naranja": {"tipo": "esmalte_atlas", "base": (216, 96, 30), "metallic": 0.08, "rough": 0.52, "bump": 0.10, "escala": 18.0, "patron": "esmalte_industrial"},
    "pintura_atlas_gris": {"tipo": "esmalte_atlas", "base": (74, 84, 92), "metallic": 0.12, "rough": 0.56, "bump": 0.14, "escala": 16.0, "patron": "paneles_suaves"},
    "pintura_desconchada_naranja": {"tipo": "desconchado", "base": (207, 92, 33), "metallic": 0.10, "rough": 0.56, "bump": 0.20, "escala": 14.0, "patron": "lascas"},
    "pintura_desconchada_gris": {"tipo": "desconchado", "base": (66, 76, 84), "metallic": 0.14, "rough": 0.58, "bump": 0.18, "escala": 14.0, "patron": "lascas"},
    "hormigon": {"tipo": "mineral", "base": (134, 136, 128), "metallic": 0.0, "rough": 0.86, "bump": 0.30, "escala": 24.0, "patron": "hormigon"},
    "hormigon_armado": {"tipo": "mineral_humedo", "base": (118, 120, 112), "metallic": 0.02, "rough": 0.82, "bump": 0.36, "escala": 16.0, "patron": "encofrado"},
    "ladrillo": {"tipo": "mamposteria", "base": (146, 76, 54), "metallic": 0.0, "rough": 0.88, "bump": 0.42, "escala": 6.5, "patron": "ladrillo"},
    "asfalto": {"tipo": "pavimento", "base": (50, 52, 55), "metallic": 0.0, "rough": 0.84, "bump": 0.34, "escala": 48.0, "patron": "asfalto"},
    "vidrio_sucio": {"tipo": "vidrio", "base": (26, 56, 70), "metallic": 0.15, "rough": 0.20, "bump": 0.05, "escala": 16.0, "patron": "polvo_borde"},
    "goma": {"tipo": "elastomero", "base": (26, 30, 33), "metallic": 0.0, "rough": 0.78, "bump": 0.28, "escala": 28.0, "patron": "banda_goma"},
    "cable_forrado": {"tipo": "trenza", "base": (38, 42, 46), "metallic": 0.10, "rough": 0.68, "bump": 0.30, "escala": 40.0, "patron": "ondas_cable"},
    "cobre_bobina": {"tipo": "metal_puro", "base": (132, 82, 54), "metallic": 0.90, "rough": 0.36, "bump": 0.20, "escala": 32.0, "patron": "bobinado"},
    "luz_cian_emisiva": {"tipo": "emisivo", "base": (54, 206, 245), "metallic": 0.05, "rough": 0.18, "bump": 0.04, "escala": 20.0, "patron": "optica", "emision": (54, 206, 245), "emision_fuerza": 3.2},
    "amarillo_peligro_franjas": {"tipo": "franjas", "base": (228, 166, 36), "metallic": 0.18, "rough": 0.48, "bump": 0.14, "escala": 9.0, "patron": "chevron_aviso"},
    "naranja_baliza": {"tipo": "emisivo", "base": (224, 134, 40), "metallic": 0.08, "rough": 0.25, "bump": 0.06, "escala": 18.0, "patron": "optica", "emision": (224, 134, 40), "emision_fuerza": 2.4},
    "hierro_fundido": {"tipo": "metal_oscuro", "base": (34, 40, 45), "metallic": 0.34, "rough": 0.70, "bump": 0.24, "escala": 30.0, "patron": "fundicion"},
    "hollin_escape": {"tipo": "carbon", "base": (22, 24, 26), "metallic": 0.05, "rough": 0.92, "bump": 0.22, "escala": 22.0, "patron": "hollin"},
}


def listar_materiales() -> list[str]:
    """Devuelve los nombres ordenados de los 22 materiales PBR de la biblioteca."""
    return list(CATALOGO_MATERIALES.keys())


def construir_material_blender(
    nombre_mat: str,
    *,
    suciedad: str = "media",
    semilla: int = 101,
    color_override: tuple[int, int, int] | None = None,
    nombre_blender: str | None = None,
) -> Any:
    """Construye un ``bpy.types.Material`` procedural completo (Color, Roughness, Metallic, Normal, Emission)."""
    import bpy  # type: ignore[import-not-found]

    if nombre_mat not in CATALOGO_MATERIALES:
        raise ValueError(f"Material desconocido: {nombre_mat!r}")
    spec = CATALOGO_MATERIALES[nombre_mat]
    suc = float(NIVEL_SUCIEDAD.get(suciedad, 0.55))
    col_base = srgb_a_lineal(color_override or spec["base"])
    col_oxido = srgb_a_lineal((118, 56, 30))
    col_mugre = srgb_a_lineal((38, 36, 32))
    col_acero = srgb_a_lineal((148, 158, 164))

    mat_name = nombre_blender or f"PBR_{nombre_mat}_{suciedad}_{semilla}"
    if mat_name in bpy.data.materials:
        bpy.data.materials.remove(bpy.data.materials[mat_name])

    mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (920, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (620, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Coordenadas 3D de objeto desplazadas deterministamente por la semilla
    texcoord = nodes.new("ShaderNodeTexCoord")
    texcoord.location = (-980, 0)
    mapping = nodes.new("ShaderNodeMapping")
    mapping.location = (-780, 0)
    off = ((int(semilla) * 73) % 997) * 0.137
    mapping.inputs["Location"].default_value = (off, off * 0.71, off * 0.43)
    links.new(texcoord.outputs["Object"], mapping.inputs["Vector"])

    vec_in = mapping.outputs["Vector"]
    escala = float(spec["escala"])

    # 1) Micro-grano base (fBm de 2 frecuencias para look 'render 3D pixel fino')
    noise_macro = nodes.new("ShaderNodeTexNoise")
    noise_macro.location = (-520, 260)
    noise_macro.inputs["Scale"].default_value = escala * 0.35
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.62
    links.new(vec_in, noise_macro.inputs["Vector"])

    noise_micro = nodes.new("ShaderNodeTexNoise")
    noise_micro.location = (-520, 20)
    noise_micro.inputs["Scale"].default_value = escala * 2.8
    noise_micro.inputs["Detail"].default_value = 8.0
    noise_micro.inputs["Roughness"].default_value = 0.72
    links.new(vec_in, noise_micro.inputs["Vector"])

    # 2) Patron estructural especifico del material
    patron = spec["patron"]
    height_socket = noise_micro.outputs["Fac"]
    detail_col_mix = nodes.new("ShaderNodeMix")
    detail_col_mix.data_type = "RGBA"
    detail_col_mix.location = (-40, 260)
    col_hi = tuple(min(1.0, c * 1.18 + 0.02) for c in col_base[:3]) + (1.0,)
    col_lo = tuple(max(0.0, c * 0.74) for c in col_base[:3]) + (1.0,)
    detail_col_mix.inputs[6].default_value = col_lo
    detail_col_mix.inputs[7].default_value = col_hi

    if patron in ("ondas", "ondas_cable", "bobinado"):
        wave = nodes.new("ShaderNodeTexWave")
        wave.location = (-520, -240)
        wave.wave_type = "BANDS"
        wave.bands_direction = "X" if patron == "ondas" else "Z"
        wave.inputs["Scale"].default_value = escala * 0.55
        wave.inputs["Distortion"].default_value = 0.6 if patron == "ondas" else 0.25
        links.new(vec_in, wave.inputs["Vector"])
        links.new(wave.outputs["Fac"], detail_col_mix.inputs[0])
        height_socket = wave.outputs["Fac"]
    elif patron in ("paneles_remaches", "paneles_suaves", "encofrado"):
        vor = nodes.new("ShaderNodeTexVoronoi")
        vor.location = (-520, -240)
        vor.feature = "DISTANCE_TO_EDGE"
        vor.inputs["Scale"].default_value = escala * 0.45
        vor.inputs["Randomness"].default_value = 0.04 if patron != "encofrado" else 0.16
        links.new(vec_in, vor.inputs["Vector"])
        ramp_p = nodes.new("ShaderNodeValToRGB")
        ramp_p.location = (-300, -240)
        ramp_p.color_ramp.elements[0].position = 0.0
        ramp_p.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ramp_p.color_ramp.elements[1].position = 0.045
        ramp_p.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        links.new(vor.outputs["Distance"], ramp_p.inputs["Fac"])
        links.new(ramp_p.outputs["Color"], detail_col_mix.inputs[0])
        height_socket = ramp_p.outputs["Color"]
    elif patron == "ladrillo":
        brk = nodes.new("ShaderNodeTexBrick")
        brk.location = (-520, -240)
        brk.inputs["Scale"].default_value = escala
        brk.inputs["Mortar Size"].default_value = 0.03
        brk.inputs["Color1"].default_value = col_base
        brk.inputs["Color2"].default_value = col_lo
        brk.inputs["Mortar"].default_value = srgb_a_lineal((78, 74, 68))
        links.new(vec_in, brk.inputs["Vector"])
        links.new(brk.outputs["Fac"], detail_col_mix.inputs[0])
        height_socket = brk.outputs["Fac"]
    elif patron == "chevron_aviso":
        wave = nodes.new("ShaderNodeTexWave")
        wave.location = (-520, -240)
        wave.wave_type = "BANDS"
        wave.bands_direction = "DIAGONAL"
        wave.wave_profile = "SAW"
        wave.inputs["Scale"].default_value = escala * 0.45
        links.new(vec_in, wave.inputs["Vector"])
        ramp_c = nodes.new("ShaderNodeValToRGB")
        ramp_c.location = (-300, -240)
        ramp_c.color_ramp.interpolation = "CONSTANT"
        ramp_c.color_ramp.elements[0].position = 0.0
        ramp_c.color_ramp.elements[0].color = srgb_a_lineal((24, 26, 28))
        e1 = ramp_c.color_ramp.elements.new(0.48)
        e1.color = col_base
        links.new(wave.outputs["Fac"], ramp_c.inputs["Fac"])
        detail_col_mix.inputs[6].default_value = srgb_a_lineal((24, 26, 28))
        detail_col_mix.inputs[7].default_value = col_base
        links.new(wave.outputs["Fac"], detail_col_mix.inputs[0])
        height_socket = noise_micro.outputs["Fac"]
    elif patron in ("lascas", "corrosivo", "fundicion", "asfalto"):
        vor = nodes.new("ShaderNodeTexVoronoi")
        vor.location = (-520, -240)
        vor.inputs["Scale"].default_value = escala * (1.2 if patron == "asfalto" else 0.7)
        links.new(vec_in, vor.inputs["Vector"])
        links.new(vor.outputs["Distance"], detail_col_mix.inputs[0])
        height_socket = vor.outputs["Distance"]
    else:
        links.new(noise_macro.outputs["Fac"], detail_col_mix.inputs[0])

    # 3) Modulacion de grano micro sobre color base
    grain_mix = nodes.new("ShaderNodeMix")
    grain_mix.data_type = "RGBA"
    grain_mix.location = (160, 260)
    grain_mix.inputs[0].default_value = 0.24
    links.new(detail_col_mix.outputs[2], grain_mix.inputs[6])
    links.new(noise_micro.outputs["Color"], grain_mix.inputs[7])

    # 4) Suciedad/oxido geometrico mediante Pointiness + ruido segun nivel 'suciedad'
    geom = nodes.new("ShaderNodeNewGeometry")
    geom.location = (-520, -480)
    ramp_edge = nodes.new("ShaderNodeValToRGB")
    ramp_edge.location = (-280, -480)
    ramp_edge.color_ramp.elements[0].position = 0.51
    ramp_edge.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    ramp_edge.color_ramp.elements[1].position = 0.57
    ramp_edge.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(geom.outputs["Pointiness"], ramp_edge.inputs["Fac"])

    mix_dirt = nodes.new("ShaderNodeMix")
    mix_dirt.data_type = "RGBA"
    mix_dirt.location = (360, 260)
    links.new(grain_mix.outputs[2], mix_dirt.inputs[6])
    mix_dirt.inputs[7].default_value = col_oxido if patron == "lascas" else col_mugre

    ramp_dirt = nodes.new("ShaderNodeValToRGB")
    ramp_dirt.location = (120, -20)
    ramp_dirt.color_ramp.elements[0].position = max(0.15, 0.72 - 0.45 * suc)
    ramp_dirt.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    ramp_dirt.color_ramp.elements[1].position = min(0.95, 0.92 - 0.30 * suc)
    ramp_dirt.color_ramp.elements[1].color = (min(1.0, 0.30 + 0.70 * suc), min(1.0, 0.30 + 0.70 * suc), min(1.0, 0.30 + 0.70 * suc), 1.0)
    links.new(noise_macro.outputs["Fac"], ramp_dirt.inputs["Fac"])
    links.new(ramp_dirt.outputs["Color"], mix_dirt.inputs[0])

    # Edge wear (acero en aristas en metales pintados)
    mix_edge = nodes.new("ShaderNodeMix")
    mix_edge.data_type = "RGBA"
    mix_edge.location = (480, 260)
    links.new(mix_dirt.outputs[2], mix_edge.inputs[6])
    mix_edge.inputs[7].default_value = col_acero
    math_edge = nodes.new("ShaderNodeMath")
    math_edge.operation = "MULTIPLY"
    math_edge.location = (220, -480)
    edge_strength = 0.75 if spec["tipo"] in ("desconchado", "armor_remaches", "esmalte_atlas") else 0.25
    math_edge.inputs[1].default_value = edge_strength * (0.55 + 0.45 * suc)
    links.new(ramp_edge.outputs["Color"], math_edge.inputs[0])
    links.new(math_edge.outputs["Value"], mix_edge.inputs[0])

    links.new(mix_edge.outputs[2], bsdf.inputs["Base Color"])

    # 5) Roughness y Metallic variables
    bsdf.inputs["Metallic"].default_value = float(spec["metallic"])
    ramp_rough = nodes.new("ShaderNodeValToRGB")
    ramp_rough.location = (320, -160)
    r_base = float(spec["rough"])
    r_min = max(0.08, r_base - 0.16)
    r_max = min(0.98, r_base + 0.18 + 0.12 * suc)
    ramp_rough.color_ramp.elements[0].position = 0.2
    ramp_rough.color_ramp.elements[0].color = (r_min, r_min, r_min, 1.0)
    ramp_rough.color_ramp.elements[1].position = 0.85
    ramp_rough.color_ramp.elements[1].color = (r_max, r_max, r_max, 1.0)
    links.new(noise_micro.outputs["Fac"], ramp_rough.inputs["Fac"])
    links.new(ramp_rough.outputs["Color"], bsdf.inputs["Roughness"])

    # 6) Relieve real (Bump -> Normal)
    bump = nodes.new("ShaderNodeBump")
    bump.location = (380, -340)
    bump.inputs["Strength"].default_value = float(spec["bump"])
    bump.inputs["Distance"].default_value = 0.025
    links.new(height_socket, bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # 7) Emision en materiales emisivos (visor cian, baliza)
    if "emision" in spec:
        bsdf.inputs["Emission Color"].default_value = srgb_a_lineal(spec["emision"])
        bsdf.inputs["Emission Strength"].default_value = float(spec.get("emision_fuerza", 2.5))
    else:
        bsdf.inputs["Emission Strength"].default_value = 0.0

    return mat
