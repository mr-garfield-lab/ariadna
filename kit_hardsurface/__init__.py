"""Kit reutilizable de modelado hard-surface suave (Blender 5.2)."""

from __future__ import annotations

from .materiales_kit import CATALOGO_PALETA_KIT, construir_paleta_kit, obtener_material_kit
from .piezas import EnsambladorHardSurface, FAMILIAS_PIEZA

__all__ = [
    "CATALOGO_PALETA_KIT",
    "EnsambladorHardSurface",
    "FAMILIAS_PIEZA",
    "construir_paleta_kit",
    "obtener_material_kit",
]
