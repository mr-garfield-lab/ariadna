"""Materiales modernos de ingenieria pesada (estilo Ref 02/03) sobre texturizador_blender."""

from __future__ import annotations

import pathlib
import sys
from typing import Any

import bpy  # type: ignore[import-not-found]

CARPETA_TEXT_BLENDER = pathlib.Path(__file__).resolve().parents[1] / "texturizador_blender"
if str(CARPETA_TEXT_BLENDER) not in sys.path:
    sys.path.insert(0, str(CARPETA_TEXT_BLENDER))

from texturizador_blender.materiales import construir_material_blender, srgb_a_lineal  # noqa: E402

CATALOGO_PALETA_KIT: dict[str, dict[str, Any]] = {
    "gris_carcasa_medio": {
        "base_mat": "chapa_lisa",
        "rgb": (116, 124, 134),
        "metallic": 0.38,
        "rough": 0.42,
        "ao_fuerza": 0.42,
        "borde_fuerza": 0.22,
    },
    "gris_carcasa_claro": {
        "base_mat": "chapa_lisa",
        "rgb": (152, 160, 170),
        "metallic": 0.42,
        "rough": 0.38,
        "ao_fuerza": 0.38,
        "borde_fuerza": 0.20,
    },
    "gris_estructura": {
        "base_mat": "acero_desnudo",
        "rgb": (62, 68, 76),
        "metallic": 0.62,
        "rough": 0.44,
        "ao_fuerza": 0.45,
        "borde_fuerza": 0.24,
    },
    "acero_mecanizado": {
        "base_mat": "acero_desnudo",
        "rgb": (188, 196, 206),
        "metallic": 0.90,
        "rough": 0.24,
        "ao_fuerza": 0.32,
        "borde_fuerza": 0.16,
    },
    "naranja_atlas": {
        "base_mat": "pintura_atlas_naranja",
        "rgb": (232, 122, 28),
        "metallic": 0.12,
        "rough": 0.42,
        "ao_fuerza": 0.38,
        "borde_fuerza": 0.18,
    },
    "cobre_conducto": {
        "base_mat": "cobre_bobina",
        "rgb": (208, 120, 42),
        "metallic": 0.86,
        "rough": 0.30,
        "ao_fuerza": 0.32,
        "borde_fuerza": 0.15,
    },
    "azul_energia": {
        "base_mat": "luz_cian_emisiva",
        "rgb": (18, 168, 255),
        "metallic": 0.05,
        "rough": 0.16,
        "ao_fuerza": 0.0,
        "borde_fuerza": 0.0,
        "emision_rgb": (18, 168, 255),
        "emision_fuerza": 4.8,
    },
    "azul_energia_nucleo": {
        "base_mat": "luz_cian_emisiva",
        "rgb": (135, 225, 255),
        "metallic": 0.0,
        "rough": 0.10,
        "ao_fuerza": 0.0,
        "borde_fuerza": 0.0,
        "emision_rgb": (135, 225, 255),
        "emision_fuerza": 9.5,
    },
    "goma_cable": {
        "base_mat": "cable_forrado",
        "rgb": (42, 46, 52),
        "metallic": 0.08,
        "rough": 0.72,
        "ao_fuerza": 0.35,
        "borde_fuerza": 0.08,
    },
    "aviso_amarillo": {
        "base_mat": "amarillo_peligro_franjas",
        "rgb": (232, 174, 36),
        "metallic": 0.16,
        "rough": 0.46,
        "ao_fuerza": 0.34,
        "borde_fuerza": 0.15,
    },
    "gris_carbon": {
        "base_mat": "chapa_lisa",
        "rgb": (78, 84, 94),
        "metallic": 0.72,
        "rough": 0.36,
        "ao_fuerza": 0.38,
        "borde_fuerza": 0.30,
        "suciedad": "poca",
    },
    "gris_carbon_claro": {
        "base_mat": "chapa_lisa",
        "rgb": (114, 122, 134),
        "metallic": 0.68,
        "rough": 0.34,
        "ao_fuerza": 0.34,
        "borde_fuerza": 0.28,
        "suciedad": "poca",
    },
    "gris_acero_oscuro": {
        "base_mat": "acero_desnudo",
        "rgb": (56, 62, 70),
        "metallic": 0.80,
        "rough": 0.32,
        "ao_fuerza": 0.36,
        "borde_fuerza": 0.26,
        "suciedad": "poca",
    },
    "naranja_vivo": {
        "base_mat": "pintura_atlas_naranja",
        "rgb": (255, 114, 10),
        "metallic": 0.08,
        "rough": 0.34,
        "ao_fuerza": 0.22,
        "borde_fuerza": 0.22,
        "suciedad": "poca",
    },
    "azul_plasma": {
        "base_mat": "luz_cian_emisiva",
        "rgb": (0, 90, 255),
        "metallic": 0.04,
        "rough": 0.14,
        "ao_fuerza": 0.0,
        "borde_fuerza": 0.0,
        "emision_rgb": (0, 96, 255),
        "emision_fuerza": 2.1,
    },
    "azul_plasma_centro": {
        "base_mat": "luz_cian_emisiva",
        "rgb": (12, 165, 255),
        "metallic": 0.0,
        "rough": 0.10,
        "ao_fuerza": 0.0,
        "borde_fuerza": 0.0,
        "emision_rgb": (12, 165, 255),
        "emision_fuerza": 2.6,
    },
}


