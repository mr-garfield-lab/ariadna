"""Prueba del taller: el boceto «Lego» del IFV debe FALLAR y el Caimán aprobado PASAR.  py -3.12 probar.py"""
import subprocess, sys
from pathlib import Path
AQUI = Path(__file__).resolve().parent
IFV = AQUI.parent.parent / "ifv_anfibio"
casos = [(IFV / "_boceto" / "ifv.blend", 1, "boceto Lego"), (IFV / "ifv.blend", 0, "Caimán aprobado")]
for modelo, esperado, nombre in casos:
    r = subprocess.run([sys.executable, str(AQUI / "tacto.py"), str(modelo), "--salida", str(AQUI / "pruebas" / nombre.split()[0].lower())])
    assert r.returncode == esperado, f"{nombre}: salida {r.returncode}, se esperaba {esperado}"
print("TALLER TACTO: PASS")
