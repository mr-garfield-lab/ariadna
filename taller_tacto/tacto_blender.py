"""Tacto para agentes (se ejecuta dentro de Blender -b; lo lanza tacto.py).
Palpa un modelo 3D y lo cuenta en texto: ecolocalización (rayos desde 5 lados → silueta en braille y relieve),
cortes horizontales (¿la sección es una caja o tiene chaflanes y curvas?), superficie (cuánta área es plana y alineada
con los ejes, lo que delata las cajas), estructura (piezas, triángulos, flotantes, apoyos) y reglas de estilo.
  blender -b --factory-startup --python tacto_blender.py -- MODELO.blend|.glb SALIDA.json [--tris 8000] [--formato braille_legado|ascii_v2] [--roi ROI.json] [--sonda SONDA.json]
ascii_v2 lanza también +Z. --omitir-direccion y --medir-direccion solo prueban una cara no observada.
--roi y --sonda solo valen con ascii_v2. La ROI usa el mismo rayo que la vista global.
La sonda mide entre dos extremos y no da FAIL si alguno no se ve.
Por encima de 45° publica el ángulo y suma (paso/2)*tan(theta) al techo del rayo."""
from collections import deque
import hashlib, json, math, sys
from pathlib import Path
import bpy
from mathutils import Matrix, Vector

# contrato interno de la fase 3 §5. Escritas antes de abrir ninguna escena; no se calibran.
INCERTIDUMBRE_RAYO_M = 1e-4  # techo del rayo; las figuras 1 a 3 quedan bajo 1e-7 m
CORTE_THETA_RAD = math.pi / 4  # 45°: 0 de frente, pi/2 rasante
RAYOS_CUARTOS = 4  # único muestreo dentro de la celda, y solo si la medida lo pide

arg = sys.argv[sys.argv.index("--") + 1:]
MODELO, SALIDA = Path(arg[0]), Path(arg[1])
TRIS_REF = int(arg[arg.index("--tris") + 1]) if "--tris" in arg else None   # referencia del juego: avisa, NO hace fallar
TRIS_MAX = int(arg[arg.index("--tris-max") + 1]) if "--tris-max" in arg else None  # único límite duro, solo si se pide
NIVEL = arg[arg.index("--nivel") + 1] if "--nivel" in arg else "estandar"
EJE_LARGO = arg[arg.index("--eje-largo") + 1] if "--eje-largo" in arg else None
SUELO_Z = float(arg[arg.index("--suelo-z") + 1]) if "--suelo-z" in arg else 0.0
MODO_APOYO = arg[arg.index("--modo-apoyo") + 1] if "--modo-apoyo" in arg else "suelo"
if MODO_APOYO not in ("suelo", "suspendido"):
    raise SystemExit(f"--modo-apoyo invalido: {MODO_APOYO} (usa suelo o suspendido)")
GUARDAR_CRUDO = Path(arg[arg.index("--guardar-crudo") + 1]) if "--guardar-crudo" in arg else None
FORMATO = arg[arg.index("--formato") + 1] if "--formato" in arg else "braille_legado"
if FORMATO not in ("braille_legado", "ascii_v2"):
    raise SystemExit("--formato no admitido: " + FORMATO + " (usa braille_legado o ascii_v2)")
DIRECCIONES_EJE = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
OMITIR_DIRECCION = arg[arg.index("--omitir-direccion") + 1] if "--omitir-direccion" in arg else ""
MEDIR_DIRECCION = arg[arg.index("--medir-direccion") + 1] if "--medir-direccion" in arg else ""
if OMITIR_DIRECCION and OMITIR_DIRECCION not in DIRECCIONES_EJE:
    raise SystemExit("--omitir-direccion no admitida: " + OMITIR_DIRECCION)
if MEDIR_DIRECCION and MEDIR_DIRECCION not in DIRECCIONES_EJE:
    raise SystemExit("--medir-direccion no admitida: " + MEDIR_DIRECCION)
# Mismos ejes que ASCII_VISTAS. El nombre es el archivo profundidad_<vista>.json.
VISTA_DE_DIRECCION = {
    "+X": ("lado_izquierdo", 1, 2, 0, 1),
    "-X": ("lado_derecho", 1, 2, 0, -1),
    "+Y": ("frente", 0, 2, 1, 1),
    "-Y": ("trasera", 0, 2, 1, -1),
    "+Z": ("abajo", 0, 1, 2, 1),
    "-Z": ("arriba", 0, 1, 2, -1),
}

def _uso_roi(mensaje):
    """tacto.py convierte este código en el 2 de un error de uso, sin archivos de la corrida."""
    print(mensaje, file=sys.stderr, flush=True)
    raise SystemExit(2)

def _id_roi(texto):
    if not isinstance(texto, str) or not 1 <= len(texto) <= 16:
        return False
    return all(c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in texto)

def _numero_roi(valor, que):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        _uso_roi("--roi: " + que)
    numero = float(valor)
    if not math.isfinite(numero):
        _uso_roi("--roi: " + que)
    return numero

def _cargar_roi():
    """Ningún archivo de la corrida existe todavía: un error de uso sale antes de palpar."""
    if "--roi" not in arg:
        return None
    if FORMATO != "ascii_v2":
        _uso_roi("--roi requiere --formato ascii_v2")
    try:
        ruta = Path(arg[arg.index("--roi") + 1])
    except IndexError:
        _uso_roi("--roi requiere un archivo JSON")
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError as exc:
        _uso_roi(f"--roi: no se puede leer {ruta}. {exc}")
    def rechazar_constante(valor):
        raise ValueError(valor)

    try:
        datos = json.loads(texto, parse_constant=rechazar_constante)
    except ValueError as exc:
        _uso_roi(f"--roi: JSON invalido. {exc}")
    if not isinstance(datos, list) or len(datos) > 4:
        _uso_roi("--roi: hace falta una lista de 0 a 4 ventanas")
    vistos = set()
    ventanas = []
    for cruda in datos:
        if not isinstance(cruda, dict) or set(cruda) != {"id", "direccion", "caja_m", "rejilla"}:
            _uso_roi("--roi: claves no admitidas")
        ident = cruda["id"]
        if not _id_roi(ident):
            _uso_roi("--roi: id invalido")
        if ident in vistos:
            _uso_roi("--roi: id repetido: " + ident)
        vistos.add(ident)
        direccion = cruda["direccion"]
        if direccion not in VISTA_DE_DIRECCION:
            _uso_roi("--roi: direccion desconocida: " + str(direccion))
        caja = cruda["caja_m"]
        if not isinstance(caja, (list, tuple)) or len(caja) != 2:
            _uso_roi("--roi: caja invalida")
        esquinas = []
        for esquina in caja:
            if not isinstance(esquina, (list, tuple)) or len(esquina) != 3:
                _uso_roi("--roi: caja invalida")
            esquinas.append([_numero_roi(c, "caja invalida") for c in esquina])
        ordenada = [[min(esquinas[0][i], esquinas[1][i]) for i in range(3)],
                    [max(esquinas[0][i], esquinas[1][i]) for i in range(3)]]
        _nombre, ancho, alto, _prof, _signo = VISTA_DE_DIRECCION[direccion]
        if ordenada[1][ancho] - ordenada[0][ancho] <= 0.0 or ordenada[1][alto] - ordenada[0][alto] <= 0.0:
            _uso_roi("--roi: caja degenerada")
        rejilla = cruda["rejilla"]
        if (not isinstance(rejilla, (list, tuple)) or len(rejilla) != 2
                or any(isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 128 for n in rejilla)):
            _uso_roi("--roi: rejilla invalida")
        ventanas.append({"id": ident, "direccion": direccion, "caja_m": ordenada, "rejilla": [rejilla[0], rejilla[1]]})
    return ventanas

ROI = _cargar_roi()

def _uso_sonda(mensaje):
    print(mensaje, file=sys.stderr, flush=True)
    raise SystemExit(2)

def _numero_sonda(valor, que):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        _uso_sonda("--sonda: " + que)
    numero = float(valor)
    if not math.isfinite(numero):
        _uso_sonda("--sonda: " + que)
    return numero

def _extremo_sonda(crudo):
    if not isinstance(crudo, dict):
        _uso_sonda("--sonda: extremo invalido")
    resto = set(crudo) - {"vista", "objeto"}
    if resto == {"celda"}:
        modo = "celda"
    elif resto == {"punto_m"}:
        modo = "punto_m"
    else:
        _uso_sonda("--sonda: extremo invalido")
    vista = crudo.get("vista")
    if not isinstance(vista, str):
        _uso_sonda("--sonda: vista desconocida: " + str(vista))
    if vista in VISTA_DE_DIRECCION:
        pass
    elif vista.startswith("roi_") and _id_roi(vista[4:]) and ROI and any(v["id"] == vista[4:] for v in ROI):
        pass
    elif vista.startswith("roi_"):
        _uso_sonda("--sonda: roi ausente: " + vista)
    else:
        _uso_sonda("--sonda: vista desconocida: " + vista)
    extremo = {"vista": vista}
    if modo == "celda":
        celda = crudo["celda"]
        if (not isinstance(celda, (list, tuple)) or len(celda) != 2
                or any(isinstance(n, bool) or not isinstance(n, int) for n in celda)):
            _uso_sonda("--sonda: celda invalida")
        extremo["celda"] = [celda[0], celda[1]]
    else:
        punto = crudo["punto_m"]
        if not isinstance(punto, (list, tuple)) or len(punto) != 3:
            _uso_sonda("--sonda: punto_m invalido")
        extremo["punto_m"] = [_numero_sonda(c, "punto_m invalido") for c in punto]
    if "objeto" in crudo:
        if not isinstance(crudo["objeto"], str) or not crudo["objeto"]:
            _uso_sonda("--sonda: objeto invalido")
        extremo["objeto"] = crudo["objeto"]
    return extremo

