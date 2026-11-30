# Cómo funciona la herramienta (kit_cadena + taller de tacto + visor)

Explicación para la persona, sin código. 2026-11-29.

## Qué problema resuelve

Cuando una IA modela en 3D escribiendo código, casi siempre falla en lo mismo: **las uniones**. Piezas que flotan, tubos que no llegan,
patas que no encajan en el cuerpo. Varios estudios de 2026 lo confirman como el error número uno.

La causa: la IA coloca cada pieza con **coordenadas sueltas** («pon este cilindro en x = 2,02, y = 1,85, z = 2,72») y tiene que calcular de
cabeza dónde acaba cada pieza respecto a la anterior. Se equivoca.

La herramienta cambia la forma de trabajar: **la IA construye encadenando puntos con nombre**, como quien dibuja con un lápiz que avanza.

## 1. El anclaje: un punto con nombre que sabe hacia dónde mira

Un **anclaje** («cadera», «rodilla», «tobillo») guarda **dónde está** y **hacia dónde mira**: tiene tres direcciones propias, *adelante*
(hacia donde sigue la cadena), *arriba* y *lado*. Por eso la IA puede decir «5 cm por encima de la rodilla» y la herramienta entiende «por
encima» desde la rodilla, aunque la pierna esté inclinada.

## 2. Construir con la «tortuga» (el lápiz que avanza)

| Orden | Qué hace | Ejemplo |
| --- | --- | --- |
| `punto("cadera")` | guarda el punto actual con un nombre | el origen de la pata |
| `avanzar(1.8)` | avanza en línea recta | 1,8 m |
| `girar(cabeceo=50)` | gira la dirección | sube la punta 50° |
| `mover(...)` | se desplaza sin girar | 10 cm arriba |
| `apuntar(destino)` | mira hacia un punto | un estabilizador hacia el suelo |
| `ir(...)` / `rama(...)` | vuelve a un punto o abre una rama | tres estabilizadores desde el tobillo |

Una pata se escribe como una frase: *cadera → sube 50° y avanza 1,8 m → rodilla → baja 125° y avanza 3,4 m → tobillo → pezuña*.
Si se cambia un ángulo, **todo lo que viene detrás se mueve con él**.

## 3. Poner piezas sobre la cadena

Las piezas se **enganchan a los anclajes**, no se colocan a mano:
- **forma**: una carcasa que sigue la cadena (el fémur de cadera a rodilla, el fuselaje de un caza de morro a cola, un ala). Cada anclaje
  tiene un grosor y la herramienta lo interpola; la sección puede ser octogonal, redonda, perfil de ala o la que se pida. Pone más secciones
  donde la cadena se curva y menos donde es recta, para no gastar triángulos.
- **pistón**: entre dos anclajes; se estira y se encoge al doblar.
- **rótula**: una articulación esférica en un anclaje.
- **cable**: una manguera que cuelga entre dos puntos y se curva al moverse.
- **vestir**: placas, pernos y bridas a lo largo de un tramo.
- **enganchar**: cualquier otra pieza, en el marco de un anclaje.
- **en_tramo**: un punto «al 20 % del antebrazo, 1 cm hacia delante», con la orientación de ese tramo.

## 4. Espejo: una definición, varias copias

Se escribe una pata una vez y se pide el espejo: salen derecha, izquierda, delantera y trasera, **simétricas al milímetro**, sin piezas del revés.

## 5. Esqueleto: listo para animar

Con una orden los anclajes se convierten en **huesos**: cada articulación es un hueso colgado del anterior, cada pieza va pegada a su hueso,
los pistones se estiran y los cables se reparten entre los dos huesos que unen.
- Para posar: «dobla la rodilla 35°» mueve la rodilla y todo lo que cuelga de ella.
- **Límites de giro** («la rodilla va de −20° a 80°»): si se pide más, la herramienta se niega.
- **Tipo de articulación**: *bisagra* (un solo eje, como un codo) o *rótula* (todos los ejes, como un hombro).

