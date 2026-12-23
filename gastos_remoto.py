"""Mismas funciones que gastos_db, pero pidiendolas al programa de la PC (gastos_api.py).

Se usa cuando la app corre fuera de la PC, con GASTOS_API_URL y GASTOS_API_CLAVE_CHOFERES.
"""
import os

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

PREFIJO = "pc:"

# Un reporte pide muchas fotos seguidas: reusar la conexion evita abrir una por foto.
# Si la conexion guardada ya se cerro, se reintenta una vez (solo es lectura).
_fotos = requests.Session()
_fotos.mount("https://", HTTPAdapter(pool_maxsize=8, max_retries=Retry(total=1, connect=0, read=1)))


class DatosInvalidos(ValueError):
    """La captura no se puede guardar tal como llego."""


def activo():
    return bool(os.environ.get("GASTOS_API_URL"))


def _pedir(metodo, ruta, lectura=50, cliente=requests, **kwargs):
    # El celular espera 60 segundos; aqui se corta antes para poder avisarle.
    r = cliente.request(
        metodo, os.environ["GASTOS_API_URL"].rstrip("/") + ruta,
        headers={"Authorization": f"Bearer {os.environ['GASTOS_API_CLAVE_CHOFERES']}"},
        timeout=(5, lectura), allow_redirects=False, **kwargs,
    )
    if r.status_code == 422:
        raise DatosInvalidos(r.json()["msg"])
    if r.status_code != 200 and not (ruta == "/v1/foto" and r.status_code == 404):
        raise RuntimeError(f"La PC de gastos respondio HTTP {r.status_code}")
    return r


def guardar_gasto(pendiente):
    return _pedir("POST", "/v1/gastos", json=pendiente).json()["nuevo"]


def obtener_reporte():
    return _pedir("GET", "/v1/reporte", lectura=25).json()["gastos"]


def editar_gasto(categorias, viaticos=None):
    _pedir("POST", "/v1/gastos/editar", lectura=25, json={"categorias": categorias, "viaticos": viaticos})


def leer_foto(ruta, miniatura=False):
    r = _pedir("GET", "/v1/foto", lectura=12, cliente=_fotos, params={"ruta": ruta, "miniatura": "1" if miniatura else "0"})
    return r.content if r.status_code == 200 else None


def eliminar_foto(ruta):
    return _pedir("POST", "/v1/foto/eliminar", lectura=25, json={"ruta": ruta}).json()["eliminada"]
