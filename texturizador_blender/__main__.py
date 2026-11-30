"""CLI de texturizador_blender: python -m texturizador_blender ..."""

from __future__ import annotations

import argparse
import json
import sys

from .horneador import hornear
from .materiales import listar_materiales


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="texturizador_blender")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("materiales", help="Lista la biblioteca de materiales PBR procedurales")

    p_h = sub.add_parser("hornear", help="Hornea una pieza .glb en Blender sin ventana")
    p_h.add_argument("glb", help="Ruta al archivo .glb")
    p_h.add_argument("--estilo", default="render3d", choices=["render3d", "limpio", "aspero"])
    p_h.add_argument("--suciedad", default="media", choices=["poca", "media", "mucha"])
    p_h.add_argument("--semilla", type=int, default=101)
    p_h.add_argument("--atlas", type=int, default=2048)
    p_h.add_argument("--salida", default=None)
    p_h.add_argument("--prefijo", default=None)
    p_h.add_argument("--familia", default=None)

    args = ap.parse_args(argv)
    if args.cmd == "materiales":
        mats = listar_materiales()
        print(json.dumps({"total": len(mats), "materiales": mats}, indent=2, ensure_ascii=False))
        return 0

    res = hornear(
        args.glb,
        estilo=args.estilo,
        suciedad=args.suciedad,
        semilla=args.semilla,
        carpeta_salida=args.salida,
        tamano_atlas=args.atlas,
        prefijo=args.prefijo,
        familia=args.familia,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