def _cargar_sonda():
    """La clave `sonda` del JSON sigue siendo el sonar. Estas medidas van en ascii_v2.sondas."""
    if "--sonda" not in arg:
        return None
    if FORMATO != "ascii_v2":
        _uso_sonda("--sonda requiere --formato ascii_v2")
    try:
        ruta = Path(arg[arg.index("--sonda") + 1])
    except IndexError:
        _uso_sonda("--sonda requiere un archivo JSON")
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError as exc:
        _uso_sonda(f"--sonda: no se puede leer {ruta}. {exc}")

    def rechazar_constante(valor):
        raise ValueError(valor)

    try:
        datos = json.loads(texto, parse_constant=rechazar_constante)
    except ValueError as exc:
        _uso_sonda(f"--sonda: JSON invalido. {exc}")
    if not isinstance(datos, list) or len(datos) > 16:
        _uso_sonda("--sonda: hace falta una lista de 0 a 16 medidas")
    vistos = set()
    medidas = []
    for cruda in datos:
        if not isinstance(cruda, dict):
            _uso_sonda("--sonda: claves no admitidas")
        claves = set(cruda)
        base = {"id", "a", "b", "obligatoria"}
        extra = set()
        if "rendija_m" in claves:
            extra.add("rendija_m")
        if "rayos" in claves:
            extra.add("rayos")
        admitidas = base | extra
        if "esperado_m" in claves or "tolerancia_m" in claves:
            admitidas |= {"esperado_m", "tolerancia_m"}
        if claves != admitidas:
            _uso_sonda("--sonda: claves no admitidas")
        if "rayos" in cruda and "rendija_m" not in cruda:
            _uso_sonda("--sonda: rayos sin rendija")
        ident = cruda["id"]
        if not _id_roi(ident):
            _uso_sonda("--sonda: id invalido")
        if ident in vistos:
            _uso_sonda("--sonda: id repetido: " + ident)
        vistos.add(ident)
        if not isinstance(cruda["obligatoria"], bool):
            _uso_sonda("--sonda: obligatoria invalida")
        medida = {"id": ident, "obligatoria": cruda["obligatoria"], "a": _extremo_sonda(cruda["a"]),
                  "b": _extremo_sonda(cruda["b"])}
        if "esperado_m" in cruda:
            esperado = _numero_sonda(cruda["esperado_m"], "esperado_m invalido")
            tolerancia = _numero_sonda(cruda["tolerancia_m"], "tolerancia_m invalida")
            if esperado < 0.0 or tolerancia < 0.0:
                _uso_sonda("--sonda: esperado_m invalido" if esperado < 0.0 else "--sonda: tolerancia_m invalida")
            medida["esperado_m"] = esperado
            medida["tolerancia_m"] = tolerancia
        if "rendija_m" in cruda:
            ancho = _numero_sonda(cruda["rendija_m"], "rendija_m invalida")
            if ancho <= 0.0:
                _uso_sonda("--sonda: rendija_m invalida")
            medida["rendija_m"] = ancho
        if "rayos" in cruda:
            if type(cruda["rayos"]) is not int or cruda["rayos"] != RAYOS_CUARTOS:
                _uso_sonda("--sonda: rayos invalido")
            medida["rayos"] = RAYOS_CUARTOS
        medidas.append(medida)
    return medidas

SONDA = _cargar_sonda()

if MODELO.suffix.lower() == ".blend":
    bpy.ops.wm.open_mainfile(filepath=str(MODELO), load_ui=False)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext, ruta = MODELO.suffix.lower(), str(MODELO)
    importadores = {
        ".glb": lambda: bpy.ops.import_scene.gltf(filepath=ruta),
        ".gltf": lambda: bpy.ops.import_scene.gltf(filepath=ruta),
        ".fbx": lambda: bpy.ops.import_scene.fbx(filepath=ruta),
        ".obj": lambda: bpy.ops.wm.obj_import(filepath=ruta),
        ".stl": lambda: bpy.ops.wm.stl_import(filepath=ruta),
        ".ply": lambda: bpy.ops.wm.ply_import(filepath=ruta),
    }
    if ext not in importadores:
        raise SystemExit("formato no admitido: " + ext)
    importadores[ext]()
esc = bpy.context.scene
dg = bpy.context.evaluated_depsgraph_get()
# 1 unidad de escena = scale_length metros. Los rayos siguen en unidades de escena; solo se convierte lo publicado.
ESCALA_M = float(esc.unit_settings.scale_length)
if not (math.isfinite(ESCALA_M) and ESCALA_M > 0.0):
    if ROI is not None:
        _uso_roi("--roi: scale_length no valido")
    if SONDA is not None:
        _uso_sonda("--sonda: scale_length no valido")
    ESCALA_M = 1.0
NO = ("suelo", "floor", "ground", "plano", "plane", "estudio", "tarmac", "hormig", "marcaci", "asfalto", "pista")  # escenografía de las fichas, no es el modelo
visibles = [o for o in esc.objects if o.type == "MESH" and o.visible_get()]
# Condicion #3: nunca eliminar una pieza solida 3D solo por texto en su nombre (ej. IslaB_Base_Floor).
# Una malla se descarta como escenografia solo si es geometricamente plana/lamina O (con nombre de escenografia) es plana o mayor que 2.5x el modelo.
def _es_lamina_plana(o, tol_rel=0.02, tol_abs=0.005):
    mx = max(o.dimensions)
    mn = min(o.dimensions)
    return mx > 1e-6 and (mn < tol_rel * mx or mn < tol_abs)

no_planas = [o for o in visibles if not _es_lamina_plana(o, 0.01, 0.002)]
ext_base = 0.0
if no_planas:
    esq_b = [o.matrix_world @ Vector(c) for o in no_planas for c in o.bound_box]
    ext_base = max(max(c[i] for c in esq_b) - min(c[i] for c in esq_b) for i in range(3))

objs = []
for o in visibles:
    es_nom_esc = any(n in o.name.lower() for n in NO)
    mx, mn = max(o.dimensions), min(o.dimensions)
    plana_estricta = mx > 1e-6 and (mn < 0.01 * mx or mn < 0.002)
    plana_esc = mx > 1e-6 and (mn < 0.05 * mx or mn < 0.02)
    gigante = ext_base > 0 and mx > 3.0 * ext_base
    if es_nom_esc and (plana_esc or (ext_base > 0 and mx > 2.5 * ext_base)):
        continue
    if no_planas and plana_estricta and (gigante or mn < 0.002):
        continue
    objs.append(o)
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

VISTAS = {"frente": (0, 2, 1, 1), "trasera": (0, 2, 1, -1), "lado_derecho": (1, 2, 0, -1), "lado_izquierdo": (1, 2, 0, 1), "arriba": (0, 1, 2, -1)}
# ascii_v2 lanza también la vista desde abajo (+Z). El braille legado sigue con las cinco de VISTAS.
ASCII_VISTAS = {**VISTAS, "abajo": (0, 1, 2, 1)}

def _vista_degenerada(ancho_eje, alto_eje, W, H):
    """Paso 0: las filas caen en el mismo sitio y metros→celda no tiene inversa."""
    du = float(hi[ancho_eje]) - float(lo[ancho_eje])
    dv = float(hi[alto_eje]) - float(lo[alto_eje])
    return du == 0.0 or dv == 0.0 or du / W == 0.0 or dv / H == 0.0

def _roi_exigir_vistas():
    """Una ROI sobre una vista que no se lanza no llega a escribir profundidad."""
    if not ROI:
        return
    for direccion, (nombre, ancho, alto, prof, signo) in VISTA_DE_DIRECCION.items():
        if ASCII_VISTAS[nombre] != (ancho, alto, prof, signo):
            _uso_roi("--roi: mapa de vistas distinto del de ascii_v2")
    for ventana in ROI:
        direccion = ventana["direccion"]
        if direccion == OMITIR_DIRECCION:
            _uso_roi("--roi: direccion no lanzada: " + direccion)
        _nombre, ancho, alto, _prof, _signo = VISTA_DE_DIRECCION[direccion]
        if _vista_degenerada(ancho, alto, 32, 20):
            _uso_roi("--roi: direccion degenerada: " + direccion)

def _sonda_exigir_vistas():
    """Una pieza que no está, o una vista que no se lanza, no llega a escribir la corrida."""
    if not SONDA:
        return
    nombres = {o.name for o in objs}
    for medida in SONDA:
        for lado in ("a", "b"):
            extremo = medida[lado]
            objeto = extremo.get("objeto")
            if objeto is not None and objeto not in nombres:
                _uso_sonda("--sonda: pieza inexistente: " + objeto)
            vista = extremo["vista"]
            if vista.startswith("roi_"):
                continue
            if vista == OMITIR_DIRECCION:
                _uso_sonda("--sonda: direccion no lanzada: " + vista)
            _nombre, ancho, alto, _prof, _signo = VISTA_DE_DIRECCION[vista]
            if _vista_degenerada(ancho, alto, 32, 20):
                _uso_sonda("--sonda: direccion degenerada: " + vista)

# Antes del sonar y de los ecos: un --roi o una --sonda mal pedidos no palpan el modelo entero.
_roi_exigir_vistas()
_sonda_exigir_vistas()

