"""Identidad de los defectos de deformación (piel que se atraviesa a sí misma): agruparlos y decir si son nuevos, persistentes, agravados o eliminados.

Sin Blender ni numpy (deformacion_blender.py le pasa listas), para poder probarlo con Python normal. Contrato: contrato interno de la fase 1 §6.
Un defecto es un grupo conexo de pares de triángulos que se cruzan: dos pares van juntos si comparten un triángulo o un vértice. Su huella son sus vértices
en reposo (índices de la malla), su centro en reposo y su área; con eso se reconoce el mismo defecto en otra pose de la misma malla o, con un emparejamiento
de vértices, en otra versión de la malla.
Fase 2 (contrato interno de la fase 2 §5): profundidad de penetración de cada defecto, su naturaleza (roce, pliegue o atravesado) y la identidad por solape en
área sobre la superficie, para versiones con otra densidad o topología."""
import heapq
import math
from collections import deque

SOLAPE_MIN = 0.10       # fracción de los vértices de la huella menor que deben coincidir
DISTANCIA_MAX_M = 0.02  # o centros en reposo a menos de 2 cm
AGRAVA_REL, AGRAVA_CM2 = 1.25, 2.0  # agravado: crece más de un 25 % y más de 2 cm²
COMPARABLE_MIN = 0.5    # entre versiones: por debajo de esta fracción de vértices comparables, la clase es UNKNOWN
ROCE_MM, ATRAVESADO_MM = 2.0, 10.0  # naturaleza (informativa): roce < 2 mm; atravesado >= 1 cm o entre regiones no vecinas; pliegue, lo demás
RADIO_LADO_M = 0.04     # hasta dónde se recorre cada lado desde la curva de cruce; si lo atravesado sigue más allá, la profundidad es cota inferior
TOPE_VERTICES = 20000   # tope de vértices atravesados por lado (cota inferior si se alcanza)
REFINAR_VERTICES = 20    # vértices más hondos alrededor de los que se mira también dentro de los triángulos
REJILLA_CUARTOS = [(i, j) for i in range(5) for j in range(5 - i) if (i, j) not in ((4, 0), (0, 4), (0, 0))]  # 12 puntos sin los vértices
MAX_CONTRADICCIONES = 0.2  # en el doblez de un pliegue unas pocas restricciones de lado se contradicen; con más, no hay dos lados claros


def agrupar(pares, tris):
    """pares: [(ta, tb)], tris: triángulo -> (v0, v1, v2). Devuelve [{"pares": [i…], "verts": set}] (un elemento por defecto)."""
    padre = {}

    def raiz(x):
        while padre[x] != x:
            padre[x] = padre[padre[x]]
            x = padre[x]
        return x

    def unir(a, b):
        padre.setdefault(a, a)
        padre.setdefault(b, b)
        ra, rb = raiz(a), raiz(b)
        if ra != rb:
            padre[rb] = ra

    primero_de_vertice = {}
    for ta, tb in pares:
        unir(("t", ta), ("t", tb))
        for t in (ta, tb):
            for v in tris[t]:
                if v in primero_de_vertice:
                    unir(("t", t), primero_de_vertice[v])
                else:
                    primero_de_vertice[v] = ("t", t)
    grupos = {}
    for i, (ta, tb) in enumerate(pares):
        g = grupos.setdefault(raiz(("t", ta)), {"pares": [], "verts": set()})
        g["pares"].append(i)
        g["verts"].update(tris[ta])
        g["verts"].update(tris[tb])
    return list(grupos.values())


def huellas(grupos, posicion, area_vertice, region_de=None):
    """Añade a cada grupo su centro en reposo (m), área (cm²) y, si hay mapa anatómico, sus dos regiones principales."""
    for g in grupos:
        vs = sorted(g["verts"])
        g["centro_m"] = [sum(posicion[v][k] for v in vs) / len(vs) for k in range(3)]
        g["area_cm2"] = sum(area_vertice[v] for v in vs) * 1e4
        if region_de is not None:
            cuenta = {}
            for v in vs:
                cuenta[region_de(v)] = cuenta.get(region_de(v), 0) + 1
            g["regiones"] = sorted(cuenta, key=lambda r: -cuenta[r])[:2]
    return grupos


