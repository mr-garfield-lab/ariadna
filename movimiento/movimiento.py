"""Revisión en movimiento para modelos con esqueleto (Ariadna): piel rasgada, hoyos y bultos, cruces, soportes y receta de capas.
  py -3.12 movimiento.py deformacion MODELO.blend [--salida CARPETA] [--poses poses.json] [--guardar ref.npz] [--contra ref.npz]
  py -3.12 movimiento.py soportes MODELO.blend [--salida CARPETA]
  py -3.12 movimiento.py receta RECETA.json
Escribe revision.json y revision.md con veredicto PASS/FALLA y motivos. Código de salida: 0 = PASS, 1 = FALLA, 2 = no se pudo revisar.
Usa Blender en segundo plano: el de ARIADNA_BLENDER, o `blender` del PATH. Ver LEEME.md."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
BLENDER = os.environ.get("ARIADNA_BLENDER") or shutil.which("blender") or "blender"


def ejecutar_motor(*args, script, modelo=None):
    p = subprocess.run([BLENDER, "-b", *([str(modelo)] if modelo else []), "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
                        "-P", str(CARPETA / script), "--", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise RuntimeError(p.stdout.strip()[-3000:] or f"Blender salió con código {p.returncode}")
    return p.stdout


def revisar_deformacion(modelo, salida=None, *, angulo=45, maximo=48, poses=None, ejercicios=None, guardar=None, contra=None):
    """Mueve el esqueleto de un .blend (deformacion_blender.py) y mide lo que un modelo quieto no enseña: piel rasgada, hoyos y bultos nuevos,
    muescas del contorno. Con `contra` (el .npz que dejó `guardar` en la versión anterior) dice dónde esta versión tiene más hoyo.
    Escribe revision.json, revision.md y mapa_frente.png / mapa_espalda.png. Con ejercicios añade la lámina de poses anatómicas."""
    if poses is not None and ejercicios is not None:
        raise ValueError("--ejercicios y --poses son alternativas.")
    modelo = Path(modelo).resolve()
    salida = Path(salida).resolve() if salida is not None else modelo.parent / f"revision_mov_{modelo.stem}"
    args = [salida, "--angulo", angulo, "--maximo", maximo]
    for clave, valor in (("--poses", poses), ("--ejercicios", ejercicios), ("--guardar", guardar), ("--contra", contra)):
        if valor is not None:
            args += [clave, Path(valor).resolve()]
    # shortcut: se pasa el .blend a Blender antes de --factory-startup, que lo desactiva; ejecutar_motor lo pone después del -b
    salida.mkdir(parents=True, exist_ok=True)
    # primero el mapa anatómico, para que los cruces separen el contacto natural (pantorrilla contra muslo en la sentadilla) de la piel plegada
    con_mapa = salida / "con_regiones.blend"
    ejecutar_motor(con_mapa, salida, script="regiones_blender.py", modelo=modelo)
    ejecutar_motor(*args, script="deformacion_blender.py", modelo=con_mapa)
    d = json.loads((salida / "deformacion.json").read_text(encoding="utf-8"))
    biblioteca = d.get("ejercicios")
    causas, avisos = [], []
    for p in d["poses"]:
        e = p["estiramiento"]
        if e["aristas_rasgadas"]:
            causas.append(f"{p['nombre']}: {e['aristas_rasgadas']} aristas estiradas más de 3x y 3 cm (hasta {e['max_alargamiento_mm']} mm, cerca de {e['peor_en_reposo_m']} en reposo): piel rasgada o puente entre piezas")
        cr = p.get("cruces", {})
        if cr.get("nuevos", 0) >= 20 and cr.get("area_cm2", 0) >= 1:  # la piel se pliega sobre sí misma (solapas): no estira aristas, así que «rasgadas» no lo ve
            causas.append(f"{p['nombre']}: {cr['nuevos']} pares de triángulos nuevos que se atraviesan (piel plegada sobre sí misma), el primero cerca de {cr.get('donde_en_reposo_m')} en reposo")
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
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    texto = (f"# Revisión en movimiento: {modelo.name} — {informe['veredicto']}\n\n"
             + "\n".join(f"- {c}" for c in informe["causas"] + avisos)
             + "\n\nMapas: `mapa_frente.png` y `mapa_espalda.png` (azul hoyo, rojo bulto; orden en `revision.json`).\n\n"
             + f"Límite: {informe['limite']}\n")
    if biblioteca:
        texto += "\n[Lámina de las fases de ejercicio](lamina_ejercicios.png). Los giros, los límites y los apoyos están en [deformacion.json](deformacion.json).\n"
        if biblioteca["pendientes_de_columna"]:
            texto += "\nPendientes de columna: " + ", ".join(biblioteca["pendientes_de_columna"]) + ".\n"
    (salida / "revision.md").write_text(texto, encoding="utf-8")
    return informe


def revisar_soportes(modelo, salida=None, *, max_cuerpo=15.0, max_alto=40.0, max_alcance=2.0):
    """Cuánto cuerpo sostiene cada hueso (soportes_blender.py). FALLA si un hueso sostiene a la vez más de `max_cuerpo` % del área de piel con peso > 0,5 y una
    zona de más de `max_alto` % de la altura: medio cuerpo en un solo elemento (lo que pasó con el tronco del cuerpo base: 62 % de la altura). Manda la altura:
    el % de vértices engaña cuando hay piezas muy densas (manos, pies). Avisa de huesos que no sostienen
    nada y de huesos cuya piel llega a más de `max_alcance` veces su largo (tiran como una palanca)."""
    modelo = Path(modelo).resolve()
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
    (salida / "revision.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    tabla = "\n".join(f"| {n} | {h['area_fuerte_pct']} | {h.get('alto_zona_m', 0)} | {h.get('alcance_sobre_largo', 0)} |"
                      for n, h in sorted(d["huesos"].items(), key=lambda kv: -kv[1]["vertices_fuertes_pct"]))
    (salida / "revision.md").write_text(f"# Soportes: {modelo.name} — {informe['veredicto']}\n\n" + "\n".join(f"- {c}" for c in informe["causas"] + avisos)
                                        + "\n\n| hueso | % de piel > 0,5 | alto de la zona (m) | alcance / largo |\n|---|---|---|---|\n" + tabla
                                        + f"\n\nLímite: {informe['limite']}\n", encoding="utf-8")
    return informe


def main(argv=None):
    a = argparse.ArgumentParser(description="Revisión en movimiento (Ariadna)")
    c = a.add_subparsers(dest="comando", required=True)
    d = c.add_parser("deformacion", help="mueve el esqueleto y mide piel rasgada, hoyos, bultos y cruces")
    d.add_argument("ruta", type=Path)
    d.add_argument("--salida", type=Path)
    d.add_argument("--angulo", type=float, default=45)
    d.add_argument("--maximo", type=int, default=48)
    d.add_argument("--poses", type=Path)
    d.add_argument("--guardar", type=Path)
    d.add_argument("--contra", type=Path)
    s = c.add_parser("soportes", help="cuánto cuerpo sostiene cada hueso")
    s.add_argument("ruta", type=Path)
    s.add_argument("--salida", type=Path)
    r = c.add_parser("receta", help="reconstruye un modelo aplicando capas y comprueba cada una")
    r.add_argument("ruta", type=Path)
    args = a.parse_args(argv)
    try:
        if args.comando == "receta":
            sys.path.insert(0, str(CARPETA))
            import receta
            return receta.main([str(args.ruta)])
        if args.comando == "soportes":
            informe = revisar_soportes(args.ruta, args.salida)
        else:
            informe = revisar_deformacion(args.ruta, args.salida, angulo=args.angulo, maximo=args.maximo, poses=args.poses,
                                          guardar=args.guardar, contra=args.contra)
        print(f"{informe['veredicto']} · {informe['salida']}")
        for linea in informe["causas"] + informe["avisos"]:
            print(f"- {linea}")
        return 0 if informe["veredicto"] == "PASS" else 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Error. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
