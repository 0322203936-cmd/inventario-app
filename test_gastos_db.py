"""Pruebas de gastos en PostgreSQL. Usan SOLO la base indicada en PRUEBAS_DATABASE_URL.

La base debe llamarse choferes_test: cada prueba la vacia.
"""
import base64
import os
import re
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

URL = os.environ["PRUEBAS_DATABASE_URL"]
if not URL.endswith("/choferes_test"):
    raise SystemExit("Las pruebas solo corren en la base choferes_test.")
_tmp = tempfile.TemporaryDirectory()
os.environ.update(DATABASE_URL=URL, GASTOS_DATABASE_URL=URL, GASTOS_FOTOS_DIR=_tmp.name,
                  SP_TENANT_ID="", SP_CLIENT_ID="", SP_CLIENT_SECRET="", SP_SITE_URL="", SP_FILE_PATH="")

import cv2
import numpy as np

import app as choferes
import gastos_db

CLAVE = re.search(r'pwd != "([^"]+)"', Path(choferes.__file__).read_text(encoding="utf-8")).group(1)


def foto(tono=120):
    ok, jpg = cv2.imencode(".jpg", np.full((600, 800, 3), tono, np.uint8))
    return "data:image/jpeg;base64," + base64.b64encode(jpg).decode()


def captura(**extra):
    datos = {
        "tipo": "gastos", "envio_id": str(uuid.uuid4()), "tienda": "MXL", "usuario": "Prueba",
        "fecha": "03/12/2026",
        "casetas": {"fotos": [foto(), foto(60)], "monto": 0, "comentario": ""},
        "comida": {"fotos": [], "monto": 150.55, "comentario": "Comida <b>equipo</b>"},
        "otros": {"fotos": [], "monto": 0, "comentario": ""},
    }
    datos.update(extra)
    return datos


