"""Programa de la PC servidor: unica puerta a la base de gastos y a sus fotos.

Choferes entra con GASTOS_API_CLAVE_CHOFERES (guardar, ver, editar).
Walmex entra con GASTOS_API_CLAVE_WALMEX (solo leer totales).
Prender:  waitress-serve --listen=127.0.0.1:5056 gastos_api:app
"""
import hmac
import os
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

from flask import Flask, Response, jsonify, request

import gastos_db

app = Flask(__name__)
app.json.sort_keys = False  # el reporte depende del orden de captura de las categorias
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024

CLAVES = {"choferes": "GASTOS_API_CLAVE_CHOFERES", "walmex": "GASTOS_API_CLAVE_WALMEX"}


def solo(sistema):
    def decorador(funcion):
        @wraps(funcion)
        def revisada(*args, **kwargs):
            esperada = os.environ.get(CLAVES[sistema], "")
            recibida = request.headers.get("Authorization", "")
            if len(esperada) < 32 or not hmac.compare_digest(
                recibida.encode(), f"Bearer {esperada}".encode()
            ):
                return jsonify({"msg": "No autorizado."}), 401
            try:
                return funcion(*args, **kwargs)
            except gastos_db.DatosInvalidos as e:
                return jsonify({"msg": str(e)}), 422
            except Exception as e:
                if getattr(e, "code", None) in (400, 413, 415):
                    return jsonify({"msg": "Solicitud no valida."}), e.code
                print(f"[API GASTOS] {request.path}: {type(e).__name__}: {e}")
                return jsonify({"msg": "No se pudo completar. Intenta de nuevo."}), 503
        return revisada
    return decorador


@app.get("/v1/estado")
def estado():
    return jsonify({"ok": True})


@app.post("/v1/gastos")
@solo("choferes")
def guardar():
    return jsonify({"nuevo": gastos_db.guardar_gasto(request.get_json())})


@app.get("/v1/reporte")
@solo("choferes")
def reporte():
    return jsonify({"gastos": gastos_db.obtener_reporte()})


@app.post("/v1/gastos/editar")
@solo("choferes")
def editar():
    datos = request.get_json()
    try:
        gastos_db.editar_gasto(datos["categorias"], datos.get("viaticos"))
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        if isinstance(e, gastos_db.DatosInvalidos):
            raise
        raise gastos_db.DatosInvalidos("Los datos de la edicion no son validos.")
    return jsonify({"ok": True})


@app.get("/v1/foto")
@solo("choferes")
def foto():
    contenido = gastos_db.leer_foto(request.args.get("ruta", ""), request.args.get("miniatura") == "1")
    if contenido is None:
        return jsonify({"msg": "Imagen no encontrada"}), 404
    return Response(contenido, mimetype="image/jpeg")


@app.post("/v1/foto/eliminar")
@solo("choferes")
def eliminar_foto():
    return jsonify({"eliminada": gastos_db.eliminar_foto(request.get_json().get("ruta", ""))})


@app.get("/v1/walmex/gastos")
@solo("walmex")
def walmex():
    return jsonify({"gastos": gastos_db.totales_walmex()})
