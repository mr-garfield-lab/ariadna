# Revisión en movimiento (Ariadna)

Un modelo con esqueleto puede verse bien quieto y romperse al moverlo. Estas herramientas mueven el esqueleto y **miden** lo que un modelo quieto no enseña, y dan
un veredicto PASS / FALLA con motivos, como el resto del kit. Nacieron construyendo un cuerpo humano para animaciones de ejercicios, donde casi todos los defectos
aparecían solo al mover: la medida estática pasaba y la forma estaba mal.

Necesitas Blender 5.2 (en segundo plano) y Python 3.12. Indica el ejecutable con `VISOR_BLENDER` si `blender` no está en el PATH.

```powershell
py -3.12 ../visor/visor.py deformacion MODELO.blend --salida revision          # barrido: cada hueso ±45° en X, Y y Z
py -3.12 ../visor/visor.py deformacion MODELO.blend --poses poses.json          # poses concretas: {"poses": [{"nombre": "…", "giros": {"hueso": [x, y, z]}}]}
py -3.12 ../visor/visor.py deformacion NUEVO.blend --guardar ref.npz            # en la versión anterior…
py -3.12 ../visor/visor.py deformacion NUEVO.blend --contra ref.npz             # …y en la nueva: dónde ha empeorado
py -3.12 ../visor/visor.py soportes MODELO.blend                                 # cuánto cuerpo sostiene cada hueso
py -3.12 receta.py RECETA.json                                                   # reconstruir un modelo aplicando capas y comprobarlas
```

La deformación y los soportes se integraron en el visor (diciembre de 2026): sus scripts de Blender (`deformacion_blender.py`, `regiones_blender.py`,
`soportes_blender.py`) viven ahora en `../visor`. Aquí queda la receta de capas.

## `deformacion`
Por cada pose, frente al reposo:
- **Piel rasgada:** aristas que se alargan más de 3 veces y más de 3 cm (el doble criterio evita falsos positivos en aristas diminutas de los pliegues).
- **Hoyos y bultos nuevos:** cuánto se hunde o sobresale cada vértice respecto a su entorno suavizado, a ~3 y ~6 cm, comparado con el reposo. No cambia al mover el
  cuerpo entero: solo mide deformación. Mapas de calor de frente y de espalda (`mapa_frente.png`, `mapa_espalda.png`).
- **Cruces de la malla:** pares de triángulos que se atraviesan sin compartir vértice. Detecta la piel que se pliega sobre sí misma, que no estira aristas y por eso
  se escapaba. Si el modelo tiene mapa anatómico (abajo), separa los **contactos naturales** (detrás de la rodilla, el antebrazo contra el bíceps, los muslos entre sí)
  de las solapas.
- **Comparación con la versión anterior** (`--guardar` / `--contra`): empareja vértices por cercanía en reposo (el orden de los vértices cambia en cada reconstrucción)
  y dice dónde la nueva tiene más hoyo; no compara los vértices que cambiaron en reposo (falsas alarmas con la superficie de enfrente).
- **Identidad de cada defecto** (`../visor/defectos.py`): agrupa los cruces en defectos y dice si cada uno es nuevo, persistente, agravado o
  eliminado, con su profundidad y su naturaleza (roce, pliegue o atravesado).
- Medidas en **área de piel** (cm²), no en número de vértices: una pieza muy densa (unos pies muy detallados) sesgaba las cuentas.

Validado con defectos reales que se habían visto a ojo: un hueco delante del hombro al levantar el brazo (11-13,6 mm, 41-53 cm², justo donde estaba), un puente de piel
entre los muslos (8 aristas rasgadas al flexionar la cadera) y solapas en la entrepierna (1.362-1.667 pares de triángulos, 139-560 cm² de piel plegada; 0 en la versión
arreglada).

## `soportes`
Cuánto cuerpo sostiene cada hueso: % de piel con peso > 0,5, alto de su zona y alcance (distancia de su piel al hueso / largo del hueso). **FALLA** si un hueso sostiene
más del 15 % de la piel en una zona de más del 40 % de la altura: medio cuerpo en un solo elemento, que se mueve entero cuando se mueve él (el caso típico: un tronco de
un solo hueso, de la pelvis a la cabeza). Avisa de huesos deformantes sin peso y de huesos que tiran de piel lejana como una palanca.

## Mapa anatómico (`../visor/regiones_blender.py`)
`blender -b MODELO.blend --python regiones_blender.py -- SALIDA.blend CARPETA` pone a cada vértice de la piel su región (pecho, abdomen, glúteo, muslo por delante…,
39 en total) como atributo `region`, con un mapa en color. Sale del hueso que manda en cada vértice, de la posición a lo largo de ese hueso y del ángulo alrededor de su
eje (o del tronco), así que se recalcula igual en cualquier versión del cuerpo. `deformacion` lo pone solo antes de medir.
**Supone un esqueleto humano con estos nombres** (sufijo `_D` derecha, `_I` izquierda): `raiz`, `clavicula`, `codo` (brazo), `muneca` (antebrazo), `rodilla` (muslo),
`tobillo` (pierna), `bola_pie`, `punta_pie`. Con otros nombres hay que adaptar el script.

## `receta`: capas que se pueden reconstruir
El detalle de un modelo (relieve de músculos, color, retoques) se aplica como **capas** sobre una base. Si cambia la base, se vuelve a ejecutar la receta y sale el mismo
modelo final, sin perder el orden. Cada capa declara qué puede tocar y la receta lo comprueba vértice a vértice (tolerancia 0,1 mm); si se sale, dice en qué región y cuánto.
Deja los pasos intermedios y un `.receta.json` con huellas sha256 de la base, de cada script y de la salida.

```json
{"base": "cuerpo.blend", "salida": "final/cuerpo.blend",
 "capas": [{"nombre": "nalgas", "script": "nalgas.py", "args": [], "zona_regiones": ["gluteo_D", "gluteo_I"], "margen_m": 0.03},
           {"nombre": "color", "script": "color.py", "args": [], "zona_z": []}]}
```
`zona_regiones` usa el mapa anatómico; `zona_z: [zmin, zmax]` una franja de altura; `"zona_z": []` dice que la capa no mueve ningún vértice. Cada capa se llama
`blender -b ENTRADA --python SCRIPT -- SALIDA args…`.

## Límites
- Un hoyo grande sin versión anterior con la que comparar solo avisa (un codo doblado tiene su pliegue natural).
- El barrido mueve cada hueso solo; los defectos de poses combinadas hay que pedirlos con `--poses`.
- Los contactos naturales son una lista fija de pares de regiones; las fronteras del mapa son cortes por ángulo y tramo de hueso, no líneas anatómicas exactas.
- Probado en un cuerpo humano y sus versiones; los umbrales salen de esos casos.
