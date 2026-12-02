# Ariadna

*El hilo que guía a una IA por el laberinto del modelado 3D.*

En el mito, Ariadna da a Teseo un hilo para no perderse en el laberinto. Este kit hace lo mismo con un modelo 3D: el agente construye
**encadenando anclajes**, puntos con nombre unidos como un hilo, de modo que cada pieza sabe de dónde cuelga y nada queda flotando. El **taller de
tacto** palpa el resultado como un ensayo general, y el **visor** hace de crítico: da un veredicto **PASS / FALLA** con sus motivos.

# Kit de modelado 3D para agentes de IA (Blender)

**Que una IA modele en 3D sin que las piezas queden flotando.** Un kit de Python para Blender en el que el agente construye
**encadenando puntos con nombre** (como un lápiz que avanza) en vez de colocar cada pieza con coordenadas sueltas, y un «taller de tacto»
que **palpa** el resultado con rayos y lo cuenta en texto.

> **Estado: experimental.** Probado en pruebas automáticas y en dos modelos reales (una pata articulada de robot y un caza). No en muchos más.
> Lo que sigue dice qué está medido y qué no.

## El problema

Cuando una IA modela escribiendo código, casi siempre falla en las **uniones**: piezas que flotan, tubos que no llegan, patas que no
encajan. La causa es que coloca cada pieza con coordenadas sueltas y tiene que calcular de cabeza dónde acaba cada una.

## Qué hace

- **`kit_cadena`**: el agente lleva una «tortuga» 3D. Guarda un punto (anclaje) con su posición y orientación, avanza o gira desde él y guarda
  el siguiente. Las piezas se **enganchan a los anclajes**; si cambia un ángulo, todo lo que cuelga detrás se mueve con él.
  Incluye espejo (una pata, cuatro copias simétricas), esqueleto con límites de giro, y comprobaciones de que las piezas se tocan y de que
  no se atraviesan al mover cada articulación. Puede describir su propio modelo como una tabla de texto.
- **`kit_hardsurface`**: piezas mecánicas listas para enganchar (carcasas con curvas, bridas, pistones, rótulas, tubos, cables, placas, coronas)
  con materiales de una paleta fija. Está pensado para modelos «de ingeniería», sin cajas apiladas.
- **`taller_tacto`**: lanza rayos desde cinco lados y devuelve la silueta en braille Unicode, el relieve, cortes por los ejes, piezas flotantes,
  salud de la malla y una nota de 0 a 100. Dice si el modelo parece hecho de cajas. Su modo «taller» avisa de lo que cambió cada vez que guardas.
- **`visor`**: el supervisor. **Un comando, cualquier modelo 3D** (`.blend`, `.glb`, `.gltf`, `.fbx`, `.obj`, `.stl`, `.ply`): lo pasa por el taller de tacto y da un
  veredicto **PASS / FALLA con los motivos** (`revision.json` y `revision.md`). Código de salida 0 = PASS, 1 = FALLA, 2 = no se pudo revisar,
  para que lo use un agente o un script sin leer nada. La idea es que la persona no tenga que fiarse de lo que dice la IA: el visor mide.
- **`blender_addon/visor_universal.py`**: el mismo visor **dentro de Blender**. Añade una pestaña «Visor» en el panel lateral de la vista 3D
  (tecla N) con el botón «Revisar modelo». Guarda una copia de tu escena, la revisa en un Blender en segundo plano (sin parar el tuyo ni tocar
  tu archivo) y muestra PASS / FALLA, la calidad y los motivos. Instalación: Edit > Preferences > Add-ons > Install from Disk > ese archivo, y
  en sus preferencias eliges la carpeta de este repositorio.
- **`texturizador_blender`**: solo los módulos de materiales y exportación que usa `kit_hardsurface`.
- **`movimiento`** (nuevo): **revisión en movimiento** para modelos con esqueleto. Mueve el esqueleto y mide piel rasgada, hoyos y bultos que solo salen al posar,
  piel que se pliega sobre sí misma (cruces de la malla, separando los contactos naturales) y en qué ha empeorado frente a la versión anterior; una **auditoría de
  soportes** (un hueso que sostiene medio cuerpo, huesos sin peso); un **mapa anatómico** de 39 regiones sacado del esqueleto; y una **receta de capas** que reconstruye
  un modelo aplicando capas sobre una base y comprueba que cada una solo tocó su zona. Ver `movimiento/LEEME.md`.

## Ejemplo

```python
from kit_cadena import Cadena
from kit_hardsurface import EnsambladorHardSurface

ens = EnsambladorHardSurface("Unidad", bpy.context.scene.collection)
sub = ens.crear_subconjunto(ens.crear_modulo("pata"), "huesos")
c = Cadena("pata_FL", origen=(2.0, 1.8, 2.7), adelante=(1, 0.35, 0), arriba=(0, 0, 1))
c.punto("cadera", radio=(0.40, 0.36))
c.girar(cabeceo=50).avanzar(1.8).punto("rodilla", radio=0.30)
c.girar(cabeceo=-125).avanzar(3.4).punto("tobillo", radio=0.24)
c.forma(ens, sub, "femur", "cadera", "rodilla")      # carcasa que sigue la cadena
c.piston(ens, sub, "piston", "cadera", "rodilla")
Cadena.guardar()            # deja los anclajes en la escena
print(Cadena.describir())   # tabla de texto con cada anclaje
```

