"""CLI y API del visor. Python 3.12 solo necesita la biblioteca estándar."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from uuid import UUID, uuid4

if __package__:
    from .publicacion import aplicar_contrato, codigo_revision, hallazgo, huella_origen
else:
    from publicacion import aplicar_contrato, codigo_revision, hallazgo, huella_origen


CARPETA = Path(__file__).resolve().parent
BLENDER_INSTALADO = Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe")


def ejecutar_motor(*args, script="motor.py", modelo=None, codigos=(0,)):
    blender = os.environ.get("VISOR_BLENDER") or shutil.which("blender") or BLENDER_INSTALADO
    if not Path(blender).is_file() and not shutil.which(str(blender)):
        raise ValueError("No se encontró Blender. Indica su ejecutable con VISOR_BLENDER.")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2")
    proceso = subprocess.run(
        [str(blender), "-b", "--factory-startup", "--disable-autoexec", "-t", "2",
         "--python-exit-code", "1", *([str(modelo)] if modelo else []),
         "-P", str(CARPETA / script), "--", *map(str, args)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proceso.returncode not in codigos:
        raise RuntimeError(proceso.stdout.strip() or f"Blender salió con código {proceso.returncode}")
    return proceso.stdout


def revisar(ruta, salida=None, *, tipo=None, animacion=None, blend=None, referencia=None,
            escala_bvh=None, recorte=None, perfil=None, altura_px=None, camara_fija=False,
            solo_imagen=False, piezas=None, contrato="legado", permitir_inconcluso=False):
    """Crea la revisión y retorna el contenido de revision.json como diccionario."""
    ruta = Path(ruta).resolve()
    salida = Path(salida).resolve() if salida is not None else Path.cwd() / f"revision_{ruta.stem}"
    run_id = str(uuid4())
    args = ["revisar", ruta, "--salida", salida, "--run-id", run_id, "--contrato", contrato]
    opciones = dict(tipo=tipo, animacion=animacion, blend=blend, referencia=referencia,
                    escala_bvh=escala_bvh, perfil=perfil, altura_px=altura_px, piezas=piezas)
    for clave, valor in opciones.items():
        if valor is not None:
            args.extend(("--" + clave.replace("_", "-"), valor))
    if recorte is not None:
        args.extend(("--recorte", *recorte))
    if solo_imagen:
        args.append("--solo-imagen")
    if camara_fija:
        args.append("--camara-fija")
    if permitir_inconcluso:
        args.append("--permitir-inconcluso")
    ejecutar_motor(*args, codigos=(0, 1, 3))
    informe = json.loads((salida / "revision.json").read_text(encoding="utf-8"))
    if informe.get("run_id") != run_id:
        raise RuntimeError(f"La revisión de esta ejecución ({run_id}) ya no está en {salida}.")
    return informe


def contrato_geometria(informe, origen_sha256, fuente, causas, datos=None, *, contrato="legado"):
    datos = datos or {}
    hallazgos_motor = datos.get("hallazgos", [])
    informe["hallazgos"] = list(hallazgos_motor)
    for n, causa in enumerate(causas, 1):
        informe["hallazgos"].append(hallazgo(f"criterio_local:{n}", "FAIL", informe["tipo"],
                                             fuente, evidencia=causa))
    for h in hallazgos_motor:
        if h["estado"] == "FAIL":
            causas.append(f"{h['id']} · {h['categoria']}: {h['evidencia']}")
    if datos.get("estado") is not None:
        for clave in ("estado", "severidad_max", "motivo_unknown", "cobertura"):
            if clave in datos:
                informe[clave] = datos[clave]
    if causas:
        informe["estado"] = "FAIL"
        informe["causas"] = causas
    elif informe.get("estado", informe["veredicto"]) in ("FAIL", "FALLA"):
        # El estado agregado impide aprobar, pero hace falta evidencia para confirmar un defecto.
        informe["estado"] = "UNKNOWN"
        if not any(h["estado"] == "UNKNOWN" and h["obligatorio"] for h in hallazgos_motor):
            informe["motivo_unknown"] = informe.get("motivo_unknown") or f"{fuente} informó FAIL sin un hallazgo medido"
    aplicar_contrato(informe, origen_sha256, fuente=fuente, contrato=contrato)


def bloques_revision(informe, *, markdown=False):
    prefijo = "## " if markdown else ""
    bloques = []
    for titulo, clave in (("Causas", "causas"), ("Avisos", "avisos")):
        lineas = "\n".join(f"- {texto}" for texto in informe[clave])
        bloques.append(f"{prefijo}{titulo}\n\n{lineas or 'Ninguno.'}")
    return "\n\n".join(bloques)


def revisar_modelo(modelo, salida=None, tris=8000, *, suelo_z=None, modo_apoyo=None,
                   contrato="legado", permitir_inconcluso=False, formato="braille_legado",
                   roi=None, sonda=None):
    """Revisa un modelo 3D (.blend/.glb) con el taller de tacto: estructura, cajas, detalle, malla y proporciones.
    Escribe revision.json y revision.md con las mismas claves de veredicto y causas que las demás revisiones."""
    sys.path.insert(0, str(CARPETA.parent / "taller_tacto"))
    import tacto  # shortcut: acoplado al taller de tacto; si el visor se publica solo, copiar su núcleo aquí
    modelo = Path(modelo).resolve()
    origen_sha256 = huella_origen(modelo)
    salida = Path(salida).resolve() if salida is not None else modelo.parent / f"revision_{modelo.stem}"
    opciones = {k: v for k, v in dict(suelo_z=suelo_z, modo_apoyo=modo_apoyo, roi=roi, sonda=sonda).items()
                if v is not None}
    d = tacto.palpar(modelo, salida, tris, formato=formato, contrato=contrato, **opciones)
    causas = []
    if "estado" not in d:
        causas = [f"{k}: {({x: y for x, y in v.items() if x not in ('ok', 'cuales')})}"
                  for k, v in d["reglas"].items() if not v["ok"]]
    perfil = d["perfil"]["tramos"]
    avisos = []
    if d["bultos"]:
        avisos.append(f"{len(d['bultos'])} posibles bultos (el mayor, {d['bultos'][0]['desviacion_mm']} mm en {d['bultos'][0]['pieza']})")
    if d["ignorados"]:
        avisos.append("escenografía ignorada: " + ", ".join(d["ignorados"][:5]))
    pr = d["presupuesto"]
    avisos.append(f"calidad {pr['calidad']}/100 ({pr['sello']}); presupuesto orientativo {pr['sugerido'][0]}-{pr['sugerido'][1]} tris, el modelo está {pr['situacion']}")
    if pr["consejo_secciones"]:
        avisos.append("secciones: " + pr["consejo_secciones"])
    informe = {"tipo": "modelo", "veredicto": d["veredicto"], "causas": causas or ["Se cumplen los criterios medidos."], "avisos": avisos,
               "salida": str(salida), "piezas": d["piezas"], "triangulos": d["triangulos"], "medidas_m": d["medidas_m"],
               "area_alineada_con_ejes": d["superficie"]["area_alineada_con_ejes"], "calidad": pr["calidad"], "detalle": d["reglas"]["detalle_minimo"]["valor"],
               "perfil_tramos": len(perfil), "limite": "El taller no ve las losas inclinadas: un modelo de cajas con caras en diagonal pasa. Mira las fichas."}
    contrato_geometria(informe, origen_sha256, "tacto", causas, d, contrato=contrato)
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    texto = (f"# Revisión de modelo: {modelo.name} — {informe['veredicto']}\n\n"
             + bloques_revision(informe, markdown=True)
             + f"\n\nLímite: {informe['limite']}\n\nDetalle completo en `tacto.md`.\n")
    (salida / "revision.md").write_text(texto, encoding="utf-8")
    return informe


def revisar_deformacion(modelo, salida=None, *, angulo=45, maximo=48, poses=None, ejercicios=None, guardar=None,
                        contra=None, contrato="legado", permitir_inconcluso=False):
    """Mueve el esqueleto de un .blend (deformacion_blender.py) y mide lo que un modelo quieto no enseña: piel rasgada, hoyos y bultos nuevos,
    muescas del contorno. Con `contra` (el .npz que dejó `guardar` en la versión anterior) dice dónde esta versión tiene más hoyo.
    Escribe revision.json, revision.md y mapa_frente.png / mapa_espalda.png. Con ejercicios añade la lámina de poses anatómicas."""
    if poses is not None and ejercicios is not None:
        raise ValueError("--ejercicios y --poses son alternativas.")
    modelo = Path(modelo).resolve()
    origen_sha256 = huella_origen(modelo)
    salida = Path(salida).resolve() if salida is not None else modelo.parent / f"revision_mov_{modelo.stem}"
    args = [salida, "--angulo", angulo, "--maximo", maximo]
    for clave, valor in (("--poses", poses), ("--ejercicios", ejercicios), ("--guardar", guardar), ("--contra", contra)):
        if valor is not None:
            args += [clave, Path(valor).resolve()]
    salida.mkdir(parents=True, exist_ok=True)
    # primero el mapa anatómico, para que los cruces separen el contacto natural (pantorrilla contra muslo en la sentadilla) de la piel plegada
    con_mapa = salida / "con_regiones.blend"
    ejecutar_motor(con_mapa, salida, script="regiones_blender.py", modelo=modelo)
    ejecutar_motor(*args, script="deformacion_blender.py", modelo=con_mapa)
    d = json.loads((salida / "deformacion.json").read_text(encoding="utf-8"))
    biblioteca = d.get("ejercicios")
    causas, avisos = [], []
    detalles_causas = []
    for p in d["poses"]:
        e = p["estiramiento"]
        if e["aristas_rasgadas"]:
            causas.append(f"{p['nombre']}: {e['aristas_rasgadas']} aristas estiradas más de 3x y 3 cm (hasta {e['max_alargamiento_mm']} mm, cerca de {e['peor_en_reposo_m']} en reposo): piel rasgada o puente entre piezas")
        cr = p.get("cruces", {})
        falla_cruces = cr.get("nuevos", 0) >= 20 and cr.get("area_cm2", 0) >= 1
        if falla_cruces:
            causas.append(f"{p['nombre']}: {cr['nuevos']} pares de triángulos nuevos que se atraviesan (piel plegada sobre sí misma), el primero cerca de {cr.get('donde_en_reposo_m')} en reposo")
        defectos = cr.get("defectos", {})
        lista = defectos.get("lista", [])
        for defecto in lista:
            clase = defecto["clase"]
            pares = defecto["pares"]
            unidad = "par" if pares == 1 else "pares"
            area = f"{defecto['area_cm2']:.1f}".replace(".", ",")
            regiones = ", ".join(defecto.get("regiones", [])) or "sin identificar"
            linea = f"{p['nombre']}: cruce {clase} · {pares} {unidad} · {area} cm² · regiones: {regiones}"
            destino = detalles_causas if falla_cruces and clase in ("nuevo", "agravado") else avisos
            destino.append(linea)
        if defectos.get("lista_truncada"):
            avisos.append(f"{p['nombre']}: lista truncada de defectos de cruce ({len(lista)} publicados).")
        if biblioteca:
            a = p["anatomia"]
            tolerancia = biblioteca["tolerancia_apoyo_m"]
            for apoyo, z in a["apoyos_z_m"].items():
                if abs(z) > tolerancia:
                    causas.append(f"{p['nombre']}: el apoyo {apoyo} queda a {z * 100:.1f} cm del suelo.")
            if (a["penetracion_m"] or 0) > tolerancia:
                causas.append(f"{p['nombre']}: la malla penetra el suelo {a['penetracion_m'] * 100:.1f} cm.")
        c = p.get("contra_anterior")
        if c and c["hoyo_nuevo_mm"] >= 8 and c.get("area_peor_5mm_cm2", 0) >= 10:
            causas.append(f"{p['nombre']}: más hundida que la versión anterior, {c['hoyo_nuevo_mm']} mm en {c['hoyo_nuevo_en_reposo_m']} ({c.get('area_peor_5mm_cm2')} cm² de piel a más de 5 mm)")
        elif c and c["bulto_nuevo_mm"] >= 8:
            avisos.append(f"{p['nombre']}: bulto nuevo respecto a la anterior, {c['bulto_nuevo_mm']} mm en {c['bulto_nuevo_en_reposo_m']}")
    peores = sorted(d["poses"], key=lambda p: -p["relieve"]["ancho"]["hoyo_mm"])[:3]
    for p in peores:
        r = p["relieve"]["ancho"]
        avisos.append(f"mayor hoyo ancho en {p['nombre']}: {r['hoyo_mm']} mm en {r['hoyo_en_reposo_m']} (un pliegue natural también cuenta: mira el mapa)")
    for lado in ("I", "D"):
        for z, prof in d["reposo"][f"muescas_{lado}"]:
            if prof >= 0.006:
                avisos.append(f"muesca en el contorno {lado} a {z} m de altura: {prof * 1000:.0f} mm")
    informe = {"tipo": "deformacion", "veredicto": "FALLA" if causas else "PASS", "causas": causas or ["Sin piel rasgada ni hundimientos nuevos frente a la versión anterior."],
               "avisos": avisos, "salida": str(salida), "malla": d["malla"], "vertices": d["vertices"], "poses": len(d["poses"]),
               "con_comparacion": contra is not None, "laminas": d.get("laminas"),
               "limite": "Mide las poses indicadas o giros individuales en el barrido. El relieve aislado se avisa; --contra permite evaluar el cambio frente a otra versión."}
    if biblioteca:
        informe["ejercicios"] = biblioteca
        informe["modelo"] = str(modelo)
    contrato_geometria(informe, origen_sha256, "deformacion_blender", causas, d, contrato=contrato)
    # Las filas detallan el criterio por pose después de contabilizarlo una sola vez.
    informe["causas"].extend(detalles_causas)
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    texto = (f"# Revisión en movimiento: {modelo.name} — {informe['veredicto']}\n\n"
             + bloques_revision(informe, markdown=True)
             + "\n\nMapas: `mapa_frente.png` y `mapa_espalda.png` (azul hoyo, rojo bulto; orden en `revision.json`).\n\n"
             + f"Límite: {informe['limite']}\n")
    if biblioteca:
        texto += "\n[Lámina de las fases de ejercicio](lamina_ejercicios.png). Los giros, los límites y los apoyos están en [deformacion.json](deformacion.json).\n"
        if biblioteca["pendientes_de_columna"]:
            texto += "\nPendientes de columna: " + ", ".join(biblioteca["pendientes_de_columna"]) + ".\n"
    (salida / "revision.md").write_text(texto, encoding="utf-8")
    return informe


def revisar_soportes(modelo, salida=None, *, max_cuerpo=15.0, max_alto=40.0, max_alcance=2.0,
                    contrato="legado", permitir_inconcluso=False):
    """Cuánto cuerpo sostiene cada hueso (soportes_blender.py). FALLA si un hueso sostiene a la vez más de `max_cuerpo` % del área de piel con peso > 0,5 y una
    zona de más de `max_alto` % de la altura: medio cuerpo en un solo elemento (lo que pasó con el tronco del cuerpo base: 62 % de la altura). Manda la altura:
    el % de vértices engaña cuando hay piezas muy densas (manos, pies). Avisa de huesos que no sostienen
    nada y de huesos cuya piel llega a más de `max_alcance` veces su largo (tiran como una palanca)."""
    modelo = Path(modelo).resolve()
    origen_sha256 = huella_origen(modelo)
    salida = Path(salida).resolve() if salida is not None else modelo.parent / f"revision_soportes_{modelo.stem}"
    salida.mkdir(parents=True, exist_ok=True)
    ejecutar_motor(salida / "soportes.json", script="soportes_blender.py", modelo=modelo)
    d = json.loads((salida / "soportes.json").read_text(encoding="utf-8"))
    causas, avisos = [], []
    for nombre, h in sorted(d["huesos"].items(), key=lambda kv: -kv[1]["area_fuerte_pct"]):
        if h["vertices_pct"] == 0:
            avisos.append(f"{nombre}: no sostiene nada (hueso deformante sin peso)")
        elif h["area_fuerte_pct"] > max_cuerpo and h["alto_zona_pct"] > max_alto:
            causas.append(f"{nombre} sostiene solo el {h['area_fuerte_pct']} % de la piel en una zona de {h['alto_zona_m']} m ({h['alto_zona_pct']} % de la altura): "
                          "cuando se mueve, se mueve todo eso; divídelo (por ejemplo, una columna en varios huesos)")
        elif h["alcance_sobre_largo"] > max_alcance and h["area_fuerte_pct"] > 2:
            avisos.append(f"{nombre}: su piel llega a {h['alcance_sobre_largo']} veces su largo ({h['area_fuerte_pct']} % de la piel)")
    informe = {"tipo": "soportes", "veredicto": "FALLA" if causas else "PASS", "causas": causas or ["Ningún hueso sostiene medio cuerpo él solo."],
               "avisos": avisos, "salida": str(salida), "vertices": d["vertices"], "huesos": len(d["huesos"]),
               "limite": "Mide pesos en reposo, no la deformación: para eso, `deformacion`. Los porcentajes son de área de piel (no de vértices), con las mallas visibles."}
    contrato_geometria(informe, origen_sha256, "soportes_blender", causas, d, contrato=contrato)
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    tabla = "\n".join(f"| {n} | {h['area_fuerte_pct']} | {h.get('alto_zona_m', 0)} | {h.get('alcance_sobre_largo', 0)} |"
                      for n, h in sorted(d["huesos"].items(), key=lambda kv: -kv[1]["vertices_fuertes_pct"]))
    (salida / "revision.md").write_text(f"# Soportes: {modelo.name} — {informe['veredicto']}\n\n" + bloques_revision(informe, markdown=True)
                                        + "\n\n| hueso | % de piel > 0,5 | alto de la zona (m) | alcance / largo |\n|---|---|---|---|\n" + tabla
                                        + f"\n\nLímite: {informe['limite']}\n", encoding="utf-8")
    return informe


def revisar_rigido(modelo, salida=None, *, poses=None, ciclo=None, barrido=False, angulo=90.0, paso_deg=15.0,
                   umbral_mm=5.0, umbral_atasco_mm=2.0, min_rebote_cm=0.5, hueso_pelvis=None,
                   ignorar_hueso=(), ignorar_limites=False, suelo_z=None, armadura=None,
                   contrato="legado", permitir_inconcluso=False):
    """Revisa un modelo articulado de piezas rigidas (rigido_blender.py) sin requerir pesos de piel ni nombres humanos.
    Mide cruces entre piezas rigidas con profundidad exacta (mm), holguras y angulos de atasco por articulacion,
    y rebote de cadera / COM en ciclos multi-cuadro."""
    t0 = time.perf_counter()
    modelo = Path(modelo).resolve()
    origen_sha256 = huella_origen(modelo)
    salida = Path(salida).resolve() if salida is not None else modelo.parent / f"revision_rigido_{modelo.stem}"
    salida.mkdir(parents=True, exist_ok=True)
    args = [salida, "--angulo", angulo, "--paso-deg", paso_deg, "--umbral-mm", umbral_mm, "--umbral-atasco-mm", umbral_atasco_mm]
    if poses is not None:
        args += ["--poses", Path(poses).resolve()]
    if ciclo is not None:
        args += ["--ciclo", Path(ciclo).resolve()]
    if barrido:
        args.append("--barrido")
    if hueso_pelvis is not None:
        args += ["--hueso-pelvis", hueso_pelvis]
    for hueso in ignorar_hueso:
        args += ["--ignorar-hueso", hueso]
    if ignorar_limites:
        args.append("--ignorar-limites")
    if suelo_z is not None:
        args += ["--suelo-z", suelo_z]
    if armadura is not None:
        args += ["--armadura", armadura]
    ejecutar_motor(*args, script="rigido_blender.py", modelo=modelo)
    d = json.loads((salida / "rigido.json").read_text(encoding="utf-8"))
    duracion_s = round(time.perf_counter() - t0, 3)

    causas, avisos = [], []
    veredictos_poses = {}
    for p in d.get("poses", []):
        veredictos_poses[p["nombre"]] = p["veredicto"]
        if p["veredicto"] == "FALLA" and p["penetraciones"] and p["pares_sobre_umbral"]:
            peor = p["penetraciones"][0]
            causas.append(
                f"{p['nombre']}: {p['pares_sobre_umbral']} pares de piezas rigidas con penetracion >= {umbral_mm:.1f} mm "
                f"(max {p['max_penetracion_cm']:.2f} cm entre {peor['pieza_a']} [{peor['hueso_a']}] y {peor['pieza_b']} [{peor['hueso_b']}])"
            )
        elif p["veredicto"] == "PASS":
            avisos.append(f"{p['nombre']}: PASS (max penetracion {p['max_penetracion_mm']:.1f} mm, {p['pares_penetracion']} pares nuevos)")
        if p["pares_agarre"]:
            avisos.append(f"{p['nombre']}: {p['pares_agarre']} contactos de agarre (huesos de mano excluidos del fallo)")

    cic = d.get("ciclo")
    if cic is not None:
        if cic["max_penetracion_ciclo_mm"] >= umbral_mm:
            pc = cic["peor_cruce_ciclo"]
            causas.append(
                f"ciclo {cic['etiqueta']}: penetracion de {pc['profundidad_cm']:.2f} cm en fotograma {pc['fotograma']} "
                f"({pc['pieza_a']} <-> {pc['pieza_b']})"
            )
        if cic["penetracion_suelo_cm"] > 2.0:
            causas.append(f"ciclo {cic['etiqueta']}: el modelo penetra el suelo {cic['penetracion_suelo_cm']:.2f} cm.")
        if min_rebote_cm > 0 and cic["pelvis_vertical_cm"] < min_rebote_cm:
            causas.append(
                f"ciclo {cic['etiqueta']}: rebote vertical de cadera insuficiente ({cic['pelvis_vertical_cm']:.2f} cm < {min_rebote_cm:.2f} cm; "
                f"COM vertical {cic['com_vertical_cm']:.2f} cm)"
            )
        else:
            avisos.append(
                f"ciclo {cic['etiqueta']}: rebote cadera {cic['pelvis_vertical_cm']:.2f} cm, "
                f"COM vertical {cic['com_vertical_cm']:.2f} cm, COM lateral {cic['com_lateral_cm']:.2f} cm"
            )

    bar = d.get("barrido")
    if bar is not None and bar.get("articulacion_mas_restrictiva"):
        r = bar["articulacion_mas_restrictiva"]
        avisos.append(
            f"barrido de holguras: primera articulacion en atascarse {r['hueso']} (eje {r['eje']}, {r['angulo_deg']} deg): "
            f"{r['pieza_hija']} <-> {r['pieza_otra']} ({r['profundidad_mm']:.1f} mm)"
        )

    if d.get("piezas_ocultas_ignoradas"):
        avisos.append(f"{d['piezas_ocultas_ignoradas']} mallas ocultas o archivadas ignoradas (no son escenografia)")

    falla_legada = d.get("estado") is None and "FALLA" in veredictos_poses.values()
    informe = {
        "tipo": "rigido",
        "veredicto": "FALLA" if causas or falla_legada else "PASS",
        "veredictos_poses": veredictos_poses,
        "causas": causas or ["Sin penetraciones rigidas sobre umbral ni anomalias de ciclo."],
        "avisos": avisos,
        "salida": str(salida),
        "armadura": d["armadura"],
        "huesos": d["huesos"],
        "piezas_rigidas": d["piezas_rigidas"],
        "piezas_cerradas": d["piezas_cerradas"],
        "pares_reposo": d["reposo"]["pares_contacto_inicial"],
        "duracion_s": duracion_s,
        "tiempos_motor_s": d["tiempos_s"],
        "limite": "Descuenta contactos ya presentes en reposo (pasadores, pistones y asientos). En mallas abiertas la profundidad es una estimacion de plano de triangulo; en el barrido cada hueso gira por separado.",
    }
    contrato_geometria(informe, origen_sha256, "rigido_blender", causas, d, contrato=contrato)
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")

    lineas = [
        f"# Revision rigida: {modelo.name} — {informe['veredicto']}",
        "",
        f"Armadura: `{d['armadura']}` ({d['huesos']} huesos, {d['piezas_rigidas']} piezas rigidas visibles, {d['piezas_cerradas']} cerradas; tiempo total {duracion_s:.2f} s).",
        "",
        bloques_revision(informe, markdown=True),
    ]
    if d.get("poses"):
        lineas += ["", "## Poses evaluadas", "", "| Pose | Veredicto | Max penetracion (cm) | Pares >= umbral | Peor par |",
                   "| --- | --- | ---: | ---: | --- |"]
        for p in d["poses"]:
            peor = f"{p['penetraciones'][0]['pieza_a']} <-> {p['penetraciones'][0]['pieza_b']}" if p["penetraciones"] else "ninguno"
            lineas.append(f"| {p['nombre']} | {p['veredicto']} | {p['max_penetracion_cm']:.2f} | {p['pares_sobre_umbral']} | {peor} |")
    if cic is not None:
        lineas += [
            "", "## Ciclo de movimiento", "",
            f"- Clip: `{cic['etiqueta']}` ({cic['fotogramas']} cuadros a {cic['fps']:.0f} fps, masas: {cic['fuente_masas']}, {cic['masa_total_kg']} kg)",
            f"- Rebote vertical pelvis (ventana estable): **{cic['pelvis_vertical_cm']:.2f} cm** (total {cic['pelvis_vertical_total_cm']:.2f} cm)",
            f"- Excursion COM: vertical **{cic['com_vertical_cm']:.2f} cm**, lateral **{cic['com_lateral_cm']:.2f} cm**",
            f"- Suelo min Z: {cic['suelo_min_z_cm']:.2f} cm · Max penetracion en ciclo: {cic['max_penetracion_ciclo_mm']:.1f} mm",
        ]
    if bar is not None:
        lineas += ["", "## Holgura y primer atasco por articulacion", "",
                   "| Hueso | Holgura reposo (mm) | Primer atasco | Piezas que chocan |",
                   "| --- | ---: | ---: | --- |"]
        for a in bar["articulaciones"]:
            hol = f"{a['holgura_reposo_mm']:.1f}" if a["holgura_reposo_mm"] is not None else "n/d"
            det = a["primer_atasco_detalle"]
            at = f"{det['angulo_deg']}° ({a['primer_atasco_eje']})" if det else f"> ±{bar['angulo_max_deg']:.0f}°"
            par = f"{det['pieza_hija']} <-> {det['pieza_otra']} ({det['profundidad_mm']:.1f} mm)" if det else "libre en rango"
            lineas.append(f"| {a['hueso']} | {hol} | {at} | {par} |")
    lineas += ["", f"Limite: {informe['limite']}", "", "Datos completos en `rigido.json`.", ""]
    (salida / "revision.md").write_text("\n".join(lineas), encoding="utf-8")
    return informe


def id_ejecucion(valor):
    try:
        uuid = UUID(valor)
        if uuid.version == 4:
            return str(uuid)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("El identificador de ejecución debe ser un UUID4.")


def argumentos(argv=None, *, motor=False):
    parser = argparse.ArgumentParser(description="Revisa vídeo, imagen o audio del laboratorio.")
    comandos = parser.add_subparsers(dest="comando", required=True)
    revision = comandos.add_parser("revisar", help="genera revision.json, revisión Markdown y láminas")
    revision.add_argument("ruta", type=Path)
    revision.add_argument("--salida", type=Path)
    revision.add_argument("--tipo", help="intención del movimiento o uso esperado del WAV")
    revision.add_argument("--animacion", type=Path, help="manifiesto o serie de poses")
    revision.add_argument("--blend", type=Path, help="escena con la acción a evaluar")
    revision.add_argument("--referencia", type=Path, help="BVH completo para la comparación")
    revision.add_argument("--escala-bvh", type=float, help="metros por unidad del BVH externo")
    revision.add_argument("--recorte", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"))
    revision.add_argument("--perfil", choices=("izquierda", "derecha"), help="hacia dónde mira en píxeles")
    revision.add_argument("--altura-px", type=float, help="altura de pie en la cámara del vídeo")
    revision.add_argument("--camara-fija", action="store_true", help="permite medir deriva 2D sobre el suelo")
    revision.add_argument("--solo-imagen", action="store_true", help="omite los datos 3D del vídeo")
    revision.add_argument("--piezas", type=int, help="recuento del modelo de la ficha si se conoce")
    if motor:
        revision.add_argument("--run-id", type=id_ejecucion, help=argparse.SUPPRESS)
    mod = comandos.add_parser("modelo", help="revisa un modelo 3D con el taller de tacto")
    mod.add_argument("ruta", type=Path)
    mod.add_argument("--salida", type=Path)
    mod.add_argument("--tris", type=int, default=8000)
    mod.add_argument("--suelo-z", type=float)
    mod.add_argument("--modo-apoyo")
    mod.add_argument("--formato", choices=("braille_legado", "ascii_v2"), default="braille_legado")
    mod.add_argument("--roi", metavar="ROI.json", help="ventanas de medida con --formato ascii_v2")
    mod.add_argument("--sonda", metavar="SONDA.json", help="sondas de distancia con --formato ascii_v2")
    mov = comandos.add_parser("deformacion", help="mueve el esqueleto de un .blend y mide piel rasgada, hoyos y bultos")
    mov.add_argument("ruta", type=Path)
    mov.add_argument("--salida", type=Path)
    mov.add_argument("--angulo", type=float, default=45)
    mov.add_argument("--maximo", type=int, default=48, help="tope de poses del barrido")
    fuente = mov.add_mutually_exclusive_group()
    fuente.add_argument("--poses", type=Path, help="JSON con giros locales de huesos en vez del barrido")
    fuente.add_argument("--ejercicios", type=Path, metavar="BIBLIOTECA.json", help="resuelve y mide todas las fases anatómicas y genera su lámina")
    mov.add_argument("--guardar", type=Path, help="deja el relieve por vértice (.npz) para comparar la próxima versión")
    mov.add_argument("--contra", type=Path, help=".npz de la versión anterior: dice dónde esta tiene más hoyo")
    sop = comandos.add_parser("soportes", help="cuánto cuerpo sostiene cada hueso de un .blend")
    sop.add_argument("ruta", type=Path)
    sop.add_argument("--salida", type=Path)
    rig = comandos.add_parser("rigido", help="revisa piezas rigidas articuladas: penetraciones, holguras y rebote de cadera/COM")
    rig.add_argument("ruta", type=Path)
    rig.add_argument("--salida", type=Path)
    rig.add_argument("--poses", type=Path, help="JSON con poses (matrices_mundo o rotaciones_deg/giros)")
    rig.add_argument("--ciclo", type=Path, help="JSON con fotogramas de un ciclo para medir rebote de cadera, COM y cruces")
    rig.add_argument("--barrido", action="store_true", help="barre cada articulacion en X/Y/Z para medir holguras y angulo de atasco")
    rig.add_argument("--angulo", type=float, default=90.0, help="angulo maximo del barrido en grados")
    rig.add_argument("--paso-deg", type=float, default=15.0, help="paso angular del barrido en grados")
    rig.add_argument("--umbral-mm", type=float, default=5.0, help="penetracion minima (mm) para marcar FALLA")
    rig.add_argument("--umbral-atasco-mm", type=float, default=2.0, help="penetracion minima (mm) para declarar atasco en el barrido")
    rig.add_argument("--min-rebote-cm", type=float, default=0.5, help="rebote vertical minimo de pelvis (cm) en un ciclo; 0 desactiva")
    rig.add_argument("--hueso-pelvis", type=str, help="nombre del hueso de pelvis para el ciclo (si no se autodetecta)")
    rig.add_argument("--ignorar-hueso", action="append", default=[])
    rig.add_argument("--ignorar-limites", action="store_true")
    rig.add_argument("--suelo-z", type=float)
    rig.add_argument("--armadura")
    for comando in (revision, mod, mov, sop, rig):
        comando.add_argument("--contrato", choices=("legado", "v2"), default="legado")
        comando.add_argument("--permitir-inconcluso", action="store_true")
    bucle = comandos.add_parser("bucle", help="repite un MP4 por ciclos completos")
    bucle.add_argument("ruta", type=Path)
    bucle.add_argument("salida", type=Path)
    bucle.add_argument("--minimo", type=float, default=8.0)
    secuencia = comandos.add_parser("secuencia", help="encadena MP4 de igual tamaño y cadencia")
    secuencia.add_argument("salida", type=Path)
    secuencia.add_argument("rutas", nargs="+", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = argumentos(argv)
    try:
        if args.comando == "modelo":
            informe = revisar_modelo(args.ruta, args.salida, args.tris, suelo_z=args.suelo_z,
                                     modo_apoyo=args.modo_apoyo, formato=args.formato, contrato=args.contrato,
                                     roi=args.roi, sonda=args.sonda)
            print(f"{informe['veredicto']} · {informe['salida']}")
            print(bloques_revision(informe))
            return codigo_revision(informe, args.contrato, args.permitir_inconcluso)
        if args.comando == "soportes":
            informe = revisar_soportes(args.ruta, args.salida, contrato=args.contrato)
            print(f"{informe['veredicto']} · {informe['salida']}")
            print(bloques_revision(informe))
            return codigo_revision(informe, args.contrato, args.permitir_inconcluso)
        if args.comando == "rigido":
            informe = revisar_rigido(
                args.ruta, args.salida, poses=args.poses, ciclo=args.ciclo, barrido=args.barrido,
                angulo=args.angulo, paso_deg=args.paso_deg, umbral_mm=args.umbral_mm,
                umbral_atasco_mm=args.umbral_atasco_mm, min_rebote_cm=args.min_rebote_cm,
                hueso_pelvis=args.hueso_pelvis,
                ignorar_hueso=args.ignorar_hueso, ignorar_limites=args.ignorar_limites,
                suelo_z=args.suelo_z, armadura=args.armadura, contrato=args.contrato,
            )
            print(f"{informe['veredicto']} · {informe['salida']} · {informe['duracion_s']:.2f} s")
            print(bloques_revision(informe))
            return codigo_revision(informe, args.contrato, args.permitir_inconcluso)
        if args.comando == "deformacion":
            informe = revisar_deformacion(args.ruta, args.salida, angulo=args.angulo, maximo=args.maximo, poses=args.poses,
                                          ejercicios=args.ejercicios, guardar=args.guardar, contra=args.contra,
                                          contrato=args.contrato)
            print(f"{informe['veredicto']} · {informe['salida']}")
            print(bloques_revision(informe))
            return codigo_revision(informe, args.contrato, args.permitir_inconcluso)
        if not (CARPETA / "motor.py").exists():
            print("La revisión de vídeo, imagen y audio no forma parte de esta publicación: usa modelo, deformacion, soportes o rigido.")
            return 2
        if args.comando != "revisar":
            salida = ejecutar_motor(*argv)
            print(next(linea for linea in salida.splitlines() if linea.startswith("MP4 ")))
            return 0
        opciones = vars(args).copy()
        opciones.pop("comando")
        informe = revisar(**opciones)
        print(f"{informe['veredicto']} · {informe['salida']}")
        for causa in informe["causas"]:
            print(f"- {causa}")
        if "regla_video" in informe:
            duracion = informe["regla_video"]
            print(f"Duración de revisión {duracion['veredicto']} · {duracion['duracion_s']:.3f} s")
        return codigo_revision(informe, args.contrato, args.permitir_inconcluso)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Error del visor. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
