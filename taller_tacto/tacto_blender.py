"""Tacto para agentes (se ejecuta dentro de Blender -b; lo lanza tacto.py).
Palpa un modelo 3D y lo cuenta en texto: ecolocalización (rayos desde 5 lados → silueta en braille y relieve),
cortes horizontales (¿la sección es una caja o tiene chaflanes y curvas?), superficie (cuánta área es plana y alineada
con los ejes, lo que delata las cajas), estructura (piezas, triángulos, flotantes, apoyos) y reglas de estilo.
  blender -b --factory-startup --python tacto_blender.py -- MODELO.blend|.glb SALIDA.json [--tris 8000]"""
import json, math, sys
from pathlib import Path
import bpy
from mathutils import Vector

arg = sys.argv[sys.argv.index("--") + 1:]
MODELO, SALIDA = Path(arg[0]), Path(arg[1])
TRIS_REF = int(arg[arg.index("--tris") + 1]) if "--tris" in arg else None   # referencia del juego: avisa, NO hace fallar
TRIS_MAX = int(arg[arg.index("--tris-max") + 1]) if "--tris-max" in arg else None  # único límite duro, solo si se pide
NIVEL = arg[arg.index("--nivel") + 1] if "--nivel" in arg else "estandar"
EJE_LARGO = arg[arg.index("--eje-largo") + 1] if "--eje-largo" in arg else None

if MODELO.suffix.lower() == ".blend":
    bpy.ops.wm.open_mainfile(filepath=str(MODELO), load_ui=False)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext, ruta = MODELO.suffix.lower(), str(MODELO)
    importadores = {".glb": lambda: bpy.ops.import_scene.gltf(filepath=ruta), ".gltf": lambda: bpy.ops.import_scene.gltf(filepath=ruta),
                    ".fbx": lambda: bpy.ops.import_scene.fbx(filepath=ruta), ".obj": lambda: bpy.ops.wm.obj_import(filepath=ruta),
                    ".stl": lambda: bpy.ops.wm.stl_import(filepath=ruta), ".ply": lambda: bpy.ops.wm.ply_import(filepath=ruta)}
    if ext not in importadores:
        raise SystemExit("formato no admitido: " + ext)
    importadores[ext]()
esc = bpy.context.scene
dg = bpy.context.evaluated_depsgraph_get()
NO = ("suelo", "floor", "ground", "plano", "plane", "estudio", "tarmac", "hormig", "marcaci", "asfalto", "pista")  # escenografía de las fichas, no es el modelo
objs = [o for o in esc.objects if o.type == "MESH" and o.visible_get() and not any(n in o.name.lower() for n in NO)]
# Un suelo con otro nombre («Hormigón», de 350 m) falseaba todas las medidas: se detecta por forma. Plana (grosor < 1 % de su lado) y
# más ancha que 3 veces todo lo demás junto = escenografía.
planas = [o for o in objs if min(o.dimensions) < 0.01 * max(o.dimensions)]
resto = [o for o in objs if o not in planas]
if resto:
    esq = [o.matrix_world @ Vector(c) for o in resto for c in o.bound_box]
    ext = max(max(c[i] for c in esq) - min(c[i] for c in esq) for i in range(3))
    # Láminas sin grosor (< 2 mm, p. ej. marcas pintadas en el suelo) tampoco son parte de un modelo sólido.
    planas = [o for o in planas if max(o.dimensions) > 3 * ext or min(o.dimensions) < 0.002]
    objs = [o for o in objs if o not in planas]
IGNORADOS = [o.name for o in esc.objects if o.type == "MESH" and o not in objs]
for o in esc.objects:  # se ocultan del eco los objetos de escenografía
    if o.type == "MESH" and o not in objs:
        o.hide_set(True)
dg.update()

# ---------- superficie y estructura (malla evaluada en coordenadas del mundo)
tris, area_total, area_eje, centro, bbs = 0, 0.0, 0.0, Vector(), {}
dirs = {}
lo, hi = Vector((1e9,) * 3), Vector((-1e9,) * 3)
pts_bajos = []
for o in objs:
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    me.transform(o.matrix_world)
    me.update()
    olo, ohi = Vector((1e9,) * 3), Vector((-1e9,) * 3)
    for v in me.vertices:
        for i in range(3):
            olo[i], ohi[i] = min(olo[i], v.co[i]), max(ohi[i], v.co[i])
    bbs[o.name] = (olo.copy(), ohi.copy())
    for i in range(3):
        lo[i], hi[i] = min(lo[i], olo[i]), max(hi[i], ohi[i])
    for p in me.polygons:
        tris += len(p.vertices) - 2
        a = p.area
        if a <= 0:
            continue
        n = p.normal
        area_total += a
        centro += p.center * a
        if max(abs(n.x), abs(n.y), abs(n.z)) > math.cos(math.radians(8)):  # cara alineada con un eje: típica de caja
            area_eje += a
        clave = tuple(round(c * 2) for c in n)  # 26 direcciones gruesas
        dirs[clave] = dirs.get(clave, 0) + a
    pts_bajos += [v.co.copy() for v in me.vertices]
    ev.to_mesh_clear()
centro = centro / area_total if area_total else Vector()
dim = hi - lo