Ejemplo completo y ejecutable: `kit_cadena/pruebas/pata_longinus.py` (una pata de robot solo con anclajes encadenados).

## Cómo probarlo

Necesitas **Blender 5.2** y Python 3.12 con `numpy`.

```
blender -b --factory-startup --python kit_cadena/pruebas/pata_longinus.py -- CARPETA_SALIDA
py -3.12 taller_tacto/tacto.py CARPETA_SALIDA/pata.blend --salida CARPETA_SALIDA/tacto
py -3.12 visor/visor.py CARPETA_SALIDA/pata.blend --salida CARPETA_SALIDA/revision   # veredicto PASS/FALLA
```

La primera deja `pata.blend`, una lámina de cuatro vistas y la tabla de anclajes, y falla si las comprobaciones no cuadran.
La segunda palpa el modelo (en `taller_tacto/tacto.py` hay una constante `BLENDER` con la ruta a Blender: cámbiala si lo tienes en otro sitio).

Otras dos pruebas que vienen en el repositorio:

```
blender -b --factory-startup --python kit_hardsurface/render_pruebas_kit.py      # catálogo de piezas: uniones y medida anti-cubo
py -3.12 taller_tacto/probar_cajas.py                                            # un cubo falla la regla de cajas y un disco pasa
```

Resultados al prepararlo: el catálogo da `KIT_PRUEBAS_OK` (15 familias, 46 piezas unidas, 0 flotantes) y la prueba de cajas da FALLA, FALLA y PASS, como se espera.

Resultado medido al preparar este repositorio: la pata da 14 anclajes, 38 piezas, 12.812 triángulos, 0 piezas flotantes y `TACTO PASS`; el visor da `PASS`, calidad 89/100.

## Verlo en pantalla (opcional)

Por defecto Blender trabaja **sin ventana**. Si quieres ver el modelo mientras se revisa, añade `--ver`:

```
py -3.12 visor/visor.py MODELO.blend --ver
py -3.12 taller_tacto/tacto.py MODELO.blend --ver
```

Se abre Blender con el modelo cargado y la ventana **se queda abierta** para que lo mires; la cierras tú. Para ver cómo se **construye** un modelo, ejecuta
el script del agente con Blender abierto en vez de en segundo plano: quita `-b` del comando (`blender --python kit_cadena/pruebas/pata_longinus.py -- CARPETA`).
Límite: Blender no redibuja mientras corre un script, así que la escena aparece completa al terminar, no pieza a pieza.

## Formatos

Medido con la misma pata exportada a cada formato: `.blend`, `.glb`, `.fbx` y `.obj` conservan las piezas (38) y dan `PASS` con calidad 88–89.
`.stl` y `.ply` no guardan piezas sueltas: llegan como una sola malla (1 pieza), así que no se pueden medir piezas flotantes y la calidad baja (52).
Para modelos de varias piezas, mejor `.blend`, `.glb` o `.fbx`.

## Pendiente

- Visor para vídeo, imagen y audio con criterios generales (hoy los calibrados son de nuestros robots).
- Probar con más modelos y más versiones de Blender.

## Documentación

- [`kit_cadena/EXPLICACION.md`](kit_cadena/EXPLICACION.md): cómo funciona todo, sin código.
- [`kit_cadena/LEEME.md`](kit_cadena/LEEME.md) y [`kit_hardsurface/LEEME.md`](kit_hardsurface/LEEME.md) y [`taller_tacto/LEEME.md`](taller_tacto/LEEME.md): referencia de cada parte.
- [`kit_cadena/INVESTIGACION.md`](kit_cadena/INVESTIGACION.md): trabajos parecidos que encontramos.

## Límites

- Las formas son geométricas: lo orgánico (un cuerpo) sale estilizado, no realista.
- La nota del taller de tacto puede salir inflada (a un caza sencillo le dio 97) y sus umbrales salen de pocos modelos.
- Algunas piezas gastan muchos triángulos (pernos, rótulas).
- Lo bonito o feo lo decide el ojo de una persona: la herramienta evita errores, no garantiza un buen diseño.
- El visor de este repositorio solo revisa modelos 3D. El complemento de Blender se probó sin ventana (llamando al botón por código); no se miró el panel a ojo. En nuestro laboratorio hay una versión que también revisa vídeo, imagen y audio, pero sus criterios están calibrados con nuestros proyectos y no se incluye. Ver «Pendiente».
- Solo se probó en Windows con Blender 5.2. No se probó el caso `FALLA` del visor con un modelo de cajas en esta copia.

## Licencia

MIT (ver `LICENSE`). Los scripts usan la API de Python de Blender, que es software libre bajo GPL: si lo redistribuyes junto a Blender, comprueba sus condiciones.
