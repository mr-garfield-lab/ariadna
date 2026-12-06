"""Dibujo de láminas para leer en la revisión y en el móvil."""

from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


FONDO = "#171d25"
TINTA = "#edf2f6"
SECUNDARIO = "#b9c5d1"
JPG_MAX_BYTES = 250_000


@lru_cache(maxsize=12)
def fuente(tam):
    windows = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for candidato in ("DejaVuSans.ttf", windows / "segoeui.ttf", windows / "arial.ttf"):
        try:
            return ImageFont.truetype(candidato, tam)
        except OSError:
            continue
    return ImageFont.load_default(size=tam)


def ajustar(imagen, ancho, alto):
    return ImageOps.pad(imagen.convert("RGB"), (ancho, alto), Image.Resampling.LANCZOS, FONDO)


def jpg_movil(imagen, ruta):
    escala = imagen
    while True:
        for calidad in (88, 78, 68, 58, 48):
            buffer = BytesIO()
            escala.save(buffer, format="JPEG", quality=calidad, optimize=True, progressive=True)
            if buffer.tell() < JPG_MAX_BYTES:
                ruta.write_bytes(buffer.getvalue())
                return buffer.tell()
        escala = escala.resize((max(1, int(escala.width * .85)), max(1, int(escala.height * .85))),
                              Image.Resampling.LANCZOS)


def cuadricula(celdas, ruta, titulo, *, ancho=344, alto=190):
    margen, hueco, cabecera, pie = 12, 8, 39, 28
    w, h = 2 * margen + 4 * ancho + 3 * hueco, cabecera + 3 * (alto + pie) + 2 * hueco + margen
    lienzo = Image.new("RGB", (w, h), FONDO)
    d = ImageDraw.Draw(lienzo)
    d.text((margen, 9), titulo, fill=TINTA, font=fuente(19))
    for i, (imagen, etiqueta) in enumerate(celdas):
        x = margen + (i % 4) * (ancho + hueco)
        y = cabecera + (i // 4) * (alto + pie + hueco)
        lienzo.paste(ajustar(imagen, ancho, alto), (x, y))
        d.rectangle((x, y + alto, x + ancho - 1, y + alto + pie), fill="#242e39")
        d.text((x + 7, y + alto + 4), etiqueta, fill=TINTA, font=fuente(14))
    ruta = ruta.with_suffix(".png")
    lienzo.save(ruta)
    return jpg_movil(lienzo, ruta.with_suffix(".jpg"))


def vistas_ejercicio(arbol, altura, centro_xy, ancho=232, alto=290):
    """Proyecta la superficie con rayos ortográficos en CPU a una escala común."""
    from mathutils import Vector

    suelo = alto - 16
    px_m = (suelo - 12) / (1.25 * altura)
    vistas = []
    for eje, horizontal in ((1, 0), (0, 1)):  # frente desde −Y y perfil derecho desde −X
        rayo = Vector((0, 0, 0))
        rayo[eje] = 1
        origen = Vector((*centro_xy, 0)) - 3 * altura * rayo
        luz = -rayo
        luz[horizontal], luz.z = -0.55, 0.85
        luz.normalize()
        imagen = Image.new("RGB", (ancho, alto), "#222c38")
        ImageDraw.Draw(imagen).line((0, suelo, ancho, suelo), fill="#687b8c")
        pixeles = imagen.load()
        for y in range(alto):
            origen.z = (suelo - y) / px_m
            for x in range(ancho):
                origen[horizontal] = centro_xy[horizontal] + (x - ancho / 2) / px_m
                _, normal, _, _ = arbol.ray_cast(origen, rayo)
                if normal is not None:
                    brillo = 0.43 + 0.45 * max(0, normal.dot(luz)) + 0.12 * max(0, -normal.dot(rayo))
                    pixeles[x, y] = tuple(int(c * brillo) for c in (220, 232, 241))
        vistas.append(imagen)
    return vistas


def lamina_ejercicios(celdas, ruta):
    ancho, alto = celdas[0][1][0].size
    margen, hueco, cabecera, rotulos = 16, 12, 54, 62
    columnas = min(3, len(celdas))
    filas = -(-len(celdas) // columnas)
    bloque = 2 * ancho + 2
    lienzo = Image.new("RGB", (2 * margen + columnas * bloque + (columnas - 1) * hueco,
                               cabecera + filas * (rotulos + alto + hueco)), FONDO)
    dibujo = ImageDraw.Draw(lienzo)
    dibujo.text((margen, 13), "Biblioteca de ejercicios", font=fuente(24), fill=TINTA)
    for i, (pose, vistas) in enumerate(celdas):
        fila, columna = divmod(i, columnas)
        x = margen + columna * (bloque + hueco)
        y = cabecera + fila * (rotulos + alto + hueco)
        dibujo.rectangle((x, y, x + bloque - 1, y + rotulos - 1), fill="#293542")
        dibujo.text((x + 9, y + 5), pose["ejercicio"], font=fuente(17), fill=TINTA)
        dibujo.text((x + 9, y + 27), pose["fase"], font=fuente(15), fill=SECUNDARIO)
        for j, (imagen, vista) in enumerate(zip(vistas, ("Frente", "Perfil derecho"))):
            xv = x + j * (ancho + 2)
            dibujo.text((xv + 9, y + 46), vista, font=fuente(12), fill=SECUNDARIO)
            lienzo.paste(imagen, (xv, y + rotulos))
    lienzo.save(ruta)
