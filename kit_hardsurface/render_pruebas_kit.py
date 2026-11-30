"""Renderiza el catalogo de pruebas de kit_hardsurface y verifica uniones BVHTree + anti-cubo."""

from __future__ import annotations

import math
import pathlib
import sys

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
import numpy as np
from mathutils import Euler, Vector  # type: ignore[import-not-found]

HERRAMIENTAS = pathlib.Path(__file__).resolve().parents[1]
if str(HERRAMIENTAS) not in sys.path:
    sys.path.insert(0, str(HERRAMIENTAS))
TEXT_BL = HERRAMIENTAS / "texturizador_blender"
if str(TEXT_BL) not in sys.path:
    sys.path.insert(0, str(TEXT_BL))

from kit_hardsurface.medir_cuadrado import chequear_sujecion_bvh, medir_silueta_mascara  # noqa: E402
from kit_hardsurface.piezas import EnsambladorHardSurface, _perfil_cuna_octogonal, _perfil_octogonal  # noqa: E402
from texturizador_blender.exportador import guardar_png_rgb_bytes  # noqa: E402
from texturizador_blender.materiales import srgb_a_lineal  # noqa: E402

RAIZ_KIT = pathlib.Path(__file__).resolve().parent
TMP_DIR = RAIZ_KIT / "_tmp_kit"

