"""Área de trabajo efímera con los mismos permisos que la carpeta de salida."""

from contextlib import contextmanager
import hashlib
import json
import os
import re
from uuid import uuid4


NOMBRE_PROFUNDIDAD = r"profundidad_[a-z0-9_]+\.json"
HUELLA_SHA256 = r"[0-9a-fA-F]{64}"


def huella_origen(ruta):
    with ruta.open("rb") as archivo:
        return hashlib.file_digest(archivo, "sha256").hexdigest()


def hallazgo(ident, estado, categoria, fuente, *, medida=None, unidad=None,
             limite=None, cobertura=None, evidencia=None, obligatorio=True,
             motivo_unknown=None):
    datos = {"id": ident, "obligatorio": obligatorio, "estado": estado,
             "severidad": {"FAIL": "CRITICAL", "UNKNOWN": "WARNING",
                           "WARNING": "WARNING", "PASS": "INFO"}[estado],
             "categoria": categoria, "medida": medida, "unidad": unidad,
             "limite": limite, "fuente": fuente, "cobertura": cobertura,
             "evidencia": evidencia}
    if estado == "UNKNOWN":
        datos.update(medida=None, unidad=None,
                     motivo_unknown=motivo_unknown or categoria or "cobertura_insuficiente")
    return datos


def aplicar_contrato(informe, origen_sha256, *, run_id=None, fuente=None, contrato="legado"):
    estados = ("PASS", "WARNING", "UNKNOWN", "FAIL")
    severidades = ("INFO", "WARNING", "CRITICAL")
    hallazgos = [dict(h) for h in informe.get("hallazgos", [])]
    estado = informe.get("estado")
    if estado is None:
        estado = {"FALLA": "FAIL", "UNKNOWN": "UNKNOWN"}.get(informe["veredicto"], "PASS")
    estados_hallazgos = [h["estado"] for h in hallazgos
                         if h["estado"] != "UNKNOWN" or h["obligatorio"]]
    estado = max([estado, *estados_hallazgos], key=estados.index)
    if not hallazgos or (estado in ("FAIL", "UNKNOWN") and estado not in estados_hallazgos):
        hallazgos.append(hallazgo("resultado", estado, informe["tipo"], fuente,
                                  cobertura=informe.get("cobertura"), evidencia=informe["causas"],
                                  motivo_unknown=informe.get("motivo_unknown") or "cobertura_insuficiente"))
    inconclusos = []
    for h in hallazgos:
        if h["estado"] == "UNKNOWN":
            h.update(severidad="WARNING", medida=None, unidad=None,
                     motivo_unknown=h.get("motivo_unknown") or h.get("categoria") or "cobertura_insuficiente")
            if h["obligatorio"]:
                inconclusos.append(h)
    severidad = max((h["severidad"] for h in hallazgos), key=severidades.index)
    motivo = None
    if inconclusos:
        motivo = informe.get("motivo_unknown") or inconclusos[0]["motivo_unknown"]
        prefijo = "INCONCLUSO:" if contrato == "legado" else "Evaluación inconclusa:"
        causas = [] if estado == "UNKNOWN" else list(informe["causas"])
        causas.extend(f"{prefijo} {h['motivo_unknown']}" for h in inconclusos)
        informe["causas"] = list(dict.fromkeys(causas))
    resumen = {"defectos_confirmados": sum(h["estado"] == "FAIL" for h in hallazgos),
               "inconclusos": len(inconclusos),
               "avisos": sum(h["severidad"] == "WARNING" for h in hallazgos)}
    # El motor multimedia utiliza su resumen textual al renderizar revision.md.
    clave_resumen = "resumen_contrato" if isinstance(informe.get("resumen"), str) else "resumen"
    informe[clave_resumen] = resumen
    informe.update(version_esquema="2.0", run_id=run_id or str(uuid4()),
                   origen_sha256=origen_sha256, estado=estado,
                   veredicto="PASS" if estado in ("PASS", "WARNING") else "FALLA",
                   severidad_max=severidad, motivo_unknown=motivo, hallazgos=hallazgos)
    return informe


def codigo_revision(informe, contrato="legado", permitir_inconcluso=False):
    estado = informe["estado"]
    if estado == "UNKNOWN" and contrato == "v2":
        return 0 if permitir_inconcluso else 3
    return 1 if estado in ("FAIL", "UNKNOWN") else 0


@contextmanager
def archivos_temporales(carpeta, prefijo):
    carpeta.mkdir(parents=True, exist_ok=True)
    temporal = carpeta / f".{prefijo}_{uuid4().hex}"
    temporal.mkdir()
    try:
        yield temporal
    finally:
        for archivo in temporal.iterdir():
            archivo.unlink()
        temporal.rmdir()


