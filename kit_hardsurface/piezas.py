"""Kit modular de modelado hard-surface suave para Blender 5.2 (bmesh directo, 15 familias).

Reglas anti-cubo integradas:
- Sin cajas puras apiladas: toda carcasa y placa parte de perfiles octagonales/cuna/lofted
  con bisel multi-segmento y aristas definidas por angulo.
- Jerarquia explicita: Raiz (Empty) -> Modulo (Empty) -> Subconjunto (Empty) -> Piezas (Mesh).
- Piezas sueltas modeladas por separado, siempre apoyadas y con acoplamiento mecanico visible.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
from mathutils import Euler, Matrix, Vector  # type: ignore[import-not-found]
from mathutils.bvhtree import BVHTree  # type: ignore[import-not-found]

from .materiales_kit import obtener_material_kit

FAMILIAS_PIEZA: tuple[str, ...] = (
    "carcasa_curva",
    "panel_capa",
    "brida_union",
    "cilindro_energia",
    "piston_hidraulico",
    "tubo_curvo",
    "cable_caida",
    "articulacion_mecanica",
    "disipador_aletas",
    "engranaje_corona",
    "muelle_helicoidal",
    "cono_tobera",
    "esfera_cupula",
    "anillo_abrazadera",
    "fijacion_soporte",
)


def _ortonormal(axis: Vector) -> tuple[Vector, Vector, Vector]:
    z = axis.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(z.x) < 0.85 else Vector((0.0, 1.0, 0.0))
    x = ref.cross(z).normalized()
    y = z.cross(x).normalized()
    return x, y, z


def _perfil_octogonal(rx: float, ry: float, chamfer: float = 0.24) -> list[tuple[float, float]]:
    """Perfil de 8 vertices con esquinas achaflanadas (nunca una caja de 4 aristas vivas)."""
    c = max(0.05, min(0.42, chamfer))
    dx = rx * (1.0 - c)
    dy = ry * (1.0 - c)
    return [
        (dx, -ry),
        (rx, -dy),
        (rx, dy),
        (dx, ry),
        (-dx, ry),
        (-rx, dy),
        (-rx, -dy),
        (-dx, -ry),
    ]


def _perfil_cuna_octogonal(rx_bot: float, rx_top: float, ry: float, chamfer: float = 0.22) -> list[tuple[float, float]]:
    """Perfil trapezoidal/cuna con 8 vertices biselados para carcasas modernas."""
    c = max(0.06, min(0.38, chamfer))
    return [
        (rx_bot * (1.0 - c), -ry),
        (rx_bot, -ry * (1.0 - c)),
        (rx_top, ry * (1.0 - c)),
        (rx_top * (1.0 - c), ry),
        (-rx_top * (1.0 - c), ry),
        (-rx_top, ry * (1.0 - c)),
        (-rx_bot, -ry * (1.0 - c)),
        (-rx_bot * (1.0 - c), -ry),
    ]


def _perfil_circulo(rx: float, ry: float, segs: int = 12) -> list[tuple[float, float]]:
    return [
        (math.cos(2.0 * math.pi * i / segs) * rx, math.sin(2.0 * math.pi * i / segs) * ry)
        for i in range(segs)
    ]


def _curva_catmull_rom(pts: Sequence[Vector], pasos_por_tramo: int = 6) -> list[Vector]:
    """Suaviza una polilinea 3D con interpolacion Catmull-Rom centripeta uniforme."""
    n = len(pts)
    if n < 2:
        return list(pts)
    if n == 2:
        return [pts[0].lerp(pts[1], i / pasos_por_tramo) for i in range(pasos_por_tramo + 1)]
    ext = [pts[0] + (pts[0] - pts[1])] + list(pts) + [pts[-1] + (pts[-1] - pts[-2])]
    out: list[Vector] = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for s in range(pasos_por_tramo):
            t = s / float(pasos_por_tramo)
            t2, t3 = t * t, t * t * t
            pos = 0.5 * (
                (2.0 * p1)
                + (-p0 + p2) * t
                + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
            )
            out.append(pos)
    out.append(pts[-1])
    return out


class EnsambladorHardSurface:
    """Constructor jerarquico de piezas duras suaves sobre Blender 5.2."""

    def __init__(self, nombre_raiz: str, collection: Any, *, suciedad: str = "poca", semilla: int = 2026) -> None:
        self.nombre_raiz = nombre_raiz
        self.collection = collection
        self.suciedad = suciedad
        self.semilla = semilla
        self.raiz = bpy.data.objects.new(nombre_raiz, None)
        self.raiz.empty_display_type = "PLAIN_AXES"
        self.raiz.empty_display_size = 0.4
        self.collection.objects.link(self.raiz)
        self._conteo_nombres: dict[str, int] = {}
        self.objetos: list[Any] = []

    def crear_modulo(self, nombre: str) -> Any:
        obj = bpy.data.objects.new(f"{self.nombre_raiz}_{nombre}", None)
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.25
        obj.parent = self.raiz
        obj["kit_modulo"] = nombre
        self.collection.objects.link(obj)
        return obj

    def crear_subconjunto(self, modulo_obj: Any, nombre: str) -> Any:
        mod_name = modulo_obj.get("kit_modulo", modulo_obj.name)
        obj = bpy.data.objects.new(f"{modulo_obj.name}_{nombre}", None)
        obj.empty_display_type = "CUBE"
        obj.empty_display_size = 0.12
        obj.parent = modulo_obj
        obj["kit_modulo"] = mod_name
        obj["kit_subconjunto"] = nombre
        self.collection.objects.link(obj)
        return obj

    def _nombre_unico(self, sub_obj: Any, base: str) -> str:
        clave = f"{sub_obj.name}_{base}"
        idx = self._conteo_nombres.get(clave, 0)
        self._conteo_nombres[clave] = idx + 1
        return clave if idx == 0 else f"{clave}_{idx:02d}"

    def _finalizar_bm(
        self,
        bm: bmesh.types.BMesh,
        sub_obj: Any,
        nombre: str,
        familia: str,
        mat_name: str,
        *,
        loc: tuple[float, float, float] = (0.0, 0.0, 0.0),
        rot_matrix: Matrix | None = None,
        bevel_r: float = 0.0,
        bevel_segs: int = 2,
        crease_deg: float = 42.0,
    ) -> Any:
        if familia not in FAMILIAS_PIEZA:
            raise ValueError(f"Familia desconocida: {familia}")
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        if bevel_r > 0.0005 and len(bm.edges) > 0:
            aristas = [e for e in bm.edges if not e.is_boundary and e.calc_face_angle(0.0) > math.radians(16.0)]
            if aristas:
                bmesh.ops.bevel(
                    bm,
                    geom=aristas,
                    offset=bevel_r,
                    segments=max(1, bevel_segs),
                    affect="EDGES",
                    clamp_overlap=True,
                    profile=0.5,
                )
        for f in bm.faces:
            f.smooth = True
        aristas_duras = [e for e in bm.edges if not e.is_boundary and e.calc_face_angle(0.0) >= math.radians(crease_deg)]
        if aristas_duras:
            bmesh.ops.split_edges(bm, edges=aristas_duras)

        full_name = self._nombre_unico(sub_obj, nombre)
        me = bpy.data.meshes.new(full_name)
        bm.to_mesh(me)
        bm.free()

        mat = obtener_material_kit(mat_name, suciedad=self.suciedad, semilla=self.semilla)
        me.materials.append(mat)
        obj = bpy.data.objects.new(full_name, me)
        obj.parent = sub_obj
        obj.location = Vector(loc)
        if rot_matrix is not None:
            obj.rotation_euler = rot_matrix.to_euler()
        obj["kit_familia"] = familia
        obj["kit_modulo"] = sub_obj.get("kit_modulo", "")
        obj["kit_subconjunto"] = sub_obj.get("kit_subconjunto", sub_obj.name)
        obj["kit_tris"] = sum(max(1, len(p.vertices) - 2) for p in me.polygons)
        self.collection.objects.link(obj)
        self.objetos.append(obj)
        return obj

    def _matriz_local(self, center: tuple[float, float, float], rot: tuple[float, float, float]) -> Matrix:
        return Euler(rot, "XYZ").to_matrix()

    def _construir_loft_bm(self, rings_3d: Sequence[Sequence[Vector]], cerrado_tapas: bool = True) -> bmesh.types.BMesh:
        bm = bmesh.new()
        rings_v = [[bm.verts.new(p) for p in ring] for ring in rings_3d]
        n = len(rings_v[0])
        for r0, r1 in zip(rings_v[:-1], rings_v[1:]):
            for i in range(n):
                j = (i + 1) % n
                try:
                    bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
                except ValueError:
                    pass
        if cerrado_tapas and len(rings_v) >= 2:
            try:
                bm.faces.new(rings_v[0][::-1])
            except ValueError:
                pass
            try:
                bm.faces.new(rings_v[-1])
            except ValueError:
                pass
        return bm

    # ------------------------------------------------------------------
    # FAMILIA 1: carcasa_curva (cascos lofted continuos y cunas esculpidas)
    # ------------------------------------------------------------------
    def agregar_carcasa_loft(
        self,
        sub: Any,
        nombre: str,
        estaciones: Sequence[tuple[tuple[float, float, float], Sequence[tuple[float, float]]]],
        *,
        axis_hint: tuple[float, float, float] | None = None,
        mat: str = "gris_carcasa_medio",
        familia: str = "carcasa_curva",
        bevel_r: float = 0.024,
    ) -> Any:
        """Genera una carcasa continua conectando estaciones 2D orientadas suavemente a lo largo del eje."""
        centros = [Vector(e[0]) for e in estaciones]
        rings_3d: list[list[Vector]] = []
        last_u: Vector | None = None
        last_t: Vector | None = None
        for idx, (c_pos, perfil_2d) in enumerate(zip(centros, [e[1] for e in estaciones])):
            if axis_hint is not None:
                t = Vector(axis_hint).normalized()
            elif idx == 0:
                t = (centros[1] - centros[0]).normalized()
            elif idx == len(centros) - 1:
                t = (centros[-1] - centros[-2]).normalized()
            else:
                t = (centros[idx + 1] - centros[idx - 1]).normalized()
            if last_u is None or last_t is None:
                if abs(t.z) < 0.85:
                    v_ref = Vector((0.0, 0.0, 1.0))
                    u = t.cross(v_ref).normalized()
                    v = u.cross(t).normalized()
                else:
                    u, v, _ = _ortonormal(t)
            else:
                q = last_t.rotation_difference(t)
                u = (q @ last_u).normalized()
                u = (u - t * u.dot(t)).normalized()
                v = u.cross(t).normalized()
            last_u, last_t = u, t
            rings_3d.append([c_pos + u * px + v * py for px, py in perfil_2d])
        bm = self._construir_loft_bm(rings_3d, cerrado_tapas=True)
        return self._finalizar_bm(bm, sub, nombre, familia, mat, bevel_r=bevel_r, bevel_segs=2)

    def agregar_casco_octogonal(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        w0: float,
        h0: float,
        w1: float,
        h1: float,
        *,
        taper_top0: float = 0.82,
        taper_top1: float = 0.78,
        chamfer: float = 0.24,
        mat: str = "gris_carcasa_medio",
        familia: str = "carcasa_curva",
        bevel_r: float = 0.028,
    ) -> Any:
        """Carcasa esculpida entre p0 y p1 con transicion media para evitar cajas planas."""
        v0, v1 = Vector(p0), Vector(p1)
        vm = v0.lerp(v1, 0.5)
        w_mid = 0.5 * (w0 + w1) * 1.05
        h_mid = 0.5 * (h0 + h1) * 1.04
        tt_mid = 0.5 * (taper_top0 + taper_top1)
        est = [
            (tuple(v0), _perfil_cuna_octogonal(w0 * 0.5, w0 * 0.5 * taper_top0, h0 * 0.5, chamfer)),
            (tuple(vm), _perfil_cuna_octogonal(w_mid * 0.5, w_mid * 0.5 * tt_mid, h_mid * 0.5, chamfer * 0.92)),
            (tuple(v1), _perfil_cuna_octogonal(w1 * 0.5, w1 * 0.5 * taper_top1, h1 * 0.5, chamfer)),
        ]
        return self.agregar_carcasa_loft(sub, nombre, est, mat=mat, familia=familia, bevel_r=bevel_r)

    # ------------------------------------------------------------------
    # FAMILIA 2: panel_capa (placas en cuna/ochavadas superpuestas)
    # ------------------------------------------------------------------
    def agregar_placa_ochavada(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        sx: float,
        sy: float,
        sz: float,
        *,
        rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
        chamfer: float = 0.22,
        taper_top: float = 0.86,
        mat: str = "gris_carcasa_claro",
        familia: str = "panel_capa",
        bevel_r: float = 0.022,
    ) -> Any:
        p0 = _perfil_cuna_octogonal(sx * 0.5, sx * 0.5, sy * 0.5, chamfer)
        p1 = _perfil_cuna_octogonal(sx * 0.5 * taper_top, sx * 0.5 * taper_top, sy * 0.5 * taper_top, chamfer)
        r0 = [Vector((x, y, -sz * 0.5)) for x, y in p0]
        r1 = [Vector((x, y, sz * 0.5)) for x, y in p1]
        bm = self._construir_loft_bm([r0, r1], cerrado_tapas=True)
        return self._finalizar_bm(
            bm, sub, nombre, familia, mat, loc=center, rot_matrix=self._matriz_local(center, rot), bevel_r=bevel_r
        )

    def agregar_blindaje_capas(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        sx: float,
        sy: float,
        sz: float,
        *,
        rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
        mat_base: str = "gris_carcasa_medio",
        mat_top: str = "gris_carcasa_claro",
        mat_acento: str | None = "naranja_atlas",
    ) -> list[Any]:
        """Placa multicapa con sub-panel desplazado y liston acentuado integrado."""
        objs = [
            self.agregar_placa_ochavada(
                sub, f"{nombre}_base", center, sx, sy, sz * 0.72, rot=rot, taper_top=0.90, mat=mat_base, bevel_r=min(sx, sy, sz) * 0.09
            )
        ]
        rot_m = self._matriz_local(center, rot)
        off_top = Vector(center) + rot_m @ Vector((0.0, 0.0, sz * 0.30))
        objs.append(
            self.agregar_placa_ochavada(
                sub, f"{nombre}_capa", tuple(off_top), sx * 0.78, sy * 0.76, sz * 0.52, rot=rot, taper_top=0.84, mat=mat_top, bevel_r=min(sx, sy, sz) * 0.07
            )
        )
        if mat_acento:
            off_ac = Vector(center) + rot_m @ Vector((0.0, -sy * 0.24, sz * 0.36))
            objs.append(
                self.agregar_placa_ochavada(
                    sub, f"{nombre}_acento", tuple(off_ac), sx * 0.62, sy * 0.24, sz * 0.36, rot=rot, taper_top=0.80, mat=mat_acento, bevel_r=min(sx, sy, sz) * 0.05
                )
            )
        return objs

    # ------------------------------------------------------------------
    # FAMILIA 3: brida_union (bridas, collares de transicion, horquillas)
    # ------------------------------------------------------------------
    def agregar_brida(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        r0: float,
        r1: float,
        *,
        segs: int = 12,
        octogonal: bool = False,
        mat: str = "gris_estructura",
    ) -> Any:
        v0, v1 = Vector(p0), Vector(p1)
        ax = v1 - v0
        if ax.length < 1e-5:
            ax = Vector((0.0, 0.0, 1.0))
        length = ax.length
        u, v, w = _ortonormal(ax)
        mid = v0.lerp(v1, 0.5)
        rm = 0.5 * (r0 + r1) * 1.08
        prof0 = _perfil_octogonal(r0, r0, 0.26) if octogonal else _perfil_circulo(r0, r0, segs)
        profm = _perfil_octogonal(rm, rm, 0.26) if octogonal else _perfil_circulo(rm, rm, segs)
        prof1 = _perfil_octogonal(r1, r1, 0.26) if octogonal else _perfil_circulo(r1, r1, segs)
        rings = [
            [Vector((x, y, -length * 0.5)) for x, y in prof0],
            [Vector((x, y, 0.0)) for x, y in profm],
            [Vector((x, y, length * 0.5)) for x, y in prof1],
        ]
        bm = self._construir_loft_bm(rings, cerrado_tapas=True)
        rot_m = Matrix((u, v, w)).transposed()
        return self._finalizar_bm(
            bm, sub, nombre, "brida_union", mat, loc=tuple(mid), rot_matrix=rot_m, bevel_r=min(r0, r1) * 0.09
        )

    def agregar_horquilla(
        self,
        sub: Any,
        nombre: str,
        base_pos: tuple[float, float, float],
        target_pos: tuple[float, float, float],
        width: float,
        thickness: float,
        r_eye: float,
        *,
        mat: str = "gris_estructura",
    ) -> list[Any]:
        vb, vt = Vector(base_pos), Vector(target_pos)
        fwd = (vt - vb).normalized()
        side = Vector((-fwd.y, fwd.x, 0.0))
        if side.length < 0.05:
            side = Vector((1.0, 0.0, 0.0))
        side = side.normalized()
        up = fwd.cross(side).normalized()
        rot_e = Matrix((side, fwd, up)).transposed().to_euler()
        bridge_pos = vb + fwd * (r_eye * 0.35)
        out = [
            self.agregar_placa_ochavada(
                sub, f"{nombre}_base", tuple(bridge_pos), width * 1.15, thickness * 1.4, r_eye * 1.4,
                rot=(rot_e.x, rot_e.y, rot_e.z), mat=mat, familia="brida_union", bevel_r=thickness * 0.14
            )
        ]
        for s_ear in (-1.0, 1.0):
            ear_c = vb.lerp(vt, 0.55) + side * (s_ear * (width * 0.5 - thickness * 0.35))
            out.append(
                self.agregar_placa_ochavada(
                    sub, f"{nombre}_oreja", tuple(ear_c), thickness * 0.85, (vt - vb).length + r_eye * 1.1, r_eye * 1.85,
                    rot=(rot_e.x, rot_e.y, rot_e.z), mat=mat, familia="brida_union", bevel_r=thickness * 0.10
                )
            )
        return out

    # ------------------------------------------------------------------
    # FAMILIA 4: cilindro_energia (celdas de plasma azul + jaulas + tapas)
    # ------------------------------------------------------------------
    def agregar_modulo_energia(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        radius: float,
        *,
        mat_nucleo: str = "azul_energia_nucleo",
        mat_camisa: str = "azul_energia",
        mat_tapa: str = "acero_mecanizado",
        mat_anillo: str = "naranja_atlas",
        n_anillos: int = 2,
    ) -> list[Any]:
        v0, v1 = Vector(p0), Vector(p1)
        ax = (v1 - v0).normalized()
        length = (v1 - v0).length
        u, v, w = _ortonormal(ax)
        rot_m = Matrix((u, v, w)).transposed()
        mid = v0.lerp(v1, 0.5)
        out: list[Any] = []

        # Nucleo brillante central
        bm_n = bmesh.new()
        bmesh.ops.create_cone(bm_n, cap_ends=True, cap_tris=False, segments=14, radius1=radius * 0.54, radius2=radius * 0.54, depth=length * 0.96)
        out.append(self._finalizar_bm(bm_n, sub, f"{nombre}_nucleo", "cilindro_energia", mat_nucleo, loc=tuple(mid), rot_matrix=rot_m))

        # Anillos de contencion y tapas biseladas
        for side_s, end_v in ((-1.0, v0), (1.0, v1)):
            c_tapa = end_v - ax * (side_s * length * 0.08)
            bm_c = bmesh.new()
            bmesh.ops.create_cone(bm_c, cap_ends=True, cap_tris=False, segments=14, radius1=radius * 1.02, radius2=radius * 0.88, depth=max(0.08, length * 0.16))
            out.append(self._finalizar_bm(bm_c, sub, f"{nombre}_tapa", "brida_union", mat_tapa, loc=tuple(c_tapa), rot_matrix=rot_m, bevel_r=radius * 0.08))

        for k in range(max(1, n_anillos)):
            frac = (k + 1) / float(n_anillos + 1)
            c_pos = v0.lerp(v1, frac)
            bm_a = bmesh.new()
            bmesh.ops.create_cone(bm_a, cap_ends=True, cap_tris=False, segments=14, radius1=radius * 1.06, radius2=radius * 1.06, depth=max(0.05, length * 0.08))
            out.append(self._finalizar_bm(bm_a, sub, f"{nombre}_collar", "anillo_abrazadera", mat_anillo, loc=tuple(c_pos), rot_matrix=rot_m, bevel_r=radius * 0.05))

        # Tubos externos emisivos en jaula alrededor del nucleo (look multi-tubo Ref 02)
        for j in range(4):
            ang = j * math.pi * 0.5 + math.pi * 0.25
            off = (u * math.cos(ang) + v * math.sin(ang)) * (radius * 0.68)
            bm_t = bmesh.new()
            bmesh.ops.create_cone(bm_t, cap_ends=True, cap_tris=False, segments=10, radius1=radius * 0.24, radius2=radius * 0.24, depth=length * 0.84)
            out.append(self._finalizar_bm(bm_t, sub, f"{nombre}_celda_{j}", "cilindro_energia", mat_camisa, loc=tuple(mid + off), rot_matrix=rot_m))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 5: piston_hidraulico (5 piezas articuladas reales)
    # ------------------------------------------------------------------
    def agregar_piston(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        *,
        r_cyl: float = 0.09,
        r_rod: float = 0.054,
        ratio_cyl: float = 0.58,
        mat_cyl: str = "gris_estructura",
        mat_rod: str = "acero_mecanizado",
        mat_collar: str = "naranja_atlas",
    ) -> list[Any]:
        v0, v1 = Vector(p0), Vector(p1)
        ax = v1 - v0
        length = ax.length
        if length < 0.04:
            return []
        d = ax / length
        u, v, w = _ortonormal(d)
        rot_m = Matrix((u, v, w)).transposed()
        split = v0 + d * (length * ratio_cyl)
        out: list[Any] = []

        # 1) Pie de montaje en p0
        out.append(self.agregar_brida(sub, f"{nombre}_pieA", tuple(v0 - d * (r_cyl * 0.25)), tuple(v0 + d * (r_cyl * 1.1)), r_cyl * 1.25, r_cyl * 1.15, mat=mat_cyl))
        # 2) Camisa hidraulica principal
        bm_c = bmesh.new()
        bmesh.ops.create_cone(bm_c, cap_ends=True, cap_tris=False, segments=14, radius1=r_cyl, radius2=r_cyl, depth=length * ratio_cyl)
        out.append(self._finalizar_bm(bm_c, sub, f"{nombre}_camisa", "piston_hidraulico", mat_cyl, loc=tuple(v0.lerp(split, 0.5)), rot_matrix=rot_m, bevel_r=r_cyl * 0.06))
        # 3) Collar reten acentuado en la boca de la camisa
        bm_k = bmesh.new()
        bmesh.ops.create_cone(bm_k, cap_ends=True, cap_tris=False, segments=14, radius1=r_cyl * 1.20, radius2=r_cyl * 1.16, depth=max(0.05, r_cyl * 1.1))
        out.append(self._finalizar_bm(bm_k, sub, f"{nombre}_reten", "anillo_abrazadera", mat_collar, loc=tuple(split), rot_matrix=rot_m, bevel_r=r_cyl * 0.05))
        # 4) Vastago cromado con solape real dentro de la camisa
        rod_a = v0 + d * (length * max(0.15, ratio_cyl - 0.14))
        bm_r = bmesh.new()
        bmesh.ops.create_cone(bm_r, cap_ends=True, cap_tris=False, segments=12, radius1=r_rod, radius2=r_rod, depth=(v1 - rod_a).length)
        out.append(self._finalizar_bm(bm_r, sub, f"{nombre}_vastago", "piston_hidraulico", mat_rod, loc=tuple(rod_a.lerp(v1, 0.5)), rot_matrix=rot_m))
        # 5) Pie de montaje en p1
        out.append(self.agregar_brida(sub, f"{nombre}_pieB", tuple(v1 - d * (r_rod * 1.4)), tuple(v1 + d * (r_rod * 0.35)), r_rod * 1.45, r_rod * 1.35, mat=mat_collar))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 6 y 7: tubo_curvo y cable_caida (trayectorias suaves reales)
    # ------------------------------------------------------------------
    def _barrer_tubo(
        self,
        sub: Any,
        nombre: str,
        puntos_suaves: Sequence[Vector],
        radio: float,
        *,
        segs: int = 10,
        familia: str = "tubo_curvo",
        mat: str = "cobre_conducto",
    ) -> Any:
        rings: list[list[Vector]] = []
        last_u: Vector | None = None
        last_t: Vector | None = None
        prof = _perfil_circulo(radio, radio, segs)
        n_pts = len(puntos_suaves)
        for i, p in enumerate(puntos_suaves):
            if i == 0:
                t = (puntos_suaves[1] - puntos_suaves[0]).normalized()
            elif i == n_pts - 1:
                t = (puntos_suaves[-1] - puntos_suaves[-2]).normalized()
            else:
                t = (puntos_suaves[i + 1] - puntos_suaves[i - 1]).normalized()
            if last_u is None or last_t is None:
                u, v, _ = _ortonormal(t)
            else:
                q = last_t.rotation_difference(t)
                u = (q @ last_u).normalized()
                u = (u - t * u.dot(t)).normalized()
                v = t.cross(u).normalized()
            last_u, last_t = u, t
            rings.append([p + u * px + v * py for px, py in prof])
        bm = self._construir_loft_bm(rings, cerrado_tapas=True)
        return self._finalizar_bm(bm, sub, nombre, familia, mat)

    def agregar_tubo_curvo(
        self,
        sub: Any,
        nombre: str,
        puntos: Sequence[tuple[float, float, float]],
        radio: float = 0.058,
        *,
        pasos: int = 5,
        segs: int = 10,
        mat: str = "cobre_conducto",
        con_bridas: bool = True,
        n_abrazaderas: int = 2,
        mat_abrazadera: str = "gris_estructura",
    ) -> list[Any]:
        suaves = _curva_catmull_rom([Vector(p) for p in puntos], pasos_por_tramo=pasos)
        out = [self._barrer_tubo(sub, nombre, suaves, radio, segs=segs, familia="tubo_curvo", mat=mat)]
        if con_bridas and len(suaves) >= 2:
            d0 = (suaves[1] - suaves[0]).normalized()
            d1 = (suaves[-1] - suaves[-2]).normalized()
            out.append(self.agregar_brida(sub, f"{nombre}_bridaA", tuple(suaves[0] - d0 * (radio * 0.4)), tuple(suaves[0] + d0 * (radio * 1.4)), radio * 1.65, radio * 1.55, mat=mat_abrazadera))
            out.append(self.agregar_brida(sub, f"{nombre}_bridaB", tuple(suaves[-1] - d1 * (radio * 1.4)), tuple(suaves[-1] + d1 * (radio * 0.4)), radio * 1.55, radio * 1.65, mat=mat_abrazadera))
        if n_abrazaderas > 0 and len(suaves) > 4:
            for k in range(n_abrazaderas):
                idx = int((k + 1) * len(suaves) / (n_abrazaderas + 1))
                idx = max(1, min(len(suaves) - 2, idx))
                dk = (suaves[idx + 1] - suaves[idx - 1]).normalized()
                out.append(self.agregar_abrazadera_circular(sub, f"{nombre}_clmp_{k}", tuple(suaves[idx]), tuple(dk), radio * 1.38, radio * 1.8, mat=mat_abrazadera))
        return out

    def agregar_cable_caida(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        *,
        radio: float = 0.030,
        sag: float = 0.20,
        lateral: tuple[float, float, float] = (0.0, 0.0, 0.0),
        pasos: int = 10,
        mat: str = "goma_cable",
        mat_bota: str = "gris_estructura",
    ) -> list[Any]:
        v0, v1 = Vector(p0), Vector(p1)
        lat = Vector(lateral)
        pts = [v0.lerp(v1, i / float(pasos)) + lat * math.sin(math.pi * i / float(pasos)) + Vector((0.0, 0.0, -sag * math.sin(math.pi * i / float(pasos)))) for i in range(pasos + 1)]
        out = [self._barrer_tubo(sub, nombre, pts, radio, segs=8, familia="cable_caida", mat=mat)]
        d0 = (pts[1] - pts[0]).normalized()
        d1 = (pts[-1] - pts[-2]).normalized()
        out.append(self.agregar_brida(sub, f"{nombre}_botaA", tuple(v0 - d0 * (radio * 0.5)), tuple(v0 + d0 * (radio * 2.1)), radio * 1.75, radio * 1.35, mat=mat_bota))
        out.append(self.agregar_brida(sub, f"{nombre}_botaB", tuple(v1 - d1 * (radio * 2.1)), tuple(v1 + d1 * (radio * 0.5)), radio * 1.35, radio * 1.75, mat=mat_bota))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 8: articulacion_mecanica (rotulas, tambores, ejes y topes)
    # ------------------------------------------------------------------
    def agregar_articulacion(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        axis: tuple[float, float, float],
        radius: float,
        width: float,
        *,
        mat_carcasa: str = "gris_carcasa_medio",
        mat_tambor: str = "gris_estructura",
        mat_eje: str = "acero_mecanizado",
        mat_aro: str = "naranja_atlas",
    ) -> list[Any]:
        c = Vector(center)
        ax = Vector(axis).normalized()
        u, v, w = _ortonormal(ax)
        rot_m = Matrix((u, v, w)).transposed()
        out: list[Any] = []

        # Tambor giratorio central
        bm_t = bmesh.new()
        bmesh.ops.create_cone(bm_t, cap_ends=True, cap_tris=False, segments=18, radius1=radius, radius2=radius, depth=width)
        out.append(self._finalizar_bm(bm_t, sub, f"{nombre}_tambor", "articulacion_mecanica", mat_tambor, loc=center, rot_matrix=rot_m, bevel_r=radius * 0.08))

        # Guardas laterales octogonales de la carcasa de soporte
        bm_g = bmesh.new()
        bmesh.ops.create_cone(bm_g, cap_ends=True, cap_tris=False, segments=12, radius1=radius * 1.16, radius2=radius * 1.08, depth=width * 0.42)
        out.append(self._finalizar_bm(bm_g, sub, f"{nombre}_carcasa", "brida_union", mat_carcasa, loc=center, rot_matrix=rot_m, bevel_r=radius * 0.06))

        # Eje pasante de acero mecanizado
        bm_e = bmesh.new()
        bmesh.ops.create_cone(bm_e, cap_ends=True, cap_tris=False, segments=16, radius1=radius * 0.46, radius2=radius * 0.46, depth=width * 1.24)
        out.append(self._finalizar_bm(bm_e, sub, f"{nombre}_eje", "articulacion_mecanica", mat_eje, loc=center, rot_matrix=rot_m, bevel_r=radius * 0.05))

        # Aros exteriores acentuados
        for side_s in (-1.0, 1.0):
            p_aro = c + ax * (side_s * width * 0.46)
            bm_a = bmesh.new()
            bmesh.ops.create_cone(bm_a, cap_ends=True, cap_tris=False, segments=16, radius1=radius * 0.82, radius2=radius * 0.72, depth=width * 0.16)
            out.append(self._finalizar_bm(bm_a, sub, f"{nombre}_aro", "anillo_abrazadera", mat_aro, loc=tuple(p_aro), rot_matrix=rot_m, bevel_r=radius * 0.04))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 9: disipador_aletas
    # ------------------------------------------------------------------
    def agregar_disipador(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        size_xyz: tuple[float, float, float],
        *,
        rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
        n_fins: int = 6,
        eje_aletas: str = "y",
        mat_marco: str = "gris_estructura",
        mat_aleta: str = "gris_carcasa_claro",
    ) -> list[Any]:
        sx, sy, sz = size_xyz
        rot_m = self._matriz_local(center, rot)
        c = Vector(center)
        out = [
            self.agregar_placa_ochavada(
                sub, f"{nombre}_marco", center, sx, sy, sz, rot=rot, taper_top=0.92, mat=mat_marco, familia="brida_union", bevel_r=min(sx, sy, sz) * 0.08
            )
        ]
        n = max(3, int(n_fins))
        for i in range(n):
            frac = -0.38 + 0.76 * (i / float(n - 1))
            if eje_aletas == "y":
                p_loc = Vector((0.0, sy * frac, 0.0))
                fx, fy, fz = sx * 1.12, (sy / n) * 0.44, sz * 0.78
            else:
                p_loc = Vector((sx * frac, 0.0, 0.0))
                fx, fy, fz = (sx / n) * 0.44, sy * 1.12, sz * 0.78
            out.append(
                self.agregar_placa_ochavada(
                    sub, f"{nombre}_aleta_{i}", tuple(c + rot_m @ p_loc), fx, fy, fz, rot=rot, taper_top=0.88, mat=mat_aleta, familia="disipador_aletas", bevel_r=min(fx, fy, fz) * 0.10
                )
            )
        return out

    # ------------------------------------------------------------------
    # FAMILIA 10: engranaje_corona
    # ------------------------------------------------------------------
    def agregar_corona_dentada(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        axis: tuple[float, float, float],
        r_outer: float,
        thickness: float,
        *,
        n_teeth: int = 16,
        mat_cuerpo: str = "gris_estructura",
        mat_acento: str = "naranja_atlas",
    ) -> list[Any]:
        c = Vector(center)
        ax = Vector(axis).normalized()
        u, v, w = _ortonormal(ax)
        rot_m = Matrix((u, v, w)).transposed()
        rot_e = rot_m.to_euler()
        out: list[Any] = []

        bm_ring = bmesh.new()
        bmesh.ops.create_cone(bm_ring, cap_ends=True, cap_tris=False, segments=max(18, n_teeth), radius1=r_outer * 0.90, radius2=r_outer * 0.88, depth=thickness)
        out.append(self._finalizar_bm(bm_ring, sub, f"{nombre}_aro", "engranaje_corona", mat_cuerpo, loc=center, rot_matrix=rot_m, bevel_r=thickness * 0.12))

        bm_lip = bmesh.new()
        bmesh.ops.create_cone(bm_lip, cap_ends=True, cap_tris=False, segments=max(18, n_teeth), radius1=r_outer * 0.96, radius2=r_outer * 0.96, depth=thickness * 0.34)
        out.append(self._finalizar_bm(bm_lip, sub, f"{nombre}_borde", "anillo_abrazadera", mat_acento, loc=center, rot_matrix=rot_m, bevel_r=thickness * 0.08))

        tooth_w = (2.0 * math.pi * r_outer / max(8, n_teeth)) * 0.44
        for i in range(n_teeth):
            ang = 2.0 * math.pi * i / n_teeth
            radial = u * math.cos(ang) + v * math.sin(ang)
            tang = -u * math.sin(ang) + v * math.cos(ang)
            p_tooth = c + radial * (r_outer * 0.93)
            r_tooth = Matrix((tang, radial, ax)).transposed().to_euler()
            out.append(
                self.agregar_placa_ochavada(
                    sub, f"{nombre}_d_{i}", tuple(p_tooth), tooth_w, r_outer * 0.14, thickness * 0.72,
                    rot=(r_tooth.x, r_tooth.y, r_tooth.z), taper_top=0.76, mat=mat_cuerpo, familia="engranaje_corona", bevel_r=tooth_w * 0.08
                )
            )
        return out

    # ------------------------------------------------------------------
    # FAMILIA 11: muelle_helicoidal (helice 3D verdadera + asientos)
    # ------------------------------------------------------------------
    def agregar_muelle(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        *,
        r_coil: float = 0.11,
        r_wire: float = 0.024,
        turns: float = 5.0,
        mat: str = "acero_mecanizado",
        mat_seat: str = "gris_estructura",
    ) -> list[Any]:
        v0, v1 = Vector(p0), Vector(p1)
        ax = v1 - v0
        length = ax.length
        if length < 0.05:
            return []
        d = ax / length
        u, v, _ = _ortonormal(d)
        pasos = max(24, int(turns * 10))
        pts = [
            v0 + d * (length * (i / float(pasos))) + (u * math.cos(2.0 * math.pi * turns * (i / float(pasos))) + v * math.sin(2.0 * math.pi * turns * (i / float(pasos)))) * r_coil
            for i in range(pasos + 1)
        ]
        out = [self._barrer_tubo(sub, nombre, pts, r_wire, segs=6, familia="muelle_helicoidal", mat=mat)]
        out.append(self.agregar_abrazadera_circular(sub, f"{nombre}_asA", tuple(v0 + d * (r_wire * 0.8)), tuple(d), r_coil + r_wire * 1.5, r_wire * 2.8, mat=mat_seat))
        out.append(self.agregar_abrazadera_circular(sub, f"{nombre}_asB", tuple(v1 - d * (r_wire * 0.8)), tuple(d), r_coil + r_wire * 1.5, r_wire * 2.8, mat=mat_seat))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 12: cono_tobera (bocas octogonales y parabolicas)
    # ------------------------------------------------------------------
    def agregar_cono_tobera(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        r0: float,
        r1: float,
        *,
        segs: int = 8,
        mat: str = "gris_estructura",
        bevel_r: float = 0.02,
    ) -> Any:
        v0, v1 = Vector(p0), Vector(p1)
        ax = (v1 - v0).normalized()
        u, v, w = _ortonormal(ax)
        rot_m = Matrix((u, v, w)).transposed()
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r0, radius2=r1, depth=(v1 - v0).length)
        return self._finalizar_bm(bm, sub, nombre, "cono_tobera", mat, loc=tuple(v0.lerp(v1, 0.5)), rot_matrix=rot_m, bevel_r=bevel_r)

    def agregar_boca_octogonal(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        rx: float,
        ry: float,
        *,
        mat_shroud: str = "gris_carcasa_medio",
        mat_rim: str = "naranja_atlas",
        mat_glow: str = "azul_energia",
    ) -> list[Any]:
        v0, v1 = Vector(p0), Vector(p1)
        d = (v1 - v0).normalized()
        length = (v1 - v0).length
        est = [
            (tuple(v0), _perfil_octogonal(rx * 1.06, ry * 1.06, 0.28)),
            (tuple(v0 + d * (length * 0.45)), _perfil_octogonal(rx * 1.12, ry * 1.12, 0.28)),
            (tuple(v1), _perfil_octogonal(rx * 0.96, ry * 0.96, 0.30)),
        ]
        out = [self.agregar_carcasa_loft(sub, f"{nombre}_cuerpo", est, mat=mat_shroud, familia="cono_tobera", bevel_r=min(rx, ry) * 0.08)]
        out.append(
            self.agregar_abrazadera_octogonal(sub, f"{nombre}_faja", tuple(v0 + d * (length * 0.28)), tuple(d), rx * 1.14, ry * 1.14, length * 0.26, mat=mat_rim)
        )
        out.append(self.agregar_cono_tobera(sub, f"{nombre}_anima", tuple(v0 + d * (length * 0.78)), tuple(v1 + d * 0.03), rx * 0.56, rx * 0.48, segs=8, mat=mat_glow, bevel_r=0.0))
        return out

    def agregar_parabolica(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        aim_dir: tuple[float, float, float],
        radius: float,
        *,
        mat_dish: str = "gris_carcasa_claro",
        mat_hub: str = "naranja_atlas",
        mat_feed: str = "acero_mecanizado",
    ) -> list[Any]:
        c = Vector(center)
        ax = Vector(aim_dir).normalized()
        u, v, w = _ortonormal(ax)
        rings = [
            [Vector((x, y, 0.0)) for x, y in _perfil_circulo(radius * 0.26, radius * 0.26, 16)],
            [Vector((x, y, radius * 0.14)) for x, y in _perfil_circulo(radius * 0.68, radius * 0.68, 16)],
            [Vector((x, y, radius * 0.36)) for x, y in _perfil_circulo(radius, radius, 16)],
        ]
        bm = self._construir_loft_bm(rings, cerrado_tapas=True)
        rot_m = Matrix((u, v, w)).transposed()
        out = [self._finalizar_bm(bm, sub, f"{nombre}_plato", "cono_tobera", mat_dish, loc=center, rot_matrix=rot_m, bevel_r=radius * 0.03)]
        out.append(self.agregar_brida(sub, f"{nombre}_base", tuple(c - ax * (radius * 0.24)), tuple(c + ax * (radius * 0.08)), radius * 0.34, radius * 0.28, mat=mat_hub))
        tip = c + ax * (radius * 0.68)
        out.append(self.agregar_cono_tobera(sub, f"{nombre}_emisor", tuple(c + ax * (radius * 0.56)), tuple(tip), radius * 0.16, radius * 0.07, segs=10, mat=mat_hub, bevel_r=0.008))
        for k in range(3):
            ang = k * 2.0 * math.pi / 3.0
            p_rim = c + (u * math.cos(ang) + v * math.sin(ang)) * (radius * 0.78) + ax * (radius * 0.28)
            out.append(self.agregar_brida(sub, f"{nombre}_tir_{k}", tuple(p_rim), tuple(tip - ax * (radius * 0.08)), radius * 0.045, radius * 0.04, mat=mat_feed))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 13: esfera_cupula (sensores opticos y rotulas esfericas)
    # ------------------------------------------------------------------
    def agregar_rotula(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        radius: float,
        *,
        axis: tuple[float, float, float] = (0.0, 0.0, 1.0),
        mat_esfera: str = "acero_mecanizado",
        mat_aro: str = "naranja_atlas",
    ) -> list[Any]:
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=10, radius=radius)
        out = [self._finalizar_bm(bm, sub, f"{nombre}_esf", "esfera_cupula", mat_esfera, loc=center)]
        out.append(self.agregar_abrazadera_circular(sub, f"{nombre}_collar", center, axis, radius * 1.12, radius * 0.42, mat=mat_aro))
        return out

    def agregar_cupula_sensor(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        aim_dir: tuple[float, float, float],
        radius: float,
        *,
        mat_carcasa: str = "gris_carcasa_medio",
        mat_lente: str = "azul_energia",
        mat_bisel: str = "naranja_atlas",
    ) -> list[Any]:
        c = Vector(center)
        ax = Vector(aim_dir).normalized()
        out = [
            self.agregar_brida(sub, f"{nombre}_caja", tuple(c - ax * (radius * 1.1)), tuple(c + ax * (radius * 0.2)), radius * 1.25, radius * 1.15, octogonal=True, mat=mat_carcasa),
            self.agregar_abrazadera_circular(sub, f"{nombre}_aro", tuple(c + ax * (radius * 0.15)), tuple(ax), radius * 0.96, radius * 0.34, mat=mat_bisel),
        ]
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=14, v_segments=8, radius=radius * 0.72)
        out.append(self._finalizar_bm(bm, sub, f"{nombre}_optica", "esfera_cupula", mat_lente, loc=tuple(c + ax * (radius * 0.18))))
        return out

    # ------------------------------------------------------------------
    # FAMILIA 14: anillo_abrazadera
    # ------------------------------------------------------------------
    def agregar_abrazadera_circular(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        axis: tuple[float, float, float],
        radius: float,
        length: float,
        *,
        mat: str = "gris_carcasa_claro",
    ) -> Any:
        u, v, w = _ortonormal(Vector(axis))
        rot_m = Matrix((u, v, w)).transposed()
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=14, radius1=radius, radius2=radius, depth=length)
        return self._finalizar_bm(bm, sub, nombre, "anillo_abrazadera", mat, loc=center, rot_matrix=rot_m, bevel_r=min(radius, length) * 0.10)

    def agregar_abrazadera_octogonal(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        axis: tuple[float, float, float],
        rx: float,
        ry: float,
        length: float,
        *,
        mat: str = "gris_carcasa_claro",
    ) -> Any:
        c = Vector(center)
        d = Vector(axis).normalized()
        p0, p1 = c - d * (length * 0.5), c + d * (length * 0.5)
        prof = _perfil_octogonal(rx, ry, 0.28)
        return self.agregar_carcasa_loft(sub, nombre, [(tuple(p0), prof), (tuple(p1), prof)], axis_hint=tuple(d), mat=mat, familia="anillo_abrazadera", bevel_r=min(rx, ry, length) * 0.08)

    # ------------------------------------------------------------------
    # FAMILIA 15: fijacion_soporte (escotillas, antenas, pernos y bisagras)
    # ------------------------------------------------------------------
    def agregar_escotilla(
        self,
        sub: Any,
        nombre: str,
        center: tuple[float, float, float],
        sx: float,
        sy: float,
        sz: float,
        *,
        rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
        mat_tapa: str = "gris_carcasa_claro",
        mat_bisagra: str = "naranja_atlas",
        mat_asa: str = "acero_mecanizado",
    ) -> list[Any]:
        rot_m = self._matriz_local(center, rot)
        c = Vector(center)
        out = [
            self.agregar_placa_ochavada(
                sub, f"{nombre}_tapa", center, sx, sy, sz, rot=rot, taper_top=0.88, mat=mat_tapa, familia="fijacion_soporte", bevel_r=min(sx, sy, sz) * 0.10
            )
        ]
        for s_h in (-0.32, 0.32):
            p_hinge = c + rot_m @ Vector((s_h * sx, -sy * 0.44, sz * 0.25))
            h_ax = rot_m @ Vector((1.0, 0.0, 0.0))
            out.append(self.agregar_abrazadera_circular(sub, f"{nombre}_bisagra", tuple(p_hinge), tuple(h_ax), sz * 0.48, sx * 0.16, mat=mat_bisagra))
        p_asa = c + rot_m @ Vector((0.0, sy * 0.30, sz * 0.42))
        out.append(self.agregar_placa_ochavada(sub, f"{nombre}_cierre", tuple(p_asa), sx * 0.28, sy * 0.14, sz * 0.55, rot=rot, mat=mat_asa, familia="fijacion_soporte", bevel_r=sz * 0.08))
        return out

    def agregar_antena(
        self,
        sub: Any,
        nombre: str,
        base_pos: tuple[float, float, float],
        height: float,
        *,
        tilt_xy: tuple[float, float] = (0.0, 0.0),
        mat_base: str = "gris_estructura",
        mat_mast: str = "acero_mecanizado",
        mat_collar: str = "naranja_atlas",
        mat_tip: str = "azul_energia",
    ) -> list[Any]:
        b = Vector(base_pos)
        ax = Vector((tilt_xy[0], tilt_xy[1], 1.0)).normalized()
        p1 = b + ax * (height * 0.18)
        p2 = b + ax * (height * 0.58)
        p3 = b + ax * (height * 0.92)
        p4 = b + ax * height
        out = [
            self.agregar_brida(sub, f"{nombre}_pie", tuple(b - ax * 0.05), tuple(p1), 0.11, 0.075, mat=mat_base),
            self.agregar_cono_tobera(sub, f"{nombre}_tramo1", tuple(p1 - ax * 0.03), tuple(p2), 0.048, 0.032, segs=10, mat=mat_mast, bevel_r=0.004),
            self.agregar_abrazadera_circular(sub, f"{nombre}_collar", tuple(p2), tuple(ax), 0.046, 0.08, mat=mat_collar),
            self.agregar_cono_tobera(sub, f"{nombre}_latigo", tuple(p2 - ax * 0.02), tuple(p3), 0.026, 0.015, segs=8, mat=mat_mast, bevel_r=0.002),
            self.agregar_cono_tobera(sub, f"{nombre}_punta", tuple(p3 - ax * 0.01), tuple(p4), 0.024, 0.014, segs=8, mat=mat_tip, bevel_r=0.002),
        ]
        return out

    def agregar_pernos_fila(
        self,
        sub: Any,
        nombre: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        normal: tuple[float, float, float],
        *,
        cantidad: int = 4,
        radio: float = 0.038,
        altura: float = 0.032,
        mat: str = "acero_mecanizado",
        anfitrion: Any | None = None,
    ) -> list[Any]:
        v0, v1 = Vector(p0), Vector(p1)
        n_base = Vector(normal).normalized()
        bvh_host: BVHTree | None = None
        if anfitrion is not None and getattr(anfitrion, "type", "") == "MESH":
            bpy.context.view_layer.update()
            bm_h = bmesh.new()
            bm_h.from_mesh(anfitrion.data)
            bm_h.transform(anfitrion.matrix_world)
            bvh_host = BVHTree.FromBMesh(bm_h)
            bm_h.free()

        out: list[Any] = []
        for i in range(max(1, cantidad)):
            frac = 0.5 if cantidad == 1 else i / float(cantidad - 1)
            p_raw = v0.lerp(v1, frac)
            n_loc = n_base
            if bvh_host is not None:
                hit_loc, hit_n, _, _ = bvh_host.find_nearest(p_raw)
                if hit_loc is not None:
                    p_raw = hit_loc
                    if hit_n is not None and hit_n.length > 1e-4:
                        n_loc = hit_n.normalized()
                    c = p_raw + n_loc * (altura * 0.15)
                else:
                    c = p_raw + n_loc * (altura * 0.25)
            else:
                c = p_raw + n_loc * (altura * 0.25)
            rot_i = Matrix(_ortonormal(n_loc)).transposed()
            bm = bmesh.new()
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=6, radius1=radio, radius2=radio * 0.86, depth=altura * 1.4)
            out.append(self._finalizar_bm(bm, sub, f"{nombre}_{i}", "fijacion_soporte", mat, loc=tuple(c), rot_matrix=rot_i, bevel_r=radio * 0.12))
        return out

    def resumen_jerarquia(self) -> dict[str, Any]:
        """Devuelve conteo real por familia, total de piezas y presupuesto LOD0 / LOD1 / LOD2."""
        por_familia: dict[str, int] = {}
        por_modulo: dict[str, int] = {}
        subconjuntos: set[str] = set()
        modulos: set[str] = set()
        tris = 0
        for obj in self.objetos:
            fam = str(obj.get("kit_familia", "desconocida"))
            mod = str(obj.get("kit_modulo", "raiz"))
            sub = str(obj.get("kit_subconjunto", "sub"))
            por_familia[fam] = por_familia.get(fam, 0) + 1
            por_modulo[mod] = por_modulo.get(mod, 0) + 1
            subconjuntos.add(f"{mod}/{sub}")
            modulos.add(mod)
            tris += int(obj.get("kit_tris", 0))
        return {
            "unidad": self.nombre_raiz,
            "piezas_totales": len(self.objetos),
            "familias_presentes": len(por_familia),
            "por_familia": dict(sorted(por_familia.items())),
            "por_modulo": dict(sorted(por_modulo.items())),
            "triangulos_lod0": tris,
            "lod": {
                "LOD0_cercano": {"objetos": len(self.objetos), "triangulos": tris, "estrategia": "todas las piezas articulables e islas individuales"},
                "LOD1_medio": {"objetos": len(subconjuntos), "triangulos": round(tris * 0.58), "estrategia": "fusionado por subconjunto mecanico"},
                "LOD2_lejano": {"objetos": len(modulos), "triangulos": round(tris * 0.28), "estrategia": "fusionado por modulo principal animado"},
            },
        }