## 6. Comprobaciones: que encaje y que se mueva bien

1. **Uniones**: cada pieza debe tocar otra, medido sobre la malla real; si algo flota, lo dice y da la distancia.
2. **Uniones con tipo**: se declara cómo encajan dos piezas y se comprueba sola: *fija* (atornillada), *bisagra*, *rótula*, *clavija*
   (metida en el eje de otra) y *deslizante* (un raíl). Aviso de ejemplo: «fija coxa–montura: los anclajes están a 0,100 m».
3. **Barrido**: mueve cada articulación a los extremos de su rango y avisa si un tramo atraviesa a otro («rodilla a −20°: el fémur atraviesa la tibia»).
4. **Contrasonda** (idea de la persona): desde el eje de un hueso lanza rayos hacia la piel, en anillos a lo largo del tramo; da una tabla de
   radios y avisa de bultos con su posición exacta («al 38 % del brazo, hacia detrás, +47 %»).

## 7. Leer y entregar

- **describir**: una tabla de texto con cada anclaje (posición, largo, giro): la IA «lee» su propio modelo.
- **informe**: anclajes + uniones + uniones con tipo + barrido en un solo texto, para leer tras cada cambio.
- **lámina**: cuatro vistas (frente, lado, arriba, tres cuartos), siempre con las mismas cámaras.
- **exportar**: articulaciones, ejes, límites y piezas en un archivo, para el juego (Godot).
- **guardar**: deja los anclajes dentro del modelo para que el taller de tacto los lea.

## 8. El taller de tacto: palpar el modelo terminado

Es la otra mitad: **palpa el modelo** con rayos, como un sonar o el braille, y dice cómo ha quedado:
- Silueta y relieve, cortes en los tres ejes, piezas flotantes y malla sana.
- **Mapa de cada pieza**: dónde empieza y dónde acaba, cuánto está inclinada y si sus caras van a 90° (lo que delata una caja aunque esté girada).
- **Calidad de 0 a 100**: premia mecánica visible, variedad, curvas y detalle; nunca premia recortar.
- **Presupuesto orientativo de triángulos**: ya no obliga a bajar; si el modelo se acerca a su límite, propone **seccionarlo** en bloques.
- Con los anclajes guardados: grosor declarado frente a grosor palpado en cada anclaje, y a qué anclaje está más cerca cada bulto.

## 9. El visor de revisión: el supervisor

Revisa vídeos de animación (velocidad, pies que patinan, carrera real, tendido, agachado) y modelos (usando el tacto), y da **PASS o FALLA**
con los motivos.

## 10. El flujo completo (ejemplo: una pata del Longinus)

1. Encadenar: cadera, rodilla, tobillo, pezuña.
2. Dar forma: carcasas, pistones, rótulas, estabilizadores.
3. Espejo: las cuatro patas.
4. Esqueleto con límites y bisagras.
5. Comprobar con el informe y la contrasonda; corregir lo que marquen.
6. Palpar con el tacto: calidad, mapa, presupuesto.
7. Mirar la lámina, y que la persona dé el visto bueno.

## Límites, con honestidad

- Probada en pruebas y en dos modelos reales (tanques v3 de Codex y el caza de Claude), no en muchos más.
- La calidad puede salir inflada (al caza le dio 97 y es sencillo); sus pesos salen de solo tres juicios de la persona.
- Las formas son geométricas: lo orgánico (un cuerpo) sale estilizado, no realista.
- Algunas piezas del kit gastan muchos triángulos (pernos, rótulas).
- Lo bonito o feo lo decide el ojo de la persona: la herramienta evita errores, no garantiza un buen diseño.

Dónde está: `kit_cadena/` y `taller_tacto/`, con su LEEME y la prueba `kit_cadena/pruebas/pata_longinus.py`.