# ---------- malla sana: aristas de más de dos caras, normales hacia dentro, caras que se cruzan dentro de una pieza
import bmesh
from mathutils.bvhtree import BVHTree
no_manifold = bordes = cruces = 0
invertidas = []
cobertura_omitida = []
bvhs_piezas = {}
muestras_piezas = {}
for o in objs:
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    me.transform(o.matrix_world)
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    caras_por_arista = [len(e.link_faces) for e in bm.edges]
    no_manifold += sum(1 for n in caras_por_arista if n > 2)
    abiertos = sum(1 for n in caras_por_arista if n == 1)
    bordes += abiertos
    tri = bm.calc_loop_triangles()
    if not abiertos and tri:  # pieza cerrada: su volumen con signo debe salir positivo
        vol = sum(t[0].vert.co.dot(t[1].vert.co.cross(t[2].vert.co)) for t in tri) / 6
        if vol < 0:
            invertidas.append(o.name)
    arbol = BVHTree.FromBMesh(bm)
    bvhs_piezas[o.name] = arbol
    v_coords = [v.co.copy() for v in bm.verts]
    pts_m = v_coords[::max(1, len(v_coords) // 24)]
    for f in list(bm.faces)[::max(1, len(bm.faces) // 12)]:
        pts_m.append(f.calc_center_median())
    muestras_piezas[o.name] = pts_m
    if len(bm.faces) <= 20000:
        for i, j in arbol.overlap(arbol):
            if i < j and not set(bm.faces[i].verts) & set(bm.faces[j].verts):  # vecinas que comparten vértice no cuentan
                cruces += 1
    else:
        cobertura_omitida.append({
            "pieza": o.name,
            "caras": len(bm.faces),
            "motivo": "supera_limite_20000_caras_autointerseccion",
        })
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
min_z_m = float(lo.z) if pts_bajos else None
dist_suelo_m = abs(min_z_m - SUELO_Z) if min_z_m is not None else None
TOL_SUELO = 0.025
apoyos = sum(1 for p in pts_bajos if abs(p.z - SUELO_Z) <= TOL_SUELO) if pts_bajos else 0
apoyo_ok = True if MODO_APOYO == "suspendido" else (apoyos > 0 and dist_suelo_m is not None and dist_suelo_m <= TOL_SUELO)

# Conectividad real por grafo BVH (detecta piezas sueltas Y grupos/islas desconectados)
TOL = 0.025
def toca_aabb(a, b):
    (alo, ahi), (blo, bhi) = a, b
    return all(alo[i] - TOL <= bhi[i] and blo[i] - TOL <= ahi[i] for i in range(3))

nombres = list(bbs)
if len(nombres) > 1:
    ady = {n: [] for n in nombres}
    for idx_i in range(len(nombres)):
        ni = nombres[idx_i]
        bi = bvhs_piezas[ni]
        ptsi = muestras_piezas[ni]
        for idx_j in range(idx_i + 1, len(nombres)):
            nj = nombres[idx_j]
            if not toca_aabb(bbs[ni], bbs[nj]):
                continue
            bj = bvhs_piezas[nj]
            tocado = bool(bi.overlap(bj))
            if not tocado:
                for p in ptsi:
                    _, _, _, d = bj.find_nearest(p, TOL)
                    if d is not None and d <= TOL:
                        tocado = True
                        break
            if not tocado:
                for p in muestras_piezas[nj]:
                    _, _, _, d = bi.find_nearest(p, TOL)
                    if d is not None and d <= TOL:
                        tocado = True
                        break
            if tocado:
                ady[ni].append(nj)
                ady[nj].append(ni)
    visit = set()
    componentes = []
    for n in nombres:
        if n in visit:
            continue
        q = deque([n])
        visit.add(n)
        comp = []
        while q:
            u = q.popleft()
            comp.append(u)
            for w in ady[u]:
                if w not in visit:
                    visit.add(w)
                    q.append(w)
        componentes.append(comp)
    componentes.sort(key=len, reverse=True)
    n_componentes = len(componentes)
    flotantes = [n for comp in componentes[1:] for n in comp]
else:
    n_componentes = len(nombres)
    flotantes = []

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

# ---------- ascii_v2: profundidad original, marco en metros y cobertura angular.
# braille_legado no entra aquí: el JSON de siempre no gana campos ni archivos.
def _repr_f(x):
    return repr(float(x))

def _eje_firmado(eje, signo):
    return ("+" if signo > 0 else "-") + "XYZ"[eje]

def _digito_prof(prof_m, cerca, lejos):
    """0 = lo más cercano, 9 = lo más lejano, en diez tramos lineales. El extremo lejano cae en 9."""
    span = lejos - cerca
    if span <= 1e-12:
        return 0
    t = (prof_m - cerca) / span
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return min(9, int(t * 10))

def _regla_columnas(W):
    linea = [" "] * W
    for i in range(0, W, 5):
        for k, ch in enumerate(str(i)):
            if i + k < W:
                linea[i + k] = ch
    return "".join(linea)

# La sonda no publica un FAIL medido cuando el float32 del rayo no da para 0,1 mm.
PRECISION_PERDIDA = False

def _ulp32(x):
    """Paso de un float32 a esta magnitud. math.ulp es de float64."""
    x = abs(float(x))
    if x < 2.0 ** -126:
        return 2.0 ** -149
    return 2.0 ** (math.floor(math.log2(x)) - 23)

def _radio_local(o):
    radio = 0.0
    for esquina in o.bound_box:
        for i in range(3):
            radio = max(radio, abs(float(esquina[i])))
    return radio

def _malla_gruesa(o):
    """El rayo vuelve al espacio local. Si ahí el ulp ya pasa el techo, la medida no vale."""
    return _ulp32(_radio_local(o)) * ESCALA_M > INCERTIDUMBRE_RAYO_M

def _puede_recentrar_malla(o):
    if o.modifiers or o.data.shape_keys or not o.data.vertices:
        return False
    return _malla_gruesa(o)

def _mundo_f64(mw, co):
    """Producto en float64. Vector es float32 y, en 2^20, se come el residuo."""
    x, y, z = float(co.x), float(co.y), float(co.z)
    return (
        float(mw[0][0]) * x + float(mw[0][1]) * y + float(mw[0][2]) * z + float(mw[0][3]),
        float(mw[1][0]) * x + float(mw[1][1]) * y + float(mw[1][2]) * z + float(mw[1][3]),
        float(mw[2][0]) * x + float(mw[2][1]) * y + float(mw[2][2]) * z + float(mw[2][3]),
    )

def _recentrar_malla(o, centro):
    """Pasa los vértices al mundo centrado. Restar el centro solo en la matriz
    deja la coordenada grande en la malla y el rayo, al volver al local, la recupera."""
    mw = o.matrix_world.copy()
    original = o.data
    temporal = None
    coords = None
    if original.users > 1:
        datos = original.copy()
        o.data = datos
        temporal = datos
    else:
        datos = original
        coords = [v.co.copy() for v in datos.vertices]
    radio = 0.0
    for v in datos.vertices:
        wx, wy, wz = _mundo_f64(mw, v.co)
        nx, ny, nz = wx - centro[0], wy - centro[1], wz - centro[2]
        v.co = (nx, ny, nz)
        radio = max(radio, abs(nx), abs(ny), abs(nz))
    datos.update()
    o.matrix_world = Matrix.Identity(4)
    return radio, ("malla", original, coords, mw, temporal)

def _acercar_al_origen():
    """Vector es float32: en 2^20 el paso se pierde al crear el rayo. Se resta el centro antes.
    Si la coordenada grande está escrita en los vértices, recentrar la matriz no alcanza:
    se reescriben en float64. Si aun así el ulp pasa el techo, la sonda queda en UNKNOWN."""
    global PRECISION_PERDIDA, dg
    centro = [(float(lo[i]) + float(hi[i])) * 0.5 for i in range(3)]
    copias = []
    peor = 0.0
    horneada = False
    for o in objs:
        if _puede_recentrar_malla(o):
            radio, copia = _recentrar_malla(o, centro)
            copias.append(copia)
            peor = max(peor, radio)
            horneada = True
        else:
            prev = tuple(float(o.matrix_world.translation[i]) for i in range(3))
            mw = o.matrix_world.copy()
            mw.translation = Vector((prev[0] - centro[0], prev[1] - centro[1], prev[2] - centro[2]))
            o.matrix_world = mw
            copias.append(("matriz", prev))
            peor = max(peor, _radio_local(o))
    for i in range(3):
        peor = max(peor, 0.5 * abs(float(hi[i]) - float(lo[i])) + 1.0)
    if horneada:
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
    else:
        dg.update()
    PRECISION_PERDIDA = _ulp32(peor) * ESCALA_M > INCERTIDUMBRE_RAYO_M
    return centro, copias

def _devolver_traslacion(copias):
    global dg
    horneada = False
    for o, copia in zip(objs, copias):
        if copia[0] == "matriz":
            mw = o.matrix_world.copy()
            mw.translation = Vector(copia[1])
            o.matrix_world = mw
            continue
        _original, coords, mw, temporal = copia[1], copia[2], copia[3], copia[4]
        horneada = True
        if temporal is not None:
            o.data = _original
            bpy.data.meshes.remove(temporal)
        else:
            datos = o.data
            for v, co in zip(datos.vertices, coords):
                v.co = co
            datos.update()
        o.matrix_world = mw
    if horneada:
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
    else:
        dg.update()

def _reutilizar_centro(valor, a_lo, a_hi, n, desde_hi):
    """Si el centro cae en una celda global, usa esa expresión. Dos float64
    a un ulp de distancia, al pasar a Vector, salen en floats de 32 bits distintos."""
    paso = (a_hi - a_lo) / n
    if paso == 0.0 or not math.isfinite(paso):
        return valor
    g = ((a_hi - valor) / paso - 0.5) if desde_hi else ((valor - a_lo) / paso - 0.5)
    if not math.isfinite(g):
        return valor
    gi = int(round(g))
    if not (0 <= gi < n):
        return valor
    candidato = (a_hi - (gi + 0.5) * paso) if desde_hi else (a_lo + (gi + 0.5) * paso)
    if candidato == valor:
        return valor
    tol = 256.0 * math.ulp(max(abs(valor), abs(candidato), 1.0))
    if abs(valor - candidato) <= tol:
        return candidato
    return valor

def _mismo_origen_global(ancho_eje, alto_eje, u, v):
    a0, a1 = float(lo[ancho_eje]), float(hi[ancho_eje])
    b0, b1 = float(lo[alto_eje]), float(hi[alto_eje])
    return (
        _reutilizar_centro(u, a0, a1, 32, False),
        _reutilizar_centro(v, b0, b1, 20, True),
    )

def _eco_preciso(ancho_eje, alto_eje, prof_eje, signo, W, H, centro, ventana=None):
    """Un rayo por celda. prof_m es la distancia desde el plano de emisión hasta el impacto.
    ventana, si viene, es (u0, u1, v0, v1) en unidades de escena: recorta la imagen, no el plano."""
    if ventana is None:
        a0, a1 = float(lo[ancho_eje]), float(hi[ancho_eje])
        b0, b1 = float(lo[alto_eje]), float(hi[alto_eje])
    else:
        a0, a1, b0, b1 = ventana
    paso_u = (a1 - a0) / W
    paso_v = (b1 - b0) / H
    plano = (float(lo[prof_eje]) - 1.0) if signo > 0 else (float(hi[prof_eje]) + 1.0)
    largo = float(dim[prof_eje]) + 2.0
    u = [0.0, 0.0, 0.0]
    v = [0.0, 0.0, 0.0]
    prof = [0.0, 0.0, 0.0]
    u[ancho_eje] = 1.0
    v[alto_eje] = -1.0
    prof[prof_eje] = float(signo)
    origen = [0.0, 0.0, 0.0]
    origen[ancho_eje] = a0 + 0.5 * paso_u
    origen[alto_eje] = b1 - 0.5 * paso_v
    origen[prof_eje] = plano
    cerca, lejos = 1.0, 1.0 + float(dim[prof_eje])
    celdas = []
    for j in range(H):
        fila = []
        for i in range(W):
            # El origen publicado sigue en el mundo. El rayo, en float64, ya sin el centro.
            # Un centro que coincide con la global reutiliza su expresión, no una a un ulp.
            cu = a0 + (i + 0.5) * paso_u
            cv = b1 - (j + 0.5) * paso_v
            cu, cv = _mismo_origen_global(ancho_eje, alto_eje, cu, cv)
            coords = [0.0, 0.0, 0.0]
            coords[ancho_eje] = cu - centro[ancho_eje]
            coords[alto_eje] = cv - centro[alto_eje]
            coords[prof_eje] = plano - centro[prof_eje]
            o = Vector(coords)
            d = Vector()
            d[prof_eje] = signo
            golpe = esc.ray_cast(dg, o, d, distance=largo)
            if golpe[0]:
                loc = golpe[1]
                plano_rel = plano - centro[prof_eje]
                prof_u = (loc[prof_eje] - plano_rel) if signo > 0 else (plano_rel - loc[prof_eje])
                mundo = [(float(loc[k]) + centro[k]) * ESCALA_M for k in range(3)]
                obj = golpe[4] if len(golpe) > 4 else None
                fila.append({
                    "prof_m": _repr_f(prof_u * ESCALA_M),
                    "impacto_m": [_repr_f(c) for c in mundo],
                    "objeto": obj.name if obj is not None else None,
                })
            else:
                fila.append({"prof_m": None, "impacto_m": None, "objeto": None})
        celdas.append(fila)
    origen_m = [c * ESCALA_M for c in origen]
    paso_u_m, paso_v_m = paso_u * ESCALA_M, paso_v * ESCALA_M
    cerca_m, lejos_m = cerca * ESCALA_M, lejos * ESCALA_M
    return {
        "marco": {
            "origen_m": [_repr_f(c) for c in origen_m], "u": [_repr_f(c) for c in u],
            "v": [_repr_f(c) for c in v], "prof": [_repr_f(c) for c in prof], "unidad": "m",
        },
        "paso_u_m": _repr_f(paso_u_m), "paso_v_m": _repr_f(paso_v_m),
        "rango_profundidad_m": [_repr_f(cerca_m), _repr_f(lejos_m)],
        "celdas": celdas, "origen": origen_m, "u": u, "v": v, "prof": prof,
        "paso_u": paso_u_m, "paso_v": paso_v_m, "cerca": cerca_m, "lejos": lejos_m,
    }

def _linea_rejilla(fila, cerca, lejos):
    salida = []
    for celda in fila:
        if celda["prof_m"] is None:
            salida.append(".")
        else:
            salida.append(str(_digito_prof(float(celda["prof_m"]), cerca, lejos)))
    return "".join(salida)

def _anomalias(vistas_datos):
    """Como mucho 10 líneas en todo el texto: hueco, brecha, asimetría o pico, con celda y metros."""
    candidatos = []
    for nombre, datos in vistas_datos:
        celdas = datos["celdas"]
        H, W = len(celdas), len(celdas[0])
        span = max(datos["lejos"] - datos["cerca"], 1e-9)

        def prof_de(i, j):
            p = celdas[j][i]["prof_m"]
            return None if p is None else float(p)

        def centro(i, j):
            return [datos["origen"][k] + i * datos["paso_u"] * datos["u"][k] + j * datos["paso_v"] * datos["v"][k] for k in range(3)]

        for j in range(H):
            ocupadas = [i for i in range(W) if prof_de(i, j) is not None]
            if len(ocupadas) < 2:
                continue
            i = ocupadas[0] + 1
            while i < ocupadas[-1]:
                if prof_de(i, j) is None:
                    a = i
                    while i < ocupadas[-1] and prof_de(i, j) is None:
                        i += 1
                    medio = (a + i - 1) // 2
                    candidatos.append((float(i - a), "hueco", nombre, medio, j, centro(medio, j), None))
                else:
                    i += 1
        for j in range(H):
            for i in range(W):
                p = prof_de(i, j)
                if p is None:
                    continue
                for dj, di in ((0, 1), (1, 0)):
                    jj, ii = j + dj, i + di
                    if jj >= H or ii >= W:
                        continue
                    q = prof_de(ii, jj)
                    if q is not None and abs(p - q) > 0.25 * span:
                        candidatos.append((abs(p - q) / span, "brecha", nombre, i, j, centro(i, j), p))
        for j in range(H):
            for i in range(W // 2):
                p, q = prof_de(i, j), prof_de(W - 1 - i, j)
                if (p is None) != (q is None):
                    lado = i if p is not None else W - 1 - i
                    candidatos.append((1.0, "asimetria", nombre, lado, j, centro(lado, j), p if p is not None else q))
                elif p is not None and abs(p - q) > 0.15 * span:
                    lado = i if p <= q else W - 1 - i
                    candidatos.append((abs(p - q) / span, "asimetria", nombre, lado, j, centro(lado, j), min(p, q)))
        for j in range(1, H - 1):
            for i in range(1, W - 1):
                p = prof_de(i, j)
                if p is None:
                    continue
                vec = [prof_de(i + di, j + dj) for dj in (-1, 0, 1) for di in (-1, 0, 1) if di or dj]
                vec = [q for q in vec if q is not None]
                if len(vec) >= 3:
                    base = sum(vec) / len(vec)
                    if base - p > 0.20 * span:
                        candidatos.append(((base - p) / span, "pico", nombre, i, j, centro(i, j), p))
    candidatos.sort(key=lambda t: -t[0])
    vistos, lineas = set(), []
    for _peso, tipo, nombre, i, j, punto, prof in candidatos:
        clave = (tipo, nombre, i, j)
        if clave in vistos:
            continue
        vistos.add(clave)
        prof_txt = "null" if prof is None else _repr_f(prof)
        punto_txt = ",".join(_repr_f(x) for x in punto)
        lineas.append(f"anomalia tipo={tipo} vista={nombre} celda={i},{j} centro_m={punto_txt} prof_m={prof_txt}")
        if len(lineas) == 10:
            break
    return lineas

# Varios puntos por polígono: el centro de un cuadrilátero cae en el hueco de una U o en la
# abertura entre dos pantallas y clasifica toda el área al revés. Cinco por lado mete una
# muestra en la abertura central de un quinto (el contraste ocluida_parcial).
MUESTRAS_LADO = 5
UMBRAL_OCLUSION = 0.001  # unidades de escena; al publicar pasa a metros con el resto

def _puntos_poligono(coords, normal):
    """Centros de una rejilla 5×5 que caen dentro del polígono. Un hueco (la U) no se muestrea."""
    if len(coords) < 3:
        return list(coords)
    n = Vector(normal)
    if n.length <= 1e-12:
        return list(coords)
    n.normalize()
    eje = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    tangente = eje.cross(n).normalized()
    bitangente = n.cross(tangente)
    origen = coords[0]
    planos = [((c - origen).dot(tangente), (c - origen).dot(bitangente)) for c in coords]
    xs, ys = [p[0] for p in planos], [p[1] for p in planos]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    dx, dy = maxx - minx, maxy - miny
    if dx <= 1e-12 or dy <= 1e-12:
        return list(coords)

    def dentro(x, y):
        cruza = False
        j = len(planos) - 1
        for i, (xi, yi) in enumerate(planos):
            xj, yj = planos[j]
            if (yi > y) != (yj > y):
                if x < xi + (xj - xi) * (y - yi) / (yj - yi):
                    cruza = not cruza
            j = i
        return cruza

    puntos = []
    for j in range(MUESTRAS_LADO):
        y = miny + (j + 0.5) * dy / MUESTRAS_LADO
        for i in range(MUESTRAS_LADO):
            x = minx + (i + 0.5) * dx / MUESTRAS_LADO
            if dentro(x, y):
                puntos.append(origen + tangente * x + bitangente * y)
    return puntos or list(coords)

TOL_CAJA_M = 0.001  # holgura del tramo de la ROI, en metros, a cualquier escala

def _dentro_intervalo(x, a, b):
    """Holgura en coordenadas del rectángulo. 1e-9·|x| en 2^20 ya pasa de 1 mm
    y mete dentro un extremo que está 0,5 mm fuera. Aquí el residuo se compara
    con el redondeo del ancho y con unos ulp de la resta, no con la coordenada absoluta."""
    lo_i, hi_i = (a, b) if a <= b else (b, a)
    ancho = hi_i - lo_i
    t = x - lo_i
    referencia = max(ancho, abs(t), abs(x - hi_i), 1e-12)
    eps = 64.0 * math.ulp(referencia)
    eps += 64.0 * math.ulp(max(abs(lo_i), abs(hi_i), abs(x), 1.0))
    return -eps <= t <= ancho + eps

def _marcas_cada_5(n):
    return ",".join(str(i) for i in range(0, n, 5))

def _publicar_rois(centro, indice, bloques):
    """Mismo plano, mismos u, v y prof que la global. La caja solo recorta la imagen y el tramo."""
    if not ROI:
        return []
    coberturas = []
    for ventana in ROI:
        direccion = ventana["direccion"]
        _nombre, ancho, alto, prof_eje, signo = VISTA_DE_DIRECCION[direccion]
        W, H = ventana["rejilla"]
        caja = ventana["caja_m"]
        su0, su1 = caja[0][ancho] / ESCALA_M, caja[1][ancho] / ESCALA_M
        sv0, sv1 = caja[0][alto] / ESCALA_M, caja[1][alto] / ESCALA_M
        sp0, sp1 = caja[0][prof_eje] / ESCALA_M, caja[1][prof_eje] / ESCALA_M
        datos = _eco_preciso(ancho, alto, prof_eje, signo, W, H, centro, (su0, su1, sv0, sv1))
        a0, a1 = float(lo[ancho]), float(hi[ancho])
        b0, b1 = float(lo[alto]), float(hi[alto])
        paso_gu, paso_gv = (a1 - a0) / 32, (b1 - b0) / 20
        paso_ru, paso_rv = (su1 - su0) / W, (sv1 - sv0) / H
        i0 = ((su0 + 0.5 * paso_ru) - (a0 + 0.5 * paso_gu)) / paso_gu
        j0 = ((b1 - 0.5 * paso_gv) - (sv1 - 0.5 * paso_rv)) / paso_gv
        ki, kj = paso_ru / paso_gu, paso_rv / paso_gv
        i1, j1 = i0 + (W - 1) * ki, j0 + (H - 1) * kj
        cols = [i for i in range(32) if _dentro_intervalo(a0 + (i + 0.5) * paso_gu, su0, su1)]
        filas = [j for j in range(20) if _dentro_intervalo(b1 - (j + 0.5) * paso_gv, sv0, sv1)]
        solape = "ninguna" if not cols or not filas else f"{cols[0]}..{cols[-1]},{filas[0]}..{filas[-1]}"
        plano = (float(lo[prof_eje]) - 1.0) if signo > 0 else (float(hi[prof_eje]) + 1.0)

        def prof_de(p, plano=plano, signo=signo):
            return ((p - plano) if signo > 0 else (plano - p)) * ESCALA_M

        t0, t1 = sorted((prof_de(sp0), prof_de(sp1)))
        sin = ocl = fuera = 0
        for fila in datos["celdas"]:
            for celda in fila:
                bruto = celda["prof_m"]
                if bruto is None:
                    sin += 1
                    fuera += 1
                elif float(bruto) < t0 - TOL_CAJA_M:
                    ocl += 1
                elif float(bruto) > t1 + TOL_CAJA_M:
                    fuera += 1
        total = W * H
        cobertura = {
            "id": ventana["id"], "celdas_sin_impacto": sin, "celdas_ocluida": ocl, "celdas_fuera": fuera,
            "ocluida_fraccion": round(ocl / total, 6), "fuera_del_modelo_fraccion": round(fuera / total, 6),
        }
        coberturas.append(cobertura)
        a_global = {"i0": _repr_f(i0), "j0": _repr_f(j0), "ki": _repr_f(ki), "kj": _repr_f(kj)}
        cuerpo = {
            "vista": "roi_" + ventana["id"], "unidad": "m", "marco": datos["marco"],
            "paso_u_m": datos["paso_u_m"], "paso_v_m": datos["paso_v_m"],
            "rango_profundidad_m": datos["rango_profundidad_m"],
            "cuantizacion": "0=mas_cercano,9=mas_lejano,lineal,.=sin_impacto",
            "a_global": a_global,
            "caja_m": [[_repr_f(c) for c in esquina] for esquina in caja],
            "rejilla": [W, H],
            "tramo_prof_m": [_repr_f(t0), _repr_f(t1)],
            "tol_caja_m": _repr_f(TOL_CAJA_M),
            "celdas_sin_impacto": sin, "celdas_ocluida": ocl, "celdas_fuera": fuera,
            "ocluida_fraccion": cobertura["ocluida_fraccion"],
            "fuera_del_modelo_fraccion": cobertura["fuera_del_modelo_fraccion"],
            "celdas": datos["celdas"],
        }
        destino = SALIDA.parent / f"profundidad_roi_{ventana['id']}.json"
        destino.write_text(json.dumps(cuerpo, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        huella = hashlib.sha256(destino.read_bytes()).hexdigest()
        indice["roi_" + ventana["id"]] = {"archivo": destino.name, "sha256": huella}
        ancho_fila = max(2, len(str(H - 1)))
        bloques.append("\n".join([
            f"vista=roi_{ventana['id']}",
            f"direccion_rayo={direccion}",
            f"derecha_columnas={_eje_firmado(ancho, 1)}",
            f"abajo_filas={_eje_firmado(alto, -1)}",
            "centro_celda_0_0_m=" + ",".join(datos["marco"]["origen_m"]),
            f"paso_u_m={datos['paso_u_m']}",
            f"paso_v_m={datos['paso_v_m']}",
            "rango_profundidad_m=" + ",".join(datos["rango_profundidad_m"]),
            "cuantizacion=0 mas cercano, 9 mas lejano, lineal, . sin impacto",
            "nota=centro(i,j)=origen+i*paso_u*u+j*paso_v*v; prof_m desde ese plano a lo largo de prof",
            f"archivo_profundidad={destino.name}",
            f"sha256={huella}",
            f"rejilla={W}x{H}",
            "a_global=" + ",".join(f"{clave}={a_global[clave]}" for clave in ("i0", "j0", "ki", "kj")),
            f"celdas_globales={_repr_f(i0)}..{_repr_f(i1)},{_repr_f(j0)}..{_repr_f(j1)}",
            f"solape_global={solape}",
            f"filas_cada_5={_marcas_cada_5(H)}",
            f"columnas_cada_5={_marcas_cada_5(W)}",
            "   " + _regla_columnas(W),
            * [f"{j:0{ancho_fila}d}|" + _linea_rejilla(fila, datos["cerca"], datos["lejos"])
               for j, fila in enumerate(datos["celdas"])],
        ]))
    return coberturas

def _marco_sonda(vista):
    """Rectángulo de la vista, en unidades de escena, y la holgura del extremo."""
    if vista.startswith("roi_"):
        ventana = next(v for v in ROI if v["id"] == vista[4:])
        direccion = ventana["direccion"]
        _nombre, ancho, alto, prof_eje, signo = VISTA_DE_DIRECCION[direccion]
        caja = ventana["caja_m"]
        a0, a1 = caja[0][ancho] / ESCALA_M, caja[1][ancho] / ESCALA_M
        b0, b1 = caja[0][alto] / ESCALA_M, caja[1][alto] / ESCALA_M
        W, H = ventana["rejilla"]
    else:
        _nombre, ancho, alto, prof_eje, signo = VISTA_DE_DIRECCION[vista]
        a0, a1 = float(lo[ancho]), float(hi[ancho])
        b0, b1 = float(lo[alto]), float(hi[alto])
        W, H = 32, 20
    paso_u = (a1 - a0) / W
    paso_v = (b1 - b0) / H
    tol = max(0.001, 0.5 * max(abs(paso_u), abs(paso_v)) * ESCALA_M)
    return {
        "ancho": ancho, "alto": alto, "prof": prof_eje, "signo": signo,
        "a0": a0, "a1": a1, "b0": b0, "b1": b1, "W": W, "H": H,
        "paso_u": paso_u, "paso_v": paso_v, "tol": tol,
    }

def _plano_sonda(prof_eje, signo):
    return (float(lo[prof_eje]) - 1.0) if signo > 0 else (float(hi[prof_eje]) + 1.0)

def _impacto_sonda(marco, centro, u, v):
    """El mismo rayo que _eco_preciso: plano de emisión, largo y centro restado."""
    ancho, alto, prof_eje, signo = marco["ancho"], marco["alto"], marco["prof"], marco["signo"]
    plano = _plano_sonda(prof_eje, signo)
    largo = float(dim[prof_eje]) + 2.0
    u, v = _mismo_origen_global(ancho, alto, u, v)
    coords = [0.0, 0.0, 0.0]
    coords[ancho] = u - centro[ancho]
    coords[alto] = v - centro[alto]
    coords[prof_eje] = plano - centro[prof_eje]
    direccion = Vector()
    direccion[prof_eje] = signo
    golpe = esc.ray_cast(dg, Vector(coords), direccion, distance=largo)
    if not golpe[0]:
        return None
    loc = golpe[1]
    plano_rel = plano - centro[prof_eje]
    prof_u = (loc[prof_eje] - plano_rel) if signo > 0 else (plano_rel - loc[prof_eje])
    mundo = [(float(loc[k]) + centro[k]) * ESCALA_M for k in range(3)]
    obj = golpe[4] if len(golpe) > 4 else None
    normal = golpe[2]
    return {
        "prof_m": prof_u * ESCALA_M,
        "impacto_m": mundo,
        "objeto": obj.name if obj is not None else None,
        "normal": [float(normal[k]) for k in range(3)],
    }

def _normal_hacia_el_rayo(normal, prof_eje, signo):
    """La normal que mira al rayo: theta 0 es de frente."""
    n = [float(normal[k]) for k in range(3)]
    if n[prof_eje] * -float(signo) < 0.0:
        n = [-c for c in n]
    return n

def _theta_rad(normal, prof_eje, signo):
    n = _normal_hacia_el_rayo(normal, prof_eje, signo)
    nn = math.sqrt(sum(c * c for c in n))
    if nn == 0.0 or not math.isfinite(nn):
        return None
    cos_t = n[prof_eje] * -float(signo) / nn
    return math.acos(max(-1.0, min(1.0, cos_t)))

def _inclinacion_m(marco, normal):
    """None si theta <= 45°. Si no, (theta, metros): (paso/2)*tan(theta) en el eje de la pendiente."""
    theta = _theta_rad(normal, marco["prof"], marco["signo"])
    if theta is None or theta <= CORTE_THETA_RAD:
        return None
    n = _normal_hacia_el_rayo(normal, marco["prof"], marco["signo"])
    nn = math.sqrt(sum(c * c for c in n))
    cos_t = math.cos(theta)
    if nn == 0.0 or cos_t <= 1e-12:
        return theta, math.inf
    paso_u = abs(marco["paso_u"]) * ESCALA_M
    paso_v = abs(marco["paso_v"]) * ESCALA_M
    incl = (abs(n[marco["ancho"]]) * paso_u + abs(n[marco["alto"]]) * paso_v) / (2.0 * nn * cos_t)
    return theta, incl

def _anotar_inclinacion(cuerpo, marco, hit):
    dato = _inclinacion_m(marco, hit["normal"])
    if dato is None:
        return
    theta, incl = dato
    cuerpo["theta_grados"] = _repr_f(math.degrees(theta))
    cuerpo["prof_m"] = _repr_f(hit["prof_m"])
    cuerpo["incertidumbre_inclinacion_m"] = None if not math.isfinite(incl) else _repr_f(incl)

def _publicar_extremo(estado, tol, hit=None, desvio=None, tapa=None):
    cuerpo = {
        "estado": estado,
        "impacto_m": None if hit is None else [_repr_f(c) for c in hit["impacto_m"]],
        "objeto": None if hit is None else hit["objeto"],
        "desvio_m": None if desvio is None else _repr_f(desvio),
        "tol_extremo_m": _repr_f(tol),
    }
    if tapa is not None:
        cuerpo["tapa_objeto"] = tapa[0]
        cuerpo["tapa_a_m"] = _repr_f(tapa[1])
    return cuerpo

def _fin_extremo(estado, marco, tol, aporte, hit=None, desvio=None, tapa=None):
    cuerpo = _publicar_extremo(estado, tol, hit, desvio, tapa)
    if hit is not None:
        _anotar_inclinacion(cuerpo, marco, hit)
    return cuerpo, aporte

def _medir_extremo(pedido, centro):
    """Devuelve el extremo publicado y el aporte a la incertidumbre. Una celda aporta 0."""
    marco = _marco_sonda(pedido["vista"])
    tol = marco["tol"]
    aporte = 0.0 if "celda" in pedido else tol
    if "celda" in pedido:
        i, j = pedido["celda"]
        if not (0 <= i < marco["W"] and 0 <= j < marco["H"]):
            return _fin_extremo("fuera_de_marco", marco, tol, aporte)
        u = marco["a0"] + (i + 0.5) * marco["paso_u"]
        v = marco["b1"] - (j + 0.5) * marco["paso_v"]
        hit = _impacto_sonda(marco, centro, u, v)
        if hit is None:
            return _fin_extremo("sin_superficie", marco, tol, aporte)
        if pedido.get("objeto") and hit["objeto"] != pedido["objeto"]:
            return _fin_extremo("ocluido", marco, tol, aporte, hit, tapa=(hit["objeto"], 0.0))
        return _fin_extremo("visible", marco, tol, aporte, hit)
    p = [c / ESCALA_M for c in pedido["punto_m"]]
    u, v = p[marco["ancho"]], p[marco["alto"]]
    if not (_dentro_intervalo(u, marco["a0"], marco["a1"]) and _dentro_intervalo(v, marco["b0"], marco["b1"])):
        return _fin_extremo("fuera_de_marco", marco, tol, aporte)
    hit = _impacto_sonda(marco, centro, u, v)
    if hit is None:
        return _fin_extremo("sin_superficie", marco, tol, aporte)
    plano = _plano_sonda(marco["prof"], marco["signo"])
    prof_punto = ((p[marco["prof"]] - plano) if marco["signo"] > 0 else (plano - p[marco["prof"]])) * ESCALA_M
    desvio = hit["prof_m"] - prof_punto
    if desvio < -tol:
        return _fin_extremo("ocluido", marco, tol, aporte, hit, desvio, (hit["objeto"], -desvio))
    if desvio > tol:
        return _fin_extremo("sin_superficie", marco, tol, aporte, hit, desvio)
    if pedido.get("objeto") and hit["objeto"] != pedido["objeto"]:
        return _fin_extremo("ocluido", marco, tol, aporte, hit, desvio, (hit["objeto"], 0.0))
    return _fin_extremo("visible", marco, tol, aporte, hit, desvio)

def _aporte_inclinacion(extremo):
    if "incertidumbre_inclinacion_m" not in extremo:
        return 0.0
    valor = extremo["incertidumbre_inclinacion_m"]
    return math.inf if valor is None else float(valor)

def _paso_rendija_m(marco, medida):
    """Paso de la celda en el eje en que se abre la rendija, en metros."""
    pa, pb = medida["a"].get("punto_m"), medida["b"].get("punto_m")
    if pa and pb:
        delta = [abs(float(pb[k]) - float(pa[k])) for k in range(3)]
        eje = max(range(3), key=lambda k: delta[k])
        if eje == marco["ancho"]:
            return abs(marco["paso_u"]) * ESCALA_M
        if eje == marco["alto"]:
            return abs(marco["paso_v"]) * ESCALA_M
    return max(abs(marco["paso_u"]), abs(marco["paso_v"])) * ESCALA_M

def _celda_de_rendija(marco, medida):
    if "celda" in medida["a"]:
        return medida["a"]["celda"][0], medida["a"]["celda"][1]
    pa, pb = medida["a"]["punto_m"], medida["b"]["punto_m"]
    medio = [(float(pa[k]) + float(pb[k])) * 0.5 / ESCALA_M for k in range(3)]
    u, v = medio[marco["ancho"]], medio[marco["alto"]]
    i = math.floor((u - marco["a0"]) / marco["paso_u"]) if marco["paso_u"] else 0
    j = math.floor((marco["b1"] - v) / marco["paso_v"]) if marco["paso_v"] else 0
    return min(max(int(i), 0), marco["W"] - 1), min(max(int(j), 0), marco["H"] - 1)

def _cuartos_ven_hueco(marco, centro, i, j):
    """Cuatro rayos, uno en cada cuarto de la celda. Un hueco es un fallo o un salto mayor que el paso."""
    hits = []
    for qu in (0.25, 0.75):
        for qv in (0.25, 0.75):
            u = marco["a0"] + (i + qu) * marco["paso_u"]
            v = marco["b1"] - (j + qv) * marco["paso_v"]
            hits.append(_impacto_sonda(marco, centro, u, v))
    profs = [h["prof_m"] for h in hits if h is not None]
    if not profs:
        return False
    frente = min(profs)
    paso = max(abs(marco["paso_u"]), abs(marco["paso_v"])) * ESCALA_M
    hay_frente = any(h is not None and h["prof_m"] - frente <= INCERTIDUMBRE_RAYO_M for h in hits)
    hay_hueco = any(h is None or h["prof_m"] - frente > paso for h in hits)
    return hay_frente and hay_hueco

def _motivo_rendija(medida, centro):
    """None si la rendija pedida cabe en la resolución de la medida."""
    if "rendija_m" not in medida:
        return None
    marco = _marco_sonda(medida["a"]["vista"])
    paso = _paso_rendija_m(marco, medida)
    con_cuartos = medida.get("rayos") == RAYOS_CUARTOS
    limite = paso / RAYOS_CUARTOS if con_cuartos else paso
    if not con_cuartos:
        return None if medida["rendija_m"] >= limite else "rendija_menor_que_celda"
    i, j = _celda_de_rendija(marco, medida)
    if medida["rendija_m"] < limite or not _cuartos_ven_hueco(marco, centro, i, j):
        return "rendija_menor_que_celda"
    return None

def _cola_theta(extremo):
    if "theta_grados" not in extremo:
        return ""
    return " theta_grados=" + extremo["theta_grados"]

def _publicar_sondas(centro):
    """Medidas en ascii_v2.sondas. Un extremo que no se ve es UNKNOWN, nunca FAIL."""
    if not SONDA:
        return [], [], []
    entradas, hallazgos, lineas = [], [], []

    def avisar(categoria, motivo, evidencia):
        if not (medida["obligatoria"] or "esperado_m" in medida):
            return
        hallazgos.append({
            "id": "tacto:sonda_" + medida["id"],
            "obligatorio": medida["obligatoria"],
            "estado": "UNKNOWN", "severidad": "WARNING",
            "categoria": categoria, "motivo_unknown": motivo,
            "medida": None, "unidad": None, "limite": None,
            "fuente": "tacto_blender", "cobertura": "parcial",
            "evidencia": evidencia,
        })

    for medida in SONDA:
        a, aporte_a = _medir_extremo(medida["a"], centro)
        b, aporte_b = _medir_extremo(medida["b"], centro)
        incl_a, incl_b = _aporte_inclinacion(a), _aporte_inclinacion(b)
        inclinacion = incl_a + incl_b
        finita = math.isfinite(inclinacion)
        incertidumbre = aporte_a + aporte_b + INCERTIDUMBRE_RAYO_M + (inclinacion if finita else 0.0)
        entrada = {
            "id": medida["id"], "a": a, "b": b,
            "incertidumbre_m": _repr_f(incertidumbre) if finita else None,
        }
        if medida.get("rayos") == RAYOS_CUARTOS:
            entrada["rayos"] = RAYOS_CUARTOS
        texto_inc = "null" if entrada["incertidumbre_m"] is None else entrada["incertidumbre_m"]
        motivo_rendija = _motivo_rendija(medida, centro)
        ambos = a["estado"] == "visible" and b["estado"] == "visible"
        if motivo_rendija:
            entrada["estado"] = "UNKNOWN"
            entrada["motivo"] = motivo_rendija
            extra = f"motivo={motivo_rendija} incertidumbre_m={texto_inc}"
            avisar("sonda_rendija", motivo_rendija, {
                "motivo": motivo_rendija, "incertidumbre_m": entrada["incertidumbre_m"],
                "rendija_m": _repr_f(medida["rendija_m"]),
            })
        elif ambos and PRECISION_PERDIDA:
            motivo = "precision_coordenadas"
            entrada["estado"] = "UNKNOWN"
            entrada["motivo"] = motivo
            extra = f"motivo={motivo} incertidumbre_m={texto_inc}"
            avisar("sonda_precision", motivo, {"motivo": motivo, "incertidumbre_m": entrada["incertidumbre_m"]})
        elif ambos and (not finita or (
                inclinacion > 0.0 and "tolerancia_m" in medida and incertidumbre > medida["tolerancia_m"])):
            motivo = "incertidumbre_mayor_que_tolerancia"
            entrada["estado"] = "UNKNOWN"
            entrada["motivo"] = motivo
            extra = f"motivo={motivo} incertidumbre_m={texto_inc}"
            avisar("sonda_inclinacion", motivo, {
                "motivo": motivo, "incertidumbre_m": entrada["incertidumbre_m"],
                "theta_a_grados": a.get("theta_grados"), "theta_b_grados": b.get("theta_grados"),
            })
        elif ambos:
            pa = [float(c) for c in a["impacto_m"]]
            pb = [float(c) for c in b["impacto_m"]]
            delta = [pb[k] - pa[k] for k in range(3)]
            distancia = math.sqrt(sum(d * d for d in delta))
            entrada["estado"] = "medida"
            entrada["distancia_m"] = _repr_f(distancia)
            entrada["delta_m"] = [_repr_f(d) for d in delta]
            extra = (f"distancia_m={entrada['distancia_m']} delta_m={','.join(entrada['delta_m'])} "
                     f"incertidumbre_m={texto_inc}")
            if "esperado_m" in medida:
                esperado, tolerancia = medida["esperado_m"], medida["tolerancia_m"]
                falla = abs(distancia - esperado) > tolerancia + incertidumbre
                evidencia = {
                    "distancia_m": entrada["distancia_m"],
                    "delta_m": entrada["delta_m"],
                    "tolerancia_m": _repr_f(tolerancia),
                    "incertidumbre_m": entrada["incertidumbre_m"],
                }
                if inclinacion > 0.0:
                    evidencia["incertidumbre_inclinacion_m"] = _repr_f(inclinacion)
                    evidencia["theta_a_grados"] = a.get("theta_grados")
                    evidencia["theta_b_grados"] = b.get("theta_grados")
                hallazgos.append({
                    "id": "tacto:sonda_" + medida["id"],
                    "obligatorio": medida["obligatoria"],
                    "estado": "FAIL" if falla else "PASS",
                    "severidad": "CRITICAL" if falla else "INFO",
                    "categoria": "sonda_distancia",
                    "medida": distancia, "unidad": "m", "limite": esperado,
                    "fuente": "tacto_blender", "cobertura": "completa",
                    "evidencia": evidencia,
                })
        else:
            motivo = f"a={a['estado']};b={b['estado']}"
            entrada["estado"] = "UNKNOWN"
            entrada["motivo"] = motivo
            extra = f"motivo={motivo} incertidumbre_m={texto_inc}"
            if medida["obligatoria"]:
                hallazgos.append({
                    "id": "tacto:sonda_" + medida["id"],
                    "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
                    "categoria": "sonda_extremo_no_visible", "motivo_unknown": motivo,
                    "medida": None, "unidad": None, "limite": None,
                    "fuente": "tacto_blender", "cobertura": "parcial",
                    "evidencia": {"motivo": motivo, "incertidumbre_m": entrada["incertidumbre_m"]},
                })
        entradas.append(entrada)
        lineas.append(
            f"sonda id={medida['id']} estado={entrada['estado']} a={a['estado']} b={b['estado']} {extra}"
            f"{_cola_theta(a)}{_cola_theta(b)}"
        )
    return entradas, hallazgos, lineas

def construir_ascii_v2():
    """Escribe profundidad_<vista>.json y el texto del agente. Devuelve la cobertura para el JSON."""
    centro, previas = _acercar_al_origen()
    try:
        return _construir_ascii_v2(centro)
    finally:
        _devolver_traslacion(previas)

def _construir_ascii_v2(centro):
    direcciones = (("+X", 0, 1), ("-X", 0, -1), ("+Y", 1, 1), ("-Y", 1, -1), ("+Z", 2, 1), ("-Z", 2, -1))
    vistas_ascii = []
    lanzadas = {}
    for nombre, (ancho_eje, alto_eje, prof_eje, signo) in ASCII_VISTAS.items():
        if _eje_firmado(prof_eje, signo) == OMITIR_DIRECCION:
            continue
        lanzadas[(prof_eje, signo)] = nombre
        vistas_ascii.append((nombre, ancho_eje, alto_eje, prof_eje, signo))
    muestras = []
    for o in objs:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        me.transform(o.matrix_world)
        for p in me.polygons:
            if p.area > 0:
                coords = [Vector(me.vertices[i].co) for i in p.vertices]
                muestras.append((Vector(p.normal), coords, float(p.area)))
        ev.to_mesh_clear()
    paso_muestra = 1 if len(muestras) <= 20000 else (len(muestras) + 19999) // 20000
    uso = muestras[::paso_muestra]
    area_muestra = sum(a for _n, _c, a in uso) or 1.0
    cubiertas, no_obs = [], []
    for direccion, eje, signo in direcciones:
        rayo = Vector()
        rayo[eje] = signo
        nombre = lanzadas.get((eje, signo))
        if nombre is None:
            cara = sum(a for n, _c, a in uso if n.dot(-rayo) > 0.0)
            no_obs.append({"direccion": direccion, "motivo": "sin_sondear", "fraccion_area": round(cara / area_muestra, 6)})
            continue
        ancho_eje, alto_eje, _prof_eje, _sgn = ASCII_VISTAS[nombre]
        if _vista_degenerada(ancho_eje, alto_eje, 32, 20):
            cara = sum(a for n, _c, a in uso if n.dot(-rayo) > 0.0)
            no_obs.append({"direccion": direccion, "motivo": "degenerada", "fraccion_area": round(cara / area_muestra, 6)})
            continue
        cubiertas.append(direccion)
        plano = ((float(lo[eje]) - 1.0) if signo > 0 else (float(hi[eje]) + 1.0)) - centro[eje]
        largo = float(dim[eje]) + 2.0
        oculta = 0.0
        for nrm, coords, a in uso:
            if nrm.dot(-rayo) <= 0.0:
                continue
            puntos = _puntos_poligono(coords, nrm)
            validos = tapados = 0
            for c in puntos:
                origen = Vector(c)
                origen[eje] = plano
                dist = (Vector(c) - origen).dot(rayo)
                if dist <= UMBRAL_OCLUSION:
                    continue
                validos += 1
                golpe = esc.ray_cast(dg, origen, rayo, distance=largo)
                if not golpe[0]:
                    continue  # sin impacto no es área tapada: el centro de una U cae en el hueco
                if (golpe[1] - origen).length < dist - UMBRAL_OCLUSION:
                    tapados += 1
            if validos and tapados:
                oculta += a * tapados / validos
        if oculta > 0.0:
            no_obs.append({"direccion": direccion, "motivo": "ocluida", "fraccion_area": round(oculta / area_muestra, 6)})
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    bloques, indice, vistas_datos = [], {}, []
    for nombre, ancho_eje, alto_eje, prof_eje, signo in vistas_ascii:
        if _vista_degenerada(ancho_eje, alto_eje, 32, 20):
            continue
        datos = _eco_preciso(ancho_eje, alto_eje, prof_eje, signo, 32, 20, centro)
        cuerpo = {
            "vista": nombre, "unidad": "m", "marco": datos["marco"],
            "paso_u_m": datos["paso_u_m"], "paso_v_m": datos["paso_v_m"],
            "rango_profundidad_m": datos["rango_profundidad_m"],
            "cuantizacion": "0=mas_cercano,9=mas_lejano,lineal,.=sin_impacto",
            "celdas": datos["celdas"],
        }
        destino = SALIDA.parent / f"profundidad_{nombre}.json"
        destino.write_text(json.dumps(cuerpo, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        huella = hashlib.sha256(destino.read_bytes()).hexdigest()
        indice[nombre] = {"archivo": destino.name, "sha256": huella}
        vistas_datos.append((nombre, datos))
        bloques.append("\n".join([
            f"vista={nombre}",
            f"direccion_rayo={_eje_firmado(prof_eje, signo)}",
            f"derecha_columnas={_eje_firmado(ancho_eje, 1)}",
            f"abajo_filas={_eje_firmado(alto_eje, -1)}",
            "centro_celda_0_0_m=" + ",".join(datos["marco"]["origen_m"]),
            f"paso_u_m={datos['paso_u_m']}",
            f"paso_v_m={datos['paso_v_m']}",
            "rango_profundidad_m=" + ",".join(datos["rango_profundidad_m"]),
            "cuantizacion=0 mas cercano, 9 mas lejano, lineal, . sin impacto",
            "nota=centro(i,j)=origen+i*paso_u*u+j*paso_v*v; prof_m desde ese plano a lo largo de prof",
            f"archivo_profundidad={destino.name}",
            f"sha256={huella}",
            "rejilla=32x20",
            "filas_cada_5=0,5,10,15",
            "columnas_cada_5=0,5,10,15,20,25,30",
            "   " + _regla_columnas(32),
            * [f"{j:02d}|" + _linea_rejilla(fila, datos["cerca"], datos["lejos"]) for j, fila in enumerate(datos["celdas"])],
        ]))
    rois = _publicar_rois(centro, indice, bloques)
    sondas, hallazgos_sonda, lineas_sonda = _publicar_sondas(centro)
    anomalias = _anomalias(vistas_datos)
    cierre = [*lineas_sonda, f"anomalias={len(anomalias)}", *anomalias, "vistas_cubiertas=" + ",".join(cubiertas)]
    cierre += [f"cara_no_observada direccion={c['direccion']} motivo={c['motivo']} fraccion_area={c['fraccion_area']}" for c in no_obs]
    md = SALIDA.with_suffix(".md")
    md.write_text("\n\n".join(bloques + ["\n".join(cierre)]) + "\n", encoding="utf-8", newline="\n")
    medida = None
    if MEDIR_DIRECCION:
        falta = next((c for c in no_obs if c["direccion"] == MEDIR_DIRECCION), None)
        if falta is not None:
            medida = {"direccion": falta["direccion"], "motivo": falta["motivo"]}
    return {
        "vistas_cubiertas": cubiertas, "caras_no_observadas": no_obs,
        "estimacion_ocluida": {
            "metodo": "rejilla_5x5_en_el_poligono", "umbral_m": UMBRAL_OCLUSION,
            "muestra": "todos" if paso_muestra == 1 else f"1_de_cada_{paso_muestra}",
            "fraccion_area": "area_no_observada / area_de_la_muestra",
            "mira_si": "producto de la normal con -rayo > 0",
            "rayo_sin_impacto": "no_cuenta_como_ocluida",
        },
        "indice": {"texto": md.name, "profundidad": indice, **({"sondas": sondas} if sondas else {})},
        "medida_no_observada": medida,
        "rois": rois,
        "hallazgos_sonda": hallazgos_sonda,
    }

ascii_v2 = construir_ascii_v2() if FORMATO == "ascii_v2" else None

# ---------- veredicto contra las reglas de estilo
rell = [c["relleno_de_su_caja"] for c in cortes if c.get("relleno_de_su_caja")]
reglas = {
    # Antes era un límite duro (--tris 8000) y empujaba a los agentes a simplificar hasta quedar «de chapa». Ahora solo falla con --tris-max;
    # con --tris (referencia del juego) avisa y dice si el modelo está por encima, y el cálculo orientativo está en «presupuesto».
    "triangulos": {"valor": tris, "referencia_juego": TRIS_REF, "limite_duro": TRIS_MAX,
                   "aviso": (f"por encima de la referencia del juego ({TRIS_REF})" if TRIS_REF and tris > TRIS_REF else None),
                   "ok": TRIS_MAX is None or tris <= TRIS_MAX},
    "piezas_flotantes": {"valor": len(flotantes), "componentes_conexos": n_componentes,
                         "metodo": "bvh_componentes_conexos", "ok": (not flotantes and n_componentes <= 1), "cuales": flotantes[:10]},
    "parece_de_cajas": {"area_alineada": round(eje, 3), "perpendicular_grandes": round(perp_grandes, 3),
                        "perpendicular_paneles": round(perp_paneles, 3),
                        "relleno_medio_cortes": round(sum(rell) / len(rell), 3) if rell else None,
                        "ok": not cajas},
    "detalle_minimo": {"valor": round(sum(e["detalle"] for e in ecos.values()) / len(ecos), 3), "ok": sum(e["detalle"] for e in ecos.values()) / len(ecos) >= 0.14},
    "apoyado_en_el_suelo": {"puntos": apoyos, "min_z_m": round(min_z_m, 4) if min_z_m is not None else None,
                            "suelo_z_m": SUELO_Z, "distancia_suelo_m": round(dist_suelo_m, 4) if dist_suelo_m is not None else None,
                            "modo_apoyo": MODO_APOYO, "ok": apoyo_ok},
    "malla_sana": {"aristas_de_mas_de_2_caras": no_manifold, "piezas_con_normales_invertidas": len(invertidas),
                   "caras_que_se_cruzan": cruces,
                   "cobertura_omitida_piezas": len(cobertura_omitida),
                   "ok": no_manifold == 0 and not invertidas},
}

hallazgos = []
for r_nom, r_val in reglas.items():
    if not r_val["ok"]:
        hallazgos.append({
            "id": f"tacto:{r_nom}", "obligatorio": True, "estado": "FAIL", "severidad": "CRITICAL",
            "categoria": r_nom, "medida": r_val.get("valor", r_val.get("distancia_suelo_m", r_val.get("puntos"))),
            "unidad": "m" if r_nom == "apoyado_en_el_suelo" else "",
            "limite": None, "fuente": "tacto_blender", "cobertura": "completa", "evidencia": r_val,
        })
if cruces > 0:
    hallazgos.append({
        "id": "tacto:autointerseccion_detectada", "obligatorio": False, "estado": "WARNING", "severidad": "WARNING",
        "categoria": "autointerseccion_malla", "medida": cruces, "unidad": "pares",
        "limite": 0, "fuente": "tacto_blender", "cobertura": "completa" if not cobertura_omitida else "parcial",
        "evidencia": {"caras_que_se_cruzan": cruces},
    })
if cobertura_omitida:
    hallazgos.append({
        "id": "tacto:autointerseccion_omitida", "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
        "categoria": "cobertura_autointerseccion_incompleta", "medida": len(cobertura_omitida), "unidad": "piezas",
        "limite": 20000, "fuente": "tacto_blender", "cobertura": "parcial", "evidencia": cobertura_omitida[:10],
    })
if ascii_v2 and ascii_v2["caras_no_observadas"]:
    hallazgos.append({
        "id": "tacto:lectura_angular", "obligatorio": False, "estado": "WARNING", "severidad": "WARNING",
        "categoria": "cobertura_angular_incompleta",
        "medida": None, "unidad": None, "limite": None, "fuente": "tacto_blender", "cobertura": "parcial",
        "evidencia": {"caras_no_observadas": ascii_v2["caras_no_observadas"]},
    })
if ascii_v2 and ascii_v2.get("medida_no_observada"):
    falta = ascii_v2["medida_no_observada"]
    hallazgos.append({
        "id": "tacto:medida_angular", "obligatorio": True, "estado": "UNKNOWN", "severidad": "WARNING",
        "categoria": "medida_sobre_cara_no_observada",
        "motivo_unknown": f"{falta['motivo']}:{falta['direccion']}",
        "medida": None, "unidad": None, "limite": None, "fuente": "tacto_blender", "cobertura": "parcial",
        "evidencia": {"depende_de": falta["direccion"], "motivo": falta["motivo"]},
    })
if ascii_v2 and any(r["celdas_sin_impacto"] or r["celdas_ocluida"] or r["celdas_fuera"] for r in ascii_v2["rois"]):
    hallazgos.append({
        "id": "tacto:roi_cobertura", "obligatorio": False, "estado": "WARNING", "severidad": "WARNING",
        "categoria": "cobertura_roi", "medida": None, "unidad": None, "limite": None,
        "fuente": "tacto_blender", "cobertura": "parcial",
        "evidencia": {"tol_caja_m": _repr_f(TOL_CAJA_M), "ventanas": ascii_v2["rois"]},
    })
if ascii_v2 and ascii_v2.get("hallazgos_sonda"):
    hallazgos.extend(ascii_v2["hallazgos_sonda"])

tiene_fail = any(h["estado"] == "FAIL" for h in hallazgos)
unknowns_ob = [h for h in hallazgos if h["estado"] == "UNKNOWN" and h.get("obligatorio", True)]
tiene_unknown = bool(unknowns_ob)
tiene_warn = any(h["estado"] == "WARNING" for h in hallazgos)
estado_v2 = "FAIL" if tiene_fail else ("UNKNOWN" if tiene_unknown else ("WARNING" if tiene_warn else "PASS"))
sev_max = "CRITICAL" if tiene_fail else ("WARNING" if (tiene_unknown or tiene_warn) else "INFO")
motivo_unknown = unknowns_ob[0]["categoria"] if estado_v2 == "UNKNOWN" else None
veredicto_legado = "PASS" if (all(r["ok"] for r in reglas.values()) and estado_v2 in ("PASS", "WARNING")) else "FALLA"

res = {"version_esquema": "2.0", "estado": estado_v2, "severidad_max": sev_max, "motivo_unknown": motivo_unknown,
       "hallazgos": hallazgos,
       "cobertura": {"piezas_evaluadas": len(objs), "autointerseccion_omitida": len(cobertura_omitida),
                     "modo_apoyo": MODO_APOYO, "suelo_z_m": SUELO_Z},
       "modelo": str(MODELO), "piezas": len(objs), "triangulos": tris, "medidas_m": [round(v, 3) for v in dim],
       "centro_superficie": [round(v, 3) for v in centro - lo], "apoyos": apoyos, "flotantes": flotantes[:20],
       "superficie": {"area_m2": round(area_total, 2), "area_alineada_con_ejes": round(eje, 3), "direcciones": len(dirs)},
       "malla": {"aristas_no_manifold": no_manifold, "bordes_abiertos": bordes, "caras_que_se_cruzan": cruces,
                 "normales_invertidas": invertidas[:20], "cobertura_omitida": cobertura_omitida},
       "riqueza": riqueza, "presupuesto": presupuesto, "sonda": sonda, "ecos": ecos, "cortes": cortes, "cortes_ejes": cortes_ejes, "perfil": perfil_info, "bultos": bultos,
       "ignorados": IGNORADOS, "anclajes": anclajes_palpados, "reglas": reglas, "veredicto": veredicto_legado}
if ascii_v2:
    res["formato"] = "ascii_v2"
    res["cobertura"]["vistas_cubiertas"] = ascii_v2["vistas_cubiertas"]
    res["cobertura"]["caras_no_observadas"] = ascii_v2["caras_no_observadas"]
    res["cobertura"]["estimacion_ocluida"] = ascii_v2["estimacion_ocluida"]
    res["ascii_v2"] = ascii_v2["indice"]

# Con scale_length == 1 no se toca ningún número: el braille legado sigue byte a byte.
_LINEAL_M = {
    "medidas_m", "centro_superficie", "min_z_m", "suelo_z_m", "distancia_suelo_m",
    "altura", "ancho_x_m", "ancho_y_m", "ancho_m", "alto_m", "pos", "ancho", "alto",
    "pos_m", "desviacion_mm", "radio_declarado", "radio_palpado", "distancia_m",
    "aristas_vivas_m", "centro", "medidas", "inicio", "fin", "limites_m", "umbral_m",
}
_AREA_M2 = {"area_m2", "panel_mayor_m2"}
_POR_M2 = {"tris_por_m2_envolvente"}

def _publicar_metros(nodo, vistos=None):
    if ESCALA_M == 1.0 or not isinstance(nodo, (dict, list)):
        return
    if vistos is None:
        vistos = set()
    if id(nodo) in vistos:
        return
    vistos.add(id(nodo))
    if isinstance(nodo, list):
        for item in nodo:
            if isinstance(item, (dict, list)):
                _publicar_metros(item, vistos)
        return

    def escalar_lista(valor, factor):
        if id(valor) in vistos:
            return
        vistos.add(id(valor))
        for i, item in enumerate(valor):
            if isinstance(item, bool):
                continue
            if isinstance(item, (int, float)):
                valor[i] = item * factor
            elif isinstance(item, list):
                escalar_lista(item, factor)
            elif isinstance(item, dict):
                _publicar_metros(item, vistos)

    for clave, valor in list(nodo.items()):
        if isinstance(valor, bool) or valor is None:
            continue
        if clave in _LINEAL_M and isinstance(valor, (int, float)):
            nodo[clave] = valor * ESCALA_M
        elif clave in _AREA_M2 and isinstance(valor, (int, float)):
            nodo[clave] = valor * ESCALA_M * ESCALA_M
        elif clave in _POR_M2 and isinstance(valor, (int, float)):
            nodo[clave] = valor / (ESCALA_M * ESCALA_M)
        elif clave in _LINEAL_M and isinstance(valor, list):
            escalar_lista(valor, ESCALA_M)
        elif clave in _AREA_M2 and isinstance(valor, list):
            escalar_lista(valor, ESCALA_M * ESCALA_M)
        elif isinstance(valor, (dict, list)):
            _publicar_metros(valor, vistos)

_publicar_metros(res)
SALIDA.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
if GUARDAR_CRUDO is not None:
    GUARDAR_CRUDO.parent.mkdir(parents=True, exist_ok=True)
    GUARDAR_CRUDO.write_text(json.dumps({"modelo": str(MODELO), "lo": list(lo), "hi": list(hi), "ecos": ecos}, ensure_ascii=False), encoding="utf-8")
print("TACTO:", res["veredicto"])