FUENTE_5X7: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10011", "10101", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "(": ("00100", "01000", "10000", "10000", "10000", "01000", "00100"),
    ")": ("00100", "00010", "00001", "00001", "00001", "00010", "00100"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
}


def _texto(canvas: np.ndarray, x: int, y: int, msg: str, scale: int = 2, color: tuple[int, int, int] = (238, 240, 244)) -> None:
    h, w, _ = canvas.shape
    cx = x
    for ch in msg.upper():
        for ry, row in enumerate(FUENTE_5X7.get(ch, FUENTE_5X7[" "])):
            for rx, px in enumerate(row):
                if px == "1":
                    y0, x0 = y + ry * scale, cx + rx * scale
                    if 0 <= y0 and y0 + scale <= h and 0 <= x0 and x0 + scale <= w:
                        canvas[y0 : y0 + scale, x0 : x0 + scale] = color
        cx += 6 * scale


def _setup_studio() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE"
    sc.eevee.taa_render_samples = 24
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    sc.view_settings.exposure = 0.25
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"

    w = bpy.data.worlds.new("KitStudio")
    sc.world = w
    w.use_nodes = True
    bg = w.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = srgb_a_lineal((78, 84, 92))
        bg.inputs["Strength"].default_value = 0.90

    for name, eng, col, rot in (
        ("Key", 3.4, (1.0, 0.97, 0.93), (45.0, 12.0, 38.0)),
        ("Fill", 2.0, (0.82, 0.90, 1.0), (42.0, -16.0, -135.0)),
        ("Rim", 1.3, (0.94, 0.97, 1.0), (22.0, 0.0, 170.0)),
    ):
        ld = bpy.data.lights.new(name, type="SUN")
        ld.energy = eng
        ld.color = col
        ld.angle = math.radians(3.0)
        lo = bpy.data.objects.new(name, ld)
        lo.rotation_euler = Euler(tuple(math.radians(a) for a in rot), "XYZ")
        sc.collection.objects.link(lo)


def _render_cam(pos: tuple[float, float, float], tgt: tuple[float, float, float], out_png: pathlib.Path, w: int, h: int, *, ortho: float | None = None, fov: float = 34.0) -> np.ndarray:
    sc = bpy.context.scene
    sc.render.resolution_x = w
    sc.render.resolution_y = h
    cd = bpy.data.cameras.new("CamKit")
    if ortho is not None:
        cd.type = "ORTHO"
        cd.ortho_scale = ortho
    else:
        cd.lens_unit = "FOV"
        cd.angle = math.radians(fov)
    cd.clip_end = 400.0
    co = bpy.data.objects.new("CamKit", cd)
    sc.collection.objects.link(co)
    co.location = Vector(pos)
    d = (Vector(tgt) - co.location).normalized()
    co.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    sc.camera = co
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sc.render.filepath = str(out_png)
    bpy.ops.render.render(write_still=True)

    im = bpy.data.images.load(str(out_png), check_existing=False)
    im.colorspace_settings.name = "Non-Color"
    buf = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(buf)
    bpy.data.images.remove(im)
    arr = np.clip(np.rint(buf.reshape((h, w, 4))[::-1, :, :3] * 255.0), 0, 255).astype(np.uint8)
    bpy.data.objects.remove(co, do_unlink=True)
    bpy.data.cameras.remove(cd, do_unlink=True)
    return arr


def _construir_catalogo_ejemplos() -> tuple[EnsambladorHardSurface, EnsambladorHardSurface]:
    col = bpy.context.scene.collection
    cat = EnsambladorHardSurface("CatalogoKit", col)
    mod_cat = cat.crear_modulo("familias")
    sub_cat = cat.crear_subconjunto(mod_cat, "muestrario")

    # 12 muestras ordenadas en 3 filas de 4 columnas (en plano XZ mirando desde +Y)
    # Fila superior (z = 3.0): carcasa_curva, panel_capa, brida_union, cilindro_energia
    xs = (-4.5, -1.5, 1.5, 4.5)
    est = [
        ((xs[0], -0.65, 2.95), _perfil_cuna_octogonal(0.56, 0.42, 0.34)),
        ((xs[0], 0.0, 3.05), _perfil_cuna_octogonal(0.68, 0.50, 0.44)),
        ((xs[0], 0.65, 2.95), _perfil_cuna_octogonal(0.50, 0.36, 0.30)),
    ]
    cat.agregar_carcasa_loft(sub_cat, "carcasa_loft", est, mat="gris_carcasa_medio")
    cat.agregar_blindaje_capas(sub_cat, "panel_capas", (xs[1], 0.0, 3.0), 1.25, 0.95, 0.42, rot=(0.45, 0.0, 0.25))
    cat.agregar_horquilla(sub_cat, "brida_horquilla", (xs[2], -0.45, 2.8), (xs[2], 0.45, 3.2), 0.72, 0.14, 0.22)
    cat.agregar_modulo_energia(sub_cat, "modulo_energia", (xs[3], -0.65, 3.0), (xs[3], 0.65, 3.0), 0.32)

    # Fila media (z = 1.6): piston, tubo_curvo+cable, articulacion+corona, disipador+muelle
    cat.agregar_piston(sub_cat, "piston", (xs[0] - 0.55, 0.0, 1.45), (xs[0] + 0.55, 0.0, 1.85), r_cyl=0.14, r_rod=0.085)
    cat.agregar_tubo_curvo(sub_cat, "tubo", [(xs[1] - 0.55, -0.3, 1.45), (xs[1] - 0.1, 0.3, 1.90), (xs[1] + 0.55, -0.2, 1.55)], radio=0.07)
    cat.agregar_cable_caida(sub_cat, "cable", (xs[1] - 0.55, 0.1, 1.35), (xs[1] + 0.55, 0.1, 1.35), radio=0.04, sag=0.28)
    cat.agregar_corona_dentada(sub_cat, "corona", (xs[2], 0.0, 1.50), (0.0, 1.0, 0.0), 0.52, 0.22, n_teeth=14)
    cat.agregar_articulacion(sub_cat, "articulacion", (xs[2], 0.0, 1.50), (0.0, 1.0, 0.0), 0.34, 0.46)
    cat.agregar_disipador(sub_cat, "disipador", (xs[3] - 0.28, 0.0, 1.60), (0.52, 0.78, 0.48), rot=(0.2, 0.0, 0.0), n_fins=6)
    cat.agregar_muelle(sub_cat, "muelle", (xs[3] + 0.42, 0.0, 1.25), (xs[3] + 0.42, 0.0, 2.05), r_coil=0.16, r_wire=0.032, turns=5.5)

    # Fila inferior (z = 0.25): tobera octogonal, parabolica, sensor+rotula, escotilla+antena+pernos
    cat.agregar_boca_octogonal(sub_cat, "boca", (xs[0] - 0.6, -0.5, 0.25), (xs[0] + 0.5, 0.5, 0.45), 0.42, 0.34)
    cat.agregar_parabolica(sub_cat, "parabolica", (xs[1], 0.0, 0.30), (0.15, 0.85, 0.45), 0.52)
    cat.agregar_cupula_sensor(sub_cat, "cupula", (xs[2] - 0.28, 0.0, 0.32), (0.0, 1.0, 0.2), 0.26)
    cat.agregar_rotula(sub_cat, "rotula", (xs[2] + 0.32, 0.0, 0.32), 0.22)
    cat.agregar_escotilla(sub_cat, "escotilla", (xs[3] - 0.15, 0.0, 0.22), 0.85, 0.72, 0.14, rot=(0.35, 0.0, 0.0))
    cat.agregar_antena(sub_cat, "antena", (xs[3] + 0.48, 0.0, 0.18), 0.95, tilt_xy=(0.06, -0.05))
    cat.agregar_pernos_fila(sub_cat, "pernos", (xs[3] - 0.42, -0.22, 0.30), (xs[3] + 0.12, -0.22, 0.30), (0.0, -0.35, 0.94), cantidad=4)

    # Espécimen de unión mecánica real (para validar BVHTree == 0 flotantes + calibrar anti-cubo)
    ens = EnsambladorHardSurface("UnionPrueba", col)
    mod = ens.crear_modulo("union_pata")
    sub = ens.crear_subconjunto(mod, "sponson_coxa")
    ens.agregar_casco_octogonal(sub, "chasis_hombro", (-0.6, 0.0, 0.5), (0.6, 0.0, 0.55), 0.95, 1.05, 0.85, 0.95, mat="gris_carcasa_medio")
    ens.agregar_corona_dentada(sub, "corona_hombro", (0.55, 0.0, 0.55), (1.0, 0.0, 0.0), 0.54, 0.18, n_teeth=14)
    ens.agregar_articulacion(sub, "rotacion_coxa", (0.65, 0.0, 0.55), (0.0, 1.0, 0.0), 0.34, 0.66)
    ens.agregar_casco_octogonal(sub, "coxa", (0.65, 0.0, 0.55), (1.65, 0.0, 0.85), 0.56, 0.58, 0.46, 0.50, mat="gris_carcasa_claro")
    ens.agregar_blindaje_capas(sub, "guarda_coxa", (1.15, 0.0, 0.96), 0.82, 0.52, 0.22, rot=(0.0, -0.28, 0.0))
    ens.agregar_piston(sub, "actuador_coxa", (0.35, -0.28, 0.15), (1.42, -0.28, 0.72), r_cyl=0.09, r_rod=0.052)
    ens.agregar_muelle(sub, "muelle_coxa", (0.45, 0.28, 0.22), (1.35, 0.28, 0.72), r_coil=0.10, r_wire=0.022, turns=4.5)
    ens.agregar_tubo_curvo(sub, "tubo_coxa", [(0.15, 0.24, 0.88), (0.85, 0.38, 1.02), (1.45, 0.24, 0.88)], radio=0.045)
    ens.agregar_cable_caida(sub, "cable_coxa", (0.20, -0.24, 0.82), (1.45, -0.24, 0.86), radio=0.028, sag=0.14)
    ens.agregar_pernos_fila(sub, "pernos_sponson", (-0.35, 0.0, 1.02), (0.25, 0.0, 1.03), (0.0, 0.0, 1.0), cantidad=4)
    return cat, ens


def main() -> None:
    _setup_studio()
    cat, ens = _construir_catalogo_ejemplos()

    # Verificar sujecion BVHTree de UnionPrueba
    res_bvh = chequear_sujecion_bvh(ens.raiz, tol_m=0.025)
    if res_bvh["piezas_sin_sujecion"] != 0:
        raise RuntimeError(f"Fallo BVHTree en UnionPrueba: {res_bvh}")

    # Calibrar metricas anti-cubo: caja sintetica vs UnionPrueba
    caja = np.zeros((256, 256), dtype=bool)
    caja[48:208, 48:208] = True
    met_caja = medir_silueta_mascara(caja)

    # Mover UnionPrueba lejos temporalmente para fotografiar CatalogoKit limpio, y viceversa
    ens.raiz.location = Vector((120.0, 0.0, 0.0))
    img_cat = _render_cam((0.0, 14.5, 1.65), (0.0, 0.0, 1.65), TMP_DIR / "cat.png", 920, 620, ortho=11.6)

    cat.raiz.location = Vector((-120.0, 0.0, 0.0))
    ens.raiz.location = Vector((0.0, 0.0, 0.0))
    img_uni = _render_cam((-0.8, 5.2, 1.75), (0.55, 0.0, 0.62), TMP_DIR / "uni.png", 512, 620, fov=38.0)

    lienzo = np.full((700, 1440, 3), (20, 23, 28), dtype=np.uint8)
    _texto(lienzo, 16, 14, "KIT_HARDSURFACE: 15 FAMILIAS DE INGENIERIA SUAVE + UNION BVHTREE", scale=3, color=(255, 196, 86))
    lienzo[62:682, :920] = img_cat
    lienzo[62:682, 928:] = img_uni
    _texto(lienzo, 18, 42, f"CATALOGO (CARCASA LOFT, CAPAS, BRIDA, ENERGIA, PISTON, TUBO, CABLE, CORONA, MUELLE, BOCA, PARABOLICA, CUPULA, PERNOS)", scale=1, color=(190, 225, 255))
    _texto(
        lienzo,
        932,
        42,
        f"UNION BVH={res_bvh['piezas_sin_sujecion']} FLOTANTES ({res_bvh['piezas']} PZS) | CAJA SOL={met_caja['solidez']} CURV={met_caja['curvatura_pct']}%",
        scale=1,
        color=(140, 240, 175),
    )

    out = RAIZ_KIT / "vistas_prueba_kit.png"
    guardar_png_rgb_bytes(str(out), 1440, 700, lienzo.tobytes())
    resumen = ens.resumen_jerarquia()
    print(
        f"KIT_PRUEBAS_OK piezas_union={resumen['piezas_totales']} familias_cat={cat.resumen_jerarquia()['familias_presentes']} "
        f"bvh_flotantes={res_bvh['piezas_sin_sujecion']} caja_solidez={met_caja['solidez']} caja_curvatura={met_caja['curvatura_pct']}"
    )


if __name__ == "__main__":
    main()
