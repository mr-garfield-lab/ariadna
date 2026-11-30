"""Motor de texturizado PBR por horneado geometrico 3D en Blender 5.2."""

from __future__ import annotations

import pathlib

RAIZ_PAQUETE = pathlib.Path(__file__).resolve().parent
RAIZ_HERRAMIENTA = RAIZ_PAQUETE.parent
RAIZ_TEXTURIZADOR_LEGACY = RAIZ_HERRAMIENTA.parent / "texturizador"
RUTA_PALETAS = RAIZ_TEXTURIZADOR_LEGACY / "paletas.json"
RUTA_CONFIG = RAIZ_TEXTURIZADOR_LEGACY / "config.json"

__all__ = [
    "RAIZ_PAQUETE",
    "RAIZ_HERRAMIENTA",
    "RAIZ_TEXTURIZADOR_LEGACY",
    "RUTA_PALETAS",
    "RUTA_CONFIG",
]