def _distancia(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def parecido(a, b, verts_a=None):
    """None si no son el mismo defecto; si lo son, una clave que ordena de más a menos parecido (más solape, luego más cerca).
    verts_a: los vértices de `a` ya llevados al espacio de índices de `b` (por defecto, los suyos)."""
    va = a["verts"] if verts_a is None else verts_a
    menor = min(len(va), len(b["verts"]))
    solape = len(va & b["verts"]) / menor if menor else 0.0
    d = _distancia(a["centro_m"], b["centro_m"])
    if solape >= SOLAPE_MIN or d < DISTANCIA_MAX_M:
        return (-solape, d)
    return None


def corresponden(a, b, verts_a=None):
    """¿Son el mismo defecto?"""
    return parecido(a, b, verts_a) is not None


def solape_en_area(sa, sb):
    """Parecido de dos huellas de mallas distintas: 2·área común / (área actual + área de referencia) (índice de Dice).
    sa: muestras de la actual proyectadas sobre la referencia en reposo ({triángulo de la referencia: área en m²}) y su área;
    sb: {"tris": {triángulo de la huella de referencia: su área}, "area": m²}. Lo que cae en un triángulo cuenta como mucho su área: una sola
    muestra de un triángulo grande no puede «llenar» un defecto vecino diminuto (auditoría 345, hallazgo 3; antes se dividía por el área menor)."""
    comun = sum(min(w, sb["tris"][t]) for t, w in sa["muestras"].items() if t in sb["tris"])
    total = sa["area"] + sb["area"]
    return 2 * comun / total if total > 0 else 0.0


def emparejar(actuales, referencia, mapa=None, comparable=None, area=None):
    """Empareja uno con uno cada defecto actual con uno de la referencia. Devuelve ({k actual: i referencia}, {k sin comparar}).
    area (otra topología): {"a": [{"muestras", "area", "comparable"}], "b": [{"tris", "area", "alcanzado"}]}. Entonces solo cuenta el solape en
    área: el atajo de los centros a menos de 2 cm haría pasar por el mismo a un defecto vecino (el control negativo del §5)."""
    candidatos, no_comparables = [], set()
    for k, a in enumerate(actuales):
        if area is not None:
            if area["a"][k]["comparable"] < COMPARABLE_MIN:
                no_comparables.add(k)
                continue
            for i, b in enumerate(referencia):
                s = solape_en_area(area["a"][k], area["b"][i])
                if s >= SOLAPE_MIN:
                    candidatos.append(((-s, _distancia(a["centro_m"], b["centro_m"])), k, i))
            continue
        verts_a = None
        if mapa is not None:
            buenos = [v for v in a["verts"] if comparable[v]]
            if len(buenos) < COMPARABLE_MIN * len(a["verts"]):
                no_comparables.add(k)
                continue
            verts_a = {mapa[v] for v in buenos}
        for i, b in enumerate(referencia):
            p = parecido(a, b, verts_a)
            if p is not None:
                candidatos.append((p, k, i))
    # uno con uno, empezando por los más parecidos: si un defecto se quedara con todos los vecinos a menos de 2 cm (sumando sus áreas),
    # escondería un agravado y un eliminado (hallazgo 1 de la auditoría 327)
    pareja, vistos = {}, set()
    for _, k, i in sorted(candidatos):
        if k not in pareja and i not in vistos:
            pareja[k] = i
            vistos.add(i)
    return pareja, no_comparables


def clasificar(actuales, referencia, mapa=None, comparable=None, area=None):
    """Clase de cada defecto `actual` frente a `referencia` (el reposo, o la misma pose en la versión anterior).

    mapa/comparable (solo entre versiones): índice de vértice actual -> índice en la referencia, y si ese vértice se puede comparar (no cambió en reposo).
    Devuelve (clases de los actuales, índices de los de referencia eliminados, índices de los de referencia sin poder decidir)."""
    pareja, no_comparables = emparejar(actuales, referencia, mapa, comparable, area)
    vistos = set(pareja.values())
    clases, alcanzados = ["UNKNOWN" if k in no_comparables else None for k in range(len(actuales))], None
    for k, a in enumerate(actuales):
        if clases[k] == "UNKNOWN":
            continue
        if k not in pareja:
            clases[k] = "nuevo"
            continue
        antes = referencia[pareja[k]]["area_cm2"]
        clases[k] = "agravado" if a["area_cm2"] > AGRAVA_REL * antes and a["area_cm2"] - antes > AGRAVA_CM2 else "persistente"
    eliminados, sin_decidir = [], []
    for i, b in enumerate(referencia):
        if i in vistos:
            continue
        # entre versiones, un defecto anterior en una zona que cambió en reposo puede no encontrarse por eso, no porque se arreglara
        if area is not None:
            (sin_decidir if area["b"][i]["alcanzado"] < COMPARABLE_MIN else eliminados).append(i)
            continue
        if mapa is not None and alcanzados is None:
            alcanzados = {mapa[v] for v in range(len(mapa)) if comparable[v]}
        if mapa is not None and len(b["verts"] & alcanzados) < COMPARABLE_MIN * len(b["verts"]):
            sin_decidir.append(i)
        else:
            eliminados.append(i)
    return clases, eliminados, sin_decidir


def resumen(actuales, clases, referencia, eliminados, sin_decidir=(), maximo=10):
    """Lo que va a deformacion.json: cuentas por clase y la lista de los más grandes (los nuevos y agravados primero)."""
    orden = {"nuevo": 0, "agravado": 1, "UNKNOWN": 2, "persistente": 3}
    filas = [{"clase": c, "pares": len(a["pares"]), "area_cm2": round(a["area_cm2"], 1), "centro_en_reposo_m": [round(x, 3) for x in a["centro_m"]],
              **({"regiones": a["regiones"]} if "regiones" in a else {}),
              **{k: a[k] for k in ("profundidad", "naturaleza") if k in a}} for a, c in zip(actuales, clases)]
    filas += [{"clase": "eliminado", "pares": len(referencia[i]["pares"]), "area_cm2": round(referencia[i]["area_cm2"], 1),
               "centro_en_reposo_m": [round(x, 3) for x in referencia[i]["centro_m"]],
               **({"regiones": referencia[i]["regiones"]} if "regiones" in referencia[i] else {})} for i in eliminados]
    filas.sort(key=lambda f: (orden.get(f["clase"], 4), -f["area_cm2"]))
    return {"nuevos": clases.count("nuevo"), "persistentes": clases.count("persistente"), "agravados": clases.count("agravado"),
            "eliminados": len(eliminados), "sin_decidir": clases.count("UNKNOWN") + len(sin_decidir), "lista": filas[:maximo],
            "lista_truncada": len(filas) > maximo}  # que un defecto fuera del tope no desaparezca en silencio (propuesta 1 de Cursor)


def seguir(serie):
    """Vida de cada defecto a lo largo de una animación (la misma malla en cada cuadro).
    serie: [(cuadro, grupos, clases frente al reposo)] en orden. Un defecto sigue vivo si en el cuadro medido siguiente hay uno que le corresponde
    (uno con uno); si desaparece y vuelve más tarde, cuenta como otro. Devuelve las pistas, de mayor a menor área."""
    pistas, activas = [], {}  # activas: índice de grupo del cuadro anterior -> pista
    for cuadro, grupos, clases in serie:
        anteriores = list(activas.items())
        pareja, _ = emparejar(grupos, [pistas[t]["_huella"] for _, t in anteriores])
        nuevas = {}
        for k, g in enumerate(grupos):
            if k in pareja:
                t = anteriores[pareja[k]][1]
            else:
                t = len(pistas)
                pistas.append({"inicio": cuadro, "area_max_cm2": -1.0})
            p = pistas[t]
            p["fin"], p["_huella"] = cuadro, g
            if g["area_cm2"] > p["area_max_cm2"]:
                p.update(peor_cuadro=cuadro, area_max_cm2=g["area_cm2"], pares=len(g["pares"]), clase_en_peor=clases[k],
                         centro_en_reposo_m=[round(x, 3) for x in g["centro_m"]], **({"regiones": g["regiones"]} if "regiones" in g else {}),
                         **{c: g[c] for c in ("profundidad", "naturaleza") if c in g})
            nuevas[k] = t
        activas = nuevas
    for p in pistas:
        del p["_huella"]
        p["area_max_cm2"] = round(p["area_max_cm2"], 1)
    return sorted(pistas, key=lambda p: -p["area_max_cm2"])


def lados(pares, tris):
    """Separa los triángulos de un defecto en los dos lados que se cruzan: los dos de cada par van en lados opuestos y dos que comparten arista, en el
    mismo; si aún quedan piezas sueltas, dos que comparten solo un vértice también. En un pliegue de verdad (la piel doblada sobre sí misma) las dos
    caras se juntan en el doblez y unas pocas restricciones se contradicen: se ignoran y se cuentan. Devuelve (lado 0, lado 1, contradicciones,
    restricciones) o None si se contradicen demasiadas (más de MAX_CONTRADICCIONES) o no quedan dos lados."""
    padre, paridad, rango = {}, {}, {}

    def raiz(x):  # (raíz, paridad de x respecto a ella)
        p = 0
        while padre[x] != x:
            p ^= paridad[x]
            x = padre[x]
        return x, p

    def unir(a, b, distinto):
        (ra, pa), (rb, pb) = raiz(a), raiz(b)
        if ra == rb:
            return (pa ^ pb) == distinto
        if rango[ra] < rango[rb]:
            ra, rb, pa, pb = rb, ra, pb, pa
        padre[rb], paridad[rb] = ra, pa ^ pb ^ distinto
        rango[ra] += rango[ra] == rango[rb]
        return True

    def juntos(clave):
        grupos = {}
        for t in sorted(padre):
            for c in clave(t):
                grupos.setdefault(c, []).append(t)
        return grupos.values()

    for t in {t for par in pares for t in par}:
        padre[t], paridad[t], rango[t] = t, 0, 0
    restricciones = contra = 0
    for ta, tb in pares:
        restricciones += 1
        contra += not unir(ta, tb, 1)
    for ts in juntos(lambda t: [frozenset(e) for e in ((tris[t][0], tris[t][1]), (tris[t][1], tris[t][2]), (tris[t][2], tris[t][0]))]):
        for t in ts[1:]:
            restricciones += 1
            contra += not unir(ts[0], t, 0)
    for ts in juntos(lambda t: tris[t]):
        for t in ts[1:]:
            if raiz(ts[0])[0] != raiz(t)[0]:
                unir(ts[0], t, 0)
    cero = {t for t in padre if raiz(t)[1] == 0}
    if len({raiz(t)[0] for t in padre}) > 1 or not cero or cero == set(padre) or contra > MAX_CONTRADICCIONES * restricciones:
        return None
    return cero, set(padre) - cero, contra, restricciones


def coherentes(caras, tris):
    """¿Las caras están orientadas igual? Dos que comparten arista la recorren en sentidos opuestos."""
    vistas = set()
    for t in caras:
        a, b, c = tris[t]
        for e in ((a, b), (b, c), (c, a)):
            if e in vistas:
                return False
            vistas.add(e)
    return True


def _baricentricas(q, a, b, c):
    ab, ac, aq = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)], [q[i] - a[i] for i in range(3)]
    d00, d01, d11 = (sum(x * y for x, y in zip(u, w)) for u, w in ((ab, ab), (ab, ac), (ac, ac)))
    d20, d21 = sum(x * y for x, y in zip(aq, ab)), sum(x * y for x, y in zip(aq, ac))
    den = d00 * d11 - d01 * d01
    if den == 0.0:
        return 1.0, 0.0, 0.0
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    return 1.0 - v - w, v, w


