# `kit_hardsurface` — Kit reutilizable de modelado suave (Blender 5.2)

Kit para construir modelos mecánicos de ingeniería moderna (**sin bloques apilados ni caras planas**) y auditar objetivamente sus siluetas y sujeciones antes de pasar a geometría final o rig.

## Reglas integradas («modelado suave» = volúmenes integrados)
1. **Nada de cubos puros apilados**: toda carcasa usa secciones octagonales / en cuña multi-estación (`agregar_carcasa_loft`, `agregar_casco_octogonal`, `agregar_placa_ochavada`) con bisel multi-segmento y aristas divididas por ángulo.
2. **Transiciones visibles**: cada cambio de volumen lleva una brida (`agregar_brida`), horquilla, tambor de giro (`agregar_articulacion`) o corona dentada (`agregar_corona_dentada`).
3. **Paleta moderna (`materiales_kit.py`)**: gris carcasa medio `(116,124,134)`, gris claro `(152,160,170)`, estructura `(62,68,76)`, acero mecanizado `(188,196,206)`, naranja ATLAS `(232,122,28)`, cobre conducto `(208,120,42)` y emisivos azules `(36,178,255)` / `(170,235,255)`, apoyados sobre `texturizador_blender` con `ShaderNodeAmbientOcclusion` y `Pointiness`.
4. **Jerarquía y LOD**: `Raíz (Empty) -> Módulo -> Subconjunto -> Piezas individuales`. `resumen_jerarquia()` calcula automáticamente los objetos y triángulos de `LOD0`, `LOD1` y `LOD2`.

## Familias implementadas (15 en `piezas.py`)
1. `carcasa_curva` — `agregar_carcasa_loft`, `agregar_casco_octogonal`
2. `panel_capa` — `agregar_placa_ochavada`, `agregar_blindaje_capas`
3. `brida_union` — `agregar_brida`, `agregar_horquilla`
4. `cilindro_energia` — `agregar_modulo_energia`
5. `piston_hidraulico` — `agregar_piston`
6. `tubo_curvo` — `agregar_tubo_curvo`
7. `cable_caida` — `agregar_cable_caida`
8. `articulacion_mecanica` — `agregar_articulacion`
9. `disipador_aletas` — `agregar_disipador`
10. `engranaje_corona` — `agregar_corona_dentada`
11. `muelle_helicoidal` — `agregar_muelle`
12. `cono_tobera` — `agregar_cono_tobera`, `agregar_boca_octogonal`, `agregar_parabolica`
13. `esfera_cupula` — `agregar_rotula`, `agregar_cupula_sensor`
14. `anillo_abrazadera` — `agregar_abrazadera_circular`, `agregar_abrazadera_octogonal`
15. `fijacion_soporte` — `agregar_escotilla`, `agregar_antena`, `agregar_pernos_fila(..., anfitrion=obj)` (proyecta automáticamente cada perno sobre la malla anfitriona vía `BVHTree.find_nearest` para evitar flotantes)

## Medición objetiva anti-cuadrado (`medir_cuadrado.py`)
- `medir_silueta_mascara(mask)` → `solidez`, `perimetro_relativo`, `curvatura_pct`.
- `segmentar_referencia(png_path, crop_box=..., modo=...)` → misma medida sobre imágenes de referencia.
- `medir_modelo_blender(root_obj, tmp_dir, tag, resumen_kit)` → siluetas ortográficas `frontal` y `lateral`, densidad de piezas por `m²` y chequeo 3D **`chequear_sujecion_bvh(root_obj, tol_m=0.025)`** (garantiza `0` piezas flotantes y `1` componente conexo).

## Ejemplo mínimo y prueba del catálogo

```python
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(r"RUTA/AL/REPO")))
from kit_hardsurface import EnsambladorHardSurface

ens = EnsambladorHardSurface("Unidad", bpy.context.scene.collection)
mod = ens.crear_modulo("chasis")
sub = ens.crear_subconjunto(mod, "casco")
ens.agregar_casco_octogonal(sub, "proa", (0, -2, 2), (0, 2, 2.2), 2.4, 1.2, 1.8, 0.9)
```

Generar vistas de prueba y validar el kit:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --disable-autoexec --python-exit-code 1 --python kit_hardsurface/render_pruebas_kit.py
```

Salida verificada: `vistas_prueba_kit.png`.