# ---------- malla sana: aristas de más de dos caras, normales hacia dentro, caras que se cruzan dentro de una pieza
import bmesh
from mathutils.bvhtree import BVHTree
no_manifold = bordes = cruces = 0
invertidas = []
for o in objs:
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    me.transform(o.matrix_world)
    bm = bmesh.new()
    bm.from_mesh(me)
    caras_por_arista = [len(e.link_faces) for e in bm.edges]
    no_manifold += sum(1 for n in caras_por_arista if n > 2)
    abiertos = sum(1 for n in caras_por_arista if n == 1)
    bordes += abiertos
    tri = bm.calc_loop_triangles()
    if not abiertos and tri:  # pieza cerrada: su volumen con signo debe salir positivo
        vol = sum(t[0].vert.co.dot(t[1].vert.co.cross(t[2].vert.co)) for t in tri) / 6
        if vol < 0:
            invertidas.append(o.name)
    if len(bm.faces) <= 20000:  # shortcut: piezas enormes se saltan (coste O(n log n) del árbol), poco probable en LOD0
        arbol = BVHTree.FromBMesh(bm)
        bm.faces.ensure_lookup_table()
        for i, j in arbol.overlap(arbol):
            if i < j and not set(bm.faces[i].verts) & set(bm.faces[j].verts):  # vecinas que comparten vértice no cuentan
                cruces += 1
    bm.free()
    ev.to_mesh_clear()

# ---------- sonda envolvente (sonar): una esfera de emisores rodea el modelo y cada uno mide la distancia al casco
N_SONDA, LAT, LON = 642, 12, 24
cen = (lo + hi) / 2
R = dim.length
oro = math.pi * (3 - math.sqrt(5))
radios = []
for k in range(N_SONDA):  # direcciones repartidas por igual sobre la esfera (espiral de Fibonacci)
    z = 1 - 2 * (k + .5) / N_SONDA
    rr = math.sqrt(1 - z * z)
    d = Vector((math.cos(oro * k) * rr, math.sin(oro * k) * rr, z))
    ok, loc, *_ = esc.ray_cast(dg, cen + d * R, -d, distance=R * 2)
    radios.append((d, (loc - cen).length if ok else None))
eco_r = [r for _, r in radios if r is not None]
rmed = sum(eco_r) / len(eco_r) if eco_r else 0
mapa = [[None] * LON for _ in range(LAT)]
for d, r in radios:  # proyección como un mapamundi: filas = de arriba (norte) a abajo, columnas = alrededor
    la = min(LAT - 1, int((math.acos(max(-1, min(1, d.z))) / math.pi) * LAT))
    lo_ = min(LON - 1, int(((math.atan2(d.y, d.x) + math.pi) / math.tau) * LON))
    if r is not None and (mapa[la][lo_] is None or r > mapa[la][lo_]):
        mapa[la][lo_] = r
rmax = max(eco_r) if eco_r else 1
sonar_txt = ["".join("·" if v is None else str(min(9, int(v / rmax * 10))) for v in fila) for fila in mapa]
espejo = []
for d, r in radios:  # simetría izquierda-derecha (eje X de Blender): compara cada rayo con su reflejo
    if r is None:
        continue
    dm = Vector((-d.x, d.y, d.z))
    otro = min(radios, key=lambda t: (t[0] - dm).length)
    if otro[1] is not None:
        espejo.append(abs(r - otro[1]) / max(rmed, 1e-6))
sonda = {"rayos": N_SONDA, "eco": round(len(eco_r) / N_SONDA, 3),
         "redondez": round(1 - (sum((r - rmed) ** 2 for r in eco_r) / len(eco_r)) ** .5 / max(rmed, 1e-6), 3) if eco_r else None,
         "asimetria_izq_der": round(sum(espejo) / len(espejo), 3) if espejo else None, "mapa": sonar_txt}
apoyos = sum(1 for p in pts_bajos if p.z - lo.z < 0.02)

TOL = 0.025
def toca(a, b):
    (alo, ahi), (blo, bhi) = a, b
    return all(alo[i] - TOL <= bhi[i] and blo[i] - TOL <= ahi[i] for i in range(3))
nombres = list(bbs)
flotantes = [n for n in nombres if not any(m != n and toca(bbs[n], bbs[m]) for m in nombres)] if len(nombres) > 1 else []

# ---------- ecolocalización: rayos desde 5 lados
def eco(desde, ancho_eje, alto_eje, prof_eje, signo, W, H):
    """Devuelve (rejilla de profundidades 0..1 o None, aciertos)."""
    rej, aciertos = [], 0
    a0, a1 = lo[ancho_eje], hi[ancho_eje]
    b0, b1 = lo[alto_eje], hi[alto_eje]
    largo = dim[prof_eje] + 2.0
    for j in range(H):
        fila = []
        for i in range(W):
            o = Vector()
            o[ancho_eje] = a0 + (i + .5) / W * (a1 - a0)
            o[alto_eje] = b1 - (j + .5) / H * (b1 - b0)
            o[prof_eje] = (lo[prof_eje] - 1.0) if signo > 0 else (hi[prof_eje] + 1.0)
            d = Vector()
            d[prof_eje] = signo
            ok, loc, *_ = esc.ray_cast(dg, o, d, distance=largo)
            if ok:
                aciertos += 1
                fila.append(((loc[prof_eje] - lo[prof_eje]) if signo > 0 else (hi[prof_eje] - loc[prof_eje])) / max(dim[prof_eje], 1e-6))
            else:
                fila.append(None)
        rej.append(fila)
    return rej, aciertos

def braille(rej):
    """2 columnas × 4 filas de puntos por carácter Unicode (U+2800): la silueta se lee como texto."""
    bits = ((0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08), (1, 1, 0x10), (1, 2, 0x20), (0, 3, 0x40), (1, 3, 0x80))
    H, W = len(rej), len(rej[0])
    lineas = []
    for y in range(0, H, 4):
        s = ""
        for x in range(0, W, 2):
            c = 0
            for dx, dy, b in bits:
                if y + dy < H and x + dx < W and rej[y + dy][x + dx] is not None:
                    c |= b
            s += chr(0x2800 + c)
        lineas.append(s.rstrip("⠀") or "⠀")
    return lineas

