# kit_cadena — modelar encadenando anclajes

Idea de la persona (2026-11-29): «darle clic, guardar el punto de origen e ir encadenándolo hasta darle la forma».
En vez de colocar cada pieza con coordenadas sueltas, el agente lleva una «tortuga» 3D: marca un punto, avanza o gira desde él,
guarda el siguiente con un nombre y engancha las piezas del `kit_hardsurface` a esos anclajes. Si cambia un ángulo, todo lo que
cuelga detrás se mueve con él (al regenerar el script).

```python
import sys; sys.path.insert(0, r"RUTA/AL/REPO")
from kit_cadena import Cadena
from kit_hardsurface import EnsambladorHardSurface

ens = EnsambladorHardSurface("Unidad", bpy.context.scene.collection)
sub = ens.crear_subconjunto(ens.crear_modulo("pata"), "huesos")
c = Cadena("pata_FL", origen=(2.0, 1.8, 2.7), adelante=(1, 0.35, 0), arriba=(0, 0, 1))
c.punto("cadera", radio=(0.40, 0.36))
c.girar(cabeceo=50).avanzar(1.8).punto("rodilla", radio=0.30)      # cabeceo + sube la punta
c.girar(cabeceo=-125).avanzar(3.4).punto("tobillo", radio=0.24)
c.forma(ens, sub, "femur", "cadera", "rodilla")                     # carcasa que sigue la cadena
c.piston(ens, sub, "piston", "cadera", "rodilla", desfase=(0, 0.4, 0.15))
c.rotula(ens, sub, "rotula_rodilla", "rodilla")
r = c.rama("estabilizador").ir("tobillo").apuntar((5.5, 1.9, 0.1)).avanzar(1.2).punto("estab_pie", radio=0.1)
Cadena.guardar()            # deja los anclajes en la escena: el taller de tacto los lee
print(Cadena.describir())   # tabla de texto: posición, largo y giro de cada anclaje
```

| Orden | Qué hace |
| --- | --- |
| `punto(nombre, radio)` | guarda un anclaje (posición + orientación); `radio` = número o `(ancho, alto)` de la sección |
| `avanzar(d)`, `mover(lado, arriba, adelante)` | desplaza en el marco local |
| `girar(cabeceo, guinada, alabeo)` | grados; cabeceo + sube la punta, guiñada + hacia el lado (X local), alabeo gira sobre el avance |
| `apuntar(destino)` | mira hacia un punto o un anclaje |
| `ir(nombre)`, `rama(nombre)` | volver a un anclaje; abrir una cadena nueva que sale del último |
| `forma(ens, sub, nombre, desde, hasta)` | carcasa octogonal (o `perfil=`) que sigue la cadena con los radios interpolados |
| `piston(...)`, `rotula(...)`, `Cadena.enganchar(obj, anclaje, ...)` | piezas colocadas en el marco de los anclajes |
| `Cadena.en(anclaje, lado, arriba, adelante)` | punto del mundo en el marco de un anclaje |
| `Cadena.describir()`, `Cadena.guardar()` | texto para el agente; anclajes en la escena para el tacto |

## Espejo: una definición, cuatro patas
`Cadena(..., espejo="x" | "y" | "xy")` diseña igual que la original y guarda los anclajes reflejados en esos ejes del mundo. Se escribe la pata
una vez como función y se llama cuatro veces:
```python
def pata(s, espejo):
    c = Cadena(f"pata{s}", origen=(1.55, 1.9, 2.8), adelante=(1, 0.35, 0), arriba=(0, 0, 1), espejo=espejo)
    c.punto(f"cadera{s}", radio=0.4).girar(cabeceo=50).avanzar(1.8).punto(f"rodilla{s}", radio=0.3) ...
for s, e in (("_FL", None), ("_FR", "x"), ("_RL", "y"), ("_RR", "xy")):
    pata(s, e)
```
El origen, las direcciones y los destinos de `apuntar` se dan **sin reflejar** (como en la pata original). Con un número impar de ejes
reflejados el «lado» local se invierte para que el marco siga siendo de mano derecha; los desfases de `piston` se reflejan solos.

