# Taller de tacto

Deja a un agente **palpar** su modelo 3D y leer cómo va quedando, sin depender de imágenes: es como ecolocalización.
Rayos lanzados desde cinco lados devuelven la **silueta en braille** (caracteres Unicode de 8 puntos que una IA lee como texto) y el
**relieve** en 10 niveles; **cortes** horizontales dicen si cada sección es una caja o tiene chaflanes y curvas; la **superficie** dice
qué parte del área son caras planas paralelas a los ejes (lo que delata las cajas); la **estructura** cuenta piezas, triángulos,
flotantes y apoyos; la **sonda envolvente** rodea el modelo con 642 emisores como un sonar y da un mapa del casco (redondez, simetría); la
**malla** dice si hay aristas de más de dos caras, normales invertidas o caras que se cruzan; y todo se compara con las **reglas de estilo**.

```powershell
py -3.12 tacto.py MODELO.blend --salida CARPETA [--tris 8000]   # una vez → tacto.json y tacto.md (exit 0 = PASS)
py -3.12 tacto.py MODELO.blend --taller                           # mientras modelas: cada vez que guardas, avisa de lo que cambió
py -3.12 probar_cajas.py                                         # prueba: un cubo falla la regla de cajas y un disco pasa
```

Ejemplo del modo taller: `05:00 · piezas: 51 → 355 · área alineada con ejes: 0.801 → 0.577 · veredicto: FALLA → PASS`.

| Regla | Falla si |
| --- | --- |
| triángulos | **ya no falla por pasarse**: `--tris N` es una referencia del juego (avisa) y solo `--tris-max N` es un límite duro, si de verdad se pide |
| piezas flotantes | alguna pieza no toca a ninguna otra (margen 2,5 cm) |
| parece de cajas | perpendicularidad de los paneles grandes ponderada por su superficie > 0,35, o más del 72 % del área alineada con los ejes en un conjunto de piezas o en una malla única que llena su caja orientada y está dominada por paneles planos |
| detalle mínimo | menos del 14 % de saltos de relieve al palpar |
| apoyado en el suelo | ningún punto a menos de 2 cm del punto más bajo |
| malla sana | alguna arista con más de dos caras (rompe motores) o una pieza cerrada con las normales hacia dentro |

Las caras que se cruzan dentro de una pieza y los bordes abiertos se cuentan pero no hacen fallar: en piezas de juego son normales.

**Límites:** los umbrales salen de dos modelos (boceto Lego y Caimán) y hay que recalibrarlos con más casos. En personajes posados las
piezas giradas bajan el «área alineada», así que esa regla dice poco en infantería. Las vistas son las de Blender (la «frontal» mira por el
eje Y): en un vehículo orientado a lo largo de X, la «frontal» es su costado. Si el modelo está unido en una sola malla, «piezas» vale 1 y
los flotantes no se pueden medir.

## Mejoras (tarea 255, 2026-11-29)
Tras la mano y los drones del experimento:
- **Escenografía por forma**: se ignoran los suelos y marcas pintadas aunque no se llamen «suelo» (láminas planas más anchas que 3 veces el modelo, o sin grosor < 2 mm). Antes un suelo de 350 m dejó el dron A con «área alineada 0,998».
- **Relieve local** en cada eco: quita la pendiente general y deja ver curvas suaves (1-9 sobresale, a-i hundido, `.` liso, `#` borde).
- **Cortes en los ejes X e Y** (además de los horizontales).
- **Perfil de proporciones**: ancho y alto de 16 tramos a lo largo del lado largo, relativos al máximo (muñeca frente a palma, morro frente a cola).
- **Bultos**: vértices que se separan de sus vecinos; da coordenadas. **Límite**: en la mano marcó yemas y nudillos (9-12 mm), no el bulto del pulgar; sirve como pista, no como detector fiable.
- **Anclajes de `kit_cadena`**: si el modelo los guardó, radio declarado frente a palpado en cada anclaje y el anclaje más cercano a cada bulto.

