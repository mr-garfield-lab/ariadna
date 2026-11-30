"""Prueba de kit_cadena: una pata del Longinus construida solo con anclajes encadenados.
blender -b --factory-startup --python pata_longinus.py -- SALIDA_DIR
Deja pata.blend (con los anclajes en la escena), lamina.png y anclajes.txt. Falla si las comprobaciones no cuadran."""
import math
import pathlib
import sys

import bpy
import numpy as np
from mathutils import Vector

HERR = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HERR))
from kit_cadena import Cadena  # noqa: E402
from kit_hardsurface import EnsambladorHardSurface  # noqa: E402

SALIDA = pathlib.Path(sys.argv[sys.argv.index("--") + 1]).resolve()
SALIDA.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
Cadena.reiniciar()

# --- comprobaciones de la tortuga (sin geometría)
t = Cadena("prueba", origen=(0, 0, 0), adelante=(1, 0, 0), arriba=(0, 0, 1))
t.punto("t0").avanzar(2).punto("t1").girar(cabeceo=90).avanzar(1).punto("t2")
assert (Cadena.a("t1").pos - Vector((2, 0, 0))).length < 1e-6, Cadena.a("t1").pos
assert (Cadena.a("t2").pos - Vector((2, 0, 1))).length < 1e-6, Cadena.a("t2").pos  # cabeceo +90 sube la punta
t.girar(cabeceo=-90, guinada=90).avanzar(1).punto("t3")
assert (Cadena.a("t3").pos - Vector((2, 1, 1))).length < 1e-6, Cadena.a("t3").pos  # guiñada +90 hacia X local (= +Y mundo aquí)
Cadena.reiniciar()

ens = EnsambladorHardSurface("Pata_FL", bpy.context.scene.collection)
mod = ens.crear_modulo("pata")
sub = ens.crear_subconjunto(mod, "huesos")
mec = ens.crear_subconjunto(mod, "mecanica")

# --- la pata: coxa horizontal, fémur que sube hacia fuera, tibia que baja, pezuña
c = Cadena("pata_FL", origen=(2.0, 1.8, 2.7), adelante=(1, 0.35, 0), arriba=(0, 0, 1))
c.punto("coxa", radio=(0.46, 0.40)).avanzar(0.35).punto("coxa_media", radio=(0.50, 0.44)).avanzar(0.35).punto("cadera", radio=(0.40, 0.36))
c.girar(cabeceo=50).avanzar(0.9).punto("femur_medio", radio=(0.38, 0.42)).avanzar(0.9).punto("rodilla", radio=(0.30, 0.30))
c.girar(cabeceo=-125).avanzar(1.72).punto("tibia_media", radio=(0.30, 0.34)).avanzar(1.72).punto("tobillo", radio=(0.24, 0.24))
c.girar(cabeceo=-15).avanzar(0.45).punto("pie", radio=(0.48, 0.48))

c.forma(ens, sub, "coxa", "coxa", "cadera")
c.forma(ens, sub, "femur", "cadera", "rodilla")
c.forma(ens, sub, "tibia", "rodilla", "tobillo", mat="gris_carcasa_claro")
c.forma(ens, sub, "pezuna", "tobillo", "pie", pasos=2, mat="gris_estructura")
for a in ("cadera", "rodilla", "tobillo"):
    c.rotula(ens, mec, f"rotula_{a}", a)
c.piston(ens, mec, "piston_femur", "cadera", "rodilla", desfase=(0, 0.42, 0.15), desfase_b=(0, 0.36, -0.25))
c.piston(ens, mec, "piston_tibia", "rodilla", "tobillo", desfase=(0, -0.34, 0.25), desfase_b=(0, -0.28, -0.1))

# Estabilizadores: tres ramas que salen del tobillo y apuntan al suelo alrededor del pie.
pie = Cadena.a("pie").pos
for i, ang in enumerate((-60, 60, 180)):
    r = c.rama(f"estab_{i}")
    r.ir("tobillo")
    dirx = math.cos(math.radians(ang + 20))
    diry = math.sin(math.radians(ang + 20))
    destino = (pie.x + dirx * 1.3, pie.y + diry * 1.3, 0.08)
    r.apuntar(destino, arriba=(0, 0, 1)).mover(adelante=0.25).punto(f"estab_{i}_base", radio=(0.16, 0.12))
    r.avanzar((Vector(destino) - Cadena.a(f"estab_{i}_base").pos).length - 0.05).punto(f"estab_{i}_pata", radio=(0.12, 0.09))
    r.forma(ens, sub, f"estabilizador_{i}", f"estab_{i}_base", f"estab_{i}_pata", pasos=2, mat="naranja_atlas")
    r.piston(ens, mec, f"piston_estab_{i}", f"estab_{i}_base", f"estab_{i}_pata", desfase=(0, 0.2, 0.0), desfase_b=(0, 0.14, -0.4),
             r_cyl=0.06, r_rod=0.035)

# Comprobación: la pezuña y las patas de los estabilizadores tocan el suelo (z cerca de 0).
assert Cadena.a("pie").pos.z < 0.5, Cadena.a("pie").pos
for i in range(3):
    assert Cadena.a(f"estab_{i}_pata").pos.z < 0.25, Cadena.a(f"estab_{i}_pata").pos

Cadena.guardar()
(SALIDA / "anclajes.txt").write_text(Cadena.describir() + "\n", encoding="utf-8")
bpy.ops.wm.save_as_mainfile(filepath=str(SALIDA / "pata.blend"))

# --- lámina de 4 vistas
esc = bpy.context.scene
esc.render.engine = "BLENDER_WORKBENCH"
sh = esc.display.shading
sh.light, sh.color_type, sh.show_cavity = "STUDIO", "MATERIAL", True
esc.render.resolution_x = esc.render.resolution_y = 480
esc.world = bpy.data.worlds.new("m")
esc.world.color = (0.12, 0.12, 0.13)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
esc.collection.objects.link(cam)
esc.camera = cam
cam.data.type, cam.data.ortho_scale = "ORTHO", 6.5
centro = Vector((3.2, 2.3, 2.2))
tiras = []
for v in ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.8, -0.9, 0.55)):
    v = Vector(v).normalized()
    cam.location = centro + v * 20
    cam.rotation_euler = (-v).to_track_quat("-Z", "Y" if abs(v.z) > 0.9 else "Z").to_euler()
    esc.render.filepath = str(SALIDA / "_v.png")
    bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(esc.render.filepath, check_existing=False)
    tiras.append(np.array(im.pixels[:]).reshape(480, 480, 4))
lam = np.vstack([np.hstack(tiras[2:]), np.hstack(tiras[:2])])
out = bpy.data.images.new("lamina", lam.shape[1], lam.shape[0])
out.pixels = lam.ravel()
out.filepath_raw, out.file_format = str(SALIDA / "lamina.png"), "PNG"
out.save()
(SALIDA / "_v.png").unlink()
print("PATA OK", len(Cadena.todos), "anclajes", ens.resumen_jerarquia().get("lod0_tris", "?"))
