"""Taller de tacto: un agente «palpa» su modelo 3D y lee cómo va quedando, sin depender de imágenes.
  py -3.12 tacto.py MODELO.blend|.glb [--salida CARPETA] [--tris 8000]   # una vez: tacto.json + tacto.md
  py -3.12 tacto.py MODELO.blend --taller                                  # vigila el archivo y avisa de lo que cambia
El trabajo lo hace tacto_blender.py dentro de Blender -b (sin ventana). tacto.md trae la silueta en braille, el relieve,
los cortes y el veredicto contra las reglas; está pensado para que lo lea otra IA."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
FORMATOS = ("braille_legado", "ascii_v2")

sys.path.insert(0, str(AQUI.parent / "visor"))
from publicacion import (
    HUELLA_SHA256, NOMBRE_PROFUNDIDAD, aplicar_contrato, archivos_temporales, codigo_revision,
    huella_origen, publicar_tacto,
)


def constante_json_invalida(valor):
    raise ValueError(f"Constante fuera de JSON: {valor}")


def validar_medicion(bandera, ruta, formato):
    if formato != "ascii_v2":
        raise ValueError(f"{bandera} requiere --formato ascii_v2.")
    try:
        json.loads(Path(ruta).read_text(encoding="utf-8"), parse_constant=constante_json_invalida)
    except OSError as exc:
        raise ValueError(f"{bandera}: no se puede leer {ruta}. {exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{bandera}: JSON inválido en {ruta}. {exc}") from exc


def indice_ascii_previo(md):
    # Compatibilidad con respuestas sin versión que declaran nombre y SHA-256 en el texto.
    patron = rf"^({NOMBRE_PROFUNDIDAD})[ \t]+({HUELLA_SHA256})$"
    referencias = re.findall(patron, md.read_text(encoding="utf-8"), flags=re.MULTILINE)
    profundidad = {nombre: {"archivo": nombre, "sha256": huella} for nombre, huella in referencias}
    if not profundidad or len(profundidad) != len(referencias):
        raise ValueError("Falta un índice de profundidad válido para --formato ascii_v2.")
    return {"texto": md.name, "profundidad": profundidad}


def palpar(modelo, salida, tris, nivel="estandar", tris_max=None, eje_largo=None, *,
           suelo_z=None, modo_apoyo=None, formato="braille_legado", contrato="legado",
           roi=None, sonda=None):
    if formato not in FORMATOS:
        raise ValueError(f"Formato de tacto desconocido: {formato}")
    mediciones = (("--roi", roi), ("--sonda", sonda))
    for bandera, ruta in mediciones:
        if ruta is not None:
            validar_medicion(bandera, ruta, formato)
    modelo, salida = Path(modelo).resolve(), Path(salida).resolve()
    if not modelo.is_file():
        raise FileNotFoundError(f"No existe el modelo {modelo}.")
    blender = (os.environ.get("ARIADNA_BLENDER") or os.environ.get("VISOR_BLENDER")
               or os.environ.get("BLENDER_EXE") or shutil.which("blender") or BLENDER)
    origen = huella_origen(modelo) if contrato == "v2" else None
    with archivos_temporales(salida, "tacto") as temporal:
        js, md = temporal / "tacto.json", temporal / "tacto.md"
        args = [blender, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
                "--python", str(AQUI / "tacto_blender.py"), "--", str(modelo), str(js),
                "--nivel", nivel, "--formato", formato]
        for bandera, valor in (("--tris", tris), ("--tris-max", tris_max), ("--eje-largo", eje_largo),
                               ("--suelo-z", suelo_z), ("--modo-apoyo", modo_apoyo), *mediciones):
            if valor is not None:
                args.extend((bandera, str(valor)))
        r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           encoding="utf-8", errors="replace", timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not js.is_file():
            raise RuntimeError("Blender falló:\n" + r.stdout[-1500:])
        d = json.loads(js.read_text(encoding="utf-8"))
        reescribir = False
        if formato == "ascii_v2":
            if not md.is_file():
                raise RuntimeError("Blender no generó tacto.md para --formato ascii_v2.")
            if "ascii_v2" not in d:
                if "formato" in d or "version_esquema" in d or roi is not None or sonda is not None:
                    raise ValueError("Blender no generó el índice de profundidad para --formato ascii_v2.")
                d["ascii_v2"] = indice_ascii_previo(md)
                reescribir = True
        if contrato == "v2" or d.get("estado") == "UNKNOWN" or any(
                h["estado"] == "UNKNOWN" for h in d.get("hallazgos", [])):
            d.setdefault("tipo", "modelo")
            d.setdefault("causas", [])
            aplicar_contrato(d, origen or huella_origen(modelo), fuente="tacto", contrato=contrato)
            reescribir = True
        if formato == "braille_legado":
            md.write_text(informe(d), encoding="utf-8")
        elif d.get("causas"):
            with md.open("a", encoding="utf-8") as archivo:
                archivo.write("\n" + "\n".join(d["causas"]) + "\n")
        if reescribir:
            js.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        publicar_tacto(temporal, salida)
        return d


def informe(d):
    r = d["reglas"]
    s = [f"# Tacto: {Path(d['modelo']).name} — {d['veredicto']}", "",
         f"{d['piezas']} piezas · {d['triangulos']} triángulos · {d['medidas_m'][0]} × {d['medidas_m'][1]} × {d['medidas_m'][2]} m · "
         f"{d['apoyos']} puntos de apoyo · {len(d['flotantes'])} flotantes", "",
         "| Regla | Valor | ¿Cumple? |", "| --- | --- | --- |"]
    if d.get("causas"):
        s[4:4] = [*(f"- {causa}" for causa in d["causas"]), ""]
    for k, v in r.items():
        val = {x: y for x, y in v.items() if x not in ("ok", "cuales") and y is not None}
        s.append(f"| {k} | {val} | {'sí' if v['ok'] else '**no**'} |")
    s += ["", "Cajas: «area_alineada» es la parte de la superficie en caras planas paralelas a los ejes; «relleno_medio_cortes» cuánto",
          "llena cada sección horizontal su rectángulo (1 = caja perfecta). Detalle: proporción de saltos de profundidad al palpar.", ""]
    m, so = d["malla"], d["sonda"]
    s += [f"Malla: {m['aristas_no_manifold']} aristas de más de dos caras, {m['bordes_abiertos']} bordes abiertos, "
          f"{m['caras_que_se_cruzan']} caras que se cruzan, {len(m['normales_invertidas'])} piezas con normales invertidas.", "",
          f"## Sonda envolvente (sonar de {so['rayos']} rayos)", "",
          f"Eco {so['eco']} · redondez {so['redondez']} (1 = esfera) · asimetría izquierda-derecha {so['asimetria_izq_der']} (0 = simétrico).",
          "Mapa como un mapamundi: filas de arriba (norte) a abajo, columnas alrededor; 9 = el casco más lejos del centro, · = sin eco.",
          "```"] + so["mapa"] + ["```", ""]
    for v in ("frente", "lado_derecho", "arriba"):
        e = d["ecos"][v]
        s += [f"## Eco desde {v.replace('_', ' ')} (lleno {e['lleno']}, detalle {e['detalle']})", "", "Silueta en braille:", "```"] + e["braille"] + ["```",
              "Relieve (9 = lo más cercano, 0 = lo más lejano):", "```"] + e["relieve"] + ["```",
              "Relieve local (quita la pendiente: 1-9 sobresale, a-i hundido, . liso, # borde):", "```"] + e["relieve_local"] + ["```", ""]
    s += ["## Cortes horizontales (de abajo arriba)", "", "| Altura (m) | Relleno de su caja | Esquinas |", "| ---: | ---: | ---: |"]
    s += [f"| {c['altura']} | {c.get('relleno_de_su_caja', '-')} | {c.get('esquinas', '-')} |" for c in d["cortes"]]
    pr, rq = d["presupuesto"], d["riqueza"]
    s += ["", f"## Calidad del modelo: {pr['calidad']} / 100 ({pr['sello']})", "",
          "Premia el detalle y la mecánica visible; nunca premia recortar. Pesos orientativos, ajustados con los juicios de la persona a ciegas "
          "(dos parejas): tómalo como brújula, no como nota.", "", "| Componente | Peso | Cumplido |", "| --- | ---: | ---: |"]
    s += [f"| {k} | {w} | {v} |" for k, (w, v) in pr["calidad_partes"].items()]
    s += ["", "## Presupuesto orientativo (no es un límite)", "",
          f"Nivel **{pr['nivel']}** · el modelo tiene **{pr['triangulos']}** triángulos y está **{pr['situacion']}** del rango sugerido "
          f"**{pr['sugerido'][0]}–{pr['sugerido'][1]}**."]
    if d["piezas"] == 1:
        s.append("- En una pieza se aplica la densidad del nivel a la superficie envolvente, con el mínimo de una pieza.")
    else:
        s.append(f"- Por piezas ({d['piezas']} × tris por pieza del nivel): {pr['por_piezas'][0]}–{pr['por_piezas'][1]}")
    s.append(f"- Por superficie envolvente ({rq['tris_por_m2_envolvente']} tris/m² ahora): {pr['por_envolvente'][0]}–{pr['por_envolvente'][1]}")
    if pr["envolvente_opina"]:
        s.append(f"- Segunda opinión: {pr['envolvente_opina']} (un modelo muy grande y hueco, o muy compacto, se aparta del reparto por piezas)")
    if pr["referencia_juego"]:
        s.append(f"- Referencia del juego: {pr['referencia_juego']} (avisa si se pasa; para unidades en masa se resuelve con un LOD más bajo, no quitando detalle del LOD0)")
    if pr["limite_duro"]:
        s.append(f"- **Límite duro pedido: {pr['limite_duro']}**")
    s += ["", "Lectura: «por debajo» con muchas piezas pobres suele significar chapa; «por encima» pide mirar dónde gasta, no recortar a ciegas.", "",
          "### Riqueza del modelo", "",
          "| Medida | Valor |", "| --- | ---: |",
          f"| Curvatura (aristas con chaflán o curva) | {rq['curvatura']} |", f"| Paneles grandes (superficie en caras ≥ ¼ de su pieza) | {rq['paneles_grandes']} |",
          f"| Triángulos por pieza (mediana / media) | {rq['tris_por_pieza_p50']} / {rq['tris_por_pieza_media']} |",
          f"| Formas distintas (de {d['piezas']} piezas) | {rq['formas_distintas']} ({rq['variedad']}) |", f"| Familias de pieza | {rq['familias']} |",
          f"| Piezas mecánicas (pistones, rótulas, bridas, tubos, cables…) | {rq['piezas_mecanicas']} ({rq['mecanica_pct']} %) |",
          f"| Perpendicularidad de las piezas grandes (caras a 90°, aunque estén giradas) | {rq['perpendicular_grandes']} |",
          f"| Perpendicularidad ponderada por la superficie de los paneles | {d['reglas']['parece_de_cajas'].get('perpendicular_paneles', '-')} |",
          f"| Ortogonalidad (0° o 90°; informativa: una placa o un ala también puntúa alto) | {rq['ortogonalidad_grandes']} |",
          f"| Bloques: superficie de piezas grandes que son cajas | {rq['bloques_orientados']} ({rq['piezas_bloque']} piezas) |"]
    s += ["", "### Mapa de las piezas grandes (dónde empieza y dónde acaba cada una)", "",
          "Caja orientada de cada pieza, en cualquier inclinación: «inicio → fin» sobre su eje mayor, medidas (largo × ancho × alto), cuántos paneles "
          "planos tiene, cuánto cubren los 6 mayores, si sus caras van a 90° entre sí (ortogonalidad) y cuánto llena su caja.", "",
          "| Pieza | Inicio → fin (m) | Medidas (m) | Inclinación | Paneles | 6 mayores | Perp. | Relleno | ¿Bloque? |",
          "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | :---: |"]
    s += [f"| {x['pieza'][-40:]} | {x['inicio']} → {x['fin']} | {' × '.join(str(v) for v in x['medidas'])} | {x['inclinacion']}° | {x['paneles']} | "
          f"{x['seis_paneles']} | {x['perpendicular']} | {x['relleno_caja']} | {'sí' if x['bloque'] else ''} |" for x in pr["mapa_piezas_grandes"]]
    if pr["bloques"]:
        s += ["", "**Bloques y cómo darles forma:**"]
        s += [f"- {b['pieza'][-40:]} ({b['area_m2']} m², de {b['inicio']} a {b['fin']}): " + "; ".join(b["consejo"] or ["revisar a ojo"])
              for b in pr["bloques"]]
    if pr["consejo_secciones"]:
        s += ["", f"### Secciones: {pr['consejo_secciones']}", "", "| Sección | Triángulos | % | Piezas |", "| --- | ---: | ---: | ---: |"]
        s += [f"| {x['seccion']} | {x['tris']} | {x['pct']} | {x['piezas']} |" for x in pr["secciones"]]
    elif geometria := pr.get("secciones_geometricas"):
        s += ["", "### Secciones geométricas", "", "Cortes en coordenadas de la escena (m).", ""]

        def cortes_propuestos(nodo, nivel=0):
            prefijo = "  " * nivel + "- "
            if isinstance(nodo, str):
                return [prefijo + nodo]
            return [prefijo + f"**{nodo['eje']} = {nodo['pos_m']:.4f}** (menor, mayor)"] + [
                linea for lado in ("menor", "mayor") for linea in cortes_propuestos(nodo[lado], nivel + 1)
            ]

        s += cortes_propuestos(geometria["cortes"])
    else:
        s += ["", f"Saturación: {round(pr['saturacion'] * 100)} % de {pr['referencia_saturacion']}. Con holgura; sin necesidad de seccionar."]
    if pr["gastan_sin_aportar"]:
        s += ["", "**Gastan triángulos sin aportar curva** (candidatas a simplificar primero, sin perder detalle visible):"]
        s += [f"- {g['pieza']}: {g['tris']} tris, curvatura {g['curvatura']}" for g in pr["gastan_sin_aportar"]]
    if pr["faltan_detalle"]:
        s += ["", "**Grandes, planas y casi vacías** (candidatas a ganar detalle):"]
        s += [f"- {g['pieza']}: {g['area_m2']} m², {g['tris']} tris" for g in pr["faltan_detalle"]]
    s += ["", "## Cortes en los otros ejes", ""]
    for eje, cs in d["cortes_ejes"].items():
        s += [f"Perpendiculares a {eje} (posición en m → relleno de su caja): " +
              " · ".join(f"{c['pos']} → {c.get('relleno_de_su_caja', '-')}" for c in cs), ""]
    pf = d["perfil"]
    s += [f"## Perfil de proporciones a lo largo de {pf['eje_largo']}", "", "| Tramo (% del largo) | Ancho (m) | Ancho / máx | Alto (m) | Alto / máx |",
          "| ---: | ---: | ---: | ---: | ---: |"]
    s += [f"| {x['pos_pct']} | {x['ancho']} | {x['ancho_rel']} | {x['alto']} | {x['alto_rel']} |" for x in pf["tramos"]]
    s += ["", "## Bultos (vértices que se separan mucho de sus vecinos)", ""]
    s += [f"- {b['pieza']} en {b['pos_m']} m (desde la esquina mínima del modelo): {b['desviacion_mm']} mm"
          + (f", a {b['distancia_m']} m del anclaje «{b['cerca_de']}»" if "cerca_de" in b else "") for b in d["bultos"]] or ["Ninguno."]
    if d.get("anclajes"):
        s += ["", "## Anclajes (kit_cadena): radio declarado frente al palpado", "",
              "Si el palpado es mucho mayor, algo sobresale ahí; si sale vacío, el anclaje quedó fuera de la pieza.", "",
              "| Anclaje | Cadena | Radio declarado (m) | Radio palpado (m) | Rayos con eco (de 24) |", "| --- | --- | ---: | ---: | ---: |"]
        s += [f"| {a['anclaje']} | {a['cadena']} | {a['radio_declarado']} | {a['radio_palpado']} | {a['rayos_con_eco']} |" for a in d["anclajes"]]
    if d["ignorados"]:
        s += ["", f"Escenografía ignorada (no es el modelo): {', '.join(d['ignorados'][:8])}"]
    return "\n".join(s) + "\n"


def diferencias(a, b):
    """Lo que cambió entre dos palpados, en una línea por cosa."""
    out = []
    for k, f in (("piezas", lambda d: d["piezas"]), ("triángulos", lambda d: d["triangulos"]), ("flotantes", lambda d: len(d["flotantes"])),
                 ("área alineada con ejes", lambda d: d["superficie"]["area_alineada_con_ejes"]),
                 ("detalle", lambda d: d["reglas"]["detalle_minimo"]["valor"]), ("curvatura", lambda d: d["riqueza"]["curvatura"]), ("calidad", lambda d: d["presupuesto"]["calidad"]),
                 ("piezas mecánicas", lambda d: d["riqueza"]["piezas_mecanicas"]), ("situación del presupuesto", lambda d: d["presupuesto"]["situacion"]),
                 ("veredicto", lambda d: d["veredicto"])):
        if f(a) != f(b):
            out.append(f"{k}: {f(a)} → {f(b)}")
    return out or ["sin cambios que se noten al tacto"]


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")  # la consola de Windows no imprime braille ni flechas en cp1252
    ap = argparse.ArgumentParser()
    ap.add_argument("modelo", type=Path)
    ap.add_argument("--salida", type=Path)
    ap.add_argument("--tris", type=int, default=None, help="referencia del juego: avisa si se pasa, no hace fallar")
    ap.add_argument("--tris-max", type=int, default=None, help="único límite duro: falla si se pasa")
    ap.add_argument("--nivel", choices=("masas", "estandar", "heroe"), default="estandar", help="rango de detalle esperado")
    ap.add_argument("--eje-largo", choices=("x", "y"), help="eje longitudinal del perfil y de las secciones")
    ap.add_argument("--suelo-z", type=float)
    ap.add_argument("--modo-apoyo")
    ap.add_argument("--formato", choices=FORMATOS, default="braille_legado")
    ap.add_argument("--roi", metavar="ROI.json", help="ventanas de medida con --formato ascii_v2")
    ap.add_argument("--sonda", metavar="SONDA.json", help="sondas de distancia con --formato ascii_v2")
    ap.add_argument("--contrato", choices=("legado", "v2"), default="legado")
    ap.add_argument("--permitir-inconcluso", action="store_true")
    ap.add_argument("--taller", action="store_true", help="vigila el archivo y vuelve a palpar cuando cambia")
    a = ap.parse_args(argv)
    sal = a.salida or a.modelo.parent / "_tacto"
    opciones = dict(suelo_z=a.suelo_z, modo_apoyo=a.modo_apoyo, formato=a.formato, contrato=a.contrato,
                    roi=a.roi, sonda=a.sonda)
    d = palpar(a.modelo, sal, a.tris, a.nivel, a.tris_max, a.eje_largo, **opciones)
    print(f"TACTO {d['veredicto']}: {d['piezas']} piezas, {d['triangulos']} tris, flotantes {len(d['flotantes'])}, "
          f"área alineada {d['superficie']['area_alineada_con_ejes']}, detalle {d['reglas']['detalle_minimo']['valor']} → {sal / 'tacto.md'}")
    for causa in d.get("causas", []):
        print(causa)
    if not a.taller:
        resultado = d if "estado" in d else {"estado": {"FALLA": "FAIL"}.get(d["veredicto"], d["veredicto"])}
        return codigo_revision(resultado, a.contrato, a.permitir_inconcluso)
    visto = a.modelo.stat().st_mtime
    while True:  # modo taller: cada guardado del modelo se vuelve a palpar
        time.sleep(15)
        if a.modelo.stat().st_mtime != visto:
            visto = a.modelo.stat().st_mtime
            nuevo = palpar(a.modelo, sal, a.tris, a.nivel, a.tris_max, a.eje_largo, **opciones)
            print(time.strftime("%H:%M"), "·", " · ".join(diferencias(d, nuevo)), flush=True)
            d = nuevo


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        print(f"Error de tacto. {exc}", file=sys.stderr)
        sys.exit(2)
