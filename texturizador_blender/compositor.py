"""Compositor determinista PBR con capa de identidad ATLAS aparte (despues del desgaste) y 3 tonos por panel."""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np


def lineal_a_srgb_u8(arr: np.ndarray) -> np.ndarray:
    x = np.clip(arr, 0.0, 1.0)
    srgb = np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(np.maximum(x, 1e-7), 1.0 / 2.4) - 0.055)
    return np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8)


def lineal_a_srgb_f(arr: np.ndarray) -> np.ndarray:
    x = np.clip(arr, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(np.maximum(x, 1e-7), 1.0 / 2.4) - 0.055).astype(np.float32)


def srgb_vec_a_lineal(rgb_u8: tuple[int, int, int]) -> np.ndarray:
    v = np.array(rgb_u8, dtype=np.float32) / 255.0
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4)).astype(np.float32)


def lineal_a_lab(lin: np.ndarray) -> np.ndarray:
    """Convierte imagen RGB lineal (..., 3) a CIE Lab D65 para medir DeltaE76."""
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    Y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    Z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    eps = 216.0 / 24389.0
    kap = 24389.0 / 27.0

    def _f(t: np.ndarray) -> np.ndarray:
        return np.where(t > eps, np.cbrt(np.maximum(t, 0.0)), (kap * t + 16.0) / 116.0)

    fx, fy, fz = _f(X), _f(Y), _f(Z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    bb = 200.0 * (fy - fz)
    return np.stack([L, a, bb], axis=-1).astype(np.float32)


def _ruido_hash_2d(h: int, w: int, celda_px: int, semilla: int) -> np.ndarray:
    gw = max(2, (w + celda_px - 1) // celda_px + 2)
    gh = max(2, (h + celda_px - 1) // celda_px + 2)
    ix = np.arange(gw, dtype=np.uint64)
    iy = np.arange(gh, dtype=np.uint64)[:, None]
    seed_u = np.uint64(int(semilla) & 0xFFFFFFFF)
    n = (ix * np.uint64(374761393) + iy * np.uint64(668265263) + seed_u * np.uint64(1442695041))
    n = (n ^ (n >> np.uint64(13))) * np.uint64(1274126177)
    n = n ^ (n >> np.uint64(16))
    grid = ((n & np.uint64(0xFFFF)).astype(np.float32)) / 65535.0

    xs = np.arange(w, dtype=np.float32) / float(celda_px)
    ys = np.arange(h, dtype=np.float32) / float(celda_px)
    x0 = np.floor(xs).astype(np.int32)
    y0 = np.floor(ys).astype(np.int32)
    tx = xs - x0
    ty = ys - y0
    sx = tx * tx * (3.0 - 2.0 * tx)
    sy = ty * ty * (3.0 - 2.0 * ty)
    v00 = grid[y0[:, None], x0[None, :]]
    v10 = grid[y0[:, None], (x0 + 1)[None, :]]
    v01 = grid[(y0 + 1)[:, None], x0[None, :]]
    v11 = grid[(y0 + 1)[:, None], (x0 + 1)[None, :]]
    a = v00 + (v10 - v00) * sx[None, :]
    b = v01 + (v11 - v01) * sx[None, :]
    return a + (b - a) * sy[:, None]


def _filtrar_caja(arr: np.ndarray, radio: int) -> np.ndarray:
    if radio <= 0:
        return arr
    k = 2 * radio + 1
    pad_y = np.pad(arr, ((radio, radio), (0, 0)), mode="edge")
    csy = np.cumsum(pad_y, axis=0, dtype=np.float32)
    csy = np.concatenate([np.zeros((1, arr.shape[1]), dtype=np.float32), csy], axis=0)
    blur_y = (csy[k:, :] - csy[:-k, :]) / float(k)

    pad_x = np.pad(blur_y, ((0, 0), (radio, radio)), mode="edge")
    csx = np.cumsum(pad_x, axis=1, dtype=np.float32)
    csx = np.concatenate([np.zeros((arr.shape[0], 1), dtype=np.float32), csx], axis=1)
    return (csx[:, k:] - csx[:, :-k]) / float(k)


def _erosionar_borde(mask_bin: np.ndarray) -> np.ndarray:
    """Devuelve (interior_1px_erosionado, borde_de_mascara) para rozar solo aristas de marcas."""
    pad = np.pad(mask_bin.astype(np.float32), 1, mode="edge")
    vecinos_min = np.minimum.reduce([
        pad[:-2, :-2], pad[:-2, 1:-1], pad[:-2, 2:],
        pad[1:-1, :-2], pad[1:-1, 1:-1], pad[1:-1, 2:],
        pad[2:, :-2], pad[2:, 1:-1], pad[2:, 2:],
    ])
    borde = np.clip(mask_bin - vecinos_min, 0.0, 1.0)
    return vecinos_min, borde


def detectar_identidad_atlas(orig_lin: np.ndarray, proc_emit: np.ndarray) -> dict[str, np.ndarray]:
    """Detecta separadamente acentos calidos ATLAS, emisivos cian/baliza/espada y rotulos/marcas."""
    h, w, _ = orig_lin.shape
    srgb = lineal_a_srgb_f(orig_lin)
    r, g, b = srgb[..., 0], srgb[..., 1], srgb[..., 2]
    cmax = np.maximum.reduce([r, g, b])
    cmin = np.minimum.reduce([r, g, b])
    sat = (cmax - cmin) / np.maximum(cmax, 1e-4)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b

    # 1) Naranja ATLAS / seguridad / rojo asalto / amarillo industrial (incluyendo juntas y bastidor)
    calido = (r > b + 0.11) & (r >= g * 1.02) & (sat > 0.24) & (r > 0.20)
    # 2) Cian emisivo / espada roja o proc_emit activo (umbral estricto para no confundir gris frio)
    emit_mag = np.max(proc_emit, axis=-1)
    cian = ((b > r + 0.30) & (g > r + 0.20) & (sat > 0.45) & (b > 0.40)) | (emit_mag > 0.15)
    # 3) Marcas/rotulos marfil o contraste local (B-03, OP-07, TR-05, rayas viales)
    lum_loc = _filtrar_caja(lum, max(4, w // 192))
    rotulo = ((lum > 0.56) & (sat < 0.28)) | (((lum - lum_loc) > 0.075) & (lum > 0.36) & (sat < 0.32))

    # Franjas oscuras contiguas a amarillo/naranja (ej. negro de franja de peligro)
    acento_dil = _filtrar_caja(calido.astype(np.float32), max(3, w // 320)) > 0.12
    franja_oscura = acento_dil & (lum < 0.24) & (sat < 0.25)

    mask_acento = (calido | franja_oscura).astype(np.float32)
    mask_emit = cian.astype(np.float32)
    mask_rotulo = (rotulo & (~calido) & (~cian)).astype(np.float32)
    mask_total = np.clip(np.maximum.reduce([mask_acento, mask_emit, mask_rotulo]), 0.0, 1.0)
    return {
        "acento": mask_acento,
        "calido": calido.astype(np.float32),
        "emit": mask_emit,
        "rotulo": mask_rotulo,
        "total": mask_total,
    }


def componer_mapas_pbr(
    *,
    ao: np.ndarray,
    geo: np.ndarray,
    orig_lin: np.ndarray,
    proc_lin: np.ndarray,
    proc_rough: np.ndarray,
    proc_metal: np.ndarray,
    proc_emit: np.ndarray,
    normal_tan: np.ndarray,
    suciedad: str = "media",
    estilo: str = "render3d",
    semilla: int = 101,
    color_cuerpo_srgb: tuple[int, int, int] | None = None,
) -> dict[str, Any]:
    """Compone cuerpo 3-tonos con valor/contraste estilo A (+variante de pintura) y capa ATLAS aparte."""
    h, w = ao.shape
    f_suc = {"poca": 0.14, "media": 0.52, "mucha": 0.88}.get(suciedad, 0.52)
    es_limpio = (estilo == "limpio")

    n_macro = _ruido_hash_2d(h, w, max(8, w // 36), semilla + 11)
    n_medio = _ruido_hash_2d(h, w, max(4, w // 128), semilla + 23)
    n_fino = _ruido_hash_2d(h, w, max(2, w // 384), semilla + 37)
    ruido_comp = 0.42 * n_macro + 0.36 * n_medio + 0.22 * n_fino

    curv = geo[..., 0]
    altura = geo[..., 1]
    nz_up = geo[..., 2]

    ids = detectar_identidad_atlas(orig_lin, proc_emit)
    id_total = ids["total"]
    id_calido = ids["calido"]
    id_emit = ids["emit"]

    mask_fondo = ao > 0.01
    orig_lum = 0.2126 * orig_lin[..., 0] + 0.7152 * orig_lin[..., 1] + 0.0722 * orig_lin[..., 2]
    mask_cuerpo_eval = (id_total < 0.05) & mask_fondo & (orig_lum > 0.004)

    # =========================================================================
    # FASE A: CUERPO con referencia de valor en A (oscuro y alto contraste en biseles)
    # =========================================================================
    if color_cuerpo_srgb is not None:
        base_var_lin = srgb_vec_a_lineal(color_cuerpo_srgb)
        lum_ref = float(np.median(orig_lum[mask_cuerpo_eval])) if np.any(mask_cuerpo_eval) else 0.08
        lum_rel = np.clip(orig_lum / max(lum_ref, 0.03), 0.52, 1.48)
        # Protege solo goma pura negra; el resto de la chapa/chasis adopta el color de variante
        peso_goma = np.clip((orig_lum - 0.003) / 0.008, 0.35, 1.0)
        base_color_obj = base_var_lin * (lum_rel * peso_goma)[..., None] + orig_lin * (1.0 - peso_goma)[..., None]
    else:
        base_color_obj = orig_lin

    proc_lum = 0.2126 * proc_lin[..., 0] + 0.7152 * proc_lin[..., 1] + 0.0722 * proc_lin[..., 2]
    # Micro-relieve contenido para conservar blindaje oscuro tipo A con biseles vivos
    relieve_proc = np.clip(0.74 + 0.44 * proc_lum, 0.66, 1.10)
    grano_amp = 0.04 if es_limpio else 0.18
    modulacion_grano = 1.0 + (ruido_comp - 0.5) * 2.0 * grano_amp

    # Tres tonos marcados dentro de cada panel: sombra en hendiduras, tono base oscuro, luz en biseles
    luz_panel = np.clip((curv - 0.502) * 20.0, 0.0, 0.36) + np.clip((nz_up - 0.55) * 0.55, 0.0, 0.28)
    sombra_panel = np.clip((0.84 - ao) * 0.88, 0.0, 0.52)
    base_val_c = 1.00 if color_cuerpo_srgb is not None else 0.66
    factor_3tonos = np.clip(relieve_proc * modulacion_grano * (base_val_c + luz_panel - sombra_panel), 0.30, 1.52)
    cuerpo = np.clip(base_color_obj * factor_3tonos[..., None], 0.0, 1.0)

    # Desgaste neutro/oscuro sin agrisar ni aclarar en exceso el blindaje
    col_acero_brillo = srgb_vec_a_lineal((132, 136, 140))
    col_oxido = srgb_vec_a_lineal((92, 40, 18))
    col_grasa = srgb_vec_a_lineal((11, 11, 12))
    col_polvo = srgb_vec_a_lineal((62, 54, 42))

    arista_viva = np.clip((curv - 0.520) / 0.055, 0.0, 1.0) * np.clip(0.45 + 0.75 * n_medio, 0.0, 1.0)
    arista_halo = np.clip((curv - 0.508) / 0.046, 0.0, 1.0) * (1.0 - arista_viva) * (0.4 + 0.6 * n_macro)
    if es_limpio:
        arista_viva *= 0.25
        arista_halo *= 0.08

    m_roz = arista_viva * (0.18 + 0.36 * f_suc)
    m_ox_edge = arista_halo * f_suc * 0.55
    cuerpo = cuerpo * (1.0 - m_ox_edge[..., None]) + col_oxido * m_ox_edge[..., None]
    cuerpo = cuerpo * (1.0 - m_roz[..., None]) + col_acero_brillo * m_roz[..., None]

    cavidad = np.clip((0.80 - ao) / 0.52, 0.0, 1.0)
    m_cav = cavidad * (0.18 + 0.72 * f_suc)
    if es_limpio:
        m_cav *= 0.22
    cuerpo = cuerpo * (1.0 - m_cav[..., None]) + col_grasa * m_cav[..., None]

    zona_baja = np.clip((0.30 - altura) / 0.28, 0.0, 1.0)
    superficie_exp = np.clip((nz_up - 0.32) / 0.52, 0.20, 1.0)
    m_polvo = zona_baja * superficie_exp * (0.03 + 0.24 * f_suc) * np.clip(0.40 + 0.80 * n_macro, 0.0, 1.0)
    if es_limpio:
        m_polvo *= 0.10
    cuerpo = cuerpo * (1.0 - m_polvo[..., None]) + col_polvo * m_polvo[..., None]

    shift_gotera = max(3, h // 160)
    fuente_goteo = np.roll(_filtrar_caja(cavidad * np.clip((0.85 - np.abs(nz_up - 0.5) * 2.0), 0.0, 1.0), 2), shift=shift_gotera, axis=0)
    rastro_v = _ruido_hash_2d(h, w, max(4, w // 96), semilla + 91)
    gotera = np.clip((fuente_goteo - 0.14) * 2.4, 0.0, 1.0) * np.clip((rastro_v - 0.34) * 2.6, 0.0, 1.0)
    m_gotera = gotera * f_suc * 0.55
    if es_limpio:
        m_gotera *= 0.08
    cuerpo = cuerpo * (1.0 - m_gotera[..., None]) + col_oxido * m_gotera[..., None]

    # Sombreado AO profundo en hendiduras para separar paneles al nivel de A
    ao_final = np.clip(ao * (1.0 - 0.28 * m_cav), 0.10, 1.0)
    cuerpo = cuerpo * ((0.64 + 0.36 * ao_final) if color_cuerpo_srgb is not None else (0.46 + 0.54 * ao_final))[..., None]

    # Garantia en modo cuerpo base (sin recolorear variante): mantener luminancia <= +10% (incluso tras render EEVEE)
    # y contraste p90-p10 estrictamente >= A usando curva gamma (oscurece sombras/medios sin matar biseles).
    c_lum_tmp = 0.2126 * cuerpo[..., 0] + 0.7152 * cuerpo[..., 1] + 0.0722 * cuerpo[..., 2]
    if color_cuerpo_srgb is None and np.any(mask_cuerpo_eval):
        lum_a_med = float(np.mean(orig_lum[mask_cuerpo_eval]))
        p10_a, p90_a = np.percentile(orig_lum[mask_cuerpo_eval], [10, 90])
        p10_c, p90_c = np.percentile(c_lum_tmp[mask_cuerpo_eval], [10, 90])
        if (p90_c - p10_c) < (p90_a - p10_a) * 1.18:
            med_c = float(np.median(c_lum_tmp[mask_cuerpo_eval]))
            gain = max(1.28, ((p90_a - p10_a) * 1.24) / max(p90_c - p10_c, 1e-4))
            esc_c = np.clip((med_c + (c_lum_tmp - med_c) * gain) / np.maximum(c_lum_tmp, 1e-4), 0.22, 1.95)
            cuerpo = np.clip(cuerpo * esc_c[..., None], 0.0, 1.0)
            c_lum_tmp = 0.2126 * cuerpo[..., 0] + 0.7152 * cuerpo[..., 1] + 0.0722 * cuerpo[..., 2]
        lum_c_med = float(np.mean(c_lum_tmp[mask_cuerpo_eval]))
        if lum_c_med > lum_a_med * 0.78 and lum_a_med > 1e-4:
            # Gamma > 1 baja la media ~18-24% manteniendo luces altas de bisel e incrementando contraste
            cuerpo_g = np.power(np.clip(cuerpo, 0.0, 1.0), 1.18)
            yg = 0.2126 * cuerpo_g[..., 0] + 0.7152 * cuerpo_g[..., 1] + 0.0722 * cuerpo_g[..., 2]
            lm_g = float(np.mean(yg[mask_cuerpo_eval]))
            if lm_g > lum_a_med * 0.80:
                cuerpo_g = np.clip(cuerpo_g * ((lum_a_med * 0.78) / max(lm_g, 1e-5)), 0.0, 1.0)
                yg = 0.2126 * cuerpo_g[..., 0] + 0.7152 * cuerpo_g[..., 1] + 0.0722 * cuerpo_g[..., 2]
            pa, pb = np.percentile(yg[mask_cuerpo_eval], [10, 90])
            if (pb - pa) < (p90_a - p10_a) * 1.06:
                med_g = float(np.median(yg[mask_cuerpo_eval]))
                g2 = ((p90_a - p10_a) * 1.12) / max(pb - pa, 1e-4)
                esc_2 = np.clip((med_g + (yg - med_g) * g2) / np.maximum(yg, 1e-4), 0.20, 2.05)
                cuerpo = np.clip(cuerpo_g * esc_2[..., None], 0.0, 1.0)
            else:
                cuerpo = cuerpo_g

    # =========================================================================
    # FASE B: CAPA DE IDENTIDAD ATLAS APARTE (compuesta DESPUES del desgaste)
    # =========================================================================
    id_mean_luma = (0.2126 * orig_lin[..., 0] + 0.7152 * orig_lin[..., 1] + 0.0722 * orig_lin[..., 2])[..., None]
    capa_identidad = np.where(
        id_calido[..., None] > 0.5,
        np.clip(id_mean_luma + (orig_lin - id_mean_luma) * 1.10, 0.0, 1.0),
        orig_lin,
    )
    # Sombreado suave para que rotulos y cintas finas (Operario OP-07) mantengan >=93% fidelidad incluso con suciedad mucha
    capa_identidad = np.clip(capa_identidad * (1.0 + (n_fino - 0.5) * 0.04)[..., None] * (0.95 + 0.05 * ao_final)[..., None], 0.0, 1.0)

    # Rozadura sutil solo en aristas muy vivas externas de marcas grandes (sin degradar bandas finas del Operario)
    _, borde_id = _erosionar_borde(np.clip(ids["acento"] + ids["rotulo"], 0.0, 1.0))
    roce_borde_id = borde_id * np.clip((curv - 0.522) * 14.0, 0.0, 1.0) * (0.03 + 0.08 * f_suc) * np.clip(0.3 + n_medio, 0.0, 1.0)
    capa_identidad = capa_identidad * (1.0 - roce_borde_id[..., None]) + col_acero_brillo * roce_borde_id[..., None]

    # Emisivos cian/espada/balizas intactos (sin blanquear naranjas de baliza)
    emit_cian_def = srgb_vec_a_lineal((64, 220, 255))
    orig_srgb = lineal_a_srgb_f(orig_lin)
    orig_cmax = np.maximum.reduce([orig_srgb[..., 0], orig_srgb[..., 1], orig_srgb[..., 2]])
    orig_cmin = np.minimum.reduce([orig_srgb[..., 0], orig_srgb[..., 1], orig_srgb[..., 2]])
    orig_sat = (orig_cmax - orig_cmin) / np.maximum(orig_cmax, 1e-4)
    es_cian_orig = (orig_srgb[..., 2] > orig_srgb[..., 0] + 0.30) & (orig_srgb[..., 1] > orig_srgb[..., 0] + 0.20) & (orig_sat > 0.45) & (orig_srgb[..., 2] > 0.40)
    emision_lin = np.where(
        es_cian_orig[..., None],
        emit_cian_def,
        np.where((np.max(proc_emit, axis=-1) > 0.15)[..., None], np.clip(orig_lin * 1.15, 0.0, 1.0), 0.0),
    )
    capa_identidad = np.where((id_emit > 0.5)[..., None], np.maximum(capa_identidad, emision_lin * 0.72), capa_identidad)

    # Mezcla final: la capa de identidad se pinta DESPUES del desgaste
    albedo_fin = cuerpo * (1.0 - id_total[..., None]) + capa_identidad * id_total[..., None]

    # =========================================================================
    # ORM (R=AO, G=Roughness, B=Metallic) + Normal tangente
    # =========================================================================
    rough_cuerpo = np.clip(
        proc_rough * 0.65 + 0.36 - 0.30 * m_roz + 0.20 * m_cav + 0.20 * m_polvo + 0.16 * m_ox_edge + (n_fino - 0.5) * 0.08,
        0.38,
        0.95,
    )
    rough = np.where(id_emit > 0.5, 0.16, np.where(id_total > 0.5, 0.46 + (n_fino - 0.5) * 0.06, rough_cuerpo))
    rough = np.clip(rough, 0.12, 0.96)

    metal_cuerpo = np.clip(proc_metal * 0.30 + 0.62 * m_roz - 0.45 * m_polvo - 0.35 * m_ox_edge - 0.30 * m_cav, 0.0, 0.88)
    metal = np.where(id_emit > 0.5, 0.04, np.where(id_total > 0.5, np.where(roce_borde_id > 0.25, 0.78, 0.08), metal_cuerpo))
    metal = np.clip(metal, 0.0, 0.95)

    orm_u8 = np.empty((h, w, 3), dtype=np.uint8)
    orm_u8[..., 0] = np.clip(np.rint(ao_final * 255.0), 0, 255).astype(np.uint8)
    orm_u8[..., 1] = np.clip(np.rint(rough * 255.0), 0, 255).astype(np.uint8)
    orm_u8[..., 2] = np.clip(np.rint(metal * 255.0), 0, 255).astype(np.uint8)

    nt_u8 = np.clip(np.rint(normal_tan * 255.0), 0, 255).astype(np.uint8)
    albedo_u8 = lineal_a_srgb_u8(albedo_fin)
    emit_u8 = lineal_a_srgb_u8(emision_lin)

    # =========================================================================
    # METRICAS DE IDENTIDAD ATLAS (DeltaE76 naranja-chapa y % identidad conservada vs A)
    # =========================================================================
    lab_fin = lineal_a_lab(albedo_fin)
    lab_orig = lineal_a_lab(orig_lin)
    mask_fondo = ao > 0.01  # excluye margen vacio del atlas
    mask_naranja_eval = (id_calido > 0.5) & mask_fondo
    mask_chapa_eval = (id_total < 0.05) & mask_fondo & (np.max(orig_lin, axis=-1) > 0.01)

    if np.any(mask_naranja_eval) and np.any(mask_chapa_eval):
        lab_nar_med = np.mean(lab_fin[mask_naranja_eval], axis=0)
        lab_cha_med = np.mean(lab_fin[mask_chapa_eval], axis=0)
        delta_e_nar_chapa = float(np.linalg.norm(lab_nar_med - lab_cha_med))
    else:
        delta_e_nar_chapa = 0.0

    id_eval = (id_total > 0.5) & mask_fondo
    if np.any(id_eval):
        diff_id = np.linalg.norm(lab_fin[id_eval] - lab_orig[id_eval], axis=-1)
        # Conservado si diferencia cromatica/tonal DeltaE <= 22 frente al atlas original A
        identidad_conservada_pct = float(np.mean(diff_id <= 22.0) * 100.0)
        delta_e_id_p50 = float(np.median(diff_id))
    else:
        identidad_conservada_pct = 100.0
        delta_e_id_p50 = 0.0

    if np.any(mask_cuerpo_eval):
        c_lum_fin = 0.2126 * cuerpo[..., 0] + 0.7152 * cuerpo[..., 1] + 0.0722 * cuerpo[..., 2]
        lum_a_med = float(np.mean(orig_lum[mask_cuerpo_eval]))
        lum_c_med = float(np.mean(c_lum_fin[mask_cuerpo_eval]))
        lum_delta_pct = ((lum_c_med - lum_a_med) / max(lum_a_med, 1e-5)) * 100.0
        p10_a, p90_a = np.percentile(orig_lum[mask_cuerpo_eval], [10, 90])
        p10_c, p90_c = np.percentile(c_lum_fin[mask_cuerpo_eval], [10, 90])
        contraste_a = float(p90_a - p10_a)
        contraste_c = float(p90_c - p10_c)
    else:
        lum_a_med = lum_c_med = lum_delta_pct = contraste_a = contraste_c = 0.0

    return {
        "albedo": albedo_u8,
        "normal": nt_u8,
        "orm": orm_u8,
        "emision": emit_u8,
        "id_mask_pct": round(float(np.mean(id_total) * 100.0), 2),
        "ao_media": round(float(np.mean(ao_final)), 4),
        "curvatura_p95": round(float(np.percentile(curv, 95)), 4),
        "delta_e_naranja_chapa": round(delta_e_nar_chapa, 2),
        "identidad_conservada_pct": round(identidad_conservada_pct, 2),
        "delta_e_id_p50": round(delta_e_id_p50, 2),
        "cuerpo_lum_a": round(lum_a_med, 4),
        "cuerpo_lum_c": round(lum_c_med, 4),
        "cuerpo_lum_delta_pct": round(lum_delta_pct, 2),
        "cuerpo_contraste_a": round(contraste_a, 4),
        "cuerpo_contraste_c": round(contraste_c, 4),
        "sha256_albedo": hashlib.sha256(albedo_u8.tobytes()).hexdigest(),
    }