def profundidad(pares, tris, posicion, normales, vecinos, caras_de, cercano_de, tope=TOPE_VERTICES):
    """Hasta dónde se mete un lado del defecto en el otro (contrato interno de la fase 2 §5).

    pares: los pares (ta, tb) del defecto; posicion: vértice -> (x, y, z) en la pose; normales: sin uso desde la auditoría 345 (el lado lo
    deciden las caras); vecinos: vértice -> [(vecino, largo de la arista en reposo)]; caras_de: vértice -> triángulos;
    cercano_de(triángulos) -> función punto -> (punto más cercano, triángulo) o None.
    Cada lado se recorre desde la curva de cruce mientras sus vértices sigan detrás de la cara del otro lado: el punto más cercano de esa cara no está
    en su borde y el vértice queda del lado de dentro según la seudonormal de las caras allí (la normal de la cara sola falla cerca de aristas y
    vértices: daba 0 mm en cruces reales del cuerpo). Se publica el mayor de los lados recorridos enteros (ver al final). Se mide en los vértices: frente a una cara plana es exacta (dentro de un
    triángulo la distancia varía de forma lineal); frente a una curva, se mira además dentro de los triángulos más hondos. Por eso la cota normal es
    «muestreada»: el máximo de las muestras, que no puede pasarse de la verdadera, aunque sí quedarse algo corto (contrato interno de la fase 2 §9)."""
    separados = lados(pares, tris)
    if separados is None:
        return {"profundidad_mm": None, "motivo": "lados_indistinguibles"}
    contra, restricciones = separados[2], separados[3]
    # cada vértice cerca del cruce va al lado cuya curva de cruce tiene más cerca por la superficie en reposo, hasta RADIO_LADO_M
    dist, etiqueta, cola = {}, {}, []
    for k, ts in enumerate(separados[:2]):
        for t in sorted(ts):
            for v in tris[t]:
                if v not in dist:
                    dist[v], etiqueta[v] = 0.0, k
                    cola.append((0.0, v))
    heapq.heapify(cola)
    while cola:
        d, v = heapq.heappop(cola)
        if d > dist[v]:
            continue
        for w, largo in vecinos[v]:
            nd = d + largo
            if nd <= RADIO_LADO_M and nd < dist.get(w, math.inf):
                dist[w], etiqueta[w] = nd, etiqueta[v]
                heapq.heappush(cola, (nd, w))
    exterior = {v for v in dist if any(w not in dist for w, _ in vecinos[v])}  # el límite del radio (no el borde de la malla)
    medidas = []
    for k in (0, 1):
        otros = {v for v, e in etiqueta.items() if e != k}
        cara = sorted({t for v in otros for t in caras_de[v] if all(u in otros for u in tris[t])})
        if not cara:
            return {"profundidad_mm": None, "motivo": "sin_cara_opuesta"}
        if not coherentes(cara, tris):
            return {"profundidad_mm": None, "motivo": "normales_incoherentes"}
        usos = {}
        for t in cara:
            a, b, c = tris[t]
            for e in ((a, b), (b, c), (c, a)):
                usos[frozenset(e)] = usos.get(frozenset(e), 0) + 1
        cercano = cercano_de(cara)
        dentro, visitados, abiertos, maximo, cota, hondo = set(), set(), deque(), 0.0, "muestreada", {}
        # seudonormales de la cara opuesta (Bærentzen y Aanæs): con el giro de las caras coherente deciden el lado sin mirar las normales de
        # los vértices, que en un pliegue fuerte se oponen a alguna cara y en mallas ajenas pueden venir al revés (auditoría 345, hallazgo 2)
        n_cara, por_arista, por_vertice = {}, {}, {}
        for t in cara:
            a, b, c = (posicion[u] for u in tris[t])
            ab, ac = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
            n = [ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2], ab[0] * ac[1] - ab[1] * ac[0]]
            ln = math.sqrt(sum(x * x for x in n)) or 1.0
            n_cara[t] = [x / ln for x in n]
            for i in range(3):
                u, v, w = tris[t][i], tris[t][(i + 1) % 3], tris[t][(i + 2) % 3]
                por_arista.setdefault(frozenset((v, w)), []).append(t)
                e1 = [posicion[v][k] - posicion[u][k] for k in range(3)]
                e2 = [posicion[w][k] - posicion[u][k] for k in range(3)]
                l1, l2 = math.sqrt(sum(x * x for x in e1)) or 1.0, math.sqrt(sum(x * x for x in e2)) or 1.0
                angulo = math.acos(max(-1.0, min(1.0, sum(e1[k] * e2[k] for k in range(3)) / (l1 * l2))))
                por_vertice.setdefault(u, []).append((t, angulo))

        def detras(q):
            """Distancia de q a la otra cara si q está detrás de ella; None si no (o si cae más allá de su borde)."""
            nonlocal cota
            r = cercano(q)
            if r is None:
                return None
            punto, t = r
            tri = tris[t]
            pesos = _baricentricas(punto, *(posicion[u] for u in tri))
            for i in range(3):  # el punto más cercano está en una arista del borde de la cara: el vértice cae fuera de ella, no detrás
                arista = frozenset((tri[(i + 1) % 3], tri[(i + 2) % 3]))
                if pesos[i] < 1e-6 and usos[arista] == 1:
                    if arista & exterior:
                        cota = "inferior"  # salvo que la otra cara siga más allá del radio mirado
                    return None
            off = [q[i] - punto[i] for i in range(3)]
            ceros = [i for i in range(3) if pesos[i] < 1e-6]
            if not ceros:  # dentro de la cara: su normal
                n = n_cara[t]
            elif len(ceros) == 1:  # en una arista: la suma de las dos caras que la comparten
                caras_e = por_arista[frozenset((tri[(ceros[0] + 1) % 3], tri[(ceros[0] + 2) % 3]))]
                n = [sum(n_cara[c][i] for c in caras_e) for i in range(3)]
            else:  # en un vértice: sus caras, pesadas por el ángulo que abren en él
                v = tri[next(i for i in range(3) if i not in ceros)]
                n = [sum(ang * n_cara[c][i] for c, ang in por_vertice[v]) for i in range(3)]
            largo = math.sqrt(sum(x * x for x in off))
            if largo == 0.0 or sum(off[i] * n[i] for i in range(3)) >= 0:
                return None
            return largo

        def mirar(v):
            nonlocal maximo
            visitados.add(v)
            d = detras(posicion[v])
            if d is None:
                return
            dentro.add(v)
            hondo[v] = d
            maximo = max(maximo, d)
            abiertos.append(v)

        for v in sorted({v for t in separados[k] for v in tris[t]}):
            mirar(v)
        while abiertos:
            if len(dentro) >= tope:
                cota = "inferior"
                break
            v = abiertos.popleft()
            for w, _ in vecinos[v]:
                if w in visitados:
                    continue
                if w not in etiqueta:
                    cota = "inferior"  # lo atravesado llega al límite del radio: puede seguir más hondo
                elif etiqueta[w] == k:
                    mirar(w)
        # con la otra cara curva, el punto más hondo puede caer entre vértices (una esfera hundida 5 mm en un plano de malla de 2,5 cm daba 1,6 mm
        # solo con vértices): se mira también dentro de los triángulos de este lado que tocan los vértices más hondos, en una rejilla de cuartos
        for t in sorted({t for v in sorted(hondo, key=hondo.get)[-REFINAR_VERTICES:] for t in caras_de[v]
                         if all(etiqueta.get(u) == k for u in tris[t])}):
            a, b, c = (posicion[u] for u in tris[t])
            for i, j in REJILLA_CUARTOS:
                q = [(i * a[x] + j * b[x] + (4 - i - j) * c[x]) / 4 for x in range(3)]
                d = detras(q)
                if d is not None:
                    maximo = max(maximo, d)
        medidas.append((maximo, cota, len(dentro)))
    lados_mm = [round(m * 1000, 1) if n else None for m, _, n in medidas]
    medidos = [k for k in (0, 1) if medidas[k][2]]
    # dos triángulos que se cruzan tienen cada uno vértices a los dos lados del otro: un lado sin ningún vértice detrás es un fallo de la medida
    # (la otra cara se queda en el borde del trozo mirado cuando las dos están muy juntas por la superficie), no una profundidad de 0 mm
    if not medidos:
        return {"profundidad_mm": None, "motivo": "sin_vertices_detras", "lados_mm": lados_mm, "contradicciones_lados": [contra, restricciones]}
    # Un lado «cerrado» (lo de detrás se recorrió entero sin salir del radio) es una cara que se mete en la otra: su máximo es una penetración.
    # Un lado «abierto» (llega al radio) es una cara que pasa de largo por detrás de la otra (la lámina ancha): no cuenta mientras haya uno
    # cerrado. Antes se publicaba el menor de los dos, y en una punta que entra 20 mm daba el lado que no penetra: 1 mm (auditoría 345, hallazgo 1).
    cerrados = [k for k in medidos if medidas[k][1] == "muestreada"]
    if cerrados:
        k = max(cerrados, key=lambda i: medidas[i][0])
        metodo = "mayor_de_los_lados_cerrados"
    else:
        k = min(medidos, key=lambda i: medidas[i][0])
        metodo = "menor_de_los_lados_abiertos"
    cota = medidas[k][1]
    if cota == "muestreada" and (contra or len(medidos) == 1):
        cota = "aproximada"
    return {"profundidad_mm": round(medidas[k][0] * 1000, 1), "profundidad_m": medidas[k][0], "cota": cota, "lados_mm": lados_mm,
            "contradicciones_lados": [contra, restricciones], "metodo": metodo}