def relieve(rej):
    """Profundidad en 10 niveles: «9» = lo más cercano al que mira, «0» = lo más lejano, espacio = aire."""
    return ["".join(" " if v is None else str(9 - min(9, int(v * 10))) for v in fila).rstrip() for fila in rej]

def detalle(rej):
    """Saltos de profundidad entre celdas vecinas: más saltos = más piezas, salientes y relieve."""
    saltos = vals = 0
    for j, fila in enumerate(rej):
        for i, v in enumerate(fila):
            if v is None:
                continue
            for a, b in ((j, i + 1), (j + 1, i)):
                if a < len(rej) and b < len(fila) and rej[a][b] is not None:
                    vals += 1
                    saltos += abs(rej[a][b] - v) > 0.03
    return saltos / vals if vals else 0.0

def relieve_local(rej, radio=3, paso=0.004):
    """Relieve respecto a su entorno: quita la pendiente general y deja ver curvas suaves y bultos.
    1-9 = sobresale del entorno (9 = mucho), a-i = hundido, «.» = liso, «#» = borde de la silueta."""
    H, W = len(rej), len(rej[0])
    out = []
    for j in range(H):
        s = ""
        for i in range(W):
            v = rej[j][i]
            if v is None:
                s += " "
                continue
            vec = [rej[b][a] for b in range(max(0, j - 1), min(H, j + 2)) for a in range(max(0, i - 1), min(W, i + 2))]
            if any(x is None for x in vec) or j in (0, H - 1) or i in (0, W - 1):
                s += "#"
                continue
            ent = [rej[b][a] for b in range(max(0, j - radio), min(H, j + radio + 1)) for a in range(max(0, i - radio), min(W, i + radio + 1))
                   if rej[b][a] is not None]
            d = v - sum(ent) / len(ent)
            n = min(9, int(abs(d) / paso))
            s += "." if n == 0 else (str(n) if d < 0 else "abcdefghi"[n - 1])
        out.append(s.rstrip())
    return out

VISTAS = {"frente": (0, 2, 1, 1), "trasera": (0, 2, 1, -1), "lado_derecho": (1, 2, 0, -1), "lado_izquierdo": (1, 2, 0, 1), "arriba": (0, 1, 2, -1)}
ecos = {}
for nombre, (ax, al, pr, sg) in VISTAS.items():
    W = 64
    H = max(8, min(40, int(round(W * dim[al] / max(dim[ax], 1e-6) / 2)) * 2))
    rej, aciertos = eco(None, ax, al, pr, sg, W, H)
    ecos[nombre] = {"braille": braille(rej), "relieve": relieve([fila[::2] for fila in rej[::2]]),
                    "relieve_local": relieve_local(rej), "lleno": round(aciertos / (W * H), 3), "detalle": round(detalle(rej), 3)}

# ---------- cortes horizontales: rayos hacia dentro desde 72 direcciones en 8 alturas
cortes = []
for k in range(8):
    z = lo.z + (k + .5) / 8 * dim.z
    c = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, z))
    R = max(dim.x, dim.y)
    pts = []
    for t in range(72):
        ang = t / 72 * math.tau
        d = Vector((math.cos(ang), math.sin(ang), 0))
        ok, loc, *_ = esc.ray_cast(dg, c + d * R, -d, distance=R * 2)
        if ok:
            pts.append(loc)
    if len(pts) < 12:
        cortes.append({"altura": round(z - lo.z, 2), "puntos": len(pts)})
        continue
    area = abs(sum(pts[i].x * pts[i - 1].y - pts[i - 1].x * pts[i].y for i in range(len(pts)))) / 2
    ancho_x = max(p.x for p in pts) - min(p.x for p in pts)
    ancho_y = max(p.y for p in pts) - min(p.y for p in pts)
    caja = ancho_x * ancho_y
    giros = 0
    for i in range(len(pts)):
        a, b, cc = pts[i - 2], pts[i - 1], pts[i]
        u, v = (b - a).xy, (cc - b).xy
        if u.length > 1e-4 and v.length > 1e-4 and abs(u.angle_signed(v)) > math.radians(25):
            giros += 1
    cortes.append({"altura": round(z - lo.z, 2), "puntos": len(pts), "ancho_x_m": round(ancho_x, 4),
                   "ancho_y_m": round(ancho_y, 4), "relleno_de_su_caja": round(area / caja, 3) if caja else None,
                   "esquinas": giros})

def cortes_eje(ax):
    """Cortes perpendiculares al eje ax (0 = x, 1 = y): rayos desde 72 direcciones en 8 posiciones."""
    p, q = [i for i in range(3) if i != ax]
    out = []
    for k in range(8):
        pos = lo[ax] + (k + .5) / 8 * dim[ax]
        c = Vector((0, 0, 0))
        c[ax], c[p], c[q] = pos, (lo[p] + hi[p]) / 2, (lo[q] + hi[q]) / 2
        R = max(dim[p], dim[q])
        pts = []
        for tt in range(72):
            ang = tt / 72 * math.tau
            d = Vector((0, 0, 0))
            d[p], d[q] = math.cos(ang), math.sin(ang)
            ok, loc, *_ = esc.ray_cast(dg, c + d * R, -d, distance=R * 2)
            if ok:
                pts.append(loc)
        if len(pts) < 12:
            out.append({"pos": round(pos - lo[ax], 3), "puntos": len(pts)})
            continue
        area = abs(sum(pts[i][p] * pts[i - 1][q] - pts[i - 1][p] * pts[i][q] for i in range(len(pts)))) / 2
        ancho = max(x[p] for x in pts) - min(x[p] for x in pts)
        alto = max(x[q] for x in pts) - min(x[q] for x in pts)
        caja = ancho * alto
        out.append({"pos": round(pos - lo[ax], 3), "puntos": len(pts), "ancho_m": round(ancho, 4), "alto_m": round(alto, 4),
                    "relleno_de_su_caja": round(area / caja, 3) if caja else None})
    return out
