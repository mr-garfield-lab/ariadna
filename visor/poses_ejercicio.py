"""Traduce movimientos anatómicos al rig de Ariadna (−Y delante, Z arriba, D a −X)."""

import json
import math
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector


LADOS = {"D": -1, "I": 1}
ABAJO = Vector((0, 0, -1))
FRENTE = Vector((0, -1, 0))
EJE_FLEXION = Vector((-1, 0, 0))
SEGMENTOS = ("clavicula", "codo", "muneca", "rodilla", "tobillo", "bola_pie", "punta_pie")
ANGULOS = {"abduccion_hombro", "flexion_hombro", "rotacion_externa_hombro", "flexion_codo",
           "flexion_cadera", "abduccion_cadera", "flexion_rodilla", "inclinacion_pie"}
TOLERANCIA_APOYO_M = 0.02


def cargar_biblioteca(ruta):
    """Devuelve las fases resolubles en orden y los ejercicios pendientes de columna."""
    biblioteca = json.loads(Path(ruta).read_text(encoding="utf-8-sig"))
    if biblioteca.get("version") != 1:
        raise ValueError("La biblioteca de ejercicios debe tener version 1.")
    poses, pendientes, nombres = [], [], set()
    for ejercicio in biblioteca["ejercicios"]:
        if ejercicio.get("estado") == "pendiente de columna":
            pendientes.append(ejercicio["nombre"])
            continue
        for fase in ejercicio["fases"]:
            nombre = f"{ejercicio['id']}_{fase['id']}"
            if nombre in nombres:
                raise ValueError(f"Fase repetida en la biblioteca: {nombre}")
            nombres.add(nombre)
            movimientos = {}
            for lado in LADOS:
                m = {**fase.get("ambos", {}), **fase.get(lado, {})}
                desconocidos = m.keys() - ANGULOS - {"pie"}
                if desconocidos:
                    raise ValueError(f"{nombre}/{lado}: movimientos desconocidos {sorted(desconocidos)}")
                for clave in m.keys() & ANGULOS:
                    angulo = m[clave]
                    if type(angulo) not in (int, float) or not math.isfinite(angulo):
                        raise ValueError(f"{nombre}/{lado}: {clave} debe ser un ángulo finito en grados.")
                if m.get("pie", "plano") not in ("plano", "antepie", "libre"):
                    raise ValueError(f"{nombre}/{lado}: pie debe ser plano, antepie o libre.")
                movimientos[lado] = m
            poses.append({"nombre": nombre, "ejercicio": ejercicio["nombre"], "fase": fase["nombre"],
                          "movimientos": movimientos})
    if not poses:
        raise ValueError("La biblioteca de ejercicios no contiene fases resolubles.")
    return poses, pendientes


def giro(eje, grados):
    return Quaternion(eje, math.radians(grados))


def marco(direccion, flexion):
    """Y sigue el segmento y Z apunta hacia el lado al que se dobla la articulación."""
    y = direccion.normalized()
    x = y.cross(flexion).normalized()
    return Matrix((x, y, x.cross(y))).transposed()


def orientar_segmento(reposo, direccion, flexion, frente=FRENTE):
    return marco(direccion, flexion) @ marco(reposo.col[1], frente).transposed() @ reposo


def frente_reposo(hueso):
    """Hacia dónde se dobla la articulación de debajo en reposo. Un esqueleto con el codo o la rodilla ya doblados en reposo (p. ej. MakeHuman)
    lo guarda en el hueso; los de un tramo recto en reposo no lo llevan y es FRENTE."""
    return Vector(hueso.bone.get("frente_reposo", FRENTE))


def orientar(hueso, orientacion):
    matriz = orientacion.to_4x4()
    matriz.translation = hueso.head
    ubicacion, escala = hueso.location.copy(), hueso.scale.copy()
    hueso.matrix = matriz
    # La matriz obtiene la rotación local. El depsgraph aplica después los límites del rig.
    hueso.location, hueso.scale = ubicacion, escala
    return [round(math.degrees(x), 3) for x in hueso.rotation_euler]


def bisagra(hueso, flexion):
    # la flexión se cuenta desde el tramo recto: si el reposo ya viene doblado (MakeHuman), se descuenta
    matriz = hueso.matrix.to_3x3().normalized()
    return matriz @ giro((1, 0, 0), flexion - hueso.bone.get("flexion_reposo", 0.0)).to_matrix()


def ritmo_clavicular(abduccion):
    return 0.3 * max(0.0, abduccion - 30.0) / 3.0


def validar_armadura(arm):
    requeridos = {"raiz", *(f"{segmento}_{lado}" for segmento in SEGMENTOS for lado in LADOS)}
    faltan = requeridos - set(arm.pose.bones.keys())
    if faltan:
        raise ValueError(f"La armadura no tiene los huesos de ejercicio: {', '.join(sorted(faltan))}")