def naturaleza(prof, regiones=None, vecinas=None):
    """roce, pliegue, atravesado o indeterminada. Informativa: no cambia el veredicto (la persona decide si se exige cero cruces)."""
    p = prof.get("profundidad_m") * 1000 if prof.get("profundidad_m") is not None else prof.get("profundidad_mm")  # sin redondear (auditoría 345, M1)
    lejanas = regiones is not None and vecinas is not None and len(regiones) == 2 and frozenset(regiones) not in vecinas
    if p is not None and p < ROCE_MM and prof.get("cota") == "muestreada":  # una cota inferior o aproximada por debajo de 2 mm no prueba un roce
        return "roce"
    if lejanas or (p is not None and p >= ATRAVESADO_MM):
        return "atravesado"
    return "pliegue" if p is not None else "indeterminada"


def para_guardar(grupos):
    """Huellas en listas planas (para np.savez): vértices concatenados, dónde empieza cada uno, centros y áreas."""
    verts, inicios = [], []
    for g in grupos:
        inicios.append(len(verts))
        verts.extend(sorted(g["verts"]))
    return {"verts": verts, "inicios": inicios, "centros": [g["centro_m"] for g in grupos], "areas": [g["area_cm2"] for g in grupos],
            "npares": [len(g["pares"]) for g in grupos]}


def desde_guardado(verts, inicios, centros, areas, npares):
    fin = list(inicios[1:]) + [len(verts)]
    return [{"verts": set(int(v) for v in verts[a:b]), "centro_m": [float(x) for x in c], "area_cm2": float(s), "pares": [None] * int(n)}
            for a, b, c, s, n in zip(inicios, fin, centros, areas, npares)]