cortes_ejes = {"x": cortes_eje(0), "y": cortes_eje(1)}

# Perfil de proporciones a lo largo del lado más largo del plano horizontal: ancho y alto de cada tramo respecto al máximo.
ej = "xy".index(EJE_LARGO) if EJE_LARGO else (0 if dim.x >= dim.y else 1)
ot = 1 - ej
tramos = [[] for _ in range(16)]
for v in pts_bajos:
    tramos[min(15, int((v[ej] - lo[ej]) / max(dim[ej], 1e-6) * 16))].append(v)
perfil = []
for k, vs in enumerate(tramos):
    if vs:
        perfil.append({"pos_pct": round((k + .5) / 16 * 100), "ancho": round(max(v[ot] for v in vs) - min(v[ot] for v in vs), 3),
                       "alto": round(max(v.z for v in vs) - min(v.z for v in vs), 3)})
amax = max((x["ancho"] for x in perfil), default=1) or 1
hmax = max((x["alto"] for x in perfil), default=1) or 1
for x in perfil:
    x["ancho_rel"], x["alto_rel"] = round(x["ancho"] / amax, 2), round(x["alto"] / hmax, 2)
perfil_info = {"eje_largo": "xyz"[ej], "tramos": perfil}


def proponer_secciones():
    """Sugiere cortes planos para una sola malla a partir de sus salientes y cortes palpados."""
    if len(objs) != 1:
        return None

    def plano(eje, pos, menor, mayor):
        return {"eje": "xyz"[eje], "pos_m": round(pos, 6), "menor": menor, "mayor": mayor}

    lateral = cortes_ejes["xy"[ot]]
    centro_lateral = (lo[ot] + hi[ot]) / 2
    # A cada lado, el paso de una sección gruesa a otra fina marca un posible saliente.
    costados = []
    for lado in (lateral[:4], lateral[4:][::-1]):
        candidatos = [
            (interior["alto_m"] - exterior["alto_m"], (interior["pos"] + exterior["pos"]) / 2)
            for exterior, interior in zip(lado[:2], lado[1:3])
            if "alto_m" in interior and "alto_m" in exterior
            and exterior["alto_m"] <= 0.65 * interior["alto_m"]
            and interior["alto_m"] - exterior["alto_m"] >= 0.12 * dim.z
        ]
        costados.append(lo[ot] + max(candidatos)[1] if candidatos else None)
    base = "centro"
    if costados[1] is not None:
        base = plano(ot, costados[1], base, "lateral_positivo")
    if costados[0] is not None:
        base = plano(ot, costados[0], "lateral_negativo", base)

    # Si las dos orillas sobresalen por encima del centro, corta sobre el centro.
    # El corte medio separa las dos crestas; la altura se mide en la malla.
    margen = 0.08 * dim[ot]
    techos = [lo.z, lo.z, lo.z]
    for v in pts_bajos:
        delta = v[ot] - centro_lateral
        zona = 0 if delta < -margen else 2 if delta > margen else 1
        techos[zona] = max(techos[zona], v.z)
    altura = max(techos[1] + 0.035 * dim.z, lo.z + 0.55 * dim.z)
    if dim.z > 0 and min(techos[0], techos[2]) > altura + 0.12 * dim.z:
        crestas = plano(ot, centro_lateral, "superior_negativo", "superior_positivo")
        base = plano(2, altura, base, crestas)
    if base == "centro":
        # Sin salientes claros, el corte menos lleno del tramo central define dos módulos.
        cortes_largos = cortes_ejes["xy"[ej]][2:6]
        candidatos = [c for c in cortes_largos if c.get("relleno_de_su_caja") is not None]
        pos = min(candidatos, key=lambda c: c["relleno_de_su_caja"])["pos"] if candidatos else dim[ej] / 2
        base = plano(ej, lo[ej] + pos, "tramo_negativo", "tramo_positivo")
    return {"limites_m": [list(lo), list(hi)], "cortes": base}


# Bultos: vértices que se separan de la media de sus vecinos mucho más que el resto de su pieza (solo piezas orgánicas, > 300 vértices).
bultos = []
for o in objs:
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    if len(me.vertices) > 300:
        me.transform(o.matrix_world)
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        desv = []
        for v in bm.verts:
            vec = [e.other_vert(v).co for e in v.link_edges]
            desv.append(((sum(vec, Vector()) / len(vec)) - v.co).length if vec else 0.0)
        m = sum(desv) / len(desv)
        sd = (sum((x - m) ** 2 for x in desv) / len(desv)) ** .5
        marcados = [(x, bm.verts[i].co.copy()) for i, x in enumerate(desv) if x > m + 5 * sd and x > 1e-4]
        usados = []
        for x, c in sorted(marcados, key=lambda tt: -tt[0]):  # un bulto = un grupo de vértices a menos de 2 cm
            if all((c - u).length > 0.02 for u in usados):
                usados.append(c)
                bultos.append({"pieza": o.name, "pos_m": [round(a, 3) for a in (c - lo)], "desviacion_mm": round(x * 1000, 1)})
        bm.free()
    ev.to_mesh_clear()
bultos = sorted(bultos, key=lambda b: -b["desviacion_mm"])[:6]

