"""Cadena de anclajes: modelar encadenando puntos de origen en vez de escribir coordenadas sueltas.

Se usa dentro de Blender (-b) junto a `kit_hardsurface`. Un agente marca un punto, avanza o gira desde él, guarda el
siguiente con un nombre y engancha las piezas a esos anclajes. Si mueve un anclaje, todo lo que cuelga de él se mueve.

    c = Cadena("pata_FL", origen=(2.0, 1.8, 2.7), adelante=(1, 0, 0), arriba=(0, 0, 1))
    c.punto("cadera", radio=0.35)
    c.girar(cabeceo=-35).avanzar(1.6).punto("rodilla", radio=0.28)
    c.girar(cabeceo=95).avanzar(2.1).punto("tobillo", radio=0.22)
    c.forma(ens, sub, "femur", "cadera", "rodilla")          # carcasa que sigue la cadena
    c.piston(ens, sub, "piston_femur", "cadera", "rodilla", desfase=(0, 0.3, 0))
    c.guardar()                                             # deja los anclajes en la escena para el taller de tacto
    print(c.describir())                                     # texto con posiciones, largos y ángulos

Marco de cada anclaje: Z local = hacia delante (la dirección de avance), Y local = «arriba» de la sección, X local = lado.
Ángulos en grados: cabeceo gira sobre X local (sube/baja la punta), guiñada sobre Y local (izquierda/derecha), alabeo sobre Z local.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import bpy  # type: ignore[import-not-found]
from mathutils import Matrix, Vector  # type: ignore[import-not-found]
from mathutils.bvhtree import BVHTree  # type: ignore[import-not-found]


@dataclass
class Anclaje:
    nombre: str
    matriz: Matrix  # 4x4 en coordenadas del mundo
    radio: float | tuple[float, float] | None = None
    cadena: str = ""
    previo: str | None = None
    extra: dict = field(default_factory=dict)
    articula: bool = True  # False = punto intermedio de forma, no es una articulación (no crea hueso)

    @property
    def pos(self) -> Vector:
        return self.matriz.to_translation()

    @property
    def adelante(self) -> Vector:
        return self.matriz.to_3x3().col[2].normalized()

    @property
    def arriba(self) -> Vector:
        return self.matriz.to_3x3().col[1].normalized()

    @property
    def lado(self) -> Vector:
        return self.matriz.to_3x3().col[0].normalized()

    def radios(self) -> tuple[float, float]:
        if self.radio is None:
            return (0.1, 0.1)
        return (self.radio, self.radio) if isinstance(self.radio, (int, float)) else tuple(self.radio)


def _marco(adelante, arriba) -> Matrix:
    z = Vector(adelante).normalized()
    y = Vector(arriba)
    y = (y - z * y.dot(z))
    if y.length < 1e-6:  # «arriba» paralelo a «adelante»: se elige otro de referencia
        y = Vector((0, 0, 1)) if abs(z.z) < 0.9 else Vector((0, 1, 0))
        y = y - z * y.dot(z)
    y.normalize()
    x = y.cross(z).normalized()
    return Matrix((x, y, z)).transposed()


def _giro(cabeceo: float, guinada: float, alabeo: float) -> Matrix:
    """Cabeceo positivo sube la punta (hacia Y local), guiñada positiva la lleva hacia X local, alabeo gira sobre el avance."""
    return (Matrix.Rotation(math.radians(-cabeceo), 4, "X") @ Matrix.Rotation(math.radians(guinada), 4, "Y")
            @ Matrix.Rotation(math.radians(alabeo), 4, "Z"))


def _marcos_tramo(tramo) -> list:
    """Orientación de la sección en cada anclaje: mira a lo largo de la cadena en ese punto (media del tramo de entrada y el de
    salida) y conserva su «arriba». Así una rodilla no queda torcida aunque el anclaje se guardara antes de girar hacia la tibia."""
    qs = []
    for k, a in enumerate(tramo):
        ent = (a.pos - tramo[k - 1].pos).normalized() if k > 0 else None
        sal = (tramo[k + 1].pos - a.pos).normalized() if k < len(tramo) - 1 else None
        tang = (ent + sal) if ent is not None and sal is not None else (ent if sal is None else sal)
        qs.append(_marco(tang, a.arriba).to_quaternion())
    return qs


def _etiquetar(objs, anclaje):
    """Marca cada pieza con el anclaje cuyo hueso la moverá."""
    for o in objs if isinstance(objs, (list, tuple)) else [objs]:
        if anclaje is not None:
            o["anclaje_hueso"] = anclaje
    return objs


def _hueso_del_tramo(tramo) -> str | None:
    """Una pieza que va de un anclaje a otro se mueve con la primera articulación que hay después de su inicio."""
    for a in tramo[1:]:
        if a.articula:
            return a.nombre
    return tramo[-1].nombre if len(tramo) > 1 else tramo[0].nombre


def _articulacion_previa(a) -> str | None:
    p = a.previo
    while p is not None and not Cadena.todos[p].articula:
        p = Cadena.todos[p].previo
    return p


def _hueso_de(anclaje, huesos: set) -> str:
    """Hueso para una etiqueta: el suyo si es articulación con hueso; si no, el de la siguiente articulación de su cadena; si no hay, «raiz»."""
    if anclaje is None:
        return "raiz"
    if anclaje in huesos:
        return anclaje
    a = Cadena.todos.get(anclaje)
    if a is None:
        return "raiz"
    despues = False
    for b in Cadena.todos.values():
        if b.nombre == anclaje:
            despues = True
        elif despues and b.cadena == a.cadena and b.nombre in huesos:
            return b.nombre
    p = _articulacion_previa(a)
    return p if p in huesos else "raiz"


class Cadena:
    """Tortuga 3D que deja anclajes con nombre. Todas las cadenas de una escena comparten el registro `Cadena.todos`."""

    todos: dict[str, Anclaje] = {}
    pistones: dict[str, dict] = {}
    cables: dict[str, dict] = {}
    uniones: list[dict] = []

    def __init__(self, nombre: str, origen=(0.0, 0.0, 0.0), adelante=(0.0, 0.0, 1.0), arriba=(0.0, 1.0, 0.0), *, desde: str | None = None,
                 espejo: str | None = None):
        """`espejo` = "x", "y" o "xy": la cadena se diseña igual que la original, pero sus anclajes se guardan reflejados en esos ejes
        del mundo (patas derecha/izquierda o delantera/trasera exactas). Origen, direcciones y destinos se dan sin reflejar."""
        self.nombre = nombre
        self.espejo = espejo
        self.S = Matrix.Diagonal([(-1 if e in (espejo or "") else 1) for e in "xyz"] + [1])
        self.Sl = Matrix.Diagonal((-1, 1, 1, 1)) if espejo and len(espejo) % 2 else Matrix.Identity(4)
        if desde is not None:  # rama que nace de un anclaje existente
            base = Cadena.todos[desde]
            self.m = self._reflejar(base.matriz)
            self.ultimo: str | None = desde
        else:
            self.m = Matrix.Translation(Vector(origen)) @ _marco(adelante, arriba).to_4x4()
            self.ultimo = None
        self.propios: list[str] = []

    def _reflejar(self, m: Matrix) -> Matrix:
        """Pasa un marco entre el espacio de diseño y el mundo (es su propia inversa). Con un número impar de ejes reflejados
        también invierte el «lado» local para que el marco siga siendo de mano derecha."""
        return self.S @ m @ self.Sl if self.espejo else m.copy()

    # ---------- movimiento
    def avanzar(self, d: float) -> "Cadena":
        self.m = self.m @ Matrix.Translation((0, 0, d))
        return self

    def mover(self, lado: float = 0.0, arriba: float = 0.0, adelante: float = 0.0) -> "Cadena":
        self.m = self.m @ Matrix.Translation((lado, arriba, adelante))
        return self

    def girar(self, cabeceo: float = 0.0, guinada: float = 0.0, alabeo: float = 0.0) -> "Cadena":
        self.m = self.m @ _giro(cabeceo, guinada, alabeo)
        return self

    def apuntar(self, destino, arriba=None) -> "Cadena":
        """Gira para mirar hacia un punto (o hacia un anclaje por su nombre) manteniendo la posición."""
        p = (self.S @ Cadena.todos[destino].matriz).to_translation() if isinstance(destino, str) else Vector(destino)
        pos = self.m.to_translation()
        up = Vector(arriba) if arriba is not None else self.m.to_3x3().col[1]
        self.m = Matrix.Translation(pos) @ _marco(p - pos, up).to_4x4()
        return self

    def ir(self, nombre: str) -> "Cadena":
        self.m = self._reflejar(Cadena.todos[nombre].matriz)
        self.ultimo = nombre
        return self

    def rama(self, nombre: str) -> "Cadena":
        """Nueva cadena que sale del último anclaje (o de la posición actual si aún no hay ninguno)."""
        c = Cadena(nombre, espejo=self.espejo)
        c.m, c.ultimo = self.m.copy(), self.ultimo
        return c

    # ---------- anclajes
    def punto(self, nombre: str, radio=None, *, articula: bool = True, limites: dict | None = None, union: str | None = None,
              **extra) -> "Cadena":
        """`limites` = rango de la articulación en grados, p. ej. {"cabeceo": (-10, 120)}; los ejes que no se dan quedan bloqueados.
        El esqueleto lo aplica como restricción y `doblar` se niega a salirse de él.
        `union` = "bisagra" (solo cabeceo: un eje, como una rodilla) o "rotula" (los tres ejes). Una bisagra con límites en otro eje es
        un error de diseño y `comprobar_uniones` lo dice; sin límites, la bisagra gira libre en cabeceo y bloquea los otros dos."""
        if union not in (None, "bisagra", "rotula"):
            raise ValueError(f"Unión de articulación desconocida: {union} (usa «bisagra» o «rotula»).")
        if union == "bisagra" and not limites:
            limites = {"cabeceo": (-180, 180)}
        if limites:
            extra["limites"] = limites
        if union:
            extra["union"] = union
        if nombre in Cadena.todos:
            raise ValueError(f"El anclaje «{nombre}» ya existe.")
        Cadena.todos[nombre] = Anclaje(nombre, self._reflejar(self.m), radio, self.nombre, self.ultimo, extra, articula)
        self.ultimo = nombre
        self.propios.append(nombre)
        return self

    @staticmethod
    def a(nombre: str) -> Anclaje:
        return Cadena.todos[nombre]

    @staticmethod
    def en(nombre: str, lado: float = 0.0, arriba: float = 0.0, adelante: float = 0.0) -> Vector:
        """Punto del mundo desplazado en el marco local de un anclaje."""
        return Cadena.todos[nombre].matriz @ Vector((lado, arriba, adelante))

    @staticmethod
    def en_tramo(desde: str, hasta: str, t: float, lado: float = 0.0, arriba: float = 0.0) -> Vector:
        """Punto a una fracción `t` del tramo desde→hasta, desplazado con la orientación DEL TRAMO (no la del anclaje).
        Hace falta porque un anclaje guarda su marco antes del siguiente giro: «5 cm delante del codo» con `en()` sigue la
        dirección del húmero, no la del antebrazo. `lado` = hacia el lado del anclaje de inicio, `arriba` = hacia su «arriba»."""
        A, B = Cadena.todos[desde], Cadena.todos[hasta]
        z = (B.pos - A.pos).normalized()
        x = (A.lado - z * A.lado.dot(z)).normalized()
        y = (A.arriba - z * A.arriba.dot(z) - x * A.arriba.dot(x)).normalized()
        return A.pos.lerp(B.pos, t) + x * lado + y * arriba

    # ---------- piezas sobre la cadena
    def _tramo(self, desde: str, hasta: str) -> list[Anclaje]:
        nombres = self.propios
        i, j = nombres.index(desde), nombres.index(hasta)
        return [Cadena.todos[n] for n in nombres[min(i, j):max(i, j) + 1]]

    def forma(self, ens, sub, nombre: str, desde: str, hasta: str, *, pasos: int | str = "auto", pasos_max: int = 4, perfil=None,
              chaflan: float = 0.26, mat: str = "gris_carcasa_medio", bevel_r: float = 0.02):
        """Carcasa que sigue la cadena entre dos anclajes. Cada sección se orienta con el marco del anclaje (no gira sola)
        y su tamaño se interpola entre los radios declarados. `perfil(rx, ry, t)` permite otra sección; por defecto, octógono.
        `pasos="auto"` pone secciones solo donde la cadena se curva o cambia de grosor (1 por tramo recto, hasta `pasos_max`)."""
        from kit_hardsurface.piezas import _perfil_octogonal
        tramo = self._tramo(desde, hasta)
        if len(tramo) < 2:
            raise ValueError("Una forma necesita al menos dos anclajes.")
        qs = _marcos_tramo(tramo)
        anillos = []
        for k in range(len(tramo) - 1):
            a, b = tramo[k], tramo[k + 1]
            qa, qb = qs[k], qs[k + 1]
            if pasos == "auto":
                giro = math.degrees(qa.rotation_difference(qb).angle)
                ra, rb = max(a.radios()), max(b.radios())
                n = max(1, min(pasos_max, 1 + round(giro / 20 + abs(rb - ra) / max(ra, rb, 1e-6) * 3)))
            else:
                n = pasos
            for s in range(n + (1 if k == len(tramo) - 2 else 0)):
                t = s / n
                pos = a.pos.lerp(b.pos, t)
                q = qa.slerp(qb, t)
                (rxa, rya), (rxb, ryb) = a.radios(), b.radios()
                rx, ry = rxa + (rxb - rxa) * t, rya + (ryb - rya) * t
                prof = perfil(rx, ry, (k + t) / (len(tramo) - 1)) if perfil else _perfil_octogonal(rx, ry, chaflan)
                r3 = q.to_matrix()
                anillos.append([pos + r3 @ Vector((px, py, 0)) for px, py in prof])
        bm = ens._construir_loft_bm(anillos, cerrado_tapas=True)
        obj = ens._finalizar_bm(bm, sub, nombre, "carcasa_curva", mat, bevel_r=bevel_r, bevel_segs=2)
        return _etiquetar(obj, _hueso_del_tramo(tramo))

    def piston(self, ens, sub, nombre: str, desde: str, hasta: str, *, desfase=(0.0, 0.0, 0.0), desfase_b=None, **kw):
        """Pistón entre dos anclajes, desplazado en el marco local de cada uno (p. ej. por encima del hueso)."""
        p0 = Cadena.en(desde, *desfase)
        p1 = Cadena.en(hasta, *(desfase_b if desfase_b is not None else desfase))
        objs = ens.agregar_piston(sub, nombre, tuple(p0), tuple(p1), **kw)
        # Al crear el esqueleto, la camisa y su pie siguen al hueso de `desde` y el vástago y su pie al de `hasta`, y cada mitad apunta a
        # la otra: el pistón se estira y se encoge al doblar la articulación que cruza.
        for o in objs:
            o["piston"] = nombre
            o["piston_lado"] = "B" if ("_vastago" in o.name or "_pieB" in o.name) else "A"
        Cadena.pistones[nombre] = {"p0": p0.copy(), "p1": p1.copy(), "desde": desde, "hasta": hasta}
        return _etiquetar(objs, _hueso_del_tramo(self._tramo(desde, hasta)))

    def vestir(self, ens, sub, nombre: str, desde: str, hasta: str, *, placas: int = 3, lados=("arriba",), grosor: float = 0.04,
               pernos: float = 0.5, filas_pernos: int = 1, bridas: bool = True, mat_placa: str = "gris_carcasa_claro", mat_brida: str = "gris_estructura"):
        """Viste la forma de un tramo: placas superpuestas que siguen el hueso en los `lados` pedidos ("arriba", "abajo", "fuera",
        "dentro"), filas de pernos sobre cada placa (`pernos` = separación en metros; 0 = sin pernos) y una brida en cada articulación. Usa los radios de los anclajes, así que las placas
        quedan apoyadas en la carcasa de `forma` (un poco hundidas, para que no floten)."""
        tramo = self._tramo(desde, hasta)
        qs = _marcos_tramo(tramo)
        hueso = _hueso_del_tramo(tramo)
        largos = [0.0]
        for k in range(len(tramo) - 1):
            largos.append(largos[-1] + (tramo[k + 1].pos - tramo[k].pos).length)
        total = largos[-1]

        def muestra(s):
            k = max(i for i in range(len(tramo) - 1) if largos[i] <= s + 1e-9)
            tt = (s - largos[k]) / max(largos[k + 1] - largos[k], 1e-9)
            a, b = tramo[k], tramo[k + 1]
            (rxa, rya), (rxb, ryb) = a.radios(), b.radios()
            return a.pos.lerp(b.pos, tt), qs[k].slerp(qs[k + 1], tt).to_matrix(), rxa + (rxb - rxa) * tt, rya + (ryb - rya) * tt

        piezas = []
        for lado in lados:
            for i in range(placas):
                s0, s1 = total * (i + 0.1) / placas, total * (i + 0.9) / placas
                pos, R, rx, ry = muestra((s0 + s1) / 2)
                X, Y, Z = R.col[0], R.col[1], R.col[2]  # lado, arriba, adelante
                normal, radio_n, ancho = {"arriba": (Y, ry, rx), "abajo": (-Y, ry, rx), "fuera": (X, rx, ry), "dentro": (-X, rx, ry)}[lado]
                centro = pos + normal * (radio_n + grosor * 0.3)
                eje_x = Z.cross(normal).normalized()
                M = Matrix((eje_x, Z, normal)).transposed()
                largo = s1 - s0
                placa = ens.agregar_placa_ochavada(sub, f"{nombre}_placa_{lado}_{i}", tuple(centro), ancho * 1.25, largo, grosor,
                                                   rot=tuple(M.to_euler()), mat=mat_placa)
                piezas.append(placa)
                if pernos:
                    for signo in ((0,) if filas_pernos == 1 else (-1, 1)):
                        base = centro + eje_x * (ancho * 0.45 * signo) + normal * (grosor * 0.5)  # signo 0 = fila central
                        piezas += ens.agregar_pernos_fila(sub, f"{nombre}_pernos_{lado}_{i}_{'abc'[signo + 1]}",
                                                          tuple(base - Z * largo * 0.38), tuple(base + Z * largo * 0.38), tuple(normal),
                                                          cantidad=max(2, int(largo / pernos)), radio=max(0.015, grosor * 0.55),
                                                          altura=max(0.012, grosor * 0.5), anfitrion=placa)
        if bridas:
            for k, a in enumerate(tramo):
                if not a.articula:
                    continue
                R = qs[k].to_matrix()
                w = max(a.radios()) * 0.22
                piezas.append(ens.agregar_brida(sub, f"{nombre}_brida_{a.nombre}", tuple(a.pos - R.col[2] * w), tuple(a.pos + R.col[2] * w),
                                                max(a.radios()) * 1.12, max(a.radios()) * 1.08, octogonal=True, mat=mat_brida))
        return _etiquetar(piezas, hueso)

    def cable(self, ens, sub, nombre: str, desde: str, hasta: str, *, desfase=(0.0, 0.0, 0.0), desfase_b=None, **kw):
        """Cable o manguera que cuelga entre dos anclajes (desplazado en el marco local de cada uno)."""
        p0 = Cadena.en(desde, *desfase)
        p1 = Cadena.en(hasta, *(desfase_b if desfase_b is not None else desfase))
        objs = ens.agregar_cable_caida(sub, nombre, tuple(p0), tuple(p1), **kw)
        for o in objs:
            o["cable"] = nombre
        Cadena.cables[nombre] = {"p0": p0.copy(), "p1": p1.copy(), "desde": desde, "hasta": hasta}
        return _etiquetar(objs, _hueso_del_tramo(self._tramo(desde, hasta)))

    def rotula(self, ens, sub, nombre: str, en: str, radio: float | None = None, **kw):
        a = Cadena.todos[en]
        return _etiquetar(ens.agregar_rotula(sub, nombre, tuple(a.pos), radio or max(a.radios()) * 1.05, axis=tuple(a.lado), **kw), en)

    @staticmethod
    def enganchar(obj, nombre: str, lado: float = 0.0, arriba: float = 0.0, adelante: float = 0.0,
                  cabeceo: float = 0.0, guinada: float = 0.0, alabeo: float = 0.0):
        """Coloca un objeto ya creado (en el origen) en el marco de un anclaje, con desplazamiento y giro locales."""
        r = _giro(cabeceo, guinada, alabeo)
        obj.matrix_world = Cadena.todos[nombre].matriz @ Matrix.Translation((lado, arriba, adelante)) @ r
        return _etiquetar(obj, nombre)

    # ---------- lectura para el agente y para el taller de tacto
    @staticmethod
    def describir() -> str:
        """Texto con cada anclaje: posición, largo desde el anterior y ángulo de la cadena en ese punto."""
        lineas = ["anclaje | cadena | posición (m) | largo desde el anterior (m) | giro respecto al tramo anterior (°) | radio"]
        for a in Cadena.todos.values():
            largo = giro = "-"
            if a.previo:
                p = Cadena.todos[a.previo]
                largo = f"{(a.pos - p.pos).length:.3f}"
                giro = f"{math.degrees(p.adelante.angle(a.adelante, 0.0)):.1f}"
            pos = ", ".join(f"{v:.3f}" for v in a.pos)
            lineas.append(f"{a.nombre} | {a.cadena} | ({pos}) | {largo} | {giro} | {a.radio}")
        return "\n".join(lineas)

    @staticmethod
    def guardar(escena=None) -> dict:
        """Deja los anclajes en una propiedad de la escena (`anclajes`, JSON) para que el taller de tacto los lea."""
        datos = {a.nombre: {"pos": [round(v, 4) for v in a.pos], "adelante": [round(v, 4) for v in a.adelante],
                            "arriba": [round(v, 4) for v in a.arriba], "radio": a.radio, "cadena": a.cadena, "previo": a.previo,
                            "articula": a.articula, "limites": a.extra.get("limites")}
                 for a in Cadena.todos.values()}
        (escena or bpy.context.scene)["anclajes"] = json.dumps(datos, ensure_ascii=False)
        return datos

    @staticmethod
    def esqueleto(nombre: str = "Esqueleto", coleccion=None):
        """Convierte los anclajes en un esqueleto de Blender: un hueso por cada articulación, desde la articulación anterior hasta
        ella, con su jerarquía y con el «arriba» del anclaje como giro del hueso. Cada pieza etiquetada se pesa entera (rígida) a su
        hueso con un modificador Armature, sin tocar la jerarquía Raíz → Módulo → Subconjunto; lo que no tiene etiqueta va a «raiz»."""
        esc = bpy.context.scene
        arm = bpy.data.armatures.new(nombre)
        obj = bpy.data.objects.new(nombre, arm)
        (coleccion or esc.collection).objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        raiz = arm.edit_bones.new("raiz")
        raiz.head, raiz.tail = (0, 0, 0), (0, 0, 0.5)
        huesos = {}
        for a in Cadena.todos.values():  # el registro está en orden de creación: los padres van antes que los hijos
            if not a.articula:
                continue
            padre = _articulacion_previa(a)
            if padre is None:
                continue
            h = arm.edit_bones.new(a.nombre)
            h.head, h.tail = Cadena.todos[padre].pos, a.pos
            h.align_roll(a.arriba)
            h.parent = huesos.get(padre, raiz)
            h.use_connect = False
            huesos[a.nombre] = h
        nombres = set(huesos)
        gira_en = {n: _articulacion_previa(Cadena.todos[n]) for n in nombres}

        def portador(x):  # hueso que lleva el anclaje x como un punto fijo
            if x in huesos:  # articulación con hueso: es la punta de ese hueso
                return huesos[x]
            return huesos.get(_hueso_de(x, set(huesos)), raiz)  # punto intermedio: el hueso del tramo en el que está

        for n, pz in Cadena.pistones.items():
            ha = arm.edit_bones.new(f"pist_{n}_A")
            ha.head, ha.tail, ha.parent = pz["p0"], pz["p0"].lerp(pz["p1"], 0.5), portador(pz["desde"])
            hb = arm.edit_bones.new(f"pist_{n}_B")
            hb.head, hb.tail, hb.parent = pz["p1"], pz["p1"].lerp(pz["p0"], 0.5), portador(pz["hasta"])
        cable_huesos = {n: (portador(cb["desde"]).name, portador(cb["hasta"]).name) for n, cb in Cadena.cables.items()}
        bpy.ops.object.mode_set(mode="OBJECT")
        for n, p in gira_en.items():
            pb = obj.pose.bones[n]
            pb["gira_en"] = p  # el hueso «rodilla» va de la cadera a la rodilla: gira en la cadera
            pb.rotation_mode = "XYZ"
            lim = Cadena.todos[p].extra.get("limites") if p else None
            if lim:
                c = pb.constraints.new("LIMIT_ROTATION")
                c.owner_space = "LOCAL"
                for eje, clave in (("x", "cabeceo"), ("y", "alabeo"), ("z", "guinada")):
                    lo_, hi_ = lim.get(clave, (0, 0))
                    setattr(c, f"use_limit_{eje}", True)
                    setattr(c, f"min_{eje}", math.radians(lo_))
                    setattr(c, f"max_{eje}", math.radians(hi_))
        for n in Cadena.pistones:  # cada mitad del pistón mira a la otra
            for yo, otro in (("A", "B"), ("B", "A")):
                c = obj.pose.bones[f"pist_{n}_{yo}"].constraints.new("DAMPED_TRACK")
                c.target, c.subtarget = obj, f"pist_{n}_{otro}"
        nombres |= {f"pist_{n}_{s}" for n in Cadena.pistones for s in "AB"}
        for o in esc.objects:
            if o.type != "MESH" or o is obj:
                continue
            if o.get("cable") in Cadena.cables:
                cb = Cadena.cables[o["cable"]]
                ha, hb = cable_huesos[o["cable"]]
                eje = cb["p1"] - cb["p0"]
                ga, gb = o.vertex_groups.new(name=ha), o.vertex_groups.new(name=hb)
                for v in o.data.vertices:
                    tt = min(1.0, max(0.0, (o.matrix_world @ v.co - cb["p0"]).dot(eje) / max(eje.length_squared, 1e-9)))
                    ga.add([v.index], 1.0 - tt, "REPLACE")
                    gb.add([v.index], tt, "REPLACE")
                o.modifiers.new("esqueleto", "ARMATURE").object = obj
                o["hueso"] = f"{ha}+{hb}"
                continue
            hueso = f"pist_{o['piston']}_{o['piston_lado']}" if o.get("piston") in Cadena.pistones else _hueso_de(o.get("anclaje_hueso"), nombres)
            vg = o.vertex_groups.new(name=hueso)
            vg.add(range(len(o.data.vertices)), 1.0, "REPLACE")
            o.modifiers.new("esqueleto", "ARMATURE").object = obj
            o["hueso"] = hueso
        return obj

    # ---------- uniones con tipo entre anclajes (idea de los «mates» de Procedura: se declaran y se comprueban solas)
    TIPOS_UNION = ("fija", "bisagra", "rotula", "clavija", "deslizante")

    @staticmethod
    def unir(tipo: str, a: str, b: str, *, tol: float = 0.02, angulo: float = 3.0, profundidad=(0.0, 0.3)):
        """Declara cómo encajan dos anclajes (normalmente de cadenas distintas, p. ej. la coxa de una pata y su montura en el chasis):
        - "fija": misma posición y misma orientación.
        - "bisagra": misma posición y mismo eje de giro (el «lado» de los dos anclajes paralelo).
        - "rotula": misma posición; la orientación da igual.
        - "clavija": `a` entra por el eje de avance de `b`: ejes paralelos, `a` sobre esa línea y metido entre `profundidad` m.
        - "deslizante": como la clavija pero a cualquier profundidad (un raíl).
        `tol` en metros y `angulo` en grados. Se comprueban con `comprobar_uniones()` y salen en `informe()`."""
        if tipo not in Cadena.TIPOS_UNION:
            raise ValueError(f"Tipo de unión desconocido: {tipo}. Usa uno de {Cadena.TIPOS_UNION}.")
        Cadena.uniones.append({"tipo": tipo, "a": a, "b": b, "tol": tol, "angulo": angulo, "profundidad": tuple(profundidad)})

    @staticmethod
    def comprobar_uniones() -> list[str]:
        """Una línea por unión que no se cumple (vacía = todas encajan), y por articulación con un tipo incoherente con sus límites."""
        fallos = []
        for u in Cadena.uniones:
            A, B = Cadena.todos[u["a"]], Cadena.todos[u["b"]]
            d = (A.pos - B.pos).length
            par = lambda v, w: math.degrees(math.acos(min(1.0, abs(v.dot(w)))))  # ángulo entre ejes, sin sentido
            nombre = f"{u['tipo']} {u['a']}–{u['b']}"
            if u["tipo"] in ("fija", "bisagra", "rotula") and d > u["tol"]:
                fallos.append(f"{nombre}: los anclajes están a {d:.3f} m (máx. {u['tol']})")
            if u["tipo"] == "fija":
                giro = math.degrees(A.matriz.to_quaternion().rotation_difference(B.matriz.to_quaternion()).angle)
                if giro > u["angulo"]:
                    fallos.append(f"{nombre}: orientaciones distintas en {giro:.1f}° (máx. {u['angulo']}°)")
            if u["tipo"] == "bisagra" and par(A.lado, B.lado) > u["angulo"]:
                fallos.append(f"{nombre}: ejes de giro desviados {par(A.lado, B.lado):.1f}°")
            if u["tipo"] in ("clavija", "deslizante"):
                if par(A.adelante, B.adelante) > u["angulo"]:
                    fallos.append(f"{nombre}: ejes no paralelos ({par(A.adelante, B.adelante):.1f}°)")
                rel = A.pos - B.pos
                fondo = rel.dot(B.adelante)
                fuera = (rel - B.adelante * fondo).length
                if fuera > u["tol"]:
                    fallos.append(f"{nombre}: {u['a']} queda a {fuera:.3f} m del eje de {u['b']}")
                lo_, hi_ = u["profundidad"]
                if u["tipo"] == "clavija" and not lo_ - 1e-6 <= fondo <= hi_ + 1e-6:
                    fallos.append(f"{nombre}: metida {fondo:.3f} m, se pide entre {lo_} y {hi_}")
        for a in Cadena.todos.values():
            if a.extra.get("union") == "bisagra" and set(a.extra.get("limites", {})) - {"cabeceo"}:
                fallos.append(f"{a.nombre} es una bisagra pero tiene límites en {sorted(set(a.extra['limites']) - {'cabeceo'})}")
        return fallos

    # ---------- lámina estándar para revisar a ojo (o con un revisor de imágenes) siempre con las mismas cámaras
    @staticmethod
    def lamina(ruta, vistas=("frente", "lado", "arriba", "tres_cuartos"), res: int = 420, ocultar=()):
        """Renderiza en Workbench (sin ventana) las vistas pedidas del conjunto visible, encuadradas solas, y las pega en una fila.
        Vistas: frente (−Y), detras, lado (+X), otro_lado, arriba, tres_cuartos. Devuelve la ruta del PNG."""
        import numpy as np  # Blender trae numpy
        esc = bpy.context.scene
        objs = [o for o in esc.objects if o.type == "MESH" and o.visible_get() and o.name not in ocultar]
        esq = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
        lo_ = Vector(tuple(min(c[i] for c in esq) for i in range(3)))
        hi_ = Vector(tuple(max(c[i] for c in esq) for i in range(3)))
        centro, tam = (lo_ + hi_) / 2, (hi_ - lo_).length
        dirs = {"frente": (0, -1, 0), "detras": (0, 1, 0), "lado": (1, 0, 0), "otro_lado": (-1, 0, 0), "arriba": (0, 0, 1),
                "tres_cuartos": (0.8, -0.9, 0.6)}
        motor, cam_previa = esc.render.engine, esc.camera
        esc.render.engine = "BLENDER_WORKBENCH"
        sh = esc.display.shading
        sh.light, sh.color_type, sh.show_cavity = "STUDIO", "MATERIAL", True
        esc.render.resolution_x = esc.render.resolution_y = res
        if esc.world is None:
            esc.world = bpy.data.worlds.new("lamina")
        esc.world.color = (0.12, 0.12, 0.13)
        cam = bpy.data.objects.new("_cam_lamina", bpy.data.cameras.new("_cam_lamina"))
        esc.collection.objects.link(cam)
        esc.camera = cam
        cam.data.type, cam.data.ortho_scale = "ORTHO", tam * 1.05
        tiras = []
        tmp = str(ruta) + "._v.png"
        for v in vistas:
            d = Vector(dirs[v]).normalized()
            cam.location = centro + d * tam * 3
            cam.data.clip_end = tam * 10
            # La cámara mira hacia −d con la parte de arriba de la imagen hacia +Z (o hacia +Y en la vista cenital). Construido a mano: antes se
            # pasaba «Z» como eje de arriba de la cámara, que es su eje de mirada, y las vistas laterales salían giradas 90°.
            ref = Vector((0, 1, 0)) if abs(d.z) > 0.9 else Vector((0, 0, 1))
            xc = ref.cross(d).normalized()
            yc = d.cross(xc).normalized()
            cam.rotation_euler = Matrix((xc, yc, d)).transposed().to_euler()
            esc.render.filepath = tmp
            bpy.ops.render.render(write_still=True)
            im = bpy.data.images.load(tmp, check_existing=False)
            tiras.append(np.array(im.pixels[:]).reshape(res, res, 4))
            bpy.data.images.remove(im)
        fila = np.hstack(tiras)
        out = bpy.data.images.new("_lamina", fila.shape[1], fila.shape[0])
        out.pixels = fila.ravel()
        out.filepath_raw, out.file_format = str(ruta), "PNG"
        out.save()
        bpy.data.images.remove(out)
        bpy.data.objects.remove(cam)
        esc.render.engine, esc.camera = motor, cam_previa
        import os
        os.remove(tmp)
        return str(ruta)

    # ---------- comprobaciones (inspiradas en las «puertas de conectividad» de Procedura, 3DCodeVerse y L3GO, y en el chequeo
    # de articulación sin colisiones de LAM: en código 3D hecho por IA, el fallo más común son las uniones)
    @staticmethod
    def _malla_mundo(o):
        dg = bpy.context.evaluated_depsgraph_get()
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        vs = [o.matrix_world @ v.co for v in me.vertices]
        ps = [tuple(p.vertices) for p in me.polygons]
        ev.to_mesh_clear()
        return vs, ps

    @staticmethod
    def comprobar(tol: float = 0.03, objetos=None) -> list[str]:
        """Uniones: cada pieza debe tocar (a menos de `tol` m, medido sobre la malla real) alguna otra pieza. Devuelve una línea por
        pieza suelta, con su anclaje y la distancia a lo más cercano. Lista vacía = todo unido."""
        objs = [o for o in (objetos or bpy.context.scene.objects) if o.type == "MESH" and o.visible_get()]
        mallas = {o.name: Cadena._malla_mundo(o) for o in objs}
        sueltas = []
        for o in objs:
            vs_o, _ = mallas[o.name]
            otros_v, otros_p = [], []
            for n, (vs, ps) in mallas.items():
                if n == o.name:
                    continue
                base = len(otros_v)
                otros_v += vs
                otros_p += [tuple(i + base for i in pol) for pol in ps]
            if not otros_p:
                continue
            arbol = BVHTree.FromPolygons(otros_v, otros_p)
            paso = max(1, len(vs_o) // 300)  # shortcut: se muestrean ~300 vértices por pieza; una unión de un solo vértice podría escaparse
            dist = min((arbol.find_nearest(v)[3] for v in vs_o[::paso] if arbol.find_nearest(v)[0] is not None), default=1e9)
            if dist > tol:
                sueltas.append(f"{o.name} (anclaje {o.get('anclaje_hueso', '-')}) suelta: {dist:.3f} m de la pieza más cercana")
        return sueltas

    @staticmethod
    def colisiones(minimo: int = 25) -> dict:
        """Cruces entre piezas de huesos distintos en la pose actual: {(hueso_a, hueso_b): caras que se cruzan}. Se ignoran pistones y
        cables (se estiran y se curvan a propósito) y los cruces de menos de `minimo` pares de caras (roces en las rótulas)."""
        grupos: dict = {}
        for o in bpy.context.scene.objects:
            if o.type != "MESH" or not o.get("hueso") or o.get("piston") or o.get("cable"):
                continue
            vs, ps = Cadena._malla_mundo(o)
            g = grupos.setdefault(o["hueso"], ([], []))
            base = len(g[0])
            g[0].extend(vs)
            g[1].extend(tuple(i + base for i in pol) for pol in ps)
        arboles = {h: BVHTree.FromPolygons(v, p) for h, (v, p) in grupos.items() if p}
        nombres = sorted(arboles)
        out = {}
        for i, a in enumerate(nombres):
            for b in nombres[i + 1:]:
                n = len(arboles[a].overlap(arboles[b]))
                if n >= minimo:
                    out[(a, b)] = n
        return out

    @staticmethod
    def barrer(esqueleto, margen: int = 20) -> list[str]:
        """Mueve cada articulación con límites a sus extremos y avisa si aparecen cruces nuevos respecto a la pose de reposo
        (p. ej. «rodilla con cabeceo -20°: tramo cadera→rodilla atraviesa tramo rodilla→tobillo»). Deja el esqueleto en reposo al terminar."""
        base = Cadena.colisiones()
        avisos = []

        def tramo(hueso):  # el hueso «rodilla» es el tramo cadera→rodilla: se nombra por sus dos extremos para no confundir
            pb = esqueleto.pose.bones.get(hueso)
            return f"tramo {pb['gira_en']}→{hueso}" if pb is not None and pb.get("gira_en") else hueso
        for nombre, a in Cadena.todos.items():
            lim = a.extra.get("limites")
            if not lim or not any(pb.get("gira_en") == nombre for pb in esqueleto.pose.bones):
                continue
            for clave, (lo_, hi_) in lim.items():
                for ang in (lo_, hi_):
                    if ang == 0:
                        continue
                    Cadena.doblar(esqueleto, nombre, **{clave: ang})
                    for par, n in Cadena.colisiones().items():
                        if n > base.get(par, 0) + margen:
                            avisos.append(f"{nombre} con {clave} {ang}°: {tramo(par[0])} atraviesa {tramo(par[1])} "
                                          f"({n} caras, en reposo {base.get(par, 0)})")
                    Cadena.doblar(esqueleto, nombre)
        return avisos

    @staticmethod
    def contrasonda(desde: str, hasta: str, anillos: int = 12, rayos: int = 16, alcance: float = 0.5, umbral: float = 0.2,
                    objetos=None) -> dict:
        """Sondeo del hueso hacia fuera (la idea de la persona, «contrasondeo»): en `anillos` cortes a lo largo del tramo, lanza `rayos`
        desde el eje hacia la piel y mide la distancia a la capa más externa (y cuántas capas cruza). Un bulto sale como un salto
        respecto al mismo rayo en los anillos vecinos. Direcciones: lado = X local del anclaje, delante = su «arriba».
        Con `objetos` (p. ej. la piel del brazo) solo palpa esas mallas y la piel es la primera salida: es lo fiable cuando el eje
        arranca dentro de otra pieza (el brazo nace dentro del hombro del tronco). Sin `objetos` palpa toda la escena.
        Devuelve {"radios_mm": filas × rayos, "capas": ..., "bultos": [texto], "texto": tabla legible}."""
        esc = bpy.context.scene
        dg = bpy.context.evaluated_depsgraph_get()
        arbol = None
        if objetos:
            vs, ps = [], []
            for ob in objetos:
                v_o, p_o = Cadena._malla_mundo(ob)
                ps += [tuple(i + len(vs) for i in pol) for pol in p_o]
                vs += v_o
            arbol = BVHTree.FromPolygons(vs, ps)
        A, B = Cadena.todos[desde], Cadena.todos[hasta]
        eje = B.pos - A.pos
        z = eje.normalized()
        u = (A.lado - z * A.lado.dot(z)).normalized()   # fuera
        v = z.cross(u).normalized()                     # delante (o detrás si el marco va al revés)
        if v.dot(A.arriba) < 0:
            v = -v
        # «lado» es el X local del anclaje: en una cadena reflejada apunta al revés que en la original (el marco sigue siendo
        # de mano derecha), así que en un brazo izquierdo reflejado «lado» mira al cuerpo.
        nombres_dir = {0: "lado", rayos // 4: "delante", rayos // 2: "-lado", 3 * rayos // 4: "detrás"}
        radios, capas = [], []
        for i in range(anillos):
            c = A.pos + eje * ((i + 0.5) / anillos)
            fila_r, fila_c = [], []
            for j in range(rayos):
                ang = j / rayos * math.tau
                d = u * math.cos(ang) + v * math.sin(ang)
                # La piel es la capa más externa de las que van pegadas (cada una a menos de 1,5 veces la anterior + 2 cm): así cuenta
                # un solapamiento hecho a propósito (deltoides sobre el hombro del tronco) y no se va al torso que está más lejos.
                o, ultimo, n = c.copy(), None, 0
                while n < 8:
                    if arbol is not None:
                        loc = arbol.ray_cast(o, d, alcance - (o - c).length)[0]
                        ok = loc is not None
                        if ok and n == 0:  # una sola piel: la primera salida es la piel
                            ultimo, n = loc, 1
                            break
                    else:
                        ok, loc, *_ = esc.ray_cast(dg, o, d, distance=alcance - (o - c).length)
                    if not ok or (ultimo is not None and (loc - c).length > 1.5 * (ultimo - c).length + 0.02):
                        break
                    ultimo = loc
                    n += 1
                    o = loc + d * 0.0005
                fila_r.append(round((ultimo - c).length * 1000) if ultimo is not None else None)
                fila_c.append(n)
            radios.append(fila_r)
            capas.append(fila_c)
        bultos = []
        for i in range(anillos):
            for j in range(rayos):
                r = radios[i][j]
                vec = [radios[k][j] for k in (i - 1, i + 1) if 0 <= k < anillos and radios[k][j]]
                if r and vec and r > (1 + umbral) * (sum(vec) / len(vec)):
                    dirn = nombres_dir.get(j, f"{round(j / rayos * 360)}°")
                    bultos.append(f"al {round((i + 0.5) / anillos * 100)} % de {desde}→{hasta}, hacia {dirn}: {r} mm "
                                  f"(vecinos {round(sum(vec) / len(vec))} mm, +{round((r / (sum(vec) / len(vec)) - 1) * 100)} %)")
        cab = "  % | " + " ".join(f"{nombres_dir.get(j, ''):>7}" for j in range(rayos))
        filas = [f"{round((i + 0.5) / anillos * 100):3d} | " + " ".join(f"{(r if r is not None else '-'):>7}" for r in radios[i])
                 for i in range(anillos)]
        texto = f"Contrasonda {desde}→{hasta} (mm del eje a la piel)\n{cab}\n" + "\n".join(filas)
        return {"radios_mm": radios, "capas": capas, "bultos": bultos, "texto": texto}

    @staticmethod
    def informe(esqueleto=None) -> str:
        """Todo lo que el agente necesita leer tras cada cambio, en un texto: anclajes, uniones y (con esqueleto) el barrido."""
        sueltas = Cadena.comprobar()
        tipadas = Cadena.comprobar_uniones()
        partes = ["## Anclajes", Cadena.describir(), "", "## Uniones",
                  "\n".join(f"- {s}" for s in sueltas) if sueltas else "Todas las piezas tocan alguna otra.", "",
                  f"## Uniones con tipo ({len(Cadena.uniones)} declaradas)",
                  "\n".join(f"- {s}" for s in tipadas) if tipadas else "Todas encajan como se declararon."]
        if esqueleto is not None:
            barrido = Cadena.barrer(esqueleto)
            partes += ["", "## Barrido de articulaciones (extremos de cada rango)",
                       "\n".join(f"- {b}" for b in barrido) if barrido else "Ninguna articulación mete una pieza dentro de otra en sus extremos."]
        return "\n".join(partes) + "\n"

    @staticmethod
    def exportar(esqueleto, ruta) -> dict:
        """Escribe un JSON con las articulaciones para el motor del juego: pivote, hueso padre, ejes (cabeceo = X local del hueso,
        alabeo = Y, guiñada = Z), límites en grados, piezas que mueve cada hueso, pistones y anclajes."""
        piezas: dict = {}
        for o in bpy.context.scene.objects:
            if o.type == "MESH" and o.get("hueso"):
                piezas.setdefault(o["hueso"], []).append(o.name)
        arts = []
        for pb in esqueleto.pose.bones:
            b = pb.bone
            arts.append({"hueso": b.name, "padre": b.parent.name if b.parent else None, "gira_en": pb.get("gira_en"),
                         "pivote": [round(v, 4) for v in esqueleto.matrix_world @ b.head_local],
                         "limites": Cadena.todos[pb["gira_en"]].extra.get("limites") if pb.get("gira_en") else None,
                         "union": Cadena.todos[pb["gira_en"]].extra.get("union") if pb.get("gira_en") else None,
                         "piezas": sorted(piezas.get(b.name, []))})
        datos = {"ejes": {"cabeceo": "X local del hueso", "alabeo": "Y local (a lo largo del hueso)", "guinada": "Z local"},
                 "articulaciones": arts,
                 "pistones": {n: {"desde": pz["desde"], "hasta": pz["hasta"]} for n, pz in Cadena.pistones.items()},
                 "uniones": Cadena.uniones,
                 "anclajes": Cadena.guardar()}
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=1)
        return datos

    @staticmethod
    def doblar(esqueleto, anclaje: str, cabeceo: float = 0.0, guinada: float = 0.0, alabeo: float = 0.0):
        """Dobla la articulación de un anclaje: gira todo lo que sale de él (p. ej. «rodilla» mueve la tibia y lo que cuelga).
        Mismos signos que `girar`: cabeceo + sube la punta, guiñada + hacia el lado, alabeo sobre el avance."""
        # Ejes del hueso con el giro alineado a «arriba»: X = −lado, Y = adelante, Z = arriba. Por eso los tres signos salen positivos.
        hijos = [pb for pb in esqueleto.pose.bones if pb.get("gira_en") == anclaje]
        if not hijos:
            raise ValueError(f"Ningún hueso gira en «{anclaje}».")
        if Cadena.todos[anclaje].extra.get("union") == "bisagra" and (guinada or alabeo):
            raise ValueError(f"«{anclaje}» es una bisagra: solo dobla en cabeceo.")
        lim = Cadena.todos[anclaje].extra.get("limites")
        if lim:
            for clave, valor in (("cabeceo", cabeceo), ("guinada", guinada), ("alabeo", alabeo)):
                lo_, hi_ = lim.get(clave, (0, 0))
                if not lo_ - 1e-6 <= valor <= hi_ + 1e-6:
                    raise ValueError(f"«{anclaje}»: {clave} {valor}° fuera de su rango {lo_}°..{hi_}°.")
        for pb in hijos:
            pb.rotation_euler = (math.radians(cabeceo), math.radians(alabeo), math.radians(guinada))
        bpy.context.view_layer.update()
        return [pb.name for pb in hijos]

    @staticmethod
    def reiniciar():
        Cadena.todos = {}
        Cadena.pistones = {}
        Cadena.cables = {}
        Cadena.uniones = []
