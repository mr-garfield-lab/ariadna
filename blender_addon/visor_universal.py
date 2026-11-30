"""Visor universal dentro de Blender: botón «Revisar modelo» en el panel lateral de la vista 3D (pestaña «Visor»).
Guarda una copia de la escena abierta, la pasa por el visor y el taller de tacto (en un Blender en segundo plano, sin parar el tuyo)
y muestra PASS / FALLA con los motivos. No toca tu escena.
Instalar: Edit > Preferences > Add-ons > Install from Disk > este archivo; en sus preferencias, elige la carpeta del repositorio."""
bl_info = {"name": "Visor universal", "author": "MR. Garfield", "version": (0, 1, 0), "blender": (5, 2, 0),
           "location": "Vista 3D > panel lateral (N) > Visor", "description": "Revisa el modelo con el taller de tacto: PASS/FALLA con motivos",
           "category": "3D View"}
import os
import sys
import tempfile
import threading
from pathlib import Path

import bpy

ESTADO = {"corriendo": False, "resultado": None, "error": None}


class PrefsVisor(bpy.types.AddonPreferences):
    bl_idname = __name__
    ruta_kit: bpy.props.StringProperty(name="Carpeta del repositorio (kit-modelado-ia)", subtype="DIR_PATH",
                                       default=str(Path(__file__).resolve().parent.parent))

    def draw(self, context):
        self.layout.prop(self, "ruta_kit")


def _trabajo(ruta_kit, blend, salida):
    """Se ejecuta en un hilo: revisa la copia y deja el informe en ESTADO."""
    try:
        sys.path.insert(0, str(Path(ruta_kit) / "visor"))
        os.environ["BLENDER_EXE"] = bpy.app.binary_path  # tacto.py lanza este mismo Blender en segundo plano
        import importlib
        import visor
        importlib.reload(visor)
        ESTADO["resultado"] = visor.revisar_modelo(blend, salida)
    except Exception as e:  # el panel lo enseña tal cual
        ESTADO["error"] = str(e)[-600:]
    ESTADO["corriendo"] = False


class VISOR_OT_revisar(bpy.types.Operator):
    bl_idname = "visor_universal.revisar"
    bl_label = "Revisar modelo"
    sincrono: bpy.props.BoolProperty(default=False, options={"HIDDEN"})  # para pruebas sin ventana

    def execute(self, context):
        if ESTADO["corriendo"]:
            return {"CANCELLED"}
        try:
            ruta_kit = context.preferences.addons[__name__].preferences.ruta_kit
        except KeyError:  # sin instalar (se ejecutó el archivo suelto): la carpeta de al lado
            ruta_kit = str(Path(__file__).resolve().parent.parent)
        if not (Path(ruta_kit) / "visor" / "visor.py").is_file():
            self.report({"ERROR"}, "Elige la carpeta del repositorio en las preferencias del complemento")
            return {"CANCELLED"}
        carpeta = Path(tempfile.mkdtemp(prefix="visor_"))
        blend = carpeta / "escena.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend), copy=True, compress=False)  # copy=True: no cambia el archivo que tienes abierto
        ESTADO.update(corriendo=True, resultado=None, error=None)
        args = (ruta_kit, str(blend), str(carpeta / "revision"))
        if self.sincrono:
            _trabajo(*args)
            return {"FINISHED"}
        threading.Thread(target=_trabajo, args=args, daemon=True).start()

        def vigilar():
            for ventana in bpy.context.window_manager.windows:
                for area in ventana.screen.areas:
                    area.tag_redraw()
            return None if not ESTADO["corriendo"] else 1.0
        bpy.app.timers.register(vigilar, first_interval=1.0)
        return {"FINISHED"}


class VISOR_PT_panel(bpy.types.Panel):
    bl_label = "Visor universal"
    bl_idname = "VISOR_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Visor"

    def draw(self, context):
        c = self.layout.column()
        c.operator("visor_universal.revisar", icon="VIEWZOOM", text="Revisando…" if ESTADO["corriendo"] else "Revisar modelo")
        r = ESTADO["resultado"]
        if ESTADO["error"]:
            c.label(text="No se pudo revisar:", icon="ERROR")
            for linea in ESTADO["error"].splitlines()[-4:]:
                c.label(text=linea[:60])
        elif r:
            c.label(text=f"{r['veredicto']}  ·  calidad {r['calidad']}/100", icon="CHECKMARK" if r["veredicto"] == "PASS" else "CANCEL")
            c.label(text=f"{r['piezas']} piezas · {r['triangulos']} tris")
            for linea in r["causas"] + r["avisos"]:
                c.label(text=linea[:70])


CLASES = (PrefsVisor, VISOR_OT_revisar, VISOR_PT_panel)


def register():
    for k in CLASES:
        bpy.utils.register_class(k)


def unregister():
    for k in reversed(CLASES):
        bpy.utils.unregister_class(k)


if __name__ == "__main__":
    register()
