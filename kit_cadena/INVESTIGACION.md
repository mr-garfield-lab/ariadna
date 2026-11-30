# ¿Existe algo parecido a kit_cadena? (búsqueda del 2026-11-29)

**Resumen:** cada pieza existe por separado. La combinación (anclajes con nombre para una IA + piezas mecánicas que se enganchan + esqueleto
automático + taller de tacto que palpa cada anclaje) no la encontramos tal cual. Lo más cercano es de 2026 y confirma la idea.

| Trabajo | Qué hace | Parecido con kit_cadena |
| --- | --- | --- |
| [Procedura](https://spatiaos.github.io/projects/procedura/) ([código](https://github.com/87003697/Procedura), [artículo](https://arxiv.org/pdf/2608.26238)) | Un LLM escribe el objeto como programa paramétrico (OpenSCAD): partes con nombre unidas por *mates* tipados (clavija-zócalo, bisagra); la posición se **resuelve** desde los marcos, nunca se adivina; cada parte pasa chequeos de compilación, unión y conectividad antes de entrar | **El más cercano.** Misma idea de marcos con nombre; ellos no tienen tortuga ni esqueleto para animar; nosotros no tenemos mates tipados |
| [aDSL: Agentic 3D Creation via Joint Agent-Program Design](https://arxiv.org/pdf/2608.17975) | Lenguaje con operadores para alinear **anclajes con nombre** y `attach_part`; bucle planificar-ejecutar-criticar; menos piezas flotantes y cruces | Anclajes con nombre y crítico de uniones |
| [3DCodeVerse](https://arxiv.org/pdf/2610.22341) | «Puerta de conectividad»: no se acepta una pieza flotante o que atraviesa otra sin verificarlo geométricamente | → añadimos `comprobar()` |
| [L3GO](https://arxiv.org/pdf/2402.09052) | Crítico espacial no visual (continuidad y solapes con cajas de Blender) | Igual que el taller de tacto, más simple |
| [LAM (CVPR 2026)](https://openaccess.thecvf.com/content/CVPR2026/papers/Gao_LAM_Language_Articulated_Object_Modelers_CVPR_2026_paper.pdf) | Texto → objeto articulado (URDF) con agentes que corrigen en bucle; articulación **sin colisiones** | → añadimos `barrer()` y `exportar()` |
| [ShapeCraft](https://arxiv.org/html/2510.17603), [3D-GPT](https://arxiv.org/pdf/2310.12945), [LL3M](https://www.researchgate.net/publication/394439477_LL3M_Large_Language_3D_Modelers) | Agentes que modelan con código de Blender; montan piezas por cajas envolventes | LL3M anota que suelen salir piezas desconectadas |
| [CodeGen-3D](https://scholarworks.sjsu.edu/cgi/viewcontent.cgi?article=7835&context=faculty_rsca) | Benchmark: **el fallo dominante son uniones que faltan o no encajan** | Justifica la herramienta |
| [build123d: joints](https://build123d.readthedocs.io/en/latest/joints.html) | CAD por código: `RigidJoint`, `RevoluteJoint` con límites, `connect_to()`; recomiendan uniones en vez de mover por coordenadas | Mismo principio, para CAD sin animación |
| [Skin modifier de Blender](https://docs.blender.org/manual/en/dev/modeling/modifiers/generate/skin.html) | Cadena de vértices con radios → malla; «Create Armature» → un hueso por arista | Lo mismo en orgánico, sin piezas mecánicas ni nombres |
| Rigging automático ([Puppeteer](https://arxiv.org/pdf/2508.10898): RigNet, UniRig…) | Esqueleto a partir de una malla ya hecha; fallan en robots | Al revés: nosotros sacamos el esqueleto de cómo se construyó |

## Qué tomamos (2026-11-29)
- `Cadena.comprobar()`: unión real sobre la malla (no cajas): cada pieza debe tocar otra a menos de 3 cm.
- `Cadena.barrer(esqueleto)`: lleva cada articulación a los extremos de su rango y avisa si un tramo atraviesa otro más que en reposo.
- `Cadena.exportar(esqueleto, ruta)`: articulaciones, pivotes, ejes, límites y piezas en JSON (lo que haría falta para un URDF o para Godot).
- `Cadena.informe(esqueleto)`: un solo texto con anclajes, uniones y barrido, para leer tras cada cambio.

- `Cadena.unir()` y `comprobar_uniones()`: uniones con tipo (fija, bisagra, rótula, clavija, deslizante), y `punto(..., union=)` para el tipo de articulación.
- `Cadena.lamina()`: vistas estándar para el revisor visual, que va **después** de los chequeos geométricos.

## Pendiente
- Que la posición se **resuelva** desde la unión (Procedura coloca la pieza a partir del mate; aquí la unión se comprueba, y para colocarla se
  usa `Cadena(..., desde=anclaje)`).
- Un revisor de imágenes automático que lea la lámina (hoy la mira el agente o la persona).
Fuentes leídas solo por sus resúmenes de búsqueda, no completas.
