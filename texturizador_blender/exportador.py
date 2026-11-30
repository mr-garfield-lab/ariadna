"""Escritura determinista de PNG, exportacion Godot .tres (ORM + mipmaps anisotropicos) y medicion de densidad UV."""

from __future__ import annotations

import json
import math
import pathlib
import struct
import sys
import zlib
from typing import Any

RAIZ_LEGACY = pathlib.Path(__file__).resolve().parent.parent.parent / "texturizador"
if str(RAIZ_LEGACY) not in sys.path:
    sys.path.insert(0, str(RAIZ_LEGACY))

try:  # auditoría de GLB: necesita un paquete externo que este repositorio no incluye; el resto del módulo funciona sin él
    from texturizador.auditor import auditar as auditar_legacy, leer_glb  # type: ignore[import-not-found]
except ImportError:
    auditar_legacy = leer_glb = None


def _chunk_png(ctype: bytes, data: bytes) -> bytes:
    return (
        struct.pack("!I", len(data))
        + ctype
        + data
        + struct.pack("!I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
    )


def guardar_png_rgb_bytes(
    ruta: pathlib.Path | str,
    ancho: int,
    alto: int,
    rgb_bytes: bytes,
    meta_texto: dict[str, str] | None = None,
) -> pathlib.Path:
    """Guarda buffer RGB (uint8, top-down, len == ancho*alto*3) como PNG determinista."""
    dst = pathlib.Path(ruta)
    dst.parent.mkdir(parents=True, exist_ok=True)
    stride = ancho * 3
    if len(rgb_bytes) != stride * alto:
        raise ValueError(f"Buffer RGB tamano invalido: {len(rgb_bytes)} vs {stride * alto}")

    filas = bytearray((stride + 1) * alto)
    mv_src = memoryview(rgb_bytes)
    mv_dst = memoryview(filas)
    dst_stride = stride + 1
    for y in range(alto):
        # Sub-filter 0 for guaranteed determinism and high speed
        mv_dst[y * dst_stride] = 0
        mv_dst[y * dst_stride + 1 : (y + 1) * dst_stride] = mv_src[y * stride : (y + 1) * stride]

    ihdr = struct.pack("!IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    chunks = [b"\x89PNG\r\n\x1a\n", _chunk_png(b"IHDR", ihdr)]
    if meta_texto:
        for k, v in sorted(meta_texto.items()):
            payload = k.encode("latin-1", errors="replace") + b"\x00" + v.encode("utf-8")
            chunks.append(_chunk_png(b"tEXt", payload))
    chunks.append(_chunk_png(b"IDAT", zlib.compress(bytes(filas), level=6)))
    chunks.append(_chunk_png(b"IEND", b""))
    dst.write_bytes(b"".join(chunks))
    return dst


def exportar_material_godot_orm(
    ruta_tres: pathlib.Path | str,
    prefijo: str,
    *,
    tiene_emision: bool = True,
    estilo: str = "render3d",
    normal_scale: float = 1.30,
) -> pathlib.Path:
    """Genera StandardMaterial3D .tres de Godot 4 con 4 mapas (albedo, normal, ORM, emision) y filtrado anisotropico."""
    dst = pathlib.Path(ruta_tres)
    dst.parent.mkdir(parents=True, exist_ok=True)
    # texture_filter = 5 -> TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
    # texture_filter = 1 -> NEAREST_WITH_MIPMAPS (legacy aspero)
    filt = 1 if estilo == "aspero" else 5
    steps = 5 if tiene_emision else 4
    lineas = [
        f'[gd_resource type="StandardMaterial3D" load_steps={steps} format=3]',
        "",
        f'[ext_resource type="Texture2D" path="{prefijo}_albedo.png" id="1_albedo"]',
        f'[ext_resource type="Texture2D" path="{prefijo}_normal.png" id="2_normal"]',
        f'[ext_resource type="Texture2D" path="{prefijo}_orm.png" id="3_orm"]',
    ]
    if tiene_emision:
        lineas.append(f'[ext_resource type="Texture2D" path="{prefijo}_emision.png" id="4_emision"]')
    lineas.extend(
        [
            "",
            "[resource]",
            f'resource_name = "{prefijo}"',
            'albedo_texture = ExtResource("1_albedo")',
            "metallic = 1.0",
            'metallic_texture = ExtResource("3_orm")',
            "metallic_texture_channel = 2",
            "roughness = 1.0",
            'roughness_texture = ExtResource("3_orm")',
            "roughness_texture_channel = 1",
            "ao_enabled = true",
            "ao_light_affect = 0.72",
            'ao_texture = ExtResource("3_orm")',
            "ao_texture_channel = 0",
            "normal_enabled = true",
            f"normal_scale = {normal_scale:.2f}",
            'normal_texture = ExtResource("2_normal")',
            f"texture_filter = {filt}",
        ]
    )
    if tiene_emision:
        lineas.extend(
            [
                "emission_enabled = true",
                "emission_energy_multiplier = 2.8",
                'emission_texture = ExtResource("4_emision")',
            ]
        )
    dst.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return dst


def medir_densidad_caras_visibles(
    ruta_glb: pathlib.Path | str,
    ancho_px: int = 2048,
    alto_px: int = 2048,
) -> dict[str, Any]:
    """Mide densidad px/m global y solo sobre caras visibles a camara RTS (no apuntando al suelo)."""
    piezas = leer_glb(ruta_glb)
    tot_3d = 0.0
    tot_px = 0.0
    vis_3d = 0.0
    vis_px = 0.0
    min_px_m = float("inf")
    max_px_m = 0.0
    for pz in piezas:
        pos, uv, idx = pz["pos"], pz["uv"], pz["idx"]
        if uv is None:
            continue
        for k in range(0, len(idx) - 2, 3):
            i0, i1, i2 = idx[k], idx[k + 1], idx[k + 2]
            p0, p1, p2 = pos[i0], pos[i1], pos[i2]
            e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
            e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
            cx = e1[1] * e2[2] - e1[2] * e2[1]
            cy = e1[2] * e2[0] - e1[0] * e2[2]
            cz = e1[0] * e2[1] - e1[1] * e2[0]
            ln = math.sqrt(cx * cx + cy * cy + cz * cz)
            if ln < 1e-8:
                continue
            a3 = 0.5 * ln
            ny = cy / ln  # Y arriba en glTF
            t0, t1, t2 = uv[i0], uv[i1], uv[i2]
            du1, dv1 = (t1[0] - t0[0]) * ancho_px, (t1[1] - t0[1]) * alto_px
            du2, dv2 = (t2[0] - t0[0]) * ancho_px, (t2[1] - t0[1]) * alto_px
            apx = 0.5 * abs(du1 * dv2 - du2 * dv1)
            tot_3d += a3
            tot_px += apx
            if a3 >= 0.01:
                dens = math.sqrt(apx / a3)
                if dens > 0.0:
                    min_px_m = min(min_px_m, dens)
                    max_px_m = max(max_px_m, dens)
            # Visible desde camara alta RTS: normales no mirando estrictamente hacia abajo (ny > -0.25)
            if ny > -0.25:
                vis_3d += a3
                vis_px += apx
    return {
        "px_por_m_global": round(math.sqrt(tot_px / tot_3d), 2) if tot_3d > 1e-8 else 0.0,
        "px_por_m_caras_visibles": round(math.sqrt(vis_px / vis_3d), 2) if vis_3d > 1e-8 else 0.0,
        "min_cara_px_por_m": round(min_px_m, 2) if min_px_m < float("inf") else 0.0,
        "max_cara_px_por_m": round(max_px_m, 2),
        "area_total_m2": round(tot_3d, 3),
        "area_visible_m2": round(vis_3d, 3),
    }


def auditar_con_legacy(
    ruta_glb: pathlib.Path | str,
    ruta_albedo: pathlib.Path | str,
    familia: str,
) -> dict[str, Any]:
    """Ejecuta el auditor calibrado de herramientas/texturizador sobre el GLB horneado."""
    return auditar_legacy(ruta_glb, ruta_albedo, familia=familia)