## Calidad, presupuesto orientativo y secciones (2026-11-29, a petición de la persona)
Idea de la persona: el tacto **no debe empujar a bajar triángulos para cumplir una cuota** (eso mató detalle en el Longinus con tacto); debe
**ayudar a crear un modelo detallado**, premiar la calidad y, si el modelo se acerca a su límite, **seccionarlo** en vez de recortarlo.
- **Presupuesto orientativo** (`--nivel masas|estandar|heroe`, por defecto `estandar`). Para una sola malla se multiplica la superficie
  envolvente por la densidad del nivel (masas 15–60, estándar 40–110, héroe 110–260 triángulos/m²), con el mínimo de una pieza.
  Para ensamblajes se usa el número de piezas y los triángulos por pieza del nivel (masas 12–30, estándar 25–60, héroe 60–130).
  El informe indica si el modelo está *por debajo*, *dentro* o *por encima* del rango. En ensamblajes, la envolvente da una segunda opinión.
- **Calidad 0-100** (alta ≥ 70, buena ≥ 50): premia mecánica visible (30 %), variedad de formas (25 %), curvas y chaflanes (20 %), detalle por
  pieza (15 %) y ausencia de paneles grandes lisos (10 %). **No premia recortar.** Los pernos y los eslabones de oruga no cuentan como mecánica.
  Ordena como eligió la persona a ciegas: dron con tacto (56) sobre sin tacto (27); Longinus detallado (66) sobre el más «de chapa» (60);
  Caimán 72; tanques 60-63 (la persona dijo «tienen algo de caja»). **Ojo:** pesos ajustados con solo tres juicios; es una brújula, no una nota.
- **Secciones**: si el modelo está al 85 % o más de su referencia, propone repartirlo en bloques de ~35 % de la referencia que se cargan, se ocultan o
  se simplifican por separado, con la tabla de triángulos por módulo.
- **Dónde gasta / dónde falta**: piezas con muchos triángulos y sin curvas (candidatas a simplificar primero) y piezas grandes, planas y casi vacías
  (candidatas a ganar detalle).
- Los GLB llegan triangulados: se recomponen los polígonos coplanares antes de medir curvatura y paneles grandes.
**Límite:** la calidad no ve losas inclinadas que parezcan cajas (los tanques salen «buena»); sigue mandando el ojo.

## Mapa de piezas y cajas en cualquier orientación (2026-11-29, a petición de la persona)
La persona: que la herramienta sepa **dónde empieza y dónde acaba** cada pieza y vea las cosas **inclinadas**, para que un octógono o una cuña salgan
con forma y no como bloques. Ahora, con los polígonos coplanares recompuestos, cada pieza tiene un **mapa**: su caja orientada (PCA, en cualquier
inclinación) con **inicio → fin** sobre su eje mayor, medidas, inclinación respecto a los ejes, número de paneles planos, cuánto cubren los 6 mayores,
cuánto llena su caja y su **ortogonalidad** (si los paneles grandes van a 0°/90° entre sí). El informe trae el mapa de las 12 piezas mayores.
- **Bloque** = pieza grande (≥ 15 % del modelo) con los 6 paneles mayores ≥ 75 % de su superficie, ortogonalidad ≥ 0,85 y relleno ≥ 0,65. Cada bloque
  sale con consejos («inclinar o achaflanar caras…», «partir el panel mayor…», «dar forma propia al volumen…»).
- **Ortogonalidad de las piezas grandes** (media ponderada por área): ve las cajas aunque estén giradas o biseladas, que la regla de «área alineada»
  no veía. Calibrada: boceto Lego 0,94, dron de cajas 0,90, Longinus 0,84 / 0,74, dron elegido 0,68, Caimán 0,62. Falla por encima de 0,88.
- La calidad tiene un componente «sin bloques» y un tope: si el modelo no pasa la regla de cajas, no pasa de 45 («básica»).
**Límite:** los tanques (0,61-0,67) salen sin bloques ni paneles excesivos, y la persona los ve «con algo de caja»: falta saber qué ve exactamente.

La regla cuenta solo los pares a 90°. Ponderar por la superficie que cubren los seis paneles mayores evita que seis facetas pequeñas de una piel curva decidan todo el resultado. La ortogonalidad se conserva como dato. Ejecuta `py -3.12 probar_cajas.py` para verificar la regla con cubos, un disco con tapas planas y el GLB original del caza.

Cuando una sola malla supera el 85 % de la referencia, el tacto puede proponer cortes planos en el JSON. `--eje-largo x|y` permite fijar el eje del perfil y de esos cortes cuando domina la envergadura.
