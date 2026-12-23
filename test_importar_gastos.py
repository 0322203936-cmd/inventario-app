"""Prueba la copia de gastos historicos con un Excel inventado (solo en choferes_test)."""
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest import mock

import openpyxl

from test_gastos_db import CLAVE, choferes, gastos_db
import importar_gastos_excel as imp

SP = "requerimiento vs proyeccion/WALMEX/Gastos/2026-07/CASETAS/"
FILAS = [
    [datetime(2026, 4, 7, 19, 48), "MXL", datetime(2026, 3, 7), "Ana", "CASETAS", 270, f"{SP}a.jpg,{SP}b.jpg", 700],
    ["14/07/2026 03:53", "MXL", "13/07/2026", "Ana", "COMIDA", 390.5, None, None, 45, 90.5, 300],
]


class Importar(unittest.TestCase):
    def setUp(self):
        with gastos_db._get_pool().connection() as con:
            con.execute("TRUNCATE gastos, gastos_fotos")

    def leer(self, filas):
        libro = openpyxl.Workbook()
        libro.active.title = imp.HOJA
        for f in [imp.ENCABEZADOS, *filas]:
            libro.active.append(f)
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "x.xlsx"
            libro.save(ruta)
            return imp.leer_excel(ruta)

    def test_copia_una_vez_y_detecta_cambios(self):
        registros = self.leer(FILAS)
        self.assertEqual(imp.importar(registros, False), (2, 0))
        self.assertEqual(gastos_db.obtener_reporte(), [])
        self.assertEqual(imp.importar(registros, True), (2, 0))
        self.assertEqual(imp.importar(registros, True), (0, 2))
        antes = gastos_db.obtener_reporte()
        self.assertEqual([g["fecha"] for g in antes], ["13/07/2026", "03/07/2026"])
        self.assertEqual(antes[0]["fecha_reg"], "13/07/2026 20:53")  # UTC -> Tijuana
        self.assertEqual(antes[1]["fotos"], [f"{SP}a.jpg", f"{SP}b.jpg"])
        self.assertEqual(antes[0]["comentarios"], ["45"])
        cambiadas = [FILAS[0], [*FILAS[1][:5], 1, *FILAS[1][6:]], [*FILAS[1][:3], "Beto", *FILAS[1][4:]]]
        with self.assertRaises(SystemExit) as e:
            imp.importar(self.leer(cambiadas), True)
        self.assertIn("renglon 3: monto", str(e.exception))
        self.assertEqual(gastos_db.obtener_reporte(), antes)  # tampoco entro el renglon nuevo
        self.assertEqual(imp.importar(self.leer([*FILAS, cambiadas[2]]), True), (1, 2))

    def test_renglon_invalido_no_copia_nada(self):
        with self.assertRaises(SystemExit) as e:
            self.leer([FILAS[0], [*FILAS[1][:2], "31/02/2026", *FILAS[1][3:]]])
        self.assertIn("renglon 3", str(e.exception))

    def test_quitar_foto_historica_no_toca_sharepoint(self):
        imp.importar(self.leer(FILAS), True)
        with mock.patch.object(choferes, "_get_sp_token", side_effect=AssertionError("toco SharePoint")):
            r = choferes.app.test_client().post("/api/eliminar_foto", json={"password": CLAVE, "foto_path": f"{SP}a.jpg"})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(gastos_db.obtener_reporte()[1]["fotos"], [f"{SP}b.jpg"])


if __name__ == "__main__":
    unittest.main()