def _enriquecer_ao_y_calibracion(mat: Any, spec: dict[str, Any]) -> Any:
    """Inyecta ShaderNodeAmbientOcclusion + contraste de aristas sobre el arbol del texturizador."""
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return mat

    base_rgb = srgb_a_lineal(spec["rgb"])
    bsdf.inputs["Metallic"].default_value = float(spec["metallic"])

    # Modulación de roughness respecto al centro del perfil pedido
    r_target = float(spec["rough"])
    r_inp = bsdf.inputs["Roughness"]
    if r_inp.is_linked:
        src_r = r_inp.links[0].from_socket
        ramp = nodes.new("ShaderNodeMapRange")
        ramp.location = (470, -160)
        ramp.inputs["From Min"].default_value = 0.0
        ramp.inputs["From Max"].default_value = 1.0
        ramp.inputs["To Min"].default_value = max(0.06, r_target - 0.12)
        ramp.inputs["To Max"].default_value = min(0.95, r_target + 0.12)
        links.new(src_r, ramp.inputs["Value"])
        links.new(ramp.outputs["Result"], r_inp)
    else:
        r_inp.default_value = r_target

    if "emision_rgb" in spec:
        col_em = srgb_a_lineal(spec["emision_rgb"])
        bsdf.inputs["Base Color"].default_value = col_em
        bsdf.inputs["Emission Color"].default_value = col_em
        bsdf.inputs["Emission Strength"].default_value = float(spec["emision_fuerza"])
        return mat

    # Emisivo desactivado en metales/pintura y realce de oclusión en grietas
    bsdf.inputs["Emission Strength"].default_value = 0.0
    bc_inp = bsdf.inputs["Base Color"]
    src_bc = bc_inp.links[0].from_socket if bc_inp.is_linked else None

    if src_bc is not None and float(spec.get("ao_fuerza", 0.0)) > 0.0:
        ao = nodes.new("ShaderNodeAmbientOcclusion")
        ao.samples = 8
        ao.inside = False
        ao.only_local = False
        ao.location = (380, 420)
        ao.inputs["Distance"].default_value = 0.45
        links.new(src_bc, ao.inputs["Color"])

        ao_oscuro = tuple(c * 0.32 for c in base_rgb[:3]) + (1.0,)
        mix_ao = nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.location = (520, 320)
        mix_ao.inputs[6].default_value = ao_oscuro
        links.new(src_bc, mix_ao.inputs[7])

        # Factor de mezcla combina AO y fuerza del material
        ramp_ao = nodes.new("ShaderNodeValToRGB")
        ramp_ao.location = (450, 480)
        ramp_ao.color_ramp.elements[0].position = 0.25
        fac_lo = max(0.0, 1.0 - float(spec["ao_fuerza"]))
        ramp_ao.color_ramp.elements[0].color = (fac_lo, fac_lo, fac_lo, 1.0)
        ramp_ao.color_ramp.elements[1].position = 0.92
        ramp_ao.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        links.new(ao.outputs["AO"], ramp_ao.inputs["Fac"])
        links.new(ramp_ao.outputs["Color"], mix_ao.inputs[0])

        # Destello mecanizado en aristas usando Geometry.Pointiness
        geom = nodes.new("ShaderNodeNewGeometry")
        geom.location = (220, 560)
        ramp_pt = nodes.new("ShaderNodeValToRGB")
        ramp_pt.location = (400, 560)
        ramp_pt.color_ramp.elements[0].position = 0.525
        ramp_pt.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ramp_pt.color_ramp.elements[1].position = 0.575
        bf = float(spec.get("borde_fuerza", 0.20))
        ramp_pt.color_ramp.elements[1].color = (bf, bf, bf, 1.0)
        links.new(geom.outputs["Pointiness"], ramp_pt.inputs["Fac"])

        mix_pt = nodes.new("ShaderNodeMix")
        mix_pt.data_type = "RGBA"
        mix_pt.location = (580, 260)
        links.new(mix_ao.outputs[2], mix_pt.inputs[6])
        mix_pt.inputs[7].default_value = srgb_a_lineal((205, 214, 224))
        links.new(ramp_pt.outputs["Color"], mix_pt.inputs[0])
        links.new(mix_pt.outputs[2], bc_inp)

    return mat


def obtener_material_kit(nombre: str, *, suciedad: str = "poca", semilla: int = 2026) -> Any:
    """Devuelve (o crea y cachea en bpy.data.materials) un material del kit."""
    if nombre not in CATALOGO_PALETA_KIT:
        raise KeyError(f"Material kit desconocido: {nombre!r}. Opciones: {sorted(CATALOGO_PALETA_KIT)}")
    mat_name = f"KIT_{nombre}"
    existente = bpy.data.materials.get(mat_name)
    if existente is not None:
        return existente
    spec = CATALOGO_PALETA_KIT[nombre]
    mat = construir_material_blender(
        spec["base_mat"],
        suciedad=str(spec.get("suciedad", suciedad)),
        semilla=semilla,
        color_override=spec["rgb"],
        nombre_blender=mat_name,
    )
    return _enriquecer_ao_y_calibracion(mat, spec)


def construir_paleta_kit(*, suciedad: str = "poca", semilla: int = 2026) -> dict[str, Any]:
    """Inicializa todos los materiales de la paleta moderna en bpy.data.materials."""
    return {k: obtener_material_kit(k, suciedad=suciedad, semilla=semilla) for k in CATALOGO_PALETA_KIT}