@contextmanager
def publicacion_exclusiva(cerrojo):
    efimero = getattr(os, "O_TEMPORARY", 0)
    try:
        descriptor = os.open(cerrojo, os.O_CREAT | os.O_EXCL | os.O_RDWR | efimero, 0o600)
    except FileExistsError as exc:
        raise RuntimeError(f"Otra ejecución está publicando en {cerrojo.parent}. Usa una salida distinta o reintenta.") from exc
    try:
        yield
    finally:
        os.close(descriptor)
        if not efimero:
            cerrojo.unlink()


def _indice_profundidad(informe, *, estricto):
    if "ascii_v2" not in informe:
        return {}
    ascii_v2 = informe["ascii_v2"]
    indice = ascii_v2.get("profundidad") if isinstance(ascii_v2, dict) else None
    if not isinstance(indice, dict):
        if estricto:
            raise ValueError("Falta el índice ascii_v2.profundidad de tacto.json.")
        return {}
    entradas = {}
    for vista, entrada in indice.items():
        nombre = entrada.get("archivo") if isinstance(entrada, dict) else None
        huella = entrada.get("sha256") if isinstance(entrada, dict) else None
        if (isinstance(nombre, str) and re.fullmatch(NOMBRE_PROFUNDIDAD, nombre)
                and isinstance(huella, str) and re.fullmatch(HUELLA_SHA256, huella)):
            if nombre not in entradas:
                entradas[nombre] = huella.lower()
                continue
            if not estricto:
                entradas[nombre] = None
        if estricto:
            raise ValueError(f"Entrada inválida o repetida en el índice de profundidad: {vista!r}.")
    return entradas


def _coincide_huella(ruta, huella):
    try:
        return not ruta.is_symlink() and ruta.is_file() and huella_origen(ruta) == huella
    except OSError:
        return False


def publicar_tacto(temporal, salida):
    with publicacion_exclusiva(salida / ".publicacion_en_curso"):
        indice_nuevo = temporal / "tacto.json"
        if indice_nuevo.is_symlink() or not indice_nuevo.is_file():
            raise ValueError("Falta el archivo tacto.json para publicar.")
        informe = json.loads(indice_nuevo.read_text(encoding="utf-8"))
        if not isinstance(informe, dict):
            raise ValueError("tacto.json debe contener un objeto JSON.")
        nuevos = _indice_profundidad(informe, estricto=True)
        for nombre, huella in nuevos.items():
            if not _coincide_huella(temporal / nombre, huella):
                raise ValueError(f"Falta {nombre} o su SHA-256 difiere del índice de tacto.json.")
        texto = temporal / "tacto.md"
        if texto.is_symlink() or not texto.is_file():
            raise ValueError("Falta tacto.md para publicar.")

        anterior = salida / "tacto.json"
        previo = {}
        if not anterior.is_symlink() and anterior.is_file():
            try:
                previo = json.loads(anterior.read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError):
                pass
        indice_anterior = _indice_profundidad(previo, estricto=False) if isinstance(previo, dict) else {}
        propias = {nombre for nombre, huella in indice_anterior.items()
                   if huella and _coincide_huella(salida / nombre, huella)}
        for nombre in nuevos:
            if nombre not in propias and os.path.lexists(salida / nombre):
                raise ValueError(f"Ya existe {nombre} y el índice anterior no acredita su huella.")

        # Retirar primero el índice anterior y publicar al final el índice de la ejecución nueva.
        anteriores = ("tacto.json", "tacto.md", *sorted(propias))
        respaldo = temporal.with_name(f"{temporal.name}_anterior")
        respaldo.mkdir()
        retirados, publicados = [], []
        try:
            for nombre in anteriores:
                archivo = salida / nombre
                if archivo.is_file() or archivo.is_symlink():
                    archivo.replace(respaldo / nombre)
                    retirados.append(nombre)
            for nombre in (*nuevos, "tacto.md", "tacto.json"):
                (temporal / nombre).replace(salida / nombre)
                publicados.append(nombre)
        except OSError:
            for nombre in reversed(publicados):
                (salida / nombre).replace(temporal / nombre)
            for nombre in reversed(retirados):
                (respaldo / nombre).replace(salida / nombre)
            respaldo.rmdir()
            raise
        for archivo in respaldo.iterdir():
            archivo.unlink()
        respaldo.rmdir()


def publicar_revision(temporal, carpeta, artefactos):
    with publicacion_exclusiva(carpeta / ".publicacion_en_curso"):
        # El JSON actúa como marca de revisión completa. Se publica después de sus evidencias.
        for nombre in ("revision.json", "revision.md"):
            (carpeta / nombre).unlink(missing_ok=True)
        for nombre in (*artefactos, "revision.md", "revision.json"):
            (temporal / nombre).replace(carpeta / nombre)