# Anclajes de kit_cadena (si el modelo los guardó): radio palpado alrededor de cada uno y anclaje más cercano a cada bulto.
anclajes = json.loads(esc["anclajes"]) if "anclajes" in esc.keys() else {}
anclajes_palpados = []
for nombre, a in anclajes.items():
    c, f, u = Vector(a["pos"]), Vector(a["adelante"]), Vector(a["arriba"])
    lado = u.cross(f).normalized()
    rad = a["radio"]
    declarado = (sum(rad) / 2 if isinstance(rad, list) else rad) if rad is not None else None
    R = 3 * declarado if declarado else 1.0  # rayos cortos: palpar la pieza de ese anclaje, no otra lejana
    rs = []
    for k in range(24):
        ang = k / 24 * math.tau
        d = lado * math.cos(ang) + u * math.sin(ang)
        ok, loc, *_ = esc.ray_cast(dg, c + d * R, -d, distance=R)
        if ok:
            rs.append((loc - c).length)
    rs.sort()
    anclajes_palpados.append({"anclaje": nombre, "cadena": a.get("cadena"), "radio_declarado": round(declarado, 3) if declarado else None,
                              "radio_palpado": round(rs[len(rs) // 2], 3) if rs else None, "rayos_con_eco": len(rs)})
for b in bultos:
    if anclajes:
        p = lo + Vector(b["pos_m"])
        n, a = min(anclajes.items(), key=lambda kv: (Vector(kv[1]["pos"]) - p).length)
        b["cerca_de"], b["distancia_m"] = n, round((Vector(a["pos"]) - p).length, 3)

# ---------- riqueza del modelo y presupuesto orientativo (2026-11-29, a petición de la persona: que el tacto ayude a crear un modelo detallado,
# no a bajar triángulos hasta cumplir una cuota). Todo lo de aquí avisa y orienta; no hace fallar.
# «Mecánica visible» = piezas que cumplen una función a la vista. No cuentan los pernos, los eslabones y las ruedas dentadas de una oruga
# (se repiten por cientos y no aportan diseño: con ellos un tanque de losas salía con «calidad alta»).
FAMILIAS_MECANICAS = {"piston_hidraulico", "articulacion_mecanica", "esfera_cupula", "brida_union", "anillo_abrazadera", "tubo_curvo",
                      "cable_caida", "muelle_helicoidal", "cilindro_energia"}
PALABRAS_MECANICAS = ("piston", "rotula", "brida", "tubo", "cable", "racor", "abrazadera", "muelle", "bisagra",
                      "actuador", "inyector", "basculante", "hidraul", "manguera")
import re
stats = []
formas = set()
aristas_total = aristas_curvas = aristas_planas = area_acum = 0.0
for o in objs:
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    me.transform(o.matrix_world)
    bm = bmesh.new()
    bm.from_mesh(me)
    n_tris = sum(len(f.verts) - 2 for f in bm.faces)
    area_o = sum(f.calc_area() for f in bm.faces)
    # Un GLB llega triangulado: las diagonales entre triángulos coplanares contaban como «aristas planas». Se recomponen los polígonos.
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(1.0), verts=bm.verts[:], edges=bm.edges[:])
    curvas = planas = total = 0.0
    for e in bm.edges:
        if len(e.link_faces) != 2:
            continue
        L = e.calc_length()
        ang = math.degrees(e.calc_face_angle(0.0))
        total += L
        if ang <= 70.0:  # entre una cara casi plana y una arista dura: chaflán, curva, bisel
            curvas += L
    xs = sorted(((o.matrix_world @ Vector(c)) for c in o.bound_box), key=lambda v: 0)  # solo para tener las 8 esquinas
    ext = sorted([max(c[i] for c in xs) - min(c[i] for c in xs) for i in range(3)], reverse=True)
    fam = str(o.get("kit_familia") or re.sub(r"[._ ]?\d+$", "", o.name.split("_")[-1] if "_" in o.name else o.name).lower())
    grandes = sum(f.calc_area() for f in bm.faces if f.calc_area() > 0.25 * area_o)  # caras que son un cuarto de la pieza o más
    # --- mapa de la pieza: caja orientada (PCA, en cualquier inclinación), paneles y aristas vivas
    import numpy as np
    P = np.array([v.co[:] for v in bm.verts]) if bm.verts else np.zeros((1, 3))
    c0 = P.mean(axis=0)
    ejes_pca = np.linalg.eigh(np.cov((P - c0).T) if len(P) > 3 else np.eye(3))[1][:, ::-1].T  # filas: eje mayor, medio, menor
    proy = (P - c0) @ ejes_pca.T
    mn, mx = proy.min(axis=0), proy.max(axis=0)
    medidas_obb = mx - mn
    centro_obb = c0 + ((mn + mx) / 2) @ ejes_pca
    vol_obb = float(np.prod(np.maximum(medidas_obb, 1e-6)))
    cerrada = all(len(e.link_faces) == 2 for e in bm.edges)
    relleno = abs(bm.calc_volume(signed=True)) / vol_obb if cerrada and vol_obb > 0 else None
    caras = sorted(((f.calc_area(), f.normal.copy()) for f in bm.faces), key=lambda x: -x[0])
    paneles = [a for a, _ in caras]
    top6 = sum(paneles[:6]) / area_o if area_o else 0.0
    # Ortogonalidad: lo que delata una caja aunque esté girada y biselada. Los paneles grandes de una caja forman 0° o 90° entre sí;
    # los de un octógono, una cuña o una carcasa curva, otros ángulos. Pares ponderados por área entre los 6 paneles mayores.
    peso = bueno = perp = 0.0
    for i in range(min(6, len(caras))):
        for j in range(i + 1, min(6, len(caras))):
            w = caras[i][0] * caras[j][0]
            dd = abs(caras[i][1].dot(caras[j][1]))
            peso += w
            bueno += w if (dd < 0.17 or dd > 0.98) else 0.0
            perp += w if dd < 0.17 else 0.0
    ortogonalidad = bueno / peso if peso else 0.0
    # Perpendicularidad: solo los pares a 90°. Una placa (ala, deriva, panel) tiene sus dos caras grandes PARALELAS y ningún par a 90°;
    # una caja mezcla paralelas y perpendiculares. Con solo «ortogonalidad» un ala de un caza salía como caja (0,94).
    perpendicular = perp / peso if peso else 0.0
    vivas = sum(e.calc_length() for e in bm.edges if len(e.link_faces) == 2 and math.degrees(e.calc_face_angle(0.0)) >= 75.0)
    eje_mayor = Vector(ejes_pca[0].tolist())
    inclinacion = min(math.degrees(eje_mayor.angle(Vector(a), 0.0)) for a in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (-1, 0, 0), (0, -1, 0), (0, 0, -1)))
    mapa = {"centro": [round(float(x), 3) for x in centro_obb], "ejes": [[round(float(x), 3) for x in fila] for fila in ejes_pca],
            "medidas": [round(float(x), 3) for x in medidas_obb], "relleno_caja": round(relleno, 3) if relleno is not None else None,
            "paneles": len(paneles), "seis_paneles": round(top6, 3), "ortogonalidad": round(ortogonalidad, 3), "perpendicular": round(perpendicular, 3), "panel_mayor_m2": round(paneles[0], 3) if paneles else 0,
            "aristas_vivas_m": round(vivas, 3), "aristas_vivas_frac": round(vivas / total, 3) if total else 0.0,
            "inclinacion": round(inclinacion, 1),
            "inicio": [round(float(x), 3) for x in centro_obb - ejes_pca[0] * medidas_obb[0] / 2],
            "fin": [round(float(x), 3) for x in centro_obb + ejes_pca[0] * medidas_obb[0] / 2]}
    modulo = str(o.get("kit_modulo") or (o.parent.name if o.parent else o.name))
    stats.append({"nombre": o.name, "tris": n_tris, "area": area_o, "curva": curvas / total if total else 0.0,
                  "plana": grandes / area_o if area_o else 0.0, "familia": fam, "modulo": modulo, "mapa": mapa,
                  "mecanica": fam in FAMILIAS_MECANICAS or any(w in o.name.lower() for w in PALABRAS_MECANICAS)})
    formas.add((round(math.log2(max(n_tris, 1))), round(ext[1] / max(ext[0], 1e-6), 1), round(ext[2] / max(ext[0], 1e-6), 1)))
    aristas_total += total
    aristas_curvas += curvas
    aristas_planas += grandes
    area_acum += area_o
    bm.free()
    ev.to_mesh_clear()

n_piezas = len(stats)
TAM_MIN = 0.15 * max(dim)  # solo cuentan las piezas grandes: una placa pequeña con caras planas es detalle, no un bloque
for s in stats:
    m = s["mapa"]
    # Bloque = pieza grande cuya superficie son casi solo seis paneles a 0°/90° entre sí y que llena su caja (aunque esté girada o biselada)
    s["bloque"] = (max(m["medidas"]) >= TAM_MIN and m["seis_paneles"] >= 0.75 and m["ortogonalidad"] >= 0.85 and m["perpendicular"] >= 0.25
                   and (m["relleno_caja"] is None or m["relleno_caja"] >= 0.65))
area_bloques = sum(s["area"] for s in stats if s["bloque"])
area_grandes = sum(s["area"] for s in stats if max(s["mapa"]["medidas"]) >= TAM_MIN) or 1.0
grandes_l = [s for s in stats if max(s["mapa"]["medidas"]) >= TAM_MIN]
ortho_grandes = (sum(s["area"] * s["mapa"]["ortogonalidad"] for s in grandes_l) / sum(s["area"] for s in grandes_l)) if grandes_l else 0.0
perp_grandes = (sum(s["area"] * s["mapa"]["perpendicular"] for s in grandes_l) / sum(s["area"] for s in grandes_l)) if grandes_l else 0.0
# Los ángulos entre seis facetas minúsculas de una piel curva no describen el volumen.
# Ponderar por el área que cubren los paneles conserva el indicio de un bloque real.
area_piezas_grandes = sum(s["area"] for s in grandes_l)
perp_paneles = (sum(s["area"] * s["mapa"]["perpendicular"] * s["mapa"]["seis_paneles"] for s in grandes_l)
                / area_piezas_grandes if area_piezas_grandes else 0.0)
eje = area_eje / area_total if area_total else 0.0
# En una sola malla, la alineación puede venir de unas alas planas o de tapas redondas.
mapa_unico = stats[0]["mapa"] if n_piezas == 1 else {}
llena_caja = (mapa_unico.get("relleno_caja") or 0) >= 0.85 and mapa_unico.get("seis_paneles", 0) >= 0.75
cajas = perp_paneles > 0.35 or (eje > 0.72 and (n_piezas > 1 or llena_caja))


def _consejo(m):
    c = []
    if m["aristas_vivas_frac"] >= 0.3:
        c.append("chaflán o curva en las aristas vivas")
    if m["ortogonalidad"] >= 0.85:
        c.append("inclinar o achaflanar caras (sección octogonal, cuña, laterales en talud) para que no sean todas a 90°")
    if m["panel_mayor_m2"] >= 0.3 * sum(m["medidas"][i] * m["medidas"][j] for i, j in ((0, 1), (0, 2), (1, 2))):
        c.append(f"partir el panel mayor ({m['panel_mayor_m2']} m²) con nervios, juntas o placas superpuestas")
    if m["relleno_caja"] is not None and m["relleno_caja"] >= 0.9:
        c.append("dar forma propia al volumen (cuña, octógono o sección que cambie a lo largo)")
    return c


bloques = [{"pieza": s["nombre"], "area_m2": round(s["area"], 2), **{k: s["mapa"][k] for k in ("centro", "medidas", "inclinacion", "inicio", "fin",
            "paneles", "seis_paneles", "ortogonalidad", "relleno_caja", "aristas_vivas_frac")}, "consejo": _consejo(s["mapa"])}
           for s in sorted((s for s in stats if s["bloque"]), key=lambda s: -s["area"])][:10]
tris_pieza = sorted(s["tris"] for s in stats)
p50 = tris_pieza[len(tris_pieza) // 2] if tris_pieza else 0
area_med = sorted(s["area"] for s in stats)[len(stats) // 2] if stats else 0
env = 2 * (dim.x * dim.y + dim.x * dim.z + dim.y * dim.z)

# Rangos por nivel, calibrados con modelos reales (2026-11-29): tanques y Caimán (~22 tris/pieza, 45-60 tris/m² de envolvente, 8 000 tris)
# = «masas»/«estandar»; Longinus que la persona eligió (80 tris/pieza, 156 tris/m²) = «heroe».
NIVELES = {"masas": {"tris_pieza": (12, 30), "tris_m2": (15, 60)}, "estandar": {"tris_pieza": (25, 60), "tris_m2": (40, 110)},
           "heroe": {"tris_pieza": (60, 130), "tris_m2": (110, 260)}}
if NIVEL not in NIVELES:
    NIVEL = "estandar"
rng = NIVELES[NIVEL]
por_piezas = (n_piezas * rng["tris_pieza"][0], n_piezas * rng["tris_pieza"][1])
por_envolvente = (round(env * rng["tris_m2"][0]), round(env * rng["tris_m2"][1]))
# Una piel única representa todo el modelo. Usa la envolvente con el mínimo de una pieza.
# En los ensamblajes, el recuento de piezas sigue marcando el presupuesto del nivel.
sugerido = tuple(max(p, e) for p, e in zip(por_piezas, por_envolvente)) if n_piezas == 1 else por_piezas
if tris > sugerido[1]:
    situacion = "por encima"
elif tris < sugerido[0]:
    situacion = "por debajo"
else:
    situacion = "dentro"

# Dónde gasta sin aportar (muchos triángulos y casi todo plano) y dónde falta (pieza grande, casi vacía y plana)
gastan = sorted([s for s in stats if s["tris"] >= max(60, 3 * p50) and s["curva"] < 0.15], key=lambda s: -s["tris"])[:8]
faltan = sorted([s for s in stats if s["area"] >= 3 * area_med and s["tris"] <= 16 and s["plana"] > 0.8], key=lambda s: -s["area"])[:8]
familias_n = len({s["familia"] for s in stats})
def _tramo(v, lo_, hi_):
    return max(0.0, min(1.0, (v - lo_) / (hi_ - lo_))) if hi_ > lo_ else 1.0


mec_frac = sum(1 for s in stats if s["mecanica"]) / n_piezas if n_piezas else 0
formas_frac = len(formas) / n_piezas if n_piezas else 0
curv = aristas_curvas / aristas_total if aristas_total else 0.0
grandes_frac = aristas_planas / area_acum if area_acum else 0.0
tp_lo, tp_hi = rng["tris_pieza"]
# Calidad (0-100): premia el detalle, nunca el recorte. Pesos orientativos, ajustados para que ordenen como eligió la persona a ciegas
# (dron con tacto sobre sin tacto; Longinus detallado sobre el más «de chapa»): mecánica y variedad pesan más que la curvatura.
calidad_partes = {
    "mecánica visible": (0.26, _tramo(mec_frac, 0.03, 0.40)),
    "variedad de formas": (0.22, _tramo(formas_frac, 0.03, 0.20) if n_piezas > 40 else _tramo(len(formas), 4, 30)),
    "curvas y chaflanes": (0.16, _tramo(curv, 0.15, 0.55)),
    "detalle por pieza": (0.12, _tramo(p50 if p50 else 0, tp_lo * 0.5, tp_lo * 1.1)),
    "sin paneles grandes lisos": (0.08, 1.0 - _tramo(grandes_frac, 0.10, 0.60)),
    "sin bloques (caras perpendiculares en cualquier orientación)": (0.16, 1.0 - _tramo(perp_paneles, 0.10, 0.50))}
calidad = round(100 * sum(w * v for w, v in calidad_partes.values()))
if cajas:
    calidad = min(calidad, 45)
sello = "alta" if calidad >= 70 else "buena" if calidad >= 50 else "básica"

# Secciones: si el modelo se acerca al presupuesto, en vez de recortar se reparte en bloques que se cargan o simplifican por separado
modulos = {}
for s in stats:
    m = modulos.setdefault(s["modulo"], {"tris": 0, "piezas": 0})
    m["tris"] += s["tris"]
    m["piezas"] += 1
referencia = TRIS_MAX or TRIS_REF or sugerido[1]
saturacion = tris / referencia if referencia else 0.0
secciones = sorted(({"seccion": k, "tris": v["tris"], "piezas": v["piezas"], "pct": round(100 * v["tris"] / tris, 1)} for k, v in modulos.items()),
                   key=lambda x: -x["tris"])
if saturacion >= 0.85 and len(secciones) >= 2:
    n_sec = max(2, math.ceil(tris / (0.35 * referencia)))
    consejo_secciones = (f"Está al {round(saturacion * 100)} % de {referencia}. No hace falta recortar detalle: reparte el modelo en {n_sec} bloques de unos "
                         f"{round(tris / n_sec)} triángulos que se cargan, se ocultan o se simplifican por separado. Empieza por los más pesados.")
else:
    consejo_secciones = None
riqueza = {
    "curvatura": round(curv, 3), "paneles_grandes": round(grandes_frac, 3), "mecanica_pct": round(100 * mec_frac, 1),
    "tris_por_pieza_p50": p50, "tris_por_pieza_media": round(tris / n_piezas, 1) if n_piezas else 0,
    "formas_distintas": len(formas), "variedad": round(len(formas) / n_piezas, 3) if n_piezas else 0, "familias": familias_n,
    "piezas_mecanicas": sum(1 for s in stats if s["mecanica"]),
    "bloques_orientados": round(area_bloques / area_grandes, 3), "piezas_bloque": sum(1 for s in stats if s["bloque"]),
    "ortogonalidad_grandes": round(ortho_grandes, 3), "perpendicular_grandes": round(perp_grandes, 3), "tris_por_m2_envolvente": round(tris / env, 1) if env else 0}
presupuesto = {"nivel": NIVEL, "referencia_juego": TRIS_REF, "limite_duro": TRIS_MAX, "triangulos": tris, "por_piezas": list(por_piezas),
               "por_envolvente": list(por_envolvente), "sugerido": list(sugerido), "situacion": situacion,
               "envolvente_opina": (f"la superficie envolvente sugeriría {por_envolvente[0]}–{por_envolvente[1]}"
                                    if n_piezas > 1 and (por_envolvente[0] > 2 * sugerido[1] or por_envolvente[1] < sugerido[0] / 2) else None),
               "calidad": calidad, "sello": sello, "calidad_partes": {k: [w, round(v, 2)] for k, (w, v) in calidad_partes.items()},
               "saturacion": round(saturacion, 2), "referencia_saturacion": referencia, "secciones": secciones[:12],
               "consejo_secciones": consejo_secciones,
               "secciones_geometricas": proponer_secciones() if saturacion >= 0.85 else None,
               "bloques": bloques,
               "mapa_piezas_grandes": [{"pieza": s["nombre"], "area_m2": round(s["area"], 2), "bloque": s["bloque"], **s["mapa"]}
                                       for s in sorted(stats, key=lambda s: -s["area"])[:12]],
               "gastan_sin_aportar": [{"pieza": s["nombre"], "tris": s["tris"], "curvatura": round(s["curva"], 2)} for s in gastan],
               "faltan_detalle": [{"pieza": s["nombre"], "area_m2": round(s["area"], 2), "tris": s["tris"]} for s in faltan],
               "niveles": NIVELES}

# ---------- veredicto contra las reglas de estilo
rell = [c["relleno_de_su_caja"] for c in cortes if c.get("relleno_de_su_caja")]
reglas = {
    # Antes era un límite duro (--tris 8000) y empujaba a los agentes a simplificar hasta quedar «de chapa». Ahora solo falla con --tris-max;
    # con --tris (referencia del juego) avisa y dice si el modelo está por encima, y el cálculo orientativo está en «presupuesto».
    "triangulos": {"valor": tris, "referencia_juego": TRIS_REF, "limite_duro": TRIS_MAX,
                   "aviso": (f"por encima de la referencia del juego ({TRIS_REF})" if TRIS_REF and tris > TRIS_REF else None),
                   "ok": TRIS_MAX is None or tris <= TRIS_MAX},
    "piezas_flotantes": {"valor": len(flotantes), "ok": not flotantes, "cuales": flotantes[:10]},
    "parece_de_cajas": {"area_alineada": round(eje, 3), "perpendicular_grandes": round(perp_grandes, 3),
                        "perpendicular_paneles": round(perp_paneles, 3),
                        "relleno_medio_cortes": round(sum(rell) / len(rell), 3) if rell else None,
                        "ok": not cajas},
    "detalle_minimo": {"valor": round(sum(e["detalle"] for e in ecos.values()) / len(ecos), 3), "ok": sum(e["detalle"] for e in ecos.values()) / len(ecos) >= 0.14},
    "apoyado_en_el_suelo": {"puntos": apoyos, "ok": apoyos > 0},
    "malla_sana": {"aristas_de_mas_de_2_caras": no_manifold, "piezas_con_normales_invertidas": len(invertidas),
                   "ok": no_manifold == 0 and not invertidas},
}
res = {"modelo": str(MODELO), "piezas": len(objs), "triangulos": tris, "medidas_m": [round(v, 3) for v in dim],
       "centro_superficie": [round(v, 3) for v in centro - lo], "apoyos": apoyos, "flotantes": flotantes[:20],
       "superficie": {"area_m2": round(area_total, 2), "area_alineada_con_ejes": round(eje, 3), "direcciones": len(dirs)},
       "malla": {"aristas_no_manifold": no_manifold, "bordes_abiertos": bordes, "caras_que_se_cruzan": cruces, "normales_invertidas": invertidas[:20]},
       "riqueza": riqueza, "presupuesto": presupuesto, "sonda": sonda, "ecos": ecos, "cortes": cortes, "cortes_ejes": cortes_ejes, "perfil": perfil_info, "bultos": bultos,
       "ignorados": IGNORADOS, "anclajes": anclajes_palpados, "reglas": reglas, "veredicto": "PASS" if all(r["ok"] for r in reglas.values()) else "FALLA"}
SALIDA.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print("TACTO:", res["veredicto"])
