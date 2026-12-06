# Visor (Ariadna)

El supervisor del kit: mide el modelo y da un veredicto **PASS / FALLA con motivos** (`revision.json` y `revision.md`). Arranca Blender en segundo
plano (`VISOR_BLENDER` con la ruta del ejecutable si `blender` no está en el PATH) y necesita Python 3.12 para la interfaz.

```powershell
py -3.12 visor.py modelo MODELO.blend --salida revision                  # cualquier modelo 3D: piezas, flotantes, apoyo, nota de calidad
py -3.12 visor.py modelo PATA.blend --modo-apoyo suspendido               # pieza suelta que no se apoya en el suelo
py -3.12 visor.py deformacion MODELO.blend --salida revision             # mueve el esqueleto y mide piel rasgada, hoyos, bultos y cruces
py -3.12 visor.py soportes MODELO.blend                                  # cuánto cuerpo sostiene cada hueso
py -3.12 visor.py rigido MODELO.blend --barrido                          # modelos de piezas rígidas: cruces, pistones, agarres, límites
```

Código de salida: `0` = PASS, `1` = FALLA, `2` = no se pudo revisar. Con `--contrato v2`, un resultado sin decisión (`UNKNOWN`) sale con `3` salvo que
se pase `--permitir-inconcluso`: el visor dice «no lo sé» en vez de inventar un PASS.

## Qué mide cada uno

- **`modelo`**: lo pasa por el taller de tacto (`../taller_tacto`). `--modo-apoyo suelo` (por defecto) exige que el modelo toque el suelo;
  `suspendido` lo permite colgando. `--formato ascii_v2` con `--roi` y `--sonda` mide ventanas y distancias concretas.
- **`deformacion`**: ver [`../movimiento/LEEME.md`](../movimiento/LEEME.md). Cada defecto de piel que se atraviesa a sí misma tiene identidad
  (`defectos.py`): nuevo, persistente, agravado o eliminado frente a la versión anterior, con su profundidad y si es roce, pliegue o atravesado.
- **`soportes`**: falla si un hueso sostiene medio cuerpo; avisa de huesos sin peso.
- **`rigido`** (`rigido_blender.py`): para robots y máquinas sin piel. Cruces entre piezas en cuatro niveles (contacto permitido, roce, penetración,
  colisión estructural), pistones y telescópicos coaxiales con su carrera, agarres mano–objeto, barrido de cada articulación respetando sus
  límites y ciclos de animación cuadro a cuadro.
- **Contacto personaje–objeto** (`contacto_blender.py`, sin comando propio):
  `blender -b ESCENA.blend --python contacto_blender.py -- SALIDA.json [--topes TOPES.json]` mide cuánto entra cada zona del cuerpo en un asiento,
  un mango o un equipo y lo clasifica como agarre, apoyo, contacto funcional o penetración. Sin tope medido para ese par, dice `UNKNOWN`.

## Límites

- Los umbrales salen de pocos modelos (un cuerpo humano y sus versiones, dos robots y un caza).
- Un modelo con dos esqueletos (uno de mando y otro que deforma) aún confunde a `soportes`: usa el que deforma.
- La revisión de vídeo, imagen y audio del laboratorio no se incluye: sus criterios están calibrados con nuestros proyectos.