## Esqueleto: los anclajes se convierten en huesos
`Cadena.esqueleto()` crea un esqueleto de Blender: un hueso por cada anclaje que articula, desde la articulación anterior hasta él, con su
jerarquía (las patas cuelgan de `raiz`) y el «arriba» del anclaje como giro del hueso. Cada pieza hecha con `forma`, `piston`, `rotula` o
`enganchar` se pesa entera (rígida) a su hueso con un modificador Armature, **sin tocar la jerarquía Raíz → Módulo → Subconjunto**.
Los puntos intermedios de forma se marcan con `punto(..., articula=False)` para que no creen hueso.

Para posar: `Cadena.doblar(esqueleto, "rodilla_FL", cabeceo=35)` dobla **esa articulación** (mueve lo que sale de ella), con los mismos
signos que `girar`. El hueso guarda en `gira_en` el anclaje donde pivota (el hueso «rodilla» va de la cadera a la rodilla y gira en la cadera).

## Vestir, cables, límites y secciones adaptativas
- `vestir(ens, sub, nombre, desde, hasta, placas=3, lados=("arriba", "fuera"), pernos=0.5, filas_pernos=1, bridas=True)`: placas superpuestas
  que siguen el hueso en los lados pedidos (`arriba`, `abajo`, `fuera`, `dentro`), pernos sobre cada placa (separación en m; 0 = ninguno)
  y una brida en cada articulación del tramo. Las placas quedan un poco hundidas en la carcasa: no flotan.
- `cable(ens, sub, nombre, desde, hasta, desfase=..., sag=0.2)`: manguera que cuelga entre dos anclajes. En el esqueleto cada vértice se
  reparte entre el hueso de `desde` y el de `hasta` según dónde cae, así que **se curva al doblar** en vez de soltarse.
- **Pistones que se estiran**: al crear el esqueleto, la camisa sigue al hueso de `desde` y el vástago al de `hasta`, y cada mitad apunta a la
  otra (Damped Track). Al doblar, el pistón se encoge o se alarga y sigue alineado.
- `punto(..., limites={"cabeceo": (-20, 80)})`: rango de la articulación en grados; los ejes que no se dan quedan bloqueados. El esqueleto lo
  aplica como restricción (Limit Rotation) y `doblar` lanza un error si se pide un ángulo fuera del rango.
- `forma(..., pasos="auto")` (por defecto): una sección por tramo recto y más solo donde la cadena gira o cambia de grosor. En la prueba,
  el fémur baja de 556 a 316 triángulos.

## Comprobar, barrer, exportar e informe (ver `INVESTIGACION.md`)
- `Cadena.comprobar(tol=0.03)`: lista de piezas sueltas (medido sobre la malla real; vacía = todo unido).
- `Cadena.barrer(esqueleto)`: lleva cada articulación con límites a sus extremos y avisa de los tramos que se atraviesan más que en reposo,
  p. ej. «rodilla con cabeceo -20°: tramo cadera→rodilla atraviesa tramo rodilla→tobillo». Ignora pistones y cables.
- `Cadena.exportar(esqueleto, "articulaciones.json")`: pivotes, padre, ejes, límites y piezas de cada articulación, para el motor.
- `Cadena.informe(esqueleto)`: anclajes + uniones + barrido en un solo texto. **Léelo después de cada cambio.**

## Uniones con tipo y tipo de articulación (idea de los «mates» de Procedura)
- `Cadena.unir(tipo, a, b)` declara cómo encajan dos anclajes, normalmente de cadenas distintas (la coxa y su montura del chasis):
  `fija` (misma posición y orientación), `bisagra` (misma posición y mismo eje de giro), `rotula` (misma posición), `clavija` (`a` metida
  por el eje de `b` entre `profundidad` m) y `deslizante` (sobre ese eje, a cualquier profundidad). `tol` en m y `angulo` en grados.
- `Cadena.comprobar_uniones()` devuelve una línea por unión que no encaja («fija coxa_FL–montura_mala: los anclajes están a 0.100 m»).
  También sale en `informe()` y en `exportar()`.
- `punto(..., union="bisagra")`: la articulación solo dobla en cabeceo (sin límites, gira libre en cabeceo); `doblar` rechaza guiñada o
  alabeo y `comprobar_uniones` avisa si se le dieron límites en otro eje. `union="rotula"`: los tres ejes.

## Lámina estándar
`Cadena.lamina("lamina.png", vistas=("frente", "lado", "arriba", "tres_cuartos"))` renderiza sin ventana, encuadra solo lo visible y
pega las vistas en una fila, siempre con las mismas cámaras y luz. Sirve para revisar a ojo, o para pasársela a un revisor de imágenes
**después** de que `informe()` salga limpio (la búsqueda recomienda primero los chequeos geométricos y luego el visual, de uno en uno).

