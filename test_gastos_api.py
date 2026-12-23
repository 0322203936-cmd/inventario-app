"""Choferes en modo remoto hablando con el programa de la PC de verdad (por red local).

Usa SOLO la base choferes_test indicada en PRUEBAS_DATABASE_URL; la vacia en cada prueba.
"""
import os
import secrets
import tempfile
import threading
import unittest
from unittest import mock

URL = os.environ["PRUEBAS_DATABASE_URL"]
if not URL.endswith("/choferes_test"):
    raise SystemExit("Las pruebas solo corren en la base choferes_test.")
_tmp = tempfile.TemporaryDirectory()
CH, WM = secrets.token_hex(32), secrets.token_hex(32)
os.environ.update(DATABASE_URL=URL, GASTOS_DATABASE_URL=URL, GASTOS_FOTOS_DIR=_tmp.name,
                  GASTOS_API_CLAVE_CHOFERES=CH, GASTOS_API_CLAVE_WALMEX=WM,
                  SP_TENANT_ID="", SP_CLIENT_ID="", SP_CLIENT_SECRET="")

import requests
from waitress.server import create_server

import gastos_api
import gastos_db

servidor = create_server(gastos_api.app, host="127.0.0.1", port=0, threads=4)
threading.Thread(target=servidor.run, daemon=True).start()
API = f"http://127.0.0.1:{servidor.effective_port}"
os.environ["GASTOS_API_URL"] = API

import app as choferes
from test_gastos_db import CLAVE, captura


class Remoto(unittest.TestCase):
    def setUp(self):
        self.assertEqual(choferes.gastos_db.__name__, "gastos_remoto")
        self.web = choferes.app.test_client()
        with gastos_db._get_pool().connection() as con:
            con.execute("TRUNCATE gastos, gastos_fotos")

    def enviar(self, *c):
        return self.web.post("/gastos/sync", json={"pendientes": list(c)}).get_json()

    def test_recorrido_completo(self):
        c = captura(comida={"monto": 50, "comentario": "x"}, casetas=captura()["casetas"])
        self.assertTrue(self.enviar(c)["ok"])
        self.assertTrue(self.enviar(c)["ok"])
        g, = gastos_db.obtener_reporte()
        self.assertEqual(choferes.gastos_db.obtener_reporte(), [g])
        self.assertEqual(self.web.get("/reporte").status_code, 200)
        foto = g["fotos"][0]
        self.assertEqual(self.web.get("/api/foto", query_string={"path": foto}).status_code, 200)
        grande, chica = (self.web.get("/api/foto", query_string={"path": foto, "thumb": t}).data for t in "01")
        self.assertLess(len(chica), len(grande))
        r = self.web.post("/api/editar_gasto", json={"password": CLAVE, "viaticos": 700, "categorias": {
            "COMIDA": {"monto": 75.25, "row_nums": g["detalles"]["COMIDA"]["row_nums"]}}})
        self.assertTrue(r.get_json()["ok"])
        walmex = requests.get(API + "/v1/walmex/gastos", headers={"Authorization": f"Bearer {WM}"}, timeout=5).json()
        self.assertEqual(walmex["gastos"], [{"fecha": "2026-12-03", "tienda": "MXL", "categoria": "COMIDA", "monto": 75.25}])
        self.assertTrue(self.web.post("/api/eliminar_foto", json={"password": CLAVE, "foto_path": foto}).get_json()["ok"])
        self.assertEqual(self.web.get("/api/foto", query_string={"path": foto}).status_code, 404)

    def test_dato_invalido_explica(self):
        r = self.enviar(captura(fecha="31/02/2026"))
        self.assertFalse(r["ok"])
        self.assertIn("fecha", r["msg"])

    def test_pc_apagada_no_dice_guardado(self):
        with mock.patch.dict(os.environ, GASTOS_API_URL="http://127.0.0.1:9"):
            r = self.enviar(captura())
            self.assertFalse(r["ok"])
            self.assertEqual(r["guardados"], [])
            self.assertEqual(self.web.get("/reporte").status_code, 503)

    def test_claves(self):
        rutas = [("GET", "/v1/reporte"), ("POST", "/v1/gastos"), ("POST", "/v1/gastos/editar"),
                 ("GET", "/v1/foto"), ("POST", "/v1/foto/eliminar")]
        for metodo, ruta in rutas:
            for clave in (None, "", "mala", WM):
                h = {} if clave is None else {"Authorization": f"Bearer {clave}"}
                self.assertEqual(requests.request(metodo, API + ruta, headers=h, timeout=5).status_code, 401)
        for clave in ("mala", CH):
            r = requests.get(API + "/v1/walmex/gastos", headers={"Authorization": f"Bearer {clave}"}, timeout=5)
            self.assertEqual(r.status_code, 401)
        with mock.patch.dict(os.environ, GASTOS_API_CLAVE_WALMEX=""):
            r = requests.get(API + "/v1/walmex/gastos", headers={"Authorization": "Bearer "}, timeout=5)
            self.assertEqual(r.status_code, 401)


if __name__ == "__main__":
    unittest.main()