class Pruebas(unittest.TestCase):
    def setUp(self):
        self.web = choferes.app.test_client()
        with gastos_db._get_pool().connection() as con:
            con.execute("TRUNCATE gastos, gastos_fotos")

    def enviar(self, *capturas):
        return self.web.post("/gastos/sync", json={"pendientes": list(capturas)}).get_json()

    def contar(self, tabla="gastos"):
        with gastos_db._get_pool().connection() as con:
            return con.execute(f"SELECT count(*) AS n FROM {tabla}").fetchone()["n"]

    def archivos(self):
        return sorted(p for p in Path(_tmp.name).rglob("*") if p.is_file())

    def test_guarda_y_muestra(self):
        self.assertTrue(self.enviar(captura())["ok"])
        g, = gastos_db.obtener_reporte()
        self.assertEqual((g["fecha"], g["monto"], len(g["fotos"])), ("03/12/2026", 150.55, 2))
        self.assertEqual(g["categoria"], ["CASETAS", "COMIDA"])
        html = self.web.get("/reporte").get_data(as_text=True)
        self.assertIn("03/12/2026", html)
        self.assertIn("150.55", html)
        self.assertNotIn("<b>equipo</b>", html)
        for ruta in g["fotos"]:
            grande = self.web.get("/api/foto", query_string={"path": ruta})
            chica = self.web.get("/api/foto", query_string={"path": ruta, "thumb": "1"})
            self.assertEqual((grande.status_code, chica.status_code), (200, 200))
            self.assertLess(len(chica.data), len(grande.data))

    def test_reenvio_no_duplica(self):
        c = captura()
        with ThreadPoolExecutor(8) as hilos:
            res = list(hilos.map(lambda _: gastos_db.guardar_gasto(c), range(8)))
        self.assertEqual(sum(res), 1)
        self.assertTrue(self.enviar(c)["ok"])
        self.assertEqual((self.contar(), self.contar("gastos_fotos")), (2, 2))

    def test_si_falla_no_queda_nada_y_avisa(self):
        antes = self.archivos()
        real, llamadas = gastos_db._escribir_foto, []

        def falla(*a):
            llamadas.append(a)
            if len(llamadas) == 2:
                raise OSError("disco lleno")
            return real(*a)
        c = captura()
        with mock.patch.object(gastos_db, "_escribir_foto", falla):
            r = self.enviar(c)
        self.assertFalse(r["ok"])
        self.assertEqual((self.contar(), self.archivos()), (0, antes))
        self.assertTrue(self.enviar(c)["ok"])

    def test_uno_malo_no_detiene_a_los_demas(self):
        bueno, malo = captura(), captura(fecha="31/02/2026")
        r = self.enviar(malo, bueno)
        self.assertFalse(r["ok"])
        self.assertEqual(r["guardados"], [bueno["envio_id"]])
        self.assertEqual(r["errores"][0]["envio_id"], malo["envio_id"])

    def test_rechaza_datos_invalidos(self):
        vacio = {"fotos": [], "monto": 0, "comentario": ""}
        for malo in (
            captura(envio_id="../../x"), captura(tienda=""),
            captura(comida={"monto": "NaN", "comentario": "x"}), captura(comida={"monto": -5}),
            captura(casetas={"fotos": ["data:image/jpeg;base64,PGh0bWw+"]}),
            captura(casetas=vacio, comida=vacio, otros=vacio),
        ):
            self.assertFalse(self.enviar(malo)["ok"])
        self.assertEqual(self.contar(), 0)

    def editar(self, categorias, clave=CLAVE, **extra):
        return self.web.post("/api/editar_gasto", json={"password": clave, "categorias": categorias, **extra})

    def test_editar(self):
        self.enviar(captura(), captura())
        g, = gastos_db.obtener_reporte()
        filas = g["detalles"]["COMIDA"]["row_nums"]
        self.assertEqual(len(filas), 2)
        nuevo = {"COMIDA": {"monto": 300.10, "row_nums": filas, "monto_tickets": 100.10, "monto_comentario": 200}}
        self.assertEqual(self.editar(nuevo, clave="mala").status_code, 403)
        self.assertEqual(self.editar(nuevo, viaticos=900).status_code, 200)
        g, = gastos_db.obtener_reporte()
        self.assertEqual((g["monto"], g["viaticos"]), (300.10, 900.0))
        # Categoria que no corresponde: no cambia nada.
        self.assertEqual(self.editar({"CASETAS": {"monto": 1, "row_nums": filas}}, viaticos=1).status_code, 400)
        g, = gastos_db.obtener_reporte()
        self.assertEqual((g["monto"], g["viaticos"]), (300.10, 900.0))

    def test_foto_eliminada_conserva_archivo(self):
        self.enviar(captura())
        antes = self.archivos()
        ruta = gastos_db.obtener_reporte()[0]["fotos"][0]
        r = self.web.post("/api/eliminar_foto", json={"password": CLAVE, "foto_path": ruta})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(len(gastos_db.obtener_reporte()[0]["fotos"]), 1)
        self.assertEqual(self.web.get("/api/foto", query_string={"path": ruta}).status_code, 404)
        self.assertEqual(self.archivos(), antes)

    def test_fotos_anteriores_salen_de_la_pc(self):
        sp = "requerimiento vs proyeccion/WALMEX/Gastos/2026-08/COMIDA/Ruta 1 ñ.jpg"
        sb = "https://x.supabase.co/storage/v1/object/public/gastos-fotos/2026-07/OTROS/Ruta%202.jpg?t=1"
        falta = "requerimiento vs proyeccion/WALMEX/Gastos/2026-07/OTROS/no.jpg"
        sube = "requerimiento vs proyeccion/WALMEX/Gastos/../../fuera.jpg"
        self.enviar(captura())
        with gastos_db._get_pool().connection() as con:
            gid = con.execute("SELECT min(id) AS id FROM gastos").fetchone()["id"]
            for n, ruta in enumerate((sp, sb, falta, sube), 10):
                con.execute("INSERT INTO gastos_fotos (gasto_id, posicion, ruta) VALUES (%s,%s,%s)", (gid, n, ruta))
        jpg = base64.b64decode(foto().partition(",")[2])
        base = Path(_tmp.name)
        for archivo in ("historico/2026-08/COMIDA/Ruta 1 ñ.jpg", "historico/2026-07/OTROS/Ruta 2.jpg"):
            (base / archivo).parent.mkdir(parents=True, exist_ok=True)
            (base / archivo).write_bytes(jpg)
        with mock.patch.object(choferes, "_get_sp_token", side_effect=AssertionError("uso SharePoint")):
            for ruta in (sp, sb):
                r = self.web.get("/api/foto", query_string={"path": ruta})
                self.assertEqual((r.status_code, r.data), (200, jpg))
                chica = self.web.get("/api/foto", query_string={"path": ruta, "thumb": "1"})
                self.assertEqual(cv2.imdecode(np.frombuffer(chica.data, np.uint8), 1).shape, (270, 360, 3))
            sin_registro = sp.replace("Ruta 1", "Otra")
            for ruta in (falta, sube, sin_registro):
                self.assertEqual(self.web.get("/api/foto", query_string={"path": ruta}).status_code, 404)

    def test_no_abre_otros_archivos(self):
        for ruta in ("pc:../../app.py", "pc:C:/Windows/win.ini", "pc:gastos/nada.jpg"):
            self.assertEqual(self.web.get("/api/foto", query_string={"path": ruta}).status_code, 404)

    def test_sin_configurar_usa_el_excel(self):
        with mock.patch.dict(os.environ), mock.patch.object(choferes, "procesar_gastos") as viejo:
            del os.environ["GASTOS_DATABASE_URL"]
            self.assertTrue(self.enviar(captura())["ok"])
            viejo.assert_called_once()
        self.assertEqual(self.contar(), 0)


if __name__ == "__main__":
    unittest.main()