## Contrasonda (del hueso hacia fuera) y `en_tramo`
- `Cadena.contrasonda(desde, hasta, anillos=12, rayos=16, objetos=[piel])`: idea de la persona («¿el sondeo necesita un contrasondeo?»).
  El taller de tacto palpa de fuera hacia dentro; esta palpa **desde el eje del hueso hacia la piel**, en anillos a lo largo del tramo,
  y da una tabla de radios en mm (lado, delante, -lado, detrás) y los **bultos**: un rayo que salta más de un 20 % sobre el mismo rayo
  en los anillos vecinos. Con `objetos` palpa solo esa piel (lo fiable cuando el tramo nace dentro de otra pieza). Encontró, con números,
  tres fallos que a ojo no se veían o se diagnosticaban mal: masas del antebrazo desplazadas, el brazo fundido con el costado y el
  solapamiento del hombro.
- `Cadena.en_tramo(desde, hasta, t, lado, arriba)`: punto a una fracción del tramo **con la orientación del tramo**. Hace falta porque un
  anclaje guarda su marco antes del siguiente giro: «5 cm delante del codo» con `en()` sigue la dirección del húmero, no la del antebrazo.
- En una cadena reflejada, «lado» (X local) apunta al revés que en la original, para que el marco siga siendo de mano derecha.

## Modelado orgánico «en molde» (prueba `pruebas\torso_brazos.py`)
Torso y brazos con unión suave (metaballs) y masas musculares colgadas de anclajes, construidos **por capas** (idea de la persona: «como
un molde, inyectando la información de a poco»): 1 molde (silueta) → 2 masas principales → 3 secundarias → 4 detalle, con una foto tras
cada capa (`capas.png`). Lecciones: con rigidez 2 una metaball se ve al 57,5 % de su radio; la unión suave funde masas cercanas aunque
no se toquen, así que cada brazo va en **su propia superficie**; el corte de busto se limita al tronco. Estado: brazos y espalda
correctos según la contrasonda; hombros con costura visible, pectorales y abdomen aún planos. Estilizado, no realista.

## Con el taller de tacto
`tacto.md` añade, si el modelo guardó anclajes, una tabla **radio declarado frente a radio palpado** en cada anclaje (24 rayos en su
plano) y dice a qué anclaje está más cerca cada bulto. Un palpado mucho mayor = algo sobresale ahí; «0 rayos con eco» = el anclaje quedó
fuera de la pieza (en la prueba pasa en la punta de un estabilizador, justo en la tapa).

## Pruebas
- `pruebas\pata_vestida.py`: pata con placas, pernos, bridas, manguera, pistón y límites. Comprueba que las secciones adaptativas gastan menos,
  que `doblar` se niega a pasar del límite, que el pistón cambia de largo y sigue alineado, y que la manguera sigue a la tibia. 12 540 tris
  (pernos 3 280, rótulas 2 028, placas 2 200, carcasas 1 696, pistón 1 628, cable 980, bridas 728).
- `pruebas\longinus_cuatro_patas.py`: chasis y cuatro patas de una sola definición (45 anclajes, 17 huesos), monturas unidas «fijas», una clavija en su zócalo, una montura desplazada y una clavija torcida que se detectan, rodilla tipo bisagra y lámina estándar. Comprueba la simetría exacta,
  que el marco reflejado es de mano derecha, la jerarquía de huesos, y que `doblar("rodilla_FL")` sube la tibia sin mover el fémur ni otra pata.
`blender -b --factory-startup --python-exit-code 1 --python pruebas\pata_longinus.py -- pruebas\salida` construye una pata del Longinus
(coxa, fémur, tibia, pezuña, 3 estabilizadores con pistones; 14 anclajes), comprueba los giros de la tortuga y que la pezuña y los
estabilizadores lleguen al suelo, y deja `pata.blend`, `lamina.png` y `anclajes.txt`.

**Límites:** `forma` usa secciones octogonales interpoladas: con muchos pasos sube rápido de triángulos (la pata de prueba: 13 388).
Los radios palpados se miden con rayos cortos; dos piezas muy juntas pueden confundirse. Los pernos y las rótulas del kit son caros en triángulos: para unidades pequeñas, `pernos=0` o rótulas más pequeñas. Probado con estas dos pruebas, no con un modelo de producción.