def posar(arm, pose):
    """Con la armadura en reposo, coloca una fase de la raíz hacia los extremos."""
    huesos = arm.pose.bones

    pedidos, giros = {}, {}

    def fijar(segmento, lado, orientacion):
        nombre = f"{segmento}_{lado}"
        pedidos[nombre] = orientacion
        giros[nombre] = orientar(huesos[nombre], orientacion)

    # La clavícula parte del ritmo de la postura A de 45° usado en piel_ia. La
    # orientación final del brazo ya incluye la clavícula, así que no se suma dos veces.
    for lado, signo in LADOS.items():
        m = pose["movimientos"][lado]
        clavicula = huesos[f"clavicula_{lado}"]
        ritmo = ritmo_clavicular(m.get("abduccion_hombro", 0)) - ritmo_clavicular(45)
        fijar("clavicula", lado, giro(FRENTE, signo * ritmo).to_matrix() @ clavicula.bone.matrix_local.to_3x3())

        muslo = huesos[f"rodilla_{lado}"].bone.matrix_local.to_3x3()
        frente_muslo = frente_reposo(huesos[f"rodilla_{lado}"])
        cadera = giro(EJE_FLEXION, m.get("flexion_cadera", 0)) @ giro(FRENTE, signo * m.get("abduccion_cadera", 0))
        fijar("rodilla", lado, orientar_segmento(muslo, cadera @ ABAJO, cadera @ FRENTE, frente_muslo))
    bpy.context.view_layer.update()

    for lado, signo in LADOS.items():
        m = pose["movimientos"][lado]
        reposo = huesos[f"codo_{lado}"].bone.matrix_local.to_3x3()
        flexion = giro(EJE_FLEXION, m.get("flexion_hombro", 0))
        abduccion = giro(FRENTE, signo * m.get("abduccion_hombro", 0))
        direccion = flexion @ abduccion @ ABAJO
        plano_codo = giro(direccion, -signo * m.get("rotacion_externa_hombro", 0)) @ flexion @ FRENTE
        fijar("codo", lado, orientar_segmento(reposo, direccion, plano_codo, frente_reposo(huesos[f"codo_{lado}"])))
        fijar("tobillo", lado, bisagra(huesos[f"tobillo_{lado}"], -m.get("flexion_rodilla", 0)))
    bpy.context.view_layer.update()

    for lado in LADOS:
        m = pose["movimientos"][lado]
        fijar("muneca", lado, bisagra(huesos[f"muneca_{lado}"], m.get("flexion_codo", 0)))
        if m.get("pie", "plano") != "libre":
            pie = huesos[f"bola_pie_{lado}"].bone.matrix_local.to_3x3()
            fijar("bola_pie", lado, giro(EJE_FLEXION, -m.get("inclinacion_pie", 0)).to_matrix() @ pie)
    bpy.context.view_layer.update()

    antepies = [lado for lado in LADOS if pose["movimientos"][lado].get("pie") == "antepie"]
    for lado in antepies:
        fijar("punta_pie", lado, huesos[f"punta_pie_{lado}"].bone.matrix_local.to_3x3())
    if antepies:
        bpy.context.view_layer.update()

    efectivos, limites, direcciones = {}, {}, {}
    for nombre, objetivo in pedidos.items():
        hueso = huesos[nombre]
        actual = hueso.matrix.to_3x3().normalized()
        reposo_local = hueso.parent.bone.matrix_local.inverted() @ hueso.bone.matrix_local
        pose_local = hueso.parent.matrix.inverted() @ hueso.matrix
        efectivos[nombre] = [round(math.degrees(x), 3) for x in (reposo_local.inverted() @ pose_local).to_euler("XYZ")]
        direcciones[nombre] = [round(x, 5) for x in actual.col[1]]
        error = math.degrees(objetivo.col[1].angle(actual.col[1]))
        if error >= 0.1:
            limites[nombre] = round(error, 2)
    return {"giros_solicitados_deg": giros, "giros_efectivos_deg": efectivos,
            "desvio_segmento_deg": limites, "direcciones": direcciones}


def zonas_de_apoyo(arm, reposo):
    """Identifica talón y antepié por el tobillo y la bola del pie en reposo."""
    inversa = np.array(arm.matrix_world.inverted())
    x, y, z = (reposo @ inversa[:3, :3].T + inversa[:3, 3]).T
    zonas = {}
    for lado, signo in LADOS.items():
        tobillo = arm.pose.bones[f"bola_pie_{lado}"].bone.head_local
        bola = arm.pose.bones[f"punta_pie_{lado}"].bone.head_local
        pie = (signo * x > 0) & (z < tobillo.z)
        zonas[lado] = {"talon": pie & (y >= tobillo.y), "antepie": pie & (y <= (tobillo.y + bola.y) / 2)}
    if not all(mascara.any() for pie in zonas.values() for mascara in pie.values()):
        raise ValueError("No se pudieron identificar los talones y antepiés de la malla en reposo.")
    return zonas


def alturas_de_apoyo(pose, puntos, zonas):
    apoyos = {}
    for lado, pie in zonas.items():
        tipo = pose["movimientos"][lado].get("pie", "plano")
        nombres = {"plano": ("talon", "antepie"), "antepie": ("antepie",), "libre": ()}[tipo]
        for nombre in nombres:
            apoyos[f"{lado}_{nombre}"] = float(puntos[pie[nombre], 2].min())
    return apoyos


def asentar(arm, apoyos):
    """Traslada la raíz en Z hasta que el apoyo declarado más bajo toque el suelo."""
    dz = -min(apoyos.values(), default=0.0)
    raiz = arm.pose.bones["raiz"]
    base_raiz = (arm.matrix_world @ raiz.bone.matrix_local).to_3x3()
    raiz.location = base_raiz.inverted() @ Vector((0, 0, dz))
    return dz
