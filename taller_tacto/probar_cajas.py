"""Regresión de la regla de cajas. Ejecutar con py -3.12 probar_cajas.py."""
import subprocess

from tacto import AQUI, BLENDER, palpar


MALLAS_DE_PRUEBA = """
import bpy
import sys
from pathlib import Path

salida = Path(sys.argv[-1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 1))
bpy.context.preferences.filepaths.file_preview_type = 'NONE'
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(salida / 'cubo.blend'))
bpy.context.object.rotation_euler = (0.21, 0.42, 0.63)
bpy.ops.wm.save_as_mainfile(filepath=str(salida / 'cubo_girado.blend'))

bpy.ops.object.delete()
bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=2, depth=0.1, location=(0, 0, 0.05))
bpy.ops.wm.save_as_mainfile(filepath=str(salida / 'disco.blend'))
"""


def main():
    caza = AQUI.parent.parent / "caza" / "malla_ia" / "caza_ia4.glb"
    ruta = AQUI / "pruebas" / "cajas"
    ruta.mkdir(parents=True, exist_ok=True)
    subprocess.run([BLENDER, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
                    "--python-expr", MALLAS_DE_PRUEBA, "--", str(ruta)],
                   check=True, creationflags=0x08000000)
    casos = [(ruta / "cubo.blend", False), (ruta / "cubo_girado.blend", False),
             (ruta / "disco.blend", True), (caza, True)]
    for modelo, esperado in casos:
        informe = palpar(modelo, ruta / modelo.stem, tris=None)
        regla = informe["reglas"]["parece_de_cajas"]
        assert informe["piezas"] == 1, f"{modelo.name}: se esperaba una pieza"
        assert regla["ok"] == esperado, f"{modelo.name}: resultado inesperado: {regla}"
        print(f"{modelo.name}: regla de cajas {'PASS' if regla['ok'] else 'FALLA'} (esperado)")


if __name__ == "__main__":
    main()
